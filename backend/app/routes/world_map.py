"""Mapa vivo, journal e geração de locais por IA."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import auth, db, events, image_client, jobs, settings_store, world_map
from app.deps import get_http_transport
from app.errors import GameError
from app.routes.adventures import _visible_adventure

router = APIRouter()


class LocationGenerateRequest(BaseModel):
    name: str = Field(min_length=2)
    reference: str = ""
    web_search: bool = False


class LocationImageRequest(BaseModel):
    reference: str = ""


@router.get("/adventures/{adventure_id}/map")
def get_map(adventure_id: str,
            info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
        return world_map.map_payload(conn, adventure_id, viewer=info.user)


@router.get("/adventures/{adventure_id}/journal")
def get_journal(adventure_id: str, limit: int = 40,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
        return {"entries": world_map.visible_journal(
            conn, adventure_id, limit=limit, viewer=info.user)}


@router.post("/adventures/{adventure_id}/map/travel/{card_id}")
def post_travel(adventure_id: str, card_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import game_engine
    # A viagem grava o sim_state (XP, encontro): mesmo lock do turno.
    with game_engine.appending(adventure_id) as conn:
        _visible_adventure(conn, adventure_id, info.user)
        try:
            result = world_map.travel(conn, adventure_id, card_id, user=info.user)
        except ValueError as exc:
            if str(exc) == "realm_unknown":
                raise GameError(409, "realm_unknown", "Esse lugar fica num reino que você ainda não conhece.") from exc
            raise GameError(409, "travel_not_allowed", str(exc)) from exc
        if result.get("travelled"):
            events.record(conn, adventure_id, "travel_completed", {"from": result["from"]["id"], "to": card_id},
                          entity_id=card_id, actor=info.user)
        return result


@router.post("/adventures/{adventure_id}/map/travel-link/{link_id}")
def post_travel_link(adventure_id: str, link_id: str,
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Seguir uma saída ainda na névoa: o cliente só conhece o id da rota."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        _visible_adventure(conn, adventure_id, info.user)
        try:
            result = world_map.travel_link(conn, adventure_id, link_id, user=info.user)
        except ValueError as exc:
            if str(exc) == "realm_unknown":
                raise GameError(409, "realm_unknown", "Esse lugar fica num reino que você ainda não conhece.") from exc
            raise GameError(409, "travel_not_allowed", "Essa saída não parte daqui.") from exc
        if result.get("travelled"):
            events.record(conn, adventure_id, "travel_completed",
                          {"from": result["from"]["id"], "to": result["location"]["id"]},
                          entity_id=result["location"]["id"], actor=info.user)
        return result


class AreaRequest(BaseModel):
    name: str = Field(default="", max_length=80)


@router.post("/adventures/{adventure_id}/map/area")
def post_area(adventure_id: str, body: AreaRequest,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import game_engine
    from app.sim import quests
    with game_engine.appending(adventure_id) as conn:
        _visible_adventure(conn, adventure_id, info.user)
        try:
            result = world_map.set_area(conn, adventure_id, body.name)
        except quests.QuestError as exc:
            raise GameError(404, exc.code, exc.message) from exc
        except ValueError as exc:
            raise GameError(409, "area_not_allowed", str(exc)) from exc
        events.record(conn, adventure_id, "area_changed", {"area": result["area"]}, actor=info.user)
        return {**world_map.map_payload(conn, adventure_id, viewer=info.user), "note": result["note"]}


@router.post("/adventures/{adventure_id}/map/reveal/{card_id}")
def post_reveal(adventure_id: str, card_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
        try:
            world_map.reveal_location(conn, adventure_id, card_id)
        except ValueError as exc:
            code = str(exc)
            if code == "location_not_found":
                raise GameError.not_found("location not found") from exc
            raise GameError(409, "reveal_not_allowed", code) from exc
        events.record(conn, adventure_id, "location_revealed", {"card_id": card_id}, entity_id=card_id, actor=info.user)
        return world_map.map_payload(conn, adventure_id, viewer=info.user)


class WorldTypeRequest(BaseModel):
    world_type: str


@router.post("/adventures/{adventure_id}/map/world-type")
def post_world_type(adventure_id: str, body: WorldTypeRequest,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
        try:
            world_map.set_world_type(conn, adventure_id, body.world_type)
        except ValueError as exc:
            raise GameError(422, "invalid_world_type", str(exc)) from exc
        return {"world_type": body.world_type}


@router.post("/adventures/{adventure_id}/map/locations")
def post_generate_location(adventure_id: str, body: LocationGenerateRequest,
                           transport: Any = Depends(get_http_transport),
                           info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
        llm_cfg = settings_store.effective_llm_settings(conn)
        try:
            result = world_map.generate_location(
                conn, adventure_id, name=body.name, reference=body.reference,
                llm_cfg=llm_cfg, transport=transport, web_search=body.web_search,
            )
        except ValueError as exc:
            raise GameError(422, "location_generation_failed", str(exc)) from exc
        return result


@router.post("/adventures/{adventure_id}/map/locations/{card_id}/image")
def post_location_image(adventure_id: str, card_id: str,
                        body: LocationImageRequest,
                        transport: Any = Depends(get_http_transport),
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        # Só quem participa da aventura vê o mapa ou mexe nele.
        adventure = _visible_adventure(conn, adventure_id, info.user)
        card = db.get_card(conn, adventure_id, card_id)
        if not adventure or not card or (card.get("type") or "") != "location":
            raise GameError.not_found("location not found")
        if not world_map.location_visible(conn, adventure_id, card_id):
            raise GameError.not_found("location not found")
        prompt = world_map.generate_location_prompt(conn, adventure_id, card, adventure)
        if body.reference.strip():
            prompt = f"{prompt}, visual reference: {body.reference.strip()}"[:1400]
        img_cfg = image_client.effective_settings(conn, adventure_id)
        if not img_cfg["enabled"]:
            raise GameError(503, "image_generation_disabled", "Image generation is disabled")
        cache_key = image_client.request_key(img_cfg, prompt, width=1344, height=768)
        cached = db.find_cached_image(conn, adventure_id, kind="location", ref_id=card_id,
                                      cache_key=cache_key)
        if cached:
            world_map.attach_location_image(conn, adventure_id, card_id, cached["id"],
                                            state_key=cache_key[:40])
            return {"status": "ready", "image": db.image_ref(cached)}
        job = jobs.enqueue(
            conn, "location_image", adventure_id, card_id,
            {"prompt": prompt, "cache_key": cache_key},
            priority=jobs.PRIORITY_BACKDROP,
            supersede_key=f"location:{card_id}",
        )
        return {"status": "pending", "job_id": job["id"]}
