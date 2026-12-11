"""Galeria pessoal: favoritas, coleções e o lote de retratos que faltam.

A lista em si é GET /api/images?mine=1 (routes/images.py). Aqui tudo é do
usuário logado; imagem que não aparece na galeria dele responde 404.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import access, auth, db, gallery, image_client, jobs
from app.errors import GameError

router = APIRouter()


class MarkRequest(BaseModel):
    collection: str = Field(default="", max_length=120)
    on: bool = True


class RenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    new_name: str = Field(min_length=1, max_length=120)


@router.get("/gallery/collections")
def list_collections(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return {"collections": gallery.collections(conn, info.user)}


@router.put("/gallery/images/{image_id}/mark")
def mark_image(image_id: str, body: MarkRequest,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Favorita (collection vazia) ou põe/tira de uma coleção com nome."""
    with db.session() as conn:
        names = gallery.mark(conn, info.user, image_id, body.collection, body.on)
        return {"id": image_id, "favorite": "" in names,
                "collections": [name for name in names if name],
                "all_collections": gallery.collections(conn, info.user)}


@router.patch("/gallery/collections")
def rename_collection(body: RenameRequest,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        gallery.rename_collection(conn, info.user, body.name, body.new_name)
        return {"collections": gallery.collections(conn, info.user)}


@router.delete("/gallery/collections/{name}")
def delete_collection(name: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Desfaz a coleção. As imagens continuam na galeria."""
    with db.session() as conn:
        gallery.delete_collection(conn, info.user, name)
        return {"collections": gallery.collections(conn, info.user)}


def _my_adventure(conn, adventure_id: str, username: str) -> dict:
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure or not access.adventure_visible(conn, username, adventure_id) \
            or adventure_id not in gallery.my_adventure_ids(conn, username):
        raise GameError.not_found(f"adventure {adventure_id} not found")
    return adventure


@router.get("/gallery/adventures/{adventure_id}/portraits")
def get_portrait_progress(adventure_id: str,
                          info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _my_adventure(conn, adventure_id, info.user)
        return gallery.portrait_progress(conn, adventure_id)


@router.post("/gallery/adventures/{adventure_id}/portraits", status_code=202)
def post_missing_portraits(adventure_id: str,
                           info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Enfileira o retrato de quem ainda não tem (o mesmo job do lote da aventura)."""
    with db.session() as conn:
        _my_adventure(conn, adventure_id, info.user)
        if not image_client.effective_settings(conn, adventure_id)["enabled"]:
            raise GameError(503, "image_disabled",
                            "image generation is disabled (settings.image.enabled)")
        queued = jobs.enqueue_all_portraits(conn, adventure_id)
        return {"queued": len(queued), **gallery.portrait_progress(conn, adventure_id)}
