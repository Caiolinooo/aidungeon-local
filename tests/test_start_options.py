"""Começar uma aventura: mundos originais sempre presentes e a classe do mundo na criação."""

from __future__ import annotations

import json

from app import db, publications, starter_worlds, startup_tasks
from app.sim import premade, state, world
from conftest import TEST_AUTH_USER


def _titles(conn) -> list[str]:
    return sorted(row["title"] for row in db.list_scenarios(conn))


# ------------------------------------------------------- mundos originais
def test_startup_installs_the_missing_starter_worlds_once(client, monkeypatch):
    monkeypatch.setenv("AIDUNGEON_STARTER_WORLDS", "1")
    with db.session() as conn:
        assert _titles(conn) == []  # os testes sobem com a instalação desligada
    created = startup_tasks.seed_starter_worlds(TEST_AUTH_USER)
    assert sorted(created) == sorted(starter_worlds.titles()) and len(created) == 3
    with db.session() as conn:
        assert _titles(conn) == sorted(starter_worlds.titles())
        published = [row["title"] for row in conn.execute(
            "SELECT title FROM publications WHERE kind='scenario'")]
    assert sorted(published) == sorted(starter_worlds.titles())
    # Subir de novo não duplica nem cria versão nova.
    assert startup_tasks.seed_starter_worlds(TEST_AUTH_USER) == []
    with db.session() as conn:
        assert len(db.list_scenarios(conn)) == 3
        assert conn.execute("SELECT COUNT(*) AS c FROM publication_versions").fetchone()["c"] == 3


def test_startup_does_not_bring_back_a_world_the_admin_deleted(client, monkeypatch):
    monkeypatch.setenv("AIDUNGEON_STARTER_WORLDS", "1")
    startup_tasks.seed_starter_worlds(TEST_AUTH_USER)
    gone = starter_worlds.titles()[0]
    with db.session() as conn:
        scenario = next(row for row in db.list_scenarios(conn) if row["title"] == gone)
        publication = conn.execute(
            "SELECT id FROM publications WHERE source_id=?", (scenario["id"],)).fetchone()
        publications.delete_publication(conn, publication["id"], actor=TEST_AUTH_USER)
        db.delete_scenario(conn, scenario["id"])
    assert startup_tasks.seed_starter_worlds(TEST_AUTH_USER) == []
    with db.session() as conn:
        assert gone not in _titles(conn)
        assert len(db.list_scenarios(conn)) == 2


def test_startup_keeps_a_world_someone_already_installed_and_edited(client, monkeypatch):
    monkeypatch.setenv("AIDUNGEON_STARTER_WORLDS", "1")
    with db.session() as conn:
        starter_worlds.seed(conn, "Caio")
        scenario = db.list_scenarios(conn)[0]
        db.update_scenario(conn, scenario["id"], description="Editado pelo dono.")
    assert startup_tasks.seed_starter_worlds(TEST_AUTH_USER) == []
    with db.session() as conn:
        assert len(db.list_scenarios(conn)) == 3
        assert db.get_scenario(conn, scenario["id"])["description"] == "Editado pelo dono."


def test_startup_seed_can_be_turned_off(client):
    # conftest liga AIDUNGEON_STARTER_WORLDS=0: o boot do TestClient não instalou nada.
    with db.session() as conn:
        assert _titles(conn) == []
        assert db.get_setting(conn, starter_worlds.SEEDED_KEY) is None
    assert startup_tasks.seed_starter_worlds(TEST_AUTH_USER) == []


def test_home_strip_lists_the_starter_worlds_that_can_be_played(client):
    assert client.get("/api/starter-worlds").json() == {"worlds": []}
    with db.session() as conn:
        rows = starter_worlds.seed(conn, TEST_AUTH_USER)
        db.insert_scenario(conn, title="Mundo do jogador", owner=TEST_AUTH_USER)
    strip = client.get("/api/starter-worlds").json()["worlds"]
    assert [row["title"] for row in strip] == starter_worlds.titles()
    by_title = {row["title"]: row for row in rows}
    for row in strip:
        assert row["scenario_id"] == by_title[row["title"]]["scenario_id"]
        assert row["publication_id"] == by_title[row["title"]]["publication_id"]
    # Sem o rascunho, o mundo continua jogável pela publicação.
    with db.session() as conn:
        db.delete_scenario(conn, strip[0]["scenario_id"])
    again = client.get("/api/starter-worlds").json()["worlds"]
    assert again[0]["scenario_id"] is None and again[0]["publication_id"] == strip[0]["publication_id"]


# --------------------------------------------------- classe do mundo na criação
WORLD = {
    "rules": "d20",
    "trait_categories": [{"id": "oficio", "name": "Ofício", "start": 1},
                         {"id": "marca", "name": "Marca", "start": 0}],
    "traits": [
        {"name": "Barqueira", "category": "oficio", "description": "Conhece o rio.",
         "attributes": {"dex": 1}, "items": [{"name": "Remo", "qty": 1}, {"name": "Corda", "qty": 2}]},
        {"name": "Ferreiro", "category": "oficio", "narrative": "Mãos de forja."},
        {"name": "Mestre do rio", "category": "oficio", "min_level": 5},
        {"name": "Marcado", "category": "marca"},
    ],
}


def _world_scenario(client, config=WORLD) -> dict:
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Rio Largo", opening_text="O rio corre.",
                                      owner=TEST_AUTH_USER)
        db.set_scenario_world(conn, scenario["id"], config)
    return client.get(f"/api/scenarios/{scenario['id']}").json()


def test_world_summary_offers_starting_traits_with_their_kit(client):
    offered = _world_scenario(client)["world_summary"]["start_traits"]
    # Só nível 1 e categoria com escolha grátis no começo.
    assert [row["name"] for row in offered] == ["Barqueira", "Ferreiro"]
    assert offered[0] == {
        "name": "Barqueira", "category": "Ofício", "description": "Conhece o rio.",
        "items": [{"name": "Remo", "qty": 1}, {"name": "Corda", "qty": 2}], "powers": [],
    }
    assert offered[1]["description"] == "Mãos de forja."


def test_world_without_own_traits_offers_the_classes_of_its_rules():
    assert [row["name"] for row in world.summary({"rules": "d20"})["start_traits"]] == [
        "Guerreiro", "Ladino", "Mago", "Curandeiro"]
    assert world.summary({})["start_traits"] == []


def test_starting_trait_is_applied_with_its_kit(client):
    scenario = _world_scenario(client)
    made = client.post("/api/adventures", json={
        "scenario_id": scenario["id"], "character_name": "Iara",
        "character_background": "Cresceu no cais.", "starting_trait": "barqueira"})
    assert made.status_code == 201, made.text
    with db.session() as conn:
        adventure = db.get_adventure(conn, made.json()["id"])
        actor = state.load(adventure)["actors"][state.actor_key(TEST_AUTH_USER)]
        card = db.player_character(conn, adventure["id"], TEST_AUTH_USER)
    assert actor["traits"] == ["Barqueira"]
    assert {(item["name"], item["qty"]) for item in actor["inventory"]} >= {("Remo", 1), ("Corda", 2)}
    assert actor["background"] == "Cresceu no cais."
    assert card["title"] == "Iara"
    # A escolha grátis da categoria foi gasta: a segunda do mesmo tipo pede ponto.
    second = client.post(f"/api/adventures/{adventure['id']}/sim/actor/traits", json={"name": "Ferreiro"})
    assert second.status_code == 409 and second.json()["error"]["code"] == "no_points", second.text


def test_starting_trait_without_a_name_still_equips_the_player(client):
    scenario = _world_scenario(client)
    made = client.post("/api/adventures", json={"scenario_id": scenario["id"], "starting_trait": "Ferreiro"})
    assert made.status_code == 201, made.text
    with db.session() as conn:
        adventure = db.get_adventure(conn, made.json()["id"])
        actor = state.load(adventure)["actors"][state.actor_key(TEST_AUTH_USER)]
        # Sem nome, a ficha fica para o jogador criar na primeira cena.
        assert db.player_character(conn, adventure["id"], TEST_AUTH_USER) is None
    assert actor["traits"] == ["Ferreiro"]


def test_starting_trait_must_be_one_the_world_offers(client):
    scenario = _world_scenario(client)
    for name in ("Mestre do rio", "Marcado", "Inventado"):
        res = client.post("/api/adventures", json={
            "scenario_id": scenario["id"], "character_name": "Iara", "starting_trait": name})
        assert res.status_code == 400, (name, res.text)
        assert res.json()["error"]["code"] == "trait_not_found"
    # A aventura recusada não fica para trás.
    assert client.get("/api/adventures").json() == []


def test_premade_only_world_refuses_a_custom_class(client):
    config = {**WORLD, "character_creation": {"custom_allowed": False},
              "premade_characters": [{"name": "Dona Zefa", "description": "Parteira.", "traits": ["Barqueira"]}]}
    scenario = _world_scenario(client, config)
    refused = client.post("/api/adventures", json={
        "scenario_id": scenario["id"], "character_name": "Iara", "starting_trait": "Ferreiro"})
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "premade_required"
    # O personagem pronto traz a classe dele; a escolha à parte é ignorada.
    ok = client.post("/api/adventures", json={
        "scenario_id": scenario["id"], "premade_name": "Dona Zefa", "starting_trait": "Ferreiro"})
    assert ok.status_code == 201, ok.text
    with db.session() as conn:
        actor = state.load(db.get_adventure(conn, ok.json()["id"]))["actors"][state.actor_key(TEST_AUTH_USER)]
    assert actor["traits"] == ["Barqueira"]
    assert premade.start_traits(json.loads(json.dumps(config)))[0]["name"] == "Barqueira"
