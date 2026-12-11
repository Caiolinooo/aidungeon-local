"""Vozes do mundo para as telas que escolhem voz.

- GET /adventures/{aid}/world-voices   elenco do mundo desta aventura
- GET /scenarios/{sid}/world-voices    elenco declarado no cenário (dono ou admin)
- PUT /scenarios/{sid}/world-voices    grava o elenco inteiro (editor de vozes)
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import access, auth, db, world_voices
from app.errors import GameError

log = logging.getLogger("aidungeon.world_voices")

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
        voices = world_voices.of_config(scenario.get("world_config"))
        return {**_payload(voices), "unknown_voices": _unknown(conn, info.user, voices)}


def _unknown(conn, username: str, voices: list[dict]) -> list[str]:
    """Ids das vozes do mundo cuja voz do servidor este autor não tem (preset
    que saiu da lista, clone apagado ou de outra pessoa)."""
    from app import settings_store
    presets = set(settings_store.effective_voice_settings(conn)["voices"])
    missing = []
    for row in voices:
        if row["voice"] in presets:
            continue
        cloned = db.get_cloned_voice(conn, row["voice"])
        if cloned is None or not access.can_manage(username, cloned["owner"]):
            missing.append(row["id"])
    return missing


class WorldVoicesBody(BaseModel):
    voices: list[dict] = Field(max_length=world_voices.MAX_VOICES)


@router.put("/scenarios/{scenario_id}/world-voices")
def put_scenario_voices(scenario_id: str, body: WorldVoicesBody,
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Grava o elenco de vozes do mundo sem mexer no resto do JSON de mundo.

    Voz nova ou trocada precisa existir no servidor de voz (preset ou clone
    do autor). Voz removida sai das fichas e dos personagens prontos que
    apontavam para ela."""
    from app import scenario_store
    from app.sim import world, world_ids
    voices, errors = world_voices.clean(body.voices)
    if errors:
        raise GameError(422, "invalid_voices", "; ".join(errors[:8]))
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        scenario = db.get_scenario(conn, scenario_id)
        if not scenario:
            raise GameError.not_found(f"scenario {scenario_id} not found")
        if not access.can_manage(info.user, scenario["owner"]):
            raise GameError(403, "forbidden", "only the owner or admin can change this scenario's voices")
        current = scenario.get("world_config") or {}
        before = {row["id"]: row for row in world_voices.of_config(current)}
        changed = [row for row in voices
                   if row["id"] not in before or before[row["id"]]["voice"] != row["voice"]]
        missing = set(_unknown(conn, info.user, changed))
        if missing:
            names = ", ".join(row["name"] for row in changed if row["id"] in missing)
            raise GameError(422, "unknown_server_voice",
                            f"Escolha uma voz que o servidor de voz tem para: {names}.")
        # O id de origem de uma voz importada volta na exportação: fica como estava.
        for row in voices:
            source_id = before.get(row["id"], {}).get("voyage_id")
            if source_id and "voyage_id" not in row:
                row["voyage_id"] = source_id
        config = {**current}
        if voices:
            config["voices"] = voices
        else:
            config.pop("voices", None)
        removed = set(before) - {row["id"] for row in voices}
        premades = config.get("premade_characters")
        if removed and isinstance(premades, list):
            config["premade_characters"] = [
                {key: value for key, value in row.items()
                 if not (key == "voice_id" and world_voices.clean_id(value) in removed)}
                if isinstance(row, dict) else row
                for row in premades]
        cards = scenario["story_cards"]
        if removed:
            cards = [{key: value for key, value in card.items()
                      if not (key == "voice_id" and world_voices.clean_id(value) in removed)}
                     if isinstance(card, dict) else card
                     for card in cards]
            if cards != scenario["story_cards"]:
                db.update_scenario(conn, scenario_id, story_cards=cards)
        _clean, world_errors, _warnings = world.validate(config) if config else ({}, [], [])
        if world_errors:
            raise GameError(422, "invalid_world", "; ".join(world_errors[:8]))
        saved = world_ids.prepare_save(config, cards, current, scenario["story_cards"]) if config else {}
        scenario = db.set_scenario_world(conn, scenario_id, saved)
        scenario_store.record(conn, scenario_id, info.user)
        stored = world_voices.of_config(scenario.get("world_config"))
        log.info("vozes do mundo: %s gravou %d voz(es) no cenário %s", info.user, len(stored), scenario_id)
        # removed: ids que saíram; a tela tira o `voice_id` das fichas abertas no formulário.
        return {**_payload(stored), "unknown_voices": _unknown(conn, info.user, stored),
                "removed": sorted(removed)}
