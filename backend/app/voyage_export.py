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

Os nomes de campo são os do esquema real (voyage_schema.py, reconstruído das
respostas do validador oficial). Tudo que a exportação cria sai completo: o
registro novo leva os campos obrigatórios do componente e, se é definição de
mundo, a marca `Template`; a seção nova leva os campos obrigatórios dela, com
o que este mundo usa. Registro e seção que já estavam no documento de origem
só mudam onde o autor mudou. Dado nativo sem campo real não vira campo
inventado: fica no bloco de extensão.

A versão escrita é a do contrato conferido (voyage_version.CURRENT). Documento
de origem mais antigo: sem edição nenhuma sai como veio; com edição, as listas
antigas viram entidades e o arquivo passa a declarar a versão atual.
"""
from __future__ import annotations

import copy
import json

from app import stats, voyage_creator, voyage_extension, voyage_file, voyage_schema, voyage_version
from app.sim import world_ids
from app.sim.state import fold

# O que a tela diz que vai no arquivo.
EXPORTED = (
    "Título, descrição, tags e pano de fundo",
    "Personagens, locais (com áreas e posição), lore e perícias",
    "Inícios (com local, itens e missões)",
    "Missões e objetivos, gatilhos, itens, traços, habilidades e recursos",
    "Facções (com segredo), modos de jogo, personagens prontos, regiões, reinos e tipos de NPC",
    "Arcos, eventos, vozes, encontros e as regras: desfechos, vínculos, progressão, morte e finais",
    "Orientação de IA por tarefa, troca de nomes e material de autoria",
    "Seções próprias deste jogo (lojas, clima, sobrevivência, rotas, mods, LoRAs, flags…) e o que o formato "
    "não tem campo para levar (descrição e XP de missão, valor de item, modo do início…), num bloco à parte",
)
# Lado da região de um mundo feito aqui, em km (o motor não tem grade de regiões).
_REGION_SIZE = 20
_RESOURCE_FIELDS = {"max": "maxValue", "initial": "initialValue", "recharge": "rechargeRate",
                    "gain_per_level": "gainPerLevel"}
# Seção nativa -> seção do documento, para as que saem inteiras quando o documento não as tem.
_SECTION_TARGET = {
    "skill_settings": "skillSettings", "level_progression": "progressionSettings",
    "location_settings": "locationSettings", "item_settings": "itemSettings", "encounters": "encounterElements",
    "death": "death", "end_game": "endGame", "success_levels": "successLevelSettings",
    "relationship_stages": "relationshipStages", "replacements": "nameFilterSettings",
    "attribute_names": "attributeSettings", "random_names": "randomNames", "author_seeds": "authorSeeds",
    "tips": "tipSettings", "character_creation": "characterCreationSettings",
}
# Limites de etiqueta do contrato (CreateWorld.tags).
_MAX_TAGS, _TAG_CHARS = 10, 25
_OPS = {"eq": "equals", "ne": "notEquals", "lt": "lessThan", "lte": "lessThanOrEqual",
        "gt": "greaterThan", "gte": "greaterThanOrEqual"}
_TRAIT_FLAG = "traço:"
# As cinco raridades do motor (item_meta.TIERS). O formato real exige de 1 a 10 faixas, com texto e
# id sem acento; as faixas de valor são escolha nossa, o motor não tem preço por raridade.
TIER_IDS = {"épico": "epico", "lendário": "lendario"}
_ITEM_TIERS = {
    "comum": {"displayName": "Comum", "color": "#9ca3af", "generationAllowed": True,
              "description": "Coisa do dia a dia: ferramenta, comida, roupa, arma simples.",
              "rarityGuidance": "A maior parte do que se acha ou se compra.", "valueRange": {"min": 0, "max": 50}},
    "incomum": {"displayName": "Incomum", "color": "#22c55e", "generationAllowed": True,
                "description": "Peça bem-feita ou especializada, melhor que a comum.",
                "rarityGuidance": "Aparece com artesãos, guardas e em achados bons.",
                "valueRange": {"min": 50, "max": 250}},
    "raro": {"displayName": "Raro", "color": "#3b82f6", "generationAllowed": True,
             "description": "Item notável, com uma qualidade que muda o que o dono consegue fazer.",
             "rarityGuidance": "Recompensa de missão, tesouro guardado ou obra de mestre.",
             "valueRange": {"min": 250, "max": 1000}},
    "epico": {"displayName": "Épico", "color": "#a855f7", "generationAllowed": True,
              "description": "Item de fama, com história própria e poder evidente.",
              "rarityGuidance": "Um por região, no máximo: em mãos de chefes ou em lugares perigosos.",
              "valueRange": {"min": 1000, "max": 5000}},
    "lendario": {"displayName": "Lendário", "color": "#f59e0b", "generationAllowed": False,
                 "description": "Item único, do qual as pessoas do mundo já ouviram falar.",
                 "rarityGuidance": "Só entra na história por decisão do autor ou no fim de um arco.",
                 "valueRange": {"min": 5000, "max": 50000}},
}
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


def _put(component: dict, names: tuple, value) -> bool:
    """Escreve no nome de campo que o documento já usa; sem nenhum, no primeiro.

    `names` começando com None: o esquema real não tem este campo. Só escreve
    onde o documento já usa um dos nomes antigos; senão não escreve nada e
    devolve False (o valor vai no bloco de extensão).
    """
    used = next((name for name in names if name is not None and name in component), None)
    key = used if used is not None else names[0]
    if key is None:
        return False
    if value is None:
        component.pop(key, None)
    else:
        component[key] = value
    return True


def _bond_out(value):
    """Vínculo do motor (0 a 100) na escala do documento real (-100 a 100)."""
    return max(-100, min(100, int(round(value * 2 - 100))))


def _number(value) -> bool:
    return type(value) in (int, float)


def _free_cell(want: tuple, taken: set) -> tuple:
    """A célula livre mais perto de `want`."""
    for radius in range(64):
        ring = [(want[0] + dx, want[1] + dy) for dx in range(-radius, radius + 1) for dy in range(-radius, radius + 1)
                if max(abs(dx), abs(dy)) == radius]
        for cell in sorted(ring, key=lambda c: ((c[0] - want[0]) ** 2 + (c[1] - want[1]) ** 2, c)):
            if cell not in taken:
                return cell
    return want


class _Export:
    def __init__(self, scenario: dict, document: dict, base, native: bool = False):
        self.native = native
        self.creating = False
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
        self._grid()

    # --- utilidades ---------------------------------------------------------

    @staticmethod
    def _rows(config: dict, section: str) -> list[dict]:
        rows = config.get(section) if isinstance(config, dict) else None
        return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []

    def _attribute_labels(self) -> dict:
        """Chave nativa (str…) -> como o documento chama o atributo."""
        source = self.state.get("attributeSettings")
        lookup, _names = voyage_creator._attributes(source, [])
        out = {}
        rows = source if isinstance(source, list) else voyage_creator._first(source, "attributeNames", "attributes")
        for row in rows if isinstance(rows, list) else []:
            label = row if isinstance(row, str) else \
                voyage_creator._s(row, "id", "key") or voyage_creator._s(row, "name")
            key = lookup.get(label)
            if key:
                out.setdefault(key, label)
        if not out and not isinstance(source, (dict, list)):
            # Documento sem a seção: ela sai com os seis atributos, pelo nome que o mundo dá a cada um.
            out = self._six_attributes()
        return out

    def _six_attributes(self) -> dict:
        names = self.config.get("attribute_names") if isinstance(self.config.get("attribute_names"), dict) else {}
        out = {}
        for key in stats.ABILITIES:
            row = names.get(key)
            name = row if isinstance(row, str) else row.get("name") if isinstance(row, dict) else None
            out[key] = name if isinstance(name, str) and name.strip() else stats.ABILITY_LABELS[key]
        return out

    def _grid(self) -> None:
        """Lado da região e célula de cada uma.

        `x` e `y` da região são obrigatórios no esquema. Região nova sem célula
        ganha a célula livre mais perto do centro dos locais dela; as que o
        documento já tem não mudam.
        """
        settings = self.state.get("locationSettings") if isinstance(self.state.get("locationSettings"), dict) else {}
        size = voyage_creator._n(settings, "regionSize", "regionSizeKm")
        if size is None:
            size = (self.config.get("location_settings") or {}).get("region_size") \
                if isinstance(self.config.get("location_settings"), dict) else None
        if not _number(size) or size <= 0:
            size = _REGION_SIZE if self.native else 0
        self.region_size = size
        self.cells: dict[str, tuple] = {}
        for ident, entity in self.entities.items():
            region = entity.get("components", {}).get("Region") if isinstance(entity, dict) else None
            x, y = voyage_creator._n(region, "x", "cellX"), voyage_creator._n(region, "y", "cellY")
            if x is not None and y is not None:
                self.cells[ident] = (x, y)
        rows = [row for row in self._rows(self.config, "regions") if isinstance(row.get("voyage_id"), str)]
        for row in rows:
            cell = row.get("cell")
            if isinstance(cell, dict) and _number(cell.get("x")) and _number(cell.get("y")):
                self.cells[row["voyage_id"]] = (cell["x"], cell["y"])
        known = {row.get("voyage_id") for row in self._rows(self.base_config, "regions")}
        spots: dict[str, list] = {}
        for card in self.cards:
            if card.get("type") != "location":
                continue
            sheet = _sheet(card)
            point = sheet.get("coordinates") if isinstance(sheet.get("coordinates"), dict) else {}
            region = self._id_of("regions", sheet.get("region_id"), sheet.get("region"))
            if region and _number(point.get("x")) and _number(point.get("y")):
                spots.setdefault(region, []).append((point["x"], point["y"]))
        taken = set(self.cells.values())
        for row in rows:
            ident = row["voyage_id"]
            if ident in self.cells or ident in known:
                continue
            points = spots.get(ident) or []
            want = (0, 0)
            if points and size:
                want = (int(sum(p[0] for p in points) / len(points) // size),
                        int(sum(p[1] for p in points) / len(points) // size))
            self.cells[ident] = _free_cell(want, taken)
            taken.add(self.cells[ident])

    def _component(self, entity_id: str, kind: str) -> dict | None:
        entity = self.entities.get(entity_id)
        row = entity.get("components", {}).get(kind) if isinstance(entity, dict) else None
        return row if isinstance(row, dict) else None

    def _new_entity(self, kind: str, wanted: str | None = None) -> tuple[str, dict]:
        ident = wanted if wanted and wanted not in self.entities else world_ids.new_id(self.taken)
        self.taken.add(ident)
        component: dict = {}
        entity = {"components": {kind: component}}
        if voyage_schema.is_definition(kind):
            # Definição de mundo: sem a marca, o validador não reconhece traço, missão, arco nem evento.
            entity["components"]["Template"] = {}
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
            if not ident:
                # A linha real é {item: id, quantity}: item sem definição no mundo não tem como ir.
                self.report["notes"].append(f"Item '{row.get('name')}' não está definido no mundo: ficou fora da lista.")
                continue
            out.append({"item": ident, "quantity": row.get("qty") if type(row.get("qty")) is int else 1})
        return out

    def _requirements(self, component: dict, level) -> None:
        """Nível mínimo em `requirements`; os outros requisitos do documento ficam."""
        if any(name in component for name in ("minLevel", "requiredLevel")) and "requirements" not in component:
            _put(component, ("minLevel", "requiredLevel"), level)
            return
        rest = [need for need in component.get("requirements") or [] if not (
            isinstance(need, dict) and need.get("type") == "characterLevel")] \
            if isinstance(component.get("requirements"), list) else []
        component["requirements"] = rest + ([{"type": "characterLevel", "amount": level}] if type(level) is int else [])

    def _bonuses(self, component: dict, rows) -> None:
        """Bônus de atributo, perícia e recurso; o que a importação não lê do documento fica."""
        lookup, _names = voyage_creator._attributes(self.state.get("attributeSettings"), [])
        refs = self._refs()
        kept = [row for row in component.get("bonuses") or []
                if voyage_creator._bonus(row, lambda label: lookup.get(label) or voyage_creator.attribute_key(label),
                                         refs, lambda label: label) is None] \
            if isinstance(component.get("bonuses"), list) else []
        out = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not _number(row.get("value")):
                continue
            kind, target = row.get("type"), row.get("target")
            if kind == "attribute" and target in self.attributes:
                out.append({"type": "attribute", "variable": self.attributes[target], "value": row["value"]})
            elif kind == "skill" and isinstance(target, str):
                out.append({"type": "skill", "variable": target, "value": row["value"]})
            elif kind == "resource_max" and self._id_of("resources", None, target):
                out.append({"type": "resource", "variable": self._id_of("resources", None, target), "value": row["value"]})
        component["bonuses"] = out + kept

    def _modifiers(self, table, label, resolve=lambda key: key) -> list[dict]:
        return [{label: resolve(key), "modifier": value} for key, value in (table or {}).items()]

    # --- registros ----------------------------------------------------------

    def run(self) -> None:
        self._meta()
        self._cards()
        self._starts()
        for section, kind in _SECTION_KIND.items():
            self._section(section, kind)
        self._owners()
        self._default_mode()
        self._settings()
        if self.native:
            # Documento novo: toda seção obrigatória sai, com o que este mundo usa.
            for name, field in voyage_schema.SECTIONS.items():
                if field.required and name not in self.state:
                    self.state[name] = self._build(name)
            self._reconcile()

    def _reconcile(self) -> None:
        """Acerta o que o validador cobra entre seções e entidades, num documento feito aqui.

        Nada de história é inventado: os tipos de dano e as categorias são os que o
        mundo já usa, e o limite de atributo sobe até caber o personagem pronto.
        """
        def rows(kind):
            return [entity["components"][kind] for entity in self.entities.values() if isinstance(entity, dict)
                    and isinstance(entity.get("components"), dict) and isinstance(entity["components"].get(kind), dict)]

        combat = self.state.get("combatSettings")
        if isinstance(combat, dict):
            types = [name for name in combat.get("damageTypes") or [] if isinstance(name, str)]
            for row in rows("NPCType"):
                for field in ("resistances", "vulnerabilities", "immunities"):
                    for name in row.get(field) if isinstance(row.get(field), list) else []:
                        if isinstance(name, str) and name and name not in types:
                            types.append(name)
            combat["damageTypes"] = types
        attributes = self.state.get("attributeSettings")
        if isinstance(attributes, dict) and _number(attributes.get("maxStartingAttribute")):
            top = max((value for row in rows("PremadeCharacter") if isinstance(row.get("attributes"), dict)
                       for value in row["attributes"].values() if _number(value)), default=0)
            if top > attributes["maxStartingAttribute"]:
                attributes["maxStartingAttribute"] = top
        items = self.state.get("itemSettings")
        if isinstance(items, dict) and isinstance(items.get("itemSlots"), list):
            used: dict[str, dict[str, int]] = {}
            for row in rows("ItemDefinition"):
                if row.get("tier") in TIER_IDS:
                    row["tier"] = TIER_IDS[row["tier"]]
                if isinstance(row.get("slot"), str) and isinstance(row.get("category"), str) and row["category"]:
                    count = used.setdefault(row["slot"], {})
                    count[row["category"]] = count.get(row["category"], 0) + 1
            categories = [name for name in items.get("itemCategories") or [] if isinstance(name, str)]
            for slot in items["itemSlots"]:
                if not isinstance(slot, dict):
                    continue
                count = used.get(slot.get("slot"))
                if count:
                    # O espaço é da categoria dos itens que o ocupam (a mais comum, se houver mais de uma).
                    slot["category"] = max(sorted(count), key=lambda name: count[name])
                if isinstance(slot.get("category"), str) and slot["category"] not in categories:
                    categories.append(slot["category"])
            items["itemCategories"] = categories
        size = (self.state.get("locationSettings") or {}).get("regionSize") \
            if isinstance(self.state.get("locationSettings"), dict) else None
        if _number(size) and size > 0:
            by_region: dict[str, list[dict]] = {}
            for row in rows("Location"):
                if _number(row.get("x")) and _number(row.get("y")):
                    by_region.setdefault(str(row.get("region") or ""), []).append(row)
            squeezed = 0
            for places in by_region.values():
                far = max(max(abs(row["x"]), abs(row["y"])) for row in places)
                if far > size / 2:
                    # A região real tem tamanho fixo: os locais mantêm o desenho, em escala menor.
                    for row in places:
                        row["x"], row["y"] = round(row["x"] * size / 2 / far, 3), round(row["y"] * size / 2 / far, 3)
                    squeezed += 1
            if squeezed:
                self.report["notes"].append(
                    f"{squeezed} região(ões) maior(es) que {size:g} km: os locais saíram em escala para caber. "
                    "A posição exata viaja no bloco de extensão.")
        music = self.state.get("gameplayMusicSettings")
        if isinstance(music, dict) and not music.get("tracks"):
            self.report["notes"].append(
                "O Voyage exige ao menos uma faixa de música com endereço HTTPS, e este mundo não tem faixa "
                "hospedada. Envie uma faixa no Studio antes de publicar lá.")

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
            self.creating = component is None
            if component is None:
                ident, component = self._new_entity(kind, ident)
                base = {}
            else:
                self.report["changed"].append({"id": ident, "kind": kind})
            write(ident, component, row, base)
            if self.creating:
                # Registro novo sai completo: os obrigatórios que o mundo não dá entram com o padrão.
                voyage_schema.fill_component(kind, component)
            self.creating = False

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
            if card["type"] in ("character", "location"):
                names = ("basicInfo", "description")
            else:
                names = ("text", "content", "description") if card["type"] == "other" and "description" not in component \
                    else ("description",)
            _put(component, names, card.get("entry") or "")
        if card["type"] == "character":
            if (sheet.get("personality") or "") != (old.get("personality") or ""):
                text = sheet.get("personality") or ""
                if isinstance(component.get("personality"), str):
                    component["personality"] = text  # documento no formato antigo
                else:
                    # O formato real é uma lista de traços. Só parte nas vírgulas se a leitura junta de volta igual.
                    parts = [part.strip() for part in text.split(",")]
                    component["personality"] = parts if all(parts) and ", ".join(parts) == text else [text] if text else []
            if (sheet.get("notes") or "") != (old.get("notes") or ""):
                _put(component, ("hiddenInfo", "secret", "hidden"), sheet.get("notes") or "")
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
                cx, cy = self.cells.get(self._id_of("regions", sheet.get("region_id"), sheet.get("region"))) or (0, 0)
                size = self.region_size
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
            place = self._id_of("location", setup.get("location_id"), setup.get("location"))
            former = ("location", "startingLocation", "startLocation", "locationId")
            if any(name in component for name in former) and "locations" not in component:
                _put(component, former, place or None)  # documento no formato antigo
            else:
                # O formato real é uma lista: troca o local que a importação leu e mantém os outros.
                rest = [p for p in component.get("locations") or [] if isinstance(p, str) and p != old.get("location_id")] \
                    if isinstance(component.get("locations"), list) else []
                component["locations"] = ([place] if place else []) + rest
        if _canon(setup.get("items")) != _canon(old.get("items")):
            _put(component, ("startingItems", "items", "partyItems"), self._items(setup.get("items")))
        if _canon(setup.get("quests")) != _canon(old.get("quests")):
            _put(component, ("startingQuests", "quests"),
                 [self.quest_source.get(q) or q for q in setup.get("quests") or []])
        if setup.get("mode") != old.get("mode"):
            # O StoryStart real não tem campo de modo: fora de documento antigo, o bloco leva.
            _put(component, (None, "gameMode", "mode", "gameModeId"), self.mode_source.get(setup.get("mode")) or None)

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
        # `value` e `damageType` não existem no ItemDefinition real: o bloco leva.
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("value", (None, "value")), ("slot", ("slot",)),
                                           ("category", ("category",)), ("tier", ("tier",)),
                                           ("damage_type", (None, "damageType"))))
        if _canon(row.get("bonuses")) != _canon(base.get("bonuses")):
            self._bonuses(component, row.get("bonuses"))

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
            # O PremadeCharacter real não tem lista de itens: fora de documento antigo, o bloco leva.
            if any(name in component for name in ("items", "startingItems", "inventory")):
                _put(component, ("items", "startingItems", "inventory"), self._items(row.get("items")))

    def _write_powers(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("cooldown", ("cooldown", "cooldownTurns")),
                                           ("bonus", ("bonus", "rollBonus", "modifier")),
                                           ("damage_type", (None, "damageType"))))
        if row.get("min_level") != base.get("min_level"):
            self._requirements(component, row.get("min_level"))

    def _write_regions(self, ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("basicInfo", "description")),
                                           ("known", ("initialKnown",))))
        cell = self.cells.get(ident)
        if cell and (self.creating or _canon(row.get("cell")) != _canon(base.get("cell"))):
            component["x"], component["y"] = cell
        if row.get("realm") != base.get("realm"):
            _put(component, ("realm", "realmId"), self._id_of("realms", None, row.get("realm")) or None)
        if _canon(row.get("npc_level")) != _canon(base.get("npc_level")) and isinstance(row.get("npc_level"), list):
            # A Region real não tem faixa de nível: fora de documento antigo, o bloco leva.
            _put(component, (None, "minLevel", "npcMinLevel"), row["npc_level"][0])
            _put(component, (None, "maxLevel", "npcMaxLevel"), row["npc_level"][-1])

    def _write_realms(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("basicInfo", "description")),
                                           ("known", ("initialKnown", "known"))))

    def _write_npc_types(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("hp_mult", (None, "healthScale", "hpMultiplier", "healthMultiplier"))))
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
                                           ("start", ("maxSelections", "startingPicks", "picksAtStart",
                                                      "initialPicks", "start"))))

    def _write_traits(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name",)), ("description", ("description",)),
                                           ("narrative", ("traitNarrativeEffects", "narrative"))))
        if row.get("min_level") != base.get("min_level"):
            self._requirements(component, row.get("min_level"))
        if row.get("category") != base.get("category") or row.get("category_id") != base.get("category_id"):
            # O traço real não diz a categoria (a categoria lista os traços: _owners).
            ident = self._category_of(row)
            _put(component, (None, "category", "categoryId"), ident or row.get("category"))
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
            _put(component, ("abilities", "powers"), [ident for ident in (
                self._id_of("powers", ids[i] if i < len(ids) else None, name) for i, name in enumerate(names)) if ident])
        if _canon(row.get("excludes")) != _canon(base.get("excludes")):
            _put(component, ("excludedBy", "excludes"),
                 [ident for ident in (self._id_of("traits", None, name) for name in row.get("excludes") or []) if ident])

    def _category_of(self, trait: dict) -> str:
        """Id da categoria do traço: o id guardado, o `id` nativo da categoria ou o nome dela."""
        categories = self._rows(self.config, "trait_categories")
        stored = trait.get("category_id")
        if isinstance(stored, str) and any(row.get("voyage_id") == stored for row in categories):
            return stored
        wanted = fold(str(trait.get("category") or ""))
        if not wanted:
            return ""
        # Aqui o traço cita a categoria pelo `id` dela (que, sem id, é o nome sem acento).
        for names in (("id",), ("name",)):
            for row in categories:
                if any(fold(str(row.get(name) or "")) == wanted for name in names) and row.get("voyage_id"):
                    return row["voyage_id"]
        return ""

    def _owners(self) -> None:
        """`TraitCategory.traits`: a lista de cada categoria, onde a pertença mudou."""
        owner = self._category_of
        before = {row.get("voyage_id"): (row.get("category"), row.get("category_id"))
                  for row in self._rows(self.base_config, "traits")}
        rows = [row for row in self._rows(self.config, "traits") if isinstance(row.get("voyage_id"), str)]
        moved = {row["voyage_id"] for row in rows
                 if before.get(row["voyage_id"]) != (row.get("category"), row.get("category_id"))}
        gone = set(before) - {row["voyage_id"] for row in rows}
        if not moved and not gone:
            return
        for category in self._rows(self.config, "trait_categories"):
            component = self._component(category.get("voyage_id"), "TraitCategory")
            if component is None:
                continue
            old = voyage_creator._ref_ids(component.get("traits"))
            new = [t for t in old if t not in moved and t not in gone] \
                + [row["voyage_id"] for row in rows if row["voyage_id"] in moved and owner(row) == category["voyage_id"]]
            if new != old:
                component["traits"] = new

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
        modes = {ident: entity["components"]["GameMode"] for ident, entity in self.entities.items()
                 if isinstance(entity, dict) and isinstance(entity.get("components", {}).get("GameMode"), dict)}
        # O GameMode real não tem marca de padrão: só documento antigo a usa; nos outros, o bloco leva.
        if not any("isDefault" in mode or "default" in mode for mode in modes.values()):
            return
        for ident, mode in modes.items():
            if ident == chosen or mode.get("isDefault") or mode.get("default"):
                _put(mode, ("isDefault", "default"), ident == chosen)

    def _write_factions(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name", "properName")), ("secret", ("hiddenInfo", "secret")),
                                           ("description", ("basicInfo", "description"))))
        if "members" in component and (_canon(row.get("members")) != _canon(base.get("members"))
                                       or _canon(row.get("member_ids")) != _canon(base.get("member_ids"))):
            # A Faction real não lista membros (é o NPC que aponta a facção): só documento antigo tem a lista.
            ids = row.get("member_ids") if isinstance(row.get("member_ids"), list) else []
            names = row.get("members") if isinstance(row.get("members"), list) else []
            component["members"] = [ident for ident in (
                self._id_of("character", ids[i] if i < len(ids) else None, name) for i, name in enumerate(names)) if ident]

    def _write_resources(self, _ident, component, row, base) -> None:
        # Nomes reais do componente; o motor guarda `max`, `initial`, `recharge` e `gain_per_level`.
        real = voyage_schema.COMPONENTS["Resource"]["fields"]
        for key, value in row.items():
            if key == "voyage_id" or _canon(value) == _canon(base.get(key)):
                continue
            target = _RESOURCE_FIELDS.get(key, key)
            if target == "color" and not value:
                continue  # sem cor escolhida: fica a do documento, ou a padrão
            if target in real or key in component:
                component[target if key not in component else key] = value
        for key in base:
            if key not in row and key != "voyage_id":
                component.pop(key, None)

    def _write_arcs(self, _ident, component, row, base) -> None:
        # O Arc real não tem título: fora de documento antigo, o bloco leva.
        self._plain(component, row, base, (("title", (None, "name", "title")), ("theme", ("theme", "description")),
                                           ("premise", ("surfacePremise", "premise", "setup")),
                                           ("conclusion", ("expectedConclusion", "conclusion", "resolution", "ending")),
                                           ("secrets", ("secrets", "reveals", "revelations")),
                                           ("min_quests", ("minQuestsForConclusion", "minQuests", "minimumQuests"))))

    def _write_events(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("title", ("title", "name")),
                                           ("beats", ("beats", "instructions", "description", "prompt")),
                                           ("target_turns", ("targetTurns", "duration", "turns"))))

    def _write_voices(self, _ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("label", "name")), ("voice", ("voiceTag", "voice", "voiceId")),
                                           ("speed", ("speed",))))

    def _write_quests(self, _ident, component, row, base) -> None:
        # Descrição, XP e arco não existem no Quest real: fora de documento antigo, o bloco leva.
        self._plain(component, row, base, (("title", ("name", "title")), ("description", (None, "description")),
                                           ("status", ("status",)), ("xp", (None, "xp"))))
        if row.get("arc_id") != base.get("arc_id"):
            _put(component, (None, "arc", "arcId"), self.arc_source.get(row.get("arc_id")) or None)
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
                target["text"] = stage.get("title") or ""
                target["status"] = "completed" if stage.get("done") else "active"
            elif _canon(stage) != _canon(before[stage_id]):
                if stage.get("title") != before[stage_id].get("title"):
                    _put(target, ("text", "name", "description"), stage.get("title") or "")
                if bool(stage.get("done")) != bool(before[stage_id].get("done")):
                    if "completed" in target and "status" not in target:
                        target["completed"] = bool(stage.get("done"))  # documento no formato antigo
                    else:
                        target["status"] = "completed" if stage.get("done") else "active"
                self.report["changed"].append({"id": stage_id, "kind": "Objective"})
            kept.append(stage_id)
        for stage_id in before:
            if stage_id not in kept:
                self._remove(stage_id, "Objective")
        # O formato real é {id: true}; a lista só continua onde o documento já a usa.
        component["objectives"] = kept if isinstance(component.get("objectives"), list) else {i: True for i in kept}

    # --- gatilhos -----------------------------------------------------------

    def _write_triggers(self, ident, component, row, base) -> None:
        self._plain(component, row, base, (("name", ("name", "title")),))
        if self.creating and not row.get("name"):
            # `name` é obrigatório no TriggerDefinition: gatilho sem nome sai com o id que tem aqui.
            component["name"] = str(row.get("id") or ident)
        if bool(row.get("recurring")) != bool(base.get("recurring")) and "recurring" in component:
            # O validador não declarou `recurring`: só continua onde o documento já o usa.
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
            if len(out) < len(row.get("when") or []):
                # Sem uma das condições o gatilho dispararia fora de hora no V38: sai sem efeitos.
                component["effects"] = []
                self.report["notes"].append(f"Gatilho '{label}': saiu sem efeitos, porque falta uma condição.")
                return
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
            return {"type": "player-item", "item": ident, "operator": op or "greaterThanOrEqual",
                    "value": clause.get("qty", 1)} if ident else None
        if fact == "location":
            ident = self._id_of("location", clause.get("location_id"), clause.get("title") or clause.get("label"))
            return {"type": "party-location", "operator": "equals", "value": ident} if ident else None
        if fact == "quest":
            quest = self.quest_source.get(clause.get("quest_id"))
            return {"type": "quest-status", "questId": quest, "operator": op or "equals", "value": value} \
                if quest and isinstance(value, str) else None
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
            return {"type": "item-add" if qty > 0 else "item-remove", "item": ident, "quantity": abs(qty)} \
                if ident else None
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
                        "operator": "set", "value": quest}
            if status == "completed":
                return {"type": "quest-complete", "questId": quest}
            if status == "failed":
                return None  # a união de efeitos do validador não tem falha de missão
            if effect.get("stage_id") and effect.get("done"):
                return {"type": "quest-objective-complete", "questId": quest, "objectiveId": effect["stage_id"]}
            if effect.get("progress_delta"):
                return {"type": "quest-progress", "questId": quest}
            return None
        if kind == "end_game":
            # O efeito real não leva texto: a instrução do final fica no bloco de extensão.
            return {"type": {"win": "win-game", "lose": "lose-game"}.get(effect.get("result"), "end-game")}
        if kind in ("party_add", "party_remove"):
            ident = self._id_of("character", effect.get("card_id"), effect.get("name"))
            return {"type": "npc-in-party", "operator": "set", "value": kind == "party_add", "npc": ident} if ident else None
        if kind == "event_start":
            event = self.event_source.get(effect.get("event_id"))
            return {"type": "narrative-event-start", "eventId": event} if event else None
        # Reputação de facção (`faction`) e os efeitos só deste jogo não estão na união do validador.
        return None

    # --- seções que não são entidades -----------------------------------------

    def _changed(self, key: str) -> bool:
        return _canon(self.config.get(key)) != _canon(self.base_config.get(key))

    def _settings(self) -> None:
        state, config, base = self.state, self.config, self.base_config
        wrote = self.report["sections"].append

        def created(key: str) -> bool:
            """Seção que o documento não tem: sai inteira, com o que este mundo usa."""
            target = _SECTION_TARGET[key]
            if target in state:
                return False
            state[target] = self._build(target)
            wrote(target)
            return True

        if self._changed("narrator"):
            state["narratorStyle"] = config.get("narrator") or ""
            wrote("narratorStyle")
        if self._changed("quest_guidance"):
            state.setdefault("storySettings", {})["questGenerationGuidance"] = config.get("quest_guidance") or ""
            wrote("storySettings.questGenerationGuidance")
        if self._changed("death") and not created("death"):
            now = config.get("death") if isinstance(config.get("death"), dict) else {}
            before = base.get("death") if isinstance(base.get("death"), dict) else {}
            section = state["death"] if isinstance(state.get("death"), dict) else {}
            for field in {*now, *before}:
                # Só os dois campos reais, e o que o documento já tinha: o resto é deste jogo e vai no bloco.
                if _canon(now.get(field)) != _canon(before.get(field)) and (
                        field in ("permadeath", "instructions") or field in section):
                    if field in now:
                        section[field] = now[field]
                    else:
                        section.pop(field, None)
            state["death"] = section
            wrote("death")
        if self._changed("character_creation") and not created("character_creation"):
            allowed = (config.get("character_creation") or {}).get("custom_allowed", True)
            if allowed != (base.get("character_creation") or {}).get("custom_allowed", True) or "character_creation" not in base:
                state.setdefault("characterCreationSettings", {})["customizationEnabled"] = allowed
                wrote("characterCreationSettings")
        if self._changed("end_game") and not created("end_game"):
            ending = state["endGame"] if isinstance(state.get("endGame"), dict) else {}
            state["endGame"] = ending
            for result, names in (("win", ("win", "victory", "winText")), ("lose", ("lose", "defeat", "loseText")),
                                  ("end", ("end", "neutral", "endText"))):
                row = (config.get("end_game") or {}).get(result)
                text = row.get("instructions") if isinstance(row, dict) else row
                key = next((name for name in names if name in ending), names[0])
                if isinstance(ending.get(key), dict):
                    target = next((n for n in ("instructions", "text", "prompt") if n in ending[key]), "instructions")
                    ending[key][target] = text or ""
                elif isinstance(ending.get(key), str):
                    ending[key] = text or ""  # documento no formato antigo
                elif text:
                    ending[key] = {"endCondition": result, "instructions": text}
            wrote("endGame")
        if self._changed("success_levels") and not created("success_levels"):
            self._success_levels()
            wrote("successLevelSettings")
        if self._changed("relationship_stages") and not created("relationship_stages"):
            source = state.get("relationshipStages")
            rows = source if isinstance(source, list) else (source or {}).get("stages") if isinstance(source, dict) else None
            sample = next((row for row in rows or [] if isinstance(row, dict)), {})
            low = next((name for name in ("minScore", "min", "minValue", "threshold") if name in sample), "minScore")
            # A validação não guarda o id do estágio: o nome acha a linha de origem.
            known = {fold(voyage_creator._s(row, "name")): row for row in rows or [] if isinstance(row, dict)}
            new = [{**known.get(fold(str(row.get("name") or "")), {}), "name": row.get("name"), low: row.get("min")}
                   for row in config.get("relationship_stages") or [] if isinstance(row, dict)]
            if low == "minScore":
                # O vínculo do motor vai de 0 a 100; o do documento real, de -100 a 100.
                for index, row in enumerate(new):
                    if _number(row[low]):
                        row[low] = -100 if index == 0 else _bond_out(row[low])
                # O estágio real tem os dois limites: cada um vai até onde o seguinte começa.
                for index, row in enumerate(new):
                    if index + 1 < len(new) and _number(new[index + 1][low]):
                        row["maxScore"] = new[index + 1][low] - 1
                    else:
                        row["maxScore"] = 100
            if isinstance(source, dict):
                source["stages" if "stages" in source or "list" not in source else "list"] = new
            else:
                state["relationshipStages"] = new
            wrote("relationshipStages")
        for key, table in (
                ("skill_settings", {
                    "start_xp": ("startingXPToLevelUpSkill", "startXp", "startingXp"),
                    "xp_per_level": ("additionalXPRequiredPerSkillLevel", "xpPerLevel"),
                    "max_level": ("maxSkillLevel", "maxLevel", "levelCap"),
                    "learn_chance": ("baseChanceToLearnNewSkill", "learnChance", "chanceToLearn"),
                    "char_xp_per_level": ("charXPPerSkillLevel", "charXpPerLevel", "characterXpPerLevel")}),
                ("level_progression", {
                    "first_level_xp": ("startingCharacterLevelUpRequirement", "firstLevelXp", "baseXp"),
                    "extra_xp_per_level": ("extraRequiredXPPerCharacterLevel", "extraXpPerLevel", "xpIncreasePerLevel"),
                    "max_level": ("maxCharacterLevel", "maxLevel", "levelCap"),
                    "attribute_every": ("attributePointEveryLevels", "attributeEvery", "attributePointsEvery"),
                    "attribute_points": ("attributePointsPerGrant", "attributePoints", "attributePointsPerLevel"),
                    "trait_every": ("traitPickEveryLevels", "traitEvery", "traitPickEvery"),
                    "trait_picks": ("traitPicksPerGrant", "traitPicks", "traitPicksPerLevel"),
                    # XP de missão não tem campo em progressionSettings: o bloco leva.
                    "quest_xp": (None, "questXp"), "discovery_xp": ("locationDiscoveryXP", "discoveryXp")}),
                ("location_settings", {
                    # Chance de encontro e velocidade de viagem não existem em locationSettings: o bloco leva.
                    "encounter_chance": (None, "encounterChance"),
                    "speed_kmh": (None, "speedKmh", "travelSpeed", "travelSpeedKmh"),
                    "encounters_enabled": ("encountersEnabled", "generateEncounters"),
                    "region_size": ("regionSize", "regionSizeKm")})):
            if not self._changed(key) or created(key):
                continue
            target = _SECTION_TARGET[key]
            now, before = config.get(key) or {}, base.get(key) or {}
            section = state.get(target) if isinstance(state.get(target), dict) else {}
            for field, names in table.items():
                if field in now and _canon(now.get(field)) != _canon(before.get(field)):
                    _put(section, (*names, field) if field in section else names, now[field])
            if key == "level_progression" and _canon(now.get("titles")) != _canon(before.get("titles")):
                rows = [row for row in now.get("titles") or [] if isinstance(row, dict)]
                if "titles" in section and "milestoneTitles" not in section:
                    section["titles"] = rows  # documento no formato antigo
                else:
                    section["milestoneTitles"] = [{"levelGranted": row.get("level"), "title": row.get("title")}
                                                  for row in rows]
            if key == "skill_settings" and _canon(now.get("xp")) != _canon(before.get("xp")):
                ids = self._tier_ids()
                rewards = section.get("skillXPRewards") if isinstance(section.get("skillXPRewards"), dict) else {}
                for tier, amount in (now.get("xp") or {}).items() if isinstance(now.get("xp"), dict) else []:
                    if ids.get(tier):
                        rewards[ids[tier]] = amount
                section["skillXPRewards"] = rewards
            if section:
                state[target] = section
                wrote(target)
        if self._changed("item_settings") and not created("item_settings"):
            now, before = config.get("item_settings") or {}, base.get("item_settings") or {}
            section = state["itemSettings"] if isinstance(state.get("itemSettings"), dict) else {}
            state["itemSettings"] = section
            if _canon(now.get("slots")) != _canon(before.get("slots")):
                section["itemSlots"] = self._slots(now.get("slots"), section.get("itemSlots"))
            if _canon(now.get("currency")) != _canon(before.get("currency")):
                _put(section, ("currencyName", "currency"), now.get("currency"))
            if _canon(now.get("categories")) != _canon(before.get("categories")):
                _put(section, ("itemCategories", "categories"), now.get("categories"))
            if _canon(now.get("tiers")) != _canon(before.get("tiers")):
                # As faixas reais são um objeto com campos que o motor não tem: só a lista antiga é reescrita.
                name = next((n for n in ("tiers", "itemTiers") if isinstance(section.get(n), list)), None)
                if name:
                    section[name] = now.get("tiers")
            if _canon(now.get("starting_items")) != _canon(before.get("starting_items")):
                _put(section, ("startingItems", "initialItems"), self._items(now.get("starting_items")))
            wrote("itemSettings")
        if self._changed("encounters") and not created("encounters"):
            source = state.get("encounterElements")
            if isinstance(source, dict) and not isinstance(voyage_creator._first(source, "elements", "list"), list):
                # O formato real: {nome: descrição}. O resto de cada encontro é deste jogo e vai no bloco.
                state["encounterElements"] = {str(row.get("name")): row.get("description") or ""
                                              for row in self._rows(config, "encounters") if row.get("name")}
            else:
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
        if self._changed("replacements") and not created("replacements"):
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
        if self._changed("attribute_names") and not created("attribute_names"):
            self._attribute_names()
            wrote("attributeSettings")
        if self._changed("ai_tasks"):
            self._ai_tasks()
            wrote("aiInstructions")
        for key in ("random_names", "author_seeds", "tips"):
            if self._changed(key) and not created(key):
                target = _SECTION_TARGET[key]
                # Vazio: a seção é obrigatória, então sai a forma vazia em vez de sumir.
                state[target] = self._build(target) if config.get(key) in (None, {}, []) else config[key]
                wrote(target)
        if self._changed("archetypes"):
            for kind, target in (("character", "characterArchetypes"), ("location", "locationArchetypes"),
                                 ("region", "regionArchetypes")):
                value = (config.get("archetypes") or {}).get(kind)
                if value and (target in state or not self.native):
                    state[target] = value
                elif target in state or self.native:
                    state[target] = self._build(target)
            wrote("archetypes")
        # Chave que o motor não conhece (`_unknown`) não é campo do V38: vai no bloco de extensão, não no topo.

    def _tier_ids(self) -> dict:
        """Faixa nativa -> id da faixa no documento (o próprio nome, num documento feito aqui)."""
        from app.sim import outcomes
        if "successLevelSettings" not in self.state:
            return {tier: tier for tier in outcomes.TIERS}
        mapped, _notes = voyage_creator.snap_levels(copy.deepcopy(self.state["successLevelSettings"]))
        return {tier: row.get("voyage_id") for tier, row in mapped.items() if row.get("voyage_id")}

    def _slots(self, slots, source=None) -> list[dict]:
        """Espaços de equipamento no formato real ({slot, category, quantity})."""
        from app.sim import gear
        rows = [dict(row) for row in slots if isinstance(row, dict) and row.get("slot")] if isinstance(slots, list) else []
        if not rows and source is None:
            # Mundo sem espaços próprios usa os do motor, mais os que os itens citam.
            rows = [dict(row) for row in gear.DEFAULT_SLOTS]
        named = {row["slot"] for row in rows}
        for item in self._rows(self.config, "items") if source is None else []:
            if isinstance(item.get("slot"), str) and item["slot"] and item["slot"] not in named:
                named.add(item["slot"])
                rows.append({"slot": item["slot"], "category": item.get("category") or item["slot"], "qty": 1})
        if isinstance(source, list) and any(isinstance(row, dict) and "qty" in row for row in source):
            return rows  # documento no formato antigo
        out = []
        for row in rows:
            amount = row.get("qty", row.get("quantity", 1))
            entry = {key: value for key, value in row.items() if key not in ("qty", "quantity")}
            entry.setdefault("category", entry["slot"])
            out.append({**entry, "quantity": amount if _number(amount) else 1})
        return out

    @staticmethod
    def _filled(target: str, value):
        """`value` com os obrigatórios que faltam, no padrão do esquema."""
        holder = {} if value is None else {target: value}
        voyage_schema.fill_sections(holder, only=(target,))
        return holder[target]

    def _build(self, target: str):
        """A seção inteira, construída do que este mundo usa.

        Onde o motor tem a regra, sai o valor dele (o padrão, ou o que o autor
        trocou). Campo obrigatório sem regra equivalente aqui sai com o padrão
        neutro de voyage_schema: nenhum texto de história é inventado.
        """
        from app.sim import outcomes, packs, progress, society
        config = self.config

        def part(key) -> dict:
            return config[key] if isinstance(config.get(key), dict) else {}

        out = None
        if target == "skillSettings":
            now = {**society.SKILL_DEFAULTS, **part("skill_settings")}
            xp = {**society.SKILL_DEFAULTS["xp"], **(now["xp"] if isinstance(now.get("xp"), dict) else {})}
            ids = self._tier_ids()
            out = {"skillXPRewards": {ids[tier]: xp.get(tier, 0) for tier in outcomes.TIERS if ids.get(tier)},
                   "maxSkillLevel": now["max_level"], "maxSkillSuccessLevel": now["max_level"],
                   "charXPPerSkillLevel": now["char_xp_per_level"],
                   "additionalXPRequiredPerSkillLevel": now["xp_per_level"],
                   "startingXPToLevelUpSkill": now["start_xp"], "baseChanceToLearnNewSkill": now["learn_chance"],
                   "newSkillGenerationEnabled": bool(now["learn_chance"])}
        elif target == "progressionSettings":
            now = {**progress.DEFAULTS, **part("level_progression")}
            out = {"startingCharacterLevelUpRequirement": now["first_level_xp"],
                   "extraRequiredXPPerCharacterLevel": now["extra_xp_per_level"], "maxCharacterLevel": now["max_level"],
                   "attributePointEveryLevels": now["attribute_every"], "attributePointsPerGrant": now["attribute_points"],
                   "maxAttributeValue": now["max_attribute_d100" if config.get("rules") == "d100" else "max_attribute_d20"],
                   "traitPickEveryLevels": now["trait_every"], "traitPicksPerGrant": now["trait_picks"],
                   "locationDiscoveryXP": now["discovery_xp"],
                   "milestoneTitles": [{"levelGranted": row["level"], "title": row["title"]}
                                       for row in now.get("titles") or [] if isinstance(row, dict)
                                       and _number(row.get("level")) and isinstance(row.get("title"), str)]}
        elif target == "successLevelSettings":
            # As oito faixas do motor, na ordem. A escala dos limites não foi dita: saem os ordinais.
            ladder = outcomes.ladder({"world": {"success_levels": part("success_levels")}})
            out = {"firstSuccessfulTierId": outcomes.FIRST_SUCCESS,
                   "tiers": [{"id": tier, "name": ladder[tier]["name"], "minScore": index or None,
                              "maxScore": index if index + 1 < len(outcomes.TIERS) else None,
                              "prompt": ladder[tier]["prompt"]} for index, tier in enumerate(outcomes.TIERS)]}
        elif target == "attributeSettings":
            out = {"attributeNames": [self.attributes.get(key) or stats.ABILITY_LABELS[key] for key in stats.ABILITIES]}
            if (config.get("rules") or "d20") == "d20":
                out.update(startingAttributeValue=stats.POINT_BUY_MIN, startingAttributePoints=stats.POINT_BUY_BUDGET,
                           maxStartingAttribute=stats.POINT_BUY_MAX)
        elif target == "combatSettings":
            pack = packs.load_pack(str(config.get("rules") or "d20")) or {}
            table = pack.get("toughness") if isinstance(pack.get("toughness"), dict) else {}
            custom = part("combat").get("xp_by_type") if isinstance(part("combat").get("xp_by_type"), dict) else {}

            def xp(band):
                value = custom.get(band, (table.get(band) or {}).get("xp") if isinstance(table.get(band), dict) else None)
                return value if _number(value) else 0
            # O motor tem quatro portes; cada faixa do V38 leva o XP do porte mais próximo.
            out = {"tierXPRewards": {"trivial": xp("weak"), "weak": xp("weak"), "average": xp("normal"),
                                     "strong": xp("tough"), "elite": xp("tough"), "boss": xp("boss"),
                                     "mythic": xp("boss")},
                   "abilityCooldown": 0}
        elif target == "locationSettings":
            now = part("location_settings")
            out = {"regionSize": self.region_size or _REGION_SIZE,
                   "encountersEnabled": now.get("encounters_enabled", True) is not False,
                   "newRegionGenerationEnabled": False}
            spots, per_region = {}, {}
            for card in self.cards:
                if card.get("type") != "location":
                    continue
                sheet = _sheet(card)
                point = sheet.get("coordinates") if isinstance(sheet.get("coordinates"), dict) else {}
                if _number(point.get("x")) and _number(point.get("y")):
                    spots[world_ids.card_id(card)] = (point["x"], point["y"])
                region = sheet.get("region_id") or sheet.get("region") or ""
                per_region[region] = per_region.get(region, 0) + 1
            out["regionLocationCount"] = max(per_region.values(), default=0)
            links = part("map").get("links") if isinstance(part("map").get("links"), list) else []
            hops = [((spots[a][0] - spots[b][0]) ** 2 + (spots[a][1] - spots[b][1]) ** 2) ** 0.5
                    for a, b in ((self._id_of("location", row.get("from_id"), row.get("from")),
                                  self._id_of("location", row.get("to_id"), row.get("to")))
                                 for row in links if isinstance(row, dict)) if a in spots and b in spots]
            if hops:
                out["avgTravelDistance"], out["minTravelDistance"] = round(sum(hops) / len(hops), 1), round(min(hops), 1)
        elif target == "itemSettings":
            now = part("item_settings")
            categories = now.get("categories") if isinstance(now.get("categories"), list) else sorted(
                {row["category"] for row in self._rows(config, "items") if isinstance(row.get("category"), str)
                 and row["category"]})
            out = {"currencyName": now.get("currency") if isinstance(now.get("currency"), str) else "",
                   "itemCategories": categories, "itemSlots": self._slots(now.get("slots")),
                   "startingItems": self._items(now.get("starting_items")),
                   "tiers": {tier: dict(row) for tier, row in _ITEM_TIERS.items()}}
        elif target == "tipSettings":
            out = {key: part("tips")[key] for key in ("tips", "tipDisplayEnabled", "tipTurnInterval", "tipMinimumTurns",
                                                      "tipMaximumTurns") if key in part("tips")}
            out.setdefault("tipDisplayEnabled", bool(out.get("tips")))
        elif target == "encounterElements":
            out = {str(row["name"]): row.get("description") if isinstance(row.get("description"), str) else ""
                   for row in self._rows(config, "encounters") if row.get("name")}
        elif target == "characterCreationSettings":
            out = {"customizationEnabled": part("character_creation").get("custom_allowed", True) is not False}
        elif target == "randomNames":
            out = {key: [name for name in part("random_names").get(key) or [] if isinstance(name, str)]
                   if isinstance(part("random_names").get(key), list) else [] for key in ("male", "female")}
        elif target == "relationshipStages":
            rows = [row for row in config.get("relationship_stages") or society.RELATIONSHIP_STAGES
                    if isinstance(row, dict) and _number(row.get("min"))]
            rows.sort(key=lambda row: row["min"])
            lows = [-100 if index == 0 else _bond_out(row["min"]) for index, row in enumerate(rows)]
            out = [{"name": str(row.get("name") or ""), "minScore": lows[index],
                    "maxScore": lows[index + 1] - 1 if index + 1 < len(rows) else 100}
                   for index, row in enumerate(rows)]
        elif target == "death":
            out = {"permadeath": part("death").get("permadeath") is True,
                   "instructions": part("death").get("instructions") if isinstance(part("death").get("instructions"), str) else ""}
        elif target == "endGame":
            out = {}
            for result in ("win", "lose", "end"):
                row = part("end_game").get(result)
                text = row.get("instructions") if isinstance(row, dict) else row
                out[result] = {"endCondition": result, "instructions": text if isinstance(text, str) else ""}
        elif target == "aiInstructions":
            out = {source: {"custom": part("ai_tasks")[task]} for task, source in _AI_SOURCE.items()
                   if isinstance(part("ai_tasks").get(task), str) and part("ai_tasks")[task]}
        elif target == "nameFilterSettings":
            out = {term: {"replacements": options} for term, options in part("replacements").items()}
        elif target in ("authorSeeds", "characterArchetypes", "locationArchetypes", "regionArchetypes"):
            raw = part("author_seeds") if target == "authorSeeds" else \
                part("archetypes").get(target[:-len("Archetypes")])
            out = {key: text for key, text in raw.items() if isinstance(text, str)} if isinstance(raw, dict) else {}
        return self._filled(target, out)

    def _success_levels(self) -> None:
        source = self.state.get("successLevelSettings")
        mapped, _notes = voyage_creator.snap_levels(copy.deepcopy(source))
        rows = source if isinstance(source, list) else next(
            (source[name] for name in ("tiers", "levels", "successLevels") if isinstance(source, dict)
             and isinstance(source.get(name), list)), None)
        now, before = self.config.get("success_levels") or {}, self.base_config.get("success_levels") or {}
        for tier, row in now.items() if rows is not None else []:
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
        names = self.config.get("attribute_names") or {}
        lookup, _n = voyage_creator._attributes(source, [])

        def renamed(label):
            new = names.get(lookup.get(label))
            new = new.get("name") if isinstance(new, dict) else new
            return new if isinstance(new, str) and new else label

        listed = source.get("attributeNames") if isinstance(source, dict) else None
        if isinstance(listed, list):
            # O formato real: lista de nomes. As tabelas por atributo acompanham o nome novo.
            source["attributeNames"] = [renamed(label) if isinstance(label, str) else label for label in listed]
            for table in ("attributeStatModifiers", "lowAttributeTraits", "attributeDamageModifiers",
                          "attributeDamageReductionModifiers"):
                if isinstance(source.get(table), dict):
                    source[table] = {renamed(label): value for label, value in source[table].items()}
            return
        rows = source if isinstance(source, list) else (source or {}).get("attributes") if isinstance(source, dict) else None
        for row in rows if isinstance(rows, list) else []:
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
            elif isinstance(section.get(target), str):
                section[target] = now[task]  # documento no formato antigo
            else:
                # O formato real é {tarefa: {seção: texto}}; o texto nativo é um só e vira `custom`.
                section[target] = {"custom": now[task]}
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
                    # As chaves do contrato público são no plural (npcs, locations…).
                    key = kind if kind in target else kind + "s"
                    if images_now.get(kind):
                        target[key] = images_now[kind]
                    else:
                        target.pop(key, None)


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
    job = _Export(scenario, document, base, native=mode == "native")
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
