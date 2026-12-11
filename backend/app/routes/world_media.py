"""Mídia de mundo: arte das fichas do cenário, fila visível e capas.

- POST   /scenarios/{sid}/media/cards        gerar | enviar | usar da galeria
- GET    /scenarios/{sid}/media/jobs         fila do cenário
- DELETE /scenarios/{sid}/media/jobs/{jid}   cancelar
- GET    /media/images/{id}                  arquivo (com Bearer)
- DELETE /media/images/{id}                  dono ou admin
- POST   /adventures/{aid}/map/locations/{cid}/illustration
                                             ilustração do lugar: arquivo ou galeria (dono)
- POST   /media/covers                       capa a partir da galeria
- GET    /media/covers/{id}                  arquivo da capa, sem Bearer (<img>)

Só o dono do cenário (ou admin) mexe na mídia dele.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import access, auth, db, image_client, media_jobs, media_store, world_media
from app.errors import GameError

router = APIRouter()
public_router = APIRouter()


def _managed_scenario(conn, scenario_id: str, username: str) -> dict:
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    if not access.can_manage(username, scenario["owner"]):
        raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
    return scenario


@router.post("/scenarios/{scenario_id}/media/cards")
def post_card_media(scenario_id: str,
                    mode: str = Form(default="generate"),
                    title: str = Form(default="", max_length=200),
                    card_type: str = Form(default="", max_length=60),
                    entry: str = Form(default="", max_length=8000),
                    prompt: str = Form(default="", max_length=1000),
                    image_id: str = Form(default="", max_length=64),
                    file: UploadFile | None = File(default=None),
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Arte de uma ficha de personagem ou de lugar, pelo título da ficha."""
    if mode not in ("generate", "upload", "image_id"):
        raise GameError.bad_request("validation_error", "mode must be generate, upload or image_id")
    content = file.file.read(media_store.MAX_UPLOAD_BYTES + 1) if mode == "upload" and file else b""
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        if not title.strip():
            raise GameError.bad_request("validation_error", "Dê um título à ficha antes de escolher a imagem.")
        if mode == "generate":
            if not image_client.effective_settings(conn)["enabled"]:
                raise GameError(503, "image_disabled",
                                "image generation is disabled (settings.image.enabled)")
            job = world_media.request_generation(
                conn, scenario, owner=info.user, title=title, card_type=card_type,
                entry=entry, prompt=prompt)
            return {"status": "pending", "job": job}
        if mode == "upload":
            png, width, height = media_store.png_from_upload(content)
            provider, source_prompt = "upload", ""
        else:
            if not image_id.strip():
                raise GameError.bad_request("validation_error", "image_id is required")
            source, png, width, height = media_store.gallery_image_bytes(
                conn, info.user, image_id.strip())
            provider, source_prompt = "gallery", source.get("prompt") or ""
        image = world_media.store_card_image(
            conn, scenario, owner=info.user, title=title, card_type=card_type, png=png,
            width=width, height=height, provider=provider, prompt=source_prompt)
        return {"status": "ready", "image": media_store.public_media_image(image),
                "title": title.strip()}


@router.get("/scenarios/{scenario_id}/media/jobs")
def list_media_jobs(scenario_id: str,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        return {"jobs": media_jobs.list_jobs(conn, scenario_id=scenario_id, type_="card_image")}


@router.delete("/scenarios/{scenario_id}/media/jobs/{job_id}")
def cancel_media_job(scenario_id: str, job_id: str,
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        job = media_jobs.get(conn, job_id)
        if not job or job["scenario_id"] != scenario_id:
            raise GameError.not_found(f"job {job_id} not found")
        return media_jobs.cancel(conn, job_id)


@router.get("/media/images/{image_id}")
def get_media_image(image_id: str) -> FileResponse:
    """Arte de ficha de mundo. Cenários são visíveis a quem está logado."""
    with db.session() as conn:
        image = media_store.get_media_image(conn, image_id)
    if not image:
        raise GameError.not_found(f"image {image_id} not found")
    return FileResponse(media_store.media_image_path(image), media_type="image/png")


@router.delete("/media/images/{image_id}", status_code=204)
def delete_media_image(image_id: str,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> None:
    with db.session() as conn:
        image = media_store.get_media_image(conn, image_id)
        if not image:
            raise GameError.not_found(f"image {image_id} not found")
        if not access.can_manage(info.user, image["owner"]):
            raise GameError(403, "forbidden", "only the owner or admin can delete this image")
        media_store.delete_media_image(conn, image_id)


@router.post("/adventures/{adventure_id}/map/locations/{card_id}/illustration")
def post_location_illustration(adventure_id: str, card_id: str,
                               mode: str = Form(default="upload"),
                               image_id: str = Form(default="", max_length=64),
                               file: UploadFile | None = File(default=None),
                               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O dono escolhe a ilustração de um lugar do mapa: um arquivo enviado ou
    uma imagem da própria galeria. A ilustração anterior continua na galeria."""
    from app import events, world_map
    if mode not in ("upload", "image_id"):
        raise GameError.bad_request("validation_error", "mode must be upload or image_id")
    content = file.file.read(media_store.MAX_UPLOAD_BYTES + 1) if mode == "upload" and file else b""
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure or not db.can_access_adventure(conn, adventure, info.user):
            raise GameError.not_found(f"adventure {adventure_id} not found")
        if not db.is_adventure_owner(adventure, info.user):
            raise GameError(403, "forbidden", "Só o dono da aventura escolhe a ilustração do lugar.")
        card = db.get_card(conn, adventure_id, card_id)
        if not card or (card.get("type") or "") != "location":
            raise GameError.not_found("location not found")
        if mode == "upload":
            png, width, height = media_store.png_from_upload(content)
            image = media_store.save_adventure_image(
                conn, adventure_id, png, kind="location", ref_id=card_id,
                width=width, height=height, uploaded_by=info.user)
        else:
            if not image_id.strip():
                raise GameError.bad_request("validation_error", "image_id is required")
            image = media_store.copy_into_adventure(
                conn, info.user, image_id.strip(), adventure_id, kind="location", ref_id=card_id)
        world_map.attach_location_image(conn, adventure_id, card_id, image["id"],
                                        state_key=f"{'upload' if mode == 'upload' else 'gallery'}:{image['id']}")
    events.publish(adventure_id, "card_changed", {"card_id": card_id, "action": "updated"})
    return {"status": "ready", "card_id": card_id, "image": db.image_ref(image)}


class CoverRequest(BaseModel):
    image_id: str = Field(min_length=1, max_length=64)


@router.post("/media/covers", status_code=201)
def post_cover(body: CoverRequest, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Copia uma imagem da galeria para servir de capa de publicação ou mundo.

    A capa é mostrada por <img>, que não manda o Bearer: a cópia fica legível
    por quem tiver o link (id aleatório de 128 bits). A imagem original não muda.
    """
    with db.session() as conn:
        image = media_store.create_cover(conn, info.user, body.image_id)
        return {"id": image["id"], "url": image["url"], "cover_image": image["url"]}


@public_router.get("/media/covers/{image_id}")
def get_cover(image_id: str) -> FileResponse:
    with db.session() as conn:
        image = media_store.get_media_image(conn, image_id)
    if not image or image["scope"] != "cover":
        raise GameError.not_found(f"cover {image_id} not found")
    return FileResponse(media_store.media_image_path(image), media_type="image/png",
                        headers={"Cache-Control": "public, max-age=86400"})
