import json
import socket

import httpx
import pytest

from app import db, game_engine, jev, npc_gate


@pytest.fixture
def judge(monkeypatch, tmp_path):
    path = tmp_path / "judge.sock"
    reply = {"model": jev.MODEL, "answer": "refuse", "top_probability": 0.83}
    requests = []

    def handle(req):
        requests.append(json.loads(req.content))
        return httpx.Response(200, json=reply)

    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(path))
        monkeypatch.setenv("AIDUNGEON_JEV_SOCKET", str(path))
        monkeypatch.setattr(jev.httpx, "HTTPTransport", lambda uds: httpx.MockTransport(handle))
        yield reply, requests


def scene():
    return {"action": "Lia, entregue a chave.", "mode": "player_action", "scene_tail": "Na ponte.",
            "people": [{"present": True, "name": "Lia", "profile": {"entry": "Sentinela."}}]}


def test_only_accepts_confident_known_reactions(judge):
    reply, requests = judge
    assert jev.reaction(scene()) == {"model": jev.MODEL, "decision": "refuse"}
    assert "Sentinela" in requests[0]["npc"]
    for field, value in [("top_probability", 0.64), ("model", "other"), ("answer", "unknown")]:
        previous = reply[field]
        reply[field] = value
        assert jev.reaction(scene()) is None
        reply[field] = previous


def test_skips_irrelevant_or_blocked_actions(judge):
    _, requests = judge
    for override in [{"people": scene()["people"] * 2}, {"world_check": {"action_blockers": ["preso"]}},
                     {"action": "Olho o céu."}, {"mode": "continue"}]:
        assert jev.reaction(scene() | override) is None
    assert not requests


def test_offline_socket_falls_back(monkeypatch, tmp_path):
    path = tmp_path / "offline.sock"
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(path))
    monkeypatch.setenv("AIDUNGEON_JEV_SOCKET", str(path))
    assert jev.reaction(scene()) is None


def test_game_gate_honors_choice_and_records_its_source(judge, tmp_db, monkeypatch):
    with db.session() as conn:
        adventure = db.insert_adventure(conn, title="Na ponte")
        db.insert_card(conn, adventure["id"], title="Lia", type="character", entry="Sentinela.")
    def complete(cfg, messages, **opts):
        schema = opts["response_format"]["json_schema"]["schema"]
        assert schema["properties"]["decision"]["enum"] == ["refuse"]
        return json.dumps({"decision": "refuse", "outcome": "Lia guarda a chave."})

    monkeypatch.setattr(npc_gate.llm_client, "chat_completion", complete)
    result = npc_gate.decide(adventure["id"], "Lia, entregue a chave.", {}, None)
    public = game_engine._public_adjudication(result)
    assert public["decision"] == "refuse"
    assert public["decision_model"] == jev.MODEL


def test_switched_off_the_gate_does_not_ask_it(judge, tmp_db, monkeypatch):
    _, requests = judge
    with db.session() as conn:
        adventure = db.insert_adventure(conn, title="Na ponte")
        db.insert_card(conn, adventure["id"], title="Lia", type="character", entry="Sentinela.")
    monkeypatch.setattr(npc_gate.llm_client, "chat_completion", lambda cfg, messages, **opts: json.dumps(
        {"decision": "allow", "outcome": "Lia entrega a chave."}))
    result = npc_gate.decide(adventure["id"], "Lia, entregue a chave.", {"jev": False}, None)
    assert requests == []
    assert "decision_model" not in game_engine._public_adjudication(result)


def test_status_tells_the_screen_if_it_is_there(judge, monkeypatch):
    assert jev.status() == {"installed": True, "ready": False, "model": jev.MODEL}
    monkeypatch.setenv("AIDUNGEON_JEV_SOCKET", "")
    assert jev.status() == {"installed": False, "ready": False, "model": jev.MODEL}
