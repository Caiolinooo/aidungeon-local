"""Trazer um save para a versão nova do mundo: prévia, aplicar e desfazer."""

from __future__ import annotations

import copy

from app import db
from app.sim import state as sim_state

from conftest import TEST_AUTH_USER

_V1 = {
    "narrator": "Sempre chove no porto.",
    "items": [
        {"name": "Amuleto da maré", "category": "accessory", "description": "Concha num cordão."},
        {"name": "Carta selada", "category": "readable", "text": "O sino voltou a tocar."},
    ],
    "powers": [{"name": "Chamado da maré", "bonus": 2, "cooldown": 2, "kinds": ["attack"]}],
    "quests": [{"id": "sino", "title": "O sino do farol", "status": "available"}],
    "factions": [{"id": "guarda", "name": "Guarda do Cais"}],
}


def _v2() -> dict:
    config = copy.deepcopy(_V1)
    config["narrator"] = "A chuva parou há um mês."
    config["items"] = [
        {"name": "Amuleto da maré", "category": "accessory", "description": "Rachado ao meio."},
        {"name": "Lanterna de sebo", "category": "tool", "description": "Fumaça preta."},
    ]
    config["quests"].append({"id": "divida", "title": "A dívida do capitão", "status": "hidden"})
    return config


def _scenario(config: dict) -> dict:
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Porto", owner=TEST_AUTH_USER, opening_text="O navio atraca.")
        return db.set_scenario_world(conn, scenario["id"], copy.deepcopy(config))


def _sim(adventure_id: str) -> dict:
    with db.session() as conn:
        return sim_state.load(db.get_adventure(conn, adventure_id))


def _names(rows: list) -> set:
    return {(row["section"], row["name"]) for row in rows}


def test_scenario_save_previews_applies_and_undoes_the_new_world(client):
    scenario = _scenario(_V1)
    adv = client.post("/api/adventures", json={"scenario_id": scenario["id"]}).json()
    base = f"/api/adventures/{adv['id']}"
    # O jogador avançou a missão: é isso que o save precisa guardar.
    moved = client.post(f"{base}/sim/quests/sino/transition", json={"status": "accepted"})
    assert moved.status_code == 200, moved.text

    same = client.post(f"{base}/sim/world/preview").json()
    assert same["available"] is False and same["added"] == same["changed"] == same["removed"] == []
    assert client.post(f"{base}/sim/world/update").status_code == 409

    with db.session() as conn:
        db.set_scenario_world(conn, scenario["id"], _v2())
    before = _sim(adv["id"])
    preview = client.post(f"{base}/sim/world/preview")
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["available"] is True and body["source"]["kind"] == "scenario"
    assert _names(body["added"]) == {("items", "Lanterna de sebo"), ("quests", "A dívida do capitão")}
    assert _names(body["changed"]) == {("items", "Amuleto da maré"), ("narrator", "")}
    assert _names(body["removed"]) == {("items", "Carta selada")}
    assert next(row for row in body["changed"] if row["section"] == "narrator")["label"] == "Instruções ao narrador"
    assert any("1 missão continua" in line for line in body["keeps"])
    assert any("facção" in line for line in body["keeps"])
    assert _sim(adv["id"]) == before  # a prévia não grava nada

    applied = client.post(f"{base}/sim/world/update")
    assert applied.status_code == 200, applied.text
    sim = _sim(adv["id"])
    assert sim["world"]["narrator"] == "A chuva parou há um mês."
    assert [row["name"] for row in sim["world"]["items"]] == ["Amuleto da maré", "Lanterna de sebo"]
    assert sim["world"]["powers"] == before["world"]["powers"]
    assert {q["id"]: q["status"] for q in sim["quests"]} == {"sino": "accepted", "divida": "hidden"}
    assert client.post(f"{base}/sim/world/preview").json()["available"] is False

    edits = client.get(f"{base}/edits").json()["edits"]
    assert edits[0]["label"] == "Mundo atualizado" and edits[0]["can_undo"] is True
    assert edits[0]["id"] == applied.json()["update"]["edit_id"]
    undone = client.post(f"{base}/edits/{edits[0]['id']}/undo")
    assert undone.status_code == 200, undone.text
    assert _sim(adv["id"]) == before
    assert client.post(f"{base}/sim/world/preview").json()["available"] is True


def test_published_world_reports_version_numbers(client):
    scenario = _scenario(_V1)
    made = client.post("/api/publications", json={"kind": "scenario", "source_id": scenario["id"]})
    assert made.status_code == 201, made.text
    publication_id = made.json()["id"]
    adv = client.post("/api/adventures", json={"publication_id": publication_id}).json()
    base = f"/api/adventures/{adv['id']}"
    assert client.post(f"{base}/sim/world/preview").json()["available"] is False

    with db.session() as conn:
        db.set_scenario_world(conn, scenario["id"], _v2())
    again = client.post("/api/publications", json={"kind": "scenario", "source_id": scenario["id"]})
    assert again.status_code == 201 and again.json()["latest_version"] == 2

    body = client.post(f"{base}/sim/world/preview").json()
    assert body["available"] is True
    assert (body["source"]["kind"], body["source"]["version"], body["source"]["current_version"]) == ("publication", 2, 1)
    applied = client.post(f"{base}/sim/world/update").json()["update"]
    after = client.post(f"{base}/sim/world/preview").json()
    assert after["available"] is False and after["source"]["current_version"] == 2
    edits = client.get(f"{base}/edits").json()["edits"]
    assert edits[0]["label"] == "Mundo atualizado para a versão 2" and edits[0]["id"] == applied["edit_id"]
    assert client.post(f"{base}/edits/{edits[0]['id']}/undo").status_code == 200
    back = client.post(f"{base}/sim/world/preview").json()
    assert back["available"] is True and back["source"]["current_version"] == 1


def test_only_the_owner_updates_and_a_save_without_origin_has_nothing(client):
    from app import users
    from conftest import make_adventure
    loose = make_adventure(title="Solta", owner=TEST_AUTH_USER)
    body = client.post(f"/api/adventures/{loose['id']}/sim/world/preview").json()
    assert body["available"] is False and body["source"] is None
    assert client.post(f"/api/adventures/{loose['id']}/sim/world/update").status_code == 409
    with db.session() as conn:
        users.create_user(conn, "Bia", "senha-da-bia")
        db.share_adventure(conn, loose["id"], "Bia")
    res = client.post("/api/auth/login", json={"username": "Bia", "password": "senha-da-bia"})
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"
    assert client.post(f"/api/adventures/{loose['id']}/sim/world/preview").status_code == 403
    assert client.post(f"/api/adventures/{loose['id']}/sim/world/update").status_code == 403


def test_enabled_mods_stay_on_top_of_the_new_world(client):
    scenario = _scenario(_V1)
    adv = client.post("/api/adventures", json={"scenario_id": scenario["id"]}).json()
    base = f"/api/adventures/{adv['id']}"
    mod = client.post("/api/mods", json={"title": "Brilho", "description": "x", "visibility": "public", "package": {
        "patch": [{"target": {"section": "items", "title": "Amuleto da maré"},
                   "set": {"description": "Brilha no escuro."}}]}})
    assert mod.status_code == 200, mod.text
    version_id = mod.json()["version"]["id"]
    assert client.post(f"{base}/mods", json={"mod_version_id": version_id}).status_code == 200

    def amulet() -> str:
        return next(row for row in _sim(adv["id"])["world"]["items"] if row["name"] == "Amuleto da maré")["description"]

    assert amulet() == "Brilha no escuro."
    with db.session() as conn:
        db.set_scenario_world(conn, scenario["id"], _v2())
    body = client.post(f"{base}/sim/world/preview").json()
    # O amuleto continua com o texto do mod: para o save, ele não muda.
    assert ("items", "Amuleto da maré") not in _names(body["changed"])
    assert any("1 mod ligado é reaplicado" in line for line in body["keeps"])
    assert client.post(f"{base}/sim/world/update").status_code == 200
    assert amulet() == "Brilha no escuro."
    # Desligar o mod devolve o valor da versão nova, não o da antiga.
    assert client.post(f"{base}/mods/{version_id}/disable").status_code == 200
    assert amulet() == "Rachado ao meio."
