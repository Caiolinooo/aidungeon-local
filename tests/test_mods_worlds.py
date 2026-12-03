"""Mods no esquema do Voyage: gatilhos, trocas de nomes, mods de um mundo e geração."""

from __future__ import annotations

import pytest

from app import assistant, db, mods, voyage_catalog, voyage_index
from app.sim import state as sim_state, triggers, world

from conftest import TEST_AUTH_USER

PACKAGE = {
    "append": {"ai_instructions": "Personagens avisam uma vez só."},
    "triggers": [
        {"id": "sing",
         "when": [{"fact": "semantic", "source": "action", "query": "O jogador começa a cantar."}],
         "apply": [{"type": "story", "text": "Aliados presentes acompanham a música."}],
         "recurring": True},
        {"when": [{"fact": "semantic", "source": "story", "query": "O grupo enfrenta frio extremo."}],
         "apply": [{"type": "resource", "name": "hp", "delta": -1}]},
    ],
    "replacements": {"Elara": ["Brenna", "Isaura"], "Kael": ["Tobias"], "with practiced ease": []},
}


def _publish(client, title="Pacote social", package=PACKAGE, **extra) -> dict:
    made = client.post("/api/mods", json={"title": title, "package": package, **extra})
    assert made.status_code == 200, made.text
    return made.json()


def _adventure(client) -> str:
    made = client.post("/api/adventures", json={"title": "Aventura"})
    assert made.status_code in (200, 201), made.text
    body = made.json()
    return body.get("id") or body["adventure"]["id"]


def _mod_triggers(adventure_id: str) -> list[str]:
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adventure_id))
    return sorted(row["id"] for row in sim.get("triggers") or [] if row["id"].startswith("mod:"))


def test_package_takes_triggers_and_replacements(client):
    made = _publish(client)
    assert made["version"]["package"]["triggers"][1]["id"] == "t2"
    listed = client.get("/api/mods").json()["mods"][0]
    assert listed["contents"] == {"cards": 0, "links": 0, "triggers": 2, "replacements": 3,
                                  "instructions": 1, "scripts": 0}
    # Efeito que depende do mundo (missão, fim de jogo) não entra num mod.
    bad = {"triggers": [{"when": PACKAGE["triggers"][0]["when"], "apply": [{"type": "end_game"}]}]}
    assert client.post("/api/mods", json={"title": "x", "package": bad}).status_code == 400
    assert client.post("/api/mods", json={
        "title": "x", "package": {"replacements": {"Elara": "x" * 200}}}).status_code == 400


def test_triggers_follow_the_mod_switch(client):
    version_id = _publish(client)["version"]["id"]
    adventure_id = _adventure(client)
    applied = client.post(f"/api/adventures/{adventure_id}/mods", json={"mod_version_id": version_id})
    assert applied.status_code == 200, applied.text
    assert applied.json()["contents"]["triggers"] == 2
    wanted = [f"mod:{version_id}:sing", f"mod:{version_id}:t2"]
    assert _mod_triggers(adventure_id) == wanted
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adventure_id))
    assert set(triggers.narrative_candidates(sim)) == set(wanted)

    client.post(f"/api/adventures/{adventure_id}/mods/{version_id}/disable")
    assert _mod_triggers(adventure_id) == []
    client.post(f"/api/adventures/{adventure_id}/mods/{version_id}/enable")
    assert _mod_triggers(adventure_id) == wanted

    # Save restaurado de antes do mod: a próxima sincronia devolve os gatilhos.
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adventure_id))
        sim["triggers"] = []
        db.set_sim_state(conn, adventure_id, sim)
        assert mods.sync_adventure(conn, adventure_id) is True
        assert mods.sync_adventure(conn, adventure_id) is False
    assert _mod_triggers(adventure_id) == wanted

    client.delete(f"/api/adventures/{adventure_id}/mods/{version_id}")
    assert _mod_triggers(adventure_id) == []


def test_replacements_are_stable_and_spare_known_names(client):
    version_id = _publish(client)["version"]["id"]
    adventure_id = _adventure(client)
    client.post(f"/api/adventures/{adventure_id}/mods", json={"mod_version_id": version_id})
    text = "Elara sorri with practiced ease. Kael segura a mão de Elara; Kaelen observa."
    first = mods.apply_replacements(adventure_id, text)
    assert first == mods.apply_replacements(adventure_id, text)
    name = "Brenna" if "Brenna" in first else "Isaura"
    assert first == f"{name} sorri. Tobias segura a mão de {name}; Kaelen observa."

    # Alguém que a história já conhece pelo nome continua com ele.
    with db.session() as conn:
        db.insert_card(conn, adventure_id, title="Elara", type="character", entry="Curandeira.")
    kept = mods.apply_replacements(adventure_id, text)
    assert kept.startswith("Elara sorri.") and "Tobias" in kept

    client.post(f"/api/adventures/{adventure_id}/mods/{version_id}/disable")
    assert mods.apply_replacements(adventure_id, text) == text


def test_a_world_carries_its_mods_into_new_adventures(client):
    made = _publish(client)
    version_id = made["version"]["id"]
    scenario = client.post("/api/scenarios", json={"title": "Mundo com mods", "opening_text": "Começa."}).json()
    linked = client.post(f"/api/scenarios/{scenario['id']}/mods", json={"mod_version_id": version_id})
    assert linked.status_code == 200, linked.text
    assert [row["title"] for row in linked.json()["mods"]] == ["Pacote social"]
    # Ligar de novo não duplica.
    again = client.post(f"/api/scenarios/{scenario['id']}/mods", json={"mod_version_id": version_id})
    assert len(again.json()["mods"]) == 1
    with db.session() as conn:
        config = db.get_scenario(conn, scenario["id"])["world_config"]
    assert world.validate(config)[1] == []
    assert world.summary(config)["mods"] == ["Pacote social"]

    adventure = client.post("/api/adventures", json={"scenario_id": scenario["id"]}).json()
    adventure_id = adventure.get("id") or adventure["adventure"]["id"]
    installed = client.get(f"/api/adventures/{adventure_id}/mods").json()["mods"]
    assert [(row["title"], row["enabled"]) for row in installed] == [("Pacote social", True)]
    assert len(_mod_triggers(adventure_id)) == 2

    targets = client.get(f"/api/mods/{made['mod']['id']}/targets").json()
    assert {"id": scenario["id"], "title": "Mundo com mods", "mod_version_id": version_id} in targets["scenarios"]
    assert [(row["id"], row["mod_version_id"], row["enabled"]) for row in targets["adventures"]] == [
        (adventure_id, version_id, True)]

    gone = client.delete(f"/api/scenarios/{scenario['id']}/mods/{version_id}")
    assert gone.json()["mods"] == []
    with db.session() as conn:
        assert "mods" not in db.get_scenario(conn, scenario["id"])["world_config"]


def test_a_private_mod_of_someone_else_cannot_be_linked(client):
    with db.session() as conn:
        other = mods.publish_mod(conn, "outra", title="Só dela", visibility="private", package=PACKAGE)
    scenario = client.post("/api/scenarios", json={"title": "Meu mundo", "opening_text": "x"}).json()
    denied = client.post(f"/api/scenarios/{scenario['id']}/mods",
                         json={"mod_version_id": other["version"]["id"]})
    assert denied.status_code == 404
    # Mas o mundo da autora leva o mod privado dela a quem joga o mundo.
    adventure_id = _adventure(client)
    with db.session() as conn:
        assert mods.apply_world_mods(conn, adventure_id, [
            {"version_id": other["version"]["id"]}, {"version_id": "sumiu"}]) == [other["version"]["id"]]


def test_owner_edits_title_and_visibility(client):
    mod_id = _publish(client, visibility="private")["mod"]["id"]
    changed = client.patch(f"/api/mods/{mod_id}", json={"title": "Novo nome", "visibility": "public"})
    assert changed.status_code == 200, changed.text
    assert (changed.json()["title"], changed.json()["visibility"]) == ("Novo nome", "public")
    assert client.patch(f"/api/mods/{mod_id}", json={"visibility": "secreto"}).status_code == 400


def test_generate_turns_a_description_into_a_private_mod(client, monkeypatch):
    draft = {
        "instructions": "O narrador nunca favorece o jogador.",
        "rules": [
            {"when": "O jogador conta uma piada.", "source": "action",
             "instruction": "Os presentes reagem: riem, resmungam ou devolvem a piada."},
            {"when": "O grupo se senta para comer.", "instruction": "Os NPCs comem juntos e conversam."},
        ],
        "replacements": {"Elara": ["Brenna"]},
    }
    monkeypatch.setattr(assistant, "_chat_object", lambda *args, **kwargs: draft)
    body = {"title": "Pacote social", "description": "NPCs reagem a piadas e dividem refeições.",
            "source": "https://voyage.io/mod/abc/pacote"}
    made = client.post("/api/mods/generate", json=body)
    assert made.status_code == 201, made.text
    result = made.json()
    assert result["mod"]["visibility"] == "private" and result["mod"]["owner"] == TEST_AUTH_USER
    assert "https://voyage.io/mod/abc/pacote" in result["mod"]["description"]
    package = result["version"]["package"]
    assert [row["when"][0]["source"] for row in package["triggers"]] == ["action", "story"]
    assert package["triggers"][0]["apply"] == [
        {"type": "story", "text": "Os presentes reagem: riem, resmungam ou devolvem a piada."}]
    assert package["append"]["ai_instructions"] == "O narrador nunca favorece o jogador."

    monkeypatch.setattr(assistant, "_chat_object", lambda *args, **kwargs: None)
    assert client.post("/api/mods/generate", json=body).status_code == 502


@pytest.fixture()
def mod_listing(tmp_db, monkeypatch):
    voyage_index._mem.clear()

    def read_page(page: int, kind: str = "worlds") -> dict:
        assert kind == "mods"
        return {"next": False, "worlds": [
            {"title": "Cliche Filter Plus", "description": "Replaces overused names and words.",
             "rating": "Everyone", "url": "https://voyage.io/mod/aaa/cliche-filter-plus"},
            {"title": "Dangerous Weather Mod", "description": "Take damage from harsh weather; stamina and sanity.",
             "rating": "Teen", "url": "https://voyage.io/mod/bbb/dangerous-weather-mod"},
        ]}

    monkeypatch.setattr(voyage_catalog, "read_page", read_page)
    monkeypatch.setattr(voyage_index, "ensure_fresh", lambda *args, **kwargs: None)
    yield
    voyage_index._mem.clear()


def test_voyage_mods_have_their_own_index_and_categories(client, mod_listing):
    assert voyage_index.build("mods", pause=0) == 2
    assert voyage_index._path("mods").name == "voyage_mods_index.json"
    assert voyage_index.search("worlds")["index"]["count"] == 0
    body = client.get("/api/mods/voyage/search", params={"genre": "nomes"}).json()
    assert [row["title"] for row in body["worlds"]] == ["Cliche Filter Plus"]
    assert body["worlds"][0]["id"] == "aaa"
    weather = client.get("/api/mods/voyage/search", params={"q": "weather"}).json()["worlds"][0]
    assert {"sobrevivencia", "combate"} <= set(weather["genres"])
    assert client.post("/api/mods/voyage/refresh").status_code == 202
