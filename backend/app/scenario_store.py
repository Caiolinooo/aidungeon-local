"""Rascunho do cenário além da linha em `scenarios`: documento de origem,
revisões imutáveis e lixeira.

- `scenario_sources`: o documento importado inteiro (V38), para exportar de
  volta sem perder o que o formato nativo não representa.
- `scenario_revisions`: uma fotografia por gravação com conteúdo novo. Nunca é
  alterada; restaurar grava uma revisão nova no topo. Ficam as 50 últimas.
- Lixeira: `scenarios.deleted_at`. Apagar esconde; depois de 30 dias some.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone

from app import db

KEEP_REVISIONS = 50
TRASH_DAYS = 30
# O que uma revisão guarda do cenário (o mundo entra à parte).
_FIELDS = ("title", "description", "ai_instructions", "plot_essentials", "authors_note",
           "story_starts", "image_style", "tags", "story_cards", "third_person")


def _canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- documento de origem -----------------------------------------------------

def engine_version(document: dict) -> str:
    """Versão do motor declarada no documento, como 'heroesVersion.revisão'."""
    world = document.get("world") if isinstance(document.get("world"), dict) else document
    state = world.get("initialGameState") if isinstance(world.get("initialGameState"), dict) else {}
    for holder in (world.get("engineVersion"), state.get("engineVersion"), world, state):
        if not isinstance(holder, dict):
            continue
        major = holder.get("heroesVersion")
        if type(major) in (int, str) and str(major).strip():
            minor = holder.get("compatibilityRevision")
            return f"{major}.{minor}" if type(minor) in (int, str) and str(minor).strip() else str(major)
    return ""


def save_source(conn, scenario_id: str, document: dict, *, format: str = "voyage-v38") -> dict:
    text = json.dumps(document, ensure_ascii=False)
    row = {"scenario_id": scenario_id, "format": format, "engine_version": engine_version(document),
           "sha256": _sha(text), "imported_at": db.utcnow()}
    conn.execute(
        "INSERT INTO scenario_sources(scenario_id, format, engine_version, document, sha256, imported_at) "
        "VALUES(?,?,?,?,?,?) ON CONFLICT(scenario_id) DO UPDATE SET format=excluded.format, "
        "engine_version=excluded.engine_version, document=excluded.document, sha256=excluded.sha256, "
        "imported_at=excluded.imported_at",
        (scenario_id, format, row["engine_version"], text, row["sha256"], row["imported_at"]))
    return row


def source_info(conn, scenario_id: str) -> dict | None:
    row = conn.execute(
        "SELECT scenario_id, format, engine_version, sha256, imported_at, length(document) AS size "
        "FROM scenario_sources WHERE scenario_id=?", (scenario_id,)).fetchone()
    return dict(row) if row else None


def source_document(conn, scenario_id: str) -> dict | None:
    row = conn.execute("SELECT document FROM scenario_sources WHERE scenario_id=?", (scenario_id,)).fetchone()
    if not row:
        return None
    try:
        document = json.loads(row["document"])
    except ValueError:
        return None
    return document if isinstance(document, dict) else None


# --- revisões ------------------------------------------------------------------

def snapshot(scenario: dict) -> dict:
    out = {key: scenario.get(key) for key in _FIELDS}
    out["world_config"] = scenario.get("world_config") or {}
    return out


def content_hash(snap: dict) -> str:
    return _sha(_canonical(snap))


def _head(conn, scenario_id: str):
    return conn.execute(
        "SELECT id, seq, content_hash FROM scenario_revisions WHERE scenario_id=? ORDER BY seq DESC LIMIT 1",
        (scenario_id,)).fetchone()


def record(conn, scenario_id: str, author: str = "", *, restored_from: str | None = None) -> dict | None:
    """Grava a revisão do estado atual. Mesmo hash da última: não grava nada."""
    scenario = db.get_scenario(conn, scenario_id, include_deleted=True)
    if not scenario:
        return None
    snap = snapshot(scenario)
    digest = content_hash(snap)
    head = _head(conn, scenario_id)
    if head and head["content_hash"] == digest and restored_from is None:
        return None
    row = {"id": db.new_id(), "scenario_id": scenario_id, "seq": (head["seq"] if head else 0) + 1,
           "content_hash": digest, "author": author or "", "created_at": db.utcnow(),
           "restored_from": restored_from}
    conn.execute(
        "INSERT INTO scenario_revisions(id, scenario_id, seq, content_hash, snapshot, author, created_at, restored_from) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (row["id"], scenario_id, row["seq"], digest, _canonical(snap), row["author"], row["created_at"], restored_from))
    conn.execute(
        "DELETE FROM scenario_revisions WHERE scenario_id=? AND seq <= ?",
        (scenario_id, row["seq"] - KEEP_REVISIONS))
    return row


def list_revisions(conn, scenario_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, seq, content_hash, author, created_at, restored_from, length(snapshot) AS size "
        "FROM scenario_revisions WHERE scenario_id=? ORDER BY seq DESC", (scenario_id,)).fetchall()
    return [dict(row) for row in rows]


def get_revision(conn, scenario_id: str, revision_id: str) -> dict | None:
    row = conn.execute(
        "SELECT id, seq, content_hash, snapshot, author, created_at, restored_from FROM scenario_revisions "
        "WHERE scenario_id=? AND id=?", (scenario_id, revision_id)).fetchone()
    if not row:
        return None
    out = dict(row)
    out["snapshot"] = json.loads(out["snapshot"])
    return out


def restore(conn, scenario_id: str, revision_id: str, author: str) -> dict | None:
    """Restaura para a frente: o conteúdo antigo vira uma revisão nova no topo."""
    revision = get_revision(conn, scenario_id, revision_id)
    if not revision:
        return None
    # Garante que o estado de agora está no histórico antes de ser trocado.
    record(conn, scenario_id, author)
    snap = revision["snapshot"]
    db.update_scenario(conn, scenario_id, **{key: snap.get(key) for key in _FIELDS if snap.get(key) is not None})
    db.set_scenario_world(conn, scenario_id, snap.get("world_config") or {})
    return record(conn, scenario_id, author, restored_from=revision_id)


def _keyed(rows, key_of) -> dict:
    out = {}
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        if isinstance(row, dict):
            out[key_of(row) or f"#{index}"] = row
    return out


def _card_key(card: dict) -> str:
    sheet = card.get("sheet") if isinstance(card.get("sheet"), dict) else {}
    return sheet.get("voyage_id") or card.get("key") or card.get("title") or ""


def _row_key(row: dict) -> str:
    return row.get("voyage_id") or row.get("id") or row.get("name") or row.get("title") or ""


def _list_diff(before, after, key_of, label_of) -> dict | None:
    old, new = _keyed(before, key_of), _keyed(after, key_of)
    added = [label_of(new[key]) for key in new if key not in old]
    removed = [label_of(old[key]) for key in old if key not in new]
    changed = [label_of(new[key]) for key in new if key in old and _canonical(old[key]) != _canonical(new[key])]
    if not (added or removed or changed):
        return None
    return {"added": added[:20], "removed": removed[:20], "changed": changed[:20],
            "counts": {"added": len(added), "removed": len(removed), "changed": len(changed)}}


def diff(before: dict, after: dict) -> dict:
    """Resumo do que muda de `before` para `after` (duas fotografias)."""
    label = lambda row: str(row.get("title") or row.get("name") or row.get("id") or "?")[:80]  # noqa: E731
    out: dict = {"fields": [key for key in _FIELDS if key not in ("story_cards", "story_starts")
                            and _canonical(before.get(key)) != _canonical(after.get(key))],
                 "sections": {}}
    for key, key_of in (("story_cards", _card_key), ("story_starts", lambda row: row.get("id") or "")):
        change = _list_diff(before.get(key), after.get(key), key_of, label)
        if change:
            out["sections"][key] = change
    old_world, new_world = before.get("world_config") or {}, after.get("world_config") or {}
    for key in sorted(set(old_world) | set(new_world)):
        a, b = old_world.get(key), new_world.get(key)
        if _canonical(a) == _canonical(b):
            continue
        if isinstance(a if a is not None else [], list) and isinstance(b if b is not None else [], list):
            out["sections"]["world." + key] = _list_diff(a, b, _row_key, label) or {"counts": {"changed": 1}}
        else:
            state = "added" if a is None else "removed" if b is None else "changed"
            out["sections"]["world." + key] = {"counts": {state: 1}}
    out["same"] = not out["fields"] and not out["sections"]
    return out


# --- lixeira --------------------------------------------------------------------

def trash(conn, scenario_id: str) -> None:
    # Como no apagar de antes: as aventuras continuam, sem apontar para o cenário.
    conn.execute("UPDATE adventures SET scenario_id=NULL WHERE scenario_id=?", (scenario_id,))
    conn.execute("UPDATE scenarios SET deleted_at=?, updated_at=? WHERE id=?",
                 (db.utcnow(), db.utcnow(), scenario_id))


def untrash(conn, scenario_id: str) -> None:
    conn.execute("UPDATE scenarios SET deleted_at=NULL, updated_at=? WHERE id=?", (db.utcnow(), scenario_id))


def list_trash(conn, owner: str | None = None) -> list[dict]:
    rows = conn.execute(
        "SELECT id, title, owner, deleted_at FROM scenarios WHERE deleted_at IS NOT NULL ORDER BY deleted_at DESC"
    ).fetchall()
    limit = timedelta(days=TRASH_DAYS)
    out = []
    for row in rows:
        if owner is not None and (row["owner"] or "") != owner:
            continue
        gone = _parse(row["deleted_at"])
        out.append({"id": row["id"], "title": row["title"], "owner": row["owner"] or "",
                    "deleted_at": row["deleted_at"],
                    "purge_at": (gone + limit).isoformat(timespec="seconds").replace("+00:00", "Z") if gone else None})
    return out


def _parse(value: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def purge_trash(conn, now: datetime | None = None) -> int:
    """Apaga de vez o que está na lixeira há mais de 30 dias."""
    now = now or datetime.now(timezone.utc)
    purged = 0
    for row in conn.execute("SELECT id, deleted_at FROM scenarios WHERE deleted_at IS NOT NULL").fetchall():
        gone = _parse(row["deleted_at"])
        if gone is None or now - gone >= timedelta(days=TRASH_DAYS):
            purge(conn, row["id"])
            purged += 1
    return purged


def purge(conn, scenario_id: str) -> None:
    conn.execute("DELETE FROM scenario_revisions WHERE scenario_id=?", (scenario_id,))
    conn.execute("DELETE FROM scenario_sources WHERE scenario_id=?", (scenario_id,))
    # Faixas e arte do mundo: os arquivos saem do disco, menos o que outro ainda usa.
    from app import media_refs
    media_refs.release_scenario(conn, scenario_id)
    db.delete_scenario(conn, scenario_id)
