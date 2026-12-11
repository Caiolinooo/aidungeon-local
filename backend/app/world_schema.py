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
    "quests": [("xp", "number", None), ("delivery", "object", None), ("reward", "object", None),
               ("requires", "refs", None), ("arc_id", "text", 80), ("triggers", "rows", None)],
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


# Campos de seções em dicionário que o exemplo do mundo não mostra.
_EXTRA_DICT_FIELDS = {
    "death": [{"key": "dying_turns", "type": "number", "label": "Turnos para socorrer quem caiu",
               "help": "De 0 a 10. Com 0 não há contagem: cair a zero de vida já é a morte."}],
}


# --- condições, efeitos, requisitos e recompensa ------------------------------
#
# As condições de um gatilho (`when`), os efeitos (`apply`, e `on_complete` dos
# eventos) e os campos novos das missões têm forma própria: cada linha escolhe
# um tipo (`variant_key`) e os campos mudam com ele. As tabelas espelham
# `quests._normalize_clause` e `quests.normalize_effect`; tests/test_world_schema.py
# passa um exemplo de cada variante pelo normalizador, então um fato ou efeito
# novo no motor sem linha aqui aparece lá.

OP_LABELS = {"": "padrão", "eq": "igual a", "ne": "diferente de", "lt": "menor que", "lte": "até",
             "gt": "maior que", "gte": "a partir de"}


def _f(key: str, kind: str = "text", cap=None, label: str = "", **more) -> dict:
    out = _field(key, kind, cap)
    if label:
        out["label"] = label
    out.update(more)
    return out


def _stage_fields() -> list[dict]:
    return [_f("title", cap=120), _f("description", cap=500), _f("done", "bool", label="Já concluído")]


def _clause_variants() -> list[dict]:
    """Um registro por fato de `quests.FACTS`, na ordem do motor."""
    from app.sim import outcomes, quests, story

    def op(names=quests.OPS) -> dict:
        return _f("op", label="Comparação", options=["", *names], option_labels=OP_LABELS)

    def num(label: str = "Valor") -> dict:
        return _f("value", "number", label=label)

    def card() -> dict:
        return _f("card_id", cap=80, label="Id do card")

    def state(names) -> dict:
        return _f("value", label="Estado", options=list(names))

    table = {
        "hp": ("Vida", [op(), num()]),
        "gold": ("Ouro", [op(), num()]),
        "san": ("Sanidade", [op(), num()]),
        "resource": ("Recurso", [_f("name", cap=40, label="Recurso", ref="resources"), op(), num()]),
        "item": ("Item na mochila", [_f("name", cap=80, label="Item"), op(),
                                     _f("qty", "number", label="Quantidade")]),
        "location": ("Local", [_f("title", cap=120, label="Título do local"),
                               _f("place", cap=80, label="Lugar da cena"),
                               _f("location_id", cap=80, label="Id do local"), card()]),
        "relation": ("Relação", [card(), _f("stat", label="Medida", options=["", *quests._RELATION_STATS]),
                                 _f("a", cap=80, label="NPC A"), _f("b", cap=80, label="NPC B"),
                                 _f("other_id", cap=80, label="Id do outro card"), op(), num()]),
        "outcome": ("Resultado do teste", [op(), _f("value", label="Faixa", options=list(outcomes.TIERS)),
                                           _f("kind", label="Tipo de teste", options=["", "skill", "attack"])]),
        "turn": ("Turno", [op(), num()]),
        "flag": ("Marca", [_f("name", cap=60, label="Marca"), op(), _f("value", "scalar", label="Valor")]),
        "quest": ("Estado de missão", [_f("quest_id", cap=80, label="Missão", ref="quests"),
                                       op(("eq", "ne")), state(quests.STATUSES)]),
        "event": ("Estado de evento", [_f("event_id", cap=80, label="Evento", ref="events"),
                                       op(("eq", "ne")), state(story.EVENT_STATUSES)]),
        "arc": ("Estado de arco", [_f("arc_id", cap=80, label="Arco", ref="arcs"),
                                   op(("eq", "ne")), state(story.ARC_STATUSES)]),
        "faction": ("Reputação com facção", [_f("faction_id", cap=80, label="Facção", ref="factions"),
                                             op(), num()]),
        "stage": ("Estágio de relação", [card(), op(), _f("value", cap=40, label="Estágio")]),
        "level": ("Nível", [op(), num()]),
        "party": ("Companheiro no grupo", [_f("name", cap=80, label="Companheiro"), card(),
                                           _f("value", "bool", label="Está no grupo", default=True)]),
        "ended": ("Aventura encerrada", [_f("value", label="Final", options=["", "win", "lose", "end"])]),
        "semantic": ("Condição narrativa", [_f("query", cap=1000, label="O que precisa acontecer"),
                                            _f("source", label="Onde procurar", options=["action", "story"])]),
        "npc_state": ("Estado de NPC", [_f("name", cap=80, label="Personagem"), card(),
                                        op(("eq", "ne")), state(quests.NPC_STATES)]),
        "foe_type": ("Tipo de inimigo", [_f("value", cap=60, label="Tipo de criatura"),
                                         _f("state", label="Situação", options=["engaged", "defeated"])]),
        "in_combat": ("Em combate", [_f("value", "bool", label="Em combate", default=True)]),
        "skill": ("Perícia", [_f("name", cap=40, label="Perícia"), op(), num()]),
        "attribute": ("Atributo", [_f("name", cap=40, label="Atributo"), op(), num()]),
        "xp": ("Experiência", [op(), num()]),
    }
    return [{"value": fact, "label": table.get(fact, (fact, []))[0], "fields": table.get(fact, (fact, []))[1]}
            for fact in quests.FACTS]


def _effect_variants() -> list[dict]:
    """Um registro por tipo de `quests.EFFECT_TYPES`, na ordem do motor."""
    from app import soundtrack
    from app.sim import quests, story

    def card() -> dict:
        return _f("card_id", cap=80, label="Id do card")

    def add(label: str = "Somar (negativo tira)") -> dict:
        return _f("delta", "number", label=label)

    def arc() -> dict:
        return _f("arc_id", cap=80, label="Arco", ref="arcs")

    table = {
        "quest": ("Mudar missão", [
            _f("quest_id", cap=80, label="Missão", ref="quests"),
            _f("status", label="Novo estado", options=["", *quests.STATUSES]),
            _f("stage_id", cap=80, label="Id do estágio"), _f("done", "bool", label="Estágio concluído"),
            _f("progress", "number", label="Progresso (valor)"),
            _f("progress_delta", "number", label="Progresso (somar)")]),
        "story": ("Instrução ao narrador", [_f("text", cap=quests.STORY_EFFECT_CHARS, label="Instrução")]),
        "flag": ("Marca", [_f("name", cap=60, label="Marca"), _f("value", "scalar", label="Valor"),
                           _f("delta", "number", label="Somar ao contador")]),
        "event_start": ("Iniciar evento", [_f("event_id", cap=80, label="Evento", ref="events")]),
        "quest_add": ("Criar missão", [
            _f("title", cap=120), _f("description", cap=2000),
            _f("status", options=["", *quests.STATUSES]), arc(),
            _f("stages", "rows", label="Estágios", max_rows=20, fields=_stage_fields())]),
        "arc_reveal": ("Revelar segredo de arco", [arc(), _f("index", "number", label="Qual segredo (0 é o primeiro)")]),
        "arc_status": ("Mudar arco", [arc(), _f("status", options=list(story.ARC_STATUSES))]),
        "faction": ("Reputação com facção", [_f("faction_id", cap=80, label="Facção", ref="factions"), add()]),
        "xp": ("Dar experiência", [_f("amount", "number", label="Quantidade")]),
        "item": ("Dar ou tirar item", [_f("name", cap=80, label="Item"),
                                       _f("qty", "number", label="Quantidade (negativa tira)")]),
        "resource": ("Mudar recurso", [_f("name", cap=40, label="Recurso", ref="resources"), add()]),
        "party_add": ("Entrar no grupo", [_f("name", cap=80, label="Companheiro"), card(),
                                          _f("band", label="Força", options=["", "weak", "normal", "tough"])]),
        "party_remove": ("Sair do grupo", [_f("name", cap=80, label="Companheiro"), card()]),
        "end_game": ("Encerrar a aventura", [_f("result", label="Final", options=["win", "lose", "end"]),
                                             _f("text", cap=300, label="Texto")]),
        "realm_reveal": ("Revelar reino", [_f("name", cap=80, label="Reino", ref="realms")]),
        "attribute": ("Mudar atributo", [_f("name", cap=40, label="Atributo"), add()]),
        "skill": ("Mudar perícia", [_f("name", cap=40, label="Perícia"), add()]),
        "location_move": ("Mover o grupo", [_f("title", cap=120, label="Título do local"), card(),
                                            _f("text", cap=300, label="Texto")]),
        "music": ("Trilha", [_f("track", cap=soundtrack.NAME_CHARS, label="Faixa (nome ou id)"),
                             _f("clear", "bool", label="Soltar a faixa fixa")]),
    }
    return [{"value": kind, "label": table.get(kind, (kind, []))[0], "fields": table.get(kind, (kind, []))[1]}
            for kind in quests.EFFECT_TYPES]


def _when(label: str = "Quando (todas as condições valem)") -> dict:
    return {"type": "rows", "label": label, "max_rows": 12, "variant_key": "fact", "variant_label": "Condição",
            "variants": _clause_variants()}


def _apply(label: str = "Efeitos") -> dict:
    # Efeito sem `type` é o de missão, como no normalizador.
    return {"type": "rows", "label": label, "max_rows": 8, "variant_key": "type", "variant_label": "Efeito",
            "default_variant": "quest", "variants": _effect_variants()}


def _details(key: str, name: str) -> dict:
    """O que um campo composto tem dentro."""
    if (key, name) in _FIELD_DETAILS:
        return _FIELD_DETAILS[(key, name)]
    if (key, name) == ("triggers", "when"):
        return _when()
    if (key, name) == ("triggers", "apply"):
        return _apply()
    if (key, name) == ("events", "on_complete"):
        return _apply("Ao terminar")
    if key != "quests":
        return {}
    if name == "stages":
        return {"type": "rows", "max_rows": 20, "fields": _stage_fields()}
    if name == "reward":
        return {"label": "Recompensa", "fields": [
            _f("gold", "number"),
            _f("items", "rows", max_rows=8, fields=[_f("name", cap=80, label="Item"), _f("qty", "number")])]}
    if name == "requires":
        return {"label": "Só depois de concluir", "ref": "quests", "max_rows": 8,
                "help": "Missões que precisam estar concluídas antes desta ficar disponível."}
    if name == "arc_id":
        return {"label": "Arco", "ref": "arcs"}
    if name == "triggers":
        return {"label": "Gatilhos desta missão", "max_rows": 12, "fields": [
            {"key": "when", **_when()}, {"key": "apply", **_apply()},
            _f("recurring", "bool", label="Repete")]}
    return {}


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
        fields += [dict(extra) for extra in _EXTRA_DICT_FIELDS.get(key, [])
                   if extra["key"] not in {field["key"] for field in fields}]
        out.update(kind="dict", fields=fields, open=True)
    else:
        # Chave que as tabelas do mundo ganharam e este arquivo ainda não descreve.
        out.update(kind="list" if isinstance(template, list) else "json",
                   fields=_example_fields(template) if isinstance(template, list) else [])
    if out["kind"] == "list":
        names = [field["key"] for field in out["fields"]]
        out["fields"] += [_field(*spec) for spec in _EXTRA_FIELDS.get(key, []) if spec[0] not in names]
        for field in out["fields"]:
            field.update(_details(key, field["key"]))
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
