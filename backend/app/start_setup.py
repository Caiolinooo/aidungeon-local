"""O que um início de história traz além do texto: local, missões, modo e itens.

O mundo guarda `start_setups: {id do início: {location, location_id, items,
quests, mode}}`. Na criação da aventura, `apply_world` põe o grupo no local,
aceita as missões e escolhe o modo; os itens esperam o personagem nascer
(`apply_actor`), junto com `item_settings.starting_items`.
"""
from __future__ import annotations

from app import db


def _setup(scenario: dict, start_id: str | None) -> dict:
    config = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    setups = config.get("start_setups") if isinstance(config.get("start_setups"), dict) else {}
    starts = scenario.get("story_starts") if isinstance(scenario.get("story_starts"), list) else []
    key = start_id or (starts[0].get("id") if starts and isinstance(starts[0], dict) else "")
    setup = setups.get(key or "")
    return setup if isinstance(setup, dict) else {}


def _items(rows) -> list[dict]:
    out = []
    for row in rows if isinstance(rows, list) else []:
        name = " ".join(str(row.get("name") or "").split())[:80] if isinstance(row, dict) else ""
        if name:
            qty = row.get("qty") if type(row.get("qty")) is int else 1
            out.append({"name": name, "qty": max(1, min(99, qty))})
    return out[:20]


def apply_world(conn, adventure_id: str, scenario: dict, start_id: str | None) -> None:
    setup = _setup(scenario, start_id)
    if not setup:
        return
    from app import world_map
    from app.sim import quests, state, world, world_ids
    from app.sim.state import fold
    sim = state.load(db.get_adventure(conn, adventure_id) or {})
    if not world.raw(sim) and not quests.quests_of(sim):
        return  # o mundo do cenário não instalou: não há a que aplicar
    if setup.get("mode") in {row["id"] for row in world.modes(sim)}:
        sim["mode"] = setup["mode"]
    for quest_id in setup.get("quests") if isinstance(setup.get("quests"), list) else []:
        quest = next((q for q in quests.quests_of(sim) if isinstance(q, dict) and q.get("id") == quest_id), None)
        if quest is None:
            continue
        try:
            # Missão oculta ou planejada fica disponível antes de ser aceita.
            if quest.get("status") in ("hidden", "planned"):
                quests.transition_status(quest, "available")
            if quest.get("status") == "available":
                quests.transition_status(quest, "accepted")
        except quests.QuestError:
            continue
    items = _items(setup.get("items"))
    if items:
        sim["start_items"] = items
    db.set_sim_state(conn, adventure_id, sim)
    places = [card for card in db.list_cards(conn, adventure_id) if (card.get("type") or "") == "location"]
    # O id do card no mundo vale mais que o título (homônimos, renomes).
    place = next((card for card in places if setup.get("location_id")
                  and world_ids.card_id(card) == setup["location_id"]), None)
    if place is None and setup.get("location"):
        place = next((card for card in places if fold(card.get("title") or "") == fold(setup["location"])), None)
    if place is not None:
        world_map.set_current_location(conn, adventure_id, place["id"])


def apply_actor(sim: dict, actor: dict, pack: dict | None) -> None:
    """Itens do início (uma vez) e os itens iniciais do mundo, no personagem recém-criado."""
    from app.sim import gear, rules, world
    settings = world.section(sim, "item_settings")
    rows = _items(sim.pop("start_items", None))
    rows += _items(settings.get("starting_items")) if isinstance(settings, dict) else []
    for row in rows:
        rules._add_item(actor, row["name"], row["qty"])
    if rows:
        gear.refresh(sim, actor, pack)
