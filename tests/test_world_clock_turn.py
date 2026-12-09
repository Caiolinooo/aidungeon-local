"""O relógio e o clima andam com o turno narrado, no mesmo commit da prosa."""

from __future__ import annotations

import json

from app import db, game_engine, npc_feelings
from app.sim import clock, environment, life, packs, rules, state

from conftest import add_action, make_adventure, make_llm_transport

MORNING = "O sol brilha sobre o cais pela manhã."


def _adventure(opening: str = MORNING, **fields) -> dict:
    adv = make_adventure(title="Cais", **fields)
    add_action(adv["id"], 0, "start", opening)
    return adv


def _done(events: list[dict]) -> dict:
    dones = [event for event in events if event["event"] == "done"]
    assert dones, f"sem evento done: {events}"
    return dones[-1]["data"]


def _turn(adventure_id: str, type_: str, text: str, narration: str, **kwargs) -> dict:
    return _done(list(game_engine.handle_action(
        adventure_id, type_, text, transport=make_llm_transport(tokens=(narration,)), **kwargs)))


def _sim(adventure_id: str) -> dict:
    with db.session() as conn:
        return db.get_adventure(conn, adventure_id)["sim_state"]


def _set_sim(adventure_id: str, sim: dict) -> None:
    with db.session() as conn:
        db.set_sim_state(conn, adventure_id, sim)


def test_turn_advances_clock_and_follows_prose(tmp_db):
    adv = _adventure()
    _turn(adv["id"], "do", "Espero no cais", "Ao anoitecer, o cais esvazia.")
    got = _sim(adv["id"])["life"]
    assert got["minute"] == 1200 and got["world_on"] is True
    assert got["enabled"] is False  # o relógio não liga as necessidades


def test_turn_without_time_mark_spends_the_turn_minutes(tmp_db):
    adv = _adventure()
    _turn(adv["id"], "do", "Espero no cais", "A maré sobe devagar.")
    got = _sim(adv["id"])["life"]
    assert (got["day"], got["minute"]) == (1, 540 + 60)


def test_first_turn_of_bare_adventure_creates_clock(tmp_db):
    adv = _adventure("You stand before the gate.")
    assert not _sim(adv["id"]).get("life")
    data = _turn(adv["id"], "do", "knock", "The gate creaks.")
    assert data["action"]["text"] == "The gate creaks."
    got = _sim(adv["id"])["life"]
    assert (got["day"], got["minute"]) == (1, 480 + 15)


def test_continue_spends_ten_minutes(tmp_db):
    adv = _adventure()
    _done(list(game_engine.handle_continue(
        adv["id"], transport=make_llm_transport(tokens=("A maré sobe devagar.",)))))
    assert _sim(adv["id"])["life"]["minute"] == 540 + 10


def test_retry_does_not_advance_clock_again(tmp_db):
    adv = _adventure()
    _turn(adv["id"], "do", "Espero no cais", "A maré sobe devagar.")
    before = _sim(adv["id"])["life"]
    _done(list(game_engine.handle_retry(
        adv["id"], transport=make_llm_transport(tokens=("Gaivotas gritam no alto.",)))))
    assert _sim(adv["id"])["life"] == before


def test_undo_restores_clock(tmp_db):
    adv = _adventure()
    with db.session() as conn:
        before = db.get_adventure(conn, adv["id"])["sim_state"].get("life")
    _turn(adv["id"], "do", "Espero no cais", "Ao anoitecer, o cais esvazia.")
    assert _sim(adv["id"])["life"]["minute"] == 1200
    game_engine.handle_undo(adv["id"])
    assert _sim(adv["id"]).get("life") == before


def test_undo_restores_an_existing_clock(tmp_db):
    adv = _adventure()
    sim = state.empty()
    clock.ensure(sim)
    sim["life"]["minute"] = 600
    _set_sim(adv["id"], sim)
    before = _sim(adv["id"])["life"]
    _turn(adv["id"], "do", "Espero no cais", "A chuva desaba ao anoitecer.")
    game_engine.handle_undo(adv["id"])
    assert _sim(adv["id"])["life"] == before


def test_undo_restores_clock_with_rules_pack(tmp_db):
    # Com pacote, o desfazer junta o antes/depois do motor com o estado atual:
    # o relógio da narração tem que entrar no "depois" do turno.
    adv = _adventure(owner="hero")
    sim = state.empty()
    sim["pack"] = "d20"
    rules.ensure_actor(sim, packs.load_pack("d20"), "hero", "Aldric",
                       {"str": 12, "dex": 12, "con": 12, "int": 10, "wis": 10, "cha": 10})
    _set_sim(adv["id"], sim)
    _turn(adv["id"], "say", "Olá, marinheiro", "Ao anoitecer, o cais esvazia.", user="hero")
    with db.session() as conn:
        # O motor rodou e guardou antes/depois deste turno.
        said = [row for row in db.list_actions(conn, adv["id"]) if row["type"] == "say"][-1]
        assert "after" in (db.get_action_rules(conn, said["id"]) or {})
    assert _sim(adv["id"])["life"]["minute"] == 1200
    game_engine.handle_undo(adv["id"])
    assert _sim(adv["id"]).get("life") is None


def test_prose_rain_sets_weather_for_the_day(tmp_db):
    adv = _adventure()
    _turn(adv["id"], "do", "Olho o céu", "A chuva desaba.")
    with db.session() as conn:
        fresh = db.get_adventure(conn, adv["id"])
    assert environment.weather_at(state.load(fresh)) == "chuva"


def test_engine_advanced_turn_only_follows_prose(tmp_db):
    adv = _adventure()
    sim = state.empty()
    life.enable(sim, 5)
    sim["life"]["minute"] = 600
    _set_sim(adv["id"], sim)
    action = {"type": "do", "text": "\n> You Espero no cais\n"}
    with db.session() as conn:
        # Modo Vida ligado e ação: o motor já passou o tempo (deduzido).
        info = game_engine._advance_world_clock(conn, adv["id"], action, "A maré sobe.")
    assert info["jumped"] is False
    assert _sim(adv["id"])["life"]["minute"] == 600
    with db.session() as conn:
        # Quem sabe o que o motor fez diz explicitamente.
        game_engine._advance_world_clock(conn, adv["id"], action, "A maré sobe.",
                                         engine_advanced=False)
    assert _sim(adv["id"])["life"]["minute"] == 660


def test_crossing_midnight_fades_feelings(tmp_db):
    adv = _adventure()
    sim = state.empty()
    clock.ensure(sim)
    sim["life"]["minute"] = 1430
    _set_sim(adv["id"], sim)
    surprise = npc_feelings.normalize({"kind": "surpresa", "intensity": 60}, 0)
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], type="character", title="Ada", triggers=[],
                              entry="", sheet=json.dumps({"feelings": [surprise]}))
        info = game_engine._advance_world_clock(
            conn, adv["id"], {"type": "do", "text": "\n> You abro a porta\n"}, "A porta range.")
        stored = json.loads(db.get_card(conn, adv["id"], card["id"])["sheet"])
    assert info["crossed_midnight"] is True and info["now"] == 1440 + 5
    assert "feelings" not in stored


def test_clock_failure_does_not_break_the_turn(tmp_db, monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("relógio quebrado")

    monkeypatch.setattr("app.sim.clock.after_narration", boom)
    adv = _adventure()
    data = _turn(adv["id"], "do", "Espero no cais", "Ao anoitecer, o cais esvazia.")
    assert data["action"]["text"] == "Ao anoitecer, o cais esvazia."
    assert not _sim(adv["id"]).get("life")
