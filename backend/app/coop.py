"""Mesa cooperativa: rodada simultânea resolvida por uma só narração.

Ciclo: a rodada aberta recebe no máximo uma intenção por jogador (reenviar
substitui; repetir o mesmo `client_id` devolve a mesma intenção). Quando a
política de ausência deixa, alguém resolve: um UPDATE condicional troca
`open` por `resolving` e só uma requisição ganha. A resolução junta tudo num
único `story` e passa pelo `handle_action` normal, então regras, eventos,
memória e pós-turno são os de sempre e acontecem uma vez. `done` fecha a
rodada e abre a próxima; erro ou cancelamento devolvem a rodada a `open`.

Regras por jogador: `round_runner` passa cada intenção pronta pelo motor
como o `do`/`say` daquele jogador (dado, PV, XP e itens de cada ficha) e junta
os blocos numa resolução só, gravada na ação da rodada; o narrador roda uma vez.

A mesa também guarda: limite de lugares, cronômetro da rodada, tempo da vez
(modo turno), PvP, falas de NPC do mestre e quem morreu (`sim_state["seats"]`
diz ao motor quantos lugares vivos restam; ver `sim/ending.py`).

Cronômetro com mestre: `gm_timeout` diz o que acontece quando o tempo zera.
`resolve` (padrão) libera qualquer lugar a disparar a narração com as ações
enviadas, como se o mestre tivesse aprovado; `wait` deixa a rodada parada até
o mestre resolver. O dono pode pausar o relógio da rodada aberta
(`coop_rounds.timer_paused_at`); pausado, o tempo não zera.

O chat da mesa mora em `coop_chat`: não vira ação, não entra em
`world_events` e nunca chega ao contexto do narrador.

Entrada (código de convite ou mesa aberta): `join_table` inclui o jogador e,
se ele escolheu um dos seus heróis salvos, já o põe como personagem dele.
"""

from __future__ import annotations

import json
import logging
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Iterator

from app import db
from app.errors import GameError

log = logging.getLogger("aidungeon.coop")

POLICIES = {
    "wait": "A rodada espera todos com personagem. O dono pode marcar alguém como ausente.",
    "present": "Quem fica mais de {grace} s sem aparecer na mesa é pulado; o personagem "
               "fica em segundo plano nesta rodada.",
}
ABSENT_AFTER_S = 90
STALE_RESOLVING_S = 30
INVITE_TTL_H = 24
MAX_INTENT = 1000
MAX_CHAT = 500
SEATS_MIN, SEATS_MAX, SEATS_DEFAULT = 2, 8, 5
TIMERS = (0, 60, 120, 300)
GM_TIMEOUTS = {
    "resolve": "Com mestre: quando o tempo acaba, a rodada resolve sozinha com as ações enviadas.",
    "wait": "Com mestre: quando o tempo acaba, a rodada espera o mestre resolver.",
}
MAX_NPC_LINES = 6
MAX_NPC_LINE = 400
TYPING_EVERY_S = 2.0
NO_PVP_LINE = ("PvP is off at this table: player characters cannot attack, harm or rob one another. "
               "If a player tries, narrate that it does not happen.")
PVP_REFUSAL = ("PvP está desligado nesta mesa: você não pode atacar nem roubar {name}, "
               "personagem de outro jogador.")

_INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_seen_lock = threading.Lock()
_seen: dict[tuple[str, str], float] = {}
_typing: dict[tuple[str, str], float] = {}
_STARTED = time.monotonic()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse(stamp: str | None) -> datetime | None:
    if not stamp:
        return None
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None


# ------------------------------------------------------------------ avisos
def emit(adventure_id: str, type_: str, data: dict) -> None:
    """Aviso efêmero, fora de world_events (não vai para o pacote nem para o replay)."""
    from app import events
    with events._lock:
        events._publish_locked(events._channel_locked(adventure_id), adventure_id,
                               type_, data, durable=False)


def notify(adventure_id: str, user: str, what: str = "") -> None:
    """Sem texto: os clientes releem o estado na hora. `what` diz o que mudou
    (`chat`, `round`, `turn`) para o aviso do navegador de quem está com a aba oculta."""
    emit(adventure_id, "coop_changed", {"by": user, **({"what": what} if what else {})})


# ---------------------------------------------------------------- presença
def touch(adventure_id: str, username: str) -> None:
    with _seen_lock:
        _seen[(adventure_id, username)] = time.monotonic()


def is_present(adventure_id: str, username: str) -> bool:
    """Quem nunca apareceu desde o boot conta presente durante a carência."""
    now = time.monotonic()
    with _seen_lock:
        seen = _seen.get((adventure_id, username))
    if seen is None:
        return now - _STARTED < ABSENT_AFTER_S
    return now - seen < ABSENT_AFTER_S


def reset() -> None:
    with _seen_lock:
        _seen.clear()
        _typing.clear()


def typing_allowed(adventure_id: str, username: str) -> bool:
    """Um aviso de "escrevendo" por jogador a cada TYPING_EVERY_S."""
    now = time.monotonic()
    with _seen_lock:
        last = _typing.get((adventure_id, username))
        if last is not None and now - last < TYPING_EVERY_S:
            return False
        _typing[(adventure_id, username)] = now
    return True


# ------------------------------------------------------------------ config
_DEFAULTS = {"enabled": False, "absence_policy": "wait", "max_seats": SEATS_DEFAULT,
             "round_timer_s": 0, "turn_timeout_s": 0, "pvp": False, "gm_timeout": "resolve"}


def table_config(conn: sqlite3.Connection, adventure_id: str) -> dict:
    row = conn.execute(
        "SELECT * FROM coop_tables WHERE adventure_id=?", (adventure_id,)).fetchone()
    if row is None:
        return dict(_DEFAULTS)
    return {"enabled": bool(row["enabled"]), "absence_policy": row["absence_policy"],
            "max_seats": int(row["max_seats"]), "round_timer_s": int(row["round_timer_s"]),
            "turn_timeout_s": int(row["turn_timeout_s"]), "pvp": bool(row["pvp"]),
            "gm_timeout": row["gm_timeout"] if row["gm_timeout"] in GM_TIMEOUTS else "resolve"}


def enabled(conn: sqlite3.Connection, adventure_id: str) -> bool:
    return table_config(conn, adventure_id)["enabled"]


def _ensure_row(conn: sqlite3.Connection, adventure_id: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO coop_tables(adventure_id, updated_at) VALUES(?,?)",
        (adventure_id, db.utcnow()))


def set_config(conn: sqlite3.Connection, adventure_id: str, *, by: str,
               enabled_: bool | None = None, absence_policy: str | None = None,
               max_seats: int | None = None, round_timer_s: int | None = None,
               turn_timeout_s: int | None = None, pvp: bool | None = None,
               gm_timeout: str | None = None, players: int = 0) -> dict:
    """`players`: quantos participantes a mesa já tem (o limite não desce abaixo disso)."""
    if absence_policy is not None and absence_policy not in POLICIES:
        raise GameError.bad_request("invalid_policy", "absence_policy deve ser wait ou present.")
    if gm_timeout is not None and gm_timeout not in GM_TIMEOUTS:
        raise GameError.bad_request("invalid_gm_timeout", "gm_timeout deve ser resolve ou wait.")
    if max_seats is not None:
        if not SEATS_MIN <= int(max_seats) <= SEATS_MAX:
            raise GameError.bad_request(
                "invalid_seats", f"a mesa tem de {SEATS_MIN} a {SEATS_MAX} lugares")
        if int(max_seats) < players:
            raise GameError.conflict(
                "seats_below_players",
                f"A mesa já tem {players} participantes; remova alguém antes de baixar o limite.")
    for value in (round_timer_s, turn_timeout_s):
        if value is not None and int(value) not in TIMERS:
            raise GameError.bad_request("invalid_timer", "o tempo é 0 (desligado), 60, 120 ou 300 s")
    current = table_config(conn, adventure_id)
    new = {
        "enabled": current["enabled"] if enabled_ is None else bool(enabled_),
        "absence_policy": absence_policy or current["absence_policy"],
        "max_seats": current["max_seats"] if max_seats is None else int(max_seats),
        "round_timer_s": current["round_timer_s"] if round_timer_s is None else int(round_timer_s),
        "turn_timeout_s": current["turn_timeout_s"] if turn_timeout_s is None else int(turn_timeout_s),
        "pvp": current["pvp"] if pvp is None else bool(pvp),
        "gm_timeout": gm_timeout or current["gm_timeout"],
    }
    if not new["enabled"] and current["enabled"]:
        live = _live_round(conn, adventure_id)
        if live and live["status"] == "resolving":
            raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    _ensure_row(conn, adventure_id)
    conn.execute(
        "UPDATE coop_tables SET enabled=?, absence_policy=?, max_seats=?, round_timer_s=?,"
        " turn_timeout_s=?, pvp=?, gm_timeout=?, updated_at=?, updated_by=? WHERE adventure_id=?",
        (int(new["enabled"]), new["absence_policy"], new["max_seats"], new["round_timer_s"],
         new["turn_timeout_s"], int(new["pvp"]), new["gm_timeout"], db.utcnow(), by, adventure_id))
    if new["round_timer_s"] != current["round_timer_s"]:
        # Tempo novo: o relógio da rodada aberta recomeça agora (se alguém já está pronto).
        _restart_timer(conn, adventure_id, new["round_timer_s"])
    if new["turn_timeout_s"] != current["turn_timeout_s"]:
        conn.execute("UPDATE coop_tables SET turn_seen_user='', turn_since=NULL WHERE adventure_id=?",
                     (adventure_id,))
    return table_config(conn, adventure_id)


def require_seat(conn: sqlite3.Connection, adv: dict) -> None:
    """Antes de incluir alguém (convite ou compartilhamento): há lugar na mesa?"""
    limit = table_config(conn, adv["id"])["max_seats"]
    count = len(db.adventure_participants(conn, adv))
    if count >= limit:
        raise GameError.conflict(
            "table_full",
            f"A mesa está cheia ({count} de {limit} lugares). O dono pode aumentar o limite.")


def pvp_refusal(conn: sqlite3.Connection, adventure_id: str, intent: dict,
                cards: list[dict], actor_key_: str) -> str:
    """Com PvP desligado, a recusa do motor para ataque ou furto contra outro jogador."""
    from app.sim import rules
    name = rules.player_target(intent, cards, actor_key_)
    if not name or table_config(conn, adventure_id)["pvp"]:
        return ""
    return PVP_REFUSAL.format(name=name)


def policy_text(policy: str) -> str:
    return POLICIES.get(policy, POLICIES["wait"]).format(grace=ABSENT_AFTER_S)


def gm_timeout_text(cfg: dict, adv: dict) -> str:
    """A regra do tempo esgotado, só onde ela vale: mesa com mestre e cronômetro ligado."""
    if not adv.get("dm_mode") or not int(cfg.get("round_timer_s") or 0):
        return ""
    return GM_TIMEOUTS.get(cfg.get("gm_timeout"), GM_TIMEOUTS["resolve"])


# ------------------------------------------------------------------ rodada
def _round_dict(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {
        "id": row["id"], "adventure_id": row["adventure_id"], "number": int(row["number"]),
        "status": row["status"], "gm_note": row["gm_note"] or "",
        "resolver": row["resolver"] or "",
        "action_id": int(row["action_id"]) if row["action_id"] is not None else None,
        "created_at": row["created_at"], "started_at": row["started_at"],
        "resolved_at": row["resolved_at"],
        "timer_started_at": row["timer_started_at"],
        "timer_paused_at": row["timer_paused_at"],
        "npc_lines": _npc_lines(row["npc_lines"]),
    }


def _npc_lines(raw) -> list[dict]:
    try:
        rows = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return [{"npc": str(row.get("npc") or ""), "text": str(row.get("text") or "")}
            for row in rows if isinstance(row, dict) and row.get("npc") and row.get("text")]


def _live_round(conn: sqlite3.Connection, adventure_id: str) -> dict | None:
    return _round_dict(conn.execute(
        "SELECT * FROM coop_rounds WHERE adventure_id=? AND status!='resolved'",
        (adventure_id,)).fetchone())


def get_round(conn: sqlite3.Connection, round_id: str) -> dict | None:
    return _round_dict(conn.execute(
        "SELECT * FROM coop_rounds WHERE id=?", (round_id,)).fetchone())


def last_resolved(conn: sqlite3.Connection, adventure_id: str) -> dict | None:
    return _round_dict(conn.execute(
        "SELECT * FROM coop_rounds WHERE adventure_id=? AND status='resolved'"
        " ORDER BY number DESC LIMIT 1", (adventure_id,)).fetchone())


def current_round(conn: sqlite3.Connection, adventure_id: str) -> dict:
    """Rodada viva (aberta ou em narração); cria a próxima quando não há."""
    live = _live_round(conn, adventure_id)
    if live is not None:
        return _recover_stale(conn, live)
    row = conn.execute(
        "SELECT COALESCE(MAX(number), 0) AS n FROM coop_rounds WHERE adventure_id=?",
        (adventure_id,)).fetchone()
    try:
        conn.execute(
            "INSERT INTO coop_rounds(id, adventure_id, number, status, created_at)"
            " VALUES(?,?,?,'open',?)",
            (db.new_id(), adventure_id, int(row["n"]) + 1, db.utcnow()))
    except sqlite3.IntegrityError:
        pass  # outra conexão abriu a mesma rodada
    return _live_round(conn, adventure_id)


def _recover_stale(conn: sqlite3.Connection, rnd: dict) -> dict:
    """`resolving` sem geração viva (processo caiu): fecha ou reabre, sem repetir."""
    if rnd["status"] != "resolving" or not rnd["started_at"]:
        return rnd
    from app import game_engine
    if game_engine.is_generation_active(rnd["adventure_id"]):
        return rnd
    started = _parse(rnd["started_at"])
    if started is None or _now() - started < timedelta(seconds=STALE_RESOLVING_S):
        return rnd
    settle(conn, rnd["id"])
    return current_round(conn, rnd["adventure_id"])


def _intent_dict(row: sqlite3.Row) -> dict:
    return {
        "round_id": row["round_id"], "username": row["username"],
        "client_id": row["client_id"], "type": row["type"], "text": row["text"],
        "status": row["status"], "gm_reply": row["gm_reply"] or "",
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def list_round_intents(conn: sqlite3.Connection, round_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM coop_intents WHERE round_id=? ORDER BY created_at, username",
        (round_id,)).fetchall()
    return [_intent_dict(row) for row in rows]


def _actors(adv: dict) -> dict:
    sim = adv.get("sim_state") if isinstance(adv.get("sim_state"), dict) else {}
    actors = sim.get("actors")
    return actors if isinstance(actors, dict) else {}


def dead_actor(adv: dict, username: str) -> dict | None:
    """O actor do motor deste jogador, se ele morreu de vez."""
    from app.sim import state as sim_state
    actor = _actors(adv).get(sim_state.actor_key(username))
    return actor if isinstance(actor, dict) and actor.get("dead") else None


def table_over(adv: dict) -> bool:
    """A aventura acabou (todos caíram, ou venceram): ninguém troca de personagem."""
    from app.sim import ending, state as sim_state
    return ending.ended(sim_state.load(adv)) is not None


def _players(conn: sqlite3.Connection, adv: dict) -> list[dict]:
    """Participantes com personagem (vivos e mortos). Com dm_mode o dono é o mestre."""
    chars = {card["player_username"]: (card.get("title") or "").strip()
             for card in db.list_player_characters(conn, adv["id"])}
    dm = bool(adv.get("dm_mode"))
    owner = adv.get("owner") or ""
    out = []
    for name in db.adventure_participants(conn, adv):
        if name not in chars:
            continue
        if dm and name == owner:
            continue
        out.append({"username": name, "character": chars[name] or name,
                    "dead": dead_actor(adv, name) is not None})
    return out


def seats(conn: sqlite3.Connection, adv: dict) -> list[dict]:
    """Quem deve ação na rodada: participantes com personagem vivo. O mestre não deve."""
    return [{"username": row["username"], "character": row["character"]}
            for row in _players(conn, adv) if not row["dead"]]


def death_text(actor: dict) -> str:
    """Por que o personagem morreu, em uma frase curta."""
    row = actor.get("death") if isinstance(actor.get("death"), dict) else {}
    cause = " ".join(str(row.get("cause") or "").split())
    if cause.startswith("queda:"):
        # "queda: fisico Ogro" = tipo do dano + quem bateu; para o jogador basta quem.
        who = cause[6:].strip().split(" ", 1)[-1]
        return f"derrubado por {who}" if who else "caiu em combate"
    return {"queda": "caiu em combate", "sede": "morreu de sede", "fome": "morreu de fome",
            "": "morreu"}.get(cause, cause)


def fallen(conn: sqlite3.Connection, adv: dict) -> list[dict]:
    """Personagens de jogador mortos de vez, com o motivo."""
    out = []
    for row in _players(conn, adv):
        actor = dead_actor(adv, row["username"]) if row["dead"] else None
        if actor is not None:
            out.append({"username": row["username"], "character": row["character"],
                        "why": death_text(actor)})
    return out


def require_alive(conn: sqlite3.Connection, adv: dict, username: str) -> None:
    """Quem morreu de vez não age: cria outro personagem na mesma campanha."""
    actor = dead_actor(adv, username)
    if actor is None:
        return
    card = db.player_character(conn, adv["id"], username) or {}
    name = (card.get("title") or actor.get("name") or "Seu personagem").strip()
    raise GameError.conflict(
        "character_dead",
        f"{name} morreu ({death_text(actor)}). Crie um novo personagem para continuar na mesa.")


def seat_keys(conn: sqlite3.Connection, adv: dict) -> list[str]:
    from app.sim import state as sim_state
    return sorted(sim_state.actor_key(row["username"]) for row in _players(conn, adv))


def sync_seats(adventure_id: str) -> None:
    """Grava em `sim_state["seats"]` os lugares da mesa (chaves dos actors).

    `sim/ending.py` não fala com o banco: é por aqui que a morte de um jogador
    sabe se ainda há outro personagem vivo. Só grava quando a lista muda.
    """
    with db.session() as conn:
        adv = db.get_adventure(conn, adventure_id)
        if not adv:
            return
        keys = seat_keys(conn, adv)
        sim = adv.get("sim_state") if isinstance(adv.get("sim_state"), dict) else {}
        current = sim.get("seats") if isinstance(sim.get("seats"), list) else []
        if current == keys or (len(keys) < 2 and not current):
            return
    from app import game_engine
    from app.sim import state as sim_state
    with game_engine.appending(adventure_id) as conn:
        adv = db.get_adventure(conn, adventure_id)
        if not adv:
            return
        loaded = sim_state.load(adv)
        loaded["seats"] = seat_keys(conn, adv)
        db.set_sim_state(conn, adventure_id, loaded)


def retire_character(adventure_id: str, username: str) -> dict:
    """O jogador morto solta a ficha antiga (fica na história, como morta) e o actor
    sai do motor: a próxima ficha que ele criar entra na mesma campanha do zero."""
    from app import game_engine, npc_assets
    from app.sim import ending, state as sim_state
    with game_engine.appending(adventure_id) as conn:
        adv = db.get_adventure(conn, adventure_id)
        if not adv:
            raise GameError.not_found("Aventura não encontrada.")
        actor = dead_actor(adv, username)
        if actor is None:
            raise GameError.conflict("character_alive", "seu personagem está vivo")
        loaded = sim_state.load(adv)
        if ending.ended(loaded):
            raise GameError.conflict(
                "adventure_ended", "A aventura terminou. O dono pode reabri-la no Diário.")
        card = db.player_character(conn, adventure_id, username)
        name = ((card or {}).get("title") or actor.get("name") or username).strip()
        why = death_text(actor)
        if card:
            sheet = npc_assets.parse_sheet(card.get("sheet") or "")
            sheet["status"] = "dead"
            db.update_card(conn, adventure_id, card["id"], {
                "sheet": json.dumps(sheet, ensure_ascii=False), "player_username": "",
                "use_for_character_creation": False,
            })
        loaded["actors"].pop(sim_state.actor_key(username), None)
        rows = loaded.get("fallen") if isinstance(loaded.get("fallen"), list) else []
        loaded["fallen"] = (rows + [{"name": name, "user": username, "why": why,
                                     "turn": int(loaded.get("turn") or 0)}])[-20:]
        loaded["seats"] = seat_keys(conn, db.get_adventure(conn, adventure_id) or adv)
        db.set_sim_state(conn, adventure_id, loaded)
        system_message(conn, adventure_id, f"{name} morreu ({why}). {username} vai criar outro personagem.")
    return {"retired": name, "why": why}


def timer_view(cfg: dict, rnd: dict) -> dict | None:
    """Cronômetro da rodada: começa na primeira intenção pronta.

    Pausado, o relógio fica no instante da pausa (`remaining_s` congela) e não
    zera: `expired` só vale com o relógio correndo.
    """
    seconds = int(cfg.get("round_timer_s") or 0)
    if not seconds:
        return None
    open_ = rnd["status"] == "open"
    paused_at = _parse(rnd.get("timer_paused_at")) if open_ else None
    started = _parse(rnd.get("timer_started_at"))
    if started is None or not open_:
        return {"seconds": seconds, "running": False, "remaining_s": seconds,
                "deadline": None, "expired": False, "paused": paused_at is not None}
    deadline = started + timedelta(seconds=seconds)
    remaining = (deadline - (paused_at or _now())).total_seconds()
    if paused_at is not None:
        return {"seconds": seconds, "running": False, "remaining_s": max(0, int(remaining + 0.999)),
                "deadline": None, "expired": False, "paused": True}
    return {"seconds": seconds, "running": True, "remaining_s": max(0, int(remaining + 0.999)),
            "deadline": _iso(deadline), "expired": remaining <= 0, "paused": False}


def _start_clock(conn: sqlite3.Connection, round_id: str, *, restart: bool) -> None:
    """Liga o relógio da rodada agora. Rodada pausada começa pausada com o tempo
    cheio: a pausa anda para o mesmo instante. `restart=False` só liga se estava parado."""
    stamp = _iso(_now())
    conn.execute(
        "UPDATE coop_rounds SET timer_started_at=?,"
        " timer_paused_at=CASE WHEN timer_paused_at IS NULL THEN NULL ELSE ? END"
        " WHERE id=?" + ("" if restart else " AND timer_started_at IS NULL"),
        (stamp, stamp, round_id))


def _restart_timer(conn: sqlite3.Connection, adventure_id: str, seconds: int) -> None:
    live = _live_round(conn, adventure_id)
    if live is None or live["status"] != "open":
        return
    if not seconds:
        # Cronômetro desligado: a pausa não fica guardada para quando ele voltar.
        conn.execute("UPDATE coop_rounds SET timer_started_at=NULL, timer_paused_at=NULL WHERE id=?",
                     (live["id"],))
        return
    ready = conn.execute(
        "SELECT 1 FROM coop_intents WHERE round_id=? AND status='ready' LIMIT 1",
        (live["id"],)).fetchone()
    if ready:
        _start_clock(conn, live["id"], restart=True)
    else:
        conn.execute("UPDATE coop_rounds SET timer_started_at=NULL WHERE id=?", (live["id"],))


def set_timer_paused(conn: sqlite3.Connection, adventure_id: str, paused: bool) -> dict:
    """Dono/mestre: pausa ou retoma o relógio da rodada aberta. Retomar devolve
    o tempo que faltava; a rodada seguinte começa sem pausa."""
    if not table_config(conn, adventure_id)["round_timer_s"]:
        raise GameError.conflict("timer_off", "o cronômetro da rodada está desligado")
    rnd = current_round(conn, adventure_id)
    if rnd["status"] != "open":
        raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    now = _now()
    paused_at = _parse(rnd["timer_paused_at"])
    if paused and paused_at is None:
        conn.execute("UPDATE coop_rounds SET timer_paused_at=? WHERE id=?", (_iso(now), rnd["id"]))
    elif not paused and paused_at is not None:
        started = _parse(rnd["timer_started_at"])
        conn.execute(
            "UPDATE coop_rounds SET timer_paused_at=NULL, timer_started_at=? WHERE id=?",
            (_iso(started + (now - paused_at)) if started else None, rnd["id"]))
    return get_round(conn, rnd["id"])


def tally(conn: sqlite3.Connection, adv: dict, rnd: dict) -> dict:
    """Quem está pronto, quem falta e quem foi pulado (política ou cronômetro)."""
    cfg = table_config(conn, adv["id"])
    policy = cfg["absence_policy"]
    expired = bool((timer_view(cfg, rnd) or {}).get("expired"))
    intents = {item["username"]: item for item in list_round_intents(conn, rnd["id"])}
    ready, waiting, absent = [], [], []
    for seat in seats(conn, adv):
        name = seat["username"]
        state = intents.get(name, {}).get("status")
        present = is_present(adv["id"], name)
        row = {**seat, "present": present}
        if state == "ready":
            ready.append(row)
        elif state == "absent" or (policy == "present" and not present):
            absent.append(row)
        elif expired:
            absent.append({**row, "timed_out": True})
        else:
            waiting.append({**row, "returned": state == "returned"})
    return {"ready": ready, "waiting": waiting, "absent": absent, "policy": policy,
            "expired": expired, "gm_timeout": cfg["gm_timeout"]}


def can_resolve(conn: sqlite3.Connection, adv: dict, user: str, rnd: dict,
                counts: dict | None = None) -> tuple[bool, str]:
    if rnd["status"] != "open":
        return False, "a rodada já está sendo narrada"
    counts = counts or tally(conn, adv, rnd)
    if not counts["ready"]:
        return False, "ninguém está pronto ainda"
    owner = db.is_adventure_owner(adv, user)
    if adv.get("dm_mode"):
        if owner:
            return True, ""
        if counts.get("expired") and counts.get("gm_timeout") == "resolve":
            # Tempo esgotado e a mesa combinou resolver sozinha: as ações enviadas
            # valem como aprovadas e quem não enviou já saiu como ausente no `tally`.
            return True, ""
        return False, "o mestre resolve a rodada"
    if counts["waiting"]:
        names = ", ".join(item["character"] for item in counts["waiting"])
        return False, f"esperando {names}"
    return True, ""


# ---------------------------------------------------------------- intenção
def submit_intent(conn: sqlite3.Connection, adv: dict, user: str, *, type_: str,
                  text: str, client_id: str) -> dict:
    """Idempotente pelo client_id; reenviar com outro id substitui a da rodada aberta."""
    if type_ not in db.PLAYER_TYPES:
        raise GameError.bad_request("invalid_action_type", "type deve ser do, say ou story.")
    text = (text or "").strip()
    if not text:
        raise GameError.bad_request("empty_intent", "escreva o que seu personagem faz")
    if len(text) > MAX_INTENT:
        raise GameError.bad_request("intent_too_long", f"até {MAX_INTENT} caracteres")
    client_id = (client_id or "").strip()[:80]
    if client_id:
        prior = conn.execute(
            "SELECT i.*, r.status AS round_status FROM coop_intents i"
            " JOIN coop_rounds r ON r.id=i.round_id"
            " WHERE i.adventure_id=? AND i.username=? AND i.client_id=?",
            (adv["id"], user, client_id)).fetchone()
        if prior is not None:
            return {**_intent_dict(prior), "replayed": True}
    rnd = current_round(conn, adv["id"])
    if rnd["status"] != "open":
        raise GameError.conflict("round_resolving", "a rodada está sendo narrada; espere a próxima")
    now = db.utcnow()
    conn.execute(
        "INSERT INTO coop_intents(round_id, adventure_id, username, client_id, type, text,"
        " status, gm_reply, created_at, updated_at) VALUES(?,?,?,?,?,?,'ready','',?,?)"
        " ON CONFLICT(round_id, username) DO UPDATE SET client_id=excluded.client_id,"
        " type=excluded.type, text=excluded.text, status='ready', gm_reply='',"
        " updated_at=excluded.updated_at",
        (rnd["id"], adv["id"], user, client_id, type_, text, now, now))
    # O cronômetro da rodada conta a partir da primeira intenção pronta.
    _start_clock(conn, rnd["id"], restart=False)
    row = conn.execute(
        "SELECT * FROM coop_intents WHERE round_id=? AND username=?",
        (rnd["id"], user)).fetchone()
    return {**_intent_dict(row), "replayed": False}


def withdraw_intent(conn: sqlite3.Connection, adventure_id: str, user: str) -> None:
    rnd = current_round(conn, adventure_id)
    if rnd["status"] != "open":
        raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    conn.execute("DELETE FROM coop_intents WHERE round_id=? AND username=?",
                 (rnd["id"], user))
    _restart_if_empty(conn, rnd["id"])


def _restart_if_empty(conn: sqlite3.Connection, round_id: str) -> None:
    """Sem ninguém pronto, o cronômetro para e recomeça na próxima intenção."""
    ready = conn.execute(
        "SELECT 1 FROM coop_intents WHERE round_id=? AND status='ready' LIMIT 1",
        (round_id,)).fetchone()
    if ready is None:
        conn.execute("UPDATE coop_rounds SET timer_started_at=NULL WHERE id=?", (round_id,))


def mark(conn: sqlite3.Connection, adventure_id: str, username: str, *,
         status: str, reply: str = "") -> None:
    """Dono/mestre: devolve uma intenção com recado ou marca o jogador ausente."""
    rnd = current_round(conn, adventure_id)
    if rnd["status"] != "open":
        raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    now = db.utcnow()
    if status == "present":
        conn.execute("DELETE FROM coop_intents WHERE round_id=? AND username=? AND status='absent'",
                     (rnd["id"], username))
        return
    conn.execute(
        "INSERT INTO coop_intents(round_id, adventure_id, username, client_id, type, text,"
        " status, gm_reply, created_at, updated_at) VALUES(?,?,?,'','do','',?,?,?,?)"
        " ON CONFLICT(round_id, username) DO UPDATE SET status=excluded.status,"
        " gm_reply=excluded.gm_reply, updated_at=excluded.updated_at",
        (rnd["id"], adventure_id, username, status, reply.strip()[:500], now, now))
    _restart_if_empty(conn, rnd["id"])


def set_gm_note(conn: sqlite3.Connection, adventure_id: str, note: str) -> dict:
    rnd = current_round(conn, adventure_id)
    if rnd["status"] != "open":
        raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    conn.execute("UPDATE coop_rounds SET gm_note=? WHERE id=?", (note.strip()[:1000], rnd["id"]))
    return get_round(conn, rnd["id"])


# --------------------------------------------------------------- resolução
def combined_text(rnd: dict, counts: dict, intents: dict[str, dict]) -> str:
    lines = [f"[Rodada {rnd['number']} da mesa — ações simultâneas; "
             "narre uma única cena que resolva todas juntas]"]
    for seat in counts["ready"]:
        item = intents[seat["username"]]
        who, text = seat["character"], item["text"]
        if item["type"] == "say":
            lines.append(f'> {who} says "{text}"')
        else:
            lines.append(f"> {who}: {text}")
    for seat in counts["absent"]:
        lines.append(f"> {seat['character']} (ausente) fica em segundo plano nesta rodada.")
    for row in rnd.get("npc_lines") or ():
        lines.append(npc_line_text(row["npc"], row["text"], in_round=True))
    if rnd.get("gm_note"):
        lines.append(f"[Mestre: {rnd['gm_note']}]")
    return "\n".join(lines)


def begin(conn: sqlite3.Connection, adv: dict, user: str, round_id: str) -> tuple[dict, str, str]:
    """Trava a rodada para esta requisição. Devolve (rodada, texto, ator)."""
    rnd = get_round(conn, round_id) if round_id else current_round(conn, adv["id"])
    if rnd is None or rnd["adventure_id"] != adv["id"]:
        raise GameError.not_found("Rodada não encontrada.")
    if rnd["status"] == "resolved":
        raise GameError.conflict("round_already_resolved", "esta rodada já foi narrada")
    if rnd["status"] == "resolving":
        raise GameError.conflict("round_resolving", "a rodada já está sendo narrada")
    counts = tally(conn, adv, rnd)
    ok, why = can_resolve(conn, adv, user, rnd, counts)
    if not ok:
        raise GameError.conflict("round_not_ready", why)
    intents = {item["username"]: item for item in list_round_intents(conn, rnd["id"])}
    text = combined_text(rnd, counts, intents)
    ready_names = [seat["username"] for seat in counts["ready"]]
    actor = user if user in ready_names else ready_names[0]
    last = db.max_seq(conn, adv["id"])
    cur = conn.execute(
        "UPDATE coop_rounds SET status='resolving', resolver=?, started_at=?,"
        " before_seq=?, combined_text=? WHERE id=? AND status='open'",
        (user, db.utcnow(), -1 if last is None else int(last), text, rnd["id"]))
    if cur.rowcount != 1:
        raise GameError.conflict("round_resolving", "a rodada já está sendo narrada")
    return get_round(conn, rnd["id"]), text, actor


def settle(conn: sqlite3.Connection, round_id: str) -> str:
    """Fim sem `done`: se a ação da rodada ficou gravada, a rodada está feita.

    O motor mantém a ação do jogador quando o narrador falha (a mesa narra com
    Continuar/Regenerar) e a apaga no cancelamento. Reabrir com a ação gravada
    duplicaria a rodada; fechar sem ela perderia as intenções.
    """
    row = conn.execute("SELECT * FROM coop_rounds WHERE id=?", (round_id,)).fetchone()
    if row is None or row["status"] != "resolving":
        return row["status"] if row else ""
    action = conn.execute(
        "SELECT id FROM actions WHERE adventure_id=? AND seq>? AND type='story' AND text=?"
        " ORDER BY seq LIMIT 1",
        (row["adventure_id"], row["before_seq"] if row["before_seq"] is not None else -1,
         (row["combined_text"] or "").strip()),
    ).fetchone()
    if action is not None:
        finish(conn, round_id, int(action["id"]))
        return "resolved"
    reopen(conn, round_id)
    return "open"


def finish(conn: sqlite3.Connection, round_id: str, action_id: int | None) -> bool:
    cur = conn.execute(
        "UPDATE coop_rounds SET status='resolved', resolved_at=?, action_id=?"
        " WHERE id=? AND status='resolving'", (db.utcnow(), action_id, round_id))
    return cur.rowcount == 1


def reopen(conn: sqlite3.Connection, round_id: str) -> bool:
    cur = conn.execute(
        "UPDATE coop_rounds SET status='open', resolver='', started_at=NULL"
        " WHERE id=? AND status='resolving'", (round_id,))
    return cur.rowcount == 1


def watch(round_id: str, events: Iterator[dict]) -> Iterator[dict]:
    """Repassa o stream; `done` fecha a rodada, outro fim passa por `settle`."""
    action_id = None
    actor = ""
    done = False
    try:
        for event in events:
            if event.get("event") == "done":
                done = True
                player = (event.get("data") or {}).get("player_action") or {}
                action_id = player.get("id")
                actor = player.get("actor") or ""
            yield event
    finally:
        with db.session() as conn:
            if done:
                finish(conn, round_id, action_id)
                _share_progression(conn, round_id, actor)
            else:
                settle(conn, round_id)


def _share_progression(conn: sqlite3.Connection, round_id: str, actor: str) -> None:
    """Sem actor no motor, o XP por turno é da ficha; o pós-turno só credita quem
    assinou a ação da rodada. Os outros que agiram recebem aqui."""
    try:
        from app import progression
        from app.sim import progress as sim_progress
        rnd = get_round(conn, round_id)
        if rnd is None:
            return
        adventure = db.get_adventure(conn, rnd["adventure_id"]) or {}
        for item in list_round_intents(conn, round_id):
            if item["status"] != "ready" or item["username"] == actor:
                continue
            card = db.player_character(conn, rnd["adventure_id"], item["username"])
            if card and sim_progress.actor_for_card(adventure, card) is None:
                progression.apply_turn_progression(conn, rnd["adventure_id"], card["id"], 5)
    except Exception:
        log.warning("coop: XP da rodada não aplicado", exc_info=True)


# ------------------------------------------------------ regras por jogador
ROUND_BLOCK_HEAD = ("[Resolução mecânica da rodada — um desfecho por jogador, já decidido pelo "
                    "sistema; narre todos na mesma cena]")
ROUND_BLOCK_RULE = ("Regra: narre exatamente estes resultados, cada um com o personagem certo. "
                    "Não invente outro dano, cura, ganho ou perda de item/ouro. Não mencione "
                    "números, dados nem este bloco aos jogadores.")
_SINGLE_HEAD = "[Resolução mecânica"
_SINGLE_RULE = "Regra:"


def _block_body(block: str) -> list[str]:
    """Linhas de um bloco do motor sem o cabeçalho e sem a regra final (vão uma vez só)."""
    return [row for row in (block or "").split("\n")
            if row.strip() and not row.startswith(_SINGLE_HEAD) and not row.startswith(_SINGLE_RULE)]


def merge_resolutions(rows: list[dict], *, pack: str = "", number: int = 0) -> dict:
    """Junta o resultado de cada jogador numa resolução só (a da ação da rodada).

    `rows`: {"username", "character", "type", "payload" | None, "refused": str}.
    O cartão do turno lê `actors`; `steps`, `notes` e `changes` seguem achatados,
    com o nome na frente, para o detalhe e para a checagem da ação.
    """
    actors, steps, notes, changes, block = [], [], [], [], [ROUND_BLOCK_HEAD]
    minutes, first_time, last_time, crossed, reactions, warnings = 0, None, None, False, [], []
    turn = 0
    for row in rows:
        who = row["character"]
        payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
        refused = row.get("refused") or ""
        entry = {
            "username": row["username"], "character": who, "type": row.get("type") or "do",
            "outcome": payload.get("outcome"), "effects": list(payload.get("effects") or []),
            "steps": list(payload.get("steps") or []), "changes": list(payload.get("changes") or []),
            "notes": list(payload.get("notes") or []), "refused": refused,
        }
        actors.append(entry)
        if refused:
            notes.append(f"{who}: ação recusada. {refused}")
            block.append(f"— {who} —")
            block.append(f"A ação de {who} não acontece: {refused}")
            continue
        steps.extend({**step, "text": f"{who}: {step.get('text') or ''}"} for step in entry["steps"])
        notes.extend(f"{who}: {note}" for note in entry["notes"])
        changes.extend(entry["changes"])
        turn = max(turn, int(payload.get("turn") or 0))
        body = _block_body(payload.get("block") or "")
        if body:
            block.append(f"— {who} —")
            block.extend(body)
        time_info = payload.get("time") if isinstance(payload.get("time"), dict) else None
        if time_info:
            minutes += int(time_info.get("minutes") or 0)
            first_time = first_time or time_info
            last_time = time_info
            crossed = crossed or bool(time_info.get("crossed_midnight"))
            reactions.extend(time_info.get("reactions") or [])
            warnings.extend(time_info.get("warnings") or [])
    time_out = None
    if last_time is not None:
        time_out = {"minutes": minutes, "from": first_time.get("from"), "to": last_time.get("to"),
                    "day": last_time.get("day"), "crossed_midnight": crossed,
                    "reactions": reactions, "warnings": warnings}
    block.append(ROUND_BLOCK_RULE)
    return {
        "pack": pack, "coop": True, "round": number, "intent": {"kind": "none"},
        "actors": actors, "outcome": None, "effects": [], "notes": notes, "steps": steps,
        "changes": changes, "time": time_out, "turn": turn,
        "block": "\n".join(block) if len(block) > 2 else "",
    }


def round_runner(round_id: str):
    """`turn_runner` da ação da rodada (ver `game_engine._stream_generation`).

    Cada intenção pronta do/say passa por `sim_engine.run_turn` como o turno
    daquele jogador: classificação, dado, PV, XP e itens na ficha dele, sob o
    lock da aventura. O motor grava as fotos de cada passo na ação da rodada;
    aqui elas viram uma foto só (antes do primeiro, depois do último), para o
    desfazer e o cancelamento devolverem a rodada inteira.
    """
    def run(adventure_id: str, adventure: dict, player_action: dict, actions: list[dict],
            user: str, llm_cfg: dict, cfg: dict, transport, cancel=None) -> dict | None:
        from app import game_engine
        from app.sim import ending, engine as sim_engine, state as sim_state
        action_id = int(player_action["id"])
        with db.session() as conn:
            rnd = get_round(conn, round_id)
            fresh = db.get_adventure(conn, adventure_id) or adventure
            ready = {item["username"]: item for item in list_round_intents(conn, round_id)
                     if item["status"] == "ready"}
            order = [seat for seat in seats(conn, fresh) if seat["username"] in ready]
        closed = ending.refusal(sim_state.load(fresh))
        if closed:
            return {"refusal": closed}
        sync_seats(adventure_id)
        rows: list[dict] = []
        photos: list[dict] = []
        elapsed = 0

        def photo() -> dict:
            """As fotos de cada passo viram uma: antes do primeiro, depois do último."""
            cards: dict = {}
            for item in photos:
                for card_id, previous in (item.get("cards") or {}).items():
                    cards.setdefault(card_id, previous)
            return {"before": photos[0]["before"], "after": photos[-1].get("after"), "cards": cards}

        for seat in order:
            item = ready[seat["username"]]
            if item["type"] not in ("do", "say"):
                continue  # `story` é prosa do jogador: entra no texto, sem mecânica
            with db.session() as conn:
                current = db.get_adventure(conn, adventure_id) or fresh
            acting = {**player_action, "type": item["type"], "actor": seat["username"],
                      "text": game_engine._format_player_text(item["type"], item["text"])}
            try:
                outcome = sim_engine.run_turn(
                    adventure_id, current, acting, actions, seat["username"], llm_cfg, cfg,
                    transport, cancel=cancel, elapsed=elapsed)
            except BaseException:
                # Cancelou no meio da rodada: o que os anteriores já mudaram volta.
                if photos and "before" in photos[0]:
                    with game_engine.appending(adventure_id) as conn:
                        db.set_action_rules(conn, action_id, photo())
                        sim_engine.revert(conn, adventure_id, action_id)
                raise
            if outcome is None:
                continue
            if outcome.get("refusal"):
                with db.session() as conn:
                    now_state = sim_state.load(db.get_adventure(conn, adventure_id) or {})
                if ending.ended(now_state):
                    break  # a mesa acabou num passo anterior desta rodada
                rows.append({**seat, "type": item["type"], "refused": outcome["refusal"]})
                continue
            payload = outcome.get("resolution") or {}
            with db.session() as conn:
                photos.append(db.get_action_rules(conn, action_id) or {})
            rows.append({**seat, "type": item["type"], "payload": payload})
            spent = payload.get("time") if isinstance(payload.get("time"), dict) else {}
            elapsed += int(spent.get("minutes") or 0)
        if not rows:
            return None
        refused = [row for row in rows if row.get("refused")]
        if len(refused) == len(order):
            # Ninguém pôde agir: a rodada volta aberta e cada um corrige a sua intenção.
            return {"refusal": " ".join(f"{row['character']}: {row['refused']}" for row in refused)}
        merged = merge_resolutions(
            rows, pack=str(sim_state.load(fresh).get("pack") or ""),
            number=int((rnd or {}).get("number") or 0))
        stored: dict = {"resolution": merged, "actor_key": sim_state.actor_key(user), "coop": True}
        if photos and "before" in photos[0]:
            stored.update(photo())
        with game_engine.appending(adventure_id) as conn:
            db.set_action_rules(conn, action_id, stored)
        return {"resolution": merged}
    return run


# ------------------------------------------------------------------ desfazer
def require_undo(conn: sqlite3.Connection, adv: dict, user: str) -> dict | None:
    """Mesa com outros participantes: só o dono (que é o mestre, quando há) desfaz.
    Devolve a última rodada narrada, para `after_undo` reabri-la se o turno dela sair."""
    if len(db.adventure_participants(conn, adv)) > 1 and not db.is_adventure_owner(adv, user):
        raise GameError(403, "forbidden", "Só o dono da mesa pode desfazer um turno compartilhado.")
    return last_resolved(conn, adv["id"])


def after_undo(adventure_id: str, last: dict | None, removed_ids: list[int]) -> bool:
    """O turno desfeito era o da última rodada: ela volta aberta com as intenções de
    antes, e a rodada seguinte (aberta em cima da narração que sumiu) é descartada."""
    if not last or last.get("action_id") is None or int(last["action_id"]) not in removed_ids:
        return False
    with db.session() as conn:
        live = _live_round(conn, adventure_id)
        if live is not None:
            if live["status"] != "open":
                return False
            conn.execute("DELETE FROM coop_rounds WHERE id=?", (live["id"],))
        ready = conn.execute(
            "SELECT 1 FROM coop_intents WHERE round_id=? AND status='ready' LIMIT 1",
            (last["id"],)).fetchone()
        conn.execute(
            "UPDATE coop_rounds SET status='open', resolver='', started_at=NULL, resolved_at=NULL,"
            " action_id=NULL, timer_started_at=?, timer_paused_at=NULL WHERE id=? AND status='resolved'",
            (_iso(_now()) if ready else None, last["id"]))
    return True


# ------------------------------------------------------------- vez (turno)
def _label(conn: sqlite3.Connection, adventure_id: str, username: str) -> str:
    card = db.player_character(conn, adventure_id, username) if username else None
    return ((card or {}).get("title") or "").strip() or username or "—"


def turn_view(conn: sqlite3.Connection, adv: dict, user: str) -> dict | None:
    if not adv.get("turn_mode"):
        return None
    cfg = table_config(conn, adv["id"])
    holder = adv.get("turn_user") or ""
    row = conn.execute("SELECT turn_seen_user, turn_since FROM coop_tables WHERE adventure_id=?",
                       (adv["id"],)).fetchone()
    since = _parse(row["turn_since"]) if row and row["turn_seen_user"] == holder else None
    remaining = None
    if cfg["turn_timeout_s"] and since is not None:
        left = cfg["turn_timeout_s"] - (_now() - since).total_seconds()
        remaining = max(0, int(left + 0.999))
    return {
        "user": holder, "character": _label(conn, adv["id"], holder),
        "timeout_s": cfg["turn_timeout_s"], "remaining_s": remaining,
        "can_skip": db.is_adventure_owner(adv, user)
        and len(db.adventure_participants(conn, adv)) > 1,
    }


def skip_turn(conn: sqlite3.Connection, adv: dict, *, by: str, reason: str) -> dict:
    """Passa a vez adiante sem ação. Fica visível: evento `turn_changed` com
    `skipped` e uma linha de sistema no chat da mesa."""
    from app import events, game_engine
    if not adv.get("turn_mode"):
        raise GameError.conflict("turn_mode_off", "o jogo por turno está desligado")
    if game_engine.is_generation_active(adv["id"]):
        raise GameError.conflict("generation_in_progress", "espere a narração terminar")
    previous = adv.get("turn_user") or ""
    new_user = db.advance_turn(conn, adv)
    if not new_user or new_user == previous:
        raise GameError.conflict("nobody_else", "não há outro jogador para receber a vez")
    _ensure_row(conn, adv["id"])
    conn.execute("UPDATE coop_tables SET turn_seen_user=?, turn_since=? WHERE adventure_id=?",
                 (new_user, _iso(_now()), adv["id"]))
    why = "tempo esgotado" if reason == "timeout" else "pelo dono da mesa"
    text = (f"Vez pulada: {_label(conn, adv['id'], previous)} ({why}). "
            f"Agora é a vez de {_label(conn, adv['id'], new_user)}.")
    system_message(conn, adv["id"], text)
    payload = {"turn_user": new_user, "skipped": previous, "reason": reason, "text": text}
    events.record(conn, adv["id"], "turn_changed", payload, actor=by)
    return payload


def watch_turn(conn: sqlite3.Connection, adv: dict) -> dict | None:
    """Chamado em cada leitura da mesa: marca quando a vez começou e, com tempo
    da vez ligado, pula quem estourou. Devolve o pulo, se houve."""
    if not adv.get("turn_mode"):
        return None
    cfg = table_config(conn, adv["id"])
    holder = adv.get("turn_user") or ""
    if not cfg["turn_timeout_s"] or not holder or len(db.adventure_participants(conn, adv)) < 2:
        return None
    from app import game_engine
    row = conn.execute("SELECT turn_seen_user, turn_since FROM coop_tables WHERE adventure_id=?",
                       (adv["id"],)).fetchone()
    since = _parse(row["turn_since"]) if row and row["turn_seen_user"] == holder else None
    if since is None or game_engine.is_generation_active(adv["id"]):
        # Vez nova (ou narração em curso): o tempo conta a partir de agora.
        _ensure_row(conn, adv["id"])
        conn.execute("UPDATE coop_tables SET turn_seen_user=?, turn_since=? WHERE adventure_id=?",
                     (holder, _iso(_now()), adv["id"]))
        return None
    if (_now() - since).total_seconds() < cfg["turn_timeout_s"]:
        return None
    return skip_turn(conn, adv, by="", reason="timeout")


# ----------------------------------------------------------- fala de NPC
def npc_line_text(npc: str, text: str, *, in_round: bool = False) -> str:
    """Fala que o mestre deu a um NPC, atribuída a ele."""
    clean = " ".join((text or "").split())
    if in_round:
        return f'> {npc} (NPC) says "{clean}"'
    return f"{npc}: “{clean}”"


def _npc_cards(conn: sqlite3.Connection, adventure_id: str) -> list[dict]:
    from app import npc_assets
    out = []
    for card in db.list_cards(conn, adventure_id):
        if (card.get("type") or "") != "character" or card.get("player_username"):
            continue
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        if sheet.get("status") in ("dead", "missing"):
            continue
        out.append(card)
    return out


def scene_cast(conn: sqlite3.Connection, adventure_id: str, limit: int = 12) -> list[dict]:
    """NPCs para o mestre dar voz: os citados na cena recente; sem nenhum, os vivos."""
    from app import npc_bonds
    cards = _npc_cards(conn, adventure_id)
    recent = "\n".join((row.get("text") or "") for row in db.list_actions(conn, adventure_id)[-3:])
    cited = npc_bonds.characters_in_text(cards, recent)
    rows = cited or cards
    return [{"id": card["id"], "title": (card.get("title") or "").strip()}
            for card in rows[:limit] if (card.get("title") or "").strip()]


def npc_for_line(conn: sqlite3.Connection, adventure_id: str, npc_id: str, text: str) -> tuple[str, str]:
    """Valida a fala: NPC vivo da aventura (nunca personagem de jogador) e texto curto."""
    clean = " ".join((text or "").split())
    if not clean:
        raise GameError.bad_request("empty_line", "escreva a fala do NPC")
    if len(clean) > MAX_NPC_LINE:
        raise GameError.bad_request("line_too_long", f"até {MAX_NPC_LINE} caracteres")
    card = next((row for row in _npc_cards(conn, adventure_id) if str(row["id"]) == str(npc_id)), None)
    if card is None:
        raise GameError.not_found("NPC não encontrado nesta aventura")
    return (card.get("title") or "").strip(), clean


def add_npc_line(conn: sqlite3.Connection, adventure_id: str, npc_id: str, text: str) -> dict:
    """Rodada aberta: a fala entra no texto da rodada, como fala daquele NPC."""
    name, clean = npc_for_line(conn, adventure_id, npc_id, text)
    rnd = current_round(conn, adventure_id)
    if rnd["status"] != "open":
        raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    lines = rnd["npc_lines"]
    if len(lines) >= MAX_NPC_LINES:
        raise GameError.conflict("too_many_lines", f"até {MAX_NPC_LINES} falas de NPC por rodada")
    lines.append({"npc": name, "text": clean})
    conn.execute("UPDATE coop_rounds SET npc_lines=? WHERE id=?",
                 (json.dumps(lines, ensure_ascii=False), rnd["id"]))
    return get_round(conn, rnd["id"])


def remove_npc_line(conn: sqlite3.Connection, adventure_id: str, index: int) -> dict:
    rnd = current_round(conn, adventure_id)
    if rnd["status"] != "open":
        raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    lines = rnd["npc_lines"]
    if not 0 <= index < len(lines):
        raise GameError.not_found("fala não encontrada")
    del lines[index]
    conn.execute("UPDATE coop_rounds SET npc_lines=? WHERE id=?",
                 (json.dumps(lines, ensure_ascii=False), rnd["id"]))
    return get_round(conn, rnd["id"])


# --------------------------------------------------------------------- chat
def _chat_dict(row: sqlite3.Row) -> dict:
    deleted = bool(row["deleted_at"])
    return {"id": int(row["id"]), "username": row["username"],
            "text": "" if deleted else row["text"],
            "client_id": row["client_id"], "created_at": row["created_at"],
            "kind": row["kind"] or "chat", "to_user": row["to_user"] or "",
            "reply_to": int(row["reply_to"]) if row["reply_to"] is not None else None,
            "edited": bool(row["edited_at"]) and not deleted, "deleted": deleted}


def _chat_text(text: str) -> str:
    text = (text or "").strip()
    if not text:
        raise GameError.bad_request("empty_message", "mensagem vazia")
    if len(text) > MAX_CHAT:
        raise GameError.bad_request("message_too_long", f"até {MAX_CHAT} caracteres")
    return text


def _visible_sql(viewer: str | None) -> tuple[str, tuple]:
    """Sussurro só aparece para quem mandou e para quem recebeu."""
    if viewer is None:
        return "", ()
    return " AND (to_user='' OR to_user=? OR username=?)", (viewer, viewer)


def chat_rev(conn: sqlite3.Connection, adventure_id: str) -> int:
    row = conn.execute("SELECT chat_rev FROM coop_tables WHERE adventure_id=?",
                       (adventure_id,)).fetchone()
    return int(row["chat_rev"]) if row else 0


def _bump_chat(conn: sqlite3.Connection, adventure_id: str) -> None:
    """Edição e exclusão mudam mensagens antigas: os clientes releem a lista."""
    _ensure_row(conn, adventure_id)
    conn.execute("UPDATE coop_tables SET chat_rev=chat_rev+1 WHERE adventure_id=?", (adventure_id,))


def post_chat(conn: sqlite3.Connection, adventure_id: str, user: str, text: str,
              client_id: str, *, to_user: str = "", reply_to: int | None = None,
              participants: list[str] | None = None) -> dict:
    text = _chat_text(text)
    to_user = (to_user or "").strip()
    if to_user:
        if to_user == user:
            raise GameError.bad_request("whisper_self", "o sussurro é para outra pessoa da mesa")
        if participants is not None and to_user not in participants:
            raise GameError.not_found("essa pessoa não está na mesa")
    if reply_to is not None:
        sql, args = _visible_sql(user)
        target = conn.execute(
            "SELECT id FROM coop_chat WHERE id=? AND adventure_id=?" + sql,
            (int(reply_to), adventure_id, *args)).fetchone()
        if target is None:
            raise GameError.not_found("mensagem respondida não encontrada")
    client_id = (client_id or "").strip()[:80] or db.new_id()
    conn.execute(
        "INSERT OR IGNORE INTO coop_chat(adventure_id, username, client_id, text, created_at,"
        " to_user, reply_to) VALUES(?,?,?,?,?,?,?)",
        (adventure_id, user, client_id, text, db.utcnow(), to_user, reply_to))
    row = conn.execute(
        "SELECT * FROM coop_chat WHERE adventure_id=? AND username=? AND client_id=?",
        (adventure_id, user, client_id)).fetchone()
    return _chat_dict(row)


def system_message(conn: sqlite3.Connection, adventure_id: str, text: str) -> dict:
    """Linha de sistema no chat da mesa (vez pulada, personagem morto)."""
    client_id = db.new_id()
    conn.execute(
        "INSERT INTO coop_chat(adventure_id, username, client_id, text, created_at, kind)"
        " VALUES(?,?,?,?,?,'system')", (adventure_id, "", client_id, text[:MAX_CHAT], db.utcnow()))
    row = conn.execute(
        "SELECT * FROM coop_chat WHERE adventure_id=? AND username='' AND client_id=?",
        (adventure_id, client_id)).fetchone()
    return _chat_dict(row)


def _own_message(conn: sqlite3.Connection, adventure_id: str, user: str, message_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM coop_chat WHERE id=? AND adventure_id=?",
                       (int(message_id), adventure_id)).fetchone()
    if row is None or row["deleted_at"] or (row["kind"] or "chat") != "chat":
        raise GameError.not_found("mensagem não encontrada")
    if row["username"] != user:
        raise GameError(403, "forbidden", "você só edita ou apaga as suas mensagens")
    return row


def edit_chat(conn: sqlite3.Connection, adventure_id: str, user: str, message_id: int,
              text: str) -> dict:
    text = _chat_text(text)
    row = _own_message(conn, adventure_id, user, message_id)
    if row["text"] != text:
        conn.execute("UPDATE coop_chat SET text=?, edited_at=? WHERE id=?",
                     (text, db.utcnow(), int(message_id)))
        _bump_chat(conn, adventure_id)
    return _chat_dict(conn.execute("SELECT * FROM coop_chat WHERE id=?", (int(message_id),)).fetchone())


def delete_chat(conn: sqlite3.Connection, adventure_id: str, user: str, message_id: int) -> dict:
    _own_message(conn, adventure_id, user, message_id)
    conn.execute("UPDATE coop_chat SET text='', deleted_at=? WHERE id=?",
                 (db.utcnow(), int(message_id)))
    _bump_chat(conn, adventure_id)
    return _chat_dict(conn.execute("SELECT * FROM coop_chat WHERE id=?", (int(message_id),)).fetchone())


def list_chat(conn: sqlite3.Connection, adventure_id: str, after: int = 0,
              limit: int = 100, *, viewer: str | None = None) -> list[dict]:
    sql, args = _visible_sql(viewer)
    if after:
        rows = conn.execute(
            "SELECT * FROM coop_chat WHERE adventure_id=? AND id>?" + sql + " ORDER BY id LIMIT ?",
            (adventure_id, after, *args, limit)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM (SELECT * FROM coop_chat WHERE adventure_id=?" + sql +
            " ORDER BY id DESC LIMIT ?) ORDER BY id", (adventure_id, *args, limit)).fetchall()
    return [_chat_dict(row) for row in rows]


# ------------------------------------------------------------------ convite
def create_invite(conn: sqlite3.Connection, adventure_id: str, user: str) -> dict:
    code = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(8))
    now = datetime.now(timezone.utc)
    expires = (now + timedelta(hours=INVITE_TTL_H)).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    conn.execute(
        "INSERT INTO coop_invites(code, adventure_id, created_by, created_at, expires_at)"
        " VALUES(?,?,?,?,?)", (code, adventure_id, user, db.utcnow(), expires))
    return {"code": code, "expires_at": expires}


def list_invites(conn: sqlite3.Connection, adventure_id: str) -> list[dict]:
    now = db.utcnow()
    rows = conn.execute(
        "SELECT code, expires_at FROM coop_invites WHERE adventure_id=?"
        " AND revoked_at IS NULL AND expires_at>? ORDER BY created_at",
        (adventure_id, now)).fetchall()
    return [{"code": row["code"], "expires_at": row["expires_at"]} for row in rows]


def revoke_invite(conn: sqlite3.Connection, adventure_id: str, code: str) -> bool:
    cur = conn.execute(
        "UPDATE coop_invites SET revoked_at=? WHERE code=? AND adventure_id=?"
        " AND revoked_at IS NULL", (db.utcnow(), code.strip().upper(), adventure_id))
    return cur.rowcount == 1


def redeem_invite(conn: sqlite3.Connection, code: str) -> str:
    """Código válido → adventure_id. Inválido, revogado e vencido dão o mesmo 404."""
    row = conn.execute(
        "SELECT * FROM coop_invites WHERE code=?", ((code or "").strip().upper(),)).fetchone()
    if row is None or row["revoked_at"] or row["expires_at"] <= db.utcnow():
        raise GameError(404, "invite_not_found", "convite inválido ou vencido")
    return row["adventure_id"]


def invited_adventure(conn: sqlite3.Connection, code: str) -> dict:
    adv = db.get_adventure(conn, redeem_invite(conn, code))
    if adv is None:
        raise GameError(404, "invite_not_found", "convite inválido ou vencido")
    return adv


def invite_preview(conn: sqlite3.Connection, code: str, user: str) -> dict:
    """O que quem tem o código vê antes de entrar: nome da mesa, lugares e se dá
    para trazer um herói salvo. Nada da história."""
    from app import saved_heroes
    from app.sim import premade, state as sim_state
    adv = invited_adventure(conn, code)
    sim = sim_state.load(adv)
    players = len(db.adventure_participants(conn, adv))
    limit = table_config(conn, adv["id"])["max_seats"]
    joined = db.can_access_adventure(conn, adv, user)
    return {
        "title": adv.get("title") or "", "owner": adv.get("owner") or "",
        "players": players, "max_seats": limit, "full": not joined and players >= limit,
        "joined": joined,
        "needs_character": db.player_character(conn, adv["id"], user) is None,
        "heroes_allowed": premade.custom_allowed(sim),
        "hero_carry": saved_heroes.carry_allowed(sim),
    }


# ------------------------------------------------------------------ entrada
HERO_KEPT = "Você já tem personagem nesta mesa; o herói não foi usado."


def enter(conn: sqlite3.Connection, adv: dict, user: str, *, hero_id: str = "") -> dict:
    """Inclui `user` na mesa (se ainda não está e há lugar) e, com `hero_id`,
    põe o herói salvo dele como personagem.

    O herói só entra para quem ainda não tem personagem na mesa: a ficha que o
    jogador já montou ali nunca é trocada pela entrada. Herói de outra conta,
    ou recusado pelo mundo, levanta erro, e a transação de quem chama desfaz
    a entrada junto.
    """
    from app import events, saved_heroes
    adventure_id = adv["id"]
    # Herói de outra conta (ou apagado) é 404 antes de qualquer mudança na mesa.
    hero = saved_heroes.get(conn, user, hero_id) if hero_id else None
    already = db.can_access_adventure(conn, adv, user)
    if not already:
        require_seat(conn, adv)
        try:
            db.share_adventure(conn, adventure_id, user)
        except sqlite3.IntegrityError as exc:
            if "FOREIGN KEY" in str(exc):
                raise GameError(403, "forbidden", "só contas deste servidor entram na mesa") from exc
            already = True
        else:
            events.record(conn, adventure_id, "sharing_changed",
                          {"username": user, "shared": True}, actor=user)
    out: dict = {"adventure_id": adventure_id, "joined": not already}
    if hero is not None:
        if db.player_character(conn, adventure_id, user) is not None:
            out["hero"] = {"applied": False, "name": hero["name"], "carried": False,
                           "message": HERO_KEPT}
        else:
            placed = saved_heroes.place(conn, adventure_id, user, hero_id)
            out["hero"] = {"applied": True, "name": placed["card"].get("title") or hero["name"],
                           "carried": placed["carried"], "message": ""}
    out["needs_character"] = db.player_character(conn, adventure_id, user) is None
    return out


def join_table(adventure_id: str, user: str, *, hero_id: str = "", gate) -> dict:
    """Entrada completa numa transação só, sob o lock de escrita da aventura
    (o herói mexe no estado do motor, que a narração também grava).

    `gate(conn)` confere o direito de entrar (convite válido, mesa aberta) e
    devolve a aventura, ou levanta o erro de quem não pode.
    """
    from app import events, game_engine
    with game_engine.appending(adventure_id) as conn:
        result = enter(conn, gate(conn), user, hero_id=hero_id)
    if (result.get("hero") or {}).get("applied"):
        events.publish(adventure_id, "character_changed", {"username": user})
        notify(adventure_id, user)
    return result
