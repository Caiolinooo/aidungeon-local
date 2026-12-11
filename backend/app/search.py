"""Busca global: aventuras, cenários, publicações e mods, por título e descrição.

Cada grupo segue a mesma regra de visibilidade da lista dele: aventuras
próprias, sem dono ou compartilhadas (admin vê todas) e fora da lixeira;
cenários da biblioteca; publicações do catálogo; mods públicos ou próprios.
A comparação ignora maiúsculas e acentos.
"""

from __future__ import annotations

from app import db, mods
from app.sim.state import fold
from app.users import is_admin

PER_KIND = 6
MIN_CHARS = 2
KINDS = ("adventure", "scenario", "publication", "mod")


def _excerpt(text: str, limit: int = 140) -> str:
    flat = " ".join(str(text or "").split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _rank(needle: str, title: str, description: str) -> int | None:
    """0 = título começa com o termo, 1 = título contém, 2 = só a descrição. None = não bate."""
    name = fold(title)
    if name.startswith(needle):
        return 0
    if needle in name:
        return 1
    return 2 if needle in fold(description) else None


def _pick(rows: list[tuple[int, str, dict]]) -> list[dict]:
    rows.sort(key=lambda row: (row[0], row[1]))
    return [item for _rank_, _order, item in rows[:PER_KIND]]


def _adventures(conn, viewer: str, needle: str) -> list[dict]:
    admin = is_admin(viewer)
    shared = {row["adventure_id"] for row in conn.execute(
        "SELECT adventure_id FROM adventure_shares WHERE username=?", (viewer,))}
    out = []
    for row in conn.execute(
            "SELECT id, title, description, owner, updated_at FROM adventures"
            " WHERE deleted_at IS NULL AND source IS NOT 'character_studio' ORDER BY updated_at DESC"):
        owner = row["owner"] or ""
        if not (admin or owner in ("", viewer) or row["id"] in shared):
            continue
        rank = _rank(needle, row["title"] or "", row["description"] or "")
        if rank is not None:
            out.append((rank, fold(row["title"] or ""), {
                "kind": "adventure", "id": row["id"], "title": row["title"] or "",
                "description": _excerpt(row["description"]), "owner": owner,
                "updated_at": row["updated_at"]}))
    return _pick(out)


def _scenarios(conn, needle: str) -> list[dict]:
    out = []
    for row in conn.execute("SELECT id, title, description, owner, updated_at FROM scenarios"):
        rank = _rank(needle, row["title"] or "", row["description"] or "")
        if rank is not None:
            out.append((rank, fold(row["title"] or ""), {
                "kind": "scenario", "id": row["id"], "title": row["title"] or "",
                "description": _excerpt(row["description"]), "owner": row["owner"] or "",
                "updated_at": row["updated_at"]}))
    return _pick(out)


def _publications(conn, needle: str) -> list[dict]:
    out = []
    for row in conn.execute(
            "SELECT id, kind, title, description, owner, updated_at FROM publications"):
        rank = _rank(needle, row["title"] or "", row["description"] or "")
        if rank is not None:
            out.append((rank, fold(row["title"] or ""), {
                "kind": "publication", "id": row["id"], "title": row["title"] or "",
                "description": _excerpt(row["description"]), "owner": row["owner"] or "",
                "publication_kind": row["kind"], "updated_at": row["updated_at"]}))
    return _pick(out)


def _mods(conn, viewer: str, needle: str) -> list[dict]:
    if not mods.schema_ready(conn):
        return []
    out = []
    for row in conn.execute(
            "SELECT id, title, description, owner, updated_at FROM mods"
            " WHERE (visibility='public' OR owner=? OR ?=1)", (viewer or "", 1 if is_admin(viewer) else 0)):
        rank = _rank(needle, row["title"] or "", row["description"] or "")
        if rank is not None:
            out.append((rank, fold(row["title"] or ""), {
                "kind": "mod", "id": row["id"], "title": row["title"] or "",
                "description": _excerpt(row["description"]), "owner": row["owner"] or "",
                "updated_at": row["updated_at"]}))
    return _pick(out)


def run(conn, viewer: str, query: str) -> dict:
    text = " ".join(str(query or "").split())[:80]
    needle = fold(text)
    if len(needle) < MIN_CHARS:
        return {"q": text, "results": [], "min_chars": MIN_CHARS, "viewer": viewer}
    from app import publications
    publications.ensure_schema(conn)
    results = [
        *_adventures(conn, viewer, needle),
        *_scenarios(conn, needle),
        *_publications(conn, needle),
        *_mods(conn, viewer, needle),
    ]
    return {"q": text, "results": results, "min_chars": MIN_CHARS, "viewer": viewer}
