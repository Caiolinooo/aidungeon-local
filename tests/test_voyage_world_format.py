"""O formato de mundo: origem guardada, id estável, o que a importação mapeia,
gatilhos tipo a tipo e o corte nos limites."""
from __future__ import annotations

import copy
import json

import pytest

from app import db, voyage_creator, voyage_file
from app.sim import triggers, world, world_ids
from conftest import TEST_AUTH_USER
from voyage_samples import ent, legacy_world, rich_world

IMPORT = "/api/scenarios/world/import-file"
PREVIEW = "/api/scenarios/world/import-file/preview"


def imported(client, document):
    r = client.post(IMPORT, json={"document": document})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def converted(document):
    wrapped, errors = voyage_file.unwrap(document)
    assert not errors
    warnings, problems = [], []
    scenario, _config, clean, report, _size = voyage_file._convert(wrapped, warnings, problems)
    assert not problems, problems
    return scenario, clean, report, warnings


# --- 1. origem e chaves desconhecidas ------------------------------------------

def test_import_keeps_the_whole_source_document(client):
    source = rich_world()
    sid = imported(client, copy.deepcopy(source))
    with db.session() as conn:
        row = conn.execute("SELECT * FROM scenario_sources WHERE scenario_id=?", (sid,)).fetchone()
    assert json.loads(row["document"]) == source
    assert row["format"] == "voyage-v38" and row["engine_version"] == "38.4"
    assert len(row["sha256"]) == 64 and row["imported_at"]
    info = client.get(f"/api/scenarios/{sid}/world").json()["source"]
    assert info["sha256"] == row["sha256"] and "document" not in info


def test_unknown_keys_follow_one_rule_everywhere():
    config = {"rules": "d20", "surpresa": {"a": 1}, "_unknown": {"antiga": [1]}}
    clean, errors, warnings = world.validate(config)
    assert not errors and "surpresa" not in clean
    assert clean["_unknown"] == {"antiga": [1], "surpresa": {"a": 1}}
    assert any("surpresa" in w for w in warnings) and not any("antiga" in w for w in warnings)
    # Gravar leva a chave solta para o mesmo saco; instalar ignora o saco.
    assert world_ids.prepare_save(config)["_unknown"] == {"antiga": [1], "surpresa": {"a": 1}}
    sim = {}
    world.install(sim, config)
    assert "_unknown" not in world.raw(sim) and "surpresa" not in world.raw(sim)


# --- 2. id estável -------------------------------------------------------------

def test_every_imported_row_carries_its_entity_id():
    scenario, clean, _report, _warnings = converted(rich_world())
    entities = rich_world()["world"]["initialGameState"]["entities"]
    for section in world_ids.ID_SECTIONS:
        for row in clean.get(section) or []:
            assert row["voyage_id"] in entities or section == "encounters", (section, row)
    assert all(card["sheet"]["voyage_id"] in entities for card in scenario["story_cards"])
    # Modos passam pela lista branca com o id; a missão guarda o id original ao lado do nativo.
    assert [m["voyage_id"] for m in clean["game_modes"]] == ["gmCalmo", "gmDuro"]
    quest = clean["quests"][0]
    assert quest["voyage_id"] == "qLuz" and quest["id"] == voyage_creator._quest_id("qLuz")
    assert clean["format_version"] == world_ids.FORMAT_VERSION


def test_native_rows_get_an_id_on_save_and_keep_it(client):
    sid = client.post("/api/scenarios", json={"title": "Nativo", "story_cards": [
        {"title": "Ana", "type": "character", "entry": "", "triggers": []}]}).json()["id"]
    card = client.get(f"/api/scenarios/{sid}").json()["story_cards"][0]
    assert len(card["sheet"]["voyage_id"]) == 8
    config = {"rules": "d20", "items": [{"name": "Faca"}, {"name": "Faca"}],
              "game_modes": [{"id": "m", "name": "Modo", "description": "", "instructions": ""}]}
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config}).json()["config"]
    ids = [row["voyage_id"] for row in saved["items"]] + [saved["game_modes"][0]["voyage_id"]]
    assert all(len(i) == 8 and i.isalnum() for i in ids) and len(set(ids)) == 3
    assert saved["format_version"] == world_ids.FORMAT_VERSION
    saved["items"][0]["name"] = "Adaga"
    again = client.put(f"/api/scenarios/{sid}/world", json={"config": saved}).json()["config"]
    assert [row["voyage_id"] for row in again["items"]] == ids[:2]
    # A ficha mantém o id quando o cenário é salvo de novo.
    client.put(f"/api/scenarios/{sid}", json={"story_cards": [dict(card, title="Ana Maria")]})
    assert client.get(f"/api/scenarios/{sid}").json()["story_cards"][0]["sheet"]["voyage_id"] == \
        card["sheet"]["voyage_id"]


def test_an_editor_that_drops_the_ids_does_not_change_them(client):
    # O editor visual salva o que tem na tela, sem os ids que o servidor pôs.
    sid = client.post("/api/scenarios", json={"title": "Sem ids"}).json()["id"]
    config = {"rules": "d20", "items": [{"name": "Faca"}, {"name": "Corda"}, {"name": "Tocha"}],
              "traits": [{"name": "Marujo", "description": "Nunca enjoa."}]}
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config}).json()["config"]
    ids = {row["name"]: row["voyage_id"] for row in saved["items"]}
    trait_id = saved["traits"][0]["voyage_id"]
    # Mesmas linhas, sem id: uma mudou de texto, outra saiu, uma nova entrou, a ordem mudou.
    resent = {"rules": "d20", "items": [{"name": "Tocha"}, {"name": "Faca", "description": "Afiada."},
                                        {"name": "Lanterna"}],
              "traits": [{"name": "Marujo", "description": "Nunca enjoa."}]}
    again = client.put(f"/api/scenarios/{sid}/world", json={"config": resent}).json()["config"]
    by_name = {row["name"]: row["voyage_id"] for row in again["items"]}
    assert by_name["Tocha"] == ids["Tocha"] and by_name["Faca"] == ids["Faca"]
    assert by_name["Lanterna"] not in ids.values() and len(set(by_name.values())) == 3
    assert again["traits"][0]["voyage_id"] == trait_id
    # Homônimos sem id não herdam por nome: não dá para saber quem é quem.
    twins = {"rules": "d20", "items": [{"name": "Faca"}, {"name": "Faca", "description": "Outra."}]}
    third = client.put(f"/api/scenarios/{sid}/world", json={"config": twins}).json()["config"]
    assert len({row["voyage_id"] for row in third["items"]}) == 2


def homonyms():
    entities = {
        "npcA1": ent("NPC", name="Irmã Bruma", description="A mais velha."),
        "npcA2": ent("NPC", name="Irmã Bruma", description="A mais nova."),
        "locP1": ent("Location", name="Porto", description="O de cima."),
        "locP2": ent("Location", name="Porto", description="O de baixo."),
        "st": ent("StoryStart", name="Início", storyStart="Você chega.", location="locP2"),
        "trA1": ent("TriggerDefinition", name="Chama a velha",
                    conditions=[{"type": "action", "query": "chama a mais velha"}],
                    effects=[{"type": "party-add", "npc": "npcA1"}]),
        "trA2": ent("TriggerDefinition", name="Chama a nova",
                    conditions=[{"type": "action", "query": "chama a mais nova"}],
                    effects=[{"type": "party-add", "npc": "npcA2"}]),
        "trP1": ent("TriggerDefinition", name="No porto de cima",
                    conditions=[{"type": "party-location", "location": "locP1"}],
                    effects=[{"type": "write-boolean", "key": "cima", "operator": "set", "value": True}]),
        "trP2": ent("TriggerDefinition", name="No porto de baixo",
                    conditions=[{"type": "party-location", "location": "locP2"}],
                    effects=[{"type": "write-boolean", "key": "baixo", "operator": "set", "value": True}]),
    }
    return {"world": {"title": "Homônimos", "initialGameState": {"entities": entities}}}


def test_homonyms_keep_their_triggers_after_one_is_renamed(client):
    sid = imported(client, homonyms())
    scenario = client.get(f"/api/scenarios/{sid}").json()
    cards = scenario["story_cards"]
    next(c for c in cards if c["sheet"]["voyage_id"] == "npcA2")["title"] = "Irmã Névoa"
    assert client.put(f"/api/scenarios/{sid}", json={"story_cards": cards}).status_code == 200
    config = client.get(f"/api/scenarios/{sid}/world").json()["config"]
    by_id = {t["voyage_id"]: t for t in config["triggers"]}
    # O id manda: a referência ao registro renomeado acompanha o nome novo; a do homônimo não muda.
    assert by_id["trA2"]["apply"] == [{"type": "party_add", "name": "Irmã Névoa", "card_id": "npcA2"}]
    assert by_id["trA1"]["apply"] == [{"type": "party_add", "name": "Irmã Bruma", "card_id": "npcA1"}]

    created = client.post("/api/adventures", json={"scenario_id": sid, "character_name": "Brisa"})
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    with db.session() as conn:
        by_world = {world_ids.card_id(card): card for card in db.list_cards(conn, aid)}
        # O início põe o grupo no Porto de baixo, pelo id, mesmo com dois "Porto".
        from app import world_map
        assert world_map.current_location(conn, aid)["id"] == by_world["locP2"]["id"]
        triggers.commit_narrative(conn, aid, TEST_AUTH_USER, ["trA2"], 2)
        sim = db.get_adventure(conn, aid)["sim_state"]
        assert [(m["name"], m["card_id"]) for m in sim["party"].values()] == \
            [("Irmã Névoa", by_world["npcA2"]["id"])]
        triggers.commit_narrative(conn, aid, TEST_AUTH_USER, ["trA1"], 4)
        sim = db.get_adventure(conn, aid)["sim_state"]
        assert {m["card_id"] for m in sim["party"].values()} == {by_world["npcA1"]["id"], by_world["npcA2"]["id"]}
        # Só o gatilho do porto em que o grupo está dispara.
        triggers._refresh_saved(conn, aid, TEST_AUTH_USER)
        flags = db.get_adventure(conn, aid)["sim_state"].get("flags") or {}
    assert flags.get("baixo") is True and "cima" not in flags


def test_reference_follows_the_author_when_the_name_is_repointed():
    config = {"items": [{"name": "Faca", "voyage_id": "i1"}, {"name": "Corda", "voyage_id": "i2"}],
              "triggers": [{"id": "t", "voyage_id": "t",
                            "when": [{"fact": "item", "name": "Faca", "item_id": "i1", "op": "gte", "qty": 1}],
                            "apply": [{"type": "item", "name": "Faca", "item_id": "i1", "qty": 1}]}]}
    old = copy.deepcopy(config)
    # Item renomeado: o nome da referência acompanha.
    renamed = copy.deepcopy(config)
    renamed["items"][0]["name"] = "Adaga"
    world_ids.sync_refs(renamed, [], old, [])
    assert renamed["triggers"][0]["when"][0]["name"] == "Adaga" and renamed["triggers"][0]["apply"][0]["name"] == "Adaga"
    # Autor trocou o nome na referência: o id acompanha.
    repointed = copy.deepcopy(config)
    repointed["triggers"][0]["apply"][0]["name"] = "Corda"
    world_ids.sync_refs(repointed, [], old, [])
    assert repointed["triggers"][0]["apply"][0] == {"type": "item", "name": "Corda", "item_id": "i2", "qty": 1}
    assert repointed["triggers"][0]["when"][0]["item_id"] == "i1"


# --- 3. o que a importação representa ---------------------------------------------

def test_real_shape_maps_every_section():
    """O exemplo com os nomes que o validador declarou: cada seção chega ao mundo nativo."""
    scenario, clean, report, warnings = converted(rich_world())
    cards = {card["sheet"]["voyage_id"]: card for card in scenario["story_cards"]}

    # `basicInfo` é o texto de local, NPC, região, reino e facção.
    assert cards["locFarol"]["entry"] == "Uma torre caiada." and cards["npcBruma"]["entry"] == "Cuida da lanterna."
    assert clean["regions"][0]["description"] == "Pedra e vento."
    assert clean["realms"][0]["description"] == "Tudo acima da linha d'água."
    assert clean["factions"][0]["description"] == "Vigias da costa."
    assert cards["locFarol"]["sheet"]["coordinates"] == {"x": 2, "y": 3}
    assert cards["locCharco"]["sheet"]["coordinates"] == {"x": 21, "y": 1}
    assert [a["voyage_id"] for a in cards["locFarol"]["sheet"]["areas"]] == ["arLant"]

    # NPC: `personality` é lista; área, facção, tipo e voz pelos ids.
    bruma = cards["npcBruma"]["sheet"]
    assert bruma["personality"] == "Seca, leal" and bruma["notes"] == "Sabe do contrabando."
    assert (bruma["location_id"], bruma["area_id"]) == ("locFarol", "arLant")
    assert bruma["faction_id"] == "facGuarda" and bruma["npc_type"] == "Vigia" and bruma["voice_id"] == "voBruma"
    assert "personality" not in cards["npcTito"]["sheet"]
    # A facção real não lista membros: vem de quem aponta para ela.
    assert clean["factions"][0]["member_ids"] == ["npcBruma", "npcTito"]

    # O traço não diz a categoria: `TraitCategory.traits` lista os traços dela.
    trait = clean["traits"][0]
    assert (trait["category"], trait["category_id"]) == ("Ofício", "tcOficio") and trait["min_level"] == 1
    assert trait["attributes"] == {"con": 1} and trait["resources"] == {"Fôlego": 2} and trait["powers"] == ["Facho"]
    assert clean["trait_categories"][0]["start"] == 1
    # Nível mínimo em `requirements`; bônus de item em `bonuses`.
    assert clean["powers"][0]["min_level"] == 2 and clean["powers"][0]["bonus"] == 2
    lamp = clean["items"][0]
    assert lamp["category"] == "luz" and lamp["slot"] == "mão"
    assert lamp["bonuses"] == [{"type": "attribute", "value": 1, "target": "con"}]
    # O recurso guarda os nomes reais; o motor os lê.
    from app.sim import gear
    assert gear.normalize_resource(clean["resources"][0]) == {
        "name": "Fôlego", "max": 10, "initial": 6, "recharge": 1, "gain_per_level": 1, "color": "#3366aa", "usage": ""}
    assert clean["premade_characters"][0]["attributes"] == {"con": 2}
    assert clean["premade_characters"][0]["trait_ids"] == ["trMar"]

    # O arco real não tem título: fica o tema. Premissa, desfecho e mínimo de missões pelos nomes reais.
    arc = clean["arcs"][0]
    assert arc["title"] == "A luz roubada" and arc["theme"] == "A luz roubada"
    assert arc["premise"] == "A lanterna some." and arc["conclusion"] == "A luz volta ou a costa escurece."
    assert arc["min_quests"] == 1 and arc["secrets"] == ["A Guarda vendeu a lente."]
    assert clean["events"][0]["title"] == "Tempestade" and clean["events"][0]["target_turns"] == 4
    # Objetivos em {id: true}, com `text` e `status`.
    assert clean["quests"][0]["stages"] == [{"id": "obSubir", "title": "Subir a escada", "done": False}]

    # Início: `locations` é lista de ids.
    assert clean["start_setups"] == {"stCais": {
        "location": "Cais", "location_id": "locCais", "items": [{"name": "Corda", "qty": 1, "id": "itCorda"}],
        "quests": [voyage_creator._quest_id("qLuz")]}}
    assert clean["map"]["start_id"] == "locCais"

    # Gatilhos nas formas reais de condição e efeito.
    triggers = {row["voyage_id"]: row for row in clean["triggers"]}
    quest = voyage_creator._quest_id("qLuz")
    assert triggers["trFarol"]["when"] == [{"fact": "location", "location_id": "locFarol", "label": "Farol Velho"}]
    assert triggers["trVence"]["when"] == [{"fact": "quest", "quest_id": quest, "op": "eq", "value": "completed"}]
    assert triggers["trVence"]["apply"] == [{"type": "end_game", "result": "win"}]
    assert triggers["trItem"]["when"] == [{"fact": "item", "name": "Lamparina", "item_id": "itLamp", "op": "gte", "qty": 1}]
    assert triggers["trItem"]["apply"] == [{"quest_id": quest, "status": "accepted"}]
    assert triggers["trGrupo"]["apply"] == [
        {"type": "party_add", "name": "Tito", "card_id": "npcTito"},
        {"type": "event_start", "event_id": clean["events"][0]["id"]}]

    # Seções de regra pelos nomes reais.
    levels = clean["success_levels"]
    assert levels["critical_failure"]["name"] == "Desastre" and levels["mixed"]["name"] == "Raspando"
    # O documento real mede o vínculo de -100 a 100; o motor guarda de 0 a 100.
    assert clean["relationship_stages"] == [{"name": "Estranho", "min": 0}, {"name": "Conhecido", "min": 50},
                                            {"name": "Aliado", "min": 75}]
    skills = clean["skill_settings"]
    assert (skills["start_xp"], skills["xp_per_level"], skills["max_level"]) == (0, 35, 8)
    assert (skills["learn_chance"], skills["char_xp_per_level"]) == (0.2, 4)
    # XP por faixa: pelo id da faixa no documento.
    assert skills["xp"]["failure"] == 10 and skills["xp"]["mixed"] == 30 and skills["xp"]["critical_success"] == 60
    progression = clean["level_progression"]
    assert (progression["first_level_xp"], progression["extra_xp_per_level"], progression["max_level"]) == (120, 60, 12)
    assert (progression["attribute_every"], progression["attribute_points"]) == (5, 1)
    assert (progression["trait_every"], progression["trait_picks"], progression["discovery_xp"]) == (2, 2, 30)
    assert progression["titles"] == [{"level": 3, "title": "Grumete"}]
    assert clean["end_game"] == {"win": {"instructions": "Feche com o farol aceso."},
                                 "lose": {"instructions": "Feche com a costa às escuras."}}
    assert clean["death"] == {"permadeath": False, "instructions": "A maré devolve o corpo à praia."}
    assert clean["attribute_names"] == {"con": {"name": "Vigor"}, "int": {"name": "Astúcia"}}
    assert clean["location_settings"] == {"encounters_enabled": True, "region_size": 20}
    assert [(row["name"], row.get("description")) for row in clean["encounters"]] == [
        ("Neblina", "Fecha em minutos."), ("Gaivotas", None)]
    settings = clean["item_settings"]
    assert settings["currency"] == "conchas" and settings["categories"] == ["luz", "ferramenta"]
    assert settings["slots"] == [{"slot": "mão", "category": "luz", "qty": 1}]
    assert settings["starting_items"] == [{"name": "Lamparina", "qty": 1, "id": "itLamp"}]
    assert clean["ai_tasks"] == {"story": "Sempre cite o mar.", "dialogue": "Falas secas.",
                                 "image": {"npc": "retrato a óleo", "location": "aquarela"}}
    assert clean["random_names"] == {"female": ["Alba", "Dora"], "male": ["Nuno"]}
    assert clean["archetypes"] == {"character": {"Faroleiro": "Vive da luz."}}
    assert clean["author_seeds"] == {"mar": "o mar cobra"} and clean["tips"]["tips"] == ["Leve luz."]
    assert report["skipped"] == {"TriggerDefinition": 2} and warnings == []


def test_old_field_names_still_map_every_section():
    """Os nomes que supúnhamos antes da conferência com o validador continuam lidos (arquivos antigos)."""
    scenario, clean, report, warnings = converted(legacy_world())
    cards = {card["sheet"]["voyage_id"]: card for card in scenario["story_cards"]}

    # Locais: posição em km (célula da região × tamanho + x,y), região, oculto e rotas.
    assert cards["locFarol"]["sheet"]["coordinates"] == {"x": 2, "y": 3}
    assert cards["locCharco"]["sheet"]["coordinates"] == {"x": 21, "y": 1}
    assert cards["locFarol"]["sheet"]["region"] == "Costa Norte" and cards["locGruta"]["sheet"]["hidden"] is True
    links = {(row["from_id"], row["to_id"]): row for row in clean["map"]["links"]}
    assert ("locFarol", "locCais") in links and links[("locFarol", "locGruta")]["hidden"] is True
    # A estrada entre regiões evita o local oculto.
    assert ("locCharco", "locCais") in links and links[("locCharco", "locCais")]["hidden"] is False
    assert clean["map"]["start"] == "Cais" and clean["map"]["start_id"] == "locCais"

    # NPC: personalidade, segredo, local, facção, tipo e voz.
    bruma = cards["npcBruma"]["sheet"]
    assert bruma["personality"] == "Seca e leal." and bruma["notes"] == "Sabe do contrabando."
    assert (bruma["location"], bruma["location_id"]) == ("Farol Velho", "locFarol")
    assert (bruma["faction"], bruma["faction_id"]) == ("Guarda do Farol", "facGuarda")
    assert bruma["npc_type"] == "Vigia" and bruma["voice_id"] == "voBruma"
    assert cards["lore1"]["entry"] == "A cada sete anos o mar sobe até a torre."

    faction = clean["factions"][0]
    assert faction["secret"] == "Vendem a luz aos contrabandistas."
    assert faction["members"] == ["Irmã Bruma", "Tito"] and faction["member_ids"] == ["npcBruma", "npcTito"]

    premade = clean["premade_characters"][0]
    assert premade["backstory"] == "Perdeu o barco na última maré."
    assert premade["traits"] == ["Marinheiro"] and premade["trait_ids"] == ["trMar"]
    # "Vigor" é o atributo do autor; aqui ele ocupa a constituição do pacote de regras.
    assert premade["attributes"] == {"con": 2}
    assert premade["items"] == [{"name": "Lamparina", "qty": 2, "id": "itLamp"}]

    calm, hard = clean["game_modes"]
    assert calm["difficulty"] == "easy" and hard["difficulty"] == "hard"
    assert calm["npc_instructions"] == "NPCs ajudam." and calm["ask_narrator_prompt"] == "Responda curto."
    assert clean["default_mode"] == "mode-1"

    assert clean["arcs"][0]["title"] == "A luz roubada" and clean["arcs"][0]["secrets"] == ["A Guarda vendeu a lente."]
    assert clean["quests"][0]["arc_id"] == clean["arcs"][0]["id"]
    assert clean["events"][0]["beats"] == "O vento vira e o mar engrossa." and clean["events"][0]["target_turns"] == 4
    assert clean["voices"] == [{"id": "vobruma", "voyage_id": "voBruma", "name": "Bruma", "voice": "voz-grave",
                                "speed": 0.9, "tags": []}]

    trait = clean["traits"][0]
    assert trait["category"] == "Ofício" and trait["narrative"] == "Nunca enjoa."
    assert trait["attributes"] == {"con": 1} and trait["resources"] == {"Fôlego": 2}
    assert trait["powers"] == ["Facho"] and trait["items"] == [{"name": "Lamparina", "qty": 1, "id": "itLamp"}]
    kind = clean["npc_types"][0]
    assert kind["resistances"] == ["fogo"] and kind["vulnerabilities"] == ["frio"] and kind["immunities"] == ["veneno"]
    assert kind["hp_mult"] == 1.5 and kind["powers"] == ["Facho"] and kind["items"] == ["Lamparina"]
    assert clean["regions"][0]["realm"] == "Mar de Cima" and clean["regions"][0]["npc_level"] == [1, 3]

    # Regras em seções: faixas de desfecho na faixa fixa mais próxima, com nome e prompt do autor.
    levels = clean["success_levels"]
    assert levels["critical_failure"]["name"] == "Desastre" and levels["failure"]["name"] == "Tropeço"
    assert levels["mixed"] == {"name": "Raspando", "prompt": "Consegue por pouco."}
    assert levels["critical_success"]["name"] == "Limpo"
    assert [row["name"] for row in clean["relationship_stages"]] == ["Estranho", "Conhecido", "Aliado"]
    assert clean["skill_settings"]["xp_per_level"] == 40 and clean["skill_settings"]["max_level"] == 8
    assert clean["level_progression"]["first_level_xp"] == 120
    assert clean["level_progression"]["titles"] == [{"level": 3, "title": "Grumete"}]
    assert clean["end_game"]["win"]["instructions"] == "Feche com o farol aceso."
    assert clean["end_game"]["lose"]["instructions"] == "Feche com a costa às escuras."
    assert clean["attribute_names"]["con"] == {"name": "Vigor", "short": "VIG"}
    assert clean["attribute_names"]["int"]["name"] == "Astúcia"
    assert clean["location_settings"]["region_size"] == 20 and clean["location_settings"]["encounter_chance"] == 0.2
    assert [row["name"] for row in clean["encounters"]] == ["Neblina", "Gaivotas"]
    assert clean["item_settings"]["currency"] == "conchas" and clean["item_settings"]["tiers"] == ["comum", "raro"]
    assert clean["item_settings"]["starting_items"] == [{"name": "Lamparina", "qty": 1, "id": "itLamp"}]
    assert clean["quest_guidance"] == "Missões curtas, no mar." and clean["narrator"] == "Frases curtas, cheiro de sal."
    assert clean["replacements"] == {"Bruma": ["Névoa", "Cerração"], "Elara": ["Dora"]}

    assert clean["start_setups"] == {"stCais": {
        "location": "Cais", "location_id": "locCais", "items": [{"name": "Corda", "qty": 1, "id": "itCorda"}],
        "quests": [voyage_creator._quest_id("qLuz")], "mode": "mode-2"}}
    assert clean["ai_tasks"] == {"story": "Sempre cite o mar.", "dialogue": "Falas secas.",
                                 "image": {"npc": "retrato a óleo", "location": "aquarela"}}
    assert clean["random_names"] == {"female": ["Alba", "Dora"], "male": ["Nuno"]}
    assert clean["archetypes"] == {"character": [{"name": "Faroleiro"}]}
    assert clean["author_seeds"] == ["o mar cobra"] and clean["tips"] == {"tips": ["Leve luz."]}
    assert report["skipped"] == {"MusicCue": 1, "TriggerDefinition": 2} and warnings == []


def test_preview_of_the_real_shape_says_which_sections_stay_in_the_document(client):
    report = client.post(PREVIEW, json={"document": rich_world()}).json()
    assert report["ok"], report["errors"]
    # Seções reais que o motor não tem como usar: ficam no documento guardado e voltam na exportação.
    assert report["ignored_sections"] == ["aiInstructions.generateTrivia", "combatSettings", "gameplayMusicSettings",
                                          "mods", "otherSettings"]
    rows = {row["key"]: row for row in report["sections"]}
    assert rows["triggers"] == {"key": "triggers", "found": 8, "kept": 6, "dropped": 2}
    assert rows["arcs"]["kept"] == 1 and rows["quests"]["kept"] == 1 and rows["traits"]["kept"] == 1


def test_preview_reports_sections_triggers_and_what_stays_in_the_document(client):
    report = client.post(PREVIEW, json={"document": legacy_world()}).json()
    assert report["ok"], report["errors"]
    assert report["ignored_sections"] == ["aiInstructions.generateTrivia", "musicSettings", "storySettings.tone"]
    rows = {row["key"]: row for row in report["sections"]}
    assert rows["triggers"] == {"key": "triggers", "found": 7, "kept": 5, "dropped": 2}
    assert rows["story_cards.location"] == {"key": "story_cards.location", "found": 4, "kept": 4, "dropped": 0}
    assert rows["MusicCue"]["dropped"] == 1
    assert {row["id"]: row["reason"] for row in report["dropped_triggers"]} == {
        "trScript": "tem script em JavaScript", "trSemPar": "condição sem equivalente: time-of-day"}
    # Um efeito sem equivalente não derruba o gatilho: fica o que mapeia e o resto é dito.
    assert report["partial_triggers"] == [{"id": "trParcial", "name": "Sino", "dropped": ["music-track-set"]}]
    assert report["source"] == {"format": "voyage-v38", "engine_version": "38.4", "version_status": "current"}
    assert report["size"]["limit"] == world.MAX_CHARS and 0 < report["size"]["chars"] < 120_000


def test_start_of_the_real_shape_brings_location_quests_and_items(client):
    sid = imported(client, rich_world())
    created = client.post("/api/adventures", json={"scenario_id": sid, "start_id": "stCais", "premade_name": "Brisa"})
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    view = client.get(f"/api/adventures/{aid}/sim").json()
    assert view["quests"][0]["status"] == "accepted"
    items = {row["name"]: row["qty"] for row in view["actor"]["inventory"]}
    assert items["Corda"] == 1 and items["Lamparina"] >= 1
    with db.session() as conn:
        from app import world_map
        assert world_map.current_location(conn, aid)["title"] == "Cais"


def test_start_brings_location_quests_mode_and_items(client):
    # O modo do início e os itens do personagem pronto só existem nos nomes antigos.
    sid = imported(client, legacy_world())
    created = client.post("/api/adventures", json={"scenario_id": sid, "start_id": "stCais", "premade_name": "Brisa"})
    assert created.status_code == 201, created.text
    aid = created.json()["id"]
    view = client.get(f"/api/adventures/{aid}/sim").json()
    assert view["quests"][0]["status"] == "accepted"
    items = {row["name"]: row["qty"] for row in view["actor"]["inventory"]}
    # Corda do início, lamparina do mundo (1) e as do personagem pronto.
    assert items["Corda"] == 1 and items["Lamparina"] >= 3
    with db.session() as conn:
        from app import world_map
        sim = db.get_adventure(conn, aid)["sim_state"]
        assert sim["mode"] == "mode-2" and "start_items" not in sim
        assert world_map.current_location(conn, aid)["title"] == "Cais"
    # O modo que o jogador escolhe na criação vale mais que o do início.
    other = client.post("/api/adventures", json={"scenario_id": sid, "start_id": "stCais", "initial_mode": "mode-1",
                                                 "character_name": "Lia"})
    with db.session() as conn:
        assert db.get_adventure(conn, other.json()["id"])["sim_state"]["mode"] == "mode-1"


def test_world_name_filter_rewrites_the_narration(client):
    from app import mods
    sid = imported(client, rich_world())
    aid = client.post("/api/adventures", json={"scenario_id": sid, "character_name": "Brisa"}).json()["id"]
    # "Bruma" é nome de uma ficha do mundo e fica; "Elara" é trocado.
    assert mods.apply_replacements(aid, "Elara acena para Bruma.") == "Dora acena para Bruma."


def test_faction_secret_reaches_the_narrator_but_not_the_player(client):
    sid = imported(client, rich_world())
    aid = client.post("/api/adventures", json={"scenario_id": sid, "character_name": "Brisa"}).json()["id"]
    assert "Vendem a luz" not in client.get(f"/api/adventures/{aid}/sim").text
    with db.session() as conn:
        sim = db.get_adventure(conn, aid)["sim_state"]
    from app.sim import society
    assert "Vendem a luz aos contrabandistas." in society.factions_block(sim)
    assert "secret" not in society.public_faction(next(iter(society.factions_of(sim).values())))


# --- 4. gatilhos tipo a tipo --------------------------------------------------------

def _refs():
    refs = voyage_creator._Refs()
    refs.items = {"it": "Lamparina"}
    refs.quests = {"q": voyage_creator._quest_id("q")}
    refs.locations = {"loc": "Farol"}
    refs.npcs = {"npc": "Bruma"}
    refs.resources = {"res": "Fôlego", "hp": voyage_creator._HEALTH}
    refs.traits = {"tr": "Marinheiro"}
    refs.factions = {"fac": "faction-1"}
    refs.events = {"ev": "tempestade"}
    return refs


CONDITIONS = {
    "story": {"query": "a porta abre"},
    "action": {"query": "abre a porta"},
    "action-text": {"operator": "contains", "value": "porta"},
    "game-tick": {"operator": "greaterThanOrEqual", "value": 5},
    "player-level": {"operator": "greaterThanOrEqual", "value": 2},
    "player-resource": {"resource": "res", "operator": "lessThan", "value": 3},
    "player-traits": {"operator": "contains", "value": "tr"},
    "read-number": {"key": "passos", "operator": "equals", "value": 3},
    "read-string": {"key": "senha", "operator": "equals", "value": "mar"},
    "read-boolean": {"key": "viu", "operator": "equals", "value": True},
    "player-item": {"item": "it", "operator": "greaterThanOrEqual", "value": 1},
    "party-location": {"operator": "equals", "value": "loc"},
    "quest-status": {"questId": "q", "operator": "equals", "value": "completed"},
    "party-member": {"npc": "npc"}, "npc-in-party": {"npc": "npc"},
    "npc-relationship": {"npc": "npc", "operator": "greaterThanOrEqual", "value": 20},
    "faction-reputation": {"faction": "fac", "operator": "greaterThanOrEqual", "value": 10},
    "game-ended": {"value": "win"},
    "time-of-day": {"operator": "equals", "value": "night"}, "npc-health": {"npc": "npc", "value": 0},
    "npc-location": {"npc": "npc", "location": "loc"}, "read-array": {"key": "lista", "value": "x"},
    "player-gold": {"operator": "greaterThan", "value": 5}, "player-skill": {"skill": "s", "value": 2},
    "player-attribute": {"attribute": "vigor", "value": 2}, "location-visited": {"location": "loc"},
}
EFFECTS = {
    "story": {"instruction": "A porta range."},
    "item-add": {"item": "it", "quantity": 1}, "item-remove": {"item": "it", "quantity": 1},
    "player-experience": {"operator": "add", "value": 10},
    "player-resource": {"resource": "res", "operator": "add", "value": 2},
    "player-traits": {"operator": "add", "value": "tr"},
    "write-number": {"key": "passos", "operator": "add", "value": 1},
    "write-string": {"key": "senha", "operator": "set", "value": "mar"},
    "write-boolean": {"key": "viu", "operator": "set", "value": True},
    "quest-init": {"operator": "set", "value": "q"}, "quest-accept": {"operator": "set", "value": "q"},
    "quest-plan": {"operator": "set", "value": "q"},
    "quest-complete": {"questId": "q"}, "quest-fail": {"questId": "q"}, "quest-progress": {"questId": "q"},
    "quest-objective-complete": {"questId": "q", "objectiveId": "ob"},
    "win-game": {}, "lose-game": {}, "end-game": {},
    "npc-in-party": {"operator": "set", "value": True, "npc": "npc"},
    "party-add": {"npc": "npc"}, "party-remove": {"npc": "npc"},
    "faction-reputation": {"faction": "fac", "operator": "add", "value": 5},
    "narrative-event-start": {"eventId": "ev"},
    "location-move": {"location": "loc"}, "music-track-set": {"trackId": "x"}, "music-track-clear": {},
    "write-array": {"key": "lista", "operator": "push", "value": "x"}, "npc-health": {"npc": "npc", "value": 0},
    "npc-location": {"npc": "npc", "location": "loc"}, "time-advance": {"value": 2},
    "player-gold": {"operator": "add", "value": 5}, "player-level": {"operator": "add", "value": 1},
    "image-show": {"url": "x"},
}


# As formas que supúnhamos antes da conferência com o validador: arquivos antigos as usam.
OLD_CONDITIONS = {
    "player-item": {"item": "it", "operator": "has"},
    "party-location": {"location": "loc"},
    "quest-status": {"quest": "q", "status": "completed"},
}
OLD_EFFECTS = {
    "quest-init": {"value": "q"}, "quest-accept": {"value": "q"}, "quest-plan": {"value": "q"},
    "win-game": {"instruction": "Venceu."},
    "narrative-event-start": {"event": "ev"},
}


@pytest.mark.parametrize("kind", sorted(OLD_CONDITIONS))
def test_old_condition_shape_reads_the_same_as_the_real_one(kind):
    old = voyage_creator._condition({"type": kind, **OLD_CONDITIONS[kind]}, _refs())
    assert old and old == voyage_creator._condition({"type": kind, **CONDITIONS[kind]}, _refs())


@pytest.mark.parametrize("kind", sorted(OLD_EFFECTS))
def test_old_effect_shape_is_still_read(kind):
    old = voyage_creator._effect({"type": kind, **OLD_EFFECTS[kind]}, _refs())
    real = voyage_creator._effect({"type": kind, **EFFECTS[kind]}, _refs())
    # O texto do final só existe na forma antiga; o resto é igual.
    assert old and {key: value for key, value in old.items() if key != "text"} == real
    if kind == "win-game":
        assert old["text"] == "Venceu."


def test_party_effect_reads_the_real_form_and_refuses_what_has_no_pair():
    refs = _refs()
    row = {"type": "npc-in-party", "operator": "set", "npc": "npc"}
    assert voyage_creator._effect({**row, "value": True}, refs) == {"type": "party_add", "name": "Bruma", "card_id": "npc"}
    assert voyage_creator._effect({**row, "value": False}, refs) == {
        "type": "party_remove", "name": "Bruma", "card_id": "npc"}
    assert voyage_creator._effect({**row, "operator": "toggle"}, refs) is None
    assert voyage_creator._effect({**row, "npc": "outro"}, refs) is None


def test_samples_cover_the_whole_type_table():
    assert set(CONDITIONS) == set(voyage_creator.TRIGGER_TYPES["conditions"])
    assert set(EFFECTS) == set(voyage_creator.TRIGGER_TYPES["effects"])


@pytest.mark.parametrize("kind", sorted(CONDITIONS))
def test_condition_type_maps_as_the_table_says(kind):
    clause = voyage_creator._condition({"type": kind, **CONDITIONS[kind]}, _refs())
    if voyage_creator.TRIGGER_TYPES["conditions"][kind] is None:
        assert clause is None
        return
    assert clause, kind
    # O que mapeia é uma cláusula que o motor aceita num gatilho.
    config = {"triggers": [{"id": "t", "when": [clause], "apply": [{"type": "story", "text": "ok"}]}],
              "quests": [{"id": voyage_creator._quest_id("q"), "title": "Q", "status": "available"}],
              "factions": [{"id": "faction-1", "name": "F", "description": ""}]}
    clean, errors, _warnings = world.validate(config)
    assert not errors and clean["triggers"][0]["when"], errors


@pytest.mark.parametrize("kind", sorted(EFFECTS))
def test_effect_type_maps_as_the_table_says(kind):
    effect = voyage_creator._effect({"type": kind, **EFFECTS[kind]}, _refs())
    if voyage_creator.TRIGGER_TYPES["effects"][kind] is None:
        assert effect is None
        return
    assert effect, kind
    config = {"triggers": [{"id": "t", "when": [{"fact": "turn", "op": "gte", "value": 1}], "apply": [effect]}],
              "quests": [{"id": voyage_creator._quest_id("q"), "title": "Q", "status": "available",
                          "stages": [{"id": "ob", "title": "Objetivo", "done": False}]}],
              "factions": [{"id": "faction-1", "name": "F", "description": ""}],
              "events": [{"id": "tempestade", "title": "T", "beats": "Chove."}]}
    clean, errors, _warnings = world.validate(config)
    assert not errors and clean["triggers"][0]["apply"], errors


def test_new_condition_and_effect_shapes():
    refs = _refs()
    assert voyage_creator._condition({"type": "player-item", "item": "it", "operator": "has"}, refs) == \
        {"fact": "item", "name": "Lamparina", "item_id": "it", "op": "gte", "qty": 1}
    assert voyage_creator._condition({"type": "party-location", "location": "loc"}, refs) == \
        {"fact": "location", "location_id": "loc", "label": "Farol"}
    assert voyage_creator._condition({"type": "quest-status", "quest": "q", "status": "active"}, refs) == \
        {"fact": "quest", "quest_id": voyage_creator._quest_id("q"), "op": "eq", "value": "accepted"}
    assert voyage_creator._effect({"type": "win-game", "instruction": "Venceu."}, refs) == \
        {"type": "end_game", "result": "win", "text": "Venceu."}
    assert voyage_creator._effect({"type": "lose-game"}, refs) == {"type": "end_game", "result": "lose"}
    assert voyage_creator._effect({"type": "end-game"}, refs) == {"type": "end_game", "result": "end"}


def test_trigger_is_kept_when_at_least_one_effect_maps():
    row = {"name": "Misto", "conditions": [{"type": "action", "query": "x"}],
           "effects": [{"type": "music-track-set"}, {"type": "story", "instruction": "y"}, {"type": "image-show"}]}
    trigger, reason, dropped = voyage_creator._trigger("t1", row, _refs())
    assert trigger["apply"] == [{"type": "story", "text": "y"}] and reason == ""
    assert dropped == ["music-track-set", "image-show"]
    none, reason, _ = voyage_creator._trigger("t2", dict(row, effects=[{"type": "image-show"}]), _refs())
    assert none is None and "image-show" in reason


# --- 5. nada que dê para cortar recusa o mundo -----------------------------------------

def test_lists_over_the_cap_are_trimmed_and_bad_rows_dropped(client):
    document = rich_world()
    entities = document["world"]["initialGameState"]["entities"]
    for index in range(10):
        entities[f"gmExtra{index}"] = ent("GameMode", name=f"Modo {index}", instructions="x")
        entities[f"gmExtra{index}"]["components"]["Order"] = {"order": 100 + index}
    entities["resRuim"] = ent("Resource", name="Gold")  # nome reservado: a linha não valida
    report = client.post(PREVIEW, json={"document": document}).json()
    assert report["ok"], report["errors"]
    assert report["preserved"]["game_modes"] == 8
    assert sum("game_modes" in w for w in report["warnings"]) == 1
    assert sum(w.startswith("resources") for w in report["warnings"]) == 1 and report["preserved"]["resources"] == 1
    rows = {row["key"]: row for row in report["sections"]}
    assert rows["game_modes"] == {"key": "game_modes", "found": 12, "kept": 8, "dropped": 4}
    assert client.post(IMPORT, json={"document": document}).status_code == 201


def test_a_real_sized_world_fits_the_save_limit(client):
    document = rich_world()
    entities = document["world"]["initialGameState"]["entities"]
    for index in range(60):
        entities[f"npcBig{index}"] = ent("NPC", name=f"Morador {index}", description="x" * 400)
        entities[f"itBig{index}"] = ent("ItemDefinition", name=f"Objeto {index}", description="y" * 2500)
    r = client.post(IMPORT, json={"document": document})
    assert r.status_code == 201, r.text
    size = r.json()["size"]
    assert 120_000 < size["chars"] <= size["limit"]
    world_view = client.get(f"/api/scenarios/{r.json()['id']}/world").json()
    # E continua salvável no editor.
    assert client.put(f"/api/scenarios/{r.json()['id']}/world", json={"config": world_view["config"]}).status_code == 200


def test_authoring_sections_give_way_before_the_world_is_refused(monkeypatch):
    monkeypatch.setattr(world, "MAX_CHARS", 9000)
    document = rich_world()
    document["world"]["initialGameState"]["randomNames"] = {"female": ["Nome %d" % i for i in range(400)]}
    wrapped, _ = voyage_file.unwrap(document)
    warnings, errors = [], []
    _scenario, _config, clean, _report, size = voyage_file._convert(wrapped, warnings, errors)
    assert not errors and size <= 9000 and "random_names" not in clean
    assert any(w.startswith("random_names") for w in warnings) and clean["quests"]


def test_creator_api_import_uses_the_same_preview_and_report(client, monkeypatch):
    monkeypatch.setattr(voyage_creator, "fetch", lambda *a, **k: copy.deepcopy(rich_world()))
    headers = {"X-Voyage-Key": "test"}
    preview = client.post("/api/scenarios/creator/voyage/worlds/abc/import/preview", headers=headers)
    assert preview.status_code == 200, preview.text
    from_file = client.post(PREVIEW, json={"document": rich_world()}).json()
    assert preview.json() == from_file
    created = client.post("/api/scenarios/creator/voyage/worlds/abc/import", headers=headers)
    assert created.status_code == 201, created.text
    assert created.json()["sections"] == from_file["sections"]
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM scenario_sources WHERE scenario_id=?",
                            (created.json()["id"],)).fetchone()[0] == 1
