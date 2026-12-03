from app import db, llm_client, npc_gate, voyage_creator
from app.sim import triggers
from conftest import TEST_AUTH_USER


def test_return_to_merchant_and_claim_once(client, monkeypatch):
    def entity(kind, **fields):
        return {"components": {kind: fields}}

    entities = {
        "hero": entity("PremadeCharacter", name="Brisa", description="Barqueira"),
        "start": entity("StoryStart", name="Cais", storyStart="Lia espera no porto."),
        "npc": entity("NPC", name="Lia", description="Comanda o porto."),
        "ring": entity("ItemDefinition", name="Sinete", value=12, slot="anel"),
        "quest": entity("Quest", name="O selo do cais", status="available", xp=40),
        "welcome": entity("TriggerDefinition", name="Saudação", conditions=[{"type":"action","query":"O jogador saúda Lia."}],
                          effects=[{"type":"story","instruction":"Lia responde à saudação."},
                                   {"type":"item-add","item":"ring","quantity":1},
                                   {"type":"player-experience","operator":"add","value":12}]),
    }
    monkeypatch.setattr(voyage_creator, "fetch", lambda *a: {"world": {"title": "Cais", "initialGameState":{"entities":entities}}})
    res = client.post("/api/scenarios/creator/voyage/worlds/Cais/import", headers={"X-Voyage-Key":"test"})
    assert res.status_code == 201 and not res.json()["skipped"]
    sid = res.json()["id"]
    path = f"/api/scenarios/{sid}/world"
    cfg = client.get(path).json()["config"]
    quest = cfg["quests"][0]
    quest["delivery"] = {"item":"Sinete", "npc":"Lia", "gold":16}
    cfg["shops"] = [{"name":"Noa", "gold":20, "stock":[{"name":"Sinete","qty":1,"price":12}]}]
    assert client.put(path, json={"config":cfg}).status_code == 200
    res = client.post("/api/adventures", json={"scenario_id":sid,"premade_name":"Brisa","start_id":"start"})
    assert res.status_code == 201, res.text
    aid = res.json()["id"]
    sim = f"/api/adventures/{aid}/sim"

    def act(kind, **fields):
        return client.post(sim + "/action", json={"kind":kind, **fields})

    assert act("accept_quest", target="Lia", quest_id=quest["id"]).is_success
    assert act("deliver", target="Lia").status_code == 409
    assert act("buy", target="Noa", item="Sinete", gold=5).status_code == 409
    bought = act("buy", target="Noa", item="Sinete", gold=11).json()
    assert bought["shops"][0]["gold"] == 31 and bought["shops"][0]["stock"][0]["qty"] == 0
    assert act("buy", target="Noa", item="Sinete").status_code == 409
    assert act("sell", target="Noa", item="Sinete").json()["shops"][0]["stock"][0]["qty"] == 1
    assert act("buy", target="Noa", item="Sinete", gold=11).status_code == 409  # saldo 10
    assert client.put(sim+"/actor",json={"gold":15}).is_success
    assert act("buy", target="Noa", item="Sinete", gold=11).is_success
    assert client.post(sim+"/actor/equip",json={"name":"Sinete"}).is_success
    assert act("deliver",target="Lia",item="Sinete").is_success
    assert act("deliver",target="Lia",item="Sinete").status_code == 409
    loaded = client.get(sim).json()
    assert loaded["actor"]["resources"]["gold"] == 20 and loaded["actor"]["xp"] == 40
    assert not loaded["actor"]["inventory"] and loaded["quests"][0]["status"] == "completed"

    def judge(cfg, messages, **kwargs):
        assert "O jogador saúda Lia" in messages[-1]["content"]
        return '{"decision":"allow","outcome":"Lia acena.","matched_rules":["welcome","unknown"]}'

    monkeypatch.setattr(llm_client,"chat_completion",judge)
    result = npc_gate.decide(aid, "Olá, Lia.", {}, None)
    assert result["matched_rules"] == ["welcome"] and "responde à saudação" in result["cue"]
    with db.session() as conn:
        triggers.commit_narrative(conn, aid, TEST_AUTH_USER, result["matched_rules"], 2)
        triggers.commit_narrative(conn, aid, TEST_AUTH_USER, result["matched_rules"], 2)
        saved = db.get_adventure(conn, aid)["sim_state"]
        assert not triggers.narrative_candidates(saved)
        assert saved["actors"][TEST_AUTH_USER]["xp"] == 52
        assert saved["actors"][TEST_AUTH_USER]["inventory"] == [{"name":"Sinete","qty":1}]


def test_authored_delivery_trigger_consumes_exact_item_and_pays_once(client, monkeypatch):
    entities = {
        "ring0001": {"components": {"ItemDefinition": {"name": "Sinete", "category": "Armor",
                                                       "description": "Anel antigo", "bonuses": []}}},
        "ques0001": {"components": {"Quest": {"name": "O sinete", "questSource": "Lia", "questLocation": "Cais",
                                              "creationTick": 0, "detailType": "basic", "status": "accepted"}}},
        "trig0001": {"components": {"TriggerDefinition": {
            "name": "Entrega", "recurring": True,
            "conditions": [{"type": "action", "query": "Brisa entrega o sinete a Lia."}],
            "effects": [{"type": "item-remove", "item": "ring0001", "quantity": 1},
                        {"type": "quest-complete", "questId": "ques0001"},
                        {"type": "player-experience", "operator": "add", "value": 40}]}}},
    }
    monkeypatch.setattr(voyage_creator, "fetch", lambda *a: {"world": {"title": "Entrega", "initialGameState": {"entities": entities}}})
    res = client.post("/api/scenarios/creator/voyage/worlds/example/import", headers={"X-Voyage-Key": "test"})
    assert res.is_success and not res.json()["skipped"]
    aid = client.post("/api/adventures", json={"scenario_id": res.json()["id"], "character_name": "Brisa"}).json()["id"]
    path = f"/api/adventures/{aid}/sim"
    assert client.put(path + "/actor", json={"inventory": [{"name": "Sinete falso", "qty": 1}]}).is_success
    with db.session() as conn:
        triggers.commit_narrative(conn, aid, TEST_AUTH_USER, ["trig0001"], 2)
    view = client.get(path).json()
    assert view["actor"]["xp"] == 0 and view["quests"][0]["status"] == "accepted"
    assert client.put(path + "/actor", json={"inventory": [{"name": "Sinete", "qty": 2}]}).is_success
    with db.session() as conn:
        for seq in (4, 4, 6):
            triggers.commit_narrative(conn, aid, TEST_AUTH_USER, ["trig0001"], seq)
    view = client.get(path).json()
    assert view["actor"]["inventory"] == [{"name": "Sinete", "qty": 1}]
    assert view["quests"][0]["status"] == "completed" and view["actor"]["xp"] == 40
