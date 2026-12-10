"""Read-only bridge to Voyage Creator API v1."""
from collections import Counter
from hashlib import sha256

import httpx

from app.errors import GameError
from app.sim import world


def fetch(path, key, params=None):
    from app import voyage_mod
    key = voyage_mod.check_key(key)
    try:
        response = httpx.get("https://api.aidungeon.com/creator/v1/worlds" + path,
                             headers={"Authorization": "Bearer " + key}, params=params, timeout=25)
        if response.status_code in (401, 403, 404):
            raise GameError(403, "creator_access", "Confira a chave, o acesso à Creator API e o dono do mundo.")
        response.raise_for_status()
        return response.json()["data"]
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        raise GameError(502, "creator_unavailable", "O Voyage não devolveu o rascunho solicitado.") from exc


def _quest_id(source_id):
    # Voyage IDs are case-sensitive; native quest IDs must be lower-case.
    return "v-" + sha256(source_id.encode()).hexdigest()[:24]


def _trigger(entity_id, row, quest_ids, items):
    when = []
    for condition in row.get("conditions") or []:
        if not isinstance(condition, dict) or condition.get("type") not in ("story", "action") or not condition.get("query"):
            return None
        when.append({"fact": "semantic", "source": condition["type"], "query": condition["query"]})
    effects = []
    for effect in row.get("effects") or []:
        if not isinstance(effect, dict):
            return None
        kind = effect.get("type")
        quest_id = quest_ids.get(effect.get("questId"))
        if effect.get("target") is not None:
            # Target sets in multiplayer are distinct from the acting character.
            return None
        if kind in ("item-add", "item-remove") and effect.get("item") in items:
            qty = effect.get("quantity", 1)
            if type(qty) is not int or not 1 <= qty <= 99:
                return None
            effects.append({"type": "item", "name": items[effect["item"]],
                            "qty": qty if kind == "item-add" else -qty})
        elif kind == "player-experience" and effect.get("operator") == "add":
            xp = effect.get("value")
            if type(xp) is not int or not 1 <= xp <= 100000:
                return None
            effects.append({"type": "xp", "amount": xp})
        elif kind in ("quest-init", "quest-accept", "quest-plan") and effect.get("value") in quest_ids:
            status = {"quest-init": "available", "quest-accept": "accepted", "quest-plan": "planned"}[kind]
            effects.append({"quest_id": quest_ids[effect["value"]], "status": status})
        elif kind == "write-boolean" and effect.get("operator") == "set" and type(effect.get("value")) is bool and effect.get("key"):
            effects.append({"type": "flag", "name": effect["key"], "value": effect["value"]})
        elif kind == "story" and effect.get("instruction"):
            effects.append({"type": "story", "text": effect["instruction"]})
        elif kind == "quest-complete" and quest_id:
            effects.append({"quest_id": quest_id, "status": "completed"})
        elif kind == "quest-progress" and quest_id:
            effects.append({"quest_id": quest_id, "progress_delta": 1})
        elif kind == "quest-objective-complete" and quest_id and effect.get("objectiveId"):
            effects.append({"quest_id": quest_id, "stage_id": effect["objectiveId"], "done": True})
        else:
            return None
    if when and effects:
        return {"id": entity_id, "when": when, "apply": effects, "recurring": row.get("recurring") is True}
    return None


def adapt(document):
    """Converte e valida; recusa inteiro o que não cabe (rota da Creator API)."""
    scenario, config, skipped = convert(document)
    clean, errors, _ = world.validate(config)
    if errors or len(scenario["story_starts"]) > 30:
        raise GameError(422, "unsupported_world", "Este mundo excede o formato local. Baixe o JSON integral.")
    return scenario, clean, skipped


# Chaves de initialGameState que convert() lê; o resto fica só no JSON integral.
READ_SECTIONS = ("entities", "itemSettings", "death", "characterCreationSettings",
                 "narratorStyle", "storySettings")


def convert(document):
    """Documento V38 -> (campos do cenário, world_config ainda sem validar, descartes)."""
    source = document["world"]
    state = source["initialGameState"]
    config = {"rules": "d20"}
    starts, cards, skipped = [], [], Counter()
    kinds = {"NPC": "character", "Location": "location", "WorldLore": "other", "Skill": "skill"}
    entities = state.get("entities", {})

    quest_ids = {key: _quest_id(key) for key, e in entities.items()
                 if "Quest" in e["components"] and "Archived" not in e["components"]}

    item_names = {key: e["components"]["ItemDefinition"]["name"] for key, e in entities.items()
                  if "Archived" not in e["components"] and (e["components"].get("ItemDefinition") or {}).get("name")}

    def reference_name(entity_id):
        entity = entities.get(entity_id, {}) if isinstance(entity_id, str) else {}
        for component in entity.get("components", {}).values():
            if isinstance(component, dict) and isinstance(component.get("name"), str):
                return component["name"]
        return entity_id

    def order(entity):
        return entity.get("components", {}).get("Order", {}).get("order", 0)

    for entity_id, entity in sorted(entities.items(), key=lambda pair: order(pair[1])):
        components = entity.get("components", {})
        if "Archived" in components:
            continue
        for kind, row in components.items():
            if kind in ("Order", "Template", "Area", "Objective"):
                # Áreas e objetivos entram pelo local e pela missão que os citam.
                continue
            if kind in ("QuestTrigger", "TriggerDefinition"):
                trigger = _trigger(entity_id, row, quest_ids, item_names)
                if trigger:
                    config.setdefault("triggers", []).append(trigger)
                else:
                    skipped[kind] += 1
                continue
            name = (row.get("name") or row.get("properName")) if isinstance(row, dict) else None
            if not isinstance(name, str) or not name.strip():
                skipped[kind] += 1
                continue
            desc = row.get("description") or ""
            if not isinstance(desc, str):
                desc = ""
            if kind == "Quest":
                status = row.get("status", "available")
                if status in ("expired", "abandoned", "rejected"):
                    status = "failed"
                quest = {"id": quest_ids[entity_id], "title": name, "status": status,
                         "description": desc or str(row.get("questSource") or ""), "stages": []}
                for objective_id in row.get("objectives") or []:
                    if not isinstance(objective_id, str):
                        skipped["Quest.objectives"] += 1
                        continue
                    child = entities.get(objective_id, {}).get("components", {}).get("Objective") or {}
                    title = child.get("name") or child.get("description")
                    if title:
                        quest["stages"].append({"id": objective_id, "title": title[:120], "done": child.get("completed") is True})
                    else:
                        skipped["Quest.objectives"] += 1
                if isinstance(row.get("xp"), int):
                    quest["xp"] = row["xp"]
                config.setdefault("quests", []).append(quest)
            elif kind in kinds:
                # O ID da entidade fica na ficha: dois homônimos continuam distinguíveis.
                card = {"title": name, "type": kinds[kind], "entry": desc, "triggers": [name],
                        "sheet": {"voyage_id": entity_id}}
                if kind == "Location":
                    areas = []
                    for area_id in row.get("areas") or {}:
                        child = entities.get(area_id, {}).get("components", {})
                        area = child.get("Area") or {}
                        if isinstance(area.get("name"), str) and area["name"].strip() and "Archived" not in child:
                            about = area.get("description")
                            areas.append({"name": area["name"], "description": about if isinstance(about, str) else ""})
                    card["sheet"]["areas"] = areas
                cards.append(card)
            elif kind == "StoryStart" and (desc or row.get("storyStart")):
                starts.append({"id": entity_id, "title": name, "text": row.get("storyStart") or desc})
            elif kind == "PremadeCharacter":
                config.setdefault("premade_characters", []).append({"name": name, "description": desc})
            elif kind == "ItemDefinition":
                item = {"name": name, "description": desc}
                for field in ("value", "slot", "category", "tier"):
                    if isinstance(row.get(field), (str, int)):
                        item[field] = row[field]
                config.setdefault("items", []).append(item)
            elif kind in ("Ability", "Region", "Realm", "NPCType", "TraitCategory"):
                section = {"Ability": "powers", "Region": "regions", "Realm": "realms",
                           "NPCType": "npc_types", "TraitCategory": "trait_categories"}[kind]
                config.setdefault(section, []).append({"name": name, "description": desc})
            elif kind == "Trait":
                category = reference_name(row.get("category") or row.get("categoryId")) or "traço"
                config.setdefault("traits", []).append({"name": name, "description": desc, "category": category})
            elif kind == "GameMode":
                modes = config.setdefault("game_modes", [])
                modes.append({"id": f"mode-{len(modes)+1}", "name": name, "description": desc,
                              "instructions": row.get("instructions") or ""})
            elif kind == "Faction":
                group = config.setdefault("factions", [])
                group.append({"id": f"faction-{len(group)+1}", "name": name, "description": desc})
            elif kind == "Resource" and not row.get("isHealth"):
                config.setdefault("resources", []).append(row)
            else:
                skipped[kind] += 1
    # Native quests otherwise add the world's default completion XP on top of the author's payout.
    paid = {effect["quest_id"] for trigger in config.get("triggers", [])
            if any(e.get("type") == "xp" for e in trigger["apply"])
            for effect in trigger["apply"] if effect.get("status") == "completed"}
    for quest in config.get("quests", []):
        if quest["id"] in paid:
            quest.setdefault("xp", 0)
    from app.sim.gear import DEFAULT_SLOTS
    slots = (state.get("itemSettings") or {}).get("itemSlots") or []
    slots = [dict(row) for row in slots if isinstance(row, dict) and row.get("slot")]
    explicit = {item["slot"] for item in config.get("items", []) if item.get("slot")}
    if slots or explicit:
        slots = slots or [dict(row) for row in DEFAULT_SLOTS]
        for slot in sorted(explicit - {row["slot"] for row in slots}):
            slots.append({"slot": slot, "category": slot, "qty": 1})
        config["item_settings"] = {"slots": slots}
    if isinstance(state.get("death"), dict):
        config["death"] = state["death"]
    if config.get("premade_characters"):
        config["character_creation"] = {"custom_allowed": state.get("characterCreationSettings", {}).get("customizationEnabled", True)}
    if isinstance(state.get("narratorStyle"), str) and state["narratorStyle"]:
        config["narrator"] = state["narratorStyle"]
    scenario = {"title": source["title"], "description": source.get("description") or "",
                "tags": source.get("tags") or [], "story_starts": starts, "story_cards": cards}
    background = (state.get("storySettings") or {}).get("worldBackground")
    if isinstance(background, str):
        scenario["plot_essentials"] = background
    return scenario, config, dict(skipped)
