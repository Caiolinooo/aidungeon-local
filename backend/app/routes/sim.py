"""Motor de regras e Modo Vida: pack, relógio, actor e rolagem no servidor."""

from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import auth, db, events, npc_assets
from app.deps import get_http_transport
from app.errors import GameError
from app.routes.adventures import _managed_adventure, _visible_adventure
from app.schemas import (
    ArcIn, ArcReveal, ArcStatusIn, FactionIn, FactionRepIn, NarrativeEventIn, QuestCreate, QuestPatch, QuestTransition,
    QuestTriggerCreate,
)
from app.sim import (
    dice, ending, gear, intent, life, packs, progress, quests, rng as sim_rng, rules, runtime, society,
    state, story, traits, triggers, world,
)

router = APIRouter()


class PackBody(BaseModel):
    pack: str = ""


class LifeBody(BaseModel):
    enabled: bool
    wage_per_hour: int = 5


class AdvanceBody(BaseModel):
    minutes: int = Field(ge=1, le=720)
    activity: str

class PlaybackBody(BaseModel):
    running: bool
    speed: Literal[1, 4, 20] | None = None


class StepBody(BaseModel):
    minutes: int = Field(ge=1, le=60)


class CatchupBody(BaseModel):
    minutes: int = Field(default=24 * 60, ge=1, le=24 * 60)
    key: str = "catchup"


class InventoryRow(BaseModel):
    name: str
    qty: int = 1
    equipped: str = ""


class ActorBody(BaseModel):
    resync: bool = False
    abilities: dict[str, int] | None = None
    skills: dict[str, int] | None = None
    proficient: list[str] | None = None
    inventory: list[InventoryRow] | None = None
    hp: int | None = None
    hp_max: int | None = None
    gold: int | None = None
    level: int | None = None
    xp: int | None = None


class EndingBody(BaseModel):
    """Dono encerra (`result`) ou reabre (`reopen`) a aventura."""
    result: Literal["win", "lose", "end"] | None = None
    reopen: bool = False
    text: str = Field(default="", max_length=300)


class PartyBody(BaseModel):
    card_id: str = Field(min_length=1, max_length=80)
    band: Literal["weak", "normal", "tough"] = "normal"


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class OptionsBody(BaseModel):
    """Opções do motor por aventura. Campo ausente fica como está."""
    npc_tactics_llm: bool | None = None
    mode: str | None = None


class WorldApplyBody(BaseModel):
    config: dict


class RollBody(BaseModel):
    expr: str
    mode: str = ""


_PACKS = ("", "d20", "d100")


def _publish(adventure_id: str) -> None:
    events.publish(adventure_id, "sim_changed", {})


def _legacy_inventory(ui_state: dict) -> list | None:
    if not isinstance(ui_state, dict):
        return None
    named = ui_state.get("inventory")
    if isinstance(named, list):
        return named
    for value in ui_state.values():
        if isinstance(value, list) and value and all(
            isinstance(row, dict) and "name" in row for row in value
        ):
            return value
    return None


def _clock_view(sim: dict, user: str, playback: dict | None = None) -> dict | None:
    life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
    if not life_state:
        return None
    day = max(1, int(life_state.get("day") or 1))
    minute = int(life_state.get("minute") or 0)
    week, season = life.weekday_season(day)
    npcs = []
    bucket = life_state.get("npcs") if isinstance(life_state.get("npcs"), dict) else {}
    for card_id, npc in bucket.items():
        if not isinstance(npc, dict):
            continue
        needs = npc.get("needs") if isinstance(npc.get("needs"), dict) else {}
        npcs.append({
            "card_id": card_id,
            "name": npc.get("name") or "",
            "activity": npc.get("activity") or "",
            "place": npc.get("place") or "",
            "reason": npc.get("reason") or "",
            "agenda_next": npc.get("agenda_next") if isinstance(npc.get("agenda_next"), dict) else None,
            "needs": needs,
            "mood": life.mood(needs),
        })
    relations = []
    raw = life_state.get("relations") if isinstance(life_state.get("relations"), dict) else {}
    for key, value in raw.items():
        if not isinstance(key, str) or "|" not in key:
            continue
        left, right = key.split("|", 1)
        relations.append({
            "a": left, "b": right,
            "label": life.relation_label(int(value or 0)),
            "value": int(value or 0),
        })
    reactions = []
    raw_rx = life_state.get("reactions") if isinstance(life_state.get("reactions"), list) else []
    for item in raw_rx[-10:]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if text:
            reactions.append({
                "day": int(item.get("day") or day),
                "clock": str(item.get("clock") or ""),
                "text": text,
            })
    playback = playback or {"running": False, "speed": 1}
    return {
        "enabled": bool(life_state.get("enabled")),
        "running": bool(playback.get("running")),
        "speed": int(playback.get("speed") or 1),
        "day": day,
        "minute": minute,
        "clock": life.clock(minute),
        "weekday": week,
        "season": season,
        "npcs": npcs,
        "relations": relations,
        "reactions": reactions,
    }


def _quest_lists(adventure: dict, sim: dict, user: str) -> dict:
    owner = db.is_adventure_owner(adventure, user)
    if owner:
        world_view = {
            "arcs": list(story.arcs_of(sim).values()),
            "events": list(story.events_of(sim).values()),
            "flags": dict(story.flags_of(sim)),
        }
    else:
        world_view = {**story.public(sim), "flags": {}}
    return {
        "quests": quests.public_quests(sim, owner=owner),
        "triggers": quests.public_triggers(sim, owner=owner),
        **world_view,
    }


def _view(adventure: dict, user: str, conn=None) -> dict:
    sim = state.load(adventure)
    key = state.actor_key(user)
    actor = (sim.get("actors") or {}).get(key)
    foes = [
        foe for foe in (sim.get("foes") or {}).values()
        if isinstance(foe, dict) and not foe.get("dead")
    ]
    from app.sim import shops
    listed = _quest_lists(adventure, sim, user)
    view = _full_view(adventure, sim, user, actor, foes, shops, listed, conn)
    if conn is not None:
        from app import item_meta, settings_store
        item_meta.decorate(conn, adventure["id"], view["items"])
        game = settings_store.game_settings(conn)
        view["item_options"] = {"tiers": game["item_tiers"], "artwork": game["item_artwork"]}
    return view


def _full_view(adventure: dict, sim: dict, user: str, actor, foes: list, shops, listed: dict, conn) -> dict:
    return {
        "pack": sim.get("pack") or "",
        "packs": packs.list_packs(),
        "shops": list(shops.merchants(sim).values()),
        "actor": actor if isinstance(actor, dict) else None,
        "foes": foes,
        "life": _clock_view(
            sim, user, runtime.get_playback(conn, adventure["id"]) if conn is not None else None
        ),
        "quests": listed["quests"],
        "triggers": listed["triggers"],
        "arcs": listed["arcs"],
        "events": listed["events"],
        "flags": listed["flags"],
        "owner": db.is_adventure_owner(adventure, user),
        "options": {"npc_tactics_llm": sim.get("npc_tactics_llm") is True},
        "modes": [
            {key: row.get(key) for key in ("id", "name", "description", "difficulty")}
            for row in world.modes(sim)
        ],
        "mode": world.mode(sim)["id"],
        "factions": _factions_view(sim),
        "skills": society.public_skills(actor if isinstance(actor, dict) else None, sim),
        **_character_view(sim, actor if isinstance(actor, dict) else None),
    }


def _character_view(sim: dict, actor: dict | None) -> dict:
    from app.sim import party as party_mod, premade, realms
    pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
    return {
        "progress": progress.view(sim, actor, pack),
        "items": gear.public_items(sim, actor, pack),
        "slots": gear.slots(sim),
        "armor_class": gear.armor_class(actor) if actor else None,
        "resources": gear.public_resources(sim, actor),
        "traits": traits.public(sim, actor, pack),
        "party": party_mod.public(sim),
        "ended": ending.ended(sim),
        "premade": premade.public(sim, actor),
        "attribute_names": world.attribute_names(sim),
        "realms": realms.public(sim),
    }


def _mutate_actor(adventure_id: str, user: str, fn) -> dict:
    """Mudança do próprio personagem (gastar ponto, equipar, escolher traço)."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, user)
        sim = state.load(adventure)
        pack_id = sim.get("pack") or ""
        pack = packs.load_pack(pack_id) if pack_id else None
        life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
        if not pack_id and not (life_state and life_state.get("enabled")):
            raise GameError(409, "sim_off", "ligue um sistema de regras ou o Modo Vida")
        stats_raw, title = _sheet_stats(conn, adventure_id, user)
        actor = rules.ensure_actor(sim, pack, user, title, stats_raw)
        card = db.player_character(conn, adventure_id, user)
        progress.seed_from_sheet(sim, actor, pack, npc_assets.parse_sheet((card or {}).get("sheet") or ""))
        try:
            note = fn(sim, actor, pack)
        except quests.QuestError as exc:
            _raise_quest(exc)
        gear.refresh(sim, actor, pack)
        db.set_sim_state(conn, adventure_id, sim)
        events.record(conn, adventure_id, "actor_updated", {"username": user},
                      actor=user, entity_id=state.actor_key(user))
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, user, conn)
    payload["note"] = note or ""
    _publish(adventure_id)
    return payload


@router.post("/{adventure_id}/sim/ending")
def post_ending(adventure_id: str, body: EndingBody,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    def apply(sim: dict) -> None:
        if body.reopen:
            ending.reopen(sim)
        elif body.result:
            ending.finish(sim, body.result, body.text)
    return _mutate_quests(adventure_id, info.user, apply)


@router.post("/{adventure_id}/sim/party")
def post_party(adventure_id: str, body: PartyBody,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app.sim import party

    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        card = db.get_card(conn, adventure_id, body.card_id)
    if not card or (card.get("type") or "") != "character" or card.get("player_username"):
        raise GameError(404, "party_not_found", "personagem não encontrado")

    def apply(sim: dict) -> None:
        pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
        party.join(sim, pack, card_id=str(card["id"]), name=card.get("title") or "", band=body.band)
    return _mutate_quests(adventure_id, info.user, apply)


@router.delete("/{adventure_id}/sim/party/{key}")
def delete_party(adventure_id: str, key: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app.sim import party
    return _mutate_quests(adventure_id, info.user, lambda sim: party.leave(sim, key))


@router.post("/{adventure_id}/sim/actor/attribute")
def post_attribute(adventure_id: str, body: NameBody,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_actor(adventure_id, info.user,
                         lambda sim, actor, pack: progress.spend_attribute(sim, actor, pack, body.name))


@router.post("/{adventure_id}/sim/actor/equip")
def post_equip(adventure_id: str, body: NameBody,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_actor(adventure_id, info.user,
                         lambda sim, actor, pack: gear.equip(sim, actor, pack, body.name))


@router.post("/{adventure_id}/sim/actor/unequip")
def post_unequip(adventure_id: str, body: NameBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_actor(adventure_id, info.user,
                         lambda sim, actor, pack: gear.unequip(sim, actor, pack, body.name))


@router.post("/{adventure_id}/sim/actor/traits")
def post_trait(adventure_id: str, body: NameBody,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_actor(adventure_id, info.user,
                         lambda sim, actor, pack: traits.choose(sim, actor, pack, body.name))


@router.delete("/{adventure_id}/sim/actor/traits/{name}")
def delete_trait(adventure_id: str, name: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
    return _mutate_actor(adventure_id, info.user,
                         lambda sim, actor, pack: traits.drop(sim, actor, pack, name))


@router.post("/{adventure_id}/sim/actor/premade")
def post_premade(adventure_id: str, body: NameBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app.sim import premade
    return _mutate_actor(adventure_id, info.user,
                         lambda sim, actor, pack: premade.choose(sim, actor, pack, body.name))


@router.delete("/{adventure_id}/sim/actor/powers/{name}")
def delete_learned_power(adventure_id: str, name: str,
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app.sim import learning

    # Cada jogador esquece os próprios poderes aprendidos.
    def forget(sim, actor, pack):
        if not learning.forget(actor, name):
            raise quests.QuestError("power_not_found", f"{name} não é um poder aprendido")
        return f"{name} esquecido."
    return _mutate_actor(adventure_id, info.user, forget)


def _factions_view(sim: dict) -> list[dict]:
    stages = society.faction_stages(sim)
    return [
        {**row, "stage": society.stage_name(stages, int(row.get("rep") or 0))}
        for row in society.factions_of(sim).values() if isinstance(row, dict)
    ]


def _sheet_stats(conn, adventure_id: str, user: str) -> tuple[dict | None, str]:
    card = db.player_character(conn, adventure_id, user) if user else None
    sheet = npc_assets.parse_sheet((card or {}).get("sheet") or "")
    stats_raw = sheet.get("stats") if isinstance(sheet.get("stats"), dict) else None
    title = ((card or {}).get("title") or "").strip() or user or "Jogador"
    return stats_raw, title


@router.get("/{adventure_id}/sim")
def get_sim(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        return _view(adventure, info.user, conn)


def _hud_view(sim: dict, user: str) -> dict:
    """Barra da cena: o estado persistente que o jogador vê a cada turno.

    Só dados públicos: missões visíveis ao jogador, inimigos engajados, grupo.
    """
    from app.sim import combat, effects, party as party_mod
    life_on = isinstance(sim.get("life"), dict) and bool(sim["life"].get("enabled"))
    engine_on = bool(sim.get("pack") or life_on or story.has_world(sim))
    actor = (sim.get("actors") or {}).get(state.actor_key(user))
    actor_view = None
    if isinstance(actor, dict):
        pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
        prog = progress.view(sim, actor, pack) or {}
        resources = actor.get("resources") if isinstance(actor.get("resources"), dict) else {}
        gold = resources.get("gold")
        actor_view = {
            "name": actor.get("name") or "",
            "hp": actor.get("hp"),
            "hp_max": actor.get("hp_max"),
            "down": bool(actor.get("down")),
            "level": prog.get("level"),
            "xp": prog.get("xp"),
            "next_xp": prog.get("next_xp"),
            "title": prog.get("title") or "",
            "gold": int(gold) if isinstance(gold, (int, float)) and not isinstance(gold, bool) else None,
            "currency": effects.currency(sim),
            "points": prog.get("points") or 0,
        }
    visible = quests.public_quests(sim, owner=False)
    open_rows = [row for row in visible if row.get("status") in ("accepted", "available")]
    chosen = next((row for row in open_rows if row.get("status") == "accepted"), None) \
        or (open_rows[0] if open_rows else None)
    quest = None
    if chosen:
        progress_row = chosen.get("progress") if isinstance(chosen.get("progress"), dict) else {}
        quest = {
            "id": chosen.get("id"), "title": chosen.get("title") or "", "status": chosen.get("status"),
            "progress": {"value": int(progress_row.get("value") or 0),
                         "target": int(progress_row.get("target") or 0)},
        }
    here = sim.get("here") if isinstance(sim.get("here"), dict) else None
    mode_row = world.mode(sim) if engine_on else None
    return {
        "engine": engine_on,
        "turn": int(sim.get("turn") or 0),
        "mode": {"id": mode_row.get("id"), "name": mode_row.get("name")} if mode_row else None,
        "actor": actor_view,
        "here": ({"card_id": here.get("card_id"), "title": here.get("title") or "",
                  "region": here.get("region") or ""} if here and here.get("title") else None),
        "quest": quest,
        "quests_open": len(open_rows),
        "party": [
            {"key": row.get("key"), "name": row.get("name") or "",
             "hp": row.get("hp"), "hp_max": row.get("hp_max")}
            for row in party_mod.public(sim)
        ],
        "foes": [
            {"name": foe.get("name") or "Inimigo", "hp": foe.get("hp"), "hp_max": foe.get("hp_max")}
            for _, foe in combat.active_foes(sim)
        ],
        "ended": ({key: ended_row.get(key) for key in ("result", "name", "turn")}
                  if (ended_row := ending.ended(sim)) else None),
    }


@router.get("/{adventure_id}/sim/hud")
def get_hud(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
    return _hud_view(state.load(adventure), info.user)


@router.post("/{adventure_id}/sim/items/enrich")
def post_enrich_items(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth),
                      transport=Depends(get_http_transport)) -> dict:
    """Dá nível aos itens novos do inventário e pede os ícones que faltam.

    Só faz o que estiver ligado em Configurações > Qualidade do jogo. A tela
    chama de novo enquanto `pending` for maior que zero.
    """
    from app import image_client, item_meta, settings_store

    def inventory(conn) -> tuple[dict, list[dict], dict | None]:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        actor = (sim.get("actors") or {}).get(state.actor_key(info.user))
        pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
        return adventure, gear.public_items(sim, actor if isinstance(actor, dict) else None, pack), actor

    with db.session() as conn:
        adventure, items, actor = inventory(conn)
        game = settings_store.game_settings(conn)
        missing = item_meta.untiered(conn, adventure_id, items) if game["item_tiers"] else []
        llm_cfg = settings_store.effective_llm_settings(conn)
    # A classificação sai fora da transação: são alguns segundos de LLM.
    graded = item_meta.classify(
        llm_cfg, missing[:item_meta.TIER_BATCH], premise=adventure.get("plot_essentials") or "",
        level=int((actor or {}).get("level") or 1) if isinstance(actor, dict) else 1,
        transport=transport) if missing else {}
    with db.session() as conn:
        adventure, items, _ = inventory(conn)
        item_meta.save_tiers(conn, adventure_id, graded)
        pending = max(0, len(missing) - len(graded))
        if game["item_artwork"] and image_client.effective_settings(conn).get("enabled"):
            pending += item_meta.queue_art(conn, adventure, items)
        return {"items": item_meta.decorate(conn, adventure_id, items), "pending": pending}


@router.put("/{adventure_id}/sim/pack")
def put_pack(adventure_id: str, body: PackBody,
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    pack_id = body.pack.strip()
    if pack_id not in _PACKS:
        raise GameError(422, "invalid_pack", "pack must be '', 'd20' or 'd100'")
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        sim["pack"] = pack_id
        if pack_id:
            stats_raw, title = _sheet_stats(conn, adventure_id, info.user)
            rules.ensure_actor(
                sim, packs.load_pack(pack_id), info.user, title, stats_raw,
                _legacy_inventory(adventure.get("ui_state") or {}),
            )
        db.set_sim_state(conn, adventure_id, sim)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
    _publish(adventure_id)
    return payload


@router.put("/{adventure_id}/sim/life")
def put_life(adventure_id: str, body: LifeBody,
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import game_engine
    wage = max(0, min(100000, int(body.wage_per_hour)))
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        if body.enabled:
            if not isinstance(sim.get("life"), dict):
                life.enable(sim, wage)
            else:
                sim["life"]["enabled"] = True
                sim["life"]["wage_per_hour"] = wage
        else:
            life.disable(sim)
            runtime.set_playback(conn, adventure_id, False)
        db.set_sim_state(conn, adventure_id, sim)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
    _publish(adventure_id)
    return payload


@router.post("/{adventure_id}/sim/life/advance")
def post_advance(adventure_id: str, body: AdvanceBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    if body.activity not in intent.ACTIVITIES:
        raise GameError(422, "invalid_activity", "unknown activity")
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
        if not life_state or not life_state.get("enabled"):
            raise GameError(409, "life_disabled", "life mode is off")
        cards = db.list_cards(conn, adventure_id)
        stats_raw, title = _sheet_stats(conn, adventure_id, info.user)
        rules.ensure_actor(sim, packs.load_pack(sim.get("pack") or ""), info.user, title, stats_raw)
        rng = sim_rng.gameplay_rng(sim)
        jumped = life.advance(
            sim, body.minutes, body.activity, state.actor_key(info.user),
            cards, rng, 0.25,
        )
        triggers.refresh(conn, adventure_id, sim, user=info.user, cards=cards)
        if jumped.get("crossed_midnight"):
            from app import jobs
            jobs.enqueue_day_tick(conn, adventure_id, reason="clock")
        db.set_sim_state(conn, adventure_id, sim)
        events.record(conn, adventure_id, "sim_advanced", {"minutes": body.minutes, "activity": body.activity}, actor=info.user, sim_day=life_state.get("day"), sim_minute=life_state.get("minute"))
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
    _publish(adventure_id)
    return payload


@router.put("/{adventure_id}/sim/life/playback")
def put_playback(adventure_id: str, body: PlaybackBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
        if not life_state or not life_state.get("enabled"):
            raise GameError(409, "life_disabled", "life mode is off")
        runtime.set_playback(conn, adventure_id, body.running, body.speed)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
        playback = payload["life"]
        created = events.record(
            conn, adventure_id, "life_playback_changed",
            {"running": playback["running"], "speed": playback["speed"]},
            sim_day=playback["day"], sim_minute=playback["minute"],
        )
    events.publish(created)
    _publish(adventure_id)
    return payload


@router.post("/{adventure_id}/sim/life/catchup")
def post_catchup(adventure_id: str, body: CatchupBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
    runtime.catch_up(adventure_id, body.minutes, key=body.key or "catchup")
    with db.session() as conn:
        saved = _visible_adventure(conn, adventure_id, info.user)
        return _view(saved, info.user, conn)


@router.post("/{adventure_id}/sim/life/step")
def post_step(adventure_id: str, body: StepBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
    runtime.run_tick(adventure_id, body.minutes, source="step")
    with db.session() as conn:
        saved = _visible_adventure(conn, adventure_id, info.user)
        return _view(saved, info.user, conn)


@router.put("/{adventure_id}/sim/actor")
def put_actor(adventure_id: str, body: ActorBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        pack = packs.load_pack(sim.get("pack") or "")
        stats_raw, title = _sheet_stats(conn, adventure_id, info.user)
        actor = rules.ensure_actor(sim, pack, info.user, title, stats_raw)
        if body.resync:
            fresh: dict = {"actors": {}}
            rules.ensure_actor(fresh, pack, info.user, title, stats_raw)
            actor["abilities"] = fresh["actors"][state.actor_key(info.user)]["abilities"]
        if body.abilities is not None:
            actor["abilities"] = {
                str(key)[:40]: max(1, min(100, int(value)))
                for key, value in body.abilities.items()
            }
        if body.skills is not None:
            actor["skills"] = {
                str(key)[:80]: max(0, min(200, int(value)))
                for key, value in body.skills.items()
            }
        if body.proficient is not None:
            actor["proficient"] = [str(item)[:80] for item in body.proficient[:40]]
        if body.inventory is not None:
            actor["inventory"] = rules._clean_inventory(
                [row.model_dump() for row in body.inventory[:40]]
            )
        if body.hp_max is not None:
            actor["hp_max"] = max(1, min(9999, int(body.hp_max)))
        if body.hp is not None:
            cap = actor.get("hp_max")
            hp = max(0, int(body.hp))
            if isinstance(cap, int):
                hp = min(hp, cap)
            actor["hp"] = hp
        if body.gold is not None:
            resources = actor.setdefault("resources", {"gold": 0, "san": None})
            resources["gold"] = max(0, min(1000000, int(body.gold)))
        if body.level is not None:
            actor["level"] = max(1, min(30, int(body.level)))
        if body.xp is not None:
            actor["xp"] = max(0, min(1000000, int(body.xp)))
        gear.refresh(sim, actor, pack)
        db.set_sim_state(conn, adventure_id, sim)
        events.record(conn, adventure_id, "actor_updated", {"username": info.user}, actor=info.user, entity_id=state.actor_key(info.user))
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
    _publish(adventure_id)
    return payload


@router.post("/{adventure_id}/sim/roll")
def post_roll(adventure_id: str, body: RollBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible_adventure(conn, adventure_id, info.user)
    mode = body.mode if body.mode in ("", "adv", "dis") else ""
    expr = body.expr or ""
    try:
        if not (expr.strip().lower() == "d20" and mode in ("adv", "dis")):
            dice.parse(expr)
    except ValueError as exc:
        raise GameError(422, "invalid_dice", str(exc)) from exc
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        rng = sim_rng.gameplay_rng(sim)
        try:
            if expr.strip().lower() == "d20" and mode in ("adv", "dis"):
                chosen, rolls = dice.roll_d20(rng, mode)
                result = {"expr": "d20", "rolls": rolls, "modifier": 0, "total": chosen}
            else:
                rolled = dice.roll(expr, rng)
                result = {
                    "expr": rolled.expr,
                    "rolls": rolled.rolls,
                    "modifier": rolled.modifier,
                    "total": rolled.total,
                }
        except ValueError as exc:
            raise GameError(422, "invalid_dice", str(exc)) from exc
        db.set_sim_state(conn, adventure_id, sim)
    return result


class ActionBody(BaseModel):
    """Ação mecânica direta (sem LLM): o jogador clicou, o servidor rola."""
    kind: str
    quest_id: str = ""
    target: str = ""
    toughness: str = "normal"
    hostile: bool = False
    weapon: str = ""
    item: str = ""
    skill: str = ""
    ability: str = ""
    gold: int = 0
    difficulty: str = "medium"
    advantage: str = ""
    minutes: int = 5
    heal: bool = False


_ACTION_KINDS = ("attack", "skill", "save", "use_item", "buy", "sell", "take", "rest", "accept_quest", "deliver")


@router.post("/{adventure_id}/sim/action")
def post_action(adventure_id: str, body: ActionBody,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    if body.kind not in _ACTION_KINDS:
        raise GameError(422, "invalid_kind", "unknown action kind")
    from app import game_engine
    minutes = max(1, min(720, int(body.minutes or 5)))
    activity = "rest"
    if body.kind == "rest" and minutes >= 360:
        activity = "sleep"
    elif body.kind != "rest":
        activity = "other"
    raw = intent.normalize({
        "kind": body.kind, "ability": body.ability, "skill": body.skill,
        "target": body.target, "toughness": body.toughness, "hostile": body.hostile,
        "weapon": body.weapon, "item": body.item, "gold": body.gold,
        "difficulty": body.difficulty, "advantage": body.advantage,
        "minutes": minutes, "activity": activity, "shock": "none", "heal": body.heal,
    })
    raw["quest_id"] = body.quest_id
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        pack_id = sim.get("pack") or ""
        life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
        life_on = bool(life_state and life_state.get("enabled"))
        if not pack_id and not life_on:
            raise GameError(409, "sim_off", "rules and life mode are off")
        pack = packs.load_pack(pack_id)
        if ending.ended(sim):
            raise GameError(409, "adventure_ended", "A aventura terminou. O dono pode reabri-la.")
        quests_before = state.snapshot(sim)
        cards = db.list_cards(conn, adventure_id)
        stats_raw, title = _sheet_stats(conn, adventure_id, info.user)
        actor = rules.ensure_actor(sim, pack, info.user, title, stats_raw)
        key = state.actor_key(info.user)
        penalty = life.penalty(actor, pack) if life_on else 0
        rng = sim_rng.gameplay_rng(sim)
        was_down = bool(actor.get("down"))
        resolution = rules.resolve(sim, pack, raw, key, cards, penalty, rng)
        if resolution.refusal:
            raise GameError(409, "rules_refused", resolution.refusal)
        ending.on_down(sim, actor, was_down)
        progress.on_quests(sim, quests_before, pack)
        triggers.refresh(conn, adventure_id, sim, user=info.user, cards=cards)
        time_info = None
        if life_on:
            time_info = life.advance(
                sim, int(raw.get("minutes") or 5), raw.get("activity") or "other",
                key, cards, rng, 0.25,
            )
            triggers.refresh(conn, adventure_id, sim, user=info.user, cards=cards)
            if time_info.get("crossed_midnight"):
                from app import jobs
                jobs.enqueue_day_tick(conn, adventure_id, reason="clock")
        for card_id, status in resolution.card_status.items():
            card = db.get_card(conn, adventure_id, card_id)
            if not card:
                continue
            sheet = npc_assets.parse_sheet(card.get("sheet") or "")
            sheet["status"] = status
            db.update_card(conn, adventure_id, card_id, {
                "sheet": json.dumps(sheet, ensure_ascii=False),
            })
        db.set_sim_state(conn, adventure_id, sim)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
        payload["resolution"] = {
            "steps": resolution.steps,
            "changes": resolution.changes,
            "time": time_info,
        }
    _publish(adventure_id)
    return payload


def _raise_quest(exc: quests.QuestError) -> None:
    status = {
        "quest_not_found": 404, "trigger_not_found": 404, "event_not_found": 404,
        "arc_not_found": 404, "faction_not_found": 404, "invalid_transition": 409,
        "invalid_mode": 422, "invalid_world": 422,
        "item_not_found": 404, "trait_not_found": 404, "no_points": 409, "trait_taken": 409,
        "trait_locked": 409, "trait_excluded": 409, "attribute_cap": 409, "not_equippable": 409,
        "party_not_found": 404, "party_full": 409, "invalid_end": 422,
        "premade_not_found": 404, "premade_locked": 409, "premade_required": 409,
        "power_not_found": 404, "area_not_found": 404, "realm_not_found": 404,
    }.get(exc.code, 422)
    raise GameError(status, exc.code, exc.message) from exc


def _mutate_quests(adventure_id: str, user: str, fn) -> dict:
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, user)
        sim = state.load(adventure)
        before = state.snapshot(sim)
        try:
            fn(sim)
        except quests.QuestError as exc:
            _raise_quest(exc)
        pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
        progress.on_quests(sim, before, pack)
        db.set_sim_state(conn, adventure_id, sim)
        events.record(conn, adventure_id, "quest_updated", {"quests": sim.get("quests") or {}}, actor=user)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, user, conn)
    _publish(adventure_id)
    return payload


@router.get("/{adventure_id}/sim/quests")
def get_quests(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        return _quest_lists(adventure, sim, info.user)


@router.post("/{adventure_id}/sim/quests")
def post_quest(adventure_id: str, body: QuestCreate,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: quests.create(sim, body.model_dump()))


@router.patch("/{adventure_id}/sim/quests/{quest_id}")
def patch_quest(adventure_id: str, quest_id: str, body: QuestPatch,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    data = body.model_dump(exclude_unset=True)
    return _mutate_quests(
        adventure_id, info.user, lambda sim: quests.update(sim, quest_id, data),
    )


@router.post("/{adventure_id}/sim/quests/{quest_id}/transition")
def post_quest_transition(adventure_id: str, quest_id: str, body: QuestTransition,
                          info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    data = body.model_dump(exclude_unset=True)
    return _mutate_quests(
        adventure_id, info.user, lambda sim: quests.transition(sim, quest_id, data),
    )


@router.delete("/{adventure_id}/sim/quests/{quest_id}")
def delete_quest(adventure_id: str, quest_id: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: quests.delete(sim, quest_id))


@router.post("/{adventure_id}/sim/triggers")
def post_trigger(adventure_id: str, body: QuestTriggerCreate,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: quests.add_trigger(sim, body.model_dump()))


@router.delete("/{adventure_id}/sim/triggers/{trigger_id}")
def delete_trigger(adventure_id: str, trigger_id: str,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: quests.delete_trigger(sim, trigger_id))


@router.put("/{adventure_id}/sim/options")
def put_options(adventure_id: str, body: OptionsBody,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    def apply(sim: dict) -> None:
        if body.npc_tactics_llm is not None:
            sim["npc_tactics_llm"] = body.npc_tactics_llm
        if body.mode is not None:
            world.set_mode(sim, body.mode)
    return _mutate_quests(adventure_id, info.user, apply)


@router.post("/{adventure_id}/sim/world")
def post_world(adventure_id: str, body: WorldApplyBody,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Aplica um JSON de mundo a uma aventura já em curso (sem duplicar o que existe)."""
    import json
    if len(json.dumps(body.config, ensure_ascii=False)) > world.MAX_CHARS:
        raise GameError(422, "world_too_large", "o JSON do mundo passou do limite")
    return _mutate_quests(adventure_id, info.user, lambda sim: world.install(sim, body.config))


@router.post("/{adventure_id}/sim/factions")
def post_faction(adventure_id: str, body: FactionIn,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: society.define_faction(sim, body.model_dump()))


@router.post("/{adventure_id}/sim/factions/{faction_id}/rep")
def post_faction_rep(adventure_id: str, faction_id: str, body: FactionRepIn,
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: society.adjust(sim, faction_id, body.delta))


@router.delete("/{adventure_id}/sim/factions/{faction_id}")
def delete_faction(adventure_id: str, faction_id: str,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: society.delete_faction(sim, faction_id))


@router.post("/{adventure_id}/sim/events")
def post_event(adventure_id: str, body: NarrativeEventIn,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: story.define_event(sim, body.model_dump()))


@router.post("/{adventure_id}/sim/events/{event_id}/start")
def post_event_start(adventure_id: str, event_id: str,
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: story.start_event(sim, event_id))


@router.delete("/{adventure_id}/sim/events/{event_id}")
def delete_event(adventure_id: str, event_id: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: story.delete_event(sim, event_id))


@router.post("/{adventure_id}/sim/arcs")
def post_arc(adventure_id: str, body: ArcIn,
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: story.define_arc(sim, body.model_dump()))


@router.post("/{adventure_id}/sim/arcs/{arc_id}/reveal")
def post_arc_reveal(adventure_id: str, arc_id: str, body: ArcReveal,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: story.reveal(sim, arc_id, body.index))


@router.put("/{adventure_id}/sim/arcs/{arc_id}/status")
def put_arc_status(adventure_id: str, arc_id: str, body: ArcStatusIn,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(
        adventure_id, info.user, lambda sim: story.set_arc_status(sim, arc_id, body.status),
    )


@router.delete("/{adventure_id}/sim/arcs/{arc_id}")
def delete_arc(adventure_id: str, arc_id: str,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_quests(adventure_id, info.user, lambda sim: story.delete_arc(sim, arc_id))


triggers.install_hooks()
