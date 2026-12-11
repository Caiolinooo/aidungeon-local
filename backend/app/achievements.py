"""Conquistas do jogador, tiradas do que o banco já guarda. Nada é gravado.

Cada conquista olha só para o que é do próprio jogador: aventuras de que ele é
dono ou participante, o personagem dele em cada uma, as ações que ele mandou e
os mundos (cenários) que criou. Admin não herda as aventuras dos outros aqui.
"""

from __future__ import annotations

import json
import sqlite3

from app import db

TURNS_TARGET = 100
LEVEL_TARGET = 5

CATALOG = (
    {"id": "first_quest", "title": "Primeira missão",
     "description": "Conclua uma missão em qualquer aventura.", "target": 1},
    {"id": "level_5", "title": "Veterano",
     "description": f"Leve um personagem ao nível {LEVEL_TARGET}.", "target": LEVEL_TARGET},
    {"id": "first_coop_round", "title": "Mesa cheia",
     "description": "Jogue uma rodada cooperativa até a narração.", "target": 1},
    {"id": "hundred_turns", "title": "Cem turnos",
     "description": f"Mande {TURNS_TARGET} ações em suas aventuras.", "target": TURNS_TARGET},
    {"id": "first_world", "title": "Criador de mundos",
     "description": "Crie seu primeiro mundo.", "target": 1},
)


def _sim_states(conn: sqlite3.Connection, user: str) -> list[dict]:
    """`sim_state` das aventuras em que o jogador é dono ou participante."""
    rows = conn.execute(
        "SELECT sim_state, owner FROM adventures WHERE owner=? OR id IN "
        "(SELECT adventure_id FROM adventure_shares WHERE username=?)",
        (user, user),
    ).fetchall()
    out = []
    for row in rows:
        raw = row["sim_state"]
        try:
            data = json.loads(raw) if isinstance(raw, str) and raw else raw
        except ValueError:
            continue
        if isinstance(data, dict):
            out.append({**data, "_owned": row["owner"] == user})
    return out


def _quests_done(sims: list[dict], user: str) -> int:
    total = 0
    for sim in sims:
        for quest in sim.get("quests") or []:
            if not isinstance(quest, dict) or quest.get("status") != "completed":
                continue
            # Objetivo pessoal de outro jogador não conta para este.
            if quest.get("personal") and quest.get("owner_user") != user:
                continue
            total += 1
    return total


def _best_level(sims: list[dict], user: str) -> int:
    best = 0
    for sim in sims:
        actors = sim.get("actors") if isinstance(sim.get("actors"), dict) else {}
        # "_solo" é a ficha de quem joga sem login: só vale na aventura que é dele.
        keys = (user, "_solo") if sim.get("_owned") else (user,)
        for key in keys:
            actor = actors.get(key)
            if not isinstance(actor, dict):
                continue
            try:
                best = max(best, int(actor.get("level") or 1))
            except (TypeError, ValueError):
                continue
    return best


def _count(conn: sqlite3.Connection, sql: str, params: tuple) -> int:
    try:
        row = conn.execute(sql, params).fetchone()
    except sqlite3.OperationalError:
        # Banco antigo sem a tabela (mesa cooperativa): a conquista fica em zero.
        return 0
    return int(row[0] or 0) if row else 0


def progress(conn: sqlite3.Connection, user: str) -> dict[str, int]:
    """Quanto o jogador já andou em cada conquista."""
    sims = _sim_states(conn, user)
    marks = ",".join("?" for _ in db.PLAYER_TYPES)
    return {
        "first_quest": _quests_done(sims, user),
        "level_5": _best_level(sims, user),
        "first_coop_round": _count(
            conn,
            "SELECT COUNT(*) FROM coop_intents i JOIN coop_rounds r ON r.id=i.round_id "
            "WHERE i.username=? AND i.status='ready' AND r.status='resolved'", (user,)),
        "hundred_turns": _count(
            conn,
            f"SELECT COUNT(*) FROM actions a JOIN adventures v ON v.id=a.adventure_id "
            f"WHERE a.type IN ({marks}) AND (a.actor=? OR (COALESCE(a.actor,'')='' AND v.owner=?))",
            (*db.PLAYER_TYPES, user, user)),
        "first_world": _count(conn, "SELECT COUNT(*) FROM scenarios WHERE owner=?", (user,)),
    }


def for_user(conn: sqlite3.Connection, user: str) -> dict:
    """{achievements: [{id, title, description, unlocked, progress}], unlocked, total}."""
    done = progress(conn, user) if user else {}
    rows = []
    for item in CATALOG:
        value = min(int(done.get(item["id"]) or 0), item["target"])
        rows.append({
            "id": item["id"], "title": item["title"], "description": item["description"],
            "unlocked": value >= item["target"],
            "progress": {"value": value, "target": item["target"]},
        })
    return {"achievements": rows, "unlocked": sum(1 for row in rows if row["unlocked"]), "total": len(rows)}
