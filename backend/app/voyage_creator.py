"""Ponte só de leitura com a Creator API do Voyage e conversor do documento V38.

`convert` transforma o documento (`world.initialGameState` com `entities` e
seções) em dados nativos: fichas, inícios e o JSON de mundo. Todo registro
sai com `voyage_id` (o id da entidade), e toda referência sai com o id ao lado
do nome, para exportar de volta (`voyage_export`) e para um renome não quebrar
nada.

Os nomes de campo são os que o validador oficial declarou (voyage_schema.py,
reconstruído das respostas dele em 11/12/2026). Cada leitor tenta primeiro o
nome real e depois os nomes que este jogo supunha antes dessa conferência, para
os arquivos exportados por versões antigas continuarem abrindo. O que o
validador não disse está marcado em voyage_schema.py e em
docs/paridade-voyage/studio.md e continua sendo suposição.
"""
from collections import Counter
from hashlib import sha256
import re
import unicodedata

import httpx

from app import voyage_version
from app.errors import GameError

# Bloco de extensão deste jogo dentro de initialGameState (voyage_extension.py).
EXTENSION_KEY = "aidungeonLocal"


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


# Raridades do motor cujo id, no documento real, sai sem acento.
_TIER_NAMES = {"epico": "épico", "lendario": "lendário"}

def _quest_id(source_id):
    # Voyage IDs are case-sensitive; native quest IDs must be lower-case.
    return "v-" + sha256(source_id.encode()).hexdigest()[:24]


# Chaves de initialGameState que convert() lê; o resto fica só no documento guardado.
READ_SECTIONS = (
    "entities", "itemSettings", "death", "characterCreationSettings", "narratorStyle", "storySettings",
    "successLevelSettings", "relationshipStages", "skillSettings", "progressionSettings", "endGame",
    "attributeSettings", "locationSettings", "encounterElements", "nameFilterSettings", "aiInstructions",
    "imagePromptConfiguration", "randomNames", "characterArchetypes", "locationArchetypes",
    "regionArchetypes", "authorSeeds", "tipSettings",
    # Marcadores de versão (voyage_version.py) e o bloco de extensão deste jogo.
    *voyage_version.MARKERS, EXTENSION_KEY,
)
# storySettings: o que é lido; o resto aparece como "storySettings.<chave>".
READ_STORY_SETTINGS = ("worldBackground", "questGenerationGuidance")

# Componente -> seção nativa, para o relatório por seção.
SECTION_OF = {
    "NPC": "story_cards.character", "Location": "story_cards.location", "WorldLore": "story_cards.other",
    "Skill": "story_cards.skill", "StoryStart": "story_starts", "Quest": "quests",
    "TriggerDefinition": "triggers", "QuestTrigger": "triggers", "ItemDefinition": "items",
    "PremadeCharacter": "premade_characters", "Faction": "factions", "GameMode": "game_modes",
    "Trait": "traits", "TraitCategory": "trait_categories", "Ability": "powers", "Region": "regions",
    "Realm": "realms", "NPCType": "npc_types", "Resource": "resources", "Arc": "arcs",
    "NarrativeEvent": "events", "WorldVoice": "voices",
}
_CARD_KINDS = {"NPC": "character", "Location": "location", "WorldLore": "other", "Skill": "skill"}
# Componentes em que o texto de apresentação é `basicInfo` (antes supúnhamos `description`).
_BASIC_INFO = ("Location", "NPC", "Region", "Realm", "Faction")
# `Template` e `Archived` são marcas do servidor; grupo e personagem de jogador também são dele.
_STRUCTURAL = ("Order", "Template", "Area", "Objective", "Archived", *voyage_version.SERVER_MANAGED)

# Tarefa de IA do Voyage -> tarefa nativa (world.ai_tasks). As demais ficam no documento.
AI_TASKS = {
    "generateStory": "story", "generateActionInfo": "action_info", "generateNPCIntents": "npc_intents",
    "generateNPCUpdates": "npc_updates", "generateNewNPC": "new_npc", "generateNPCDetails": "new_npc",
    "generateDialogue": "dialogue", "summarization": "summary", "generateLocationDetails": "location",
    "generateRegionDetails": "location", "generateEncounters": "encounter",
    "generateItemGenerationAndUsage": "item", "ItemGenerationAndUsage": "item",
}
IMAGE_KINDS = ("npc", "location", "area", "region", "item")

_ATTRIBUTE_WORDS = {
    "str": ("str", "strength", "forca", "might", "power", "brawn", "body", "físico", "fisico"),
    "dex": ("dex", "dexterity", "destreza", "agility", "agilidade", "reflexes", "finesse", "speed"),
    "con": ("con", "constitution", "constituicao", "vigor", "endurance", "stamina", "toughness", "resistencia"),
    "int": ("int", "intelligence", "inteligencia", "intellect", "mind", "mente", "knowledge", "reason", "astucia",
            "cunning", "wits"),
    "wis": ("wis", "wisdom", "sabedoria", "perception", "percepcao", "willpower", "spirit", "instinct"),
    "cha": ("cha", "charisma", "carisma", "presence", "presenca", "charm", "social"),
}
_DIFFICULTY_WORDS = {
    "very easy": ("veryeasy", "story", "trivial", "muitofacil"), "easy": ("easy", "facil", "casual"),
    "medium": ("medium", "normal", "standard", "default", "medio", "balanced"),
    "hard": ("hard", "dificil", "challenging"),
    "very hard": ("veryhard", "brutal", "nightmare", "extreme", "muitodificil", "hardcore"),
}
_QUEST_STATUS = {
    "expired": "failed", "abandoned": "failed", "rejected": "failed", "active": "accepted",
    "in-progress": "accepted", "inprogress": "accepted", "started": "accepted", "complete": "completed",
    "done": "completed",
}


# --- leitores tolerantes -----------------------------------------------------

def _plain(value: str) -> str:
    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "", text.lower())


def _s(row, *names) -> str:
    """Primeiro texto não vazio entre os nomes de campo."""
    for name in names:
        value = row.get(name) if isinstance(row, dict) else None
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _about(row, *names) -> str:
    """Texto do primeiro campo presente, mesmo vazio: é nele que a exportação escreve."""
    for name in names:
        if isinstance(row, dict) and isinstance(row.get(name), str):
            return row[name]
    return ""


def _level_needed(row):
    """Nível mínimo: `requirements: [{type: characterLevel, amount}]`; antes, `minLevel`."""
    needs = row.get("requirements") if isinstance(row, dict) else None
    for need in needs if isinstance(needs, list) else []:
        if isinstance(need, dict) and need.get("type") == "characterLevel" and _i(need, "amount") is not None:
            return _i(need, "amount")
    return _i(row, "minLevel", "requiredLevel")


def _bonus(row, attribute, refs, skill_name) -> dict | None:
    """Bônus de item do V38 ({type, variable, value}) -> bônus nativo; None se não há equivalente.

    `stat` e `pickCount` não têm par aqui. O que `variable` guarda para perícia
    e recurso não foi dito pelo validador: lemos nome de perícia e id de recurso,
    como nas linhas de traço.
    """
    if not isinstance(row, dict) or "pickCount" in row:
        return None
    value, variable = _i(row, "value"), _s(row, "variable")
    if not value or not variable or not -20 <= value <= 20:
        return None
    if row.get("type") == "attribute":
        key = attribute(variable)
        return {"type": "attribute", "value": value, "target": key} if key else None
    if row.get("type") == "skill":
        return {"type": "skill", "value": value, "target": skill_name(variable)[:40]}
    if row.get("type") == "resource":
        name = refs.resources.get(variable)
        return {"type": "resource_max", "value": value, "target": name[:40]} if name and name != _HEALTH else None
    return None


def _n(row, *names):
    for name in names:
        value = row.get(name) if isinstance(row, dict) else None
        if type(value) in (int, float):
            return value
    return None


def _i(row, *names):
    value = _n(row, *names)
    return int(value) if value is not None and float(value).is_integer() else None


def _first(row, *names):
    for name in names:
        if isinstance(row, dict) and row.get(name) is not None:
            return row[name]
    return None


def _ref_ids(value) -> list[str]:
    """Ids citados: lista de ids, lista de {id}, {id: true} ou um id só."""
    if isinstance(value, str):
        return [value] if value else []
    if isinstance(value, dict):
        return [key for key, on in value.items() if on is not False and isinstance(key, str)]
    out = []
    for row in value if isinstance(value, list) else []:
        if isinstance(row, str) and row:
            out.append(row)
        elif isinstance(row, dict):
            ident = _s(row, "id", "entityId", "ref")
            if ident:
                out.append(ident)
    return out


def _flat(value, limit: int = 20000) -> str:
    """Texto de um bloco que pode vir como texto, lista de blocos ou objeto de seções."""
    if isinstance(value, str):
        return value.strip()[:limit]
    parts = []
    if isinstance(value, list):
        for row in value:
            text = _flat(row.get("text") if isinstance(row, dict) and "text" in row else row, limit)
            if text:
                parts.append(text)
    elif isinstance(value, dict):
        for key, row in value.items():
            text = _flat(row, limit)
            if text:
                parts.append(text if key in ("custom", "text") else f"{key}: {text}")
    return "\n\n".join(parts)[:limit]


def difficulty(value) -> str:
    """Dificuldade do modo na escala nativa; vazio quando não dá para saber."""
    if type(value) in (int, float):
        scale = ("very easy", "easy", "medium", "hard", "very hard")
        return scale[max(0, min(4, int(round(value)) - 1))] if 1 <= value <= 5 else ""
    want = _plain(value)
    if not want:
        return ""
    for name, words in _DIFFICULTY_WORDS.items():
        if want == _plain(name) or want in words:
            return name
    return ""


def attribute_key(label: str, taken=()) -> str:
    """Chave nativa (str, dex…) para o nome de atributo do autor; vazio se não bate."""
    want = _plain(label)
    for key, words in _ATTRIBUTE_WORDS.items():
        if key not in taken and want and (want in words or any(want.startswith(word) for word in words[1:])):
            return key
    return ""


def snap_levels(settings) -> tuple[dict, list[str]]:
    """Faixas de desfecho do autor -> as oito faixas fixas, pela mais próxima.

    As que ficam antes da primeira de sucesso viram falhas; as outras, sucessos.
    Devolve ({faixa: {name, prompt, voyage_id}}, notas do que foi fundido).
    """
    from app.sim import outcomes
    rows = settings if isinstance(settings, list) else _first(settings, "tiers", "levels", "successLevels")
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if not rows:
        return {}, []
    def low(row):
        value = _n(row, "minScore", "min", "threshold")
        if value is None and "minScore" in row:
            return (-1, 0)  # formato real: a faixa mais baixa não tem mínimo
        return (value is None, value or 0)

    rows.sort(key=low)
    first = _s(settings, "firstSuccessfulTierId", "firstSuccessTierId") if isinstance(settings, dict) else ""
    cut = next((i for i, row in enumerate(rows) if first and _s(row, "id", "tierId") == first), None)
    if cut is None:
        cut = next((i for i, row in enumerate(rows) if row.get("isSuccess") is True), len(rows) // 2)
    if all(_s(row, "id", "tierId") in outcomes.TIERS for row in rows) \
            and len({_s(row, "id", "tierId") for row in rows}) == len(rows):
        # Documento exportado daqui: o id de cada faixa já é o nome da faixa do motor.
        return {_s(row, "id"): {key: value for key, value in (
            ("name", _s(row, "name", "label")[:600]), ("prompt", _s(row, "prompt", "instructions")[:600]),
            ("voyage_id", _s(row, "id"))) if value} for row in rows}, []
    fails, wins = rows[:cut], rows[cut:]
    fixed_fails = [tier for tier in outcomes.TIERS if not outcomes.is_success(tier) and tier != "impossible"]
    fixed_wins = [tier for tier in outcomes.TIERS if outcomes.is_success(tier)]
    out, notes = {}, []

    def place(group, slots, single):
        for index, row in enumerate(group):
            if len(group) == 1:
                tier = single
            else:
                tier = slots[round(index * (len(slots) - 1) / (len(group) - 1))]
            name = _s(row, "name", "label")
            if tier in out:
                notes.append(f"Faixa '{name}' ficou junto de '{out[tier].get('name', tier)}' ({tier}).")
                continue
            entry = {key: value for key, value in (("name", name[:600]), ("prompt", _s(row, "prompt", "instructions")[:600]))
                     if value}
            ident = _s(row, "id", "tierId")
            if ident:
                entry["voyage_id"] = ident
            out[tier] = entry

    place(fails, fixed_fails, "failure")
    place(wins, fixed_wins, "success")
    return out, notes


# --- gatilhos ------------------------------------------------------------------

# Tipo de condição ou efeito do V38 -> o que acontece aqui. A tabela é a
# referência do teste tipo a tipo; "assumido" marca nome sem exemplo público.
TRIGGER_TYPES = {
    "conditions": {
        "story": "fato semantic (IA julga a narração)",
        "action": "fato semantic (IA julga a ação)",
        "action-text": "fato semantic sobre o texto da ação",
        "game-tick": "fato turn",
        "player-level": "fato level",
        "player-resource": "fato resource (ou hp para o recurso de vida)",
        "player-traits": "flag traço:<nome>",
        "read-number": "fato flag", "read-string": "fato flag", "read-boolean": "fato flag",
        "player-item": "fato item",
        "party-location": "fato location (pelo id do local)",
        "quest-status": "fato quest",
        "party-member": "fato party (assumido)",
        "npc-in-party": "fato party (assumido)",
        "npc-relationship": "fato relation, stat relationship (assumido)",
        "faction-reputation": "fato faction (assumido)",
        "game-ended": "fato ended (assumido)",
        "time-of-day": None, "npc-health": None, "npc-location": None, "read-array": None,
        "player-gold": None, "player-skill": None, "player-attribute": None, "location-visited": None,
    },
    "effects": {
        "story": "efeito story",
        "item-add": "efeito item", "item-remove": "efeito item",
        "player-experience": "efeito xp",
        "player-resource": "efeito resource",
        "player-traits": "flag traço:<nome>",
        "write-number": "efeito flag", "write-string": "efeito flag", "write-boolean": "efeito flag",
        "quest-init": "missão disponível", "quest-accept": "missão aceita", "quest-plan": "missão planejada",
        "quest-complete": "missão concluída",
        "quest-fail": "missão falha (nome antigo: o validador não tem este efeito)",
        "quest-progress": "progresso da missão", "quest-objective-complete": "objetivo concluído",
        "win-game": "efeito end_game win", "lose-game": "efeito end_game lose", "end-game": "efeito end_game end",
        "npc-in-party": "efeito party_add ou party_remove",
        "party-add": "efeito party_add (nome antigo: o validador não tem este efeito)",
        "party-remove": "efeito party_remove (nome antigo: o validador não tem este efeito)",
        "faction-reputation": "efeito faction (nome antigo: o validador não tem este efeito)",
        "narrative-event-start": "efeito event_start",
        "location-move": None, "music-track-set": None, "music-track-clear": None, "write-array": None,
        "npc-health": None, "npc-location": None, "time-advance": None, "player-gold": None,
        "player-level": None, "image-show": None,
    },
}
_HEALTH = "__health__"


class _Refs:
    """Nomes e ids nativos das entidades que um gatilho pode citar."""

    def __init__(self):
        self.items: dict[str, str] = {}
        self.quests: dict[str, str] = {}
        self.locations: dict[str, str] = {}
        self.npcs: dict[str, str] = {}
        self.resources: dict[str, str] = {}
        self.traits: dict[str, str] = {}
        self.factions: dict[str, str] = {}
        self.events: dict[str, str] = {}


def _op(row, default="equals"):
    from app import voyage_mod
    raw = row.get("operator") or default
    return voyage_mod._OPS.get({"has": "greaterThanOrEqual", "atLeast": "greaterThanOrEqual",
                                "atMost": "lessThanOrEqual", "is": "equals", "isNot": "notEquals"}.get(raw, raw))


def _condition(row, refs: _Refs) -> dict | None:
    """Cláusula nativa, ou None quando o tipo não tem equivalente."""
    from app import voyage_mod
    if not isinstance(row, dict):
        return None
    kind = row.get("type")
    if kind == "player-item":
        ident = _s(row, "item", "itemId")
        name = refs.items.get(ident) or ""
        if not name:
            return None
        qty = _i(row, "value", "quantity")
        qty = 1 if qty is None else qty
        raw = row.get("operator") or "has"
        if raw in ("notContains", "lacks", "hasNot", "missing"):
            op, qty = "lt", max(1, qty)
        elif raw in ("contains", "has"):
            op = "gte"
        else:
            op = _op(row)
        if op is None or not 0 <= qty <= 999:
            return None
        return {"fact": "item", "name": name, "item_id": ident, "op": op, "qty": qty}
    if kind == "party-location":
        ident = _s(row, "value", "location", "locationId")
        if ident not in refs.locations or (row.get("operator") or "equals") not in ("equals", "is", "at"):
            return None
        return {"fact": "location", "location_id": ident, "label": refs.locations[ident]}
    if kind == "quest-status":
        quest = refs.quests.get(_s(row, "questId", "quest"))
        status = _s(row, "value", "status").lower()
        status = _QUEST_STATUS.get(status, status)
        op = _op(row)
        from app.sim import quests
        if not quest or status not in quests.STATUSES or op not in ("eq", "ne"):
            return None
        return {"fact": "quest", "quest_id": quest, "op": op, "value": status}
    if kind in ("party-member", "npc-in-party"):
        ident = _s(row, "npc", "npcId", "value")
        if ident not in refs.npcs:
            return None
        inside = (row.get("operator") or "contains") not in ("notContains", "notEquals", "isNot")
        return {"fact": "party", "name": refs.npcs[ident], "card_id": ident, "value": inside}
    if kind in ("npc-relationship", "npc-relation"):
        ident, op, value = _s(row, "npc", "npcId"), _op(row, "greaterThanOrEqual"), _i(row, "value")
        if ident not in refs.npcs or op is None or value is None:
            return None
        return {"fact": "relation", "card_id": ident, "stat": "relationship", "op": op, "value": value}
    if kind == "faction-reputation":
        faction, op, value = refs.factions.get(_s(row, "faction", "factionId")), _op(row, "greaterThanOrEqual"), _i(row, "value")
        if not faction or op is None or value is None:
            return None
        return {"fact": "faction", "faction_id": faction, "op": op, "value": value}
    if kind == "game-ended":
        result = {"win": "win", "victory": "win", "lose": "lose", "defeat": "lose", "end": "end",
                  "neutral": "end"}.get(_s(row, "value", "result").lower(), "")
        return {"fact": "ended", **({"value": result} if result else {})}
    return voyage_mod._clause(_named(row, refs))


def _named(row: dict, refs: _Refs) -> dict:
    """No documento de mundo a referência é um id; os leitores de mod esperam o nome."""
    out = dict(row)
    resource = out.get("resource")
    if isinstance(resource, str) and resource in refs.resources:
        out["resource"] = "hp" if refs.resources[resource] == _HEALTH else refs.resources[resource]
    if out.get("type") == "player-traits" and isinstance(out.get("value"), str) and out["value"] in refs.traits:
        out["value"] = refs.traits[out["value"]]
    return out


def _effect(row, refs: _Refs) -> dict | None:
    """Efeito nativo, {} quando não faz nada e None quando não há equivalente."""
    from app import voyage_mod
    if not isinstance(row, dict) or row.get("target") is not None:
        # Alvos explícitos (outro jogador, a mesa toda) não existem no efeito nativo.
        return None
    kind = row.get("type")
    quest = refs.quests.get(_s(row, "questId", "quest"))
    if kind in ("item-add", "item-remove"):
        ident = _s(row, "item", "itemId")
        qty = row.get("quantity", 1)
        if ident not in refs.items or type(qty) is not int or not 1 <= qty <= 99:
            return None
        return {"type": "item", "name": refs.items[ident], "item_id": ident,
                "qty": qty if kind == "item-add" else -qty}
    if kind in ("quest-init", "quest-accept", "quest-plan"):
        target = refs.quests.get(row.get("value")) if isinstance(row.get("value"), str) else None
        target = target or quest
        status = {"quest-init": "available", "quest-accept": "accepted", "quest-plan": "planned"}[kind]
        return {"quest_id": target, "status": status} if target else None
    if kind in ("quest-complete", "quest-fail"):
        return {"quest_id": quest, "status": "completed" if kind == "quest-complete" else "failed"} if quest else None
    if kind == "quest-progress":
        return {"quest_id": quest, "progress_delta": 1} if quest else None
    if kind == "quest-objective-complete":
        objective = _s(row, "objectiveId", "objective")
        return {"quest_id": quest, "stage_id": objective, "done": True} if quest and objective else None
    if kind in ("win-game", "lose-game", "end-game"):
        effect = {"type": "end_game", "result": kind.split("-")[0]}
        text = " ".join(_s(row, "instruction", "text", "message").split())[:300]
        return {**effect, "text": text} if text else effect
    if kind == "npc-in-party":
        # O efeito real: {operator: "set", value: true|false, npc}. `toggle` não tem equivalente.
        ident = _s(row, "npc", "npcId")
        if ident not in refs.npcs or row.get("operator", "set") != "set" or not isinstance(row.get("value", True), bool):
            return None
        return {"type": "party_add" if row.get("value", True) else "party_remove", "name": refs.npcs[ident],
                "card_id": ident}
    if kind in ("party-add", "party-remove"):
        ident = _s(row, "npc", "npcId", "value")
        if ident not in refs.npcs:
            return None
        return {"type": kind.replace("-", "_"), "name": refs.npcs[ident], "card_id": ident}
    if kind == "faction-reputation":
        faction, value = refs.factions.get(_s(row, "faction", "factionId")), _i(row, "value")
        if not faction or value is None or row.get("operator") not in ("add", "subtract"):
            return None
        return {"type": "faction", "faction_id": faction,
                "delta": value if row["operator"] == "add" else -value} if value else {}
    if kind in ("narrative-event-start", "event-start"):
        event = refs.events.get(_s(row, "eventId", "event", "value"))
        return {"type": "event_start", "event_id": event} if event else None
    return voyage_mod._effect(_named(row, refs))


def _trigger(entity_id, row, refs: _Refs) -> tuple[dict | None, str, list[str]]:
    """(gatilho, motivo do descarte, tipos de efeito que ficaram de fora)."""
    if not isinstance(row, dict):
        return None, "formato inesperado", []
    if isinstance(row.get("script"), str) and row["script"].strip():
        return None, "tem script em JavaScript", []
    conditions = row.get("conditions") if isinstance(row.get("conditions"), list) else []
    when = [_condition(condition, refs) for condition in conditions]
    if not when or len(when) > 12:
        return None, "sem condição" if not when else "condições demais", []
    missing = [str((c or {}).get("type") if isinstance(c, dict) else c)
               for c, clause in zip(conditions, when) if clause is None]
    if missing:
        return None, "condição sem equivalente: " + ", ".join(sorted(set(missing))), []
    effects = row.get("effects") if isinstance(row.get("effects"), list) else []
    mapped = [_effect(effect, refs) for effect in effects]
    kept = [effect for effect in mapped if effect]
    dropped = [str(e.get("type") if isinstance(e, dict) else e) for e, m in zip(effects, mapped) if m is None]
    if len(kept) > 8:
        dropped += [f"{len(kept) - 8} efeito(s) além do limite de 8"]
        kept = kept[:8]
    if not kept:
        return None, "nenhum efeito com equivalente" + (": " + ", ".join(sorted(set(dropped))) if dropped else ""), []
    trigger = {"id": entity_id, "voyage_id": entity_id, "when": when, "apply": kept,
               "recurring": row.get("recurring") is True}
    name = _s(row, "name", "title")
    if name:
        trigger["name"] = name[:120]
    return trigger, "", dropped


# --- conversão -------------------------------------------------------------------

def convert(document):
    """Documento V38 -> (campos do cenário, world_config ainda sem validar, descartes)."""
    scenario, config, report = convert_report(document)
    return scenario, config, report["skipped"]


def convert_report(document):
    """Como `convert`, com o relatório inteiro: descartes, notas e contagem por componente."""
    source = document["world"]
    state = source["initialGameState"]
    entities = state.get("entities", {})
    config = {"rules": "d20"}
    starts, cards = [], []
    skipped, found, notes = Counter(), Counter(), []
    dropped_triggers, partial_triggers = [], []
    if source.get("isMod") is True:
        notes.append("O arquivo é de um mod (isMod), não de um mundo: foi importado como mundo.")

    def live(entity_id, kind):
        components = entities.get(entity_id, {}).get("components", {}) if isinstance(entity_id, str) else {}
        row = components.get(kind)
        return row if isinstance(row, dict) and "Archived" not in components else None

    def entity_name(entity_id) -> str:
        entity = entities.get(entity_id, {}) if isinstance(entity_id, str) else {}
        if "Archived" in entity.get("components", {}):
            return ""
        for component in entity.get("components", {}).values():
            name = _s(component, "name", "properName", "title")
            if name:
                return name
        return ""

    def order(entity):
        # Registro sem `Order` vem depois dos ordenados, na ordem em que está.
        value = entity.get("components", {}).get("Order")
        value = value.get("order") if isinstance(value, dict) else None
        return (0, value) if type(value) in (int, float) else (1, 0)

    ordered = [(key, e) for key, e in sorted(entities.items(), key=lambda pair: order(pair[1]))
               if "Archived" not in e.get("components", {})]

    def of_kind(kind):
        return [(key, e["components"][kind]) for key, e in ordered
                if isinstance(e["components"].get(kind), dict)]

    # Nomes e ids nativos primeiro: toda referência resolve antes de ser lida.
    refs = _Refs()
    refs.items = {key: _s(row, "name") for key, row in of_kind("ItemDefinition") if _s(row, "name")}
    refs.quests = {key: _quest_id(key) for key, _row in of_kind("Quest")}
    refs.locations = {key: _s(row, "name", "properName") for key, row in of_kind("Location")
                      if _s(row, "name", "properName")}
    refs.npcs = {key: _s(row, "name", "properName") for key, row in of_kind("NPC") if _s(row, "name", "properName")}
    refs.traits = {key: _s(row, "name") for key, row in of_kind("Trait") if _s(row, "name")}
    refs.resources = {key: _HEALTH if row.get("isHealth") else _s(row, "name")
                      for key, row in of_kind("Resource") if _s(row, "name")}
    powers = {key: _s(row, "name") for key, row in of_kind("Ability") if _s(row, "name")}
    regions = {key: row for key, row in of_kind("Region") if _s(row, "name")}
    realms = {key: _s(row, "name") for key, row in of_kind("Realm") if _s(row, "name")}
    npc_types = {key: _s(row, "name") for key, row in of_kind("NPCType") if _s(row, "name")}
    mode_ids = {key: f"mode-{index + 1}" for index, (key, row) in
                enumerate((k, r) for k, r in of_kind("GameMode") if _s(r, "name", "properName"))}
    faction_rows = [(key, row) for key, row in of_kind("Faction") if _s(row, "name", "properName")]
    refs.factions = {key: f"faction-{index + 1}" for index, (key, _row) in enumerate(faction_rows)}
    taken_slugs: set[str] = set()

    def slug(text: str, fallback: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", text).encode("ascii", "ignore")
                      .decode().lower()).strip("-")[:36] or fallback
        ident, n = base, 2
        while ident in taken_slugs:
            ident, n = f"{base}-{n}", n + 1
        taken_slugs.add(ident)
        return ident

    refs.events = {key: slug(_s(row, "title", "name"), "evento")
                   for key, row in of_kind("NarrativeEvent") if _s(row, "title", "name")}
    arc_ids = {key: slug(_arc_title(row), "arco") for key, row in of_kind("Arc") if _arc_title(row)}
    # O traço não diz a categoria: é a categoria que lista os traços dela.
    trait_owner = {trait: key for key, row in of_kind("TraitCategory") for trait in _ref_ids(row.get("traits"))}

    # Atributos do autor -> as seis chaves do pacote de regras.
    attributes, attribute_names = _attributes(state.get("attributeSettings"), notes)

    def attribute(label) -> str:
        return attributes.get(label) or attributes.get(_plain(label)) or attribute_key(str(label))

    def item_list(value) -> list[dict]:
        out = []
        for row in value if isinstance(value, list) else _ref_ids(value):
            ident = row if isinstance(row, str) else _s(row, "item", "itemId", "id")
            name = refs.items.get(ident) or (_s(row, "name") if isinstance(row, dict) else "")
            if not name:
                continue
            qty = _i(row, "quantity", "qty") if isinstance(row, dict) else None
            item = {"name": name, "qty": max(1, min(99, qty or 1))}
            if ident in refs.items:
                item["id"] = ident
            out.append(item)
        return out

    def modifiers(value, key_names, resolve=lambda label: label) -> dict:
        """[{attribute, modifier}] ou {nome: valor} -> {nome nativo: inteiro}."""
        pairs = value.items() if isinstance(value, dict) else [
            (_s(row, *key_names), _n(row, "modifier", "value", "amount"))
            for row in value if isinstance(row, dict)] if isinstance(value, list) else []
        out = {}
        for label, amount in pairs:
            key = resolve(label) if isinstance(label, str) else ""
            if key and type(amount) in (int, float) and int(amount):
                out[key] = int(amount)
        return out

    faction_members: dict[str, list[str]] = {}
    location_points: dict[str, dict] = {}

    for entity_id, entity in ordered:
        components = entity.get("components", {})
        for kind, row in components.items():
            if kind in _STRUCTURAL or kind in ("QuestTrigger", "TriggerDefinition"):
                # Áreas e objetivos entram pelo local e pela missão; gatilhos, no fim.
                continue
            found[kind] += 1
            # A voz do mundo tem `label` no lugar de `name`.
            names = ("label", "name") if kind == "WorldVoice" else ("name", "properName", "title")
            name = _s(row, *names) if isinstance(row, dict) else ""
            if kind == "Arc" and isinstance(row, dict):
                name = _arc_title(row)  # o arco real não tem campo de título
            if not name:
                skipped[kind] += 1
                continue
            desc = _about(row, *(("basicInfo", "description") if kind in _BASIC_INFO else ("description",)))
            if kind == "Quest":
                status = str(row.get("status") or "available")
                status = _QUEST_STATUS.get(status, status)
                quest = {"id": refs.quests[entity_id], "voyage_id": entity_id, "title": name, "status": status,
                         "description": desc or str(row.get("questSource") or ""), "stages": []}
                listed = row.get("objectives")
                # O formato real é {id: true}; antes supúnhamos uma lista de ids.
                for objective_id in listed if isinstance(listed, (list, dict)) else []:
                    if not isinstance(objective_id, str):
                        skipped["Quest.objectives"] += 1
                        continue
                    child = entities.get(objective_id, {}).get("components", {}).get("Objective") or {}
                    title = _s(child, "text", "name", "description")
                    if title:
                        quest["stages"].append({"id": objective_id, "title": title[:120],
                                                "done": child.get("status") == "completed" or child.get("completed") is True})
                    else:
                        skipped["Quest.objectives"] += 1
                if isinstance(row.get("xp"), int):
                    quest["xp"] = row["xp"]
                arc = arc_ids.get(_s(row, "arc", "arcId"))
                if arc:
                    quest["arc_id"] = arc
                config.setdefault("quests", []).append(quest)
            elif kind in _CARD_KINDS:
                # O ID da entidade fica na ficha: dois homônimos continuam distinguíveis.
                sheet = {"voyage_id": entity_id}
                entry = desc
                if kind == "NPC":
                    _npc_sheet(sheet, row, refs, npc_types, live, entity_name)
                    faction = _s(row, "faction", "factionId")
                    if faction in refs.factions:
                        faction_members.setdefault(faction, []).append(entity_id)
                elif kind == "Location":
                    sheet["areas"] = []
                    for area_id in _ref_ids(row.get("areas")):
                        area = live(area_id, "Area")
                        if area and _s(area, "name"):
                            about = area.get("description")
                            sheet["areas"].append({"name": _s(area, "name"), "voyage_id": area_id,
                                                   "description": about if isinstance(about, str) else ""})
                    region_id = _s(row, "region", "regionId", "parentRegion")
                    if region_id in regions:
                        sheet["region"], sheet["region_id"] = _s(regions[region_id], "name"), region_id
                    x, y = _n(row, "x", "posX"), _n(row, "y", "posY")
                    if x is None or y is None:
                        point = _first(row, "position", "coordinates")
                        x, y = _n(point, "x"), _n(point, "y")
                    if x is not None and y is not None:
                        location_points[entity_id] = {"x": x, "y": y, "region": region_id if region_id in regions else ""}
                    if row.get("hidden") is True or row.get("isHidden") is True or row.get("initialKnown") is False:
                        sheet["hidden"] = True
                elif kind == "WorldLore":
                    entry = _s(row, "text", "content") or desc
                elif kind == "Skill":
                    extra = [text for text in (_s(row, "type"), _s(row, "attribute")) if text]
                    if extra:
                        sheet["skill"] = {"type": _s(row, "type"), "attribute": _s(row, "attribute")}
                cards.append({"title": name, "type": _CARD_KINDS[kind], "entry": entry, "triggers": [name],
                              "sheet": sheet})
            elif kind == "StoryStart":
                text = _s(row, "storyStart") or _flat(row.get("authoredOpening")) or desc
                if not text and row.get("storyStart") is None:
                    skipped[kind] += 1
                    continue
                starts.append({"id": entity_id, "title": name, "text": row.get("storyStart") or text})
                setup = {}
                place = next((p for p in _ref_ids(row.get("locations")) if p in refs.locations), "") \
                    or _s(row, "location", "startingLocation", "startLocation", "locationId")
                if place in refs.locations:
                    setup["location"], setup["location_id"] = refs.locations[place], place
                items = item_list(_first(row, "startingItems", "items", "partyItems"))
                if items:
                    setup["items"] = items
                quest_ids = [refs.quests[q] for q in _ref_ids(_first(row, "startingQuests", "quests")) if q in refs.quests]
                if quest_ids:
                    setup["quests"] = quest_ids
                mode = mode_ids.get(_s(row, "gameMode", "mode", "gameModeId"))
                if mode:
                    setup["mode"] = mode
                if setup:
                    config.setdefault("start_setups", {})[entity_id[:80]] = setup
            elif kind == "PremadeCharacter":
                premade = {"name": name, "description": desc, "voyage_id": entity_id}
                backstory = _s(row, "backstory", "background", "history")
                if backstory:
                    premade["backstory"] = backstory
                trait_ids = [t for t in _ref_ids(row.get("traits")) if t in refs.traits]
                if trait_ids:
                    premade["traits"] = [refs.traits[t] for t in trait_ids]
                    premade["trait_ids"] = trait_ids
                stats = modifiers(row.get("attributes"), ("attribute", "attributeId", "name"), attribute)
                if stats:
                    premade["attributes"] = stats
                items = item_list(_first(row, "items", "startingItems", "inventory"))
                if items:
                    premade["items"] = items
                voice = _s(row, "worldVoiceId", "voiceId")
                if voice:
                    premade["voice_id"] = voice
                config.setdefault("premade_characters", []).append(premade)
            elif kind == "ItemDefinition":
                item = {"name": name, "description": desc, "voyage_id": entity_id}
                for field in ("value", "slot", "category", "tier"):
                    if isinstance(row.get(field), (str, int)):
                        item[field] = row[field]
                if item.get("tier") in _TIER_NAMES:
                    item["tier"] = _TIER_NAMES[item["tier"]]  # o id real não leva acento
                damage_type = _s(row, "damageType")
                if damage_type:
                    item["damage_type"] = damage_type
                bonuses = [b for b in (_bonus(b, attribute, refs, lambda label: entity_name(label) or label)
                                       for b in row.get("bonuses") or []) if b] \
                    if isinstance(row.get("bonuses"), list) else []
                if bonuses:
                    item["bonuses"] = bonuses[:8]
                config.setdefault("items", []).append(item)
            elif kind == "Ability":
                power = {"name": name, "description": desc, "voyage_id": entity_id}
                for target, names in (("cooldown", ("cooldown", "cooldownTurns")), ("bonus", ("bonus", "rollBonus", "modifier"))):
                    value = _i(row, *names)
                    if value is not None:
                        power[target] = value
                if _level_needed(row) is not None:
                    power["min_level"] = _level_needed(row)
                if _s(row, "damageType"):
                    power["damage_type"] = _s(row, "damageType")
                needs = [powers.get(p) or refs.traits.get(p) or "" for p in _ref_ids(row.get("prerequisites"))]
                if any(needs):
                    power["prerequisites"] = [n for n in needs if n]
                config.setdefault("powers", []).append(power)
            elif kind == "Region":
                region = {"name": name, "description": desc, "voyage_id": entity_id}
                x, y = _n(row, "x", "cellX"), _n(row, "y", "cellY")
                if x is not None and y is not None:
                    region["cell"] = {"x": x, "y": y}
                if isinstance(row.get("initialKnown"), bool):
                    region["known"] = row["initialKnown"]
                realm = realms.get(_s(row, "realm", "realmId"))
                if realm:
                    region["realm"] = realm
                low, high = _i(row, "minLevel", "npcMinLevel"), _i(row, "maxLevel", "npcMaxLevel")
                if low is not None and high is not None:
                    region["npc_level"] = [low, high]
                config.setdefault("regions", []).append(region)
            elif kind == "Realm":
                realm = {"name": name, "description": desc, "voyage_id": entity_id}
                if isinstance(_first(row, "initialKnown", "known"), bool):
                    realm["known"] = _first(row, "initialKnown", "known")
                config.setdefault("realms", []).append(realm)
            elif kind == "NPCType":
                config.setdefault("npc_types", []).append(_npc_type(entity_id, name, desc, row, powers, refs))
            elif kind == "TraitCategory":
                category = {"name": name, "description": desc, "voyage_id": entity_id}
                picks = _i(row, "maxSelections", "startingPicks", "picksAtStart", "initialPicks", "start")
                if picks is not None:
                    category["start"] = max(0, min(5, picks))
                config.setdefault("trait_categories", []).append(category)
            elif kind == "Trait":
                category_id = trait_owner.get(entity_id) or row.get("category") or row.get("categoryId")
                trait = {"name": name, "description": desc, "voyage_id": entity_id,
                         "category": (entity_name(category_id) if isinstance(category_id, str) else "")
                         or (category_id if isinstance(category_id, str) else "") or "traço"}
                if isinstance(category_id, str) and live(category_id, "TraitCategory"):
                    trait["category_id"] = category_id
                narrative = _s(row, "traitNarrativeEffects", "narrative")
                if narrative:
                    trait["narrative"] = narrative
                for target, names, resolve in (
                        ("attributes", ("attribute", "attributeId"), attribute),
                        ("skills", ("skill", "skillId"), lambda label: entity_name(label) or label),
                        ("resources", ("resource", "resourceId"),
                         lambda label: {_HEALTH: "hp"}.get(refs.resources.get(label), refs.resources.get(label) or label))):
                    table = modifiers(row.get(target), names, resolve)
                    if table:
                        trait[target] = table
                items = item_list(_first(row, "startingItems", "items"))
                if items:
                    trait["items"] = items
                power_ids = [p for p in _ref_ids(_first(row, "abilities", "powers")) if p in powers]
                if power_ids:
                    trait["powers"], trait["power_ids"] = [powers[p] for p in power_ids], power_ids
                excludes = [refs.traits.get(t) or t for t in _ref_ids(_first(row, "excludedBy", "excludes"))]
                if excludes:
                    trait["excludes"] = excludes
                level = _level_needed(row)
                if level is not None:
                    trait["min_level"] = level
                config.setdefault("traits", []).append(trait)
            elif kind == "GameMode":
                mode = {"id": mode_ids[entity_id], "voyage_id": entity_id, "name": name, "description": desc,
                        "instructions": row.get("instructions") or ""}
                intent = _s(row, "npcIntentInstructions", "npcInstructions")
                if intent:
                    mode["npc_instructions"] = intent
                ask = _s(row, "askTheNarratorPrompt", "askNarratorPrompt")
                if ask:
                    mode["ask_narrator_prompt"] = ask
                if row.get("difficulty") is not None:
                    level = difficulty(row["difficulty"])
                    if level:
                        mode["difficulty"] = level
                    else:
                        notes.append(f"Modo '{name}': dificuldade '{row['difficulty']}' sem equivalente; ficou em médio.")
                if row.get("isDefault") is True or row.get("default") is True:
                    config.setdefault("default_mode", mode["id"])
                config.setdefault("game_modes", []).append(mode)
            elif kind == "Faction":
                faction = {"id": refs.factions[entity_id], "voyage_id": entity_id, "name": name, "description": desc}
                secret = _s(row, "hiddenInfo", "secret")
                if secret:
                    faction["secret"] = secret
                config.setdefault("factions", []).append(faction)
            elif kind == "Resource" and not row.get("isHealth"):
                config.setdefault("resources", []).append({**row, "voyage_id": entity_id})
            elif kind == "Arc":
                arc = {"id": arc_ids[entity_id], "voyage_id": entity_id, "title": name}
                for target, names in (("theme", ("theme", "description")), ("premise", ("surfacePremise", "premise", "setup")),
                                      ("conclusion", ("expectedConclusion", "conclusion", "resolution", "ending"))):
                    if _s(row, *names):
                        arc[target] = _s(row, *names)
                secrets = _first(row, "secrets", "reveals", "revelations")
                secrets = [s if isinstance(s, str) else _s(s, "text", "description") for s in secrets] \
                    if isinstance(secrets, list) else []
                if any(secrets):
                    arc["secrets"] = [s for s in secrets if s]
                if _i(row, "minQuestsForConclusion", "minQuests", "minimumQuests") is not None:
                    arc["min_quests"] = _i(row, "minQuestsForConclusion", "minQuests", "minimumQuests")
                config.setdefault("arcs", []).append(arc)
            elif kind == "NarrativeEvent":
                beats = _s(row, "beats", "instructions", "description", "prompt")
                if not beats:
                    skipped[kind] += 1
                    continue
                event = {"id": refs.events[entity_id], "voyage_id": entity_id, "title": name, "beats": beats}
                if _i(row, "targetTurns", "duration", "turns") is not None:
                    event["target_turns"] = _i(row, "targetTurns", "duration", "turns")
                config.setdefault("events", []).append(event)
            elif kind == "WorldVoice":
                voice = {"id": entity_id, "voyage_id": entity_id, "name": name,
                         "voice": _s(row, "voiceTag", "voice", "voiceId")}
                if not voice["voice"]:
                    skipped[kind] += 1  # sem a voz do servidor não há o que tocar
                    continue
                speed = _n(row, "speed")
                voice["speed"] = max(0.5, min(2.0, float(speed))) if speed is not None else 1.0
                if isinstance(row.get("tags"), list):
                    voice["tags"] = row["tags"]
                config.setdefault("voices", []).append(voice)
            else:
                skipped[kind] += 1

    # Facções: quem o documento lista e quem aponta para a facção na própria ficha.
    for entity_id, row in faction_rows:
        ids = [m for m in _ref_ids(row.get("members")) if m in refs.npcs]
        ids += [m for m in faction_members.get(entity_id, []) if m not in ids]
        faction = next((f for f in config.get("factions", []) if f["voyage_id"] == entity_id), None)
        if faction and ids:
            faction["members"], faction["member_ids"] = [refs.npcs[m] for m in ids], ids

    # Gatilhos por último: já conhecem itens, missões, locais e facções.
    for entity_id, entity in ordered:
        for kind in ("TriggerDefinition", "QuestTrigger"):
            row = entity["components"].get(kind)
            if row is None:
                continue
            found[kind] += 1
            trigger, reason, dropped = _trigger(entity_id, row, refs)
            label = _s(row, "name", "title") or entity_id
            if trigger is None:
                skipped[kind] += 1
                dropped_triggers.append({"id": entity_id, "name": label, "reason": reason})
                continue
            if dropped:
                partial_triggers.append({"id": entity_id, "name": label, "dropped": dropped})
            config.setdefault("triggers", []).append(trigger)

    # Native quests otherwise add the world's default completion XP on top of the author's payout.
    paid = {effect["quest_id"] for trigger in config.get("triggers", [])
            if any(e.get("type") == "xp" for e in trigger["apply"])
            for effect in trigger["apply"] if effect.get("status") == "completed"}
    for quest in config.get("quests", []):
        if quest["id"] in paid:
            quest.setdefault("xp", 0)

    _settings(state, config, refs, notes, item_list)
    _map(config, cards, starts, regions, location_points, state)
    if config.get("premade_characters"):
        creation = state.get("characterCreationSettings") if isinstance(state.get("characterCreationSettings"), dict) else {}
        config["character_creation"] = {"custom_allowed": creation.get("customizationEnabled", True)}
    if attribute_names:
        config["attribute_names"] = attribute_names
    scenario = {"title": source["title"], "description": source.get("description") or "",
                "tags": source.get("tags") or [], "story_starts": starts, "story_cards": cards}
    story = state.get("storySettings") if isinstance(state.get("storySettings"), dict) else {}
    if isinstance(story.get("worldBackground"), str):
        scenario["plot_essentials"] = story["worldBackground"]
    report = {"skipped": dict(skipped), "found": dict(found), "notes": notes,
              "dropped_triggers": dropped_triggers, "partial_triggers": partial_triggers}
    return scenario, config, report


def _arc_title(row) -> str:
    """Título do arco. O componente real não tem um: sai do tema, ou do começo da premissa."""
    return (_s(row, "name", "title", "theme") or _s(row, "surfacePremise", "premise")[:60].strip())[:120]


def _npc_sheet(sheet, row, refs, npc_types, live, entity_name) -> None:
    traits = row.get("personality")
    if isinstance(traits, list):
        # O formato real é uma lista de traços; a ficha nativa guarda um texto.
        text = ", ".join(t.strip() for t in traits if isinstance(t, str) and t.strip())
        if text:
            sheet["personality"] = text
    for target, names in (("personality", ("personality",)), ("notes", ("hiddenInfo", "secret", "hidden"))):
        text = _s(row, *names)
        if text:
            sheet[target] = text
    place = _s(row, "currentLocation", "location", "locationId")
    if place in refs.locations:
        sheet["location"], sheet["location_id"] = refs.locations[place], place
    area = _s(row, "currentArea", "area", "areaId")
    if live(area, "Area") and _s(live(area, "Area"), "name"):
        sheet["area"], sheet["area_id"] = _s(live(area, "Area"), "name"), area
    faction = _s(row, "faction", "factionId")
    if faction in refs.factions:
        sheet["faction"], sheet["faction_id"] = entity_name(faction), faction
    kind = _s(row, "type", "npcType", "npcTypeId")
    if kind in npc_types:
        sheet["npc_type"], sheet["npc_type_id"] = npc_types[kind], kind
    voice = _s(row, "worldVoiceId", "voiceId")
    if voice:
        sheet["voice_id"] = voice


def _npc_type(entity_id, name, desc, row, powers, refs) -> dict:
    out = {"name": name, "description": desc, "voyage_id": entity_id}
    lists = {"resistances": [], "vulnerabilities": [], "immunities": []}
    words = {"resist": "resistances", "resistant": "resistances", "resistance": "resistances",
             "weak": "vulnerabilities", "weakness": "vulnerabilities", "vulnerable": "vulnerabilities",
             "vulnerability": "vulnerabilities", "immune": "immunities", "immunity": "immunities"}
    responses = _first(row, "damageResponses", "damageTypeResponses", "damageResponse")
    pairs = responses.items() if isinstance(responses, dict) else [
        (_s(r, "damageType", "type"), _s(r, "response", "value")) for r in responses if isinstance(r, dict)
    ] if isinstance(responses, list) else []
    for damage, response in pairs:
        target = words.get(str(response).lower()) if isinstance(response, str) else None
        if target and isinstance(damage, str) and damage.strip():
            lists[target].append(damage.strip())
    for key, names in (("resistances", ("resistances",)), ("vulnerabilities", ("vulnerabilities", "weaknesses")),
                       ("immunities", ("immunities",))):
        extra = _first(row, *names)
        lists[key] += [d.strip() for d in extra if isinstance(d, str) and d.strip()] if isinstance(extra, list) else []
        if lists[key]:
            out[key] = list(dict.fromkeys(lists[key]))
    scale = _n(row, "healthScale", "hpMultiplier", "healthMultiplier")
    if scale is not None and scale > 0:
        out["hp_mult"] = scale
    granted = [powers[p] for p in _ref_ids(_first(row, "abilities", "powers")) if p in powers]
    if granted:
        out["powers"] = granted
    items = [refs.items[i] for i in _ref_ids(row.get("items")) if i in refs.items]
    if items:
        out["items"] = items
    return out


def _attributes(settings, notes) -> tuple[dict, dict]:
    """({rótulo do autor: chave nativa}, attribute_names)."""
    rows = settings if isinstance(settings, list) else _first(settings, "attributeNames", "attributes", "list")
    # O formato real é `attributeNames: [nome]`; antes supúnhamos `attributes: [{id, name, shortName}]`.
    rows = [{"name": row} if isinstance(row, str) else row for row in rows] if isinstance(rows, list) else []
    rows = [row for row in rows if isinstance(row, dict) and _s(row, "name")]
    lookup, names, taken, late = {}, {}, [], []
    for row in rows:
        key = attribute_key(_s(row, "id", "key"), taken) or attribute_key(_s(row, "name"), taken)
        if key:
            taken.append(key)
            _bind_attribute(lookup, names, row, key)
        else:
            late.append(row)
    free = [key for key in _ATTRIBUTE_WORDS if key not in taken]
    for row in late:
        if not free:
            notes.append(f"Atributo '{_s(row, 'name')}' não tem lugar entre os seis do pacote de regras.")
            continue
        _bind_attribute(lookup, names, row, free.pop(0))
    return lookup, names


def _bind_attribute(lookup, names, row, key) -> None:
    name = _s(row, "name")
    for label in (_s(row, "id", "key"), name):
        if label:
            lookup[label] = key
            lookup[_plain(label)] = key
    entry = {"name": name[:30]}
    short = _s(row, "shortName", "abbreviation", "short")
    if short:
        entry["short"] = short[:6]
    from app import stats
    if entry != {"name": stats.ABILITY_LABELS.get(key)}:
        # Atributo com o nome que o motor já usa não é um renome.
        names[key] = entry


def _settings(state, config, refs, notes, item_list) -> None:
    """Seções de initialGameState que não são entidades."""
    from app.sim.gear import DEFAULT_SLOTS
    items = state.get("itemSettings") if isinstance(state.get("itemSettings"), dict) else {}
    slots = []
    for row in items.get("itemSlots") or [] if isinstance(items.get("itemSlots"), list) else []:
        if isinstance(row, dict) and row.get("slot"):
            # `quantity` é o nome real; o motor guarda `qty`.
            slot = {key: value for key, value in row.items() if key != "quantity"}
            if "quantity" in row:
                slot.setdefault("qty", row["quantity"])
            slots.append(slot)
    explicit = {item["slot"] for item in config.get("items", []) if item.get("slot")}
    settings = {}
    if slots or explicit:
        slots = slots or [dict(row) for row in DEFAULT_SLOTS]
        for slot in sorted(explicit - {row["slot"] for row in slots}):
            slots.append({"slot": slot, "category": slot, "qty": 1})
        settings["slots"] = slots
    currency = _first(items, "currencyName", "currency")
    if isinstance(currency, str) and currency.strip():
        settings["currency"] = currency.strip()[:40]
    elif isinstance(currency, dict) and _s(currency, "name"):
        settings["currency"] = _s(currency, "name")[:40]
    for target, names in (("tiers", ("tiers", "itemTiers")), ("categories", ("itemCategories", "categories"))):
        rows = _first(items, *names)
        if isinstance(rows, dict):
            # As faixas reais são um objeto {id: {displayName…}}: o motor guarda só os nomes.
            rows = [_s(spec, "displayName", "name") or key for key, spec in rows.items()]
        rows = [r.strip()[:40] if isinstance(r, str) else _s(r, "name")[:40] for r in rows] if isinstance(rows, list) else []
        if any(rows):
            settings[target] = [r for r in rows if r][:40]
    starting = item_list(_first(items, "startingItems", "initialItems"))
    if starting:
        settings["starting_items"] = starting[:20]
    if settings:
        config["item_settings"] = settings
    if isinstance(state.get("death"), dict):
        config["death"] = state["death"]
    if isinstance(state.get("narratorStyle"), str) and state["narratorStyle"]:
        config["narrator"] = state["narratorStyle"]
    story = state.get("storySettings") if isinstance(state.get("storySettings"), dict) else {}
    if _s(story, "questGenerationGuidance"):
        config["quest_guidance"] = _s(story, "questGenerationGuidance")

    from app.sim import outcomes, progress, society
    levels, merged = snap_levels(state.get("successLevelSettings"))
    usual = outcomes.ladder(None)
    # Faixa igual à do motor (nome, texto e id) não é troca do autor: não vira regra do mundo.
    custom = {tier: row for tier, row in levels.items() if row != {
        "name": usual[tier]["name"], "prompt": usual[tier]["prompt"], "voyage_id": tier}}
    if custom:
        config["success_levels"] = levels
        notes.extend(merged)

    stages = state.get("relationshipStages")
    stages = stages if isinstance(stages, list) else _first(stages, "stages", "list")
    rows = []
    for row in stages if isinstance(stages, list) else []:
        low = _i(row, "minScore", "min", "minValue", "threshold")
        if low is not None and isinstance(row, dict) and "minScore" in row:
            # O documento real mede o vínculo de -100 a 100; o motor, de 0 a 100.
            low = max(0, min(100, -((-(low + 100)) // 2)))
        if _s(row, "name") and low is not None:
            entry = {"name": _s(row, "name")[:40], "min": low}
            if _s(row, "id"):
                entry["voyage_id"] = _s(row, "id")
            rows.append(entry)
    rows.sort(key=lambda r: r["min"])
    if len(rows) >= 2 and rows != [dict(row) for row in society.RELATIONSHIP_STAGES]:
        config["relationship_stages"] = rows

    skills = _renamed(state.get("skillSettings"), {
        "start_xp": ("startingXPToLevelUpSkill", "startXp", "startingXp"),
        "xp_per_level": ("additionalXPRequiredPerSkillLevel", "xpPerLevel"),
        "max_level": ("maxSkillLevel", "maxLevel", "levelCap"),
        "learn_chance": ("baseChanceToLearnNewSkill", "learnChance", "chanceToLearn"),
        "char_xp_per_level": ("charXPPerSkillLevel", "charXpPerLevel", "characterXpPerLevel")})
    rewards = state["skillSettings"].get("skillXPRewards") if isinstance(state.get("skillSettings"), dict) else None
    if isinstance(rewards, dict) and levels:
        # XP por faixa de desfecho, pelo id da faixa no documento.
        by_source = {row.get("voyage_id"): tier for tier, row in levels.items() if row.get("voyage_id")}
        table = {by_source[key]: int(value) for key, value in rewards.items()
                 if key in by_source and type(value) in (int, float) and 0 <= value <= 100000}
        if table:
            skills["xp"] = table
    # Valor igual ao padrão do motor não é regra do mundo.
    skills = {key: value for key, value in skills.items() if value != society.SKILL_DEFAULTS.get(key)}
    if skills:
        config["skill_settings"] = skills
    progression = _renamed(state.get("progressionSettings"), {
        "first_level_xp": ("startingCharacterLevelUpRequirement", "firstLevelXp", "baseXp"),
        "extra_xp_per_level": ("extraRequiredXPPerCharacterLevel", "extraXpPerLevel", "xpIncreasePerLevel"),
        "max_level": ("maxCharacterLevel", "maxLevel", "levelCap"),
        "attribute_every": ("attributePointEveryLevels", "attributeEvery", "attributePointsEvery"),
        "attribute_points": ("attributePointsPerGrant", "attributePoints", "attributePointsPerLevel"),
        "trait_every": ("traitPickEveryLevels", "traitEvery", "traitPickEvery"),
        "trait_picks": ("traitPicksPerGrant", "traitPicks", "traitPicksPerLevel"), "quest_xp": ("questXp",),
        "discovery_xp": ("locationDiscoveryXP", "discoveryXp")})
    raw_progression = state.get("progressionSettings") if isinstance(state.get("progressionSettings"), dict) else {}
    titles = [{"level": _i(row, "levelGranted", "level"), "title": _s(row, "title", "name")}
              for row in _first(raw_progression, "milestoneTitles", "titles") or [] if isinstance(row, dict)]
    titles = [row for row in titles if row["level"] is not None and row["title"]]
    progression = {key: value for key, value in progression.items() if value != progress.DEFAULTS.get(key)}
    if titles:
        progression["titles"] = titles
    if progression:
        config["level_progression"] = progression

    ending = state.get("endGame") if isinstance(state.get("endGame"), dict) else {}
    end_game = {}
    for result, names in (("win", ("win", "victory", "winText")), ("lose", ("lose", "defeat", "loseText")),
                          ("end", ("end", "neutral", "endText"))):
        value = _first(ending, *names)
        text = value.strip() if isinstance(value, str) else _s(value, "instructions", "text", "prompt")
        if text:
            end_game[result] = {"instructions": text}
    if end_game:
        config["end_game"] = end_game

    location = _renamed(state.get("locationSettings"), {
        "encounter_chance": ("encounterChance",), "speed_kmh": ("speedKmh", "travelSpeed", "travelSpeedKmh"),
        "encounters_enabled": ("encountersEnabled", "generateEncounters"), "region_size": ("regionSize", "regionSizeKm")})
    if location:
        config["location_settings"] = location
    elements = state.get("encounterElements")
    if isinstance(elements, dict) and not isinstance(_first(elements, "elements", "list"), list):
        # O formato real é {nome: descrição}; antes supúnhamos uma lista.
        elements = [{"name": key, "description": text} for key, text in elements.items() if isinstance(text, str)]
    elements = elements if isinstance(elements, list) else _first(elements, "elements", "list")
    encounters = []
    for row in elements if isinstance(elements, list) else []:
        name = row.strip() if isinstance(row, str) else _s(row, "name", "title")
        if not name:
            continue
        entry = {"name": name[:80]}
        if isinstance(row, dict):
            if _s(row, "description", "text"):
                entry["description"] = _s(row, "description", "text")
            if row.get("hostile") is True:
                entry["hostile"] = True
            if _s(row, "id"):
                entry["voyage_id"] = _s(row, "id")
        # Sem id no documento: um id que não muda entre duas leituras do mesmo arquivo.
        entry.setdefault("voyage_id", f"enc{len(encounters):05d}")
        encounters.append(entry)
    if encounters:
        config["encounters"] = encounters

    names = state.get("nameFilterSettings")
    table = {}
    for term, spec in names.items() if isinstance(names, dict) else []:
        options = spec.get("replacements") if isinstance(spec, dict) else spec
        clean = [o.strip() for o in options if isinstance(o, str) and o.strip() and len(o) <= 80] \
            if isinstance(options, list) else []
        if isinstance(term, str) and term.strip() and len(term) <= 80 and clean and len(table) < 300:
            table[term.strip()] = list(dict.fromkeys(clean))[:50]
    if table:
        config["replacements"] = table

    tasks: dict = {}
    instructions = state.get("aiInstructions") if isinstance(state.get("aiInstructions"), dict) else {}
    for source_task, value in instructions.items():
        task = AI_TASKS.get(source_task)
        text = _flat(value)
        if task and text:
            tasks[task] = (tasks[task] + "\n\n" + text) if task in tasks else text
    images = state.get("imagePromptConfiguration") or instructions.get("imagePromptConfiguration")
    for kind in IMAGE_KINDS if isinstance(images, dict) else ():
        text = _flat(_first(images, kind, kind + "s", kind.upper(), kind.capitalize()))
        if text:
            tasks.setdefault("image", {})[kind] = text
    if tasks:
        config["ai_tasks"] = tasks

    for target, key in (("random_names", "randomNames"), ("author_seeds", "authorSeeds")):
        value = state.get(key)
        # {male: [], female: []} é a seção obrigatória vazia: não há nomes para guardar.
        if isinstance(value, (dict, list)) and value and not (
                isinstance(value, dict) and all(row in ([], {}, "", None) for row in value.values())):
            config[target] = value
    tips = state.get("tipSettings")
    if isinstance(tips, dict) and tips and not ("tips" in tips and not tips["tips"]):
        config["tips"] = tips
    archetypes = {kind: state[key] for kind, key in (("character", "characterArchetypes"),
                  ("location", "locationArchetypes"), ("region", "regionArchetypes")) if state.get(key)}
    if archetypes:
        config["archetypes"] = archetypes


def _renamed(section, table: dict) -> dict:
    """Copia os números (e booleanos) de uma seção, com o nome nativo."""
    out = {}
    for target, names in table.items():
        value = _first(section, target, *names) if isinstance(section, dict) else None
        if isinstance(value, bool) or type(value) in (int, float):
            out[target] = value
    return out


def _map(config, cards, starts, regions, points, state) -> None:
    """Coordenadas em km na ficha de cada local, rotas entre vizinhos e o ponto de partida."""
    settings = state.get("locationSettings") if isinstance(state.get("locationSettings"), dict) else {}
    size = _n(settings, "regionSize", "regionSizeKm") or 0
    by_id = {card["sheet"]["voyage_id"]: card for card in cards if card["type"] == "location"}
    spots: dict[str, tuple[float, float]] = {}
    for ident, point in points.items():
        cell = regions.get(point["region"]) or {}
        cx, cy = _n(cell, "x", "cellX") or 0, _n(cell, "y", "cellY") or 0
        # x,y do local são km dentro da região; a célula da região desloca o conjunto.
        spots[ident] = (cx * size + point["x"], cy * size + point["y"])
        by_id[ident]["sheet"]["coordinates"] = {"x": round(spots[ident][0], 3), "y": round(spots[ident][1], 3)}

    def distance(a, b):
        return ((spots[a][0] - spots[b][0]) ** 2 + (spots[a][1] - spots[b][1]) ** 2) ** 0.5

    pairs: list[tuple[str, str]] = []

    def link(a, b):
        if a != b and (a, b) not in pairs and (b, a) not in pairs:
            pairs.append((a, b))

    groups: dict[str, list[str]] = {}
    for ident in spots:
        groups.setdefault(points[ident]["region"], []).append(ident)
    for members in groups.values():
        for ident in members:
            for other in sorted((m for m in members if m != ident), key=lambda m: distance(ident, m))[:2]:
                link(ident, other)
    # Uma estrada entre cada região e a mais próxima, para o mapa não ficar em ilhas.
    keys = list(groups)
    for index, key in enumerate(keys[1:], start=1):
        options = [(a, b) for a in groups[key] for prev in keys[:index] for b in groups[prev]]
        # Estrada entre regiões passa por locais conhecidos sempre que houver.
        seen = [pair for pair in options if not any(by_id[i]["sheet"].get("hidden") for i in pair)]
        link(*min(seen or options, key=lambda pair: distance(*pair)))
    links = []
    for a, b in pairs:
        row = {"from": by_id[a]["title"], "to": by_id[b]["title"], "from_id": a, "to_id": b}
        if by_id[a]["sheet"].get("hidden") or by_id[b]["sheet"].get("hidden"):
            row["hidden"] = True
        links.append(row)
    start = next((config.get("start_setups", {}).get(s["id"][:80], {}).get("location_id") for s in starts
                  if config.get("start_setups", {}).get(s["id"][:80], {}).get("location_id")), None)
    if start is None and links:
        start = next((ident for ident in by_id if ident in spots and not by_id[ident]["sheet"].get("hidden")), None)
    if links or start:
        plan = {"links": links[:200]}
        if start:
            plan["start"], plan["start_id"] = by_id[start]["title"], start
        config["map"] = plan
