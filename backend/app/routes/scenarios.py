"""Router /api/scenarios — biblioteca de scenarios (CRUD completo v0.9.0)."""

from __future__ import annotations

import logging

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import access, auth, db
from app.errors import GameError
from app.schemas import ScenarioCreate, ScenarioUpdate

log = logging.getLogger("app.scenarios")

router = APIRouter()


class WorldBody(BaseModel):
    config: dict[str, Any]


def _public(scenario: dict) -> dict:
    """O JSON de mundo guarda segredos de arco: só sai pela rota /world, ao dono."""
    out = dict(scenario)
    world_config = out.pop("world_config", None)
    out["has_world"] = bool(world_config)
    return out


@router.get("/world/template")
def world_template() -> dict:
    from app.sim import world
    return {"config": world.TEMPLATE}


@router.post("/world/validate")
def validate_world(body: WorldBody, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app.sim import world
    clean, errors, warnings = world.validate(body.config)
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _managed(conn, scenario_id: str, user: str) -> dict:
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    if not access.can_manage(user, scenario["owner"]):
        raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
    return scenario


@router.get("/{scenario_id}/world")
def get_world(scenario_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed(conn, scenario_id, info.user)
    return {"config": scenario.get("world_config") or {}}


@router.put("/{scenario_id}/world")
def put_world(scenario_id: str, body: WorldBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    import json
    from app.sim import world
    if len(json.dumps(body.config, ensure_ascii=False)) > world.MAX_CHARS:
        raise GameError(422, "world_too_large", "o JSON do mundo passou do limite")
    _clean, errors, warnings = world.validate(body.config)
    if errors:
        raise GameError(422, "invalid_world", "; ".join(errors[:8]))
    with db.session() as conn:
        _managed(conn, scenario_id, info.user)
        # Guarda o que o autor escreveu (já validado): o conteúdo é instalado
        # pelos mesmos normalizadores quando a aventura nasce.
        scenario = db.set_scenario_world(conn, scenario_id, body.config)
    log.info("scenarios: %s gravou o mundo do cenário %s", info.user, scenario_id)
    return {"config": scenario.get("world_config") or {}, "warnings": warnings}


@router.post("", status_code=201)
def create_scenario(body: ScenarioCreate,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    log.info("scenarios: %s criou o cenário %r", info.user, body.title)
    try:
        with db.session() as conn:
            return _public(db.insert_scenario(
                conn,
                title=body.title,
                description=body.description,
                ai_instructions=body.ai_instructions,
                plot_essentials=body.plot_essentials,
                authors_note=body.authors_note,
                opening_text=body.opening_text,
                story_starts=[s.model_dump() for s in body.story_starts],
                image_style=body.image_style,
                tags=body.tags,
                story_cards=[c.model_dump(exclude_none=True) for c in body.story_cards],
                third_person=body.third_person,
                owner=info.user,
            ))
    except ValueError as exc:
        raise GameError.bad_request("invalid_story_start", str(exc)) from exc


@router.get("")
def list_scenarios(tag: str | None = None, q: str | None = None) -> list[dict]:
    with db.session() as conn:
        return [_public(row) for row in db.list_scenarios(conn, tag=tag, q=q)]


@router.get("/{scenario_id}")
def get_scenario(scenario_id: str) -> dict:
    with db.session() as conn:
        scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    return _public(scenario)


@router.patch("/{scenario_id}")
@router.put("/{scenario_id}")
def patch_scenario(scenario_id: str, body: ScenarioUpdate,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    fields = body.model_dump(exclude_unset=True)
    if "story_cards" in fields and fields["story_cards"] is not None:
        fields["story_cards"] = [
            c.model_dump(exclude_none=True) if hasattr(c, "model_dump") else c
            for c in body.story_cards
        ]
    if "story_starts" in fields and body.story_starts is not None:
        fields["story_starts"] = [s.model_dump() for s in body.story_starts]
    try:
        with db.session() as conn:
            scenario = db.get_scenario(conn, scenario_id)
            if not scenario:
                raise GameError.not_found(f"scenario {scenario_id} not found")
            if not access.can_manage(info.user, scenario["owner"]):
                raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
            return _public(db.update_scenario(conn, scenario_id, **fields))
    except ValueError as exc:
        raise GameError.bad_request("invalid_story_start", str(exc)) from exc


@router.delete("/{scenario_id}")
def delete_scenario(scenario_id: str,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = db.get_scenario(conn, scenario_id)
        if not scenario:
            raise GameError.not_found(f"scenario {scenario_id} not found")
        if not access.can_manage(info.user, scenario["owner"]):
            raise GameError(403, "forbidden", "only the owner or admin can delete this scenario")
        db.delete_scenario(conn, scenario_id)
    return {"deleted": True, "id": scenario_id}

