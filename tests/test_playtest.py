"""Partida de teste do cenário e o testador automático (LLM falso)."""

from __future__ import annotations

from app import db, jobs, playtest, users
from app.sim import state as sim_state

from conftest import TEST_AUTH_USER, add_action, make_adventure, make_llm_transport

_WORLD = {
    "narrator": "Sempre chove no porto.",
    "quests": [
        {"id": "sino", "title": "O sino do farol", "status": "available",
         "stages": [{"id": "subir", "title": "Subir ao farol"}]},
        {"id": "divida", "title": "A dívida do capitão", "status": "hidden"},
    ],
    "triggers": [
        {"id": "t-chegada", "when": [{"fact": "turn", "op": "gte", "value": 1}],
         "apply": [{"type": "quest", "quest_id": "sino", "status": "accepted"}]},
        {"id": "t-longe", "when": [{"fact": "turn", "op": "gte", "value": 90}],
         "apply": [{"type": "flag", "name": "fim", "value": True}]},
    ],
}


def _scenario(owner: str = TEST_AUTH_USER) -> dict:
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Porto", owner=owner, opening_text="O navio atraca.",
                                      story_cards=[{"title": "Cais", "type": "location", "entry": "Madeira podre."}])
        return db.set_scenario_world(conn, scenario["id"], dict(_WORLD))


def _sim(adventure_id: str) -> dict:
    with db.session() as conn:
        return sim_state.load(db.get_adventure(conn, adventure_id))


def _login(client, username: str, password: str) -> None:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def test_playtest_from_draft_is_marked_listed_and_discarded(client):
    scenario = _scenario()
    base = f"/api/scenarios/{scenario['id']}"
    made = client.post(f"{base}/playtest", json={})
    assert made.status_code == 201, made.text
    test_id = made.json()["id"]
    with db.session() as conn:
        adventure = db.get_adventure(conn, test_id)
        assert adventure["source"] == "playtest" and adventure["scenario_id"] == scenario["id"]
        assert [c["title"] for c in db.list_cards(conn, test_id)] == ["Cais"]
        assert db.list_actions(conn, test_id)[0]["text"] == "O navio atraca."
    sim = _sim(test_id)
    assert sim["world"]["narrator"] == "Sempre chove no porto."
    assert {q["id"] for q in sim["quests"]} == {"sino", "divida"}

    # Aparece nas listas marcada como teste e fica fora da contagem de aventuras.
    row = next(a for a in client.get("/api/adventures").json() if a["id"] == test_id)
    assert row["source"] == "playtest"
    with db.session() as conn:
        counted = next(u for u in users.list_users(conn) if u["username"] == TEST_AUTH_USER)
    assert counted["adventure_count"] == 0
    listed = client.get(f"{base}/playtests").json()["playtests"]
    assert [p["id"] for p in listed] == [test_id] and listed[0]["run"] is None

    gone = client.delete(f"{base}/playtests/{test_id}")
    assert gone.status_code == 200 and gone.json()["deleted"] is True
    with db.session() as conn:
        assert db.get_adventure(conn, test_id) is None
    assert client.get(f"{base}/playtests").json()["playtests"] == []


def test_playtest_from_save_copies_and_leaves_the_campaign_alone(client):
    scenario = _scenario()
    campaign = make_adventure(title="Campanha", owner=TEST_AUTH_USER)
    add_action(campaign["id"], 0, "start", "Era uma vez.")
    add_action(campaign["id"], 1, "do", "\n> You abre a porta\n")
    with db.session() as conn:
        db.insert_card(conn, campaign["id"], title="Ferreiro", type="character", entry="Forja espadas.")
        before = dict(db.get_adventure(conn, campaign["id"]))

    made = client.post(f"/api/scenarios/{scenario['id']}/playtest",
                       json={"from_adventure_id": campaign["id"], "level": 3, "quest_id": "divida"})
    assert made.status_code == 201, made.text
    test_id = made.json()["id"]
    assert test_id != campaign["id"] and made.json()["action_count"] == 2
    with db.session() as conn:
        assert db.get_adventure(conn, campaign["id"]) == before
        assert db.get_adventure(conn, test_id)["source"] == "playtest"
        assert [c["title"] for c in db.list_cards(conn, test_id)] == ["Ferreiro"]
    sim = _sim(test_id)
    assert sim["world"]["narrator"] == "Sempre chove no porto."
    assert next(q for q in sim["quests"] if q["id"] == "divida")["status"] == "accepted"
    assert sim["actors"][sim_state.actor_key(TEST_AUTH_USER)]["level"] == 3
    assert "world" not in _sim(campaign["id"])

    # Preset impossível: nada fica para trás.
    bad = client.post(f"/api/scenarios/{scenario['id']}/playtest",
                      json={"from_adventure_id": campaign["id"], "quest_id": "nao-existe"})
    assert bad.status_code == 400
    assert len(client.get(f"/api/scenarios/{scenario['id']}/playtests").json()["playtests"]) == 1


def test_only_the_scenario_owner_tests_and_a_real_save_is_never_a_playtest(client):
    scenario = _scenario()
    campaign = make_adventure(title="Campanha", owner=TEST_AUTH_USER, scenario_id=scenario["id"])
    base = f"/api/scenarios/{scenario['id']}"
    # Uma campanha de verdade não é descartada nem jogada pelo testador.
    assert client.delete(f"{base}/playtests/{campaign['id']}").status_code == 404
    assert client.post(f"{base}/playtests/{campaign['id']}/run", json={}).status_code == 404
    assert playtest.discard(campaign["id"]) is False
    try:
        playtest.run(campaign["id"], make_llm_transport(), user=TEST_AUTH_USER, turns=1)
    except Exception as exc:
        assert getattr(exc, "code", "") == "not_a_playtest"
    else:
        raise AssertionError("o testador jogou numa campanha")
    with db.session() as conn:
        assert len(db.list_actions(conn, campaign["id"])) == 0
        users.create_user(conn, "Bia", "senha-da-bia")
    _login(client, "Bia", "senha-da-bia")
    assert client.post(f"{base}/playtest", json={}).status_code == 403
    assert client.get(f"{base}/playtests").status_code == 403


def test_automatic_tester_reports_triggers_quests_and_engine_errors(client):
    scenario = _scenario()
    base = f"/api/scenarios/{scenario['id']}"
    test_id = client.post(f"{base}/playtest", json={}).json()["id"]

    queued = client.post(f"{base}/playtests/{test_id}/run", json={"turns": 2, "script": ["subo ao farol"]})
    assert queued.status_code == 202, queued.text
    assert queued.json()["playtest"]["run"]["status"] == "pending"
    # Um teste por vez na mesma partida.
    assert client.post(f"{base}/playtests/{test_id}/run", json={}).status_code == 409
    assert jobs.process_pending(make_llm_transport(tokens=("Você", " sobe."))) >= 1

    run = client.get(f"{base}/playtests").json()["playtests"][0]["run"]
    assert run["status"] == "done", run
    report = run["report"]
    assert report["turns_played"] == 2 and report["errors"] == [] and report["ok"] is True
    assert report["turns"][0]["action"] == "subo ao farol" and report["turns"][0]["origin"] == "script"
    # O segundo turno saiu do modelo (falso): a ação é o texto que ele devolveu.
    assert report["turns"][1]["origin"] == "llm" and report["turns"][1]["action"] == "Você sobe."
    triggers = {row["id"]: row for row in report["triggers"]}
    assert triggers["t-chegada"]["fired"] is True and triggers["t-chegada"]["turn"] == 1
    assert triggers["t-longe"]["fired"] is False and triggers["t-longe"]["turn"] is None
    assert "turn" in triggers["t-longe"]["label"]
    quests = {row["id"]: row for row in report["quests"]}
    assert quests["sino"]["advanced"] is True
    assert (quests["sino"]["from"], quests["sino"]["to"]) == ("available", "accepted")
    assert quests["divida"]["advanced"] is False and quests["divida"]["to"] == "hidden"
    with db.session() as conn:
        assert len(db.list_actions(conn, test_id)) == 5  # início + 2 × (ação, narração)

    # Com o modelo fora do ar o relatório traz o erro em vez de sumir com ele.
    client.post(f"{base}/playtests/{test_id}/run", json={"turns": 1, "script": ["sigo"]})
    jobs.process_pending(make_llm_transport(fail="http500"))
    failed = client.get(f"{base}/playtests").json()["playtests"][0]["run"]["report"]
    assert failed["ok"] is False and failed["errors"] and failed["errors"][0]["turn"] == 1
