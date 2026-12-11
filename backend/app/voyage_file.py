"""Importa um arquivo JSON de mundo do Voyage (V38) sem chave e sem rede.

É o caminho único de importação de um documento V38: o arquivo local e a
Creator API passam por `build` (prévia) e `create` (grava). Nada que dê para
cortar recusa o mundo: listas acima do limite são cortadas e linhas inválidas
ficam de fora, com um aviso por seção. O relatório diz o que entra, o que fica
só no documento guardado, avisos e erros. O documento original é guardado
inteiro (`scenario_sources`) para exportar de volta. O cenário criado é novo,
do usuário que importou, e nunca sobrescreve outro.
"""
from __future__ import annotations

import json
from collections import Counter

from app import db, scenario_store, voyage_creator, voyage_version
from app.errors import GameError
from app.sim import world, world_ids

MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ERRORS = 20
_MAX_STARTS = 30
_START_TITLE, _START_TEXT = 200, 50000
_TITLE = 200  # ScenarioUpdate.title: o editor precisa conseguir salvar

# Seções nativas contadas no resumo, com o rótulo que a tela mostra.
_CONFIG_LISTS = ("quests", "triggers", "items", "premade_characters", "factions", "game_modes",
                 "traits", "trait_categories", "powers", "regions", "realms", "npc_types", "resources",
                 "arcs", "events", "encounters", "voices")
_CONFIG_FLAGS = ("item_settings", "death", "narrator", "character_creation", "success_levels",
                 "relationship_stages", "skill_settings", "level_progression", "end_game",
                 "location_settings", "attribute_names", "quest_guidance", "replacements", "ai_tasks",
                 "map", "start_setups", "random_names", "archetypes", "author_seeds", "tips")
# Quando o mundo passa do limite de gravação, estas seções saem primeiro (nesta
# ordem): continuam no documento guardado e não mudam as regras do jogo.
_TRIM_ORDER = ("_unknown", "random_names", "archetypes", "author_seeds", "tips", "ai_tasks",
               "replacements", "voices")


def unwrap(raw) -> tuple[dict | None, list[str]]:
    """Aceita {data:{world}}, {world:{initialGameState}}, {initialGameState} ou {entities}."""
    if not isinstance(raw, dict):
        return None, ["O arquivo precisa ser um objeto JSON."]
    engine = voyage_version.read(raw)
    if isinstance(raw.get("data"), dict) and "world" in raw["data"]:
        raw = raw["data"]
    if isinstance(raw.get("world"), dict):
        source = raw["world"]
    elif "initialGameState" in raw:
        source = raw
    elif "entities" in raw:
        source = {"initialGameState": raw}
    else:
        return None, ["Não encontrei world.initialGameState nem initialGameState neste arquivo."]
    state = source.get("initialGameState")
    if not isinstance(state, dict):
        return None, ["initialGameState precisa ser um objeto."]
    # Mundo antigo: as listas do topo viram entidades, só nesta leitura.
    state, engine["converted"] = voyage_version.upgrade(state)
    entities = state.get("entities", {})
    errors = []
    if not isinstance(entities, dict):
        errors.append("initialGameState.entities precisa ser um objeto {id: entidade}.")
        entities = {}
    for entity_id, entity in entities.items():
        if not isinstance(entity, dict) or not isinstance(entity.get("components"), dict):
            errors.append(f"entities.{entity_id}: falta o objeto components.")
        if len(errors) >= MAX_ERRORS:
            break
    for key in ("storySettings", "characterCreationSettings", "itemSettings"):
        if key in state and not isinstance(state[key], dict):
            errors.append(f"initialGameState.{key} precisa ser um objeto.")
    title = source.get("title")
    title = " ".join(title.split())[:_TITLE] if isinstance(title, str) else ""
    description = source.get("description") if isinstance(source.get("description"), str) else ""
    tags = [t[:40] for t in source.get("tags") or [] if isinstance(t, str) and t.strip()][:20] \
        if isinstance(source.get("tags"), list) else []
    world_doc = {**source, "title": title or "Mundo importado", "description": description,
                 "tags": tags, "initialGameState": state}
    return {"world": world_doc, "engine": engine}, errors


def _ignored(state: dict) -> list[str]:
    out = [key for key in state if key not in voyage_creator.READ_SECTIONS]
    story = state.get("storySettings")
    if isinstance(story, dict):
        out += [f"storySettings.{key}" for key in story if key not in voyage_creator.READ_STORY_SETTINGS]
    tasks = state.get("aiInstructions")
    if isinstance(tasks, dict):
        out += [f"aiInstructions.{key}" for key in tasks
                if key not in voyage_creator.AI_TASKS and key != "imagePromptConfiguration"]
    return sorted(out)


def _fit_size(clean: dict, warnings: list[str]) -> int:
    """Tira seções de autoria até o mundo caber no limite de gravação."""
    size = len(json.dumps(clean, ensure_ascii=False))
    for key in _TRIM_ORDER:
        if size <= world.MAX_CHARS:
            break
        if key in clean:
            del clean[key]
            warnings.append(f"{key}: ficou só no documento guardado, para o mundo caber no limite de gravação.")
            size = len(json.dumps(clean, ensure_ascii=False))
    return size


def _sections(found: dict, scenario: dict, clean: dict) -> list[dict]:
    """Uma linha por seção: quantos registros o arquivo tem e quantos entraram."""
    totals: Counter = Counter()
    for kind, n in found.items():
        totals[voyage_creator.SECTION_OF.get(kind, kind)] += n
    cards = Counter("story_cards." + card["type"] for card in scenario["story_cards"])
    out = []
    for key, n in sorted(totals.items()):
        if key.startswith("story_cards."):
            kept = cards.get(key, 0)
        elif key == "story_starts":
            kept = len(scenario["story_starts"])
        else:
            kept = len(clean[key]) if isinstance(clean.get(key), list) else 0
        out.append({"key": key, "found": n, "kept": min(kept, n), "dropped": max(0, n - kept)})
    return out


def _duplicates(scenario: dict, config: dict) -> list[str]:
    notes = []
    groups: dict[tuple, list[dict]] = {}
    for card in scenario["story_cards"]:
        groups.setdefault((card["type"], card["title"].casefold()), []).append(card)
    for (kind, _), same in sorted(groups.items()):
        if len(same) > 1:
            ids = ", ".join(c["sheet"]["voyage_id"] for c in same)
            notes.append(f"{len(same)} fichas '{same[0]['title']}' ({kind}) ficam separadas pelo ID: {ids}.")
    for section, label in (("items", "itens"), ("premade_characters", "personagens prontos")):
        names = Counter(str(row.get("name", "")).casefold() for row in config.get(section) or [])
        for name, n in names.items():
            if n > 1:
                notes.append(f"{n} {label} com o nome '{name}': gatilhos por nome usam o primeiro.")
    starts = Counter(s["title"].casefold() for s in scenario["story_starts"])
    notes += [f"{n} inícios chamados '{t}'." for t, n in starts.items() if n > 1]
    return notes


def _fit_starts(starts: list[dict], warnings: list[str]) -> list[dict]:
    if len(starts) > _MAX_STARTS:
        warnings.append(f"{len(starts)} inícios: só os {_MAX_STARTS} primeiros entram.")
        starts = starts[:_MAX_STARTS]
    out, seen = [], set()
    for row in starts:
        title, text = row["title"].strip(), row["text"]
        if not isinstance(text, str) or not text.strip():
            warnings.append(f"Início '{title[:60]}' sem texto válido ficou de fora.")
            continue
        text = text.strip()
        if len(title) > _START_TITLE or len(text) > _START_TEXT:
            warnings.append(f"Início '{title[:60]}' foi encurtado ao limite local.")
        start_id = str(row["id"])[:80]
        if start_id in seen:
            start_id = ""  # o banco gera uma ID nova em vez de recusar a repetida
        seen.add(start_id)
        out.append({"id": start_id, "title": title[:_START_TITLE], "text": text[:_START_TEXT]})
    return out


def _unique_title(conn, owner: str, title: str) -> str:
    taken = {row[0].casefold() for row in conn.execute("SELECT title FROM scenarios WHERE owner=?", (owner,))}
    if title.casefold() not in taken:
        return title
    n = 2
    while True:
        suffix = f" ({n})"
        candidate = title[:_TITLE - len(suffix)] + suffix
        if candidate.casefold() not in taken:
            return candidate
        n += 1


def _convert(document: dict, warnings: list[str], errors: list[str], *, extension: bool = True):
    """Documento já desembrulhado -> (cenário, mundo convertido, mundo limpo, relatório, tamanho).

    Sem banco e sem acaso: a exportação refaz esta conta sobre o documento
    guardado para saber o que o autor mudou depois. `extension=False` lê só a
    parte V38, sem o bloco de seções próprias (voyage_extension.py).
    """
    scenario, config, converted = voyage_creator.convert_report(document)
    engine = document.get("engine")
    if engine:
        # Versão mais nova, mais antiga ou não declarada: avisa, nunca recusa.
        warnings += voyage_version.warnings(engine, engine.get("converted") or {})
    warnings += converted["notes"]
    scenario["story_starts"] = _fit_starts(scenario["story_starts"], warnings)
    kept_starts = {start["id"] for start in scenario["story_starts"]}
    if config.get("start_setups"):
        config["start_setups"] = {key: value for key, value in config["start_setups"].items() if key in kept_starts}
    # Nada que dê para cortar recusa o mundo: lista acima do limite e linha inválida saem com aviso.
    config, trimmed = world_ids.fit_lists(config)
    warnings += trimmed
    clean, problems, notes = world.validate(config)
    errors += [f"Regras do mundo: {p}" for p in problems[:MAX_ERRORS]]
    warnings += notes
    quest_ids = {quest["id"] for quest in clean.get("quests") or []}
    for setup in (clean.get("start_setups") or {}).values():
        if setup.get("quests"):
            setup["quests"] = [quest for quest in setup["quests"] if quest in quest_ids]
    clean["format_version"] = world_ids.FORMAT_VERSION
    world_ids.ensure_ids(clean, scenario["story_cards"])
    block = document["world"]["initialGameState"].get(voyage_creator.EXTENSION_KEY)
    if extension and block is not None:
        clean = _with_extension(block, scenario, clean, converted, warnings, errors)
    size = _fit_size(clean, warnings)
    if size > world.MAX_CHARS:
        errors.append(f"O mundo convertido tem {size} caracteres; o limite de gravação é {world.MAX_CHARS}.")
    return scenario, config, clean, converted, size


def _with_extension(block, scenario: dict, clean: dict, converted: dict, warnings: list[str],
                    errors: list[str]) -> dict:
    """O mundo com as seções próprias do bloco por cima, validado de novo."""
    from app import voyage_extension
    result = voyage_extension.apply(block, scenario, clean, warnings)
    if result is None:
        return clean
    merged, applied = result
    # O bloco vem de um arquivo: passa pelos mesmos cortes e pela mesma validação.
    merged, trimmed = world_ids.fit_lists(merged)
    warnings += trimmed
    _clean, problems, notes = world.validate(merged)
    errors += [f"Regras do mundo: {p}" for p in problems[:MAX_ERRORS]]
    warnings += [note for note in notes if note not in warnings]
    world_ids.ensure_card_ids(scenario["story_cards"])
    world_ids.ensure_ids(merged, scenario["story_cards"])
    converted["extension"] = applied
    return merged


def baseline(raw, *, extension: bool = True) -> tuple[dict, dict] | None:
    """(cenário, mundo) como a importação os gravou a partir de `raw`.

    `extension=False` lê só a parte V38, sem o bloco de seções próprias: é
    contra essa leitura que a exportação decide o que o bloco precisa levar.
    """
    document, errors = unwrap(raw)
    if document is None or errors:
        return None
    try:
        scenario, _config, clean, _converted, _size = _convert(document, [], errors, extension=extension)
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return (scenario, clean) if not errors else None


def build(conn, owner: str, raw) -> dict:
    """Relatório completo; `ok` diz se dá para criar. Não grava nada."""
    report = {"ok": False, "title": "", "final_title": "", "preserved": {}, "skipped": {},
              "ignored_sections": [], "duplicates": [], "warnings": [], "errors": []}
    document, errors = unwrap(raw)
    report["errors"] += errors
    if document is None or errors:
        return report
    try:
        scenario, config, clean, converted, size = _convert(document, report["warnings"], report["errors"])
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        report["errors"].append(f"Formato inesperado no mundo: {type(exc).__name__} {exc}"[:300])
        return report
    skipped = converted["skipped"]
    warnings = report["warnings"]
    by_type = Counter(card["type"] for card in scenario["story_cards"])
    preserved = {"story_cards." + kind: n for kind, n in sorted(by_type.items())}
    preserved["story_starts"] = len(scenario["story_starts"])
    for key in _CONFIG_LISTS:
        if clean.get(key):
            preserved[key] = len(clean[key])
    preserved.update({key: 1 for key in _CONFIG_FLAGS if clean.get(key)})
    if scenario.get("plot_essentials"):
        preserved["plot_essentials"] = 1
    state = document["world"]["initialGameState"]
    title = document["world"]["title"]
    report.update(title=title, final_title=_unique_title(conn, owner, title), preserved=preserved,
                  skipped=skipped, ignored_sections=_ignored(state),
                  sections=_sections(converted["found"], scenario, clean),
                  dropped_triggers=converted["dropped_triggers"][:200],
                  partial_triggers=converted["partial_triggers"][:200],
                  size={"chars": size, "limit": world.MAX_CHARS},
                  source={"format": "voyage-v38", "engine_version": document["engine"]["label"],
                          "version_status": document["engine"]["status"]},
                  duplicates=_duplicates(scenario, config),
                  extension=converted.get("extension"),
                  ok=not report["errors"], voyage_ids={
                      "cards": sum(1 for c in scenario["story_cards"] if c.get("sheet", {}).get("voyage_id")),
                      "starts": len(scenario["story_starts"])})
    if report["final_title"] != title:
        warnings.append(f"Você já tem um cenário '{title}'; o novo se chamará '{report['final_title']}'.")
    report["_scenario"], report["_config"], report["_document"] = scenario, clean, raw
    return report


def public(report: dict) -> dict:
    return {k: v for k, v in report.items() if not k.startswith("_")}


def create(conn, owner: str, raw) -> dict:
    """Cria um cenário novo e editável. Recusa com a lista de erros se houver algum."""
    report = build(conn, owner, raw)
    if not report["ok"]:
        raise GameError(422, "invalid_world_file", "; ".join(report["errors"][:8]) or "Arquivo inválido.")
    # Duas confirmações concorrentes devem produzir títulos distintos.
    conn.execute("BEGIN IMMEDIATE")
    report["final_title"] = _unique_title(conn, owner, report["title"])
    fields = dict(report["_scenario"], title=report["final_title"])
    # Mundo feito aqui, exportado e trazido de volta: não ganha a etiqueta de importado do Voyage.
    if (report.get("extension") or {}).get("origin") != "native":
        fields["tags"] = list(dict.fromkeys([*fields.get("tags", []), "Voyage"]))
    try:
        scenario = db.insert_scenario(conn, owner=owner, **fields)
    except ValueError as exc:
        raise GameError(422, "invalid_world_file", str(exc)) from exc
    db.set_scenario_world(conn, scenario["id"], report["_config"])
    # O documento como veio: exportar de volta sobrepõe as edições a ele.
    scenario_store.save_source(conn, scenario["id"], report["_document"])
    scenario_store.record(conn, scenario["id"], owner)
    return {"id": scenario["id"], **public(report)}
