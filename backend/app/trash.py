"""Lixeira de aventuras.

Apagar uma aventura só grava `deleted_at`: ela some das listas e do jogo
(`db.get_adventure` deixa de achá-la) e pode voltar por `RETENTION_DAYS`.
Passado o prazo, ou em "Apagar de vez", a linha e tudo que depende dela saem
de fato, com os arquivos de imagem.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone

from app import db

log = logging.getLogger("app.trash")

RETENTION_DAYS = 30
_RESTORE = re.compile(r"^/api/adventures/[0-9a-fA-F]{32}/restore/?$")
_ROOT = re.compile(r"^/api/adventures/[0-9a-fA-F]{32}/?$")


def _stamp(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _parse(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except ValueError:
        return None


def purge_at(deleted_at: str | None) -> str | None:
    """Quando a aventura sai de vez da lixeira."""
    moment = _parse(deleted_at)
    return _stamp(moment + timedelta(days=RETENTION_DAYS)) if moment else None


def deleted_at(conn, adventure_id: str) -> str | None:
    row = conn.execute("SELECT deleted_at FROM adventures WHERE id=?", (adventure_id,)).fetchone()
    return (row["deleted_at"] or None) if row else None


def path_allowed(path: str, method: str) -> bool:
    """Com a aventura na lixeira só passam restaurar e apagar de vez; a rota confere o dono."""
    if method == "POST" and _RESTORE.match(path):
        return True
    return method == "DELETE" and bool(_ROOT.match(path))


def get(conn, adventure_id: str) -> dict | None:
    """A aventura, se estiver na lixeira."""
    adventure = db.get_adventure(conn, adventure_id, include_deleted=True)
    if adventure is None or not deleted_at(conn, adventure_id):
        return None
    return adventure


def soft_delete(conn, adventure_id: str) -> str | None:
    """Manda para a lixeira e cancela o trabalho em fila. Devolve a data, ou None."""
    if db.get_adventure(conn, adventure_id) is None:
        return None
    from app import jobs
    jobs.cancel_adventure_jobs(conn, adventure_id, "Cancelada: a aventura foi para a lixeira.")
    now = db.utcnow()
    conn.execute("UPDATE adventures SET deleted_at=? WHERE id=?", (now, adventure_id))
    conn.execute("DELETE FROM redo_stash WHERE adventure_id=?", (adventure_id,))
    return now


def restore(conn, adventure_id: str) -> dict | None:
    """Tira da lixeira. A data da última jogada não muda."""
    if get(conn, adventure_id) is None:
        return None
    conn.execute("UPDATE adventures SET deleted_at=NULL WHERE id=?", (adventure_id,))
    return db.get_adventure(conn, adventure_id)


def summaries(conn) -> list[dict]:
    """Aventuras na lixeira, a apagada por último primeiro."""
    rows = db.list_adventure_summaries(conn, deleted=True)
    for row in rows:
        row["purge_at"] = purge_at(row.get("deleted_at"))
    rows.sort(key=lambda row: str(row.get("deleted_at") or ""), reverse=True)
    return rows


def purge(conn, adventure_id: str) -> bool:
    """Apaga de vez: arquivos de imagem, dependentes e a linha."""
    for row in conn.execute("SELECT id FROM images WHERE adventure_id=?", (adventure_id,)).fetchall():
        db.delete_image(conn, row["id"])
    conn.execute("DELETE FROM settings WHERE key LIKE ?", (f"script:{adventure_id}:%",))
    # Faixas da campanha: o ON DELETE CASCADE tiraria as linhas e largaria os arquivos.
    from app import media_refs
    media_refs.release_adventure(conn, adventure_id)
    return db.delete_adventure(conn, adventure_id)


def purge_expired(conn, *, now: datetime | None = None) -> list[str]:
    """Apaga de vez o que passou do prazo. Devolve os ids removidos."""
    cutoff = _stamp((now or datetime.now(timezone.utc)) - timedelta(days=RETENTION_DAYS))
    ids = [row["id"] for row in conn.execute(
        "SELECT id FROM adventures WHERE deleted_at IS NOT NULL AND deleted_at != ''"
        " AND deleted_at <= ?", (cutoff,),
    ).fetchall()]
    for adventure_id in ids:
        purge(conn, adventure_id)
    if ids:
        log.info("trash: %d aventura(s) apagada(s) de vez depois de %d dias", len(ids), RETENTION_DAYS)
    return ids


def purge_expired_at_startup() -> None:
    """Limpeza do boot. Falha aqui não impede o servidor de subir."""
    try:
        with db.session() as conn:
            ids = purge_expired(conn)
    except Exception as exc:  # noqa: BLE001 - o jogo sobe mesmo sem a limpeza
        log.warning("trash: limpeza do boot falhou: %s", exc)
        return
    from app import game_engine
    for adventure_id in ids:
        game_engine.forget_adventure(adventure_id)
