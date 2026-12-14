"""Esquema do documento de mundo V38, reconstruído das respostas do validador oficial.

Não existe esquema público do `initialGameState`. Em 11/12/2026 três documentos
nossos foram enviados ao validador (`POST /creator/v1/validate`, só validação) e
as mensagens dele descrevem o formato: campo obrigatório que falta vem com o
tipo esperado, campo que não existe vem como "unknown field", e o que foi aceito
sem reclamação existe. Este módulo guarda o que essas respostas dizem e nada
além disso é dado como sabido. Cada entrada traz a origem:

    MESSAGE   nome e tipo escritos numa mensagem do validador
    ACCEPTED  enviado num documento validado e aceito sem aviso (o tipo é o do valor enviado)
    CONTRACT  está no contrato público (OpenAPI ou guia do agente); o validador não disse
    ASSUMED   nem o validador nem o contrato dizem; vem da fonte comunitária ou do uso antigo

`STATED` reúne as duas primeiras. O que é CONTRACT ou ASSUMED sai nos avisos de
`check` como "unconfirmed", para ninguém tomar suposição por fato.

`check(state)` confere um `initialGameState` sem rede: campos obrigatórios e
tipos, campos desconhecidos, números do mapa, quem lista quem, referências e
escolhas. `fill_component` e `fill_sections` completam o que o exportador cria
com os padrões dos campos obrigatórios.

O que o validador ainda não disse está em `NOT_STATED` (e em
docs/paridade-voyage/studio.md): mensagens cortadas por ele e campos opcionais,
que nenhuma mensagem de erro lista.
"""
from __future__ import annotations

import copy
import math
import re

MESSAGE, ACCEPTED, CONTRACT, ASSUMED = "message", "accepted", "contract", "assumed"
STATED = (MESSAGE, ACCEPTED)
# Único campo fora do esquema que a exportação escreve (voyage_extension.py).
EXTENSION_KEY = "aidungeonLocal"
ENTITY_ID = re.compile(r"^[A-Za-z0-9_-]{8}$")

S, N, I, B = "string", "number", "int", "boolean"
ANY = ("any",)


def arr(item):
    return ("array", item)


def rec(item):
    return ("record", item)


def enum(*values):
    return ("enum", values)


def nullable(item):
    return ("nullable", item)


def obj(fields: dict, *, unknown: tuple = (), complete: bool = True):
    """Objeto com campos conhecidos. `unknown`: nomes que o validador recusou.
    `complete=False`: o validador cortou a mensagem, há campos que não sabemos."""
    return ("object", fields, unknown, complete)


class F:
    """Um campo: tipo, se é obrigatório, de onde sabemos e o padrão de quem cria."""
    __slots__ = ("type", "required", "source", "default", "note", "live")

    def __init__(self, type, required=False, source=None, default=None, note="", live=False):
        self.type, self.required, self.live = type, required, live
        self.source = source or (MESSAGE if required else ACCEPTED)
        self.default, self.note = default, note

    @property
    def stated(self) -> bool:
        return self.source in STATED


def req(type, default, note="", source=MESSAGE):
    return F(type, True, source, default, note)


def live(type, default, note=""):
    """Obrigatório só na entidade sem `Template`: o validador cobrou o campo nos
    documentos sem a marca e não cobrou no documento que a tinha."""
    return F(type, True, MESSAGE, default, note, live=True)


def opt(type, source=ACCEPTED, note=""):
    return F(type, False, source, None, note)


# --- pedaços que se repetem ----------------------------------------------------

REQUIREMENT_TYPES = ("resource", "attribute", "skill", "trait", "characterLevel")
BONUS_TYPES = ("resource", "stat", "attribute", "skill")
TIMES_OF_DAY = ("dawn", "morning", "noon", "afternoon", "evening", "night", "midnight")
STRING_OPS = ("equals", "notEquals", "contains", "notContains", "regex")
NUMBER_OPS = ("equals", "notEquals", "greaterThan", "lessThan", "greaterThanOrEqual", "lessThanOrEqual")
_MATH5 = ("add", "subtract", "multiply", "divide", "set")
_MATH3 = ("add", "subtract", "set")
_TOGGLE = ("set", "toggle")
_TARGET = opt(enum("allPlayers", "satisfyingPlayers"), MESSAGE)
_ITEM_ROW = obj({"item": req(S, ""), "quantity": req(N, 1)})
_MODIFIER = lambda key: obj({key: req(S, ""), "modifier": req(N, 0)})  # noqa: E731
_END = {"endScope": opt(enum("game", "players"), MESSAGE),
        "othersOutcome": opt(enum("won", "lost", "ended"), MESSAGE)}


def _set(value_type, **extra):
    return {"operator": req(enum("set"), "set"), "value": req(value_type, ""), **extra}


def _toggle(**extra):
    return {"operator": req(enum(*_TOGGLE), "set"), "value": opt(B, MESSAGE), **extra}


def _math(ops, **extra):
    return {"operator": req(enum(*ops), "add"), "value": req(N, 0), **extra}


# Efeitos de gatilho. O validador lista a união inteira quando recusa um efeito:
# tipo fora desta tabela não existe. Quatro entradas vieram com o nome cortado
# pela mensagem ("pla…", "player-skil…", "player-attr…" e uma sem nome): ficam
# em EFFECTS_CUT, com a parte que dá para ler.
EFFECTS = {
    "story": {"instruction": req(S, "")},
    "quest-progress": {"questId": req(S, "")},
    "quest-objective-reveal": {"questId": req(S, ""), "objectiveId": req(S, "")},
    "quest-objective-complete": {"questId": req(S, ""), "objectiveId": req(S, "")},
    "quest-next-step-set": {"questId": req(S, ""), "text": req(S, ""),
                            "source": req(enum("objective", "narrative-event"), "objective")},
    "quest-next-step-clear": {"questId": req(S, "")},
    "party-next-step-set": {"text": req(S, ""), "source": req(enum("objective", "narrative-event"), "objective")},
    "party-next-step-clear": {},
    "quest-complete": {"questId": req(S, "")},
    "narrative-event-start": {"eventId": req(S, "")},
    "music-track-set": {"trackId": req(S, "")},
    "music-track-clear": {},
    "party-realm": _set(S), "party-region": _set(S), "party-location": _set(S), "party-area": _set(S),
    "time-of-day": _set(enum(*TIMES_OF_DAY)),
    "day": _math(_MATH3),
    "player-level": _math(_MATH3, target=_TARGET),
    "player-experience": _math(_MATH3, target=_TARGET),
    "npc-relationship": _math(_MATH5, npc=req(S, "")),
    "npc-health": _math(_MATH5, npc=req(S, "")),
    "npc-in-party": _toggle(npc=req(S, "")),
    "npc-portrait": _set(S, npc=req(S, "")),
    "npc-placement": {"npc": req(S, ""), "operation": req(enum("moveHere", "moveAway", "moveTo"), "moveHere"),
                      "location": opt(S, MESSAGE, "obrigatório com moveTo"),
                      "area": opt(S, MESSAGE, "obrigatório com moveTo")},
    "known-entity": _toggle(entity=req(S, "")),
    "location-hidden": _toggle(location=req(S, "")),
    "location-move": {"location": req(S, ""), "operator": req(enum("set", "add"), "set"),
                      "x": opt(N, MESSAGE), "y": opt(N, MESSAGE), "region": opt(S, MESSAGE)},
    "location-image": _set(S, location=req(S, ""), area=opt(S, MESSAGE)),
    "player-abilities": {"operator": req(enum("add", "remove"), "add"), "value": req(S, ""), "target": _TARGET},
    "item-add": {"item": req(S, ""), "quantity": opt(N, MESSAGE), "target": _TARGET},
    "item-remove": {"item": req(S, ""), "quantity": opt(N, MESSAGE), "target": _TARGET},
    "quest-init": _set(S), "quest-accept": _set(S), "quest-plan": _set(S),
    "write-string": _set(S, key=req(S, "")),
    "write-number": _math(_MATH5, key=req(S, "")),
    "write-boolean": _toggle(key=req(S, "")),
    "write-array": {"operator": req(enum("set", "add", "remove"), "set"), "value": req(ANY, ""), "key": req(S, "")},
    "win-game": dict(_END), "lose-game": dict(_END), "end-game": dict(_END),
}
EFFECTS_CUT = {
    # {operator: add|subtract|multiply|divide|set, value: number} & Partial<{target}> & {type: "pla…
    "player-resource": _math(_MATH5, resource=F(S, True, ASSUMED, ""), target=_TARGET),
    # {operator: add|subtract|set, value: number} & Partial<{target}> & {type: "player-skil… / "player-attr…
    "player-skill": _math(_MATH3, skill=F(S, True, ASSUMED, ""), target=_TARGET),
    "player-attribute": _math(_MATH3, attribute=F(S, True, ASSUMED, ""), target=_TARGET),
    # {operator: set|add|remove, value: texto, número, booleano ou lista} & Partial<{target… (tipo cortado)
    "player-traits": {"operator": req(enum("set", "add", "remove"), "add"), "value": req(ANY, ""), "target": _TARGET},
}
# Efeitos que o exportador antigo escrevia e a união do validador não tem.
EFFECTS_REFUSED = ("quest-fail", "party-add", "party-remove", "faction-reputation", "event-start")

# Condições: o validador só descreve a condição do tipo que recusou, então a
# união inteira não é conhecida. MESSAGE: a forma veio numa mensagem. ACCEPTED:
# passou sem aviso num documento validado.
CONDITIONS = {
    "party-location": (MESSAGE, {"operator": req(enum(*STRING_OPS), "equals"), "value": req(S, "")}),
    "quest-status": (MESSAGE, {"operator": req(enum(*STRING_OPS), "equals"), "value": req(S, ""),
                               "questId": req(S, "")}),
    "player-item": (MESSAGE, {"operator": req(enum(*NUMBER_OPS), "greaterThanOrEqual"), "value": req(N, 1),
                              "item": req(S, "", "a mensagem corta logo depois de `item:`")}),
    "time-of-day": (MESSAGE, {"operator": req(enum(*STRING_OPS), "equals"), "value": req(S, "")}),
    "action": (ACCEPTED, {"query": opt(S)}),
    "game-tick": (ACCEPTED, {"operator": opt(enum(*NUMBER_OPS)), "value": opt(N)}),
    "player-resource": (ACCEPTED, {"operator": opt(enum(*NUMBER_OPS)), "value": opt(N), "resource": opt(S)}),
}
# Tipos de condição que lemos e escrevemos sem o validador ter dito nada sobre eles.
CONDITIONS_ASSUMED = ("story", "action-text", "player-level", "player-traits", "read-number", "read-string",
                      "read-boolean", "npc-in-party", "party-member", "npc-relationship", "faction-reputation",
                      "game-ended")

# Em que tipo de registro cai cada referência de gatilho.
_EFFECT_REFS = {"questId": "Quest", "eventId": "NarrativeEvent", "item": "ItemDefinition", "npc": "NPC",
                "objectiveId": "Objective", "location": "Location"}
_QUEST_VALUE = ("quest-init", "quest-accept", "quest-plan")


# --- componentes -----------------------------------------------------------------

def _component(fields, *, unknown=(), template=False, owner=None, owned=False, source=CONTRACT, complete=True):
    return {"fields": fields, "unknown": tuple(unknown), "template": template, "owner": owner, "owned": owned,
            "source": source, "complete": complete}


_REQUIREMENTS = req(("requirements",), [])
COMPONENTS = {
    "Realm": _component({
        "name": opt(S), "basicInfo": req(S, ""), "initialKnown": opt(B),
    }, unknown=("description",)),
    "Region": _component({
        "name": opt(S), "basicInfo": req(S, ""), "x": req(N, 0), "y": req(N, 0), "realm": opt(S),
        "initialKnown": opt(B),
    }, unknown=("description", "minLevel", "maxLevel")),
    "Location": _component({
        "name": opt(S), "basicInfo": req(S, ""), "region": opt(S), "x": opt(N), "y": opt(N),
        "areas": opt(rec("true")), "hidden": opt(B),
        "hiddenInfo": opt(S, CONTRACT, "o pedido de imagem de local do contrato tem locationHiddenInfo"),
    }, unknown=("description",)),
    "Area": _component({
        "name": opt(S), "description": opt(S), "paths": opt(arr(S)),
    }, owner=("Location", "areas")),
    "Faction": _component({
        "name": opt(S), "hiddenInfo": opt(S),
        "basicInfo": opt(S, ASSUMED, "fonte comunitária (studio.md B6); o validador só recusou `description`"),
    }, unknown=("description", "members")),
    "NPC": _component({
        "name": opt(S), "properName": opt(S, CONTRACT, "guia do agente"), "personality": opt(arr(S), MESSAGE),
        "hiddenInfo": opt(S), "currentLocation": opt(S), "currentArea": opt(S, MESSAGE), "faction": opt(S),
        "type": opt(S), "worldVoiceId": opt(S),
        "basicInfo": opt(S, CONTRACT, "o pedido de retrato de NPC do contrato tem basicInfo"),
    }, unknown=("description",)),
    "WorldLore": _component({"name": opt(S), "text": opt(S)}),
    "ItemDefinition": _component({
        "name": opt(S), "description": req(S, ""), "category": req(S, ""), "bonuses": req(("bonuses",), []),
        "slot": opt(S), "tier": opt(S), "imageUrl": opt(S, CONTRACT, "guia do agente"),
    }, unknown=("value", "damageType"), template=True),
    "NPCType": _component({
        "name": opt(S), "description": opt(S), "vulnerabilities": req(arr(S), []), "resistances": req(arr(S), []),
        "immunities": req(arr(S), []),
    }, unknown=("healthScale", "abilities", "items"), template=True),
    "Resource": _component({
        "name": opt(S), "initialValue": req(N, 0), "maxValue": req(N, 10), "rechargeRate": req(I, 0),
        "restRechargeMultiplier": req(N, 1), "color": req(S, "#808080"), "gainPerLevel": req(N, 0),
        "isHealth": opt(B, ASSUMED, "fonte comunitária: um recurso é o de vida"),
    }, unknown=("max", "initial", "recharge", "usage", "gain_per_level"), template=True),
    "Skill": _component({
        "name": opt(S, ASSUMED), "description": opt(S, ASSUMED), "type": opt(S, ASSUMED), "attribute": opt(S, ASSUMED),
    }, template=True, complete=False),
    "Ability": _component({
        "name": opt(S), "description": opt(S), "cooldown": opt(N), "bonus": req(N, 0),
        "requirements": _REQUIREMENTS,
    }, unknown=("damageType",), template=True),
    "StoryStart": _component({
        "name": opt(S), "storyStart": opt(S), "description": req(S, ""), "locations": req(arr(S), []),
        "locationAreas": req(arr(S), []), "startingItems": opt(arr(_ITEM_ROW)), "startingQuests": opt(arr(S)),
    }, unknown=("location", "gameMode"), template=True),
    "GameMode": _component({
        "name": opt(S), "description": opt(S), "instructions": opt(S), "difficulty": opt(ANY),
        "npcIntentInstructions": opt(S), "askTheNarratorPrompt": opt(S),
    }, unknown=("isDefault",), template=True),
    "Trait": _component({
        "name": opt(S), "description": opt(S), "traitNarrativeEffects": opt(S),
        "attributes": req(arr(_MODIFIER("attribute")), []), "skills": req(arr(_MODIFIER("skill")), []),
        "resources": req(arr(_MODIFIER("resource")), []), "requirements": live(("requirements",), []),
        "unlockedBy": req(arr(S), []), "excludedBy": req(arr(S), []), "startingItems": req(arr(_ITEM_ROW), []),
        "abilities": req(arr(S), []),
    }, unknown=("category",), template=True, owner=("TraitCategory", "traits"), owned=True),
    "TraitCategory": _component({
        "name": opt(S), "description": opt(S), "maxSelections": req(N, 1), "traits": req(arr(S), []),
    }, unknown=("startingPicks",), template=True),
    "PremadeCharacter": _component({
        "name": opt(S), "description": opt(S), "backstory": opt(S), "gender": req(S, ""), "traits": opt(arr(S)),
        "attributes": opt(rec(N)), "worldVoiceId": opt(S, CONTRACT, "guia do agente"),
    }, unknown=("items",), template=True),
    "Quest": _component({
        "name": opt(S), "status": opt(S), "questSource": req(S, ""), "questLocation": live(S, ""),
        "creationTick": live(N, 0), "detailType": req(enum("basic", "detailed"), "basic"),
        "objectives": opt(rec("true"), MESSAGE),
    }, unknown=("description", "xp", "arc"), template=True, owned=True),
    "Objective": _component({
        "text": req(S, ""), "status": req(enum("hidden", "active", "completed"), "active"),
    }, unknown=("name",), owner=("Quest", "objectives"), source=MESSAGE),
    "Arc": _component({
        "theme": opt(S), "secrets": opt(arr(S)), "surfacePremise": req(S, ""), "expectedConclusion": req(S, ""),
        "status": req(enum("active", "resolved", "dormant"), "active"), "escalationLevel": live(N, 0),
        "creationTick": live(N, 0), "minQuestsForConclusion": req(N, 0),
    }, unknown=("name", "premise", "conclusion", "minQuests"), template=True, owned=True),
    "QuestTrigger": _component({
        "name": opt(S, ASSUMED), "conditions": opt(("conditions",), ASSUMED), "effects": opt(("effects",), ASSUMED),
    }, template=True, complete=False),
    "TriggerDefinition": _component({
        "name": req(S, ""), "conditions": opt(("conditions",)), "effects": opt(("effects",)), "script": opt(S),
    }, template=True),
    "NarrativeEvent": _component({
        "title": req(S, ""), "beats": opt(S), "targetTurns": opt(N),
        "status": live(enum("inactive", "active", "stopped", "completed"), "inactive"),
        "turnsActive": live(N, 0),
    }, unknown=("name",), template=True, owned=True),
    "WorldVoice": _component({
        "label": opt(S), "voiceTag": opt(S), "speed": opt(N), "instructions": opt(S),
        "exposeInCharacterCreation": opt(B), "effects": opt(ANY, CONTRACT, "guia do agente"),
    }, template=True),
}
# Marcas e componentes que não são registro de autor.
MARKERS = ("Order", "Template", "Archived")
SERVER_MANAGED = ("Party", "PlayerCharacter")
# O validador respondeu "Unknown component" para este nome.
COMPONENTS_REFUSED = ("MusicCue",)


# --- seções de initialGameState -----------------------------------------------------

_XP_TIERS = ("trivial", "weak", "average", "strong", "elite", "boss", "mythic")
_END_ROW = lambda result: req(obj({"endCondition": req(enum(result), result), "instructions": req(S, "")}),  # noqa: E731
                              {"endCondition": result, "instructions": ""})

SECTIONS = {
    "heroesVersion": opt(N), "compatibilityRevision": opt(N),
    "entities": opt(("entities",)),
    "storySettings": opt(obj({"worldBackground": opt(S), "questGenerationGuidance": opt(S)}, unknown=("tone",))),
    "narratorStyle": opt(S),
    "mods": req(arr(obj({"shortId": req(S, ""), "version": req(nullable(N), None)})), []),
    "skillSettings": req(obj({
        "trainingCooldown": req(N, 0), "skillXPRewards": req(rec(N), {}), "skillBonusModifier": req(N, 1),
        "xpFromNewSkill": req(N, 0), "maxSkillLevel": req(N, 10), "maxSkillSuccessLevel": req(N, 10),
        "charXPPerSkillLevel": req(N, 5), "baseXPFromSkillUpgrade": req(N, 0),
        "additionalXPRequiredPerSkillLevel": req(N, 40), "startingXPToLevelUpSkill": req(N, 100),
        "baseChanceToLearnNewSkill": req(N, 0.1), "skillLearningBonusModifier": req(N, 0),
        "skillTypeDifficultyBonus": req(rec(N), {}), "newSkillGenerationEnabled": req(B, True),
    }, unknown=("startXp", "xpPerLevel", "maxLevel")), None),
    "successLevelSettings": req(obj({
        "firstSuccessfulTierId": req(S, ""),
        "tiers": req(arr(obj({
            "id": req(S, ""), "name": req(S, ""), "minScore": req(nullable(N), None),
            "maxScore": req(nullable(N), None), "prompt": req(S, ""),
        }, complete=False)), []),
    }), None),
    "attributeSettings": req(obj({
        "attributeNames": req(arr(S), []), "startingAttributeValue": req(N, 10),
        "startingAttributePoints": req(N, 0), "attributeStatModifiers": req(
            rec(arr(obj({"variable": req(S, ""), "amount": req(N, 0)}))), {}),
        "maxStartingAttribute": req(N, 18), "lowAttributeThreshold": req(N, 0),
        "lowAttributeTraits": req(rec(S), {}), "attributeBonusModifier": req(N, 1),
        "attributeDamageModifiers": opt(rec(N), MESSAGE), "attributeDamageReductionModifiers": opt(rec(N), MESSAGE),
    }, unknown=("attributes",)), None),
    "combatSettings": req(obj({
        "tierXPRewards": req(obj({tier: req(N, 0) for tier in _XP_TIERS}), {tier: 0 for tier in _XP_TIERS}),
        "abilityCooldown": req(N, 3), "abilityBonus": req(N, 0), "npcDailyHealingAmount": req(N, 0),
        "damageTypes": req(arr(S), []), "damageTypePresentation": req(rec(obj({"emoji": opt(S, MESSAGE)})), {}),
        "abilityTiers": opt(arr(obj({"id": req(S, ""), "name": req(S, ""), "cooldown": req(N, 0),
                                     "bonus": req(N, 0), "guidance": opt(S, MESSAGE)})), MESSAGE),
        "defaultTierId": opt(S, MESSAGE),
    }, complete=False), None),
    "locationSettings": req(obj({
        "regionSize": req(N, 20), "simpleRadius": req(N, 1), "complexRadius": req(N, 3),
        "regionLocationCount": req(N, 0), "avgTravelDistance": req(N, 5), "minTravelDistance": req(N, 1),
        "newRegionGenerationEnabled": req(B, False), "encountersEnabled": req(B, True),
    }, unknown=("encounterChance", "speedKmh", "travelSpeed")), None),
    "itemSettings": req(obj({
        "currencyName": req(S, ""), "itemCategories": req(arr(S), []),
        "itemSlots": req(arr(obj({"slot": req(S, ""), "category": req(S, ""), "quantity": req(N, 1)})), []),
        "startingItems": req(arr(_ITEM_ROW), []),
        "tierGenerationEnabled": opt(B, MESSAGE), "imageGenerationEnabled": opt(B, MESSAGE),
        "tiers": req(rec(obj({
            "displayName": req(S, ""), "color": req(S, ""), "description": req(S, ""),
            "rarityGuidance": req(S, ""), "generationAllowed": req(B, False),
            "valueRange": req(obj({"min": req(N, 0), "max": req(N, 0)}, complete=False), {"min": 0, "max": 0}),
        }, complete=False)), {}),
    }, unknown=("currency",), complete=False), None),
    "otherSettings": req(obj({
        "npcHealthPerLevel": req(N, 10), "npcMinHealth": req(N, 1),
        "visualNovelModeByDefault": opt(B, MESSAGE), "alwaysRunNPCIntents": opt(B, MESSAGE),
    }), None),
    "progressionSettings": req(obj({
        "startingCharacterLevelUpRequirement": req(N, 100), "extraRequiredXPPerCharacterLevel": req(N, 50),
        "maxCharacterLevel": req(N, 20), "abilityPointEveryLevels": req(N, 1), "abilityPointsPerGrant": req(N, 1),
        "attributePointEveryLevels": req(N, 4), "attributePointsPerGrant": req(N, 2),
        "maxAttributeValue": req(N, 20), "traitPickEveryLevels": req(N, 3), "traitPicksPerGrant": req(N, 1),
        "locationDiscoveryXP": req(N, 25), "levelUpTraitPool": req(arr(S), []),
        "milestoneTitles": req(arr(obj({"levelGranted": req(N, 1), "title": req(S, "")})), []),
    }, unknown=("questXp", "discoveryXp", "titles", "firstLevelXp", "maxLevel")), None),
    "tipSettings": req(obj({
        "tips": req(arr(S), []), "tipDisplayEnabled": req(B, False), "tipTurnInterval": req(N, 10),
        "tipMinimumTurns": req(N, 0), "tipMaximumTurns": req(N, 0),
    }), None),
    "encounterElements": req(rec(S), {}),
    "characterCreationSettings": req(obj({
        "customizationEnabled": req(B, True), "premadeCustomizationEnabled": req(B, True),
    }), None),
    "randomNames": req(obj({"male": req(arr(S), []), "female": req(arr(S), [])}), None),
    "gameplayMusicSettings": req(obj({
        "characterCreationTrackId": req(S, ""),
        "tracks": req(rec(obj({"variants": req(arr(obj({
            "title": opt(S, MESSAGE), "recordingNames": opt(obj({"main": opt(S, MESSAGE)}, complete=False), MESSAGE),
            "url": opt(S, CONTRACT, "guia do agente"), "narrationUrl": opt(S, CONTRACT, "guia do agente"),
        }, complete=False)), [])}, complete=False)), {}),
    }, complete=False), None),
    "relationshipStages": req(arr(obj({
        "name": req(S, ""), "minScore": req(N, 0), "maxScore": req(N, 0)}, unknown=("id", "min"))), []),
    "death": req(obj({"permadeath": req(B, False), "instructions": req(S, "")}), None),
    "endGame": req(obj({"win": _END_ROW("win"), "lose": _END_ROW("lose"), "end": _END_ROW("end")}), None),
    "aiInstructions": req(rec(rec(S)), {}),
    "nameFilterSettings": req(rec(obj({"replacements": req(arr(S), [])})), {}),
    "authorSeeds": req(rec(S), {}),
    "characterArchetypes": req(rec(S), {}),
    "locationArchetypes": req(rec(S), {}),
    "regionArchetypes": req(rec(S), {}),
    "imagePromptConfiguration": opt(obj({
        kind: opt(S, CONTRACT, "ImageRequestBase do contrato")
        for kind in ("npcs", "locations", "areas", "regions", "items")}, unknown=("npc", "location")), ACCEPTED),
}
# Chaves do topo que o validador recusou.
SECTIONS_REFUSED = ("musicSettings",)

# O que as respostas do validador não dizem. Vai para a documentação e para o relatório.
NOT_STATED = (
    "combatSettings: a mensagem foi cortada depois de `defaultTierId` (opcionais). Os obrigatórios "
    "`abilityBonus`, `npcDailyHealingAmount`, `damageTypes` e `damageTypePresentation` vieram na segunda rodada.",
    "gameplayMusicSettings: o validador exige ao menos uma família com uma variante que tenha endereço HTTPS. "
    "Um mundo feito aqui não tem faixa hospedada, então sai com o catálogo vazio e esse erro.",
    "Trait.skills[].skill: o validador avisa 'No allowed IDs exist yet' e não diz onde as perícias são declaradas.",
    "successLevelSettings.tiers[]: os campos opcionais (a mensagem pede 'images', sem dar o nome do campo).",
    "itemSettings.tiers[*]: a mensagem foi cortada em `valueRange: { min, m…`.",
    "gameplayMusicSettings: a mensagem foi cortada dentro de `tracks[*].variants[].recordingNames`.",
    "Efeitos de gatilho com o nome cortado na mensagem: player-resource, player-skill, player-attribute e "
    "player-traits (EFFECTS_CUT).",
    "Condições de gatilho além de party-location, quest-status, player-item, time-of-day, action, game-tick e "
    "player-resource (CONDITIONS_ASSUMED).",
    "Campos opcionais de qualquer componente que nenhum documento nosso enviou: uma mensagem de erro só lista "
    "o obrigatório que falta. Onde ficam a descrição e o XP de uma missão, o arco de uma missão, o valor e o "
    "tipo de dano de um item, o modo padrão, o modo e os itens de um início ou de um personagem pronto.",
    "Os campos de Skill, QuestTrigger e WorldLore além dos que enviamos, e o componente Objective fora de "
    "`text` e `status`.",
    "A escala dos números das seções de regra (skillSettings, attributeSettings, locationSettings, "
    "otherSettings…): só o tipo é dito.",
    "Se `storySettings`, `narratorStyle`, `entities` e os marcadores de versão são obrigatórios: os três "
    "documentos os tinham.",
)


# --- completar o que o exportador cria ---------------------------------------------

def _fill(target: dict, fields: dict, template: bool = False) -> None:
    for name, field in fields.items():
        if not field.required or (field.live and template):
            continue
        if name not in target:
            if field.default is None and field.type[0] == "object":
                target[name] = {}
            else:
                target[name] = copy.deepcopy(field.default)
        if field.type[0] == "object" and isinstance(target[name], dict):
            _fill(target[name], field.type[1])


def fill_component(kind: str, component: dict, template: bool = True) -> None:
    """Põe em `component` os campos obrigatórios que faltam, com o padrão do esquema.
    `template`: a entidade leva `Template`, e os campos só de partida em curso ficam de fora."""
    spec = COMPONENTS.get(kind)
    if spec:
        _fill(component, spec["fields"], template)


def fill_sections(state: dict, only=None) -> None:
    """Põe em `state` as seções obrigatórias que faltam e completa os campos delas.
    `only` limita às seções dadas."""
    fields = SECTIONS if only is None else {key: SECTIONS[key] for key in only if key in SECTIONS}
    _fill(state, fields)


def is_definition(kind: str) -> bool:
    """Definição de mundo: o servidor marca com `Template` (guia do agente)."""
    return bool(COMPONENTS.get(kind, {}).get("template"))


# --- conferir ------------------------------------------------------------------------

def _issue(issues, level, code, path, message):
    issues.append({"level": level, "code": code, "path": path, "message": message})


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _type_name(kind) -> str:
    if isinstance(kind, str):
        return kind
    head = kind[0]
    if head == "array":
        return f"Array<{_type_name(kind[1])}>"
    if head == "record":
        return f"{{ [chave]: {_type_name(kind[1])} }}"
    if head == "enum":
        return " | ".join(f'"{value}"' for value in kind[1])
    if head == "nullable":
        return f"{_type_name(kind[1])} | null"
    return {"object": "objeto", "any": "qualquer valor"}.get(head, head)


def _value(value, kind, path, issues) -> None:
    """Confere `value` contra o tipo. Erros entram em `issues`."""
    def bad():
        got = "undefined" if value is _MISSING else repr(value)[:80]
        _issue(issues, "error", "schema.invalid-value", path, f"Esperado {_type_name(kind)}; veio {got}.")

    if isinstance(kind, str):
        ok = {"string": isinstance(value, str), "number": _number(value),
              "int": type(value) is int, "boolean": isinstance(value, bool), "true": value is True}[kind]
        if not ok:
            bad()
        return
    head = kind[0]
    if head == "any":
        return
    if head == "nullable":
        if value is not None:
            _value(value, kind[1], path, issues)
    elif head == "enum":
        if value not in kind[1]:
            bad()
    elif head == "array":
        if not isinstance(value, list):
            return bad()
        for index, row in enumerate(value):
            _value(row, kind[1], f"{path}[{index}]", issues)
    elif head == "record":
        if not isinstance(value, dict):
            return bad()
        for key, row in value.items():
            _value(row, kind[1], f"{path}.{key}", issues)
    elif head == "object":
        if not isinstance(value, dict):
            return bad()
        _object(value, kind[1], kind[2], path, issues)
    elif head == "requirements":
        if not isinstance(value, list):
            return bad()
        for index, row in enumerate(value):
            at = f"{path}[{index}]"
            ok = isinstance(row, dict) and row.get("type") in REQUIREMENT_TYPES and _number(row.get("amount")) \
                and (row.get("type") == "characterLevel" or isinstance(row.get("variable"), str))
            if not ok:
                _issue(issues, "error", "schema.invalid-value", at,
                       "Esperado { type: resource|attribute|skill|trait, variable, amount } ou "
                       "{ type: characterLevel, amount }.")
    elif head == "bonuses":
        if not isinstance(value, list):
            return bad()
        for index, row in enumerate(value):
            ok = isinstance(row, dict) and row.get("type") in BONUS_TYPES and isinstance(row.get("variable"), str) \
                and _number(row.get("value")) and ("pickCount" not in row or _number(row["pickCount"]))
            if not ok:
                _issue(issues, "error", "schema.invalid-value", f"{path}[{index}]",
                       "Esperado { type: resource|stat|attribute|skill, variable, value } (pickCount opcional).")
    elif head in ("conditions", "effects"):
        if not isinstance(value, list):
            return bad()
        for index, row in enumerate(value):
            (_condition if head == "conditions" else _effect)(row, f"{path}[{index}]", issues)


_MISSING = object()


def _object(value: dict, fields: dict, unknown, path, issues, template: bool = False) -> None:
    for name, field in fields.items():
        if name not in value:
            if field.required and not (field.live and template):
                _value(_MISSING, field.type, f"{path}.{name}", issues)
            continue
        _value(value[name], field.type, f"{path}.{name}", issues)
        if not field.stated:
            _issue(issues, "info", "schema.unconfirmed-field", f"{path}.{name}",
                   f"'{name}' não foi dito pelo validador ({field.source}{': ' + field.note if field.note else ''}).")
    for name in value:
        if name in fields:
            continue
        if name in unknown:
            message = f"Campo '{name}' não existe no esquema (o validador recusou)."
        else:
            message = f"Campo '{name}' não está no esquema reconstruído: o validador deve avisar."
        _issue(issues, "warning", "schema.unknown-field", f"{path}.{name}", message)


def _typed(row, table: dict, path, issues, what) -> dict | None:
    if not isinstance(row, dict) or not isinstance(row.get("type"), str):
        _issue(issues, "error", "schema.invalid-value", path, f"{what} precisa ser um objeto com `type`.")
        return None
    fields = table.get(row["type"])
    if fields is None:
        return None
    rest = {key: value for key, value in row.items() if key != "type"}
    _object(rest, fields, (), path, issues)
    return fields


def _effect(row, path, issues) -> None:
    kind = row.get("type") if isinstance(row, dict) else None
    if kind in EFFECTS_CUT:
        _typed(row, EFFECTS_CUT, path, issues, "Efeito")
        _issue(issues, "info", "schema.unconfirmed-field", path,
               f"Efeito '{kind}': o validador cortou o nome deste tipo na mensagem.")
    elif _typed(row, EFFECTS, path, issues, "Efeito") is None and isinstance(kind, str):
        _issue(issues, "error", "schema.invalid-value", path,
               f"Efeito '{kind}' não está na união de efeitos do validador.")
    if kind == "npc-placement" and isinstance(row, dict) and row.get("operation") == "moveTo" \
            and not (isinstance(row.get("location"), str) and isinstance(row.get("area"), str)):
        _issue(issues, "error", "schema.invalid-value", path, "moveTo pede `location` e `area`.")


def _condition(row, path, issues) -> None:
    kind = row.get("type") if isinstance(row, dict) else None
    table = {name: fields for name, (_source, fields) in CONDITIONS.items()}
    if _typed(row, table, path, issues, "Condição") is None and isinstance(kind, str):
        _issue(issues, "info", "schema.unconfirmed-field", path,
               f"Condição '{kind}': o validador não descreveu este tipo.")


def check(state) -> list[dict]:
    """Problemas de um `initialGameState`: [{level, code, path, message}].

    `level` é "error" (o validador recusa), "warning" (ele avisa) ou "info"
    (campo ou tipo que escrevemos sem ele ter confirmado). O bloco de extensão
    deste jogo é a única chave fora do esquema que não gera aviso.
    """
    issues: list[dict] = []
    if not isinstance(state, dict):
        _issue(issues, "error", "schema.invalid-value", "$", "initialGameState precisa ser um objeto.")
        return issues
    for name, field in SECTIONS.items():
        if name == "entities":
            continue
        path = f"$.{name}"
        if name not in state:
            if field.required:
                _value(_MISSING, field.type, path, issues)
            continue
        _value(state[name], field.type, path, issues)
    for name in state:
        if name not in SECTIONS and name != EXTENSION_KEY:
            _issue(issues, "warning", "schema.unknown-field", f"$.{name}",
                   f"Campo '{name}' não está no esquema reconstruído"
                   + (" (o validador recusou)." if name in SECTIONS_REFUSED else ": o validador deve avisar."))
    _rules(state, issues)
    entities = state.get("entities")
    if not isinstance(entities, dict):
        _issue(issues, "error", "schema.invalid-value", "$.entities", "entities precisa ser um objeto {id: entidade}.")
        return issues
    _entities(state, entities, issues)
    return issues


def check_document(document) -> list[dict]:
    """`check` sobre um documento embrulhado ({world: {initialGameState}} e variações)."""
    node = document
    if isinstance(node, dict) and isinstance(node.get("data"), dict) and "world" in node["data"]:
        node = node["data"]
    if isinstance(node, dict) and isinstance(node.get("world"), dict):
        node = node["world"]
    if isinstance(node, dict) and "initialGameState" in node:
        node = node["initialGameState"]
    return check(node)


def summary(issues: list[dict]) -> dict:
    """{errors, warnings, unknown_fields, unconfirmed}: os números que o relatório cita."""
    return {"errors": sum(1 for i in issues if i["level"] == "error"),
            "warnings": sum(1 for i in issues if i["level"] == "warning"),
            "unknown_fields": sum(1 for i in issues if i["code"] == "schema.unknown-field"),
            "unconfirmed": sum(1 for i in issues if i["level"] == "info")}


def _rules(state: dict, issues) -> None:
    """Regras de seção que o validador checa além do tipo."""
    for index, stage in enumerate(state.get("relationshipStages") or [] if isinstance(
            state.get("relationshipStages"), list) else []):
        if isinstance(stage, dict) and not (_number(stage.get("minScore")) and _number(stage.get("maxScore"))):
            _issue(issues, "error", "invariant.relationship-stage-score-number", f"$.relationshipStages[{index}]",
                   f"O estágio '{stage.get('name')}' precisa de minScore e maxScore numéricos e finitos.")
    levels = state.get("successLevelSettings")
    if isinstance(levels, dict):
        tiers = [tier for tier in levels.get("tiers") or [] if isinstance(tier, dict)] \
            if isinstance(levels.get("tiers"), list) else []
        ids = [tier.get("id") for tier in tiers]
        whole = all(key in tier and (tier[key] is None or type(tier[key]) is int)
                    for tier in tiers for key in ("minScore", "maxScore"))
        named = all(isinstance(tier.get("name"), str) and tier["name"] and isinstance(tier.get("prompt"), str)
                    for tier in tiers)
        if not tiers or levels.get("firstSuccessfulTierId") not in ids or not whole or not named:
            _issue(issues, "error", "success-level-settings", "$.successLevelSettings",
                   "Defina a primeira faixa de sucesso e faixas com nome, limites inteiros e prompt.")
        # Segunda rodada do validador: só a faixa mais baixa fica sem mínimo e só a mais alta sem máximo.
        for index, tier in enumerate(tiers):
            if (tier.get("minScore") is None) != (index == 0) and "minScore" in tier:
                _issue(issues, "error", "success-level-settings", f"$.successLevelSettings.tiers[{index}].minScore",
                       "Só a faixa mais baixa fica sem pontuação mínima.")
            if (tier.get("maxScore") is None) != (index == len(tiers) - 1) and "maxScore" in tier:
                _issue(issues, "error", "success-level-settings", f"$.successLevelSettings.tiers[{index}].maxScore",
                       "Só a faixa mais alta fica sem pontuação máxima.")
    stages = [stage for stage in state.get("relationshipStages") or [] if isinstance(stage, dict)
              and _number(stage.get("minScore")) and _number(stage.get("maxScore"))] \
        if isinstance(state.get("relationshipStages"), list) else []
    if stages:
        want = -100
        for stage in sorted(stages, key=lambda row: row["minScore"]):
            if stage["minScore"] > want:
                _issue(issues, "error", "invariant.relationship-stage-gap", "$.relationshipStages",
                       f"Os estágios precisam cobrir de -100 a 100. Falta de {want} a {stage['minScore'] - 1}.")
            want = max(want, stage["maxScore"] + 1)
        if want <= 100:
            _issue(issues, "error", "invariant.relationship-stage-gap", "$.relationshipStages",
                   f"Os estágios precisam cobrir de -100 a 100. Falta de {want} a 100.")
    grant = (state.get("progressionSettings") or {}).get("abilityPointsPerGrant") \
        if isinstance(state.get("progressionSettings"), dict) else None
    if grant is not None and not (type(grant) is int and grant > 0):
        _issue(issues, "error", "invariant.progression-abilityPointsPerGrant",
               "$.progressionSettings.abilityPointsPerGrant", "abilityPointsPerGrant precisa ser um inteiro positivo.")
    tiers = (state.get("itemSettings") or {}).get("tiers") if isinstance(state.get("itemSettings"), dict) else None
    if isinstance(state.get("itemSettings"), dict) and not isinstance(tiers, dict):
        _issue(issues, "error", "item-tier", "$.itemSettings.tiers", "As faixas de item precisam ser um objeto.")
    elif isinstance(tiers, dict):
        if not 1 <= len(tiers) <= 10:
            _issue(issues, "error", "item-tier", "$.itemSettings.tiers", "Configure de 1 a 10 faixas de item.")
        for key, tier in tiers.items():
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", key):
                _issue(issues, "error", "item-tier", f"$.itemSettings.tiers.{key}",
                       "O id da faixa leva de 1 a 48 letras minúsculas, números, _ ou -, começando por letra.")
            for name in ("description", "rarityGuidance"):
                text = tier.get(name) if isinstance(tier, dict) else None
                if isinstance(text, str) and not 1 <= len(text) <= 2000:
                    _issue(issues, "error", "item-tier", f"$.itemSettings.tiers.{key}.{name}",
                           "O texto precisa ter de 1 a 2000 caracteres.")
    music = state.get("gameplayMusicSettings")
    tracks = music.get("tracks") if isinstance(music, dict) else None
    if isinstance(tracks, dict):
        if not tracks:
            _issue(issues, "error", "gameplay-music.empty-catalog", "$.gameplayMusicSettings.tracks",
                   "O Voyage exige ao menos uma família de música.")
        for key, family in tracks.items():
            variants = family.get("variants") if isinstance(family, dict) else None
            at = f"$.gameplayMusicSettings.tracks.{key}.variants"
            if isinstance(variants, list) and not variants:
                _issue(issues, "error", "gameplay-music.empty-variants", at, "A família precisa de ao menos uma variante.")
            for index, variant in enumerate(variants if isinstance(variants, list) else []):
                urls = [variant.get(name) for name in ("url", "narrationUrl")] if isinstance(variant, dict) else []
                if not any(isinstance(url, str) and url.startswith("https://") for url in urls):
                    _issue(issues, "error", "gameplay-music.variant-without-url", f"{at}[{index}]",
                           "A variante precisa de ao menos um endereço HTTPS.")


def _kinds(entity) -> list[str]:
    components = entity.get("components") if isinstance(entity, dict) else None
    return [kind for kind in components if kind not in MARKERS] if isinstance(components, dict) else []


def _entities(state: dict, entities: dict, issues) -> None:
    by_kind: dict[str, dict[str, dict]] = {}
    for key, entity in entities.items():
        path = f"$.entities.{key}"
        if not isinstance(entity, dict) or not isinstance(entity.get("components"), dict):
            _issue(issues, "error", "entity.schema", path, "A entidade precisa de `components`.")
            continue
        if "id" in entity and entity["id"] != key:
            _issue(issues, "error", "entity.schema", f"{path}.id", "`id` precisa ser a chave da entidade ou faltar.")
        for name in entity:
            if name not in ("id", "components"):
                _issue(issues, "warning", "schema.unknown-field", f"{path}.{name}",
                       f"Campo '{name}' não está no esquema reconstruído: o validador deve avisar.")
        if "Archived" in entity["components"]:
            continue
        for kind, row in entity["components"].items():
            at = f"{path}.components.{kind}"
            if kind in MARKERS or kind in SERVER_MANAGED:
                continue
            spec = COMPONENTS.get(kind)
            if spec is None:
                _issue(issues, "error", "entity.schema", at, f"Componente desconhecido: {kind}")
                continue
            by_kind.setdefault(kind, {})[key] = row if isinstance(row, dict) else {}
            if not isinstance(row, dict):
                _issue(issues, "error", "schema.invalid-value", at, "O componente precisa ser um objeto.")
                continue
            _object(row, spec["fields"], spec["unknown"], at, issues, "Template" in entity["components"])
            if kind == "Region":
                for axis in ("x", "y"):
                    if axis in row and not _number(row[axis]):
                        _issue(issues, "error", "invariant.invalid-map-number", f"{at}.{axis}",
                               f"{axis} precisa ser um número finito.")
    _ownership(entities, by_kind, issues)
    _references(state, entities, by_kind, issues)


def _listed(by_kind, owner_kind: str, field: str) -> dict[str, list[str]]:
    """{id do filho: [donos que o listam]} para `owner_kind.field` (lista de ids ou {id: true})."""
    out: dict[str, list[str]] = {}
    for owner_id, row in by_kind.get(owner_kind, {}).items():
        value = row.get(field)
        ids = list(value) if isinstance(value, (list, dict)) else []
        for child in ids:
            if isinstance(child, str):
                out.setdefault(child, []).append(owner_id)
    return out


def _ownership(entities, by_kind, issues) -> None:
    for kind, spec in COMPONENTS.items():
        rows = by_kind.get(kind, {})
        owners = _listed(by_kind, *spec["owner"]) if spec["owner"] else {}
        for key in rows:
            path = f"$.entities.{key}.components.{kind}"
            listed = owners.get(key, [])
            has_template = "Template" in entities[key]["components"]
            if spec["owned"]:
                # O validador recusou Trait, Quest, Arc e NarrativeEvent sem `Template` e sem dono.
                if not has_template and not listed:
                    _issue(issues, "error", "invariant.unowned-entity", path,
                           f'A entidade "{key}" não é registro de mundo nem é listada por um dono.')
            elif spec["owner"]:
                if not listed:
                    _issue(issues, "error", "invariant.unowned-entity", path,
                           f'{kind} "{key}" não é listado por nenhum {spec["owner"][0]}.{spec["owner"][1]}.')
                elif len(listed) > 1 and kind == "Area":
                    _issue(issues, "error", "invariant.unowned-entity", path,
                           f'Area "{key}" é listada por mais de um Location.')
        if spec["owner"]:
            owner_kind, field = spec["owner"]
            for child, listed in owners.items():
                if child not in rows:
                    for owner_id in listed:
                        _issue(issues, "warning", "invariant.invalid-reference",
                               f"$.entities.{owner_id}.components.{owner_kind}.{field}",
                               f'"{child}" não é um {kind} deste documento.')


def _ref(issues, path, value, allowed: dict, what: str, code="invariant.invalid-reference") -> None:
    if isinstance(value, str) and value and value not in allowed:
        _issue(issues, "warning", code, path, f'{what} "{value}" não existe neste documento.')


def _references(state, entities, by_kind, issues) -> None:
    def base(key, kind):
        return f"$.entities.{key}.components.{kind}"

    def each(kind):
        return by_kind.get(kind, {}).items()

    types, locations, areas = by_kind.get("NPCType", {}), by_kind.get("Location", {}), by_kind.get("Area", {})
    for key, row in each("NPC"):
        kind = row.get("type") if isinstance(row.get("type"), str) and row.get("type") else "Unknown"
        if kind not in types:
            _issue(issues, "warning", "invariant.invalid-reference", base(key, "NPC") + ".type",
                   f'Tipo "{kind}" não é um NPCType deste documento.')
        _ref(issues, base(key, "NPC") + ".currentLocation", row.get("currentLocation"), locations, "Local")
        _ref(issues, base(key, "NPC") + ".faction", row.get("faction"), by_kind.get("Faction", {}), "Facção")
        _ref(issues, base(key, "NPC") + ".worldVoiceId", row.get("worldVoiceId"), by_kind.get("WorldVoice", {}), "Voz")
        place = locations.get(row.get("currentLocation")) if isinstance(row.get("currentLocation"), str) else None
        owned = list(place.get("areas") or []) if place and isinstance(place.get("areas"), (dict, list)) else []
        if owned and row.get("currentArea") not in owned:
            _issue(issues, "warning", "invariant.invalid-reference", base(key, "NPC") + ".currentArea",
                   "currentArea está vazio ou fora do local, e o local tem áreas.")
    for key, row in each("Location"):
        _ref(issues, base(key, "Location") + ".region", row.get("region"), by_kind.get("Region", {}), "Região")
    for key, row in each("Region"):
        _ref(issues, base(key, "Region") + ".realm", row.get("realm"), by_kind.get("Realm", {}), "Reino")
    item_settings = state.get("itemSettings") if isinstance(state.get("itemSettings"), dict) else {}
    slot_rows = [row for row in item_settings.get("itemSlots") or [] if isinstance(row, dict)]
    slots = {row.get("slot"): row.get("category") for row in slot_rows}
    categories = item_settings.get("itemCategories") if isinstance(item_settings.get("itemCategories"), list) else []
    for index, row in enumerate(slot_rows):
        if isinstance(row.get("category"), str) and row["category"] not in categories:
            _issue(issues, "warning", "invariant.invalid-reference", f"$.itemSettings.itemSlots[{index}].category",
                   f'Categoria "{row["category"]}" não está em itemCategories.')
    for key, row in each("ItemDefinition"):
        _ref(issues, base(key, "ItemDefinition") + ".slot", row.get("slot"), dict.fromkeys(slots), "Espaço",
             "invariant.invalid-choice")
        wanted = slots.get(row.get("slot")) if isinstance(row.get("slot"), str) else None
        if isinstance(wanted, str) and isinstance(row.get("category"), str) and row["category"] != wanted:
            _issue(issues, "warning", "invariant.invalid-choice", base(key, "ItemDefinition") + ".slot",
                   f'O espaço "{row["slot"]}" é da categoria "{wanted}", e o item é "{row["category"]}".')
    cap = (state.get("attributeSettings") or {}).get("maxStartingAttribute") \
        if isinstance(state.get("attributeSettings"), dict) else None
    for key, row in each("PremadeCharacter"):
        for name, value in (row.get("attributes") or {}).items() if isinstance(row.get("attributes"), dict) else []:
            if _number(cap) and _number(value) and value > cap:
                _issue(issues, "error", "invariant.premade-attribute-cap",
                       f"{base(key, 'PremadeCharacter')}.attributes.{name}",
                       f"{name} {value} passa do limite inicial ({cap}).")
    size = (state.get("locationSettings") or {}).get("regionSize") \
        if isinstance(state.get("locationSettings"), dict) else None
    for key, row in each("Location"):
        for axis in ("x", "y"):
            if _number(size) and size > 0 and _number(row.get(axis)) and abs(row[axis]) > size / 2:
                _issue(issues, "warning", "invariant.invalid-map", f"{base(key, 'Location')}.{axis}",
                       f"{axis} {row[axis]} fica fora da região ({size / 2:g} do centro).")
    skills = {row.get("name") for row in by_kind.get("Skill", {}).values()} | set(by_kind.get("Skill", {}))
    damage_types = (state.get("combatSettings") or {}).get("damageTypes") \
        if isinstance(state.get("combatSettings"), dict) else None
    damage_types = damage_types if isinstance(damage_types, list) else []
    names = (state.get("attributeSettings") or {}).get("attributeNames") \
        if isinstance(state.get("attributeSettings"), dict) else None
    names = dict.fromkeys(name for name in names if isinstance(name, str)) if isinstance(names, list) else {}
    items = by_kind.get("ItemDefinition", {})

    def item_rows(path, rows):
        for index, entry in enumerate(rows if isinstance(rows, list) else []):
            if isinstance(entry, dict):
                _ref(issues, f"{path}[{index}].item", entry.get("item"), items, "Item")

    def id_list(path, rows, allowed, what):
        for index, ident in enumerate(rows if isinstance(rows, list) else []):
            _ref(issues, f"{path}[{index}]", ident, allowed, what)

    traits, abilities = by_kind.get("Trait", {}), by_kind.get("Ability", {})
    for key, row in each("Trait"):
        at = base(key, "Trait")
        for index, entry in enumerate(row.get("attributes") if isinstance(row.get("attributes"), list) else []):
            if isinstance(entry, dict):
                _ref(issues, f"{at}.attributes[{index}].attribute", entry.get("attribute"), names, "Atributo",
                     "invariant.invalid-choice")
        for index, entry in enumerate(row.get("skills") if isinstance(row.get("skills"), list) else []):
            if isinstance(entry, dict) and isinstance(entry.get("skill"), str) and entry["skill"] not in skills:
                _issue(issues, "warning", "invariant.invalid-reference", f"{at}.skills[{index}].skill",
                       f'Perícia "{entry["skill"]}" não é uma perícia declarada neste documento.')
        item_rows(at + ".startingItems", row.get("startingItems"))
        id_list(at + ".abilities", row.get("abilities"), abilities, "Habilidade")
        id_list(at + ".excludedBy", row.get("excludedBy"), traits, "Traço")
        id_list(at + ".unlockedBy", row.get("unlockedBy"), traits, "Traço")
    for key, row in each("PremadeCharacter"):
        at = base(key, "PremadeCharacter")
        id_list(at + ".traits", row.get("traits"), traits, "Traço")
        _ref(issues, at + ".worldVoiceId", row.get("worldVoiceId"), by_kind.get("WorldVoice", {}), "Voz")
    for key, row in each("NPCType"):
        for field in ("vulnerabilities", "resistances", "immunities"):
            for index, damage in enumerate(row.get(field) if isinstance(row.get(field), list) else []):
                if damage not in damage_types:
                    _issue(issues, "warning", "invariant.invalid-reference",
                           f"{base(key, 'NPCType')}.{field}[{index}]",
                           f'Tipo de dano "{damage}" não está em combatSettings.damageTypes.')
    for key, row in each("StoryStart"):
        at = base(key, "StoryStart")
        id_list(at + ".locations", row.get("locations"), locations, "Local")
        id_list(at + ".locationAreas", row.get("locationAreas"), areas, "Área")
        id_list(at + ".startingQuests", row.get("startingQuests"), by_kind.get("Quest", {}), "Missão")
        item_rows(at + ".startingItems", row.get("startingItems"))
    item_rows("$.itemSettings.startingItems", (state.get("itemSettings") or {}).get("startingItems")
              if isinstance(state.get("itemSettings"), dict) else None)
    quests = {key: row for key, row in by_kind.get("Quest", {}).items()
              if "Template" in entities[key]["components"]}
    targets = {"Quest": quests, "NarrativeEvent": by_kind.get("NarrativeEvent", {}), "ItemDefinition": items,
               "NPC": by_kind.get("NPC", {}), "Objective": by_kind.get("Objective", {}), "Location": locations}
    for kind in ("TriggerDefinition", "QuestTrigger"):
        for key, row in each(kind):
            for part in ("effects", "conditions"):
                for index, entry in enumerate(row.get(part) if isinstance(row.get(part), list) else []):
                    if not isinstance(entry, dict):
                        continue
                    at = f"{base(key, kind)}.{part}[{index}]"
                    for field, target in _EFFECT_REFS.items():
                        _ref(issues, f"{at}.{field}", entry.get(field), targets[target], target)
                    if part == "effects" and entry.get("type") in _QUEST_VALUE:
                        _ref(issues, f"{at}.value", entry.get("value"), quests, "Quest")


def describe() -> list[dict]:
    """Uma linha por entrada do esquema: [{path, type, required, source, note}]."""
    rows: list[dict] = []

    def walk(path, fields):
        for name, field in fields.items():
            rows.append({"path": f"{path}.{name}", "type": _type_name(field.type), "required": field.required,
                         "source": field.source, "stated": field.stated, "note": field.note})
            inner = field.type
            while isinstance(inner, tuple) and inner[0] in ("array", "record", "nullable"):
                inner = inner[1]
            if isinstance(inner, tuple) and inner[0] == "object":
                walk(f"{path}.{name}", inner[1])

    walk("$", SECTIONS)
    for kind, spec in COMPONENTS.items():
        walk(f"$.entities.*.components.{kind}", spec["fields"])
    for kind, fields in EFFECTS.items():
        walk(f"effect:{kind}", fields)
    for kind, fields in EFFECTS_CUT.items():
        walk(f"effect:{kind} (nome cortado)", fields)
    for kind, (source, fields) in CONDITIONS.items():
        rows.append({"path": f"condition:{kind}", "type": "objeto", "required": False, "source": source,
                     "stated": True, "note": ""})
        walk(f"condition:{kind}", fields)
    return rows
