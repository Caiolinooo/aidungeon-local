"""Importador e exportador V38 contra o contrato público conferido (Creator API
1.5.0-preview): nomes e formas corrigidos, variações toleradas e versões do motor."""
from __future__ import annotations

import copy
import json
import re

import pytest

from app import db, voyage_file, voyage_version
from voyage_samples import ent, rich_world

IMPORT = "/api/scenarios/world/import-file"
PREVIEW = "/api/scenarios/world/import-file/preview"
ENTITY_ID = re.compile(r"^[A-Za-z0-9_-]{8}$")


def imported(client, document):
    r = client.post(IMPORT, json={"document": document})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def exported(client, sid, query=""):
    r = client.get(f"/api/scenarios/{sid}/world/export-v38{query}")
    assert r.status_code == 200, r.text
    return r.json()["document"], r.json()["report"]


def converted(document):
    wrapped, errors = voyage_file.unwrap(document)
    assert not errors, errors
    warnings, problems = [], []
    scenario, _config, clean, report, _size = voyage_file._convert(wrapped, warnings, problems)
    assert not problems, problems
    return scenario, clean, report, warnings


def world_of(entities, **state):
    return {"world": {"title": "Contrato", "initialGameState": {
        "heroesVersion": 38, "compatibilityRevision": 4, "entities": entities, **state}}}


def save_world(client, sid, change):
    world = client.get(f"/api/scenarios/{sid}/world").json()
    config = world["config"]
    change(config)
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config}, headers={"If-Match": world["etag"]})
    assert saved.status_code == 200, saved.text


def entities_of(document):
    return document["world"]["initialGameState"]["entities"]


# --- nomes e formas do contrato --------------------------------------------------

def test_world_voice_uses_label_and_the_old_name_is_still_read(client):
    document = world_of({
        "voDocumen": ent("WorldVoice", label="Rouca", voiceTag="voz-rouca", speed=1.1),
        "voAntiga1": ent("WorldVoice", name="Antiga", voiceTag="voz-antiga"),
    })
    _scenario, clean, report, _warnings = converted(document)
    assert [(v["name"], v["voice"], v["voyage_id"]) for v in clean["voices"]] == \
        [("Rouca", "voz-rouca", "voDocumen"), ("Antiga", "voz-antiga", "voAntiga1")]
    assert "WorldVoice" not in report["skipped"]

    sid = imported(client, copy.deepcopy(document))

    def rename(config):
        for voice in config["voices"]:
            voice["name"] += " 2"
        config["voices"].append({"id": "nova", "name": "Nova", "voice": "voz-nova", "speed": 1.0})
    save_world(client, sid, rename)
    out, _report = exported(client, sid)
    entities = entities_of(out)
    # Cada registro continua com o nome de campo que já usava; o novo sai com o do contrato.
    assert entities["voDocumen"]["components"]["WorldVoice"]["label"] == "Rouca 2"
    assert entities["voAntiga1"]["components"]["WorldVoice"] == {"name": "Antiga 2", "voiceTag": "voz-antiga"}
    new = [e["components"]["WorldVoice"] for key, e in entities.items() if key not in ("voDocumen", "voAntiga1")]
    assert new == [{"label": "Nova", "voiceTag": "voz-nova", "speed": 1.0}]


def test_records_without_order_come_after_the_ordered_ones():
    entities = {
        "semOrdem": ent("ItemDefinition", name="Sem ordem"),
        "segundo0": {"components": {"ItemDefinition": {"name": "Segundo"}, "Order": {"order": 2}}},
        "primeiro": {"components": {"ItemDefinition": {"name": "Primeiro"}, "Order": {"order": 1}}},
        "semOrde2": ent("ItemDefinition", name="Sem ordem 2"),
    }
    _scenario, clean, _report, _warnings = converted(world_of(entities))
    assert [item["name"] for item in clean["items"]] == ["Primeiro", "Segundo", "Sem ordem", "Sem ordem 2"]


def test_npc_type_damage_lists_are_the_documented_shape_and_the_table_is_tolerated(client):
    document = world_of({
        "ntListas": ent("NPCType", name="Morto-vivo", description="", vulnerabilities=["fogo"], resistances=["frio"],
                        immunities=["veneno"]),
        "ntTabela": ent("NPCType", name="Golem", description="", damageResponses={"raio": "vulnerable"}),
    })
    _scenario, clean, _report, _warnings = converted(document)
    undead, golem = clean["npc_types"]
    assert (undead["vulnerabilities"], undead["resistances"], undead["immunities"]) == (["fogo"], ["frio"], ["veneno"])
    assert golem["vulnerabilities"] == ["raio"]

    sid = imported(client, copy.deepcopy(document))

    def change(config):
        config["npc_types"][0]["resistances"] = ["frio", "sombra"]
        config["npc_types"][1]["immunities"] = ["veneno"]
        config["npc_types"].append({"name": "Espectro", "description": "Frio.", "immunities": ["corte"]})
    save_world(client, sid, change)
    out, _report = exported(client, sid)
    entities = entities_of(out)
    assert entities["ntListas"]["components"]["NPCType"]["resistances"] == ["frio", "sombra"]
    # Quem já usava a tabela continua com ela.
    assert entities["ntTabela"]["components"]["NPCType"]["damageResponses"] == \
        {"raio": "vulnerable", "veneno": "immune"}
    new = next(e["components"]["NPCType"] for key, e in entities.items() if key not in ("ntListas", "ntTabela"))
    assert new == {"name": "Espectro", "description": "Frio.", "vulnerabilities": [], "resistances": [],
                   "immunities": ["corte"]}


def test_server_managed_components_are_not_reported_and_stay_in_the_file(client):
    document = world_of({
        "ptGrupo01": ent("Party", name="Grupo", members=["pcHeroi01"]),
        "pcHeroi01": ent("PlayerCharacter", name="Heroína"),
        "npcAna01": ent("NPC", name="Ana", description="Ferreira."),
    })
    scenario, _clean, report, _warnings = converted(document)
    assert [card["title"] for card in scenario["story_cards"]] == ["Ana"]
    assert report["skipped"] == {} and "Party" not in report["found"] and "PlayerCharacter" not in report["found"]
    sid = imported(client, copy.deepcopy(document))
    out, _report = exported(client, sid)
    assert out == document


def test_renaming_an_npc_updates_proper_name_only_when_it_was_the_same_name(client):
    document = world_of({
        "npcIgual1": ent("NPC", name="Tito", properName="Tito", description="Barqueiro."),
        "npcOutro1": ent("NPC", name="O velho do cais", properName="Nuno", description="Pescador."),
    })
    sid = imported(client, copy.deepcopy(document))
    cards = client.get(f"/api/scenarios/{sid}").json()["story_cards"]
    for card in cards:
        card["title"] = {"Tito": "Tito Remo", "O velho do cais": "O velho da praia"}[card["title"]]
    assert client.put(f"/api/scenarios/{sid}", json={"story_cards": cards}).status_code == 200
    out, report = exported(client, sid)
    entities = entities_of(out)
    assert entities["npcIgual1"]["components"]["NPC"] == \
        {"name": "Tito Remo", "properName": "Tito Remo", "description": "Barqueiro."}
    assert entities["npcOutro1"]["components"]["NPC"] == \
        {"name": "O velho da praia", "properName": "Nuno", "description": "Pescador."}
    assert any("properName continua 'Nuno'" in note for note in report["notes"])


def test_new_records_follow_the_documented_entity_shape(client):
    created = client.post("/api/scenarios", json={
        "title": "Forma", "tags": [f"etiqueta-muito-comprida-numero-{n}" for n in range(12)],
        "story_starts": [{"title": "Início", "text": "Você chega."}],
        "story_cards": [{"title": "Torre", "type": "location", "entry": "Alta.", "triggers": ["Torre"],
                         "sheet": {"areas": [{"name": "Topo", "description": "Venta."}]}}]})
    sid = created.json()["id"]
    assert client.put(f"/api/scenarios/{sid}/world", json={"config": {
        "rules": "d20", "items": [{"name": "Corda"}]}}).status_code == 200
    document, report = exported(client, sid, "?extension=false")
    world = document["world"]
    state = world["initialGameState"]
    # O exportador declara a versão que escreve, no documento e no relatório.
    assert (state["heroesVersion"], state["compatibilityRevision"]) == voyage_version.CURRENT == (38, 4)
    assert report["version"] == {"heroesVersion": 38, "compatibilityRevision": 4, "label": "38.4",
                                 "status": "current"}
    by_kind = {}
    for key, entity in state["entities"].items():
        assert entity["id"] == key and set(entity) == {"id", "components"}
        assert isinstance(entity["components"]["Order"]["order"], int)
        kind = next(k for k in entity["components"] if k != "Order")
        by_kind[kind] = (key, entity["components"][kind])
    # Ids novos de ficha, item e área têm oito caracteres do alfabeto do contrato.
    for kind in ("Location", "Area", "ItemDefinition"):
        assert ENTITY_ID.match(by_kind[kind][0]), by_kind[kind][0]
    area_id, area = by_kind["Area"]
    assert area == {"name": "Topo", "description": "Venta.", "paths": []}
    # Toda área é listada pelo local dono, como {id: true}.
    assert by_kind["Location"][1]["areas"] == {area_id: True}
    assert len(world["tags"]) == 10 and all(len(tag) <= 25 for tag in world["tags"])
    assert any("Etiquetas" in note for note in report["notes"])


def test_a_mod_file_is_imported_with_a_warning(client):
    document = world_of({"npcAna01": ent("NPC", name="Ana", description="")})
    document["world"]["isMod"] = True
    report = client.post(PREVIEW, json={"document": document}).json()
    assert report["ok"] and any("mod" in warning for warning in report["warnings"])


# --- versões do motor ---------------------------------------------------------------

def test_current_version_has_no_version_warning(client):
    report = client.post(PREVIEW, json={"document": rich_world()}).json()
    assert report["ok"] and report["source"]["version_status"] == "current"
    assert not any("motor" in w or "versão" in w for w in report["warnings"])


def old_world():
    """Mundo de um motor mais antigo: listas no topo em vez de entidades (array e objeto com chave)."""
    return {"world": {"title": "Mundo antigo", "initialGameState": {
        "heroesVersion": 37, "compatibilityRevision": 2,
        "npcs": {"npcTito": {"name": "Tito", "description": "Barqueiro.", "currentLocation": "locCais"}},
        "locations": {"locCais": {"name": "Cais", "description": "Tábuas."}},
        "itemTypes": [{"id": "itCorda", "name": "Corda", "description": "Dez braças."},
                      {"name": "Remo", "description": "De carvalho."}],
        "storyStarts": [{"id": "stCais", "name": "Chegada", "storyStart": "Você desce no cais.",
                         "location": "locCais", "startingItems": [{"item": "itCorda", "quantity": 1}]}],
        "worldVoices": [{"id": "voTito", "label": "Tito", "voiceTag": "voz-grave"}],
        "storySettings": {"worldBackground": "Maré baixa."},
        "campoDoFuturo": {"x": 1},
    }}}


def test_older_world_lists_are_read_as_entities_with_a_warning(client):
    source = old_world()
    report = client.post(PREVIEW, json={"document": copy.deepcopy(source)}).json()
    assert report["ok"], report["errors"]
    assert report["source"] == {"format": "voyage-v38", "engine_version": "37.2", "version_status": "older"}
    assert any("mais antigo" in w for w in report["warnings"])
    assert any("npcs → NPC (1)" in w and "itemTypes → ItemDefinition (2)" in w for w in report["warnings"])
    assert report["preserved"]["story_cards.character"] == 1 and report["preserved"]["items"] == 2
    # A lista convertida não aparece como seção ignorada; o que ninguém lê, sim.
    assert report["ignored_sections"] == ["campoDoFuturo"]

    sid = imported(client, copy.deepcopy(source))
    scenario = client.get(f"/api/scenarios/{sid}").json()
    tito = next(c for c in scenario["story_cards"] if c["title"] == "Tito")
    # A chave da lista antiga vira o id: a referência do próprio documento continua valendo.
    assert tito["sheet"]["voyage_id"] == "npcTito" and tito["sheet"]["location_id"] == "locCais"
    world = client.get(f"/api/scenarios/{sid}/world").json()
    assert world["source"]["engine_version"] == "37.2"
    assert world["config"]["start_setups"]["stCais"]["items"] == [{"name": "Corda", "qty": 1, "id": "itCorda"}]
    with db.session() as conn:
        stored = conn.execute("SELECT document FROM scenario_sources WHERE scenario_id=?", (sid,)).fetchone()
    assert json.loads(stored["document"]) == source

    # Sem edição, o arquivo antigo sai como veio, com a versão dele.
    document, report = exported(client, sid)
    assert document == source and report["version"]["label"] == "37.2" and report["version"]["status"] == "older"

    # Com edição, sai no formato atual (entidades) e declara a versão atual.
    tito["entry"] = "Barqueiro velho."
    assert client.put(f"/api/scenarios/{sid}", json={"story_cards": scenario["story_cards"]}).status_code == 200
    document, report = exported(client, sid)
    state = document["world"]["initialGameState"]
    assert not any(name in state for name in voyage_version.OLD_LISTS)
    assert state["entities"]["npcTito"]["components"]["NPC"]["description"] == "Barqueiro velho."
    assert state["entities"]["locCais"]["components"]["Location"]["name"] == "Cais"
    assert (state["heroesVersion"], state["compatibilityRevision"]) == (38, 4) and state["campoDoFuturo"] == {"x": 1}
    assert report["version"]["label"] == "38.4" and any("mais antigo" in note for note in report["notes"])
    # E o arquivo exportado é lido de volta como um mundo atual.
    again = client.post(PREVIEW, json={"document": document}).json()
    assert again["ok"] and again["source"]["version_status"] == "current"
    assert again["preserved"]["story_cards.character"] == 1 and again["preserved"]["items"] == 2


def test_older_version_without_old_lists_is_only_a_warning(client):
    document = world_of({"npcAna01": ent("NPC", name="Ana", description="")})
    document["world"]["initialGameState"]["compatibilityRevision"] = 3
    report = client.post(PREVIEW, json={"document": document}).json()
    assert report["ok"] and report["source"]["version_status"] == "older"
    assert any("38.3" in w and "mais antigo" in w for w in report["warnings"])


def test_newer_version_imports_with_a_warning_and_keeps_unknown_fields(client):
    source = world_of({
        "npcAna01": ent("NPC", name="Ana", description="Ferreira.", campoNovo={"a": [1, 2]}),
        "novidade": ent("ComponenteDoFuturo", name="Algo", valor=3),
    }, secaoDoFuturo={"ligado": True})
    source["world"]["initialGameState"].update(heroesVersion=39, compatibilityRevision=0)
    report = client.post(PREVIEW, json={"document": copy.deepcopy(source)}).json()
    assert report["ok"], report["errors"]
    assert report["source"]["engine_version"] == "39.0" and report["source"]["version_status"] == "newer"
    assert any("mais novo" in w and "39.0" in w for w in report["warnings"])
    assert report["skipped"] == {"ComponenteDoFuturo": 1} and "secaoDoFuturo" in report["ignored_sections"]

    sid = imported(client, copy.deepcopy(source))
    document, report = exported(client, sid)
    assert document == source and report["version"]["status"] == "newer"
    # Editar o que é conhecido não derruba o que é desconhecido nem troca a versão declarada.
    cards = client.get(f"/api/scenarios/{sid}").json()["story_cards"]
    cards[0]["entry"] = "Ferreira da vila."
    assert client.put(f"/api/scenarios/{sid}", json={"story_cards": cards}).status_code == 200
    document, report = exported(client, sid)
    state = document["world"]["initialGameState"]
    assert state["entities"]["npcAna01"]["components"]["NPC"] == \
        {"name": "Ana", "description": "Ferreira da vila.", "campoNovo": {"a": [1, 2]}}
    assert state["entities"]["novidade"] == source["world"]["initialGameState"]["entities"]["novidade"]
    assert state["secaoDoFuturo"] == {"ligado": True}
    assert (state["heroesVersion"], state["compatibilityRevision"]) == (39, 0)
    assert any("mais nova" in note for note in report["notes"])


@pytest.mark.parametrize("markers, needle", [
    ({}, "versão do motor"),
    ({"heroesVersion": 38}, "compatibilityRevision"),
])
def test_missing_version_markers_are_a_warning_not_a_failure(client, markers, needle):
    document = {"world": {"title": "Sem versão", "initialGameState": {
        **markers, "entities": {"npcAna01": ent("NPC", name="Ana", description="")}}}}
    report = client.post(PREVIEW, json={"document": document}).json()
    assert report["ok"] and report["source"]["version_status"] == "unknown"
    assert any(needle in w and "38.4" in w for w in report["warnings"])
    assert client.post(IMPORT, json={"document": document}).status_code == 201


def test_read_envelope_reports_the_saved_version(client):
    world = rich_world()["world"]
    envelope = {"data": {"revision": "r1", "world": world,
                         "savedVersion": {"heroesVersion": 37, "compatibilityRevision": 9}}}
    report = client.post(PREVIEW, json={"document": envelope}).json()
    assert report["ok"] and report["source"]["engine_version"] == "38.4"
    assert any("37.9" in w and "38.4" in w for w in report["warnings"])
    sid = imported(client, envelope)
    assert client.get(f"/api/scenarios/{sid}/world").json()["source"]["engine_version"] == "38.4"
    # Sem marcador no rascunho, vale a versão gravada que o servidor informou.
    bare = copy.deepcopy(envelope)
    for marker in voyage_version.MARKERS:
        del bare["data"]["world"]["initialGameState"][marker]
    assert voyage_version.read(bare)["label"] == "37.9" and voyage_version.read(bare)["status"] == "older"


def test_version_status_table():
    cases = {(38, 4): "current", (38, 3): "older", (37, 9): "older", (38, 5): "newer", (39, 0): "newer",
             (38, None): "unknown", (None, None): "unknown", (37, None): "older", (40, None): "newer"}
    for (major, revision), expected in cases.items():
        assert voyage_version.status(major, revision) == expected, (major, revision)
    assert set(voyage_version.OLD_LISTS.values()) >= {"NPC", "Location", "Area", "WorldVoice", "GameMode"}
    assert len(voyage_version.OLD_LISTS) == 25
