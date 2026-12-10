"""Mesa cooperativa: rodada simultânea resolvida por uma só narração.

Ciclo: a rodada aberta recebe no máximo uma intenção por jogador (reenviar
substitui; repetir o mesmo `client_id` devolve a mesma intenção). Quando a
política de ausência deixa, alguém resolve: um UPDATE condicional troca
`open` por `resolving` e só uma requisição ganha. A resolução junta tudo num
único `story` e passa pelo `handle_action` normal, então regras, eventos,
memória e pós-turno são os de sempre e acontecem uma vez. `done` fecha a
rodada e abre a próxima; erro ou cancelamento devolvem a rodada a `open`.

O chat da mesa mora em `coop_chat`: não vira ação, não entra em
`world_events` e nunca chega ao contexto do narrador.
"""

from __future__ import annotations

import secrets
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Iterator

from app import db
from app.errors import GameError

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

_INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_seen_lock = threading.Lock()
_seen: dict[tuple[str, str], float] = {}
_STARTED = time.monotonic()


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


# ------------------------------------------------------------------ config
def table_config(conn: sqlite3.Connection, adventure_id: str) -> dict:
    row = conn.execute(
        "SELECT * FROM coop_tables WHERE adventure_id=?", (adventure_id,)).fetchone()
    if row is None:
        return {"enabled": False, "absence_policy": "wait"}
    return {"enabled": bool(row["enabled"]), "absence_policy": row["absence_policy"]}


def enabled(conn: sqlite3.Connection, adventure_id: str) -> bool:
    return table_config(conn, adventure_id)["enabled"]


def set_config(conn: sqlite3.Connection, adventure_id: str, *, by: str,
               enabled_: bool | None = None, absence_policy: str | None = None) -> dict:
    if absence_policy is not None and absence_policy not in POLICIES:
        raise GameError.bad_request("invalid_policy", "absence_policy must be wait or present")
    current = table_config(conn, adventure_id)
    new_enabled = current["enabled"] if enabled_ is None else bool(enabled_)
    policy = absence_policy or current["absence_policy"]
    if not new_enabled and current["enabled"]:
        live = _live_round(conn, adventure_id)
        if live and live["status"] == "resolving":
            raise GameError.conflict("round_resolving", "a rodada está sendo narrada")
    conn.execute(
        "INSERT INTO coop_tables(adventure_id, enabled, absence_policy, updated_at, updated_by)"
        " VALUES(?,?,?,?,?) ON CONFLICT(adventure_id) DO UPDATE SET"
        " enabled=excluded.enabled, absence_policy=excluded.absence_policy,"
        " updated_at=excluded.updated_at, updated_by=excluded.updated_by",
        (adventure_id, int(new_enabled), policy, db.utcnow(), by),
    )
    return table_config(conn, adventure_id)


def policy_text(policy: str) -> str:
    return POLICIES.get(policy, POLICIES["wait"]).format(grace=ABSENT_AFTER_S)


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
    }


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
    started = datetime.fromisoformat(rnd["started_at"].replace("Z", "+00:00"))
    if datetime.now(timezone.utc) - started < timedelta(seconds=STALE_RESOLVING_S):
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


def seats(conn: sqlite3.Connection, adv: dict) -> list[dict]:
    """Participantes com personagem. Com dm_mode o dono é o mestre e não deve ação."""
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
        out.append({"username": name, "character": chars[name] or name})
    return out


def tally(conn: sqlite3.Connection, adv: dict, rnd: dict) -> dict:
    """Quem está pronto, quem falta e quem foi pulado pela política."""
    policy = table_config(conn, adv["id"])["absence_policy"]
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
        else:
            waiting.append({**row, "returned": state == "returned"})
    return {"ready": ready, "waiting": waiting, "absent": absent, "policy": policy}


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
        raise GameError.bad_request("invalid_action_type", "type must be do, say or story")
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
    if rnd.get("gm_note"):
        lines.append(f"[Mestre: {rnd['gm_note']}]")
    return "\n".join(lines)


def begin(conn: sqlite3.Connection, adv: dict, user: str, round_id: str) -> tuple[dict, str, str]:
    """Trava a rodada para esta requisição. Devolve (rodada, texto, ator)."""
    rnd = get_round(conn, round_id) if round_id else current_round(conn, adv["id"])
    if rnd is None or rnd["adventure_id"] != adv["id"]:
        raise GameError.not_found("round not found")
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
    done = False
    try:
        for event in events:
            if event.get("event") == "done":
                done = True
                player = (event.get("data") or {}).get("player_action") or {}
                action_id = player.get("id")
            yield event
    finally:
        with db.session() as conn:
            if done:
                finish(conn, round_id, action_id)
            else:
                settle(conn, round_id)


# --------------------------------------------------------------------- chat
def _chat_dict(row: sqlite3.Row) -> dict:
    return {"id": int(row["id"]), "username": row["username"], "text": row["text"],
            "client_id": row["client_id"], "created_at": row["created_at"]}


def post_chat(conn: sqlite3.Connection, adventure_id: str, user: str, text: str,
              client_id: str) -> dict:
    text = (text or "").strip()
    if not text:
        raise GameError.bad_request("empty_message", "mensagem vazia")
    if len(text) > MAX_CHAT:
        raise GameError.bad_request("message_too_long", f"até {MAX_CHAT} caracteres")
    client_id = (client_id or "").strip()[:80] or db.new_id()
    conn.execute(
        "INSERT OR IGNORE INTO coop_chat(adventure_id, username, client_id, text, created_at)"
        " VALUES(?,?,?,?,?)", (adventure_id, user, client_id, text, db.utcnow()))
    row = conn.execute(
        "SELECT * FROM coop_chat WHERE adventure_id=? AND username=? AND client_id=?",
        (adventure_id, user, client_id)).fetchone()
    return _chat_dict(row)


def list_chat(conn: sqlite3.Connection, adventure_id: str, after: int = 0,
              limit: int = 100) -> list[dict]:
    if after:
        rows = conn.execute(
            "SELECT * FROM coop_chat WHERE adventure_id=? AND id>? ORDER BY id LIMIT ?",
            (adventure_id, after, limit)).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM (SELECT * FROM coop_chat WHERE adventure_id=?"
            " ORDER BY id DESC LIMIT ?) ORDER BY id", (adventure_id, limit)).fetchall()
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
