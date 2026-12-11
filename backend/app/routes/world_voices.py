"""Vozes do mundo para as telas que escolhem voz.

- GET /adventures/{aid}/world-voices   elenco do mundo desta aventura
- GET /scenarios/{sid}/world-voices    elenco declarado no cenário (dono ou admin)
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app import access, auth, db, world_voices
from app.errors import GameError

router = APIRouter()


def _payload(voices: list[dict]) -> dict:
    return {"voices": voices,
            "tag_groups": {group: list(tags) for group, tags in world_voices.TAG_GROUPS.items()}}


@router.get("/adventures/{adventure_id}/world-voices")
def get_adventure_voices(adventure_id: str,
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app.sim import state as sim_state
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure or not db.can_access_adventure(conn, adventure, info.user):
            raise GameError.not_found(f"adventure {adventure_id} not found")
        world = sim_state.load(adventure).get("world")
        return _payload(world_voices.of_config(world))


@router.get("/scenarios/{scenario_id}/world-voices")
def get_scenario_voices(scenario_id: str,
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = db.get_scenario(conn, scenario_id)
        if not scenario:
            raise GameError.not_found(f"scenario {scenario_id} not found")
        if not access.can_manage(info.user, scenario["owner"]):
            raise GameError(403, "forbidden", "only the owner or admin can read this scenario's voices")
        return _payload(world_voices.of_config(scenario.get("world_config")))
