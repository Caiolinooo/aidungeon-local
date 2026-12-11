"""Galeria pessoal: imagens das aventuras de quem está logado.

Entram cenas (See), fundos, retratos, locais e ícones de item das aventuras
que a pessoa possui ou das quais participa (share). Aventura do estúdio de
personagens fica de fora, assim como arquivo enviado por outro jogador
(`images.uploaded_by`). Favoritas e coleções com nome são por usuário, na
tabela `image_favorites` (collection '' = favorita).
"""

from __future__ import annotations

from app import db
from app.errors import GameError
from app.users import is_admin

KINDS = ("scene", "backdrop", "portrait", "location", "item")
KIND_LABEL = {"scene": "Cena", "backdrop": "Cenário", "portrait": "Retrato",
              "location": "Local", "item": "Item"}
MAX_LIMIT = 500
COLLECTION_CHARS = 60

_SELECT = (
    "SELECT i.*, a.title AS adventure_title, a.owner AS adventure_owner,"
    " c.title AS card_title, m.name AS item_name, s.text AS caption"
    " FROM images i JOIN adventures a ON a.id=i.adventure_id"
    " LEFT JOIN story_cards c ON c.id=i.ref_id AND c.adventure_id=i.adventure_id"
    "  AND i.kind IN ('portrait','location')"
    " LEFT JOIN item_meta m ON m.adventure_id=i.adventure_id AND m.item_key=i.ref_id"
    "  AND i.kind='item'"
    " LEFT JOIN actions s ON s.adventure_id=i.adventure_id AND s.seq=i.action_seq"
    "  AND i.kind='scene' AND s.type='see'"
)


def clean_collection(name: str | None) -> str:
    return " ".join(str(name or "").split())[:COLLECTION_CHARS]


def my_adventure_ids(conn, username: str) -> list[str]:
    """Aventuras que a pessoa possui ou das quais participa.

    Admin enxerga qualquer aventura pelo link direto, mas a galeria é pessoal:
    só entram as dele e as legadas sem dono.
    """
    if not username:
        return []
    owners = ["", username] if is_admin(username) else [username]
    marks = ",".join("?" for _ in owners)
    rows = conn.execute(
        f"SELECT id FROM adventures WHERE COALESCE(source,'') != 'character_studio'"
        f" AND (COALESCE(owner,'') IN ({marks}) OR id IN"
        " (SELECT adventure_id FROM adventure_shares WHERE username=?))",
        (*owners, username),
    ).fetchall()
    return [row["id"] for row in rows]


def _visible_filter(username: str, ids: list[str]) -> tuple[str, list]:
    marks = ",".join("?" for _ in ids) or "NULL"
    kinds = ",".join("?" for _ in KINDS)
    sql = (f" WHERE i.adventure_id IN ({marks}) AND i.kind IN ({kinds})"
           " AND COALESCE(i.media_type,'image/png') LIKE 'image/%'"
           " AND COALESCE(i.uploaded_by,'') IN ('', ?)")
    return sql, [*ids, *KINDS, username]


def _label(row) -> str:
    kind = row["kind"] or "scene"
    if kind in ("portrait", "location") and row["card_title"]:
        return row["card_title"]
    if kind == "item" and row["item_name"]:
        return row["item_name"]
    if kind == "scene" and row["caption"]:
        return " ".join(str(row["caption"]).split())[:120]
    return KIND_LABEL.get(kind, "Imagem")


def _marks(conn, username: str, image_ids: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for start in range(0, len(image_ids), 400):
        chunk = image_ids[start:start + 400]
        marks = ",".join("?" for _ in chunk)
        for row in conn.execute(
                f"SELECT image_id, collection FROM image_favorites WHERE username=?"
                f" AND image_id IN ({marks})", (username, *chunk)):
            out.setdefault(row["image_id"], []).append(row["collection"])
    return out


def _can_delete(row, username: str) -> bool:
    owner = row["adventure_owner"] or ""
    return is_admin(username) or owner == username or (
        bool(row["uploaded_by"]) and row["uploaded_by"] == username)


def search(conn, username: str, *, adventure_id: str = "", kind: str = "", q: str = "",
           favorite: bool = False, collection: str = "", limit: int = 120,
           offset: int = 0) -> dict:
    ids = my_adventure_ids(conn, username)
    if adventure_id:
        ids = [value for value in ids if value == adventure_id]
    where, params = _visible_filter(username, ids)
    if kind:
        if kind not in KINDS:
            raise GameError.bad_request("validation_error", f"kind deve ser um destes: {', '.join(KINDS)}.")
        where += " AND i.kind=?"
        params.append(kind)
    needle = " ".join(str(q or "").split())
    if needle:
        like = f"%{needle}%"
        where += (" AND (i.prompt LIKE ? OR c.title LIKE ? OR m.name LIKE ?"
                  " OR s.text LIKE ? OR a.title LIKE ?)")
        params.extend([like] * 5)
    collection = clean_collection(collection)
    if favorite or collection:
        where += (" AND i.id IN (SELECT image_id FROM image_favorites"
                  " WHERE username=? AND collection=?)")
        params.extend([username, collection if collection else ""])
    limit = max(1, min(MAX_LIMIT, int(limit or 120)))
    offset = max(0, int(offset or 0))
    total = conn.execute(
        f"SELECT COUNT(*) FROM ({_SELECT}{where})", params).fetchone()[0]
    rows = conn.execute(
        f"{_SELECT}{where} ORDER BY a.updated_at DESC, a.id, i.created_at DESC, i.id"
        " LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
    marks = _marks(conn, username, [row["id"] for row in rows])
    items = []
    for row in rows:
        names = marks.get(row["id"], [])
        items.append({
            "id": row["id"], "url": f"/api/images/{row['id']}",
            "kind": row["kind"] or "scene", "label": _label(row),
            "prompt": row["prompt"] or "", "created_at": row["created_at"],
            "width": row["width"], "height": row["height"],
            "action_seq": row["action_seq"],
            "adventure_id": row["adventure_id"],
            "adventure_title": row["adventure_title"] or "",
            "favorite": "" in names,
            "collections": sorted(name for name in names if name),
            "uploaded": bool(row["uploaded_by"]),
            "can_delete": _can_delete(row, username),
        })
    base_where, base_params = _visible_filter(username, my_adventure_ids(conn, username))
    adventures = [
        {"id": row["id"], "title": row["title"] or "", "count": row["n"]}
        for row in conn.execute(
            "SELECT a.id, a.title, COUNT(*) AS n FROM images i JOIN adventures a"
            f" ON a.id=i.adventure_id{base_where} GROUP BY a.id ORDER BY a.updated_at DESC, a.id",
            base_params)
    ]
    return {"items": items, "total": total, "limit": limit, "offset": offset,
            "adventures": adventures, "collections": collections(conn, username)}


def collections(conn, username: str) -> list[dict]:
    """Coleções com nome (a favorita não entra) e quantas imagens ainda visíveis."""
    where, params = _visible_filter(username, my_adventure_ids(conn, username))
    rows = conn.execute(
        "SELECT f.collection AS name, COUNT(*) AS n FROM image_favorites f"
        f" JOIN images i ON i.id=f.image_id{where} AND f.username=? AND f.collection != ''"
        " GROUP BY f.collection ORDER BY f.collection COLLATE NOCASE",
        (*params, username)).fetchall()
    return [{"name": row["name"], "count": row["n"]} for row in rows]


def visible_image(conn, username: str, image_id: str) -> dict:
    """Linha da imagem se ela aparece na galeria desta pessoa; senão 404."""
    where, params = _visible_filter(username, my_adventure_ids(conn, username))
    row = conn.execute(f"{_SELECT}{where} AND i.id=?", (*params, image_id)).fetchone()
    if row is None:
        raise GameError.not_found("Imagem não encontrada.")
    return row


def mark(conn, username: str, image_id: str, collection: str, on: bool) -> list[str]:
    """Liga ou desliga a favorita (collection '') ou uma coleção com nome."""
    visible_image(conn, username, image_id)
    name = clean_collection(collection)
    if on:
        conn.execute(
            "INSERT OR IGNORE INTO image_favorites(username, image_id, collection, created_at)"
            " VALUES(?,?,?,?)", (username, image_id, name, db.utcnow()))
    else:
        conn.execute(
            "DELETE FROM image_favorites WHERE username=? AND image_id=? AND collection=?",
            (username, image_id, name))
    return [row["collection"] for row in conn.execute(
        "SELECT collection FROM image_favorites WHERE username=? AND image_id=?"
        " ORDER BY collection", (username, image_id))]


def rename_collection(conn, username: str, name: str, new_name: str) -> None:
    old, new = clean_collection(name), clean_collection(new_name)
    if not old or not new:
        raise GameError.bad_request("validation_error", "A coleção precisa de um nome.")
    if old == new:
        return
    # Imagem que já está nas duas fica uma vez só.
    conn.execute(
        "DELETE FROM image_favorites WHERE username=? AND collection=? AND image_id IN"
        " (SELECT image_id FROM image_favorites WHERE username=? AND collection=?)",
        (username, old, username, new))
    conn.execute("UPDATE image_favorites SET collection=? WHERE username=? AND collection=?",
                 (new, username, old))


def delete_collection(conn, username: str, name: str) -> int:
    old = clean_collection(name)
    if not old:
        raise GameError.bad_request("validation_error", "A coleção precisa de um nome.")
    return conn.execute("DELETE FROM image_favorites WHERE username=? AND collection=?",
                        (username, old)).rowcount


def delete_image(conn, username: str, image_id: str) -> None:
    """Apaga a imagem e solta quem apontava para ela (retrato, item)."""
    row = visible_image(conn, username, image_id)
    if not _can_delete(row, username):
        raise GameError(403, "forbidden", "Só o dono da aventura pode apagar esta imagem.")
    from app import media_refs
    held = media_refs.image_held(conn, {"id": image_id, "file_path": row["file_path"]})
    if held:
        raise GameError.conflict(
            "image_in_use", "Esta imagem ainda é usada por uma publicação ou por outro mundo.")
    now = db.utcnow()
    for column in ("portrait_image_id", "portrait_anchor_id"):
        conn.execute(
            f"UPDATE story_cards SET {column}='', updated_at=? WHERE adventure_id=? AND {column}=?",
            (now, row["adventure_id"], image_id))
    conn.execute("UPDATE item_meta SET image_id='', updated_at=? WHERE adventure_id=? AND image_id=?",
                 (now, row["adventure_id"], image_id))
    if media_refs.other_rows_using(conn, row["file_path"], table="images", row_id=image_id):
        # Outra linha (arte de mundo, cópia) guarda o mesmo arquivo: sai só esta.
        conn.execute("DELETE FROM images WHERE id=?", (image_id,))
    else:
        db.delete_image(conn, image_id)


def portrait_progress(conn, adventure_id: str) -> dict:
    """Quantos personagens já têm retrato e como anda o lote em curso."""
    cards = [card for card in db.list_cards(conn, adventure_id) if card["type"] == "character"]
    missing = [card for card in cards if not card.get("portrait_image_id")]
    missing_ids = {card["id"] for card in missing}
    active = failed = 0
    for row in conn.execute(
            "SELECT ref_id, status FROM jobs WHERE adventure_id=? AND type='character_portrait'"
            " ORDER BY created_at ASC", (adventure_id,)):
        if row["ref_id"] not in missing_ids:
            continue
        if row["status"] in ("preparing", "pending", "running"):
            active += 1
        elif row["status"] == "error":
            failed += 1
    return {
        "adventure_id": adventure_id,
        "characters": len(cards),
        "with_portrait": len(cards) - len(missing),
        "missing": len(missing),
        "active": active,
        "failed": min(failed, len(missing)),
        "missing_titles": [card.get("title") or "" for card in missing][:12],
    }
