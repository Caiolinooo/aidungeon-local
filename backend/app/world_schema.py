"""Nomes e descrição das seções do JSON de mundo, para as telas do Studio."""

from __future__ import annotations

# Rótulo curto de cada seção, na língua de quem edita.
LABELS = {
    "narrator": "Instruções ao narrador",
    "summary_focus": "Foco do resumo",
    "success_levels": "Níveis de sucesso",
    "relationship_stages": "Estágios de relação",
    "faction_stages": "Estágios de facção",
    "skill_settings": "Perícias",
    "game_modes": "Modos de jogo",
    "default_mode": "Modo padrão",
    "level_progression": "Progressão de nível",
    "items": "Itens",
    "item_settings": "Regras de itens",
    "resources": "Recursos",
    "traits": "Traços",
    "powers": "Poderes",
    "trait_categories": "Categorias de traço",
    "location_settings": "Regras de locais",
    "encounters": "Encontros",
    "death": "Morte",
    "end_game": "Fim de jogo",
    "premade_characters": "Personagens prontos",
    "character_creation": "Criação de personagem",
    "power_learning": "Aprendizado de poderes",
    "npc_types": "Tipos de NPC",
    "regions": "Regiões",
    "realms": "Reinos",
    "attribute_names": "Nomes dos atributos",
    "shops": "Lojas",
    "image_loras": "Estilos de imagem",
    "climate": "Clima",
    "survival": "Sobrevivência",
    "life": "Vida dos NPCs",
    "scarcity": "Fartura de comida",
    "ai_tasks": "Instruções por tarefa da IA",
    "factions": "Facções",
    "arcs": "Arcos",
    "events": "Eventos",
    "quests": "Missões",
    "triggers": "Gatilhos",
    "flags": "Marcas",
    "rules": "Regras",
    "map": "Mapa",
    "mods": "Mods",
}


def label(key: str) -> str:
    return LABELS.get(key) or key.replace("_", " ").capitalize()


# --- esquema das seções -------------------------------------------------------
#
# O editor visual e o assistente leem daqui o que cada seção aceita. Os campos
# das listas saem dos próprios normalizadores de `sim.world._LIST_SECTIONS`:
# uma linha mínima passa pelo normalizador e o que volta diz quais campos
# existem, de que tipo são e onde o texto é cortado. Seção nova nas tabelas do
# mundo aparece aqui sozinha.

HELP = {
    "narrator": "Regras fixas do mundo que o narrador segue em todo turno.",
    "summary_focus": "O que o resumo da história nunca pode perder.",
    "success_levels": "Nome e orientação de cada faixa de resultado de um teste.",
    "relationship_stages": "Nomes dos degraus da relação com um NPC, do pior ao melhor.",
    "faction_stages": "Nomes dos degraus de reputação com uma facção.",
    "skill_settings": "Como as perícias são treinadas e limitadas.",
    "game_modes": "Modos que o jogador escolhe ao começar (dificuldade e tom).",
    "default_mode": "Id do modo que vem marcado.",
    "level_progression": "XP por nível, pontos e títulos.",
    "items": "Itens que existem neste mundo.",
    "item_settings": "Regras de equipamento, peso e raridade.",
    "resources": "Barras do personagem além da vida (mana, fôlego...).",
    "traits": "Traços que o personagem pode ter e o que cada um dá.",
    "powers": "Poderes ativos e o tempo de recarga.",
    "trait_categories": "Grupos de traços e quantos se escolhe no início.",
    "location_settings": "Velocidade de viagem e chance de encontro.",
    "encounters": "O que pode aparecer no caminho entre dois lugares.",
    "death": "O que acontece quando o personagem morre.",
    "end_game": "Textos de vitória, derrota e encerramento.",
    "premade_characters": "Personagens prontos para escolher ao começar.",
    "character_creation": "O que o jogador pode ou não definir ao criar o personagem.",
    "power_learning": "Como poderes novos são aprendidos durante o jogo.",
    "npc_types": "Tipos de criatura com resistências e fraquezas.",
    "regions": "Regiões do mapa e o nível dos NPCs de cada uma.",
    "realms": "Reinos ou planos; os desconhecidos aparecem quando revelados.",
    "attribute_names": "Como os atributos se chamam neste mundo.",
    "shops": "Comerciantes com caixa e estoque próprios.",
    "image_loras": "Estilos de imagem aplicados em toda pintura deste mundo.",
    "climate": "Clima geral.",
    "survival": "Fome, sede e sono do personagem.",
    "life": "Rotina e iniciativa dos NPCs fora de cena.",
    "scarcity": "Quanta comida existe no mundo.",
    "ai_tasks": "Orientação separada para cada trabalho da IA.",
    "factions": "Grupos com reputação própria.",
    "arcs": "Linhas maiores da história, reveladas aos poucos.",
    "events": "Acontecimentos com duração e consequência.",
    "quests": "Missões, com estágios e progresso.",
    "triggers": "Quando as condições valem, os efeitos acontecem.",
    "flags": "Marcas e contadores que os gatilhos leem e escrevem.",
    "rules": "Pacote de regras que a aventura usa.",
    "map": "Local inicial e rotas entre os locais.",
    "mods": "Mods ligados ao mundo (gerenciados no painel de mods).",
}
_TEXT_CAPS = {"narrator": 800, "summary_focus": 1000, "default_mode": 40}
_ROW_LIMITS = {"factions": 20, "arcs": 12, "events": 40, "quests": 60, "triggers": 120,
               "relationship_stages": 12, "faction_stages": 12, "game_modes": 12}
_STATIC_FIELDS = {
    "shops": [("name", "text", 80), ("faction", "text", 60), ("gold", "number", None), ("stock", "json", None)],
    "relationship_stages": [("name", "text", 40), ("min", "number", None)],
    "faction_stages": [("name", "text", 40), ("min", "number", None)],
    "game_modes": [("id", "text", 40), ("name", "text", 60), ("description", "text", 300),
                   ("instructions", "text", 600), ("npc_instructions", "text", 400),
                   ("difficulty", "text", 12), ("permadeath", "bool", None)],
    "image_loras": [("name", "text", 200), ("strength", "number", None), ("trigger", "text", 160)],
    "quests": [("id", "text", 40), ("title", "text", 120), ("description", "text", 2000),
               ("status", "text", 12), ("stages", "json", None), ("progress_target", "number", None)],
    "triggers": [("id", "text", 40), ("when", "json", None), ("apply", "json", None), ("recurring", "bool", None)],
}

# Campos que o exemplo do mundo não mostra, e detalhes de campos compostos:
# `fields` descreve as linhas de dentro, `options` as escolhas, `ref` a seção de
# onde vem o valor.
_EXTRA_FIELDS = {
    "quests": [("xp", "number", None), ("delivery", "object", None)],
    "factions": [("rep", "number", None)],
    "items": [("value", "number", None), ("tier", "text", 40), ("text", "text", 4000), ("dice", "text", 40),
              ("ability", "text", 40), ("skill", "text", 40), ("heal", "text", 40), ("damage_type", "text", 40)],
}
_FIELD_DETAILS = {
    ("shops", "stock"): {"type": "rows", "fields": [
        {"key": "name", "type": "text", "max_chars": 80}, {"key": "qty", "type": "number"},
        {"key": "price", "type": "number"}]},
    ("shops", "faction"): {"ref": "factions"},
    ("quests", "delivery"): {"fields": [
        {"key": "npc", "type": "text", "max_chars": 80}, {"key": "item", "type": "text", "max_chars": 80},
        {"key": "gold", "type": "number"}]},
}


def _options(key: str, name: str) -> list[str] | None:
    """Escolhas de um campo, lidas das tabelas do motor."""
    from app.sim import quests, world
    if (key, name) == ("quests", "status"):
        return list(quests.STATUSES)
    if (key, name) == ("game_modes", "difficulty"):
        return list(world.DIFFICULTY)
    return None


def _type_of(value) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "text"
    if isinstance(value, list) and value and all(isinstance(item, str) for item in value):
        return "tags"
    return "json"


def _field(key: str, kind: str, cap) -> dict:
    out = {"key": key, "type": kind}
    if cap:
        out["max_chars"] = int(cap)
    return out


def _probe_fields(key: str) -> list[dict]:
    """Campos de uma seção de lista, lidos do normalizador dela."""
    import copy
    import importlib
    from app.sim import world
    module, fn_name, _limit = world._LIST_SECTIONS[key]
    fn = getattr(importlib.import_module(f"app.sim.{module}"), fn_name)
    example = next((row for row in world.TEMPLATE.get(key) or [] if isinstance(row, dict)), None)
    found: dict[str, object] = {}
    for probe in ({"name": "Exemplo"}, example):
        if probe is None:
            continue
        try:
            row = fn(copy.deepcopy(probe))
        except Exception:
            continue
        if isinstance(row, dict):
            for name, value in row.items():
                if name not in found or found[name] in (None, "", [], {}):
                    found[name] = value
    fields = []
    for name, value in found.items():
        kind = _type_of(value)
        cap = None
        if kind == "text":
            # Onde o normalizador corta o texto é o limite do campo.
            try:
                long = fn({**(example or {}), "name": "Exemplo", name: "x" * 6000})
                size = len(long.get(name) or "") if isinstance(long, dict) else 0
                cap = size if 0 < size < 6000 else None
            except Exception:
                cap = None
        fields.append(_field(name, kind, cap))
    return fields


def _example_fields(rows) -> list[dict]:
    found: dict[str, str] = {}
    for row in rows if isinstance(rows, list) else []:
        for name, value in (row.items() if isinstance(row, dict) else []):
            found.setdefault(name, _type_of(value))
    return [_field(name, kind, None) for name, kind in found.items()]


def _section(key: str) -> dict:
    from app.sim import ai_tasks, world
    out: dict = {"key": key, "label": label(key), "help": HELP.get(key, "")}
    template = world.TEMPLATE.get(key)
    if key in world._LIST_SECTIONS:
        fields = _probe_fields(key) or [_field(*spec) for spec in _STATIC_FIELDS.get(key, [])]
        out.update(kind="list", max_rows=world._LIST_SECTIONS[key][2], fields=fields)
    elif key in _STATIC_FIELDS or key in ("factions", "arcs", "events"):
        fields = ([_field(*spec) for spec in _STATIC_FIELDS[key]] if key in _STATIC_FIELDS
                  else _example_fields(template))
        out.update(kind="list", max_rows=_ROW_LIMITS.get(key, world.MAX_LORAS if key == "image_loras" else 60),
                   fields=fields)
    elif key in _TEXT_CAPS:
        out.update(kind="text", max_chars=_TEXT_CAPS[key])
    elif key == "climate":
        out.update(kind="choice", options=list(world._CLIMATES))
    elif key == "scarcity":
        out.update(kind="choice", options=list(world._SCARCITY))
    elif key == "rules":
        out.update(kind="choice", options=["", "d20", "d100"])
    elif key == "ai_tasks":
        out.update(kind="dict", fields=[
            {"key": task, "type": "text", "label": ai_tasks.HELP[task][0], "help": ai_tasks.HELP[task][1],
             "max_chars": ai_tasks.IMAGE_MAX_CHARS if task.startswith("image.") else ai_tasks.MAX_CHARS}
            for task in ai_tasks.all_tasks()])
    elif key == "mods":
        out.update(kind="managed")
    elif key in world._DICT_SECTIONS or isinstance(template, dict) or key in ("skill_settings", "flags", "map"):
        fields = [_field(name, _type_of(value), None) for name, value in template.items()] \
            if isinstance(template, dict) else []
        out.update(kind="dict", fields=fields, open=True)
    else:
        # Chave que as tabelas do mundo ganharam e este arquivo ainda não descreve.
        out.update(kind="list" if isinstance(template, list) else "json",
                   fields=_example_fields(template) if isinstance(template, list) else [])
    if out["kind"] == "list":
        names = [field["key"] for field in out["fields"]]
        out["fields"] += [_field(*spec) for spec in _EXTRA_FIELDS.get(key, []) if spec[0] not in names]
        for field in out["fields"]:
            field.update(_FIELD_DETAILS.get((key, field["key"]), {}))
            options = _options(key, field["key"])
            if options:
                field["options"] = options
        out["name_field"] = next((name for name in ("name", "title", "id") if name in names), names[0] if names else "")
    if template is not None and out["kind"] != "managed":
        out["example"] = template[0] if isinstance(template, list) and template else template
    return out


_cache: dict = {}


def schema() -> dict:
    """{"sections": [...], "max_chars": n} na ordem das tabelas de `sim.world`."""
    from app.sim import world
    keys = tuple(world.KNOWN_KEYS)
    if _cache.get("keys") != keys:
        _cache["keys"] = keys
        _cache["value"] = {"sections": [_section(key) for key in keys], "max_chars": world.MAX_CHARS}
    return _cache["value"]


def section(key: str) -> dict | None:
    return next((row for row in schema()["sections"] if row["key"] == key), None)
