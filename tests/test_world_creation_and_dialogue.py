"""A generated world enters play with its map, hero and remembered conversations."""
from uuid import uuid4

from app import db, llm_client, world_map
from conftest import TEST_AUTH_USER


def entry(name):
    return {"name": name, "description": "Uma escolha difícil no porto."}


def test_generate_play_and_talk(client, monkeypatch):
    from app import assistant
    blueprint = {"locations": [entry("Porto"), entry("Mina")], "npcs": [entry("Ana")],
                 "heroes": [entry("Brisa")], "equipment": entry("Anel"), "faction": entry("Guarda"),
                 "openings": [entry("Encontro"), entry("Chegada")]}
    monkeypatch.setattr(assistant, "_chat_object", lambda *a, **kw: blueprint)
    generated = client.post("/api/scenarios/world/generate", json={"title": "Costa", "description": "Uma ilha."})
    assert generated.status_code == 201, generated.text
    scenario = generated.json()
    result = client.post("/api/adventures", json={"scenario_id": scenario["id"], "premade_name": "Brisa",
                         "start_id": scenario["story_starts"][1]["id"]})
    assert result.status_code == 201, result.text
    adventure = result.json()
    aid = adventure["id"]
    npc = next(c for c in adventure["story_cards"] if c["title"] == "Ana")
    path = f"/api/adventures/{aid}/cards/{npc['id']}/chat"
    payload = {"text": "Guarde o meu segredo.", "request_id": str(uuid4())}
    monkeypatch.setattr(llm_client, "chat_completion", lambda *a, **kw: "Eu prometo.")
    assert client.post(path, json=payload).status_code == 200
    assert "Eu prometo." in client.post(path, json=payload).json()["text"]
    assert len(client.get(path).json()["lines"]) == 1
    sold = client.post(f"/api/adventures/{aid}/sim/action", json={"kind": "sell", "item": "Anel"})
    assert sold.status_code == 200, sold.text
    assert all(r["name"] != "Anel" for r in sold.json()["actor"]["inventory"])
    with db.session() as conn:
        assert len(db.list_npc_memories(conn, aid, npc["id"])) == 1
        assert len(db.list_actions(conn, aid)) == 1
        assert world_map.current_location(conn, aid)["title"] == "Porto"
        assert db.player_character(conn, aid, TEST_AUTH_USER)["title"] == "Brisa"



def test_creator_import(client, monkeypatch):
    from app import voyage_creator
    draft = {"world": {"title": "Rascunho", "initialGameState": {"entities": {
        "lugar": {"id": "lugar", "components": {"Location": entry("Farol")}},
        "hero": {"id": "hero", "components": {"PremadeCharacter": entry("Ana")}},
        "start": {"id": "start", "components": {"StoryStart": entry("Visita")}},
        "script": {"id": "script", "components": {"TriggerDefinition": entry("Evento")}},
    }}}}
    monkeypatch.setattr(voyage_creator, "fetch", lambda *args: draft)
    r = client.post("/api/scenarios/creator/voyage/worlds/world1/import", headers={"X-Voyage-Key": "test"})
    assert r.status_code == 201, r.text
    assert r.json()["skipped"] == {"TriggerDefinition": 1}
    scenario = client.get("/api/scenarios/" + r.json()["id"]).json()
    assert scenario["world_summary"]["premade"][0]["name"] == "Ana"
    assert scenario["story_starts"][0]["title"] == "Visita"


def test_custom_hero_and_mode_at_creation(client):
    from app import starter_worlds
    from app.sim import state
    with db.session() as conn:
        rows = starter_worlds.seed(conn, TEST_AUTH_USER)
    publication = next(row for row in rows if row["title"] == "O Sertão das Sete Luas")
    r = client.post("/api/adventures", json={"publication_id": publication["publication_id"],
                    "initial_mode": "cabra-macho", "character_name": "Luz", "character_background": "Cantadora."})
    assert r.status_code == 201, r.text
    with db.session() as conn:
        aid = r.json()["id"]
        assert state.load(db.get_adventure(conn, aid))["mode"] == "cabra-macho"
        assert db.player_character(conn, aid, TEST_AUTH_USER)["entry"] == "Cantadora."


def test_public_setup_preserves_selected_openings_and_difficulty(client):
    options = {"title": "Ilha", "description": "Uma vila", "source": "https://voyage.io/world/1/ilha",
               "starts": [entry("Cais"), entry("Praça")], "heroes": [entry("Barqueira")],
               "modes": [entry("Medium"), entry("Hard")]}
    created = client.post("/api/scenarios/world/import-setup", json=options)
    assert created.status_code == 201, created.text
    s = created.json()
    assert [row["title"] for row in s["story_starts"]] == ["Cais", "Praça"]
    assert [row["id"] for row in s["world_summary"]["mode_options"]] == ["medium", "hard"]
    result = client.post("/api/adventures", json={"scenario_id": s["id"], "premade_name": "Barqueira",
                         "start_id": s["story_starts"][1]["id"], "initial_mode": "hard"})
    assert result.status_code == 201, result.text
    with db.session() as conn:
        assert db.player_character(conn, result.json()["id"], TEST_AUTH_USER)["title"] == "Barqueira"
