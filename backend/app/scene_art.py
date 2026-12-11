"""Versões da arte de uma cena.

A cena é identificada pela assinatura que `scene.sync_scene` devolve
(`signature`), e o `scene_ref` é `<adventure_id>:<signature>`, o mesmo ref dos
jobs `scene_backdrop`. Cada pintura feita para a cena continua guardada; a
tabela `scene_art_current` diz qual delas a faixa mostra e qual era a
anterior. Sem linha na tabela, vale a mais recente.

Gerar outra versão reenfileira o pedido original com `variation`: o executor
pula o cache por conteúdo, pinta de novo e a imagem nova vira a atual. Nada é
apagado aqui.
"""

from __future__ import annotations

import re

from app import db
from app.errors import GameError

_SIGNATURE = re.compile(r"^[0-9a-f]{8,64}$")
_ACTIVE = ("preparing", "pending", "running")


def scene_ref(adventure_id: str, signature: str) -> str:
    signature = str(signature or "").strip().lower()
    if not _SIGNATURE.match(signature):
        raise GameError.not_found("scene not found")
    return f"{adventure_id}:{signature}"


def _row(conn, adventure_id: str, ref: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM scene_art_current WHERE adventure_id=? AND scene_ref=?",
        (adventure_id, ref),
    ).fetchone()
    return dict(row) if row else None


def _job_image_ids(conn, adventure_id: str, ref: str) -> list[str]:
    """Imagens que os jobs concluídos desta cena publicaram."""
    rows = conn.execute(
        "SELECT json_extract(result, '$.image.id') AS image_id FROM jobs"
        " WHERE adventure_id=? AND type='scene_backdrop' AND ref_id=? AND status='done'",
        (adventure_id, ref),
    ).fetchall()
    return [str(row["image_id"]) for row in rows if row["image_id"]]


def _backdrop(conn, adventure_id: str, image_id: str) -> dict | None:
    image = db.get_image(conn, image_id) if image_id else None
    if not image or image["adventure_id"] != adventure_id or image["kind"] != "backdrop":
        return None
    return image


def versions(conn, adventure_id: str, ref: str) -> list[dict]:
    """Todas as pinturas da cena, da mais nova para a mais antiga."""
    ids = set(_job_image_ids(conn, adventure_id, ref))
    row = _row(conn, adventure_id, ref)
    if row:
        ids.update(value for value in (row["image_id"], row["previous_image_id"]) if value)
    found = {
        r["id"]: db.image_to_dict(r) for r in conn.execute(
            "SELECT * FROM images WHERE adventure_id=? AND kind='backdrop' AND ref_id=?",
            (adventure_id, ref),
        )
    }
    for image_id in ids - set(found):
        image = _backdrop(conn, adventure_id, image_id)
        if image:
            found[image_id] = image
    # A mesma pintura reusada pelo cache aparece uma vez só.
    return sorted(found.values(), key=lambda image: (image["created_at"] or "", image["id"]),
                  reverse=True)


def chosen(conn, adventure_id: str, ref: str) -> dict | None:
    """Imagem que o jogador escolheu para a cena, se ainda existe."""
    row = _row(conn, adventure_id, ref)
    return _backdrop(conn, adventure_id, row["image_id"]) if row else None


def _set(conn, adventure_id: str, ref: str, image_id: str, previous_id: str) -> None:
    conn.execute(
        "INSERT INTO scene_art_current(adventure_id, scene_ref, image_id,"
        " previous_image_id, updated_at) VALUES(?,?,?,?,?)"
        " ON CONFLICT(adventure_id, scene_ref) DO UPDATE SET image_id=excluded.image_id,"
        " previous_image_id=excluded.previous_image_id, updated_at=excluded.updated_at",
        (adventure_id, ref, image_id, previous_id or "", db.utcnow()),
    )


def _current_id(conn, adventure_id: str, ref: str, rows: list[dict] | None = None) -> str:
    picked = chosen(conn, adventure_id, ref)
    if picked:
        return picked["id"]
    rows = versions(conn, adventure_id, ref) if rows is None else rows
    return rows[0]["id"] if rows else ""


def choose(conn, adventure_id: str, ref: str, image_id: str) -> None:
    """Marca uma versão como a atual; a que estava vira a anterior."""
    rows = versions(conn, adventure_id, ref)
    if image_id not in {image["id"] for image in rows}:
        raise GameError.not_found(f"image {image_id} not found")
    current = _current_id(conn, adventure_id, ref, rows)
    if current == image_id:
        return
    _set(conn, adventure_id, ref, image_id, current)


def promote(conn, adventure_id: str, ref: str, image_id: str, *,
            previous_id: str | None = None) -> None:
    """Versão recém-pintada vira a atual. Chamado pelo executor do fundo."""
    if previous_id is None:
        rows = [image for image in versions(conn, adventure_id, ref) if image["id"] != image_id]
        picked = chosen(conn, adventure_id, ref)
        previous_id = picked["id"] if picked and picked["id"] != image_id else (
            rows[0]["id"] if rows else "")
    _set(conn, adventure_id, ref, image_id, previous_id)


def restore_previous(conn, adventure_id: str, ref: str) -> str:
    """Troca a atual pela anterior. Devolve o id que passou a valer."""
    rows = versions(conn, adventure_id, ref)
    current = _current_id(conn, adventure_id, ref, rows)
    target = previous_of(conn, adventure_id, ref, rows)
    if not target:
        raise GameError(409, "no_previous_version", "Esta cena ainda não tem versão anterior.")
    _set(conn, adventure_id, ref, target, current)
    return target


def previous_of(conn, adventure_id: str, ref: str, rows: list[dict] | None = None) -> str:
    """Para onde "voltar à anterior" leva: a guardada, ou a pintura logo antes."""
    rows = versions(conn, adventure_id, ref) if rows is None else rows
    ids = [image["id"] for image in rows]
    current = _current_id(conn, adventure_id, ref, rows)
    row = _row(conn, adventure_id, ref)
    stored = (row or {}).get("previous_image_id") or ""
    if row and row["image_id"] == current and stored in ids and stored != current:
        return stored
    if current in ids:
        older = ids[ids.index(current) + 1:]
        return older[0] if older else ""
    return ""


def pending_job(conn, adventure_id: str, ref: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM jobs WHERE adventure_id=? AND type='scene_backdrop' AND ref_id=?"
        f" AND status IN ({','.join('?' for _ in _ACTIVE)})"
        " ORDER BY created_at DESC LIMIT 1",
        (adventure_id, ref, *_ACTIVE),
    ).fetchone()
    return db.job_to_dict(row) if row else None


def _source_job(conn, adventure_id: str, ref: str, rows: list[dict]) -> dict | None:
    """Pedido que pintou esta cena: o do próprio ref ou o de uma das versões."""
    job = db.latest_job(conn, "scene_backdrop", ref)
    if job and job["adventure_id"] == adventure_id and (job.get("payload") or {}).get("prompt"):
        return job
    for image in rows:
        row = conn.execute(
            "SELECT * FROM jobs WHERE adventure_id=? AND type='scene_backdrop'"
            " AND status='done' AND json_extract(result, '$.image.id')=?"
            " ORDER BY created_at DESC LIMIT 1",
            (adventure_id, image["id"]),
        ).fetchone()
        if row and (db.job_to_dict(row).get("payload") or {}).get("prompt"):
            return db.job_to_dict(row)
    return None


def request_variation(conn, adventure_id: str, ref: str) -> dict:
    """Enfileira outra pintura da mesma cena. A atual fica guardada."""
    from app import jobs
    active = pending_job(conn, adventure_id, ref)
    if active:
        return active
    rows = versions(conn, adventure_id, ref)
    source = _source_job(conn, adventure_id, ref, rows)
    if not source:
        raise GameError(409, "scene_not_painted",
                        "Esta cena ainda não foi pintada; não há o que repetir.")
    payload = {key: value for key, value in (source.get("payload") or {}).items()
               if key != "heartbeat_at"}
    payload["variation"] = db.new_id()
    payload["previous_image_id"] = _current_id(conn, adventure_id, ref, rows)
    return jobs.enqueue(conn, "scene_backdrop", adventure_id, ref, payload,
                        priority=jobs.PRIORITY_BACKDROP,
                        supersede_key=f"backdrop:{adventure_id}")


def state(conn, adventure_id: str, ref: str) -> dict:
    """O que a faixa de versões mostra."""
    rows = versions(conn, adventure_id, ref)
    current = _current_id(conn, adventure_id, ref, rows)
    job = pending_job(conn, adventure_id, ref)
    return {
        "signature": ref.split(":", 1)[1],
        "current_id": current,
        "previous_id": previous_of(conn, adventure_id, ref, rows),
        "pending": bool(job),
        "job_id": job["id"] if job else None,
        "versions": [
            {"id": image["id"], "url": image["url"], "created_at": image["created_at"],
             "width": image["width"], "height": image["height"],
             "current": image["id"] == current}
            for image in rows
        ],
    }
