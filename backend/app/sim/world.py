"""Configuração do mundo: padrões do motor por baixo do JSON do cenário.

Única porta de configuração das frentes do motor de mundo. Cada frente lê sua
seção com `section(sim, nome)`; o JSON do cenário fica copiado em
`sim_state["world"]` quando a aventura nasce (`install`), e o conteúdo dele
(facções, arcos, eventos, missões, gatilhos, flags) vira estado de jogo.

Formato do JSON (todas as chaves opcionais):

    narrator            instrução fixa do mundo ao narrador
    summary_focus       o que o resumo da memória não pode perder
    success_levels      {faixa: {name, prompt}} (ver outcomes.TIERS)
    relationship_stages [{name, min}] sobre o vínculo 0–100
    faction_stages      [{name, min}] sobre a reputação -100..100
    skill_settings      ver society.SKILL_DEFAULTS
    game_modes          [{id, name, description, instructions, npc_instructions, difficulty}]
    default_mode        id do modo inicial
    level_progression   ver progress.DEFAULTS (curva de XP, pontos, títulos)
    items, item_settings catálogo de itens e espaços de equipamento (gear.py)
    resources           [{name, max, initial, recharge, gain_per_level, usage}]
    traits, powers, trait_categories   traços, poderes com recarga (traits.py)
    location_settings, encounters      viagem e encontros (travel.py)
    death, end_game     morte permanente e finais (ending.py)
    premade_characters, character_creation   personagens prontos (premade.py)
    power_learning      {enabled, interval, max}: poderes aprendidos (learning.py)
    npc_types, regions  tipos de criatura e nível de NPC por região (creatures.py)
    realms              reinos conhecidos ou fechados (realms.py)
    combat              {xp_by_type, heal_mult, npc_daily_heal}: ajuste do combate (combat.py)
    attribute_names     {chave: nome | {name, short}} renomeia os atributos
    ask_narrator_prompt instrução do mundo para o "perguntar ao narrador" (fora da ficção)
    start_view          "cena": a aventura nova abre na visão cinematográfica ("historia": no feed)
    rules               "d20" ou "d100": liga o sistema de regras quando a aventura nasce
    map                 {start, links: [{from, to, travel_text, hidden}]} entre cards de local
    factions, arcs, events, quests, triggers   listas no formato das rotas /sim
    flags               {nome: valor}
    format_version      versão deste formato (world_ids.FORMAT_VERSION); `migrate` atualiza
    voyage_id           em cada linha: id estável do registro (ver world_ids.py)
    quest_guidance      orientação para missões criadas durante o jogo
    replacements        {termo: [substitutos]} de nomes que a narração troca
    voices              [{id, name, voice, speed, tags}] vozes do mundo (world_voices.py)
    start_setups        {id do início: {location, items, quests, mode}}
    ai_tasks            orientação por tarefa de IA
    random_names, archetypes, author_seeds, tips   material de autoria
    _unknown            chaves que o motor não conhece: guardadas, nunca lidas
"""

from __future__ import annotations

import copy
import re

DIFFICULTY = {
    "very easy": {"hp": 0.5, "dmg": 0.7},
    "easy": {"hp": 0.75, "dmg": 0.85},
    "medium": {"hp": 1.0, "dmg": 1.0},
    "hard": {"hp": 1.25, "dmg": 1.15},
    "very hard": {"hp": 1.5, "dmg": 1.3},
}
DEFAULT_MODES = (
    {
        "id": "padrao",
        "name": "Padrão",
        "description": "A aventura como o mundo foi pensado.",
        "instructions": "",
        "npc_instructions": "",
        "difficulty": "medium",
    },
    {
        "id": "historia",
        "name": "História",
        "description": "Foco em narrativa e relações; combate mais leve.",
        "instructions": "Priorize personagens, relações e descobertas. Falhas atrasam ou "
                        "complicam, mas raramente ferem gravemente.",
        "npc_instructions": "Inimigos preferem ameaçar, negociar ou recuar a lutar até a morte.",
        "difficulty": "easy",
    },
    {
        "id": "brutal",
        "name": "Brutal",
        "description": "O mundo não perdoa.",
        "instructions": "Recursos são escassos e erros custam caro. Não alivie consequências; "
                        "NPCs perseguem os próprios interesses sem favorecer o jogador.",
        "npc_instructions": "Inimigos lutam com inteligência: cercam, miram o mais fraco e não se rendem fácil.",
        "difficulty": "hard",
    },
)
_TABLE_KEYS = (
    "narrator", "summary_focus", "success_levels", "relationship_stages", "faction_stages",
    "skill_settings", "game_modes", "default_mode",
    "level_progression", "items", "item_settings", "resources", "traits", "powers",
    "trait_categories", "location_settings", "encounters", "death", "end_game",
    "premade_characters", "character_creation", "power_learning", "npc_types", "regions", "realms",
    "attribute_names", "shops", "image_loras",
    # Mundo vivo: clima, corpo (sede e fome), vida dos NPCs e fartura de comida.
    "climate", "survival", "life", "scarcity",
    # Tela de jogo: instrução do "perguntar ao narrador" e a visão em que a aventura abre.
    "ask_narrator_prompt", "start_view",
    # Ajuste do combate pelo autor: XP por porte ou tipo, cura (combat.normalize_settings).
    "combat",
    # Mídia: trilha (app/soundtrack.py) e vozes do mundo (app/world_voices.py).
    "music", "voices",
    # Instruções por tarefa da IA (app.sim.ai_tasks).
    "ai_tasks",
)
# Seções de personagem e viagem: (forma, normalizador de cada linha, limite).
_LIST_SECTIONS = {
    "shops": ("shops", "normalize", 40),
    "items": ("gear", "normalize_item", 200),
    "resources": ("gear", "normalize_resource", 8),
    "traits": ("traits", "normalize_trait", 80),
    "powers": ("traits", "normalize_power", 80),
    "trait_categories": ("traits", "normalize_category", 10),
    "encounters": ("travel", "normalize_encounter", 60),
    "premade_characters": ("premade", "normalize", 20),
    "npc_types": ("creatures", "normalize_type", 40),
    "regions": ("creatures", "normalize_region", 60),
    "realms": ("realms", "normalize_realm", 20),
}
_DICT_SECTIONS = ("level_progression", "item_settings", "location_settings", "death", "end_game",
                  "character_creation", "power_learning", "attribute_names", "survival", "life")
_CLIMATES = ("temperado", "tropical", "arido", "frio", "nenhum")
_SCARCITY = ("fartura", "normal", "escassez", "fome")
_CONTENT_KEYS = ("factions", "arcs", "events", "quests", "triggers", "flags")
# Só na criação da aventura (routes/adventures._install_world): não viram tabela.
_SETUP_KEYS = ("rules", "map", "mods")
# Formato e autoria (world_ids.py, voyage_creator.py). As de _RUNTIME_KEYS
# também são copiadas para a aventura ("voices" e "ai_tasks" já estão em _TABLE_KEYS).
_RUNTIME_KEYS = ("quest_guidance", "replacements")
_AUTHORING_KEYS = ("format_version", "_unknown", "start_setups", "random_names", "archetypes", "author_seeds", "tips")
KNOWN_KEYS = _TABLE_KEYS + _CONTENT_KEYS + _SETUP_KEYS + _RUNTIME_KEYS + _AUTHORING_KEYS
assert len(set(KNOWN_KEYS)) == len(KNOWN_KEYS), "chave de mundo repetida"
# Um mundo grande importado (200 itens, 120 gatilhos, 60 missões) passa de 120 mil.
MAX_CHARS = 1_000_000
START_VIEWS = ("cena", "historia")
_ID = re.compile(r"^[a-z0-9_-]{1,40}$")


MAX_LORAS = 4


def clean_loras(rows) -> list[dict]:
    """LoRAs de estilo do mundo: [{name, strength}], arquivo do ComfyUI.

    `trigger` são as palavras que o LoRA pede no prompt; `auto` marca o que a
    IA escolheu (lora_scout), para ela trocar só o dela na próxima escolha.
    """
    if not isinstance(rows, list) or len(rows) > MAX_LORAS:
        raise ValueError(f"lista de até {MAX_LORAS} LoRAs {{name, strength}}")
    out, seen = [], set()
    for row in rows:
        name = row.get("name") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name.strip() or len(name) > 200 \
                or any(ord(ch) < 32 for ch in name) or ".." in name:
            raise ValueError("cada LoRA precisa do nome do arquivo")
        strength = row.get("strength", 0.8)
        if type(strength) not in (int, float) or not 0 < strength <= 2:
            raise ValueError("strength entre 0 e 2")
        trigger = row.get("trigger")
        if trigger is not None and (not isinstance(trigger, str) or len(trigger) > 160
                                    or any(ord(ch) < 32 for ch in trigger)):
            raise ValueError("trigger: texto de até 160 caracteres")
        if name.strip() not in seen:
            seen.add(name.strip())
            item = {"name": name.strip(), "strength": round(float(strength), 2)}
            if trigger and trigger.strip():
                item["trigger"] = trigger.strip()
            if row.get("auto") is True:
                item["auto"] = True
            out.append(item)
    return out


def loras(sim: dict | None) -> list[dict]:
    try:
        return clean_loras(section(sim, "image_loras") or [])
    except ValueError:
        return []


def raw(sim: dict | None) -> dict:
    world = (sim or {}).get("world")
    return world if isinstance(world, dict) else {}


def section(sim: dict | None, name: str):
    """A seção crua do mundo, ou None. Quem lê aplica os próprios padrões."""
    return raw(sim).get(name)


def attribute_names(sim: dict | None) -> dict:
    """{chave: {name, short}} dos atributos renomeados pelo mundo."""
    raw_names = section(sim, "attribute_names")
    out = {}
    for key, value in (raw_names.items() if isinstance(raw_names, dict) else []):
        if not isinstance(key, str) or not re.fullmatch(r"[a-z_]{2,12}", key):
            continue
        if isinstance(value, str):
            name, short = value, ""
        elif isinstance(value, dict):
            name, short = value.get("name"), value.get("short")
        else:
            continue
        name = " ".join(name.split())[:30] if isinstance(name, str) else ""
        if not name:
            continue
        short = " ".join(short.split())[:6] if isinstance(short, str) and short.strip() else name[:3].upper()
        out[key] = {"name": name, "short": short}
    return out


def attribute_short(sim: dict | None, key: str) -> str:
    return (attribute_names(sim).get(key) or {}).get("short") or ""


# --- modos de jogo ---------------------------------------------------------

def modes(sim: dict | None) -> list[dict]:
    custom = section(sim, "game_modes")
    if isinstance(custom, list) and custom:
        return [row for row in custom if isinstance(row, dict) and row.get("id")]
    return [dict(row) for row in DEFAULT_MODES]


def mode(sim: dict | None) -> dict:
    rows = modes(sim)
    wanted = (sim or {}).get("mode") or section(sim, "default_mode") or rows[0]["id"]
    return next((row for row in rows if row["id"] == wanted), rows[0])


def multipliers(sim: dict | None) -> dict:
    return DIFFICULTY.get(mode(sim).get("difficulty") or "medium", DIFFICULTY["medium"])


def set_mode(sim: dict, mode_id: str) -> dict:
    from app.sim.quests import QuestError
    row = next((row for row in modes(sim) if row["id"] == mode_id), None)
    if row is None:
        raise QuestError("invalid_mode", f"modo desconhecido: {mode_id}")
    sim["mode"] = mode_id
    return row


def narrator_block(sim: dict | None) -> str:
    """Modo de jogo e instrução fixa do mundo, para o <lore>."""
    lines = []
    current = mode(sim)
    if current.get("instructions"):
        lines.append(f"[Modo de jogo: {current.get('name')}] {current['instructions']}")
    text = section(sim, "narrator")
    if isinstance(text, str) and text.strip():
        lines.append("[Regras deste mundo] " + " ".join(text.split()))
    return "\n".join(lines)


def summary_focus(sim: dict | None) -> str:
    text = section(sim, "summary_focus")
    return " ".join(text.split())[:1000] if isinstance(text, str) else ""


def task_instructions(sim: dict | None, task: str, *, block: bool = False) -> str:
    """Instrução do mundo para uma tarefa da IA ('story', 'dialogue', 'image.npc'...)."""
    from app.sim import ai_tasks
    return ai_tasks.instructions(sim, task, block=block)


# --- validação -------------------------------------------------------------

def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _stages(value, path: str, errors: list[str]) -> list[dict] | None:
    if not isinstance(value, list) or len(value) < 2 or len(value) > 12:
        errors.append(f"{path}: lista de 2 a 12 estágios {{name, min}}")
        return None
    out = []
    for i, row in enumerate(value):
        name = _text((row or {}).get("name") if isinstance(row, dict) else None, 40)
        low = row.get("min") if isinstance(row, dict) else None
        if not name or not isinstance(low, int) or isinstance(low, bool):
            errors.append(f"{path}[{i}]: precisa de name e min inteiro")
            continue
        out.append({"name": name, "min": low})
    return out


def _modes(value, errors: list[str]) -> list[dict] | None:
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        errors.append("game_modes: lista de 1 a 8 modos")
        return None
    out, seen = [], set()
    for i, row in enumerate(value):
        if not isinstance(row, dict):
            errors.append(f"game_modes[{i}]: modo inválido")
            continue
        mode_id = str(row.get("id") or "").strip().lower()
        if not _ID.match(mode_id) or mode_id in seen:
            errors.append(f"game_modes[{i}].id: use letras minúsculas, números, - ou _, sem repetir")
            continue
        difficulty = row.get("difficulty") or "medium"
        if difficulty not in DIFFICULTY:
            errors.append(f"game_modes[{i}].difficulty: use {', '.join(DIFFICULTY)}")
            continue
        name = _text(row.get("name"), 60)
        if not name:
            errors.append(f"game_modes[{i}].name: obrigatório")
            continue
        seen.add(mode_id)
        out.append({
            "id": mode_id,
            "name": name,
            "description": _text(row.get("description"), 300),
            "instructions": _text(row.get("instructions"), 4000),
            "npc_instructions": _text(row.get("npc_instructions"), 2000),
            "difficulty": difficulty,
            **({"permadeath": True} if row.get("permadeath") is True else {}),
            **({"ask_narrator_prompt": _text(row.get("ask_narrator_prompt"), 2000)}
               if _text(row.get("ask_narrator_prompt"), 2000) else {}),
            **({"voyage_id": row["voyage_id"]} if isinstance(row.get("voyage_id"), str) else {}),
        })
    return out


def validate(config) -> tuple[dict, list[str], list[str]]:
    """(config limpo, erros, avisos). Com erros, o config não deve ser salvo."""
    from app.sim import outcomes, quests, society, state, story
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(config, dict):
        return {}, ["o JSON do mundo precisa ser um objeto"], []
    clean: dict = {}
    for key in config:
        if key not in KNOWN_KEYS:
            # Uma regra só: o motor ignora, mas o texto do autor não se perde.
            clean.setdefault("_unknown", {})[key] = config[key]
            warnings.append(f"{key}: chave desconhecida, guardada em _unknown e ignorada pelo motor")
    for key, limit in (("narrator", 2000), ("summary_focus", 1000)):
        if key in config:
            if not isinstance(config[key], str):
                errors.append(f"{key}: precisa ser texto")
            else:
                if len(_text(config[key], 100_000)) > limit:
                    warnings.append(f"{key}: passou de {limit} caracteres, o resto é cortado")
                clean[key] = _text(config[key], limit)
    if "ask_narrator_prompt" in config:
        if not isinstance(config["ask_narrator_prompt"], str):
            errors.append("ask_narrator_prompt: precisa ser texto")
        else:
            clean["ask_narrator_prompt"] = _text(config["ask_narrator_prompt"], 800)
    if "start_view" in config:
        if config["start_view"] not in START_VIEWS:
            errors.append(f"start_view: use {' ou '.join(START_VIEWS)}")
        else:
            clean["start_view"] = config["start_view"]
    if "image_loras" in config:
        try:
            clean["image_loras"] = clean_loras(config["image_loras"])
        except ValueError as exc:
            errors.append(f"image_loras: {exc}")
    if "music" in config:
        from app import soundtrack
        clean["music"], music_errors = soundtrack.clean_world_music(config["music"])
        errors.extend(music_errors)
    if "voices" in config:
        from app import world_voices
        clean["voices"], voice_errors = world_voices.clean(config["voices"])
        errors.extend(voice_errors)
    if "ai_tasks" in config:
        from app.sim import ai_tasks
        clean["ai_tasks"], task_errors = ai_tasks.clean(config["ai_tasks"])
        errors.extend(task_errors)
    if "success_levels" in config:
        levels = config["success_levels"]
        if not isinstance(levels, dict):
            errors.append("success_levels: objeto {faixa: {name, prompt}}")
        else:
            clean["success_levels"] = {}
            for tier, row in levels.items():
                if tier not in outcomes.TIERS:
                    errors.append(f"success_levels.{tier}: faixa desconhecida ({', '.join(outcomes.TIERS)})")
                elif not isinstance(row, dict):
                    errors.append(f"success_levels.{tier}: objeto {{name, prompt}}")
                else:
                    clean["success_levels"][tier] = {
                        key: _text(row.get(key), 600) for key in ("name", "prompt") if _text(row.get(key), 600)
                    }
    for key in ("relationship_stages", "faction_stages"):
        if key in config:
            stages = _stages(config[key], key, errors)
            if stages is not None:
                clean[key] = stages
    if "skill_settings" in config:
        if not isinstance(config["skill_settings"], dict):
            errors.append("skill_settings: precisa ser objeto")
        else:
            clean["skill_settings"] = society.skill_settings({"world": {"skill_settings": config["skill_settings"]}})
    if "game_modes" in config:
        rows = _modes(config["game_modes"], errors)
        if rows is not None:
            clean["game_modes"] = rows
    if "default_mode" in config:
        known = {row["id"] for row in clean.get("game_modes") or DEFAULT_MODES}
        if not isinstance(config["default_mode"], str) or config["default_mode"] not in known:
            errors.append(f"default_mode: {config['default_mode']!r} não está em game_modes")
        else:
            clean["default_mode"] = config["default_mode"]
    _check_sections(config, clean, errors)
    shops = clean.get("shops") or []
    if len({state.fold(row["name"]) for row in shops}) != len(shops):
        errors.append("Nome repetido entre os comerciantes.")
    _check_setup(config, clean, errors)
    # Conteúdo: passa pelos mesmos normalizadores das rotas, num estado de rascunho.
    probe = state.empty()
    content = {
        "factions": (society.define_faction, 20),
        "arcs": (story.define_arc, 12),
        "events": (story.define_event, 40),
        "quests": (lambda sim, row: quests.create(sim, row), 60),
        "triggers": (lambda sim, row: quests.add_trigger(sim, row), 120),
    }
    for key, (fn, limit) in content.items():
        if key not in config:
            continue
        rows = config[key]
        if not isinstance(rows, list) or len(rows) > limit:
            errors.append(f"{key}: lista de até {limit} itens")
            continue
        clean[key] = []
        for i, row in enumerate(rows):
            try:
                fn(probe, copy.deepcopy(row))
                clean[key].append(row)
            except quests.QuestError as exc:
                errors.append(f"{key}[{i}]: {exc.message}")
            except (TypeError, ValueError, AttributeError) as exc:
                errors.append(f"{key}[{i}]: {exc}")
    if "flags" in config:
        flags = config["flags"]
        if not isinstance(flags, dict) or len(flags) > 100:
            errors.append("flags: objeto {nome: valor} com até 100 entradas")
        else:
            clean["flags"] = {}
            for name, value in flags.items():
                if not isinstance(value, (str, int, float, bool)):
                    errors.append(f"flags.{name}: valor precisa ser texto, número ou booleano")
                else:
                    clean["flags"][_text(name, 60)] = value
    _check_references(probe, warnings)
    _check_outcomes(config, clean, warnings)
    _check_authoring(config, clean, errors)
    return clean, errors, warnings


def _check_authoring(config: dict, clean: dict, errors: list[str]) -> None:
    """Versão do formato, material de autoria e o saco `_unknown`."""
    from app.sim import world_ids
    if "format_version" in config:
        version = config["format_version"]
        if type(version) is not int or not 1 <= version <= world_ids.FORMAT_VERSION:
            errors.append(f"format_version: este servidor lê até o formato {world_ids.FORMAT_VERSION}")
        else:
            clean["format_version"] = version
    if "_unknown" in config:
        if isinstance(config["_unknown"], dict):
            clean["_unknown"] = {**config["_unknown"], **clean.get("_unknown", {})}
        else:
            errors.append("_unknown: precisa ser objeto")
    if "quest_guidance" in config:
        if isinstance(config["quest_guidance"], str):
            clean["quest_guidance"] = config["quest_guidance"].strip()[:5000]
        else:
            errors.append("quest_guidance: precisa ser texto")
    if "replacements" in config:
        table = config["replacements"]
        if not isinstance(table, dict) or len(table) > 300 or not all(
                isinstance(term, str) and term.strip() and len(term) <= 80 and isinstance(options, list)
                and options and len(options) <= 50
                and all(isinstance(o, str) and o.strip() and len(o) <= 80 for o in options)
                for term, options in table.items()):
            errors.append("replacements: objeto {termo: [substitutos]} com textos de até 80 caracteres")
        else:
            clean["replacements"] = table
    for key in ("start_setups", "archetypes", "tips"):
        if key in config:
            if isinstance(config[key], dict):
                clean[key] = config[key]
            else:
                errors.append(f"{key}: precisa ser objeto")
    for key in ("random_names", "author_seeds"):
        if key in config:
            if isinstance(config[key], (dict, list)):
                clean[key] = config[key]
            else:
                errors.append(f"{key}: precisa ser objeto ou lista")
    # ai_tasks: a frente de IA por tarefa valida o conteúdo; aqui só a forma.
    if "ai_tasks" in config and "ai_tasks" not in clean:
        if isinstance(config["ai_tasks"], dict):
            clean["ai_tasks"] = config["ai_tasks"]
        else:
            errors.append("ai_tasks: precisa ser objeto {tarefa: texto}")


def migrate(config) -> tuple[dict, list[str]]:
    """(mundo no formato atual, notas do que mudou)."""
    from app.sim import world_ids
    return world_ids.migrate(config)


def ensure_ids(config: dict, cards: list | None = None) -> int:
    """Id estável de 8 caracteres em cada linha que ainda não tem."""
    from app.sim import world_ids
    return world_ids.ensure_ids(config, cards)


def _check_outcomes(config: dict, clean: dict, warnings: list[str]) -> None:
    """Condição de desfecho com nome que nenhuma faixa tem nunca dispara."""
    from app.sim import outcomes
    probe = {"world": {"success_levels": clean.get("success_levels") or {}}}
    rows = config.get("triggers") if isinstance(config.get("triggers"), list) else []
    for i, trigger in enumerate(rows):
        when = trigger.get("when") if isinstance(trigger, dict) else None
        for clause in when if isinstance(when, list) else []:
            if not isinstance(clause, dict) or clause.get("fact") != "outcome":
                continue
            value = clause.get("value")
            if value not in (None, "") and not outcomes.resolve_name(probe, str(value)):
                warnings.append(f"triggers[{i}]: desfecho desconhecido: {value}")


def _check_setup(config: dict, clean: dict, errors: list[str]) -> None:
    if "mods" in config:
        from app import mods as mod_catalog
        try:
            clean["mods"] = mod_catalog.clean_world_mods(config["mods"])
        except ValueError as exc:
            errors.append(f"mods: {exc}")
    if "rules" in config:
        if config["rules"] not in ("", "d20", "d100"):
            errors.append("rules: use \"d20\", \"d100\" ou \"\"")
        else:
            clean["rules"] = config["rules"]
    if "map" not in config:
        return
    raw_map = config["map"]
    if not isinstance(raw_map, dict):
        errors.append("map: precisa ser objeto {start, links}")
        return
    links = raw_map.get("links", [])
    if not isinstance(links, list) or len(links) > 200:
        errors.append("map.links: lista de até 200 rotas")
        return
    good = []
    for i, link in enumerate(links):
        if not isinstance(link, dict) or not _text(link.get("from"), 80) or not _text(link.get("to"), 80):
            errors.append(f"map.links[{i}]: precisa de from e to (títulos de cards de local)")
            continue
        good.append({
            "from": _text(link["from"], 80), "to": _text(link["to"], 80),
            "travel_text": _text(link.get("travel_text"), 300),
            "hidden": link.get("hidden") is True,
            "one_way": link.get("one_way") is True,
            # Id do card (sheet.voyage_id): vale mais que o título ao instalar.
            **{key: link[key] for key in ("from_id", "to_id") if isinstance(link.get(key), str) and link[key]},
        })
    start = raw_map.get("start")
    if start is not None and not isinstance(start, str):
        errors.append("map.start: título de um card de local")
    clean["map"] = {"start": _text(start, 80) if isinstance(start, str) else "", "links": good}
    if isinstance(raw_map.get("start_id"), str) and raw_map["start_id"]:
        clean["map"]["start_id"] = raw_map["start_id"]


def _start_traits(config: dict) -> list[dict]:
    from app.sim import premade
    return premade.start_traits(config)


def summary(config: dict | None) -> dict:
    """O que um mundo traz, para a galeria. Sem segredos: arcos e gatilhos só
    entram como contagem; personagens prontos e classes com nome e descrição."""
    config = config if isinstance(config, dict) else {}

    def names(key: str, limit: int = 12, field: str = "name") -> list[str]:
        rows = config.get(key)
        return [_text(row.get(field), 60) for row in rows if isinstance(row, dict) and _text(row.get(field), 60)][
            :limit] if isinstance(rows, list) else []

    def count(key: str) -> int:
        rows = config.get(key)
        return len(rows) if isinstance(rows, (list, dict)) else 0

    premade = [
        {"name": _text(row.get("name"), 80), "description": _text(row.get("description"), 200)}
        for row in config.get("premade_characters") or [] if isinstance(row, dict) and _text(row.get("name"), 80)
    ][:20] if isinstance(config.get("premade_characters"), list) else []
    death = config.get("death") if isinstance(config.get("death"), dict) else {}
    modes_rows = config.get("game_modes") if isinstance(config.get("game_modes"), list) else []
    return {
        "rules": config.get("rules") if config.get("rules") in ("d20", "d100") else "",
        "premade": premade,
        "custom_allowed": (config.get("character_creation") or {}).get("custom_allowed", True),
        "mode_options": [{"id": row["id"], "name": row.get("name") or row["id"]}
                         for row in modes({"world": config})],
        "classes": names("traits"),
        "start_traits": _start_traits(config),
        "powers": count("powers"),
        "items": count("items"),
        "creatures": names("npc_types"),
        "regions": names("regions"),
        "realms": names("realms"),
        "encounters": count("encounters"),
        "factions": names("factions"),
        "quests": count("quests"),
        "arcs": count("arcs"),
        "triggers": count("triggers"),
        "mods": names("mods", 20, "title"),
        "modes": [_text(row.get("name"), 40) for row in modes_rows if isinstance(row, dict) and row.get("name")][:6],
        "permadeath": death.get("permadeath") is True,
        "places": len({*(link.get("from") for link in ((config.get("map") or {}).get("links") or [])
                          if isinstance(link, dict)),
                       *(link.get("to") for link in ((config.get("map") or {}).get("links") or [])
                         if isinstance(link, dict))} - {None})
        if isinstance(config.get("map"), dict) else 0,
    }


def _check_sections(config: dict, clean: dict, errors: list[str]) -> None:
    import importlib
    from app.sim import quests
    for key, (module, fn_name, limit) in _LIST_SECTIONS.items():
        if key not in config:
            continue
        rows = config[key]
        if not isinstance(rows, list) or len(rows) > limit:
            errors.append(f"{key}: lista de até {limit} itens")
            continue
        fn = getattr(importlib.import_module(f"app.sim.{module}"), fn_name)
        good = []
        for i, row in enumerate(rows):
            try:
                fn(copy.deepcopy(row))
                good.append(row)
            except quests.QuestError as exc:
                errors.append(f"{key}[{i}]: {exc.message}")
            except (TypeError, ValueError, AttributeError) as exc:
                errors.append(f"{key}[{i}]: formato inválido ({exc})")
        clean[key] = good
    for key in _DICT_SECTIONS:
        if key in config:
            if isinstance(config[key], dict):
                clean[key] = config[key]
            else:
                errors.append(f"{key}: precisa ser objeto")
    for key, allowed in (("climate", _CLIMATES), ("scarcity", _SCARCITY)):
        if key not in config:
            continue
        value = config[key].strip().casefold() if isinstance(config[key], str) else None
        if value in allowed:
            clean[key] = value
        else:
            errors.append(f"{key}: use {', '.join(allowed)}")
    if "combat" in config:
        from app.sim import combat
        try:
            clean["combat"] = combat.normalize_settings(config["combat"])
        except quests.QuestError as exc:
            errors.append(exc.message)
    death = config.get("death")
    if isinstance(death, dict) and "permadeath" in death and not isinstance(death["permadeath"], bool):
        errors.append("death.permadeath: true ou false")
    if isinstance(death, dict) and "dying_turns" in death:
        # Turnos para socorrer quem caiu (vitality.dying_turns); 0 desliga a contagem.
        turns = death["dying_turns"]
        if isinstance(turns, bool) or not isinstance(turns, int) or not 0 <= turns <= 10:
            errors.append("death.dying_turns: número inteiro de 0 a 10")
    ending = config.get("end_game")
    if isinstance(ending, dict):
        for result in ending:
            if result not in ("win", "lose", "end"):
                errors.append(f"end_game.{result}: use win, lose ou end")


def _check_references(probe: dict, warnings: list[str]) -> None:
    """Ids citados em gatilhos e eventos que o próprio mundo não define."""
    events = set((probe.get("events") or {}))
    arcs = set((probe.get("arcs") or {}))
    factions = set((probe.get("factions") or {}))
    effects = []
    for trigger in probe.get("triggers") or []:
        effects.extend(trigger.get("apply") or [])
    for event in (probe.get("events") or {}).values():
        effects.extend(event.get("on_complete") or [])
    for effect in effects:
        kind = effect.get("type")
        if kind == "event_start" and effect.get("event_id") not in events:
            warnings.append(f"evento citado e não definido: {effect.get('event_id')}")
        if kind in ("arc_reveal", "arc_status") and effect.get("arc_id") not in arcs:
            warnings.append(f"arco citado e não definido: {effect.get('arc_id')}")
        if kind == "faction" and effect.get("faction_id") not in factions:
            warnings.append(f"facção citada e não definida: {effect.get('faction_id')}")


# --- instalação ------------------------------------------------------------

def install(sim: dict, config: dict) -> list[str]:
    """Copia as tabelas para `sim["world"]` e cria o conteúdo que ainda não existe.

    Reaplicar o mesmo mundo não duplica: facção, arco e evento com id já
    presente ficam como estão; missão com o mesmo título também.
    """
    from app.sim import quests, society, state, story
    clean, errors, _warnings = validate(migrate(config)[0])
    if errors:
        raise quests.QuestError("invalid_world", "; ".join(errors[:5]))
    sim["world"] = {**raw(sim), **{key: clean[key] for key in _TABLE_KEYS + _RUNTIME_KEYS if key in clean}}
    if clean.get("rules") and not sim.get("pack"):
        sim["pack"] = clean["rules"]
    notes = []
    for row in clean.get("factions") or []:
        probe = society.normalize_faction(copy.deepcopy(row), set())
        if probe["id"] not in society.factions_of(sim):
            society.define_faction(sim, row)
            notes.append(f"Facção: {probe['name']}")
    for row in clean.get("arcs") or []:
        probe = story.normalize_arc(copy.deepcopy(row), set())
        if probe["id"] not in story.arcs_of(sim):
            story.define_arc(sim, row)
            notes.append(f"Arco: {probe['title']}")
    for row in clean.get("events") or []:
        probe = story.normalize_event(copy.deepcopy(row), set())
        if probe["id"] not in story.events_of(sim):
            story.define_event(sim, row)
    titles = {state.fold(q.get("title") or "") for q in quests.quests_of(sim) if isinstance(q, dict)}
    for row in clean.get("quests") or []:
        if state.fold(row.get("title") or "") not in titles:
            quests.create(sim, copy.deepcopy(row))
    def shape(trigger: dict) -> tuple:
        return (repr(trigger.get("when")), repr(trigger.get("apply")))

    existing = [t for t in quests.triggers_of(sim) if isinstance(t, dict)]
    trigger_ids = {t.get("id") for t in existing}
    shapes = {shape(t) for t in existing}
    # Rascunho com as missões já criadas: gatilho que cita uma missão normaliza.
    probe = {**state.empty(), "quests": copy.deepcopy(quests.quests_of(sim))}
    for row in clean.get("triggers") or []:
        if row.get("id") and row["id"] in trigger_ids:
            continue
        # Sem id, compara já normalizado: o mesmo gatilho reaplicado não duplica.
        normalized = quests.add_trigger(probe, copy.deepcopy(row))
        if not row.get("id") and shape(normalized) in shapes:
            continue
        added = quests.add_trigger(sim, copy.deepcopy(row))
        shapes.add(shape(added))
    for name, value in (clean.get("flags") or {}).items():
        story.flags_of(sim).setdefault(name, value)
    if not sim.get("mode") or sim["mode"] not in {row["id"] for row in modes(sim)}:
        sim["mode"] = mode({"world": sim["world"]})["id"]
    return notes


TEMPLATE = {
    "narrator": "Magia cobra um preço em memórias. Ninguém fala o nome do Rei Afogado.",
    "summary_focus": "Quem deve favores a quem, e cada memória que o jogador perdeu para a magia.",
    "default_mode": "padrao",
    "success_levels": {
        "mixed": {"name": "Sucesso com preço", "prompt": "Funciona, mas a magia leva uma lembrança."}
    },
    "factions": [
        {"id": "guarda", "name": "Guarda do Porto", "description": "Mantém a ordem e cobra pedágio.",
         "members": ["Capitã Ilsa"]}
    ],
    "arcs": [
        {"id": "sino", "title": "O sino afogado", "theme": "A maré responde a algo sob o porto.",
         "min_quests": 1, "conclusion": "O sino silencia, ou o santuário desperta.",
         "secrets": ["A Capitã Ilsa abafa o sino há anos.", "O sino é uma prisão."]}
    ],
    "events": [
        {"id": "mensageiro", "title": "O mensageiro ferido", "target_turns": 2,
         "beats": "Um mensageiro ensanguentado cai aos pés do jogador e entrega uma carta selada.",
         "on_complete": [{"type": "quest_add", "title": "Entregar a carta", "arc_id": "sino"}]}
    ],
    "triggers": [
        {"id": "abertura", "when": [{"fact": "turn", "value": 3}],
         "apply": [{"type": "event_start", "event_id": "mensageiro"}]},
        {"id": "pista", "when": [{"fact": "outcome", "op": "gte", "value": "great_success"}],
         "apply": [{"type": "arc_reveal", "arc_id": "sino"}]},
        {"id": "final", "when": [{"fact": "arc", "arc_id": "sino", "value": "concluded"}],
         "apply": [{"type": "xp", "amount": 300}, {"type": "end_game", "result": "win"}]}
    ],
    "level_progression": {
        "quest_xp": 120, "discovery_xp": 30,
        "titles": [{"level": 3, "title": "Conhecido no cais"}, {"level": 6, "title": "Guardião da maré"}]
    },
    "resources": [
        {"name": "Mana", "max": 10, "recharge": 1, "gain_per_level": 2,
         "usage": "Cada feitiço custa Mana; sem Mana, a magia falha ou cobra uma lembrança."}
    ],
    "items": [
        {"name": "Amuleto da maré", "category": "accessory", "slot": "acessório",
         "bonuses": [{"type": "resource_max", "target": "Mana", "value": 3}],
         "description": "Concha presa num cordão, sempre úmida."},
        {"name": "Carta selada", "category": "readable",
         "text": "Ilsa, o sino voltou a tocar. Não deixe que ouçam."}
    ],
    "trait_categories": [{"id": "origem", "name": "Origem", "start": 1}],
    "traits": [
        {"name": "Filho do cais", "category": "origem", "narrative": "Conhece cada beco do porto.",
         "skills": {"Furtividade": 2}, "powers": ["Sumir na multidão"]},
        {"name": "Aprendiz da maré", "category": "origem", "narrative": "Ouve a água falar.",
         "attributes": {"wis": 1}, "items": [{"name": "Amuleto da maré"}], "powers": ["Chamado da maré"]}
    ],
    "powers": [
        {"name": "Sumir na multidão", "bonus": 3, "cooldown": 4, "kinds": ["skill"]},
        {"name": "Chamado da maré", "bonus": 2, "damage": "2d6", "cooldown": 2, "kinds": ["attack"],
         "cost": {"resource": "Mana", "amount": 3}}
    ],
    "encounters": [
        {"name": "Contrabandistas", "hostile": True, "toughness": "weak",
         "description": "Três homens com caixas molhadas não querem testemunhas."},
        {"name": "Velha do sino", "description": "Uma velha cega cantarola a melodia do sino."}
    ],
    "location_settings": {"encounter_chance": 0.2},
    "premade_characters": [
        {"name": "Ilsa do Cais", "description": "Contrabandista que ouve o sino.",
         "backstory": "Cresceu entre redes e caixas molhadas; deve favores a metade do porto.",
         "traits": ["Filho do cais"], "attributes": {"dex": 15, "cha": 13},
         "items": [{"name": "Carta selada"}]}
    ],
    "npc_types": [
        {"name": "Afogado", "description": "Morto que a maré devolveu.",
         "resistances": ["físico"], "vulnerabilities": ["fogo"], "immunities": ["veneno"]}
    ],
    "regions": [{"name": "Porto", "npc_level": [1, 3]}],
    "realms": [{"name": "Reino Submerso", "known": False,
                "description": "O que existe abaixo da maré."}],
    "attribute_names": {"wis": {"name": "Maré", "short": "MAR"}},
    "death": {"permadeath": False,
              "instructions": "O jogador não morre: a maré o devolve à praia, sem uma lembrança."},
    "end_game": {"win": {"instructions": "O sino silencia. Mostre o porto em paz e o preço pago."}},
}
