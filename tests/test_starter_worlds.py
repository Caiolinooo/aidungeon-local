"""Mundos originais do Catálogo e o filtro de mundos."""

from __future__ import annotations

import pytest

from app import db, starter_worlds, world_map
from app.sim import ending, state, world

from conftest import TEST_AUTH_USER


WORLDS = starter_worlds.load_all()


@pytest.mark.parametrize("entry", WORLDS, ids=[w["scenario"]["title"] for w in WORLDS])
def test_each_world_is_valid_and_its_map_matches_its_cards(entry):
    _clean, errors, warnings = world.validate(entry["world"])
    assert errors == [] and warnings == []
    places = {card["title"] for card in entry["scenario"]["story_cards"] if card["type"] == "location"}
    plan = entry["world"]["map"]
    assert plan["start"] in places
    for link in plan["links"]:
        assert link["from"] in places and link["to"] in places
    premade = {row["name"] for row in entry["world"]["premade_characters"]}
    traits = {row["name"] for row in entry["world"]["traits"]}
    powers = {row["name"] for row in entry["world"]["powers"]}
    assert len(premade) >= 3
    for row in entry["world"]["premade_characters"]:
        assert set(row["traits"]) <= traits
    for row in entry["world"]["traits"]:
        assert set(row.get("powers") or []) <= powers


def test_seed_publishes_once_and_the_catalog_marks_worlds(client):
    with db.session() as conn:
        first = starter_worlds.seed(conn, TEST_AUTH_USER)
        again = starter_worlds.seed(conn, TEST_AUTH_USER)
    assert len(first) == len(WORLDS) and all(row["created"] for row in first)
    assert not any(row["created"] for row in again)
    listed = client.get("/api/publications").json()
    assert {row["title"] for row in listed if row["has_world"]} == {w["scenario"]["title"] for w in WORLDS}
    detail = client.get(f"/api/publications/{first[0]['publication_id']}").json()
    summary = detail["snapshot"]["world_summary"]
    assert summary["rules"] == "d20" and len(summary["premade"]) >= 3 and summary["places"] >= 5


def test_install_missing_keeps_drafts_and_custom_covers(client):
    with db.session() as conn:
        fields = {**starter_worlds.load_all()[2]["scenario"], "description": "Rascunho do autor"}
        draft = db.insert_scenario(conn, owner=TEST_AUTH_USER, **fields)
        keep, empty = starter_worlds.seed(conn, TEST_AUTH_USER, missing_only=True)
        conn.execute("UPDATE publications SET cover_image='/minha-arte.webp' WHERE id=?",
                     (keep["publication_id"],))
        conn.execute("UPDATE publications SET cover_image='' WHERE id=?", (empty["publication_id"],))

        assert starter_worlds.seed(conn, TEST_AUTH_USER, missing_only=True) == []
        assert db.get_scenario(conn, draft["id"])["description"] == "Rascunho do autor"
        assert not conn.execute("SELECT id FROM publications WHERE source_id=?",
                                (draft["id"],)).fetchone()
        covers = dict(conn.execute("SELECT id, cover_image FROM publications"))
        assert covers[keep["publication_id"]] == "/minha-arte.webp"
        assert covers[empty["publication_id"]].startswith("/mundos/")


def test_world_json_stays_hidden_from_other_players(client):
    with db.session() as conn:
        rows = starter_worlds.seed(conn, "autora")
    detail = client.get(f"/api/publications/{rows[0]['publication_id']}").json()
    assert "world_config" not in detail["snapshot"]
    assert detail["snapshot"]["world_summary"]["arcs"] == 1


def test_playing_a_world_turns_on_rules_map_and_premades(client):
    with db.session() as conn:
        rows = starter_worlds.seed(conn, "autora")
    target = next(row for row in rows if row["title"] == "Cinzas de Varra")
    adv = client.post("/api/adventures", json={"publication_id": target["publication_id"]}).json()
    adventure_id = adv.get("id") or adv["adventure"]["id"]
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adventure_id))
        current = world_map.current_location(conn, adventure_id)
        payload = world_map.map_payload(conn, adventure_id, viewer=TEST_AUTH_USER)
    assert sim["pack"] == "d20"
    assert current["title"] == "Porto Fuligem"
    exits = {link.get("to_title") for node in payload["locations"] if node["current"] for link in node["links"]}
    assert {"Ordem do Poço", "Estrada Morta"} <= exits
    view = client.get(f"/api/adventures/{adventure_id}/sim").json()
    assert view["premade"]["can_choose"] is True
    chosen = client.post(f"/api/adventures/{adventure_id}/sim/actor/premade", json={"name": "Fio"}).json()
    assert chosen["traits"]["chosen"] == ["Lâmina de Fuligem"]
    assert [row["name"] for row in chosen["traits"]["powers"]] == ["Passo de Fuligem"]


def test_mode_can_turn_on_permadeath():
    sertao = next(w for w in WORLDS if w["scenario"]["title"].startswith("O Sertão"))
    sim = state.empty()
    world.install(sim, sertao["world"])
    assert ending.death_rules(sim)["permadeath"] is False
    world.set_mode(sim, "cabra-macho")
    assert ending.death_rules(sim)["permadeath"] is True


def test_station_without_climate_reaches_the_world_state():
    station = next(w for w in WORLDS if w["scenario"]["title"].startswith("Estação Hélio"))
    sim = state.empty()
    world.install(sim, station["world"])
    assert world.section(sim, "climate") == "nenhum"


def test_missing_only_keeps_playable_publication_whose_draft_was_removed(client):
    with db.session() as conn:
        rows = starter_worlds.seed(conn, TEST_AUTH_USER)
        selected = rows[0]
        conn.execute("UPDATE publications SET cover_image='' WHERE id=?", (selected["publication_id"],))
        db.delete_scenario(conn, selected["scenario_id"])
        assert starter_worlds.seed(conn, TEST_AUTH_USER, missing_only=True) == []
        matches = conn.execute("SELECT id,cover_image FROM publications WHERE title=?", (selected["title"],)).fetchall()
        assert len(matches) == 1 and matches[0]["id"] == selected["publication_id"]
        assert matches[0]["cover_image"].startswith("/mundos/")
        assert db.get_scenario(conn, selected["scenario_id"]) is None
