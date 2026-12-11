"""Tempo autônomo do Modo Vida: lease, ticks idempotentes e worker sem LLM."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import random
import threading
import time

from app import db, events
from app.errors import GameError
from app.sim import ending, life, state, survival, triggers

log = logging.getLogger("aidungeon.sim.runtime")

DEFAULT_SPEED = 1
SPEEDS = (1, 4, 20)
BASE_TICK_MINUTES = 1
LEASE_SECONDS = 30.0
WORKER_INTERVAL = 1.0
# Histórico de ticks por aventura (o replay só precisa dos recentes) e quantas
# atividades de NPC vão no payload (o feed mostra 3).
KEEP_TICKS = 300
PAYLOAD_ACTIVITIES = 5
# Chave que nunca está em `actors` (`state.actor_key` nunca devolve ""):
# o tempo automático sem card do dono não anda corpo nenhum nem cria actor.
_NOBODY = ""
_WAKEUP = threading.Event()


def get_playback(conn, adventure_id: str) -> dict:
    row = conn.execute(
        "SELECT running, speed FROM sim_runtime WHERE adventure_id=?", (adventure_id,)
    ).fetchone()
    if row is None:
        return {"running": False, "speed": DEFAULT_SPEED}
    speed = int(row["speed"] or DEFAULT_SPEED)
    return {
        "running": bool(row["running"]),
        "speed": speed if speed in SPEEDS else DEFAULT_SPEED,
    }


def set_playback(conn, adventure_id: str, running: bool,
                 speed: int | None = None) -> dict:
    current = get_playback(conn, adventure_id)
    selected = current["speed"] if speed is None else int(speed)
    if selected not in SPEEDS:
        raise GameError(422, "invalid_speed", "A velocidade deve ser 1, 4 ou 20.")
    conn.execute(
        """INSERT INTO sim_runtime(adventure_id, running, speed, updated_at)
           VALUES(?,?,?,?)
           ON CONFLICT(adventure_id) DO UPDATE SET
             running=excluded.running, speed=excluded.speed, updated_at=excluded.updated_at""",
        (adventure_id, int(bool(running)), selected, db.utcnow()),
    )
    _WAKEUP.set()
    return {"running": bool(running), "speed": selected}


def _stored_tick(row: dict | None) -> dict | None:
    if row is None:
        return None
    payload = json.loads(row["payload"] or "{}")
    return {**payload, "replayed": True}


def _tick_row(conn, adventure_id: str, tick_id: str):
    return conn.execute(
        "SELECT payload FROM sim_ticks WHERE adventure_id=? AND tick_id=?",
        (adventure_id, tick_id),
    ).fetchone()


def _release_lease(adventure_id: str, tick_id: str, owner: str) -> None:
    try:
        with db.session() as conn:
            conn.execute(
                """UPDATE sim_runtime SET lease_owner='', lease_until=0, updated_at=?
                   WHERE adventure_id=? AND active_tick_id=? AND lease_owner=?""",
                (db.utcnow(), adventure_id, tick_id, owner),
            )
    except Exception:
        log.exception("sim runtime: falha ao liberar lease (%s)", adventure_id)


def _hold_off_death(sim: dict, actor: dict | None) -> tuple[bool, list[str]]:
    """Trava sede e fome uma hora antes do prazo letal. Devolve (risco, avisos).

    Risco: a privação passou de dois terços do prazo (ou ficou travada).
    """
    if not isinstance(actor, dict) or actor.get("dead"):
        return False, []
    cfg = survival.settings(sim)
    deprivation = actor.get("deprivation")
    if not cfg["enabled"] or not isinstance(deprivation, dict):
        return False, []
    limits = survival._limits(cfg)
    danger = False
    for need in ("sede", "fome"):
        deadline = float(limits[need][4])
        try:
            hours = float(deprivation.get(need) or 0)
        except (TypeError, ValueError):
            hours = 0.0
        if hours > deadline - 1:
            hours = deprivation[need] = max(0.0, deadline - 1)
            danger = True
        if hours > deadline * survival.DANGER:
            danger = True
    if not danger:
        return False, []
    return True, survival.warnings(actor.get("needs"), deprivation, cfg, actor.get("nature"))


def _prune_ticks(conn, adventure_id: str) -> None:
    """Só os `KEEP_TICKS` ticks mais recentes da aventura ficam no banco."""
    row = conn.execute(
        "SELECT rowid FROM sim_ticks WHERE adventure_id=? ORDER BY rowid DESC LIMIT 1 OFFSET ?",
        (adventure_id, KEEP_TICKS),
    ).fetchone()
    if row is not None:
        conn.execute("DELETE FROM sim_ticks WHERE adventure_id=? AND rowid<=?",
                     (adventure_id, row[0]))


def run_tick(adventure_id: str, minutes: int | None = None, *,
             tick_id: str | None = None, require_running: bool = False,
             source: str = "auto", lease_seconds: float = LEASE_SECONDS) -> dict:
    """Executa um tick sob lease. Reusar `tick_id` nunca repete seus efeitos."""
    from app import game_engine

    owner = db.new_id()
    now = time.time()
    with game_engine.appending(adventure_id) as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if adventure is None:
            raise GameError(404, "not_found", "Aventura não encontrada.")
        sim = state.load(adventure)
        life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
        if not life_state or not life.world_on(sim):
            raise GameError(409, "life_disabled", "A vida do mundo está desligada nesta aventura.")
        playback = get_playback(conn, adventure_id)
        if ending.ended(sim):
            # Aventura encerrada: o mundo para e o tempo automático desliga.
            if playback["running"]:
                set_playback(conn, adventure_id, False)
            return {"skipped": "ended", "replayed": False}
        if require_running and not playback["running"]:
            return {"skipped": "paused", "replayed": False}
        if tick_id:
            replay = _stored_tick(_tick_row(conn, adventure_id, tick_id))
            if replay is not None:
                return replay
        conn.execute(
            "INSERT OR IGNORE INTO sim_runtime(adventure_id, updated_at) VALUES(?,?)",
            (adventure_id, db.utcnow()),
        )
        runtime = conn.execute(
            "SELECT * FROM sim_runtime WHERE adventure_id=?", (adventure_id,)
        ).fetchone()
        active = str(runtime["active_tick_id"] or "")
        leased_until = float(runtime["lease_until"] or 0)
        if active and leased_until > now:
            return {"skipped": "leased", "tick_id": active, "replayed": False}
        if tick_id is None:
            if active:
                tick_id = active
            else:
                sequence = int(runtime["tick_seq"] or 0) + 1
                tick_id = f"{adventure_id}:{sequence}"
        elif active and active != tick_id:
            tick_id = active
        selected_minutes = (
            BASE_TICK_MINUTES * playback["speed"] if minutes is None else int(minutes)
        )
        if selected_minutes < 1:
            raise ValueError("minutes deve ser positivo.")
        cur = conn.execute(
            """UPDATE sim_runtime SET
                 tick_seq=CASE WHEN active_tick_id='' THEN tick_seq+1 ELSE tick_seq END,
                 active_tick_id=?, lease_owner=?, lease_until=?, updated_at=?
               WHERE adventure_id=? AND
                 (active_tick_id=? OR active_tick_id='' OR lease_until<=?)""",
            (tick_id, owner, now + max(1.0, float(lease_seconds)), db.utcnow(),
             adventure_id, active, now),
        )
        if cur.rowcount != 1:
            return {"skipped": "leased", "replayed": False}

    created = None
    try:
        with game_engine.appending(adventure_id) as conn:
            replay = _stored_tick(_tick_row(conn, adventure_id, tick_id))
            if replay is not None:
                return replay
            adventure = db.get_adventure(conn, adventure_id)
            sim = state.load(adventure)
            life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
            if not life_state or not life.world_on(sim):
                raise GameError(409, "life_disabled", "A vida do mundo está desligada nesta aventura.")
            if ending.ended(sim):
                # Encerrou entre o lease e aqui: solta o lease e para.
                conn.execute(
                    """UPDATE sim_runtime SET running=0, active_tick_id='', lease_owner='',
                         lease_until=0, updated_at=?
                       WHERE adventure_id=? AND active_tick_id=? AND lease_owner=?""",
                    (db.utcnow(), adventure_id, tick_id, owner),
                )
                return {"skipped": "ended", "replayed": False}
            day = max(1, int(life_state.get("day") or 1))
            minute = int(life_state.get("minute") or 0)
            claimed = conn.execute(
                """INSERT OR IGNORE INTO sim_ticks(
                     adventure_id, tick_id, day, minute, payload, created_at)
                   VALUES(?,?,?,?,?,?)""",
                (adventure_id, tick_id, day, minute, "{}", db.utcnow()),
            )
            if claimed.rowcount != 1:
                return _stored_tick(_tick_row(conn, adventure_id, tick_id))
            cards = db.list_cards(conn, adventure_id)
            owner_name = adventure.get("owner") or ""
            # Só o corpo do dono com personagem anda; sem card, ninguém anda.
            has_body = db.player_character(conn, adventure_id, owner_name) is not None
            actor_key = state.actor_key(owner_name) if has_body else _NOBODY
            digest = hashlib.sha256(f"{adventure_id}:{tick_id}".encode()).digest()
            jumped = life.advance(
                sim, selected_minutes, "other", actor_key, cards,
                random.Random(int.from_bytes(digest[:8], "big")), 0.25,
                locations=life.locations_of(cards),
            )
            life.write_out(conn, adventure_id, jumped, cards=cards, state=sim)
            # Tempo automático não é ação do jogador: nunca mata. A privação
            # para uma hora antes do prazo e o relógio pausa no risco de morte.
            actor = (sim.get("actors") or {}).get(actor_key) if has_body else None
            danger, warnings = _hold_off_death(sim, actor)
            if danger:
                set_playback(conn, adventure_id, False)
            if jumped.get("crossed_midnight"):
                # Decaimento dos sentimentos sem crônica paga (spec 6.12).
                from app import npc_feelings
                npc_feelings.refresh_all(conn, adventure_id, int(jumped.get("now") or 0))
            triggers.refresh(
                conn, adventure_id, sim, user=owner_name, cards=cards,
            )
            db.set_sim_state(conn, adventure_id, sim)
            saved_life = sim["life"]
            activities = [
                {
                    "card_id": card_id,
                    "name": npc.get("name") or "NPC",
                    "activity": npc.get("activity") or "",
                    "place": npc.get("place_name") or npc.get("place") or "",
                    "reason": npc.get("reason") or "",
                    "agenda_next": npc.get("agenda_next") if isinstance(npc.get("agenda_next"), dict) else None,
                }
                for card_id, npc in (saved_life.get("npcs") or {}).items()
                if isinstance(npc, dict)
            ][:PAYLOAD_ACTIVITIES]
            payload = {
                **{field: jumped[field] for field in (
                    "minutes", "from", "to", "day", "crossed_midnight", "reactions", "warnings")},
                "events": len(jumped["events"]),
                "tick_id": tick_id,
                "minute": int(saved_life["minute"]),
                "clock": life.clock(saved_life["minute"]),
                "source": source,
                "activities": activities,
            }
            if danger:
                payload["paused"] = "risco de morte"
                payload["warnings"] = warnings
            conn.execute(
                "UPDATE sim_ticks SET day=?, minute=?, payload=? WHERE adventure_id=? AND tick_id=?",
                (int(saved_life["day"]), int(saved_life["minute"]),
                 json.dumps(payload, ensure_ascii=False), adventure_id, tick_id),
            )
            _prune_ticks(conn, adventure_id)
            created = events.record(
                conn, adventure_id, "life_tick_completed", payload,
                idempotency_key=tick_id,
                sim_day=int(saved_life["day"]), sim_minute=int(saved_life["minute"]),
            )
            conn.execute(
                """UPDATE sim_runtime SET active_tick_id='', lease_owner='',
                     lease_until=0, last_tick_real=?, updated_at=?
                   WHERE adventure_id=? AND active_tick_id=? AND lease_owner=?""",
                (time.time(), db.utcnow(), adventure_id, tick_id, owner),
            )
    except Exception:
        _release_lease(adventure_id, tick_id, owner)
        raise

    events.publish(created)
    events.publish(adventure_id, "sim_changed", {"tick_id": tick_id})
    return {**payload, "replayed": False}


def catch_up(adventure_id: str, minutes: int = 24 * 60, *, key: str = "catchup") -> dict:
    """Recupera minutos lógicos em fatias de uma hora. A mesma chave não aplica duas vezes.

    Não chama o LLM. O teto é 24 horas lógicas. O worker usa isto depois de
    um buraco no relógio real, com chave presa ao instante do último tick.
    """
    minutes = max(0, min(24 * 60, int(minutes)))
    safe = "".join(ch for ch in str(key) if ch.isalnum() or ch in ":-_")[:80] or "catchup"
    offset = 0
    applied = 0
    replayed = 0
    while offset < minutes:
        slice_min = min(60, minutes - offset)
        result = run_tick(
            adventure_id, slice_min, tick_id=f"{safe}:{offset}", source="catchup",
        )
        if result.get("skipped") == "ended":
            break
        if result.get("replayed"):
            replayed += 1
        elif not result.get("skipped"):
            applied += 1
        offset += slice_min
    return {"minutes": minutes, "applied": applied, "replayed": replayed, "key": safe}


def _catch_up_downtime(adventure_id: str) -> None:
    with db.session() as conn:
        row = conn.execute(
            "SELECT running, speed, last_tick_real FROM sim_runtime WHERE adventure_id=?",
            (adventure_id,),
        ).fetchone()
    if row is None or not row["running"]:
        return
    last = float(row["last_tick_real"] or 0)
    if last <= 0:
        return
    gap = time.time() - last
    if gap < 5:
        return
    logical = min(24 * 60, int(gap * int(row["speed"] or 1)))
    if logical < 1:
        return
    catch_up(adventure_id, logical, key=f"downtime:{int(last)}")


def run_pending() -> int:
    """Um lote do worker: no máximo um tick por aventura ativa."""
    with db.session() as conn:
        ids = [row["id"] for row in conn.execute(
            "SELECT a.id FROM adventures a JOIN sim_runtime r ON r.adventure_id=a.id "
            "WHERE r.running=1 AND a.deleted_at IS NULL ORDER BY a.id"
        )]
    completed = 0
    for adventure_id in ids:
        try:
            _catch_up_downtime(adventure_id)
            result = run_tick(adventure_id, require_running=True)
            completed += int(not result.get("skipped") and not result.get("replayed"))
        except GameError as exc:
            if exc.code != "life_disabled":
                log.warning("sim runtime: tick recusado (%s): %s", adventure_id, exc.message)
        except Exception:
            log.exception("sim runtime: tick falhou (%s)", adventure_id)
    return completed


async def worker_loop(interval: float = WORKER_INTERVAL) -> None:
    log.info("sim runtime worker iniciado")
    while True:
        try:
            await asyncio.to_thread(run_pending)
        except Exception:
            log.exception("sim runtime worker: erro no ciclo")
        await asyncio.to_thread(_WAKEUP.wait, interval)
        _WAKEUP.clear()


def start_worker(app) -> None:
    from app import jobs

    if not jobs.worker_enabled():
        log.info("sim runtime worker desligado (AIDUNGEON_JOBS_WORKER=0)")
        return
    _WAKEUP.clear()
    app.state.sim_worker = asyncio.create_task(worker_loop())


def stop_worker(app) -> None:
    task = getattr(app.state, "sim_worker", None)
    if task:
        task.cancel()
        _WAKEUP.set()
