"""O esquema V38 reconstruído das respostas do validador, o conferidor local e o que a exportação escreve."""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest

from app import starter_worlds, voyage_export, voyage_file, voyage_schema
from app.sim import world_ids
from voyage_samples import legacy_world, rich_world

ROOT = Path(__file__).resolve().parents[1]
STARTERS = starter_worlds.load_all()


def state_of(document) -> dict:
    return document["world"]["initialGameState"]


def codes(issues, level=None) -> set:
    return {(issue["code"], issue["path"]) for issue in issues if level in (None, issue["level"])}


def errors(issues) -> list:
    return [issue for issue in issues if issue["level"] == "error"]


# O Voyage exige uma faixa de música com endereço HTTPS. Um mundo feito aqui não tem faixa
# hospedada: é o único erro que a exportação não tem como evitar, e ela o diz no relatório.
NO_MUSIC = "gameplay-music.empty-catalog"


def own_errors(issues) -> list:
    return [issue for issue in errors(issues) if issue["code"] != NO_MUSIC]


def unknown(issues) -> list:
    return [issue for issue in issues if issue["code"] == "schema.unknown-field"]


def imported(document) -> dict:
    """O cenário como a importação o grava (sem banco)."""
    base = voyage_file.baseline(copy.deepcopy(document))
    assert base is not None
    scenario, config = base
    return {**copy.deepcopy(scenario), "world_config": copy.deepcopy(config)}


def starter(index: int) -> dict:
    """Mundo inicial com os ids já postos, para comparar depois da volta."""
    entry = copy.deepcopy(STARTERS[index])
    scenario = dict(entry["scenario"], world_config=entry["world"])
    world_ids.ensure_card_ids(scenario["story_cards"])
    world_ids.ensure_ids(scenario["world_config"], scenario["story_cards"])
    return scenario


# --- 1. o esquema diz de onde vem cada coisa -----------------------------------------

def test_every_schema_entry_says_where_it_comes_from():
    rows = voyage_schema.describe()
    assert len(rows) > 300
    assert {row["source"] for row in rows} == {voyage_schema.MESSAGE, voyage_schema.ACCEPTED,
                                              voyage_schema.CONTRACT, voyage_schema.ASSUMED}
    for row in rows:
        assert row["stated"] == (row["source"] in voyage_schema.STATED), row
        # Campo obrigatório só entra se o validador o cobrou com o tipo; suposição nunca é obrigatória aqui,
        # fora das linhas de efeito com o nome cortado na mensagem (marcadas à parte).
        if row["required"] and "nome cortado" not in row["path"]:
            assert row["source"] == voyage_schema.MESSAGE, row
    by_path = {row["path"]: row for row in rows}
    assert by_path["$.entities.*.components.Location.basicInfo"]["required"]
    assert by_path["$.entities.*.components.NPC.basicInfo"]["source"] == voyage_schema.CONTRACT
    assert by_path["$.entities.*.components.Faction.basicInfo"]["source"] == voyage_schema.ASSUMED
    assert by_path["$.skillSettings.maxSkillLevel"]["type"] == "number"
    assert by_path["$.endGame.win.endCondition"]["type"] == '"win"'
    assert voyage_schema.NOT_STATED and all(isinstance(line, str) for line in voyage_schema.NOT_STATED)


def test_the_names_we_used_to_assume_are_listed_as_refused():
    refused = {kind: spec["unknown"] for kind, spec in voyage_schema.COMPONENTS.items()}
    assert "description" in refused["Location"] and "description" in refused["NPC"]
    assert {"description", "members"} <= set(refused["Faction"])
    assert {"value", "damageType"} <= set(refused["ItemDefinition"])
    assert {"description", "xp", "arc"} <= set(refused["Quest"])
    assert "category" in refused["Trait"] and "isDefault" in refused["GameMode"]
    assert "MusicCue" in voyage_schema.COMPONENTS_REFUSED and "musicSettings" in voyage_schema.SECTIONS_REFUSED
    assert {"quest-fail", "party-add", "party-remove", "faction-reputation"} <= set(voyage_schema.EFFECTS_REFUSED)
    assert not set(voyage_schema.EFFECTS_REFUSED) & set(voyage_schema.EFFECTS)


# --- 2. o conferidor ---------------------------------------------------------------------

def test_the_real_shape_sample_passes_and_the_old_shape_does_not():
    issues = voyage_schema.check_document(rich_world())
    assert errors(issues) == [] and unknown(issues) == []
    # Os tipos de dano estão em combatSettings.damageTypes: nenhum aviso sobra.
    assert [issue for issue in issues if issue["level"] == "warning"] == []
    old = voyage_schema.check_document(legacy_world())
    summary = voyage_schema.summary(old)
    assert summary["errors"] > 100 and summary["unknown_fields"] > 50
    found = codes(old)
    base = "$.entities"
    assert ("schema.invalid-value", f"{base}.locFarol.components.Location.basicInfo") in found
    assert ("schema.unknown-field", f"{base}.locFarol.components.Location.description") in found
    assert ("schema.unknown-field", f"{base}.trMar.components.Trait.category") in found
    assert ("schema.invalid-value", f"{base}.qLuz.components.Quest.objectives") in found
    assert ("entity.schema", f"{base}.musica.components.MusicCue") in found
    assert ("schema.unknown-field", "$.musicSettings") in found
    assert ("schema.invalid-value", "$.mods") in found


def test_only_the_extension_block_is_tolerated_outside_the_schema():
    state = state_of(rich_world())
    state["aidungeonLocal"] = {"format": "x"}
    state["clima"] = {"neve": True}
    issues = voyage_schema.check(state)
    assert [issue["path"] for issue in unknown(issues)] == ["$.clima"]


def test_required_sections_and_fields_are_errors_with_the_expected_type():
    state = state_of(rich_world())
    del state["skillSettings"]
    del state["progressionSettings"]["maxCharacterLevel"]
    state["encounterElements"] = ["Neblina"]
    state["endGame"]["win"]["endCondition"] = "lose"
    found = {issue["path"]: issue["message"] for issue in errors(voyage_schema.check(state))}
    assert set(found) == {"$.skillSettings", "$.progressionSettings.maxCharacterLevel", "$.encounterElements",
                          "$.endGame.win.endCondition"}
    assert "number" in found["$.progressionSettings.maxCharacterLevel"]


def test_section_rules_the_validator_checks_beyond_the_type():
    state = state_of(rich_world())
    del state["successLevelSettings"]["tiers"][0]["maxScore"]
    state["relationshipStages"][1].pop("maxScore")
    state["itemSettings"]["tiers"] = ["comum"]
    found = codes(voyage_schema.check(state), "error")
    assert ("success-level-settings", "$.successLevelSettings") in found
    assert ("invariant.relationship-stage-score-number", "$.relationshipStages[1]") in found
    assert ("item-tier", "$.itemSettings.tiers") in found


def test_component_fields_types_unknown_fields_and_map_numbers():
    state = state_of(rich_world())
    entities = state["entities"]
    del entities["locFarol"]["components"]["Location"]["basicInfo"]
    entities["locCais"]["components"]["Location"]["description"] = "Tábuas."
    entities["npcBruma"]["components"]["NPC"]["personality"] = "Seca e leal."
    entities["regSul"]["components"]["Region"]["x"] = float("inf")
    entities["resFolego"]["components"]["Resource"]["rechargeRate"] = 0.5
    entities["extra"] = {"components": {"MusicCue": {"name": "Tema"}}}
    entities["torto"] = {"id": "outro", "components": {"WorldLore": {"name": "x", "text": "y"}}}
    issues = voyage_schema.check(state)
    base = "$.entities"
    assert codes(issues, "error") == {
        ("schema.invalid-value", f"{base}.locFarol.components.Location.basicInfo"),
        ("schema.invalid-value", f"{base}.npcBruma.components.NPC.personality"),
        ("schema.invalid-value", f"{base}.regSul.components.Region.x"),
        ("invariant.invalid-map-number", f"{base}.regSul.components.Region.x"),
        ("schema.invalid-value", f"{base}.resFolego.components.Resource.rechargeRate"),
        ("entity.schema", f"{base}.extra.components.MusicCue"),
        ("entity.schema", f"{base}.torto.id"),
    }
    assert [issue["path"] for issue in unknown(issues)] == [f"{base}.locCais.components.Location.description"]


def test_ownership_template_or_an_owner_that_lists_the_record():
    state = state_of(rich_world())
    entities = state["entities"]
    base = "$.entities"
    # Com `Template`, traço, missão, arco e evento são registros de mundo.
    assert errors(voyage_schema.check(state)) == []
    for key in ("qLuz", "arcLuz", "evTempestade"):
        del entities[key]["components"]["Template"]
    # Sem a marca, o traço ainda é de alguém: a categoria o lista.
    del entities["trMar"]["components"]["Template"]
    entities["arSolta"] = {"components": {"Area": {"name": "Porão", "description": "", "paths": []}}}
    entities["obSolto"] = {"components": {"Objective": {"text": "Esperar", "status": "hidden"}}}
    found = codes(voyage_schema.check(state), "error")
    unowned = {path for code, path in found if code == "invariant.unowned-entity"}
    assert unowned == {f"{base}.qLuz.components.Quest", f"{base}.arcLuz.components.Arc",
                       f"{base}.evTempestade.components.NarrativeEvent", f"{base}.arSolta.components.Area",
                       f"{base}.obSolto.components.Objective"}
    # Sem `Template`, o validador também cobra os campos de partida em curso.
    assert ("schema.invalid-value", f"{base}.qLuz.components.Quest.creationTick") in found
    assert ("schema.invalid-value", f"{base}.arcLuz.components.Arc.escalationLevel") in found
    assert ("schema.invalid-value", f"{base}.evTempestade.components.NarrativeEvent.status") in found
    entities["tcOficio"]["components"]["TraitCategory"]["traits"] = []
    assert ("invariant.unowned-entity", f"{base}.trMar.components.Trait") in codes(voyage_schema.check(state), "error")


def test_references_and_choices_are_warnings_like_the_validator_gives():
    state = state_of(rich_world())
    entities = state["entities"]
    entities["npcTito"]["components"]["NPC"].pop("type")
    entities["npcBruma"]["components"]["NPC"].pop("currentArea")
    entities["itLamp"]["components"]["ItemDefinition"]["slot"] = "cabeça"
    entities["trMar"]["components"]["Trait"]["attributes"] = [{"attribute": "Sorte", "modifier": 1}]
    entities["trVence"]["components"]["TriggerDefinition"]["effects"] = [{"type": "quest-complete", "questId": "qNada"}]
    entities["stCais"]["components"]["StoryStart"]["locations"] = ["locNada"]
    issues = voyage_schema.check(state)
    assert errors(issues) == []
    base = "$.entities"
    found = codes(issues, "warning")
    assert ("invariant.invalid-reference", f"{base}.npcTito.components.NPC.type") in found
    assert ("invariant.invalid-reference", f"{base}.npcBruma.components.NPC.currentArea") in found
    assert ("invariant.invalid-choice", f"{base}.itLamp.components.ItemDefinition.slot") in found
    assert ("invariant.invalid-choice", f"{base}.trMar.components.Trait.attributes[0].attribute") in found
    assert ("invariant.invalid-reference", f"{base}.trVence.components.TriggerDefinition.effects[0].questId") in found
    assert ("invariant.invalid-reference", f"{base}.stCais.components.StoryStart.locations[0]") in found


def test_trigger_effects_follow_the_union_and_conditions_say_what_is_not_stated():
    state = state_of(rich_world())
    trigger = state["entities"]["trLamp"]["components"]["TriggerDefinition"]
    trigger["effects"] = [{"type": "quest-fail", "questId": "qLuz"}, {"type": "win-game", "instruction": "Fim."},
                          {"type": "day", "operator": "multiply", "value": 2},
                          {"type": "npc-placement", "npc": "npcTito", "operation": "moveTo"},
                          {"type": "player-resource", "resource": "resFolego", "operator": "add", "value": 1}]
    trigger["conditions"] = [{"type": "party-location", "location": "locCais"},
                             {"type": "player-traits", "operator": "contains", "value": "trMar"}]
    issues = voyage_schema.check(state)
    at = "$.entities.trLamp.components.TriggerDefinition"
    assert codes(issues, "error") == {
        ("schema.invalid-value", f"{at}.effects[0]"),            # tipo fora da união
        ("schema.invalid-value", f"{at}.effects[2].operator"),   # `day` só soma, subtrai e define
        ("schema.invalid-value", f"{at}.effects[3]"),            # moveTo pede local e área
        ("schema.invalid-value", f"{at}.conditions[0].operator"),
        ("schema.invalid-value", f"{at}.conditions[0].value"),
    }
    assert {issue["path"] for issue in unknown(issues)} == {f"{at}.effects[1].instruction", f"{at}.conditions[0].location"}
    notes = {issue["path"] for issue in issues if issue["level"] == "info" and issue["path"].startswith(at)}
    # Efeito com o nome cortado na mensagem do validador e condição que ele não descreveu: avisados como não ditos.
    assert f"{at}.effects[4]" in notes and f"{at}.conditions[1]" in notes


def test_fill_gives_what_the_export_creates_its_required_fields():
    trait = {"name": "Novo"}
    voyage_schema.fill_component("Trait", trait)
    # Com `Template`, `requirements` não é cobrado: fica de fora.
    assert trait == {"name": "Novo", "attributes": [], "skills": [], "resources": [], "unlockedBy": [],
                     "excludedBy": [], "startingItems": [], "abilities": []}
    quest = {}
    voyage_schema.fill_component("Quest", quest, template=False)
    assert quest == {"questSource": "", "questLocation": "", "creationTick": 0, "detailType": "basic"}
    state = {"death": {"permadeath": True}}
    voyage_schema.fill_sections(state, only=("death", "endGame"))
    assert state == {"death": {"permadeath": True, "instructions": ""}, "endGame": {
        result: {"endCondition": result, "instructions": ""} for result in ("win", "lose", "end")}}
    whole = {}
    voyage_schema.fill_sections(whole)
    # O padrão do esquema dá a forma; faixas de desfecho, raridades e música são do mundo e ficam por preencher.
    assert {issue["code"] for issue in errors(voyage_schema.check({**whole, "entities": {}}))} == {
        "success-level-settings", "item-tier", NO_MUSIC}


# --- 3. o que a exportação escreve ---------------------------------------------------------

@pytest.mark.parametrize("index", range(len(STARTERS)))
@pytest.mark.parametrize("extension", [True, False])
def test_starter_world_exports_with_no_error_and_no_unknown_field(index, extension):
    document, report = voyage_export.to_v38(starter(index), None, extension=extension)
    state = state_of(document)
    issues = voyage_schema.check(state)
    assert own_errors(issues) == [], own_errors(issues)[:5]
    # O único erro é o da música, e o relatório avisa o autor.
    assert [issue["code"] for issue in errors(issues)] == [NO_MUSIC]
    assert any("faixa de música" in note for note in report["notes"])
    assert unknown(issues) == [], unknown(issues)[:5]
    assert ("aidungeonLocal" in state) is extension
    # Os avisos que sobram são só os que este jogo não tem como evitar sem inventar conteúdo:
    # NPC sem tipo, área atual e perícia de traço (o validador não diz onde perícias se declaram).
    assert {issue["path"].split(".")[-1].split("[")[0] for issue in issues if issue["level"] == "warning"} <= {
        "type", "currentArea", "skill"}
    for name, field in voyage_schema.SECTIONS.items():
        if field.required:
            assert name in state, name
    for entity in state["entities"].values():
        kinds = [kind for kind in entity["components"] if kind not in voyage_schema.MARKERS]
        assert ("Template" in entity["components"]) == voyage_schema.is_definition(kinds[0]), kinds
    assert report["mode"] == "native"


def test_starter_export_builds_the_sections_from_the_world_and_invents_nothing():
    scenario = starter(0)
    config = scenario["world_config"]
    document, report = voyage_export.to_v38(scenario, None, extension=False)
    state = state_of(document)
    assert state["attributeSettings"]["attributeNames"] == ["Força", "Destreza", "Constituição", "Inteligência",
                                                           "Sabedoria", "Carisma"]
    # As oito faixas do motor, com a primeira de sucesso; limites inteiros.
    tiers = state["successLevelSettings"]["tiers"]
    assert len(tiers) == 8 and state["successLevelSettings"]["firstSuccessfulTierId"] == "mixed"
    assert all(tier["prompt"] for tier in tiers)
    # Só a mais baixa fica sem mínimo e só a mais alta sem máximo.
    assert [tier["minScore"] for tier in tiers] == [None, 1, 2, 3, 4, 5, 6, 7]
    assert [tier["maxScore"] for tier in tiers] == [0, 1, 2, 3, 4, 5, 6, None]
    assert set(state["skillSettings"]["skillXPRewards"]) == {tier["id"] for tier in tiers}
    stages = state["relationshipStages"]
    assert [stage["maxScore"] for stage in stages[:-1]] == [stage["minScore"] - 1 for stage in stages[1:]]
    # O vínculo do motor (0 a 100) sai na escala real, cobrindo de -100 a 100.
    assert (stages[0]["minScore"], stages[-1]["maxScore"]) == (-100, 100)
    assert [stage["minScore"] for stage in stages] == [-100, -70, -40, -10, 20, 50, 80]
    # Tipos de dano que o mundo usa, raridades do motor com id sem acento, limite que cabe os prontos.
    used = {name for entity in state["entities"].values() for field in ("resistances", "vulnerabilities", "immunities")
            for name in entity["components"].get("NPCType", {}).get(field, [])}
    assert used and used <= set(state["combatSettings"]["damageTypes"])
    assert list(state["itemSettings"]["tiers"]) == ["comum", "incomum", "raro", "epico", "lendario"]
    top = max(value for entity in state["entities"].values()
              for value in entity["components"].get("PremadeCharacter", {}).get("attributes", {}).values())
    assert state["attributeSettings"]["maxStartingAttribute"] == max(15, top)
    half = state["locationSettings"]["regionSize"] / 2
    assert all(abs(entity["components"]["Location"][axis]) <= half for entity in state["entities"].values()
               if "Location" in entity["components"] for axis in ("x", "y") if axis in entity["components"]["Location"])
    categories = state["itemSettings"]["itemCategories"]
    assert all(slot["category"] in categories for slot in state["itemSettings"]["itemSlots"])
    assert state["endGame"]["win"] == {"endCondition": "win", "instructions": config["end_game"]["win"]["instructions"]}
    assert state["death"] == {"permadeath": False, "instructions": config["death"]["instructions"]}
    titles = config["level_progression"]["titles"]
    assert state["progressionSettings"]["milestoneTitles"] == [
        {"levelGranted": row["level"], "title": row["title"]} for row in titles]
    assert state["progressionSettings"]["locationDiscoveryXP"] == config["level_progression"]["discovery_xp"]
    assert state["encounterElements"] == {row["name"]: row["description"] for row in config["encounters"]}
    # Sem história inventada: o que o mundo não tem sai vazio.
    assert state["randomNames"] == {"male": [], "female": []} and state["tipSettings"]["tips"] == []
    assert state["authorSeeds"] == {} and state["mods"] == [] and state["aiInstructions"] == {}
    # Região sem célula ganha uma célula própria; local fica em km dentro dela.
    cells = [(e["components"]["Region"]["x"], e["components"]["Region"]["y"])
             for e in state["entities"].values() if "Region" in e["components"]]
    assert len(set(cells)) == len(cells) == len(config["regions"])
    # Cada traço é listado pela categoria dele, e nenhum campo sem lugar no V38 foi escrito.
    listed = [t for e in state["entities"].values() if "TraitCategory" in e["components"]
              for t in e["components"]["TraitCategory"]["traits"]]
    assert sorted(listed) == sorted(row["voyage_id"] for row in config["traits"])
    for entity in state["entities"].values():
        for kind, row in entity["components"].items():
            refused = voyage_schema.COMPONENTS.get(kind, {}).get("unknown", ())
            assert not set(row) & set(refused), (kind, row)
    # O que não coube é dito no relatório (e vai no bloco quando ele é pedido).
    assert {"items", "quests", "default_mode", "map"} <= set(report["not_exported"])


@pytest.mark.parametrize("index", range(len(STARTERS)))
def test_starter_world_comes_back_whole_and_exports_to_an_equal_document(index):
    scenario = starter(index)
    first, _report = voyage_export.to_v38(scenario, None)
    back = imported(first)
    # Com o bloco, o mundo volta igual ao que saiu.
    for key, value in scenario["world_config"].items():
        assert back["world_config"].get(key) == value, key
    cards = {world_ids.card_id(card): card for card in scenario["story_cards"]}
    for card in back["story_cards"]:
        mine = cards[world_ids.card_id(card)]
        assert (card["title"], card["type"], card["entry"]) == (mine["title"], mine["type"], mine["entry"])
        assert world_ids._sheet(card) == world_ids._sheet(mine)
    assert [(s["title"], s["text"]) for s in back["story_starts"]] == \
        [(s["title"], s["text"]) for s in scenario["story_starts"]]
    second, report = voyage_export.to_v38(back, first)
    assert second == first
    assert report["changed"] == report["added"] == report["removed"] == report["sections"] == []
    assert own_errors(voyage_schema.check_document(second)) == []


def test_pure_starter_export_is_still_a_world_this_game_opens():
    document, _report = voyage_export.to_v38(starter(1), None, extension=False)
    back = imported(document)
    config = starter(1)["world_config"]
    assert [row["name"] for row in back["world_config"]["items"]] == [row["name"] for row in config["items"]]
    assert [row["title"] for row in back["world_config"]["quests"]] == [row["title"] for row in config["quests"]]
    assert [row["name"] for row in back["world_config"]["traits"]] == [row["name"] for row in config["traits"]]
    assert len(back["story_cards"]) == len([c for c in starter(1)["story_cards"]
                                            if c["type"] in ("character", "location", "other", "skill")])


def test_real_shape_document_survives_import_edit_and_export():
    source = rich_world()
    scenario = imported(source)
    untouched, report = voyage_export.to_v38(copy.deepcopy(scenario), source)
    assert untouched == source and report["mode"] == "overlay"

    config = scenario["world_config"]
    config["traits"].append({"name": "Faroleiro", "category": "Ofício", "narrative": "Não dorme de noite.",
                             "attributes": {"int": 1}, "min_level": 3})
    config["trait_categories"].append({"name": "Sina", "start": 2})
    config["traits"].append({"name": "Marcado", "category": "Sina"})
    config["quests"].append({"id": "sal", "title": "Buscar sal", "status": "available", "description": "No cais.",
                             "stages": [{"id": "pegar", "title": "Pegar a saca"}, {"id": "voltar", "title": "Voltar",
                                                                                 "done": True}]})
    config["regions"].append({"name": "Ilhas"})
    config["arcs"].append({"id": "mare", "title": "A maré", "theme": "Perda", "premise": "O mar sobe.",
                           "conclusion": "A torre fica ou cai.", "min_quests": 2})
    config["events"].append({"id": "sino", "title": "O sino", "beats": "O sino toca só.", "target_turns": 2})
    config["items"].append({"name": "Remo", "value": 4, "damage_type": "corte",
                            "bonuses": [{"type": "attribute", "target": "con", "value": 1},
                                        {"type": "armor", "value": 1}]})
    config["resources"].append({"name": "Sorte", "max": 3, "initial": 1, "recharge": 1, "usage": "Gasta ao rolar."})
    config["powers"][0]["min_level"] = 4
    config["triggers"].append({"id": "embarque", "name": "Embarque", "when": [{"fact": "turn", "value": 3}],
                               "apply": [{"type": "party_remove", "name": "Tito", "card_id": "npcTito"},
                                         {"quest_id": "sal", "status": "accepted"},
                                         {"type": "end_game", "result": "lose"}]})
    scenario["story_cards"].append({"title": "Ilhota", "type": "location", "entry": "Pedra e sal.",
                                    "triggers": ["ilhota"], "sheet": {"region": "Ilhas", "coordinates": {"x": 63, "y": 5}}})
    document, report = voyage_export.to_v38(scenario, source)
    state = state_of(document)
    issues = voyage_schema.check(state)
    assert errors(issues) == [], errors(issues)
    assert unknown(issues) == [], unknown(issues)
    entities = state["entities"]
    new = {row["kind"]: row["id"] for row in report["added"]}

    def made(kind, **match):
        return next(e["components"][kind] for e in entities.values() if kind in e["components"]
                    and all(e["components"][kind].get(k) == v for k, v in match.items()))

    # Traço novo: listado pela categoria, com `Template`, requisito de nível e os campos obrigatórios.
    trait = made("Trait", name="Faroleiro")
    trait_id = next(key for key, e in entities.items() if e["components"].get("Trait") is trait)
    assert entities["tcOficio"]["components"]["TraitCategory"]["traits"] == ["trMar", trait_id]
    assert "Template" in entities[trait_id]["components"] and "category" not in trait
    assert trait["requirements"] == [{"type": "characterLevel", "amount": 3}]
    assert trait["attributes"] == [{"attribute": "Astúcia", "modifier": 1}]
    assert trait["skills"] == [] and trait["unlockedBy"] == [] and trait["excludedBy"] == []
    category = made("TraitCategory", name="Sina")
    assert category["maxSelections"] == 2 and len(category["traits"]) == 1
    # Missão nova: objetivos em {id: true}, cada um com `text` e `status`; a descrição não tem campo.
    quest = made("Quest", name="Buscar sal")
    assert "description" not in quest and quest["questSource"] == "" and quest["detailType"] == "basic"
    assert [entities[key]["components"]["Objective"] for key in quest["objectives"]] == [
        {"text": "Pegar a saca", "status": "active"}, {"text": "Voltar", "status": "completed"}]
    assert all(value is True for value in quest["objectives"].values())
    # Região nova ganha célula livre; o local novo fica em km dentro dela.
    region = made("Region", name="Ilhas")
    assert (region["x"], region["y"]) == (3, 0) and region["basicInfo"] == ""
    isle = made("Location", name="Ilhota")
    assert (isle["x"], isle["y"]) == (3, 5) and isle["basicInfo"] == "Pedra e sal."
    # Arco, evento, item e recurso pelos nomes reais.
    arc = made("Arc", theme="Perda")
    assert arc["surfacePremise"] == "O mar sobe." and arc["expectedConclusion"] == "A torre fica ou cai."
    assert arc["minQuestsForConclusion"] == 2 and arc["status"] == "active" and "name" not in arc
    assert made("NarrativeEvent", title="O sino")["targetTurns"] == 2
    item = made("ItemDefinition", name="Remo")
    assert item == {"name": "Remo", "description": "", "category": "",
                    "bonuses": [{"type": "attribute", "variable": "Vigor", "value": 1}]}
    assert made("Resource", name="Sorte") == {"name": "Sorte", "maxValue": 3, "initialValue": 1, "rechargeRate": 1,
                                              "restRechargeMultiplier": 1, "color": "#808080", "gainPerLevel": 0}
    assert entities["abFacho"]["components"]["Ability"]["requirements"] == [{"type": "characterLevel", "amount": 4}]
    trigger = made("TriggerDefinition", name="Embarque")
    assert trigger["effects"] == [
        {"type": "npc-in-party", "operator": "set", "value": False, "npc": "npcTito"},
        {"type": "quest-accept", "operator": "set", "value": new["Quest"]},
        {"type": "lose-game"}]
    # O que não tem campo real vai no bloco, e o arquivo volta inteiro ao importar aqui.
    block = state["aidungeonLocal"]["mapped"]
    assert {"items", "quests", "arcs", "resources"} <= set(block)
    again = imported(document)
    remo = next(row for row in again["world_config"]["items"] if row["name"] == "Remo")
    assert remo["value"] == 4 and remo["damage_type"] == "corte" and len(remo["bonuses"]) == 2
    sal = next(row for row in again["world_config"]["quests"] if row["title"] == "Buscar sal")
    assert sal["description"] == "No cais." and sal["id"] == "sal"
    # E o que ninguém tocou continua como veio.
    for key in ("locFarol", "npcBruma", "trMar", "qLuz", "arcLuz", "stCais", "trVence"):
        assert entities[key] == state_of(source)["entities"][key], key
    for section in ("skillSettings", "progressionSettings", "attributeSettings", "combatSettings", "itemSettings"):
        assert state[section] == state_of(source)[section], section


def test_editing_sections_of_a_real_shape_document_writes_the_real_names():
    source = rich_world()
    scenario = imported(source)
    config = scenario["world_config"]
    config["skill_settings"] = {**config["skill_settings"], "max_level": 9}
    config["level_progression"] = {**config["level_progression"], "first_level_xp": 150, "quest_xp": 80,
                                   "titles": [{"level": 4, "title": "Piloto"}]}
    # O motor mede o vínculo de 0 a 100: 55 e 80 saem como 10 e 60 na escala real.
    config["relationship_stages"] = [{"name": "Estranho", "min": 0}, {"name": "Conhecido", "min": 55},
                                     {"name": "Aliado", "min": 80}]
    config["end_game"] = {**config["end_game"], "end": {"instructions": "Feche com a maré baixa."}}
    config["death"] = {"permadeath": True, "instructions": "Fim.", "dying_turns": 2}
    config["attribute_names"] = {**config["attribute_names"], "con": {"name": "Fibra"}}
    config["encounters"] = [{"name": "Neblina", "description": "Fecha rápido.", "hostile": True}]
    config["item_settings"] = {**config["item_settings"], "currency": "búzios",
                               "slots": [{"slot": "mão", "category": "luz", "qty": 2}]}
    config["ai_tasks"] = {**config["ai_tasks"], "summary": "Resuma em três linhas.",
                          "image": {"npc": "retrato a óleo", "location": "aquarela", "item": "nanquim"}}
    document, report = voyage_export.to_v38(scenario, source)
    state, before = state_of(document), state_of(source)
    issues = voyage_schema.check(state)
    assert errors(issues) == [] and unknown(issues) == [], (errors(issues), unknown(issues))
    assert state["skillSettings"] == {**before["skillSettings"], "maxSkillLevel": 9}
    assert state["progressionSettings"] == {**before["progressionSettings"], "startingCharacterLevelUpRequirement": 150,
                                            "milestoneTitles": [{"levelGranted": 4, "title": "Piloto"}]}
    assert state["relationshipStages"] == [{"name": "Estranho", "minScore": -100, "maxScore": 9},
                                           {"name": "Conhecido", "minScore": 10, "maxScore": 59},
                                           {"name": "Aliado", "minScore": 60, "maxScore": 100}]
    assert state["endGame"]["end"] == {"endCondition": "end", "instructions": "Feche com a maré baixa."}
    assert state["death"] == {"permadeath": True, "instructions": "Fim."}
    assert state["attributeSettings"]["attributeNames"] == ["Fibra", "Astúcia"]
    assert state["attributeSettings"]["attributeStatModifiers"] == {"Fibra": [{"variable": "resFolego", "amount": 1}]}
    assert state["encounterElements"] == {"Neblina": "Fecha rápido."}
    assert state["itemSettings"] == {**before["itemSettings"], "currencyName": "búzios",
                                     "itemSlots": [{"slot": "mão", "category": "luz", "quantity": 2}]}
    assert state["aiInstructions"]["summarization"] == {"custom": "Resuma em três linhas."}
    assert state["imagePromptConfiguration"] == {"npcs": "retrato a óleo", "locations": "aquarela", "items": "nanquim"}
    # XP de missão, turnos de agonia e o encontro hostil não têm campo real: vão no bloco.
    assert {"level_progression", "death", "encounters"} <= set(state["aidungeonLocal"]["mapped"])
    again = imported(document)["world_config"]
    assert again["level_progression"]["quest_xp"] == 80 and again["death"]["dying_turns"] == 2
    assert again["encounters"][0]["hostile"] is True


def test_old_shape_document_keeps_its_own_field_names_when_edited():
    source = legacy_world()
    scenario = imported(source)
    untouched, _report = voyage_export.to_v38(copy.deepcopy(scenario), source)
    assert untouched == source
    bruma = next(card for card in scenario["story_cards"] if card["title"] == "Irmã Bruma")
    bruma["entry"], bruma["sheet"]["personality"] = "Guarda a lanterna.", "Seca, leal"
    config = scenario["world_config"]
    config["quests"][0]["description"] = "Suba e acenda de novo."
    config["arcs"][0]["title"] = "A luz vendida"
    config["items"][0]["value"] = 7
    start = config["start_setups"]["stCais"]
    start["location"], start["location_id"], start["mode"] = "Farol Velho", "locFarol", "mode-1"
    document, _report = voyage_export.to_v38(scenario, source)
    entities = state_of(document)["entities"]
    npc = entities["npcBruma"]["components"]["NPC"]
    # O documento usa os nomes antigos: a edição vai neles, sem criar um segundo campo com o nome real.
    assert npc["description"] == "Guarda a lanterna." and npc["personality"] == "Seca, leal" and "basicInfo" not in npc
    assert entities["qLuz"]["components"]["Quest"]["description"] == "Suba e acenda de novo."
    assert entities["qLuz"]["components"]["Quest"]["objectives"] == ["obSubir"]
    assert entities["arcLuz"]["components"]["Arc"]["name"] == "A luz vendida"
    assert entities["itLamp"]["components"]["ItemDefinition"]["value"] == 7
    start_row = entities["stCais"]["components"]["StoryStart"]
    assert start_row["location"] == "locFarol" and start_row["gameMode"] == "gmCalmo" and "locations" not in start_row
    # O que a importação não lê continua lá.
    assert entities["musica"] == state_of(source)["entities"]["musica"]
    assert state_of(document)["musicSettings"] == {"volume": 3}


def test_trigger_without_a_real_form_goes_out_inert_and_says_so():
    scenario = starter(0)
    scenario["world_config"]["triggers"] = [
        {"id": "falha", "when": [{"fact": "turn", "value": 2}],
         "apply": [{"type": "story", "text": "Chove cinza."}, {"quest_id": scenario["world_config"]["quests"][0]["id"],
                                                              "status": "failed"}]},
        {"id": "desfecho", "when": [{"fact": "turn", "value": 2}, {"fact": "outcome", "value": "failure"}],
         "apply": [{"type": "story", "text": "Algo quebra."}]}]
    world_ids.ensure_ids(scenario["world_config"], scenario["story_cards"])
    document, report = voyage_export.to_v38(scenario, None)
    rows = {row["name"]: row for e in state_of(document)["entities"].values()
            for kind, row in e["components"].items() if kind == "TriggerDefinition"}
    # Efeito sem forma (falha de missão): sai o que tem forma. Gatilho sem nome leva o id dele como nome.
    assert rows["falha"]["effects"] == [{"type": "story", "instruction": "Chove cinza."}]
    # Condição sem forma: o gatilho dispararia fora de hora, então sai sem efeitos.
    assert rows["desfecho"]["effects"] == [] and len(rows["desfecho"]["conditions"]) == 1
    notes = " ".join(report["notes"])
    assert "efeito quest não tem forma" in notes and "condição outcome não tem forma" in notes
    assert "saiu sem efeitos" in notes
    assert own_errors(voyage_schema.check_document(document)) == []
    # No bloco, os dois voltam inteiros.
    again = imported(document)["world_config"]["triggers"]
    assert [row["id"] for row in again] == ["falha", "desfecho"] and len(again[1]["when"]) == 2


# --- 4. o script de amostras -------------------------------------------------------------------

def _script():
    spec = importlib.util.spec_from_file_location("export_v38_samples", ROOT / "tools" / "export_v38_samples.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_samples_script_writes_every_document_and_the_local_result(tmp_path, capsys):
    script = _script()
    assert script.main(["export_v38_samples.py"]) == 2
    out = tmp_path / "amostras"
    assert script.main(["export_v38_samples.py", str(out)]) == 0
    names = sorted(path.name for path in out.iterdir())
    expected = sorted([f"w{i}-{kind}.json" for i in range(len(STARTERS)) for kind in ("ext", "puro")]
                      + ["amostra.json", "resumo.json"])
    assert names == expected
    summary = json.loads((out / "resumo.json").read_text(encoding="utf-8"))
    for name in expected[:-1] if expected[-1] == "resumo.json" else [n for n in expected if n != "resumo.json"]:
        document = json.loads((out / name).read_text(encoding="utf-8"))
        state = document["world"]["initialGameState"]
        assert state["heroesVersion"] == 38 and state["entities"]
        assert ("aidungeonLocal" in state) is name.endswith("-ext.json")
        assert summary[name]["errors"] == 0 and summary[name]["unknown_fields"] == 0
        # Mundo feito aqui sai sem música (o resumo marca); a amostra tem a faixa dela.
        assert summary[name]["no_music"] is (name != "amostra.json")
        # O resumo é o que o conferidor diz do arquivo gravado.
        assert own_errors(voyage_schema.check_document(document)) == []
    assert json.loads((out / "amostra.json").read_text(encoding="utf-8")) == rich_world()
    printed = capsys.readouterr().out
    assert "w0-ext.json" in printed and "amostra.json" in printed
