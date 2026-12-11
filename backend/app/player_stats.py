"""Atividade de um jogador, para o cartão "Minha atividade" da tela inicial.

Horas são uma estimativa pelos horários das ações: intervalos de até
`SESSION_GAP_MIN` minutos entre ações seguidas da mesma aventura contam como
tempo de jogo; um intervalo maior é uma pausa e não conta.
"""

from __future__ import annotations

from datetime import datetime

from app import db

SESSION_GAP_MIN = 30
_PLAYER_TYPES = ("do", "say", "story")


def _moment(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def played_seconds(stamps: list[str | None]) -> float:
    """Soma dos intervalos curtos entre horários seguidos (a lista já vem em ordem)."""
    total = 0.0
    previous = None
    for raw in stamps:
        moment = _moment(raw)
        if moment is None:
            continue
        if previous is not None and moment.tzinfo == previous.tzinfo:
            gap = (moment - previous).total_seconds()
            if 0 < gap <= SESSION_GAP_MIN * 60:
                total += gap
        previous = moment
    return total


def for_user(conn, username: str) -> dict:
    """Só o que é do próprio usuário: aventuras dele e as ações que ele fez em mesas alheias."""
    owned = [row["id"] for row in conn.execute(
        "SELECT id FROM adventures WHERE owner=? AND deleted_at IS NULL"
        " AND source IS NOT 'character_studio'", (username,))]
    # Os mundos originais instalados no boot ficam em nome do admin, mas ele não os criou.
    from app import starter_worlds
    stock = starter_worlds.titles()
    worlds = sum(1 for row in conn.execute("SELECT title FROM scenarios WHERE owner=?", (username,))
                 if row["title"] not in stock)
    turns = 0
    seconds = 0.0
    first = None
    for adventure_id in owned:
        rows = conn.execute(
            "SELECT type, actor, created_at FROM actions WHERE adventure_id=? ORDER BY seq",
            (adventure_id,)).fetchall()
        # Na própria aventura, ação sem autor (jogo solo e saves antigos) é do dono.
        turns += sum(1 for row in rows if row["type"] in _PLAYER_TYPES and (row["actor"] or username) == username)
        seconds += played_seconds([row["created_at"] for row in rows])
        if rows and rows[0]["created_at"] and (first is None or rows[0]["created_at"] < first):
            first = rows[0]["created_at"]
    guest = conn.execute(
        "SELECT a.adventure_id, a.type, a.created_at FROM actions a"
        " JOIN adventures adv ON adv.id=a.adventure_id"
        " WHERE a.actor=? AND COALESCE(adv.owner,'')!=? AND adv.deleted_at IS NULL"
        " ORDER BY a.adventure_id, a.seq", (username, username)).fetchall()
    by_table: dict[str, list[str]] = {}
    for row in guest:
        turns += int(row["type"] in _PLAYER_TYPES)
        by_table.setdefault(row["adventure_id"], []).append(row["created_at"])
    for stamps in by_table.values():
        seconds += played_seconds(stamps)
    return {
        "username": username,
        "turns": turns,
        "adventures": len(owned),
        "shared_tables": len(by_table),
        "worlds_created": int(worlds),
        "hours": round(seconds / 3600, 1),
        "session_gap_minutes": SESSION_GAP_MIN,
        "since": first,
    }
