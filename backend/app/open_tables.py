"""Mesa aberta: o dono lista a aventura compartilhada na Home para as contas
deste servidor entrarem sem código.

O sinal fica em `coop_tables.open_table` (migration 055). Este módulo não
mexe nas rodadas: entrar usa o mesmo compartilhamento do convite.
"""

from __future__ import annotations

import sqlite3

from app import db, events
from app.errors import GameError

NOTE_MAX = 280
# Orientação curta para quem chega; a tela mostra antes de entrar.
ORIENTATION = (
    "Crie o seu personagem ao entrar.",
    "Cada jogador escreve a sua ação; a rodada resolve todas juntas.",
    "O chat da mesa fica fora da história: combine as coisas por lá.",
    "O dono da mesa pode pausar, mediar e tirar quem atrapalha.",
)


def get_flag(conn, adventure_id: str) -> dict:
    row = conn.execute(
        "SELECT open_table, open_note FROM coop_tables WHERE adventure_id=?",
        (adventure_id,)).fetchone()
    return {"open": bool(row and row["open_table"]), "note": (row["open_note"] if row else "") or ""}


def set_flag(conn, adventure_id: str, *, by: str, open_: bool, note: str | None = None) -> dict:
    """Liga ou desliga a listagem. A linha de `coop_tables` nasce aqui se a
    mesa ainda não tinha configuração (rodada simultânea continua desligada)."""
    current = get_flag(conn, adventure_id)
    text = current["note"] if note is None else " ".join(str(note).split())
    if len(text) > NOTE_MAX:
        raise GameError.bad_request("invalid_note", f"a nota pode ter até {NOTE_MAX} caracteres")
    conn.execute(
        "INSERT INTO coop_tables(adventure_id, open_table, open_note, updated_at, updated_by) "
        "VALUES(?,?,?,?,?) ON CONFLICT(adventure_id) DO UPDATE SET "
        "open_table=excluded.open_table, open_note=excluded.open_note",
        (adventure_id, int(bool(open_)), text, db.utcnow(), by),
    )
    return get_flag(conn, adventure_id)


def list_open(conn, viewer: str) -> list[dict]:
    """Mesas abertas, da mais ativa para a mais parada. Sem texto da história."""
    rows = conn.execute(
        "SELECT a.*, t.open_note FROM coop_tables t JOIN adventures a ON a.id=t.adventure_id "
        "WHERE t.open_table=1 AND COALESCE(a.source,'')!='character_studio' "
        "ORDER BY a.updated_at DESC LIMIT 50").fetchall()
    out = []
    for row in rows:
        adv = db.adventure_to_dict(row)
        players = db.adventure_participants(conn, adv)
        out.append({
            "adventure_id": adv["id"],
            "title": adv["title"],
            "description": (adv.get("description") or "")[:300],
            "owner": adv.get("owner") or "",
            "note": row["open_note"] or "",
            "players": len(players),
            "joined": viewer in players,
            "tags": list(adv.get("tags") or [])[:6],
            "updated_at": adv.get("updated_at"),
        })
    return out


def join(conn, adventure_id: str, user: str) -> dict:
    """Entra numa mesa aberta. Mesa fechada responde o 404 de id inexistente."""
    adv = db.get_adventure(conn, adventure_id)
    if adv is None or adv.get("source") == "character_studio" \
            or not get_flag(conn, adventure_id)["open"]:
        raise GameError.not_found("mesa aberta não encontrada")
    already = db.can_access_adventure(conn, adv, user)
    if not already:
        try:
            db.share_adventure(conn, adventure_id, user)
        except sqlite3.IntegrityError as exc:
            if "FOREIGN KEY" in str(exc):
                raise GameError(403, "forbidden", "só contas deste servidor entram na mesa") from exc
            already = True
        else:
            events.record(conn, adventure_id, "sharing_changed",
                          {"username": user, "shared": True}, actor=user)
    return {"adventure_id": adventure_id, "joined": not already,
            "needs_character": db.player_character(conn, adventure_id, user) is None}
