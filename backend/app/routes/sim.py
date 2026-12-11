"""Motor de regras e Modo Vida: pack, relógio, actor e rolagem no servidor."""

from __future__ import annotations

import json
import logging
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import auth, consequences, db, events, npc_assets
from app.deps import get_http_transport
from app.errors import GameError
from app import edit_log
from app.routes.adventures import _managed_adventure, _visible_adventure
from app.schemas import (
    ArcIn, ArcReveal, ArcStatusIn, FactionIn, FactionRepIn, NarrativeEventIn, QuestCreate, QuestPatch, QuestTransition,
    QuestTriggerCreate,
)
from app.sim import (
    clock as sim_clock, dice, ending, environment, gear, intent, life, nature, news, packs, progress, quests,
    rng as sim_rng, rules, runtime, society, state, story, survival, traits, triggers, vitality, world,
)

router = APIRouter()
log = logging.getLogger(__name__)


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


class TitleBody(BaseModel):
    """Título escolhido entre os liberados; vazio volta ao automático."""
    title: str = Field(default="", max_length=60)


class GoalBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)


class GoalDoneBody(BaseModel):
    done: bool = True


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
ENDED_MESSAGE = "A aventura terminou. O dono pode reabri-la no Diário."
LIFE_OFF_MESSAGE = "A vida do mundo está desligada nesta aventura."


def _publish(adventure_id: str) -> None:
    events.publish(adventure_id, "sim_changed", {})


def _refuse_if_ended(sim: dict) -> None:
    """Depois do fim, o tempo não anda: nem botão, nem passo, nem recuperação."""
    if ending.ended(sim):
        raise GameError(409, "adventure_ended", ENDED_MESSAGE)


def _require_world(sim: dict) -> None:
    if not _world_on(sim):
        raise GameError(409, "life_disabled", LIFE_OFF_MESSAGE)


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


def _world_on(sim: dict) -> bool:
    """Vida do mundo ligada: o relógio já nasceu e o mundo não a desligou.

    `life.enabled` (o Modo Vida antigo) não decide mais nada; ele só vale para
    a aventura que ainda não passou pela migração (sem `world_on`).
    """
    life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
    if not life_state:
        return False
    section = world.section(sim, "life")
    if isinstance(section, dict) and section.get("enabled") is False:
        return False
    flag = life_state.get("world_on")
    return flag is True or (flag is None and life_state.get("enabled") is True)


def _number(value, default: float = 0.0) -> float:
    if isinstance(value, bool):
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _weather(sim: dict) -> tuple[str | None, str]:
    weather = environment.weather_at(sim)
    return weather, environment.WEATHER_LABEL.get(weather, "") if weather else ""


# Acontecimentos por NPC na aba NPCs.
_NPC_EVENTS = 3


def _npc_events(life_state: dict) -> dict[str, list[str]]:
    """Textos dos últimos acontecimentos de cada NPC, do mais novo ao mais velho."""
    out: dict[str, list[str]] = {}
    rows = life_state.get("events") if isinstance(life_state.get("events"), list) else []
    for event in reversed(rows):
        if not isinstance(event, dict):
            continue
        text = str(event.get("prose") or "").strip() or str(event.get("text") or "").strip()
        actors = event.get("actors") if isinstance(event.get("actors"), list) else []
        if not text:
            continue
        for card_id in dict.fromkeys(a for a in actors if isinstance(a, str)):
            bucket = out.setdefault(card_id, [])
            if len(bucket) < _NPC_EVENTS:
                bucket.append(text)
    return out


def _npc_desires(npc: dict) -> list[dict]:
    from app.sim import npc_sim
    out = []
    for wish in npc.get("desires") if isinstance(npc.get("desires"), list) else ():
        if not isinstance(wish, dict) or not wish.get("kind"):
            continue
        kind = str(wish["kind"])
        label = npc_sim.DESIRE_TEXT.get(kind, kind)
        out.append({
            "kind": kind,
            "label": label[:1].upper() + label[1:],
            "target_name": str(wish.get("target_name") or ""),
            "progress": int(round(max(0.0, min(100.0, _number(wish.get("progress")))))),
        })
    return out[:3]


def _npc_needs(raw) -> dict:
    """As 7 necessidades, inteiras. O registro antigo não tem sede: nasce em 80, como na migração."""
    from app.sim import npc_sim
    raw = raw if isinstance(raw, dict) else {}
    out = {key: int(round(_number(value))) for key, value in raw.items() if isinstance(key, str)}
    for key in nature.NEED_KEYS:
        out.setdefault(key, npc_sim.NEED_START)
    return out


def _clock_view(sim: dict, user: str, playback: dict | None = None) -> dict | None:
    life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
    if not life_state:
        return None
    day = max(1, int(life_state.get("day") or 1))
    minute = int(life_state.get("minute") or 0)
    week, season = life.weekday_season(day)
    weather, weather_label = _weather(sim)
    events_by_npc = _npc_events(life_state)
    npcs = []
    bucket = life_state.get("npcs") if isinstance(life_state.get("npcs"), dict) else {}
    for card_id, npc in bucket.items():
        if not isinstance(npc, dict):
            continue
        needs = _npc_needs(npc.get("needs"))
        deprivation = npc.get("deprivation") if isinstance(npc.get("deprivation"), dict) else {}
        place = npc.get("place") or ""
        npcs.append({
            "card_id": card_id,
            "name": npc.get("name") or "",
            "activity": npc.get("activity") or "",
            "place": place,
            # Registro novo: place é o id do card de local e o nome vem aqui.
            "place_name": str((npc.get("place_name") if "place_name" in npc else place) or ""),
            "reason": npc.get("reason") or "",
            "agenda_next": npc.get("agenda_next") if isinstance(npc.get("agenda_next"), dict) else None,
            "needs": needs,
            "deprivation": {key: _number(deprivation.get(key)) for key in survival.TRACKED},
            "desires": _npc_desires(npc),
            "events": events_by_npc.get(str(card_id), []),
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
        "world_on": _world_on(sim),
        "weather": weather,
        "weather_label": weather_label,
        "news": news.known(life_state),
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
        "quests": quests.public_quests(sim, owner=owner, user=user),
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
        # Estado perto da morte do próprio personagem e aliados que precisam de socorro.
        "vital": vitality.public(actor if isinstance(actor, dict) else None),
        "allies_down": vitality.allies(sim, state.actor_key(user)),
        "item_categories": gear.categories(sim),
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
        "traits": _usable_traits(sim, actor, traits.public(sim, actor, pack)),
        "party": party_mod.public(sim),
        "ended": ending.ended(sim),
        "premade": premade.public(sim, actor),
        "attribute_names": world.attribute_names(sim),
        "realms": realms.public(sim),
    }


def _usable_traits(sim: dict, actor: dict | None, view: dict) -> dict:
    """Aba Regras e atalhos "Usar": cada poder diz se dá para usar agora e por quê."""
    gear.mark_powers(sim, actor, view.get("powers"))
    return view


def _mutate_actor(adventure_id: str, user: str, fn) -> dict:
    """Mudança do próprio personagem (gastar ponto, equipar, escolher traço)."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, user)
        sim = state.load(adventure)
        pack_id = sim.get("pack") or ""
        pack = packs.load_pack(pack_id) if pack_id else None
        if not pack_id and not _world_on(sim):
            raise GameError(409, "sim_off", "ligue um sistema de regras")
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


def _revive_bodies(sim: dict) -> None:
    """Reabrir uma derrota: quem morreu fica de pé (1 PV se tem PV, sede e fome a 50)."""
    for actor in (sim.get("actors") or {}).values():
        if not isinstance(actor, dict) or not actor.get("dead"):
            continue
        no_hp = "hp" in actor and actor.get("hp") is None
        ending._stand(actor, "", revived=True)
        if no_hp:
            actor["hp"] = None  # sem motor de regras não há PV para devolver


def _revive_sheets(conn, adventure_id: str) -> None:
    """Ficha de personagem de jogador marcada como morta volta a viva."""
    for card in db.list_cards(conn, adventure_id):
        if not card.get("player_username"):
            continue
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        if str(sheet.get("status") or "") != "dead":
            continue
        sheet["status"] = "alive"
        db.update_card(conn, adventure_id, card["id"], {"sheet": json.dumps(sheet, ensure_ascii=False)})


@router.post("/{adventure_id}/sim/ending")
def post_ending(adventure_id: str, body: EndingBody,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    lost = {"value": False}

    def apply(sim: dict) -> None:
        if body.reopen:
            lost["value"] = (ending.ended(sim) or {}).get("result") == "lose"
            ending.reopen(sim)
            if lost["value"]:
                _revive_bodies(sim)
        elif body.result:
            ending.finish(sim, body.result, body.text)

    def after(conn, sim: dict) -> None:
        if lost["value"]:
            _revive_sheets(conn, adventure_id)
    return _mutate_quests(adventure_id, info.user, apply, after=after)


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


@router.post("/{adventure_id}/sim/actor/title")
def post_title(adventure_id: str, body: TitleBody,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O jogador escolhe o título do próprio personagem entre os que o nível liberou."""
    return _mutate_actor(adventure_id, info.user,
                         lambda sim, actor, pack: progress.choose_title(sim, actor, body.title))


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
        {**society.public_faction(row), "stage": society.stage_name(stages, int(row.get("rep") or 0))}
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


def _player_nature(sim: dict, adventure: dict | None, card: dict | None, actor) -> dict:
    """Natureza do personagem do jogador agora: o que ele é (perfil ou palavras da
    ficha) mais itens, efeitos e poderes de agora. Perdeu o anel, perdeu a imortalidade."""
    try:
        if isinstance(actor, dict):
            body = actor
            legacy = None if sim.get("pack") else _legacy_inventory((adventure or {}).get("ui_state") or {})
            if legacy:
                body = {**actor, "inventory": list(actor.get("inventory") or []) + list(legacy)}
            title = " ".join(str((card or {}).get("title") or "").split())
            try:
                effects = consequences.active_effects(adventure, target=title) if adventure and title else []
            except Exception:  # efeito estranho na ui_state não derruba a barra
                effects = []
            return life.player_nature(sim, body, card, effects=effects)
        if card:
            sheet = npc_assets.parse_sheet(card.get("sheet") or "")
            profile = sheet.get("life_profile")
            if isinstance(profile, dict) and isinstance(profile.get("nature"), dict):
                return nature.normalize(profile["nature"])
            from app import npc_profile
            items, effects, powers = npc_profile.gather_inputs(adventure or {"sim_state": sim}, card)
            return nature.from_keywords({"entry": card.get("entry") or "", "sheet": sheet},
                                        items, effects, powers)
        return nature.from_keywords({}, items=[])
    except Exception:
        # A barra nunca cai por causa da natureza: fica a comum.
        log.warning("hud: natureza do jogador ilegível", exc_info=True)
        return nature.normalize(None)


def _hud_clock(sim: dict) -> dict:
    life_state = sim["life"]
    day = max(1, int(_number(life_state.get("day"), 1)))
    minute = int(_number(life_state.get("minute"))) % 1440
    week, season = life.weekday_season(day)
    weather, weather_label = _weather(sim)
    return {"day": day, "clock": life.clock(minute), "hour": minute // 60, "weekday": week,
            "season": season, "weather": weather, "weather_label": weather_label}


def _hud_body(sim: dict, actor, nat: dict) -> dict:
    """Necessidades fora do ok, avisos de privação e a natureza quando foge do comum."""
    actor = actor if isinstance(actor, dict) else {}
    needs = actor.get("needs") if isinstance(actor.get("needs"), dict) else {}
    deprivation = actor.get("deprivation") if isinstance(actor.get("deprivation"), dict) else {}
    cfg = survival.settings(sim)
    return {
        "stages": survival.stage_labels(needs, nat) if cfg["enabled"] else [],
        "warnings": survival.warnings(needs, deprivation, cfg, nat),
        "nature": nature.describe(nat),
    }


def _hud_view(sim: dict, user: str, *, adventure: dict | None = None, card: dict | None = None) -> dict:
    """Barra da cena: o estado persistente que o jogador vê a cada turno.

    Só dados públicos: missões visíveis ao jogador, inimigos engajados, grupo.
    `card` é o personagem do jogador (natureza do corpo).
    """
    from app.sim import combat, effects, party as party_mod
    life_on = isinstance(sim.get("life"), dict) and bool(sim["life"].get("enabled"))
    world_on = _world_on(sim)
    engine_on = bool(sim.get("pack") or life_on or world_on or story.has_world(sim))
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
            "dead": bool(actor.get("dead")),
            **vitality.public(actor),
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
             "hp": row.get("hp"), "hp_max": row.get("hp_max"), **vitality.public(row)}
            for row in party_mod.public(sim)
        ],
        "foes": [
            {"name": foe.get("name") or "Inimigo", "hp": foe.get("hp"), "hp_max": foe.get("hp_max")}
            for _, foe in combat.active_foes(sim)
        ],
        "ended": ({key: ended_row.get(key) for key in ("result", "name", "turn")}
                  | {"narrated": bool(ended_row.get("narrated"))}
                  if (ended_row := ending.ended(sim)) else None),
        "clock": _hud_clock(sim) if world_on else None,
        "body": _hud_body(sim, actor, _player_nature(sim, adventure, card, actor)) if world_on else None,
    }


@router.get("/{adventure_id}/sim/hud")
def get_hud(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        card = db.player_character(conn, adventure_id, info.user)
    return _hud_view(state.load(adventure), info.user, adventure=adventure, card=card)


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
        transport=transport, instructions=world.task_instructions(adventure, "item", block=True)) if missing else {}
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
        raise GameError(422, "invalid_pack", "pack deve ser '', 'd20' ou 'd100'.")
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        sim["pack"] = pack_id
        if pack_id:
            stats_raw, title = _sheet_stats(conn, adventure_id, info.user)
            key = state.actor_key(info.user)
            old = (sim.get("actors") or {}).get(key)
            if isinstance(old, dict) and not old.get("abilities"):
                # Actor só de corpo (mundo vivo) ou sem regras: refaz com PV e
                # atributos do pacote e guarda o corpo e o que ele carrega.
                del sim["actors"][key]
            fresh = rules.ensure_actor(
                sim, packs.load_pack(pack_id), info.user, title, stats_raw,
                _legacy_inventory(adventure.get("ui_state") or {}),
            )
            if isinstance(old, dict) and fresh is not old:
                for field in ("needs", "deprivation", "nature", "dead"):
                    if field in old:
                        fresh[field] = old[field]
                for field in ("inventory", "xp", "level"):
                    if old.get(field):
                        fresh[field] = old[field]
        db.set_sim_state(conn, adventure_id, sim)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
    _publish(adventure_id)
    return payload


@router.put("/{adventure_id}/sim/life")
def put_life(adventure_id: str, body: LifeBody,
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Modo Vida antigo: só grava `enabled`, que não controla mais nada.

    A vida do mundo vale para todos; quem a desliga é o mundo (`life.enabled`).
    """
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        sim_clock.ensure(sim)["enabled"] = bool(body.enabled)
        db.set_sim_state(conn, adventure_id, sim)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, info.user, conn)
    _publish(adventure_id)
    return payload


@router.post("/{adventure_id}/sim/news/seen")
def post_news_seen(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O jogador viu as notícias e boatos: nenhuma fica marcada como nova.

    Não avisa a mesa (`sim_changed`): a tela que chamou continua mostrando o
    "novo" até a próxima leitura.
    """
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        life_state = sim.get("life") if isinstance(sim.get("life"), dict) else None
        if not life_state:
            return {"news": []}
        if any(not (isinstance(item, dict) and item.get("seen")) for item in life_state.get("known") or ()):
            news.mark_seen(life_state)
            db.set_sim_state(conn, adventure_id, sim)
        return {"news": news.known(life_state)}


def _live(conn, adventure: dict, sim: dict, user: str, minutes: int, activity: str,
          cards: list[dict], rng, scene: dict) -> dict:
    """Tempo dos botões como no turno: o que o mundo viveu vai para as fichas e a
    privação letal passa pela natureza do jogador antes do mundo."""
    key = state.actor_key(user)
    jumped = life.advance(sim, minutes, activity, key, cards, rng, 0.25,
                          locations=scene["locations"], player_nature=scene["nature"])
    cards[:] = life.write_out(conn, adventure["id"], jumped, cards=cards, state=sim)
    actor = (sim.get("actors") or {}).get(key)
    if jumped["lethal"] and isinstance(actor, dict) and not actor.get("dead"):
        life.settle_player_death(conn, adventure["id"], sim, actor, scene["card"],
                                 actor.get("nature") or scene["nature"], jumped["lethal"])
    return jumped


def _day_hooks(conn, adventure: dict, sim: dict, scene: dict, jumped: dict) -> None:
    """Depois do tempo dos botões, como no turno: o jogador ouve notícias e boatos
    do lugar; virou o dia, os sentimentos decaem e a crônica do dia entra na fila."""
    place = scene.get("place") or None
    seed = (sim.get("rng") or {}).get("seed") if isinstance(sim.get("rng"), dict) else None
    news.player_learns(
        sim["life"], place_id=str((place or {}).get("id") or ""), present_ids=[],
        place_kind=environment.place_kind_of(place)[0] if place else "outro",
        seed=seed if seed is not None else adventure["id"],
    )
    if jumped.get("crossed_midnight"):
        from app import npc_feelings, world_chronicle
        npc_feelings.refresh_all(conn, adventure["id"], int(jumped.get("now") or sim_clock.now(sim)))
        world_chronicle.enqueue_if_due(conn, adventure["id"], state=sim)


_NOTHING = {
    "drink": ("nothing_to_drink",
              "Não há água por perto nem no inventário. Procure um rio, uma taverna ou um cantil."),
    "eat": ("nothing_to_eat", "Não há comida por perto nem no inventário."),
}


def _refuse_activity(activity: str, nat: dict | None) -> None:
    """O botão pediu comer, beber ou alimentar-se e não dá: o tempo não passa."""
    nat = nat if isinstance(nat, dict) else {}
    sources = {}
    for need in ("sede", "fome"):
        rule = nature.need_rule(nat, need)
        if isinstance(rule, dict) and str(rule.get("replaced_by") or "").strip():
            sources[need] = " ".join(str(rule["replaced_by"]).split())
    if activity == "feed":
        source = sources.get("sede") or sources.get("fome")
        if source:
            raise GameError(409, "cannot_feed", f"Você só se alimenta de {source}. Aqui não há como conseguir.")
        raise GameError(409, "cannot_feed", "Você come e bebe como todo mundo: use Comer ou Beber.")
    need = "sede" if activity == "drink" else "fome"
    if need in sources:
        raise GameError(409, "cannot_feed", f"Você só se alimenta de {sources[need]}.")
    code, message = _NOTHING[activity]
    if nature.need_rule(nat, need) == "none":
        message = "Você não precisa beber." if activity == "drink" else "Você não precisa comer."
    raise GameError(409, code, message)


@router.post("/{adventure_id}/sim/life/advance")
def post_advance(adventure_id: str, body: AdvanceBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    if body.activity not in intent.ACTIVITIES:
        raise GameError(422, "invalid_activity", "Atividade desconhecida.")
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        _require_world(sim)
        _refuse_if_ended(sim)
        life_state = sim["life"]
        cards = db.list_cards(conn, adventure_id)
        stats_raw, title = _sheet_stats(conn, adventure_id, info.user)
        actor = rules.ensure_actor(sim, packs.load_pack(sim.get("pack") or ""), info.user, title, stats_raw)
        rng = sim_rng.gameplay_rng(sim)
        scene = life.scene_of(conn, adventure, sim, cards, user=info.user, text="", actor=actor)
        # Comer e beber pelo botão pedem comida ou água ao alcance; sem, o tempo não passa.
        activity = life.feasible(sim, body.activity, actor, scene)
        if activity != body.activity:
            _refuse_activity(body.activity, scene.get("nature"))
        jumped = _live(conn, adventure, sim, info.user, body.minutes, activity, cards, rng, scene)
        triggers.refresh(conn, adventure_id, sim, user=info.user, cards=cards)
        _day_hooks(conn, adventure, sim, scene, jumped)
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
        _require_world(sim)
        if body.running:
            _refuse_if_ended(sim)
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


def _time_allowed(adventure_id: str, user: str) -> None:
    with db.session() as conn:
        sim = state.load(_visible_adventure(conn, adventure_id, user))
    _require_world(sim)
    _refuse_if_ended(sim)


@router.post("/{adventure_id}/sim/life/catchup")
def post_catchup(adventure_id: str, body: CatchupBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    _time_allowed(adventure_id, info.user)
    runtime.catch_up(adventure_id, body.minutes, key=body.key or "catchup")
    with db.session() as conn:
        saved = _visible_adventure(conn, adventure_id, info.user)
        return _view(saved, info.user, conn)


@router.post("/{adventure_id}/sim/life/step")
def post_step(adventure_id: str, body: StepBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    _time_allowed(adventure_id, info.user)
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
        # A ficha já criada e com os bônus calculados: o log guarda só o que o corpo mudou.
        gear.refresh(sim, actor, pack)
        before_edit = state.snapshot(sim)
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
            vitality.sync(actor)
        if body.gold is not None:
            resources = actor.setdefault("resources", {"gold": 0, "san": None})
            resources["gold"] = max(0, min(1000000, int(body.gold)))
        if body.level is not None:
            actor["level"] = max(1, min(30, int(body.level)))
        if body.xp is not None:
            actor["xp"] = max(0, min(1000000, int(body.xp)))
        gear.refresh(sim, actor, pack)
        edit_log.record_sim(conn, adventure_id, info.user, sim, kind="actor", before=before_edit, depth=4,
                            label=f"Ficha alterada: {actor.get('name') or title or info.user}"[:200])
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


_ACTION_KINDS = ("attack", "skill", "save", "use_item", "buy", "sell", "take", "rest", "accept_quest", "deliver",
                 "stabilize")


@router.post("/{adventure_id}/sim/action")
def post_action(adventure_id: str, body: ActionBody,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    if body.kind not in _ACTION_KINDS:
        raise GameError(422, "invalid_kind", "Ação desconhecida.")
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
    if body.kind == "stabilize":
        # Socorro a outro jogador: fora da lista de intenções do classificador.
        raw["kind"] = "stabilize"
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, info.user)
        sim = state.load(adventure)
        pack_id = sim.get("pack") or ""
        life_on = _world_on(sim)
        if not pack_id and not life_on:
            raise GameError(409, "sim_off", "Ligue um sistema de regras ou a vida do mundo.")
        pack = packs.load_pack(pack_id)
        if ending.ended(sim):
            raise GameError(409, "adventure_ended", ENDED_MESSAGE)
        quests_before = state.snapshot(sim)
        cards = db.list_cards(conn, adventure_id)
        stats_raw, title = _sheet_stats(conn, adventure_id, info.user)
        actor = rules.ensure_actor(sim, pack, info.user, title, stats_raw)
        key = state.actor_key(info.user)
        penalty = life.penalty(actor, pack) if life_on else 0
        rng = sim_rng.gameplay_rng(sim)
        scene = life.scene_of(conn, adventure, sim, cards, user=info.user, text="", actor=actor)
        was_down = bool(actor.get("down"))
        resolution = rules.resolve(sim, pack, raw, key, cards, penalty, rng)
        if resolution.refusal:
            raise GameError(409, "rules_refused", resolution.refusal)
        if vitality.death_due(actor, was_down, resolution):
            # Caiu a 0 PV sem contagem, ou a contagem acabou: a natureza decide antes do mundo.
            cause = f"queda: {resolution.player_hit_by}" if resolution.player_hit_by else "queda"
            life.settle_player_death(conn, adventure_id, sim, actor, scene["card"], scene["nature"], cause)
        progress.on_quests(sim, quests_before, pack)
        triggers.refresh(conn, adventure_id, sim, user=info.user, cards=cards)
        time_info = None
        if life_on:
            time_info = _live(conn, adventure, sim, info.user, int(raw.get("minutes") or 5),
                              raw.get("activity") or "other", cards, rng, scene)
            triggers.refresh(conn, adventure_id, sim, user=info.user, cards=cards)
            _day_hooks(conn, adventure, sim, scene, time_info)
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
        "title_locked": 409, "goal_limit": 409,
        "power_not_found": 404, "area_not_found": 404, "realm_not_found": 404,
    }.get(exc.code, 422)
    raise GameError(status, exc.code, exc.message) from exc


def _mutate_quests(adventure_id: str, user: str, fn, *, after=None) -> dict:
    """`after(conn, sim)`, se houver, roda na mesma transação depois de `fn`."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, user)
        sim = state.load(adventure)
        before = state.snapshot(sim)
        try:
            fn(sim)
        except quests.QuestError as exc:
            _raise_quest(exc)
        if after is not None:
            after(conn, sim)
        pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
        progress.on_quests(sim, before, pack)
        edit_log.record_sim(conn, adventure_id, user, sim)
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


def _mutate_goal(adventure_id: str, user: str, fn) -> dict:
    """Objetivo pessoal: qualquer participante mexe nos próprios (`quests.find_goal` confere o dono)."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _visible_adventure(conn, adventure_id, user)
        sim = state.load(adventure)
        try:
            fn(sim)
        except quests.QuestError as exc:
            _raise_quest(exc)
        db.set_sim_state(conn, adventure_id, sim)
        saved = db.get_adventure(conn, adventure_id) or adventure
        payload = _view(saved, user, conn)
    _publish(adventure_id)
    return payload


@router.post("/{adventure_id}/sim/goals")
def post_goal(adventure_id: str, body: GoalBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_goal(adventure_id, info.user,
                        lambda sim: quests.add_goal(sim, info.user, body.model_dump()))


@router.post("/{adventure_id}/sim/goals/{goal_id}/done")
def post_goal_done(adventure_id: str, goal_id: str, body: GoalDoneBody,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_goal(adventure_id, info.user,
                        lambda sim: quests.finish_goal(sim, info.user, goal_id, body.done))


@router.delete("/{adventure_id}/sim/goals/{goal_id}")
def delete_goal(adventure_id: str, goal_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return _mutate_goal(adventure_id, info.user,
                        lambda sim: quests.delete_goal(sim, info.user, goal_id))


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
