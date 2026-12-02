"""Gatilhos novos, eventos narrativos e arcos: estado, turno sem pack e rotas."""

from __future__ import annotations

import json

import pytest

from app import db, game_engine, users
from app.sim import quests, state, story, triggers

from conftest import TEST_AUTH_USER, add_action, make_adventure
from test_sim_flow import _Narrator
from test_sim_routes import _login


def _sim() -> dict:
    sim = state.empty()
    sim["turn"] = 1
    return sim


def _turn(sim: dict) -> tuple[list[str], list[str]]:
    sim["turn"] = int(sim.get("turn") or 0) + 1
    return triggers.advance_world(None, "", sim)


def test_story_effect_reaches_the_turn_once():
    sim = _sim()
    quests.add_trigger(sim, {
        "when": [{"fact": "turn", "value": 2}],
        "apply": [{"type": "story", "text": "Um sino toca ao longe."}],
    })
    lines, _ = _turn(sim)
    assert lines == ["Um sino toca ao longe."]
    lines, _ = _turn(sim)
    assert lines == []


def test_recurring_trigger_fires_once_per_turn():
    sim = _sim()
    quests.add_trigger(sim, {
        "recurring": True,
        "when": [{"fact": "flag", "name": "chuva"}],
        "apply": [{"type": "story", "text": "A chuva continua."}],
    })
    assert _turn(sim)[0] == []
    story.set_flag(sim, "chuva", True)
    assert _turn(sim)[0] == ["A chuva continua."]
    assert _turn(sim)[0] == ["A chuva continua."]
    # Segunda passagem no mesmo turno não repete.
    assert triggers.advance_world(None, "", sim)[0] == []


def test_event_runs_for_its_turns_then_applies_effects():
    sim = _sim()
    story.define_event(sim, {
        "id": "courier",
        "title": "O mensageiro ferido",
        "beats": "Um mensageiro cai aos pés do jogador com uma carta.",
        "target_turns": 2,
        "on_complete": [{
            "type": "quest_add", "title": "Entregar a carta", "arc_id": "sino",
        }],
    })
    quests.add_trigger(sim, {
        "when": [{"fact": "turn", "value": 2}],
        "apply": [{"type": "event_start", "event_id": "courier"}],
    })
    lines, notes = _turn(sim)
    assert any("turno 1 de 2" in line for line in lines)
    assert "Evento começou: O mensageiro ferido." in notes
    lines, notes = _turn(sim)
    assert any("último turno" in line for line in lines)
    assert "Evento concluído: O mensageiro ferido." in notes
    assert "Nova missão: Entregar a carta." in notes
    quest = next(q for q in sim["quests"] if q["title"] == "Entregar a carta")
    assert quest["status"] == "available" and quest["arc_id"] == "sino"
    assert sim["events"]["courier"]["status"] == "completed"
    assert _turn(sim)[0] == []


def test_outcome_condition_reveals_a_secret_only_on_that_turn():
    sim = _sim()
    story.define_arc(sim, {
        "id": "sino", "title": "O sino afogado", "theme": "a maré responde",
        "secrets": ["O capitão do porto abafa o sino há anos.", "O sino é uma prisão."],
    })
    quests.add_trigger(sim, {
        "when": [{"fact": "outcome", "op": "gte", "value": "Grande sucesso"}],
        "apply": [{"type": "arc_reveal", "arc_id": "sino"}],
    })
    block = story.world_block(sim)
    assert "não revele" in block and "abafa o sino" in block
    sim["turn"] = 2
    sim["last_outcome"] = {"tier": "success", "turn": 2, "kind": "skill"}
    assert triggers.advance_world(None, "", sim)[0] == []
    sim["turn"] = 3
    sim["last_outcome"] = {"tier": "critical_success", "turn": 3, "kind": "skill"}
    lines, notes = triggers.advance_world(None, "", sim)
    assert any("abafa o sino" in line for line in lines)
    assert notes == ["Arco O sino afogado: um segredo veio à tona."]
    assert sim["arcs"]["sino"]["revealed"] == [0]
    assert "Já revelado: O capitão" in story.world_block(sim)


def test_arc_concludes_after_enough_quests():
    sim = _sim()
    story.define_arc(sim, {"id": "sino", "title": "O sino", "min_quests": 1,
                           "conclusion": "O santuário dorme."})
    quests.create(sim, {"title": "Achar o sino", "status": "accepted", "arc_id": "sino"})
    assert _turn(sim)[1] == []
    sim["quests"][0]["status"] = "completed"
    lines, notes = _turn(sim)
    assert notes == ["Arco concluído: O sino."]
    assert any("O santuário dorme." in line for line in lines)


def test_failed_effect_rolls_back_the_whole_trigger():
    sim = _sim()
    quests.add_trigger(sim, {
        "when": [{"fact": "turn", "value": 1}],
        "apply": [
            {"type": "flag", "name": "visto", "value": True},
            {"type": "event_start", "event_id": "nao-existe"},
        ],
    })
    _turn(sim)
    assert sim.get("flags", {}) == {}
    assert not sim["triggers"][0]["applied"]


def test_bad_effect_type_is_rejected():
    with pytest.raises(quests.QuestError):
        quests.normalize_effect({"type": "explodir"}, "")
    with pytest.raises(quests.QuestError):
        quests.normalize_trigger({
            "when": [{"fact": "quest", "value": "completed"}],
            "apply": [{"type": "story", "text": "x"}],
        }, "", set())


def test_turn_without_pack_runs_the_world_and_skips_the_intent_call(tmp_db):
    adv = make_adventure(title="Porto", owner="hero")
    add_action(adv["id"], 0, "start", "Você chega ao porto.")
    sim = state.empty()
    quests.add_trigger(sim, {
        "when": [{"fact": "turn", "value": 1}],
        "apply": [{"type": "story", "text": "Uma gaivota rouba o pão de alguém."}],
    })
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
    narrator = _Narrator({"kind": "none"})
    list(game_engine.handle_action(
        adv["id"], "do", "caminho pelo cais olhando os barcos",
        transport=narrator.transport(), user="hero",
    ))
    systems = [
        (call.get("messages") or [{}])[0].get("content") or "" for call in narrator.calls
    ]
    assert not any("Classifique" in text for text in systems)
    stream = next(call for call in narrator.calls if call.get("stream"))
    assert "gaivota" in json.dumps(stream["messages"], ensure_ascii=False)
    with db.session() as conn:
        stored = db.get_adventure(conn, adv["id"])["sim_state"]
    assert stored["turn"] == 1 and stored["story_queue"] == []


def test_routes_create_events_and_arcs_and_hide_secrets(client):
    adv = make_adventure(title="Porto", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    res = client.post(f"{base}/arcs", json={
        "id": "sino", "title": "O sino", "secrets": ["Segredo do porto."],
    })
    assert res.status_code == 200, res.text
    assert res.json()["arcs"][0]["secrets"] == ["Segredo do porto."]
    res = client.post(f"{base}/events", json={
        "title": "Tempestade", "beats": "O vento derruba as velas.", "target_turns": 2,
    })
    assert res.status_code == 200, res.text
    event_id = res.json()["events"][0]["id"]
    res = client.post(f"{base}/events/{event_id}/start")
    assert res.json()["events"][0]["status"] == "active"
    assert client.post(f"{base}/events/nada/start").status_code == 404
    res = client.post(f"{base}/triggers", json={
        "when": [{"fact": "outcome", "value": "mixed"}],
        "apply": [{"type": "arc_status", "arc_id": "sino", "status": "failed"}],
    })
    assert res.status_code == 200, res.text
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
        db.share_adventure(conn, adv["id"], "Mira")
    _login(client, "Mira", "mira-pass")
    view = client.get(base).json()
    assert view["arcs"] == [{
        "id": "sino", "title": "O sino", "theme": "", "status": "active", "revealed": [],
    }]
    assert "Segredo" not in json.dumps(view)
