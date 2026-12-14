"""Exportar um cenário de volta para o formato de mundo V38."""
from __future__ import annotations

import copy

from voyage_samples import rich_world

IMPORT = "/api/scenarios/world/import-file"
PREVIEW = "/api/scenarios/world/import-file/preview"


def imported(client, document):
    r = client.post(IMPORT, json={"document": document})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def exported(client, sid):
    r = client.get(f"/api/scenarios/{sid}/world/export-v38")
    assert r.status_code == 200, r.text
    return r.json()["document"], r.json()["report"]


def paths(a, b, at=""):
    """Caminhos em que dois JSON diferem."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = set()
        for key in set(a) | set(b):
            if key not in a or key not in b:
                out.add(f"{at}.{key}")
            else:
                out |= paths(a[key], b[key], f"{at}.{key}")
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = set()
        for index, (x, y) in enumerate(zip(a, b)):
            out |= paths(x, y, f"{at}[{index}]")
        return out
    return set() if a == b else {at}


def entity(document, ident, kind):
    return document["world"]["initialGameState"]["entities"][ident]["components"][kind]


def test_import_then_export_without_edits_is_the_source(client):
    source = rich_world()
    sid = imported(client, copy.deepcopy(source))
    document, report = exported(client, sid)
    assert document == source
    assert report["mode"] == "overlay"
    assert report["changed"] == report["added"] == report["removed"] == report["sections"] == []
    assert report["exported"] and report["not_exported"] == []


def test_editing_one_npc_and_one_trigger_changes_exactly_those(client):
    source = rich_world()
    sid = imported(client, copy.deepcopy(source))
    scenario = client.get(f"/api/scenarios/{sid}").json()
    cards = scenario["story_cards"]
    bruma = next(c for c in cards if c["title"] == "Irmã Bruma")
    bruma["entry"] = "Cuida da lanterna e do segredo."
    bruma["sheet"]["personality"] = "Seca, leal e cansada."
    assert client.put(f"/api/scenarios/{sid}", json={"story_cards": cards}).status_code == 200
    world = client.get(f"/api/scenarios/{sid}/world").json()
    config = world["config"]
    trigger = next(t for t in config["triggers"] if t["voyage_id"] == "trLamp")
    trigger["apply"][0]["qty"] = 2
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config}, headers={"If-Match": world["etag"]})
    assert saved.status_code == 200, saved.text

    document, report = exported(client, sid)
    base = ".world.initialGameState.entities"
    assert paths(source, document) == {
        f"{base}.npcBruma.components.NPC.basicInfo",
        # `personality` é lista: "Seca" continua, só o segundo traço muda.
        f"{base}.npcBruma.components.NPC.personality[1]",
        f"{base}.trLamp.components.TriggerDefinition.effects[0].quantity",
    }
    assert entity(document, "npcBruma", "NPC")["personality"] == ["Seca", "leal e cansada."]
    assert entity(document, "trLamp", "TriggerDefinition")["effects"][0] == \
        {"type": "item-add", "item": "itLamp", "quantity": 2}
    assert sorted((row["id"], row["kind"]) for row in report["changed"]) == \
        [("npcBruma", "NPC"), ("trLamp", "TriggerDefinition")]
    assert report["added"] == report["removed"] == []


def test_deleted_record_leaves_and_new_record_gets_a_new_id(client):
    source = rich_world()
    sid = imported(client, copy.deepcopy(source))
    scenario = client.get(f"/api/scenarios/{sid}").json()
    cards = [c for c in scenario["story_cards"] if c["title"] != "Tito"]
    cards.append({"title": "Zé do Remo", "type": "character", "entry": "Novo no cais.", "triggers": ["Zé"],
                  "sheet": {"personality": "Fala demais."}})
    assert client.put(f"/api/scenarios/{sid}", json={"story_cards": cards}).status_code == 200
    world = client.get(f"/api/scenarios/{sid}/world").json()
    config = world["config"]
    config["items"].append({"name": "Remo", "description": "De carvalho."})
    config["narrator"] = "Frases longas."
    assert client.put(f"/api/scenarios/{sid}/world", json={"config": config}).status_code == 200

    document, report = exported(client, sid)
    entities = document["world"]["initialGameState"]["entities"]
    assert "npcTito" not in entities and {"id": "npcTito", "kind": "NPC"} in report["removed"]
    added = {row["kind"]: row["id"] for row in report["added"]}
    assert set(added) == {"NPC", "ItemDefinition"}
    assert entities[added["NPC"]]["components"]["NPC"] == \
        {"name": "Zé do Remo", "basicInfo": "Novo no cais.", "personality": ["Fala demais."]}
    assert entities[added["ItemDefinition"]]["components"]["ItemDefinition"] == \
        {"name": "Remo", "description": "De carvalho.", "category": "", "bonuses": []}
    # Registro novo sai completo: os campos obrigatórios do componente e, na definição de mundo, `Template`.
    assert "Template" in entities[added["ItemDefinition"]]["components"]
    assert "Template" not in entities[added["NPC"]]["components"]
    # Registro novo entra no fim da ordem do documento, com id que não existia.
    assert added["NPC"] not in source["world"]["initialGameState"]["entities"]
    assert entities[added["NPC"]]["components"]["Order"]["order"] > entity(document, "trSemPar", "Order")["order"]
    assert document["world"]["initialGameState"]["narratorStyle"] == "Frases longas."
    assert "narratorStyle" in report["sections"]
    # O que ninguém editou continua igual, inclusive o que a importação não lê.
    assert entity(document, "stCais", "StoryStart") == entity(source, "stCais", "StoryStart")
    for section in ("combatSettings", "otherSettings", "gameplayMusicSettings", "attributeSettings"):
        assert document["world"]["initialGameState"][section] == source["world"]["initialGameState"][section]
    # A facção perdeu o membro apagado? Não: Tito só apontava para ela na própria ficha.
    assert entity(document, "facGuarda", "Faction") == entity(source, "facGuarda", "Faction")
    # E o arquivo exportado é um mundo válido de novo.
    again = client.post(PREVIEW, json={"document": document}).json()
    assert again["ok"], again["errors"]
    assert again["preserved"]["story_cards.character"] == 2 and again["preserved"]["items"] == 3


def test_native_world_exports_a_complete_document_that_imports_back(client):
    created = client.post("/api/scenarios", json={
        "title": "Vila do Sal", "description": "Feito aqui.", "plot_essentials": "Chove sal.",
        "story_starts": [{"title": "Praça", "text": "Você acorda na praça."}],
        "story_cards": [
            {"title": "Dona Alva", "type": "character", "entry": "Dona da venda.", "triggers": ["Alva"],
             "sheet": {"personality": "Desconfiada."}},
            {"title": "Venda", "type": "location", "entry": "Balcão e barris.", "triggers": ["Venda"],
             "sheet": {"areas": [{"name": "Porão", "description": "Úmido."}]}},
        ]})
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    config = {
        "rules": "d20", "narrator": "Seco.",
        "items": [{"name": "Saca de sal", "description": "Pesa.", "value": 3}],
        "game_modes": [{"id": "mode-1", "name": "Normal", "description": "", "instructions": "Narre.",
                        "difficulty": "hard"}],
        "factions": [{"id": "faction-1", "name": "Salineiros", "description": "Donos das salinas.",
                      "secret": "Devem ao porto.", "members": ["Dona Alva"]}],
        "quests": [{"id": "sal", "title": "Levar o sal", "status": "available", "description": "Até a venda.",
                    "stages": [{"id": "pegar", "title": "Pegar a saca", "done": False}]}],
        "triggers": [{"id": "ganha-sal", "name": "Achou sal",
                      "when": [{"fact": "semantic", "source": "action", "query": "abre o barril"}],
                      "apply": [{"type": "item", "name": "Saca de sal", "qty": 1},
                                {"quest_id": "sal", "status": "accepted"}]}],
        "shops": [{"name": "Venda", "gold": 10, "stock": [{"name": "Saca de sal", "qty": 1, "price": 3}]}],
    }
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config})
    assert saved.status_code == 200, saved.text

    document, report = exported(client, sid)
    # As seções sem lugar no V38 vão no bloco de extensão (test_voyage_extension.py).
    assert report["mode"] == "native" and report["not_exported"] == []
    assert "shops" in report["extension"]["world"]
    state = document["world"]["initialGameState"]
    assert document["world"]["title"] == "Vila do Sal" and state["storySettings"]["worldBackground"] == "Chove sal."
    kinds = sorted(kind for e in state["entities"].values() for kind in e["components"]
                   if kind not in ("Order", "Template"))
    assert kinds == ["Area", "Faction", "GameMode", "ItemDefinition", "Location", "NPC", "Objective", "Quest",
                     "StoryStart", "TriggerDefinition"]
    # Definição de mundo sai com a marca `Template`; registro de mapa e de elenco, sem.
    marked = sorted(kind for e in state["entities"].values() if "Template" in e["components"]
                    for kind in e["components"] if kind not in ("Order", "Template"))
    assert marked == ["GameMode", "ItemDefinition", "Quest", "StoryStart", "TriggerDefinition"]
    back = client.post(IMPORT, json={"document": document})
    assert back.status_code == 201, back.text
    twin = client.get(f"/api/scenarios/{back.json()['id']}").json()
    assert {(c["title"], c["type"], c["entry"]) for c in twin["story_cards"]} == \
        {("Dona Alva", "character", "Dona da venda."), ("Venda", "location", "Balcão e barris.")}
    venda = next(c for c in twin["story_cards"] if c["title"] == "Venda")
    assert [a["name"] for a in venda["sheet"]["areas"]] == ["Porão"]
    assert [s["text"] for s in twin["story_starts"]] == ["Você acorda na praça."]
    world = client.get(f"/api/scenarios/{back.json()['id']}/world").json()["config"]
    assert world["narrator"] == "Seco." and world["items"][0]["name"] == "Saca de sal" and world["items"][0]["value"] == 3
    assert world["game_modes"][0]["difficulty"] == "hard" and world["game_modes"][0]["instructions"] == "Narre."
    faction = world["factions"][0]
    assert faction["secret"] == "Devem ao porto." and faction["members"] == ["Dona Alva"]
    assert world["quests"][0]["title"] == "Levar o sal" and world["quests"][0]["stages"][0]["title"] == "Pegar a saca"
    trigger = world["triggers"][0]
    assert trigger["when"] == [{"fact": "semantic", "source": "action", "query": "abre o barril"}]
    assert trigger["apply"][0]["name"] == "Saca de sal" and trigger["apply"][0]["qty"] == 1
    assert trigger["apply"][1] == {"quest_id": world["quests"][0]["id"], "status": "accepted"}


def test_unknown_keys_survive_save_and_go_back_to_the_document(client):
    sid = imported(client, rich_world())
    world = client.get(f"/api/scenarios/{sid}/world").json()
    config = dict(world["config"], clima_do_futuro={"neve": True})
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config})
    assert saved.status_code == 200, saved.text
    assert any("clima_do_futuro" in w for w in saved.json()["warnings"])
    stored = client.get(f"/api/scenarios/{sid}/world").json()["config"]
    assert "clima_do_futuro" not in stored and stored["_unknown"] == {"clima_do_futuro": {"neve": True}}
    document, report = exported(client, sid)
    # Chave que o motor não conhece não é campo do V38: vai no bloco de extensão, não no topo do documento.
    state = document["world"]["initialGameState"]
    assert "clima_do_futuro" not in state and "clima_do_futuro" not in report["sections"]
    assert state["aidungeonLocal"]["world"]["_unknown"] == {"clima_do_futuro": {"neve": True}}
    assert "_unknown" in report["extension"]["world"]
    # E volta inteira ao importar o arquivo aqui.
    back = client.post(IMPORT, json={"document": document})
    assert back.status_code == 201, back.text
    twin = client.get(f"/api/scenarios/{back.json()['id']}/world").json()["config"]
    assert twin["_unknown"] == {"clima_do_futuro": {"neve": True}}
