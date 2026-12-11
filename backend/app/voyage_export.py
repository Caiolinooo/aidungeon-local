"""Exporta um cenário para o formato de mundo V38.

Mundo importado: o documento guardado (`scenario_sources`) é a base. A
importação é refeita sobre ele para saber como o cenário nasceu; só o que o
autor mudou depois é escrito por cima, registro a registro pelo id. Registro
intocado volta idêntico, campo editado é atualizado, registro apagado sai e
registro novo entra com id novo. O que a importação não lê nunca é tocado.

Mundo nativo: a base é um documento vazio e todo registro é "novo", então sai
um documento completo pelo mesmo caminho.

O que o formato nativo tem e o V38 não vai num bloco de extensão
(`initialGameState.aidungeonLocal`, ver voyage_extension.py), para voltar
inteiro ao importar aqui. Com `extension=False` o bloco não é escrito e o
relatório diz o que ficou de fora.

A versão escrita é a do contrato conferido (voyage_version.CURRENT). Documento
de origem mais antigo: sem edição nenhuma sai como veio; com edição, as listas
antigas viram entidades e o arquivo passa a declarar a versão atual.
"""
from __future__ import annotations

import copy
import json

from app import voyage_creator, voyage_extension, voyage_file, voyage_version
from app.sim import world_ids
from app.sim.state import fold

# O que a tela diz que vai no arquivo.
EXPORTED = (
    "Título, descrição, tags e pano de fundo",
    "Personagens, locais (com áreas e posição), lore e perícias",
    "Inícios (com local, itens, missões e modo)",
    "Missões e objetivos, gatilhos, itens, traços, habilidades e recursos",
    "Facções (com segredo), modos de jogo, personagens prontos, regiões, reinos e tipos de NPC",
    "Arcos, eventos, vozes, encontros e as regras: desfechos, vínculos, progressão, morte e finais",
    "Orientação de IA por tarefa, troca de nomes e material de autoria",
    "Seções próprias deste jogo (lojas, clima, sobrevivência, rotas, mods, LoRAs, flags…), num bloco à parte",
)
# Limites de etiqueta do contrato (CreateWorld.tags).
_MAX_TAGS, _TAG_CHARS = 10, 25
_OPS = {"eq": "equals", "ne": "notEquals", "lt": "lessThan", "lte": "lessThanOrEqual",
        "gt": "greaterThan", "gte": "greaterThanOrEqual"}
_TRAIT_FLAG = "traço:"
_KIND_OF_CARD = {"character": "NPC", "location": "Location", "other": "WorldLore", "skill": "Skill"}
_SECTION_KIND = {
    "items": "ItemDefinition", "premade_characters": "PremadeCharacter", "powers": "Ability",
    "regions": "Region", "realms": "Realm", "npc_types": "NPCType", "trait_categories": "TraitCategory",
    "traits": "Trait", "game_modes": "GameMode", "factions": "Faction", "resources": "Resource",
    "arcs": "Arc", "events": "NarrativeEvent", "voices": "WorldVoice", "quests": "Quest",
    "triggers": "TriggerDefinition",
}
_AI_SOURCE = {"story": "generateStory", "action_info": "generateActionInfo", "npc_intents": "generateNPCIntents",
              "npc_updates": "generateNPCUpdates", "new_npc": "generateNewNPC", "dialogue": "generateDialogue",
              "summary": "summarization", "location": "generateLocationDetails", "encounter": "generateEncounters",
              "item": "generateItemGenerationAndUsage"}


def _canon(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _sheet(card: dict) -> dict:
    return world_ids._sheet(card)


def _locate(document: dict) -> tuple[dict, dict]:
    """(nó com title/description/tags, initialGameState) dentro do documento."""
    node = document
    if isinstance(node.get("data"), dict) and "world" in node["data"]:
        node = node["data"]
    if isinstance(node.get("world"), dict):
        holder = node["world"]
    elif "initialGameState" in node:
        holder = node
    else:
        return {}, node  # o arquivo é o próprio initialGameState
    return holder, holder["initialGameState"]


def _put(component: dict, names: tuple, value) -> None:
    """Escreve no nome de campo que o documento já usa; sem nenhum, no primeiro."""
    key = next((name for name in names if name in component), names[0])
    if value is None:
        component.pop(key, None)
    else:
        component[key] = value


class _Export:
    def __init__(self, scenario: dict, document: dict, base):
        self.scenario = scenario
        self.config = scenario.get("world_config") or {}
        self.cards = [card for card in scenario.get("story_cards") or [] if isinstance(card, dict)]
        self.document = document
        self.holder, self.state = _locate(document)
        self.entities = self.state.setdefault("entities", {})
        self.base_scenario, self.base_config = base
        self.report = {"changed": [], "added": [], "removed": [], "sections": [], "not_exported": [], "notes": []}
        self.taken = set(self.entities)
        self.uses_entity_id = any(isinstance(e, dict) and "id" in e for e in self.entities.values()) or not self.entities
        orders = [e["components"]["Order"].get("order") for e in self.entities.values()
                  if isinstance(e, dict) and isinstance(e.get("components", {}).get("Order"), dict)]
        orders = [o for o in orders if type(o) in (int, float)]
        self.next_order = (max(orders) + 1) if orders else (0 if not self.entities else None)
        # Nome -> id, para referências que o autor escreveu só pelo nome.
        self.card_ids = {(card.get("type"), fold(card.get("title") or "")): world_ids.card_id(card) for card in self.cards}
        self.row_ids = {section: {fold(str(row.get("name") or row.get("title") or "")): row.get("voyage_id")
                                  for row in self._rows(self.config, section)}
                        for section in _SECTION_KIND}
        self.quest_source = {row.get("id"): row.get("voyage_id") for row in self._rows(self.config, "quests")}
        self.mode_source = {row.get("id"): row.get("voyage_id") for row in self._rows(self.config, "game_modes")}
        self.faction_source = {row.get("id"): row.get("voyage_id") for row in self._rows(self.config, "factions")}
        self.event_source = {row.get("id"): row.get("voyage_id") for row in self._rows(self.config, "events")}
        self.arc_source = {row.get("id"): row.get("voyage_id") for row in self._rows(self.config, "arcs")}
        self.attributes = self._attribute_labels()

    # --- utilidades ---------------------------------------------------------

    @staticmethod
    def _rows(config: dict, section: str) -> list[dict]:
        rows = config.get(section) if isinstance(config, dict) else None
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def _attribute_labels(self) -> dict:
        """Chave nativa (str…) -> como o documento chama o atributo."""
        lookup, _names = voyage_creator._attributes(self.state.get("attributeSettings"), [])
        out = {}
        rows = self.state.get("attributeSettings")
        rows = rows if isinstance(rows, list) else (rows or {}).get("attributes") if isinstance(rows, dict) else []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            label = voyage_creator._s(row, "id", "key") or voyage_creator._s(row, "name")
            key = lookup.get(label)
            if key:
                out.setdefault(key, label)
        return out

    def _component(self, entity_id: str, kind: str) -> dict | None:
        entity = self.entities.get(entity_id)
        row = entity.get("components", {}).get(kind) if isinstance(entity, dict) else None
        return row if isinstance(row, dict) else None

    def _new_entity(self, kind: str, wanted: str | None = None) -> tuple[str, dict]:
        ident = wanted if wanted and wanted not in self.entities else world_ids.new_id(self.taken)
        self.taken.add(ident)
        component: dict = {}
        entity = {"components": {kind: component}}
        if self.uses_entity_id:
            entity = {"id": ident, **entity}
        if self.next_order is not None:
            entity["components"]["Order"] = {"order": self.next_order}
            self.next_order += 1
        self.entities[ident] = entity
        self.report["added"].append({"id": ident, "kind": kind})
        return ident, component

    def _remove(self, entity_id: str, kind: str) -> None:
        if self.entities.pop(entity_id, None) is not None:
            self.report["removed"].append({"id": entity_id, "kind": kind})

    def _id_of(self, kind: str, ident, name) -> str:
        """Id do registro citado: o id guardado se ainda existe; senão, pelo nome."""
        if kind in ("character", "location"):
            known = {world_ids.card_id(card) for card in self.cards if card.get("type") == kind}
            if isinstance(ident, str) and ident in known:
                return ident
            return self.card_ids.get((kind, fold(str(name or "")))) or ""
        known = {row.get("voyage_id") for row in self._rows(self.config, kind)}
        if isinstance(ident, str) and ident in known:
            return ident
        return self.row_ids.get(kind, {}).get(fold(str(name or ""))) or ""

    def _items(self, rows) -> list[dict]:
        out = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            ident = self._id_of("items", row.get("id"), row.get("name"))
            entry = {"item": ident} if ident else {"name": row.get("name")}
            entry["quantity"] = row.get("qty") if type(row.get("qty")) is int else 1
            out.append(entry)
        return out

    def _modifiers(self, table, label, resolve=lambda key: key) -> list[dict]:
        return [{label: resolve(key), "modifier": value} for key, value in (table or {}).items()]

    # --- registros ----------------------------------------------------------

    def run(self) -> None:
        self._meta()
        self._cards()
        self._starts()
        for section, kind in _SECTION_KIND.items():
            self._section(section, kind)
        self._default_mode()
        self._settings()

    def touched(self) -> bool:
        return any(self.report[key] for key in ("changed", "added", "removed", "sections"))

    def _rename(self, component: dict, new: str, old) -> None:
        """Troca o nome no id que já existe. NPC com `properName` igual ao nome acompanha."""
        if "name" not in component and "properName" in component:
            component["properName"] = new
            return
        before = component.get("name")
        component["name"] = new
        proper = component.get("properName")
        if isinstance(proper, str) and proper:
            if proper in (before, old):
                component["properName"] = new
            else:
                self.report["notes"].append(f"'{new}': properName continua '{proper}' (era diferente do nome).")

    def _meta(self) -> None:
        base, now = self.base_scenario, self.scenario
        if (now.get("title") or "") != (base.get("title") or ""):
            self.holder["title"] = now.get("title") or ""
            self.report["sections"].append("title")
        if (now.get("description") or "") != (base.get("description") or ""):
            self.holder["description"] = now.get("description") or ""
            self.report["sections"].append("description")
        tags = [tag for tag in now.get("tags") or [] if tag != "Voyage"]
        if tags != [tag for tag in base.get("tags") or [] if tag != "Voyage"]:
            fitted = [str(tag)[:_TAG_CHARS] for tag in tags][:_MAX_TAGS]
            if fitted != tags:
                self.report["notes"].append(
                    f"Etiquetas: o formato aceita {_MAX_TAGS}, de até {_TAG_CHARS} caracteres; o resto foi cortado.")
            self.holder["tags"] = fitted
            self.report["sections"].append("tags")
        if (now.get("plot_essentials") or "") != (base.get("plot_essentials") or ""):
            story = self.state.setdefault("storySettings", {})
            story["worldBackground"] = now.get("plot_essentials") or ""
            self.report["sections"].append("storySettings.worldBackground")

    def _diff(self, base_rows: dict, rows: dict, kind_of, write) -> None:
        for ident, base in base_rows.items():
            if ident not in rows:
                self._remove(ident, kind_of(base))
        for ident, row in rows.items():
            base = base_rows.get(ident)
            kind = kind_of(row)
            if base is not None and _canon(base) == _canon(row):
                continue
            component = self._component(ident, kind) if base is not None else None
            if component is None:
                ident, component = self._new_entity(kind, ident)
                base = {}
            else:
                self.report["changed"].append({"id": ident, "kind": kind})
            write(ident, component, row, base)

    def _cards(self) -> None:
        def keyed(cards):
            out = {}
            for card in cards:
                if isinstance(card, dict) and card.get("type") in _KIND_OF_CARD:
                    out[world_ids.card_id(card) or world_ids.new_id(self.taken)] = card
            return out
        self._diff(keyed(self.base_scenario.get("story_cards") or []), keyed(self.cards),
                   lambda card: _KIND_OF_CARD[card["type"]], self._write_card)

    def _write_card(self, ident, component, card, base) -> None:
        sheet, old = _sheet(card), _sheet(base)
        if card.get("title") != base.get("title"):
            self._rename(component, card.get("title") or "", base.get("title"))
        if (card.get("entry") or "") != (base.get("entry") or ""):
            names = ("text", "content", "description") if card["type"] == "other" and "description" not in component \
                else ("description",)
            _put(component, names, card.get("entry") or "")
        if card["type"] == "character":
            for field, names in (("personality", ("personality",)), ("notes", ("hiddenInfo", "secret", "hidden"))):
                if (sheet.get(field) or "") != (old.get(field) or ""):
                    _put(component, names, sheet.get(field) or "")
            for field, kind, names in (("location", "location", ("currentLocation", "location", "locationId")),
                                       ("faction", "factions", ("faction", "factionId")),
                                       ("npc_type", "npc_types", ("type", "npcType", "npcTypeId"))):
                if sheet.get(field) != old.get(field) or sheet.get(field + "_id") != old.get(field + "_id"):
                    _put(component, names, self._id_of(kind, sheet.get(field + "_id"), sheet.get(field)) or None)
            if sheet.get("area_id") != old.get("area_id"):
                _put(component, ("currentArea", "area", "areaId"), sheet.get("area_id") or None)
            if sheet.get("voice_id") != old.get("voice_id"):
                _put(component, ("worldVoiceId", "voiceId"), sheet.get("voice_id") or None)
        elif card["type"] == "location":
            self._write_location(ident, component, sheet, old)

    def _write_location(self, ident, component, sheet, old) -> None:
        if sheet.get("region") != old.get("region") or sheet.get("region_id") != old.get("region_id"):
            _put(component, ("region", "regionId", "parentRegion"),
                 self._id_of("regions", sheet.get("region_id"), sheet.get("region")) or None)
        if _canon(sheet.get("coordinates")) != _canon(old.get("coordinates")):
            point = sheet.get("coordinates") if isinstance(sheet.get("coordinates"), dict) else {}
            x, y = point.get("x"), point.get("y")
            if type(x) in (int, float) and type(y) in (int, float):
                # A ficha guarda km absolutos; o documento, km dentro da região.
                region = self._component(self._id_of("regions", sheet.get("region_id"), sheet.get("region")), "Region") or {}
                settings = self.state.get("locationSettings") if isinstance(self.state.get("locationSettings"), dict) else {}
                size = voyage_creator._n(settings, "regionSize", "regionSizeKm") or 0
                cx = voyage_creator._n(region, "x", "cellX") or 0
                cy = voyage_creator._n(region, "y", "cellY") or 0
                component["x"], component["y"] = round(x - cx * size, 3), round(y - cy * size, 3)
        if bool(sheet.get("hidden")) != bool(old.get("hidden")):
            if "initialKnown" in component:
                component["initialKnown"] = not sheet.get("hidden")
            else:
                _put(component, ("hidden", "isHidden"), bool(sheet.get("hidden")))
        areas = [a for a in sheet.get("areas") or [] if isinstance(a, dict)]
        before = {a.get("voyage_id"): a for a in old.get("areas") or [] if isinstance(a, dict) and a.get("voyage_id")}
        if _canon(areas) == _canon(list(old.get("areas") or [])):
            return
        holder = component.get("areas")
        kept: list[str] = []
        for area in areas:
            area_id = area.get("voyage_id")
            target = self._component(area_id, "Area") if area_id in before else None
            if target is None:
                area_id, target = self._new_entity("Area", area_id if isinstance(area_id, str) else None)
                target.update({"name": area.get("name") or "", "description": area.get("description") or "",
                               "paths": []})
            elif _canon(area) != _canon(before[area_id]):
                target["name"], target["description"] = area.get("name") or "", area.get("description") or ""
                self.report["changed"].append({"id": area_id, "kind": "Area"})
            kept.append(area_id)
        for area_id in before:
            if area_id not in kept:
                self._remove(area_id, "Area")
        if isinstance(holder, list):
            component["areas"] = kept
        else:
            component["areas"] = {area_id: True for area_id in kept}

    def _starts(self) -> None:
        def keyed(scenario, config):
            setups = config.get("start_setups") if isinstance(config.get("start_setups"), dict) else {}
            return {start["id"]: {**start, "setup": setups.get(start["id"]) or {}}
                    for start in scenario.get("story_starts") or [] if isinstance(start, dict) and start.get("id")}
        self._diff(keyed(self.base_scenario, self.base_config), keyed(self.scenario, self.config),
                   lambda _row: "StoryStart", self._write_start)

    def _write_start(self, ident, component, start, base) -> None:
        if start.get("title") != base.get("title"):
            _put(component, ("name", "properName"), start.get("title") or "")
        if start.get("text") != base.get("text"):
            if "storyStart" not in component and "authoredOpening" in component:
                component["authoredOpening"] = start.get("text") or ""
            else:
                component["storyStart"] = start.get("text") or ""
        setup, old = start.get("setup") or {}, (base.get("setup") or {})
        if setup.get("location") != old.get("location") or setup.get("location_id") != old.get("location_id"):
            _put(component, ("location", "startingLocation", "startLocation", "locationId"),
                 self._id_of("location", setup.get("location_id"), setup.get("location")) or None)
        if _canon(setup.get("items")) != _canon(old.get("items")):
            _put(component, ("startingItems", "items", "partyItems"), self._items(setup.get("items")))
        if _canon(setup.get("quests")) != _canon(old.get("quests")):
            _put(component, ("startingQuests", "quests"),
                 [self.quest_source.get(q) or q for q in setup.get("quests") or []])
        if setup.get("mode") != old.get("mode"):
            _put(component, ("gameMode", "mode", "gameModeId"), self.mode_source.get(setup.get("mode")) or None)

    def _section(self, section: str, kind: str) -> None:
        def keyed(config):
            return {row["voyage_id"]: row for row in self._rows(config, section) if isinstance(row.get("voyage_id"), str)}
        base_rows = keyed(self.base_config)
        if kind == "TriggerDefinition":
            def kind_of(row):
                return "QuestTrigger" if self._component(row.get("voyage_id"), "QuestTrigger") else kind
        else:
            def kind_of(_row):
                return kind
        self._diff(base_rows, keyed(self.config), kind_of, getattr(self, "_write_" + section))

    def _plain(self, component, row, base, fields) -> None:
        """Campos que só mudam de nome: [(campo nativo, nomes no documento)]."""
        for field, names in fields:
            if _canon(row.get(field)) != _canon(base.get(field)):
                _put(component, names, row.get(field))

    def _write_items(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)), ("value", ("value",)),
                                           ("slot", ("slot",)), ("category", ("category",)), ("tier", ("tier",)),
                                           ("damage_type", ("damageType",))))

    def _write_premade_characters(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name", "properName")), ("description", ("description",)),
                                           ("backstory", ("backstory", "background", "history")),
                                           ("voice_id", ("worldVoiceId", "voiceId"))))
        if _canon(row.get("traits")) != _canon(base.get("traits")) or _canon(row.get("trait_ids")) != _canon(base.get("trait_ids")):
            ids = row.get("trait_ids") if isinstance(row.get("trait_ids"), list) else []
            names = row.get("traits") if isinstance(row.get("traits"), list) else []
            component["traits"] = [self._id_of("traits", ids[i] if i < len(ids) else None, name) or name
                                   for i, name in enumerate(names)]
        if _canon(row.get("attributes")) != _canon(base.get("attributes")):
            table = {self.attributes.get(key, key): value for key, value in (row.get("attributes") or {}).items()}
            if isinstance(component.get("attributes"), list):
                component["attributes"] = [{"attribute": key, "value": value} for key, value in table.items()]
            else:
                component["attributes"] = table
        if _canon(row.get("items")) != _canon(base.get("items")):
            _put(component, ("items", "startingItems", "inventory"), self._items(row.get("items")))

    def _write_powers(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("cooldown", ("cooldown", "cooldownTurns")),
                                           ("bonus", ("bonus", "rollBonus", "modifier")),
                                           ("min_level", ("minLevel", "requiredLevel")),
                                           ("damage_type", ("damageType",))))

    def _write_regions(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("known", ("initialKnown",))))
        if _canon(row.get("cell")) != _canon(base.get("cell")) and isinstance(row.get("cell"), dict):
            component["x"], component["y"] = row["cell"].get("x"), row["cell"].get("y")
        if row.get("realm") != base.get("realm"):
            _put(component, ("realm", "realmId"), self._id_of("realms", None, row.get("realm")) or None)
        if _canon(row.get("npc_level")) != _canon(base.get("npc_level")) and isinstance(row.get("npc_level"), list):
            _put(component, ("minLevel", "npcMinLevel"), row["npc_level"][0])
            _put(component, ("maxLevel", "npcMaxLevel"), row["npc_level"][-1])

    def _write_realms(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("known", ("initialKnown", "known"))))

    def _write_npc_types(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("hp_mult", ("healthScale", "hpMultiplier", "healthMultiplier"))))
        keys = ("resistances", "vulnerabilities", "immunities")
        if any(_canon(row.get(key)) != _canon(base.get(key)) for key in keys):
            # Registro novo sai com as três listas do contrato; a tabela de respostas só
            # continua onde o documento de origem já a usa.
            if not any(n in component for n in ("damageResponses", "damageTypeResponses", "damageResponse")):
                for key in keys:
                    _put(component, (key, "weaknesses") if key == "vulnerabilities" else (key,), row.get(key) or [])
            else:
                words = {"resistances": "resistant", "vulnerabilities": "vulnerable", "immunities": "immune"}
                table = {damage: words[key] for key in keys for damage in row.get(key) or []}
                name = next((n for n in ("damageResponses", "damageTypeResponses", "damageResponse") if n in component),
                            "damageResponses")
                if isinstance(component.get(name), list):
                    component[name] = [{"damageType": damage, "response": response} for damage, response in table.items()]
                else:
                    component[name] = table

    def _write_trait_categories(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("start", ("startingPicks", "picksAtStart", "initialPicks", "start"))))

    def _write_traits(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("narrative", ("traitNarrativeEffects", "narrative")),
                                           ("min_level", ("minLevel", "requiredLevel"))))
        if row.get("category") != base.get("category") or row.get("category_id") != base.get("category_id"):
            ident = self._id_of("trait_categories", row.get("category_id"), row.get("category"))
            _put(component, ("category", "categoryId"), ident or row.get("category"))
        for field, label, resolve in (
                ("attributes", "attribute", lambda key: self.attributes.get(key, key)),
                ("skills", "skill", lambda key: key),
                ("resources", "resource", lambda key: self._id_of("resources", None, key) or key)):
            if _canon(row.get(field)) != _canon(base.get(field)):
                component[field] = self._modifiers(row.get(field), label, resolve)
        if _canon(row.get("items")) != _canon(base.get("items")):
            _put(component, ("startingItems", "items"), self._items(row.get("items")))
        if _canon(row.get("powers")) != _canon(base.get("powers")) or _canon(row.get("power_ids")) != _canon(base.get("power_ids")):
            ids = row.get("power_ids") if isinstance(row.get("power_ids"), list) else []
            names = row.get("powers") if isinstance(row.get("powers"), list) else []
            _put(component, ("abilities", "powers"),
                 [self._id_of("powers", ids[i] if i < len(ids) else None, name) or name for i, name in enumerate(names)])
        if _canon(row.get("excludes")) != _canon(base.get("excludes")):
            _put(component, ("excludedBy", "excludes"),
                 [self._id_of("traits", None, name) or name for name in row.get("excludes") or []])

    def _write_game_modes(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name", "properName")), ("description", ("description",)),
                                           ("instructions", ("instructions",)),
                                           ("npc_instructions", ("npcIntentInstructions", "npcInstructions")),
                                           ("ask_narrator_prompt", ("askTheNarratorPrompt", "askNarratorPrompt")),
                                           ("difficulty", ("difficulty",))))

    def _default_mode(self) -> None:
        now, before = self.config.get("default_mode"), self.base_config.get("default_mode")
        if now == before:
            return
        chosen = self.mode_source.get(now)
        for ident, entity in self.entities.items():
            mode = entity.get("components", {}).get("GameMode") if isinstance(entity, dict) else None
            if isinstance(mode, dict) and (ident == chosen or mode.get("isDefault") or mode.get("default")):
                _put(mode, ("isDefault", "default"), ident == chosen)

    def _write_factions(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name", "properName")), ("secret", ("hiddenInfo", "secret"))))
        if (row.get("description") or "") != (base.get("description") or ""):
            names = ("basicInfo", "description") if "basicInfo" in component and not component.get("description") \
                else ("description",)
            _put(component, names, row.get("description") or "")
        if _canon(row.get("members")) != _canon(base.get("members")) or _canon(row.get("member_ids")) != _canon(base.get("member_ids")):
            ids = row.get("member_ids") if isinstance(row.get("member_ids"), list) else []
            names = row.get("members") if isinstance(row.get("members"), list) else []
            component["members"] = [ident for ident in (
                self._id_of("character", ids[i] if i < len(ids) else None, name) for i, name in enumerate(names)) if ident]

    def _write_resources(self, _ident, component, row, base) -> None:
        # O recurso é guardado como veio: os campos voltam com o mesmo nome.
        for key, value in row.items():
            if key != "voyage_id" and _canon(value) != _canon(base.get(key)):
                component[key] = value
        for key in base:
            if key not in row and key != "voyage_id":
                component.pop(key, None)

    def _write_arcs(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("title", ("name", "title")), ("theme", ("theme", "description")),
                                           ("premise", ("premise", "setup")),
                                           ("conclusion", ("conclusion", "resolution", "ending")),
                                           ("secrets", ("secrets", "reveals", "revelations")),
                                           ("min_quests", ("minQuests", "minimumQuests"))))

    def _write_events(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("title", ("name", "title")),
                                           ("beats", ("beats", "instructions", "description", "prompt")),
                                           ("target_turns", ("targetTurns", "duration", "turns"))))

    def _write_voices(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("label", "name")), ("voice", ("voiceTag", "voice", "voiceId")),
                                           ("speed", ("speed",))))

    def _write_quests(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("title", ("name", "title")), ("description", ("description",)),
                                           ("status", ("status",)), ("xp", ("xp",))))
        if row.get("arc_id") != base.get("arc_id"):
            _put(component, ("arc", "arcId"), self.arc_source.get(row.get("arc_id")) or None)
        stages = [s for s in row.get("stages") or [] if isinstance(s, dict)]
        before = {s.get("id"): s for s in base.get("stages") or [] if isinstance(s, dict)}
        if _canon(stages) == _canon(list(base.get("stages") or [])):
            return
        kept = []
        for stage in stages:
            stage_id = stage.get("id")
            target = self._component(stage_id, "Objective") if stage_id in before else None
            if target is None:
                stage_id, target = self._new_entity("Objective", stage_id if isinstance(stage_id, str) else None)
                target["name"] = stage.get("title") or ""
                if stage.get("done"):
                    target["completed"] = True
            elif _canon(stage) != _canon(before[stage_id]):
                if stage.get("title") != before[stage_id].get("title"):
                    _put(target, ("name", "description"), stage.get("title") or "")
                if bool(stage.get("done")) != bool(before[stage_id].get("done")):
                    target["completed"] = bool(stage.get("done"))
                self.report["changed"].append({"id": stage_id, "kind": "Objective"})
            kept.append(stage_id)
        for stage_id in before:
            if stage_id not in kept:
                self._remove(stage_id, "Objective")
        component["objectives"] = kept

    # --- gatilhos -----------------------------------------------------------

    def _write_triggers(self, ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name", "title")),))
        if bool(row.get("recurring")) != bool(base.get("recurring")):
            component["recurring"] = bool(row.get("recurring"))
        label = row.get("name") or ident
        if _canon(row.get("when")) != _canon(base.get("when")):
            source = component.get("conditions") if isinstance(component.get("conditions"), list) else []
            old = base.get("when") or []
            out = []
            for index, clause in enumerate(row.get("when") or []):
                if index < len(old) and index < len(source) and _canon(clause) == _canon(old[index]):
                    out.append(source[index])
                    continue
                made = self._condition(clause)
                if made is None:
                    self.report["notes"].append(f"Gatilho '{label}': condição {clause.get('fact')} não tem forma no V38.")
                else:
                    out.append(made)
            component["conditions"] = out
        if _canon(row.get("apply")) != _canon(base.get("apply")):
            source = component.get("effects") if isinstance(component.get("effects"), list) else []
            refs = self._refs()
            mapped = [voyage_creator._effect(effect, refs) for effect in source]
            kept_index = [i for i, effect in enumerate(mapped) if effect][:8]
            old = base.get("apply") or []
            out = []
            for index, effect in enumerate(row.get("apply") or []):
                if index < len(old) and index < len(kept_index) and _canon(effect) == _canon(old[index]):
                    out.append(source[kept_index[index]])
                    continue
                made = self._effect(effect)
                if made is None:
                    self.report["notes"].append(
                        f"Gatilho '{label}': efeito {effect.get('type') or 'quest'} não tem forma no V38.")
                else:
                    out.append(made)
            # O que a importação não leu neste gatilho continua no documento.
            out += [effect for i, effect in enumerate(source) if i not in kept_index]
            component["effects"] = out

    def _refs(self):
        """As mesmas tabelas de referência da importação, sobre o documento guardado."""
        refs = voyage_creator._Refs()
        for ident, entity in self.entities.items():
            components = entity.get("components", {}) if isinstance(entity, dict) else {}
            if "Archived" in components:
                continue
            name = next((voyage_creator._s(c, "name", "properName", "title") for c in components.values()
                         if isinstance(c, dict) and voyage_creator._s(c, "name", "properName", "title")), "")
            for kind, table in (("ItemDefinition", refs.items), ("Location", refs.locations), ("NPC", refs.npcs),
                                ("Trait", refs.traits)):
                if kind in components and name:
                    table[ident] = name
            if "Quest" in components:
                refs.quests[ident] = voyage_creator._quest_id(ident)
            if "Resource" in components and name:
                refs.resources[ident] = voyage_creator._HEALTH if components["Resource"].get("isHealth") else name
        refs.factions = {source: native for native, source in self.faction_source.items() if source}
        refs.events = {source: native for native, source in self.event_source.items() if source}
        return refs

    def _resource(self, name: str) -> str:
        if name == "hp":
            return next((ident for ident, e in self.entities.items() if isinstance(e, dict)
                         and (e.get("components", {}).get("Resource") or {}).get("isHealth")), "health")
        return self._id_of("resources", None, name) or name

    def _condition(self, clause: dict) -> dict | None:
        fact, op = clause.get("fact"), _OPS.get(clause.get("op") or "")
        value = clause.get("value")
        if fact == "semantic":
            return {"type": clause.get("source") or "story", "query": clause.get("query") or ""}
        if fact == "turn":
            return {"type": "game-tick", "operator": op or "greaterThanOrEqual", "value": value}
        if fact == "level":
            return {"type": "player-level", "operator": op or "greaterThanOrEqual", "value": value}
        if fact in ("hp", "resource"):
            return {"type": "player-resource", "resource": self._resource("hp" if fact == "hp" else clause.get("name") or ""),
                    "operator": op or ("lessThanOrEqual" if fact == "hp" else "greaterThanOrEqual"), "value": value}
        if fact == "flag":
            name = clause.get("name") or ""
            if name.startswith(_TRAIT_FLAG):
                trait = name[len(_TRAIT_FLAG):]
                return {"type": "player-traits", "operator": "notContains" if value is False else "contains",
                        "value": self._id_of("traits", None, trait) or trait}
            value = True if "value" not in clause else value
            kind = "read-boolean" if isinstance(value, bool) else "read-string" if isinstance(value, str) else "read-number"
            return {"type": kind, "key": name, "operator": op or "equals", "value": value}
        if fact == "item":
            ident = self._id_of("items", clause.get("item_id"), clause.get("name"))
            return {"type": "player-item", "item": ident or clause.get("name"), "operator": op or "greaterThanOrEqual",
                    "quantity": clause.get("qty", 1)}
        if fact == "location":
            ident = self._id_of("location", clause.get("location_id"), clause.get("title") or clause.get("label"))
            return {"type": "party-location", "location": ident, "operator": "equals"} if ident else None
        if fact == "quest":
            quest = self.quest_source.get(clause.get("quest_id"))
            return {"type": "quest-status", "quest": quest, "operator": op or "equals", "value": value} if quest else None
        if fact == "party":
            ident = self._id_of("character", clause.get("card_id"), clause.get("name"))
            return {"type": "party-member", "npc": ident,
                    "operator": "notContains" if value is False else "contains"} if ident else None
        if fact == "relation" and clause.get("card_id") and clause.get("stat") in (None, "relationship"):
            ident = self._id_of("character", clause.get("card_id"), None)
            return {"type": "npc-relationship", "npc": ident, "operator": op or "greaterThanOrEqual",
                    "value": value} if ident else None
        if fact == "faction":
            faction = self.faction_source.get(clause.get("faction_id"))
            return {"type": "faction-reputation", "faction": faction, "operator": op or "greaterThanOrEqual",
                    "value": value} if faction else None
        if fact == "ended":
            return {"type": "game-ended", **({"value": value} if value else {})}
        return None

    def _effect(self, effect: dict) -> dict | None:
        kind = effect.get("type") or "quest"
        if kind == "story":
            return {"type": "story", "instruction": effect.get("text") or ""}
        if kind == "item":
            qty = effect.get("qty") if type(effect.get("qty")) is int else 1
            ident = self._id_of("items", effect.get("item_id"), effect.get("name"))
            return {"type": "item-add" if qty > 0 else "item-remove", "item": ident or effect.get("name"),
                    "quantity": abs(qty)}
        if kind == "xp":
            return {"type": "player-experience", "operator": "add", "value": effect.get("amount")}
        if kind == "resource":
            delta = effect.get("delta") or 0
            return {"type": "player-resource", "resource": self._resource(effect.get("name") or ""),
                    "operator": "add" if delta >= 0 else "subtract", "value": abs(delta)}
        if kind == "flag":
            name = effect.get("name") or ""
            if name.startswith(_TRAIT_FLAG):
                trait = name[len(_TRAIT_FLAG):]
                return {"type": "player-traits", "operator": "add" if effect.get("value", True) else "remove",
                        "value": self._id_of("traits", None, trait) or trait}
            if effect.get("delta") is not None:
                return {"type": "write-number", "key": name, "operator": "add" if effect["delta"] >= 0 else "subtract",
                        "value": abs(effect["delta"])}
            value = effect.get("value", True)
            kind = "write-boolean" if isinstance(value, bool) else "write-string" if isinstance(value, str) else "write-number"
            return {"type": kind, "key": name, "operator": "set", "value": value}
        if kind == "quest":
            quest = self.quest_source.get(effect.get("quest_id"))
            if not quest:
                return None
            status = effect.get("status")
            if status in ("available", "accepted", "planned"):
                return {"type": {"available": "quest-init", "accepted": "quest-accept", "planned": "quest-plan"}[status],
                        "value": quest}
            if status in ("completed", "failed"):
                return {"type": "quest-complete" if status == "completed" else "quest-fail", "questId": quest}
            if effect.get("stage_id") and effect.get("done"):
                return {"type": "quest-objective-complete", "questId": quest, "objectiveId": effect["stage_id"]}
            if effect.get("progress_delta"):
                return {"type": "quest-progress", "questId": quest}
            return None
        if kind == "end_game":
            out = {"type": {"win": "win-game", "lose": "lose-game"}.get(effect.get("result"), "end-game")}
            return {**out, "instruction": effect["text"]} if effect.get("text") else out
        if kind in ("party_add", "party_remove"):
            ident = self._id_of("character", effect.get("card_id"), effect.get("name"))
            return {"type": kind.replace("_", "-"), "npc": ident} if ident else None
        if kind == "faction":
            faction, delta = self.faction_source.get(effect.get("faction_id")), effect.get("delta") or 0
            return {"type": "faction-reputation", "faction": faction, "operator": "add" if delta >= 0 else "subtract",
                    "value": abs(delta)} if faction else None
        if kind == "event_start":
            event = self.event_source.get(effect.get("event_id"))
            return {"type": "narrative-event-start", "event": event} if event else None
        return None

    # --- seções que não são entidades -----------------------------------------

    def _changed(self, key: str) -> bool:
        return _canon(self.config.get(key)) != _canon(self.base_config.get(key))

    def _settings(self) -> None:
        state, config, base = self.state, self.config, self.base_config
        wrote = self.report["sections"].append
        if self._changed("narrator"):
            state["narratorStyle"] = config.get("narrator") or ""
            wrote("narratorStyle")
        if self._changed("quest_guidance"):
            state.setdefault("storySettings", {})["questGenerationGuidance"] = config.get("quest_guidance") or ""
            wrote("storySettings.questGenerationGuidance")
        if self._changed("death"):
            state["death"] = config.get("death") or {}
            wrote("death")
        if self._changed("character_creation"):
            allowed = (config.get("character_creation") or {}).get("custom_allowed", True)
            if allowed != (base.get("character_creation") or {}).get("custom_allowed", True) or "character_creation" not in base:
                state.setdefault("characterCreationSettings", {})["customizationEnabled"] = allowed
                wrote("characterCreationSettings")
        if self._changed("end_game"):
            ending = state.setdefault("endGame", {})
            for result, names in (("win", ("win", "victory", "winText")), ("lose", ("lose", "defeat", "loseText")),
                                  ("end", ("end", "neutral", "endText"))):
                row = (config.get("end_game") or {}).get(result)
                text = row.get("instructions") if isinstance(row, dict) else row
                key = next((name for name in names if name in ending), names[0])
                if isinstance(ending.get(key), dict):
                    target = next((n for n in ("instructions", "text", "prompt") if n in ending[key]), "instructions")
                    ending[key][target] = text or ""
                elif text or key in ending:
                    ending[key] = text or ""
            wrote("endGame")
        if self._changed("success_levels"):
            self._success_levels()
            wrote("successLevelSettings")
        if self._changed("relationship_stages"):
            source = state.get("relationshipStages")
            rows = source if isinstance(source, list) else (source or {}).get("stages") if isinstance(source, dict) else None
            sample = next((row for row in rows or [] if isinstance(row, dict)), {})
            low = next((name for name in ("min", "minValue", "minScore", "threshold") if name in sample), "min")
            # A validação não guarda o id do estágio: o nome acha a linha de origem.
            known = {fold(voyage_creator._s(row, "name")): row for row in rows or [] if isinstance(row, dict)}
            new = [{**known.get(fold(str(row.get("name") or "")), {}), "name": row.get("name"), low: row.get("min")}
                   for row in config.get("relationship_stages") or [] if isinstance(row, dict)]
            if isinstance(source, dict):
                source["stages" if "stages" in source or "list" not in source else "list"] = new
            else:
                state["relationshipStages"] = new
            wrote("relationshipStages")
        for key, target, table in (
                ("skill_settings", "skillSettings", {
                    "start_xp": ("startXp", "startingXp"), "xp_per_level": ("xpPerLevel",),
                    "max_level": ("maxLevel", "levelCap"), "learn_chance": ("learnChance", "chanceToLearn"),
                    "char_xp_per_level": ("charXpPerLevel", "characterXpPerLevel")}),
                ("level_progression", "progressionSettings", {
                    "first_level_xp": ("firstLevelXp", "baseXp"),
                    "extra_xp_per_level": ("extraXpPerLevel", "xpIncreasePerLevel"),
                    "max_level": ("maxLevel", "levelCap"), "attribute_every": ("attributeEvery", "attributePointsEvery"),
                    "attribute_points": ("attributePoints", "attributePointsPerLevel"),
                    "trait_every": ("traitEvery", "traitPickEvery"), "trait_picks": ("traitPicks", "traitPicksPerLevel"),
                    "quest_xp": ("questXp",), "discovery_xp": ("discoveryXp",), "titles": ("titles",)}),
                ("location_settings", "locationSettings", {
                    "encounter_chance": ("encounterChance",), "speed_kmh": ("speedKmh", "travelSpeed", "travelSpeedKmh"),
                    "encounters_enabled": ("encountersEnabled", "generateEncounters"),
                    "region_size": ("regionSize", "regionSizeKm")})):
            if not self._changed(key):
                continue
            now, before = config.get(key) or {}, base.get(key) or {}
            section = state.get(target) if isinstance(state.get(target), dict) else {}
            for field, names in table.items():
                if field in now and _canon(now.get(field)) != _canon(before.get(field)):
                    _put(section, (*names, field) if field in section else names, now[field])
            if section:
                state[target] = section
                wrote(target)
        if self._changed("item_settings"):
            now, before = config.get("item_settings") or {}, base.get("item_settings") or {}
            section = state.setdefault("itemSettings", {})
            for field, names in (("slots", ("itemSlots",)), ("currency", ("currency", "currencyName")),
                                 ("tiers", ("tiers", "itemTiers")), ("categories", ("categories", "itemCategories"))):
                if _canon(now.get(field)) != _canon(before.get(field)):
                    _put(section, names, now.get(field))
            if _canon(now.get("starting_items")) != _canon(before.get("starting_items")):
                _put(section, ("startingItems", "initialItems"), self._items(now.get("starting_items")))
            wrote("itemSettings")
        if self._changed("encounters"):
            source = state.get("encounterElements")
            plain = isinstance(source, list) and source and all(isinstance(row, str) for row in source)
            rows = []
            for row in self._rows(config, "encounters"):
                if plain and not row.get("description") and not row.get("hostile"):
                    rows.append(row.get("name"))
                    continue
                entry = {"name": row.get("name")}
                if row.get("description"):
                    entry["description"] = row["description"]
                if row.get("hostile"):
                    entry["hostile"] = True
                if row.get("voyage_id") and not str(row["voyage_id"]).startswith("enc"):
                    entry["id"] = row["voyage_id"]
                rows.append(entry)
            if isinstance(source, dict):
                source["elements" if "elements" in source or "list" not in source else "list"] = rows
            else:
                state["encounterElements"] = rows
            wrote("encounterElements")
        if self._changed("replacements"):
            source = state.get("nameFilterSettings") if isinstance(state.get("nameFilterSettings"), dict) else {}
            wrapped = not source or any(isinstance(spec, dict) for spec in source.values())
            table = {}
            for term, options in (config.get("replacements") or {}).items():
                if wrapped:
                    table[term] = {**(source.get(term) if isinstance(source.get(term), dict) else {}), "replacements": options}
                else:
                    table[term] = options
            state["nameFilterSettings"] = table
            wrote("nameFilterSettings")
        if self._changed("attribute_names"):
            self._attribute_names()
            wrote("attributeSettings")
        if self._changed("ai_tasks"):
            self._ai_tasks()
            wrote("aiInstructions")
        for key, target in (("random_names", "randomNames"), ("author_seeds", "authorSeeds"), ("tips", "tipSettings")):
            if self._changed(key):
                if config.get(key) in (None, {}, []):
                    state.pop(target, None)
                else:
                    state[target] = config[key]
                wrote(target)
        if self._changed("archetypes"):
            for kind, target in (("character", "characterArchetypes"), ("location", "locationArchetypes"),
                                 ("region", "regionArchetypes")):
                value = (config.get("archetypes") or {}).get(kind)
                if value:
                    state[target] = value
                else:
                    state.pop(target, None)
            wrote("archetypes")
        # Uma regra só para o que o motor não conhece: volta para onde estava.
        for key, value in (config.get("_unknown") or {}).items() if isinstance(config.get("_unknown"), dict) else []:
            if key not in state:
                state[key] = value
                wrote(key)

    def _success_levels(self) -> None:
        from app.sim import outcomes
        source = self.state.get("successLevelSettings")
        mapped, _notes = voyage_creator.snap_levels(source)
        rows = source if isinstance(source, list) else next(
            (source[name] for name in ("tiers", "levels", "successLevels") if isinstance(source, dict)
             and isinstance(source.get(name), list)), None)
        now, before = self.config.get("success_levels") or {}, self.base_config.get("success_levels") or {}
        if rows is None:
            # Mundo nativo: as oito faixas, com o que o autor trocou.
            ladder = outcomes.ladder({"world": {"success_levels": now}})
            self.state["successLevelSettings"] = {
                "tiers": [{"id": tier, "name": ladder[tier]["name"], "prompt": ladder[tier]["prompt"],
                           "minScore": index, "maxScore": index} for index, tier in enumerate(outcomes.TIERS)],
                "firstSuccessfulTierId": outcomes.FIRST_SUCCESS}
            return
        for tier, row in now.items():
            if _canon(row) == _canon(before.get(tier)):
                continue
            ident = (mapped.get(tier) or {}).get("voyage_id")
            target = next((r for r in rows if isinstance(r, dict) and voyage_creator._s(r, "id", "tierId") == ident), None) \
                if ident else None
            if target is None:
                self.report["notes"].append(f"Faixa de desfecho '{tier}' não existe no documento de origem.")
                continue
            if row.get("name"):
                _put(target, ("name", "label"), row["name"])
            if row.get("prompt"):
                _put(target, ("prompt", "instructions"), row["prompt"])

    def _attribute_names(self) -> None:
        source = self.state.get("attributeSettings")
        rows = source if isinstance(source, list) else (source or {}).get("attributes") if isinstance(source, dict) else None
        names = self.config.get("attribute_names") or {}
        if not isinstance(rows, list):
            self.state["attributeSettings"] = {"attributes": [
                {"id": key, "name": (row.get("name") if isinstance(row, dict) else row),
                 **({"shortName": row["short"]} if isinstance(row, dict) and row.get("short") else {})}
                for key, row in names.items()]}
            return
        lookup, _n = voyage_creator._attributes(source, [])
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = lookup.get(voyage_creator._s(row, "id", "key")) or lookup.get(voyage_creator._s(row, "name"))
            new = names.get(key)
            if isinstance(new, str):
                new = {"name": new}
            if isinstance(new, dict) and new.get("name"):
                row["name"] = new["name"]
                if new.get("short"):
                    _put(row, ("shortName", "abbreviation", "short"), new["short"])

    def _ai_tasks(self) -> None:
        now, before = self.config.get("ai_tasks") or {}, self.base_config.get("ai_tasks") or {}
        section = self.state.setdefault("aiInstructions", {})
        for task, source_name in _AI_SOURCE.items():
            if _canon(now.get(task)) == _canon(before.get(task)):
                continue
            names = [name for name, native in voyage_creator.AI_TASKS.items() if native == task and name in section]
            target = names[0] if names else source_name
            if not now.get(task):
                for name in names:
                    section.pop(name, None)
            elif isinstance(section.get(target), dict):
                # O texto nativo é um só: as subseções do documento viram `custom`.
                section[target] = {"custom": now[task]}
            else:
                section[target] = now[task]
            for name in names[1:]:
                section.pop(name, None)
        images_now = now.get("image") if isinstance(now.get("image"), dict) else {}
        images_before = before.get("image") if isinstance(before.get("image"), dict) else {}
        if _canon(images_now) != _canon(images_before):
            holder = self.state if "imagePromptConfiguration" in self.state or "imagePromptConfiguration" not in section \
                else section
            target = holder.setdefault("imagePromptConfiguration", {})
            for kind in voyage_creator.IMAGE_KINDS:
                if _canon(images_now.get(kind)) != _canon(images_before.get(kind)):
                    if images_now.get(kind):
                        target[kind] = images_now[kind]
                    else:
                        target.pop(kind, None)


def to_v38(scenario: dict, source: dict | None = None, *, extension: bool = True) -> tuple[dict, dict]:
    """(documento V38, relatório) do cenário, sobre o documento de origem se houver."""
    scenario = copy.deepcopy(scenario)
    cards = scenario.get("story_cards") if isinstance(scenario.get("story_cards"), list) else []
    # Registro que nunca passou por um save com id ganha um agora (só nesta cópia).
    world_ids.ensure_card_ids(cards)
    if isinstance(scenario.get("world_config"), dict):
        world_ids.ensure_ids(scenario["world_config"], cards)
    base = voyage_file.baseline(copy.deepcopy(source)) if isinstance(source, dict) else None
    upgraded: dict = {}
    if base is not None:
        document, mode = copy.deepcopy(source), "overlay"
        _holder, state = _locate(document)
        # Mundo antigo: as edições só têm onde entrar no formato de entidades.
        current, upgraded = voyage_version.upgrade(state)
        if upgraded:
            state.clear()
            state.update(current)
    else:
        state = {"entities": {}}
        voyage_version.stamp(state)
        document = {"world": {"title": "", "description": "", "tags": [], "initialGameState": state}}
        base = ({"title": "", "description": "", "tags": [], "story_cards": [], "story_starts": []},
                {"rules": "d20"})
        mode = "native"
    previous = state.pop(voyage_extension.KEY, None)
    # Mundo feito aqui que voltou por um arquivo V38 continua sendo "feito aqui".
    origin = "native" if isinstance(previous, dict) and previous.get("origin") == "native" else mode
    job = _Export(scenario, document, base)
    job.run()
    block = _extension(job, scenario, document, origin, extension)
    if upgraded and not job.touched() and block is None and previous is None:
        # Nada mudou: o arquivo antigo sai como veio, com a versão dele.
        document = copy.deepcopy(source)
    elif upgraded:
        voyage_version.stamp(job.state)
        job.report["notes"].append(
            "O arquivo de origem era de um motor mais antigo: as listas antigas viraram registros e o arquivo "
            f"exportado declara a versão {voyage_version.label(*voyage_version.CURRENT)}.")
    version = voyage_version.read(document)
    if version["status"] == "newer":
        job.report["notes"].append(
            f"O arquivo de origem declara a versão {version['label']}, mais nova que a conferida aqui: "
            "os marcadores de versão saem como vieram.")
    report = {"mode": mode, **job.report, "exported": list(EXPORTED),
              "version": {"heroesVersion": version["major"], "compatibilityRevision": version["revision"],
                          "label": version["label"], "status": version["status"]},
              "extension": voyage_extension.summary(block)}
    if isinstance(source, dict) and mode != "overlay":
        report["notes"].append("O documento de origem não pôde ser relido; saiu um documento novo completo.")
    return document, report


def _extension(job: _Export, scenario: dict, document: dict, origin: str, wanted: bool) -> dict | None:
    """Monta o bloco de seções próprias e o grava no documento (ou diz o que ficou de fora)."""
    config = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    # O que a importação lê do documento sem o bloco: só o resto precisa ir nele.
    trial = voyage_file.baseline(copy.deepcopy(document), extension=False)
    if trial is None:
        job.report["notes"].append("O documento exportado não pôde ser relido; as seções próprias ficaram de fora.")
        return None
    block = voyage_extension.build(scenario, config, trial, origin)
    if block is None:
        return None
    if not wanted:
        job.report["not_exported"] += sorted({*(block.get("world") or {}), *(block.get("mapped") or {})})
        return None
    job.state[voyage_extension.KEY] = block
    return block
