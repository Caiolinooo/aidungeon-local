"""Seções que só existem aqui sobrevivem a exportar para V38 e importar de volta."""
from __future__ import annotations

import copy

from app import voyage_extension
from app.sim import world
from voyage_samples import rich_world

IMPORT = "/api/scenarios/world/import-file"
PREVIEW = "/api/scenarios/world/import-file/preview"
KEY = voyage_extension.KEY

# Um valor válido para cada seção nativa sem lugar no V38.
NATIVE = {
    "summary_focus": "Quem deve favores a quem.",
    "faction_stages": [{"name": "Inimigo", "min": -100}, {"name": "Neutro", "min": 0}, {"name": "Aliado", "min": 50}],
    "power_learning": {"enabled": True, "interval": 3, "max": 4},
    "shops": [{"name": "Venda do Cais", "gold": 10, "stock": [{"name": "Carta selada", "qty": 1, "price": 3}]}],
    "image_loras": [{"name": "aquarela.safetensors", "strength": 0.7, "trigger": "aquarela"}],
    "climate": "tropical",
    "survival": {"enabled": True, "thirst": 2},
    "life": {"enabled": True},
    "scarcity": "escassez",
    "ask_narrator_prompt": "Responda em uma frase.",
    "start_view": "cena",
    "combat": {"xp_by_type": {"boss": 300}, "heal_mult": 1.5, "npc_daily_heal": 0.1},
    "music": {"default": "Tema do porto", "by_location": {"Porto": "Maré"}},
    "rules": "d100",
    "map": {"start": "Porto", "links": [{"from": "Porto", "to": "Santuário", "travel_text": "Pela maré baixa.",
                                         "hidden": True, "one_way": False}]},
    "mods": [{"version_id": "v1", "mod_id": "m1", "title": "Clima"}],
    "flags": {"porto_aberto": True, "dia": 3, "senha": "sal"},
}
CARDS = [
    {"title": "Capitã Ilsa", "type": "character", "entry": "Comanda a guarda.", "triggers": ["Ilsa", "capitã"],
     "pinned": True, "sheet": {"personality": "Dura.", "humor": "seco"}},
    {"title": "Porto", "type": "location", "entry": "Cais e redes.", "triggers": ["porto"],
     "sheet": {"areas": [{"name": "Mercado", "description": "Peixe e gritaria."}]}},
    {"title": "Santuário", "type": "location", "entry": "Sob a maré.", "triggers": ["santuário"], "sheet": {}},
    {"title": "O sino", "type": "other", "entry": "Toca sozinho.", "triggers": ["sino"], "sheet": {}},
    # Tipo que o V38 não tem: vai inteiro no bloco.
    {"title": "Ordem da Maré", "type": "class", "entry": "Quem ouve a água.", "triggers": ["ordem"],
     "use_for_character_creation": True, "sheet": {}},
]


def native_scenario(client, extra_world=None):
    created = client.post("/api/scenarios", json={
        "title": "Porto do Sino", "description": "Feito aqui.", "plot_essentials": "A maré responde.",
        "ai_instructions": "Narre no presente.", "authors_note": "Tom de sal e ferrugem.",
        "image_style": "aquarela escura", "third_person": True, "tags": ["mar", "mistério"],
        "story_starts": [{"title": "Cais", "text": "Você desce no cais."},
                         {"title": "Farol", "text": "Você acorda no farol."}],
        "story_cards": copy.deepcopy(CARDS)})
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    config = {**copy.deepcopy(world.TEMPLATE), **copy.deepcopy(NATIVE), "clima_do_futuro": {"neve": True},
              "quests": [{"id": "carta", "title": "Entregar a carta", "status": "available", "arc_id": "sino",
                          "description": "Leve a carta à capitã.",
                          "stages": [{"id": "achar", "title": "Achar a capitã", "done": False}]}],
              **(extra_world or {})}
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config})
    assert saved.status_code == 200, saved.text
    return sid


def exported(client, sid, query=""):
    r = client.get(f"/api/scenarios/{sid}/world/export-v38{query}")
    assert r.status_code == 200, r.text
    return r.json()["document"], r.json()["report"]


def imported(client, document):
    r = client.post(IMPORT, json={"document": document})
    assert r.status_code == 201, r.text
    return r.json()


def stored(client, sid):
    scenario = client.get(f"/api/scenarios/{sid}").json()
    config = client.get(f"/api/scenarios/{sid}/world").json()["config"]
    fields = {key: scenario[key] for key in ("description", "plot_essentials", "ai_instructions", "authors_note",
                                             "image_style", "third_person", "tags", "story_starts", "story_cards")}
    # Área de local ganha id ao exportar (é o id da entidade Area); a cópia fica com ele.
    for card in fields["story_cards"]:
        for area in card["sheet"].get("areas") or []:
            area.pop("voyage_id", None)
    return fields, config


def test_every_world_key_is_either_mapped_or_carried():
    native = voyage_extension.native_only()
    assert set(native) | set(voyage_extension.MAPPED) | {"format_version"} == set(world.KNOWN_KEYS)
    assert not set(native) & set(voyage_extension.MAPPED)
    # Este arquivo exercita todas as seções nativas: uma chave nova no motor pede um valor aqui.
    assert set(native) == set(NATIVE) | {"_unknown"}
    for key in ("shops", "climate", "survival", "life", "scarcity", "map", "mods", "image_loras", "rules", "flags"):
        assert key in native


def test_a_world_with_every_native_section_exports_and_reimports_equal(client):
    sid = native_scenario(client)
    fields, config = stored(client, sid)
    assert config["_unknown"] == {"clima_do_futuro": {"neve": True}}
    assert all(key in config for key in NATIVE)

    document, report = exported(client, sid)
    state = document["world"]["initialGameState"]
    block = state[KEY]
    assert block["format"] == voyage_extension.FORMAT and block["version"] == 1 and block["origin"] == "native"
    assert set(block["world"]) == set(NATIVE) | {"_unknown"}
    assert report["not_exported"] == []
    assert report["extension"]["key"] == KEY and set(report["extension"]["world"]) == set(block["world"])
    assert sorted(block["scenario"]) == ["ai_instructions", "authors_note", "image_style", "third_person"]
    assert [card["title"] for card in block["extra_cards"]] == ["Ordem da Maré"]
    # A parte V38 continua completa para quem não conhece o bloco.
    kinds = {kind for entity in state["entities"].values() for kind in entity["components"]}
    assert {"NPC", "Location", "Area", "WorldLore", "StoryStart", "Quest", "TriggerDefinition", "ItemDefinition",
            "Faction", "Arc", "NarrativeEvent", "Trait", "Ability", "Resource"} <= kinds

    preview = client.post(PREVIEW, json={"document": document}).json()
    assert preview["ok"], preview["errors"]
    assert set(preview["extension"]["world"]) == set(block["world"]) and preview["extension"]["stale"] == []
    made = imported(client, document)
    assert made["final_title"] == "Porto do Sino (2)"
    twin_fields, twin_config = stored(client, made["id"])
    assert twin_config == config
    assert twin_fields == fields  # inclusive as etiquetas: mundo feito aqui não vira "Voyage"

    # Exportar a cópia dá o mesmo arquivo (fora o título, que ganhou um sufixo).
    again, again_report = exported(client, made["id"])
    again["world"]["title"] = document["world"]["title"]
    assert again == document
    assert again_report["changed"] == again_report["added"] == again_report["removed"] == []


def test_the_block_can_be_left_out_and_the_report_says_what_stayed(client):
    sid = native_scenario(client)
    document, report = exported(client, sid, "?extension=false")
    assert KEY not in document["world"]["initialGameState"] and report["extension"] is None
    assert {"shops", "climate", "survival", "life", "scarcity", "map", "mods", "image_loras", "rules",
            "flags"} <= set(report["not_exported"])
    made = imported(client, document)
    config = client.get(f"/api/scenarios/{made['id']}/world").json()["config"]
    assert "shops" not in config and "flags" not in config and config["rules"] == "d20"
    scenario = client.get(f"/api/scenarios/{made['id']}").json()
    assert "Voyage" in scenario["tags"] and scenario["ai_instructions"] == ""


def test_an_edit_made_in_the_v38_part_wins_over_the_native_copy(client):
    sid = native_scenario(client)
    _fields, config = stored(client, sid)
    document, _report = exported(client, sid)
    state = document["world"]["initialGameState"]
    # Alguém edita o arquivo fora daqui: troca o texto de um arco e o de uma ficha.
    arc = next(e["components"]["Arc"] for e in state["entities"].values() if "Arc" in e["components"])
    arc["expectedConclusion"] = "O porto afunda."
    npc = next(e["components"]["NPC"] for e in state["entities"].values() if "NPC" in e["components"])
    npc["basicInfo"] = "Comanda a guarda e esconde o sino."
    assert "arcs" in state[KEY]["mapped"]

    preview = client.post(PREVIEW, json={"document": document}).json()
    assert preview["ok"], preview["errors"]
    assert "arcs" in preview["extension"]["stale"]
    assert any("arcs" in w and "vale o que está no arquivo" in w for w in preview["warnings"])
    made = imported(client, document)
    twin_fields, twin_config = stored(client, made["id"])
    assert twin_config["arcs"][0]["conclusion"] == "O porto afunda."
    ilsa = next(card for card in twin_fields["story_cards"] if card["title"] == "Capitã Ilsa")
    assert ilsa["entry"] == "Comanda a guarda e esconde o sino."
    # O que não foi tocado continua vindo da cópia nativa.
    assert twin_config["shops"] == config["shops"] and twin_config["flags"] == config["flags"]
    assert twin_config["items"] == config["items"]


def test_an_imported_world_gains_the_block_only_for_what_was_added_here(client):
    source = rich_world()
    sid = imported(client, copy.deepcopy(source))["id"]
    document, report = exported(client, sid)
    assert document == source and report["extension"] is None

    current = client.get(f"/api/scenarios/{sid}/world").json()
    config = dict(current["config"], shops=copy.deepcopy(NATIVE["shops"]), flags={"porto_aberto": True})
    assert client.put(f"/api/scenarios/{sid}/world", json={"config": config},
                      headers={"If-Match": current["etag"]}).status_code == 200
    document, report = exported(client, sid)
    block = document["world"]["initialGameState"][KEY]
    assert block["origin"] == "overlay" and set(block["world"]) == {"shops", "flags"} and "mapped" not in block
    assert report["extension"]["world"] == ["flags", "shops"]
    # Fora o bloco, o arquivo é o de origem.
    del document["world"]["initialGameState"][KEY]
    assert document == source

    document, _report = exported(client, sid)
    made = imported(client, document)
    twin = client.get(f"/api/scenarios/{made['id']}/world").json()["config"]
    assert twin["shops"][0]["name"] == "Venda do Cais" and twin["flags"] == {"porto_aberto": True}
    assert "Voyage" in client.get(f"/api/scenarios/{made['id']}").json()["tags"]
    # A cópia guarda o arquivo com o bloco e, sem edição, exporta o mesmo arquivo.
    again, _report = exported(client, made["id"])
    again["world"]["title"] = document["world"]["title"]
    assert again == document


def test_a_block_from_elsewhere_never_blocks_the_import(client):
    base = rich_world()
    cases = {
        "formato desconhecido": {"format": "outra-coisa", "version": 1, "world": {"flags": {"a": 1}}},
        "versão mais nova": {"format": voyage_extension.FORMAT, "version": 99, "world": {"flags": {"a": 1}}},
        "formato desconhecido ": "texto",
    }
    for needle, block in cases.items():
        document = copy.deepcopy(base)
        document["world"]["initialGameState"][KEY] = block
        report = client.post(PREVIEW, json={"document": document}).json()
        assert report["ok"], report["errors"]
        assert any(needle.strip() in w for w in report["warnings"]), (needle, report["warnings"])
        assert report["extension"] is None
    # Valores inválidos dentro de um bloco bem formado saem com aviso; chave que não é nativa é ignorada.
    document = copy.deepcopy(base)
    document["world"]["initialGameState"][KEY] = {
        "format": voyage_extension.FORMAT, "version": 1, "origin": "native",
        "world": {"climate": "marciano", "flags": {"ok": True}, "narrator": "não é seção nativa",
                  "shops": [{"name": "Boa", "gold": 1, "stock": [{"name": "Corda", "qty": 1, "price": 2}]},
                            {"sem": "nome"}]},
        "mapped": {"items": {"value": [{"name": "Intruso"}], "seen": "0" * 64}},
        "cards": {"npcBruma": {"card": {"title": "Outra", "type": "character", "sheet": {"voyage_id": "npcBruma"}},
                               "seen": "0" * 64}},
        "extra_cards": [{"title": "Sem tipo"}, {"title": "NPC disfarçado", "type": "character"},
                        {"title": "Classe", "type": "class", "image_id": "abc"}],
    }
    report = client.post(PREVIEW, json={"document": document}).json()
    assert report["ok"], report["errors"]
    assert any(w.startswith("climate") for w in report["warnings"])
    assert any(w.startswith("shops") for w in report["warnings"])
    made = imported(client, document)
    config = client.get(f"/api/scenarios/{made['id']}/world").json()["config"]
    assert config["flags"] == {"ok": True} and "climate" not in config
    assert [shop["name"] for shop in config["shops"]] == ["Boa"]
    assert config["narrator"] == "Frases curtas, cheiro de sal."
    assert "Intruso" not in [item["name"] for item in config["items"]]
    cards = client.get(f"/api/scenarios/{made['id']}").json()["story_cards"]
    titles = [card["title"] for card in cards]
    assert "Irmã Bruma" in titles and "Outra" not in titles and "NPC disfarçado" not in titles
    extra = next(card for card in cards if card["title"] == "Classe")
    assert "image_id" not in extra and len(extra["sheet"]["voyage_id"]) == 8
