"""Autonomia do Modo Vida: worker, idempotência, retry e NPCs inativos."""

from __future__ import annotations

import json

import pytest

from app import db, npc_life
from app.sim import life, runtime, state
from conftest import TEST_AUTH_USER, make_adventure


def _card(adventure_id: str, title: str, status: str = "alive") -> dict:
    with db.session() as conn:
        return db.insert_card(
            conn, adventure_id, type="character", title=title,
            sheet=json.dumps({"status": status}),
        )


def _life_adventure() -> dict:
    adventure = make_adventure(owner=TEST_AUTH_USER)
    sim = state.empty()
    life.enable(sim)
    sim["life"]["minute"] = 7 * 60
    with db.session() as conn:
        db.set_sim_state(conn, adventure["id"], sim)
    return adventure


def _sim(adventure_id: str) -> dict:
    with db.session() as conn:
        return db.get_adventure(conn, adventure_id)["sim_state"]


def _tick_events(adventure_id: str) -> list[dict]:
    with db.session() as conn:
        return [dict(row) for row in conn.execute(
            "SELECT * FROM world_events WHERE adventure_id=? AND type='life_tick_completed'",
            (adventure_id,),
        )]


def test_three_idle_cycles_change_world_and_record_events_without_llm(
    tmp_db, monkeypatch,
):
    adventure = _life_adventure()
    alive = _card(adventure["id"], "Ada")
    _card(adventure["id"], "Morto", "dead")
    _card(adventure["id"], "Sumido", "missing")
    monkeypatch.setattr(
        "app.llm_client.chat_completion",
        lambda *_args, **_kwargs: pytest.fail("autonomous tick called the LLM"),
    )
    with db.session() as conn:
        runtime.set_playback(conn, adventure["id"], True, 1)

    before = _sim(adventure["id"])
    assert runtime.run_pending() == 1
    assert runtime.run_pending() == 1
    assert runtime.run_pending() == 1
    after = _sim(adventure["id"])

    assert after["life"]["minute"] == before["life"]["minute"] + 3
    npc = after["life"]["npcs"][alive["id"]]
    assert npc["needs"] != before["life"]["npcs"].get(alive["id"], {}).get("needs")
    assert npc["activity"] == "eat"
    assert set(after["life"]["npcs"]) == {alive["id"]}
    assert len(_tick_events(adventure["id"])) == 3


def test_tick_replay_does_not_duplicate_state_or_events(tmp_db):
    adventure = _life_adventure()
    _card(adventure["id"], "Ada")
    first = runtime.run_tick(adventure["id"], 60, tick_id="tick-replay")
    committed = _sim(adventure["id"])
    events_before = _tick_events(adventure["id"])

    replay = runtime.run_tick(adventure["id"], 60, tick_id="tick-replay")

    assert first["replayed"] is False
    assert replay["replayed"] is True
    assert replay["tick_id"] == first["tick_id"]
    assert _sim(adventure["id"]) == committed
    assert _tick_events(adventure["id"]) == events_before


def test_failed_tick_retry_does_not_advance_time_twice(tmp_db, monkeypatch):
    adventure = _life_adventure()
    _card(adventure["id"], "Ada")
    before = _sim(adventure["id"])

    original_record = runtime.events.record

    def fail_record(*_args, **_kwargs):
        raise RuntimeError("event insert failed")

    monkeypatch.setattr(runtime.events, "record", fail_record)
    with pytest.raises(RuntimeError, match="event insert failed"):
        runtime.run_tick(adventure["id"], 60, tick_id="tick-retry")
    assert _sim(adventure["id"]) == before
    assert _tick_events(adventure["id"]) == []

    monkeypatch.setattr(runtime.events, "record", original_record)
    result = runtime.run_tick(adventure["id"], 60, tick_id="tick-retry")
    assert result["replayed"] is False
    assert _sim(adventure["id"])["life"]["minute"] == before["life"]["minute"] + 60
    assert len(_tick_events(adventure["id"])) == 1


def test_playback_get_and_manual_step_api(client):
    adventure = _life_adventure()
    base = f"/api/adventures/{adventure['id']}/sim"

    response = client.put(f"{base}/life/playback", json={"running": True, "speed": 4})
    assert response.status_code == 200, response.text
    assert response.json()["life"]["running"] is True
    assert response.json()["life"]["speed"] == 4

    response = client.get(base)
    assert response.status_code == 200
    assert response.json()["life"]["running"] is True
    assert response.json()["life"]["speed"] == 4

    response = client.post(f"{base}/life/step", json={"minutes": 60})
    assert response.status_code == 200, response.text
    assert response.json()["life"]["minute"] == 8 * 60

    response = client.put(f"{base}/life/playback", json={"running": False})
    assert response.status_code == 200
    assert response.json()["life"]["speed"] == 4
    assert client.post(f"{base}/life/step", json={"minutes": 61}).status_code == 422
    assert client.put(
        f"{base}/life/playback", json={"running": True, "speed": 2}
    ).status_code == 422


def test_dead_and_missing_npcs_have_no_minds_or_reflections(tmp_db, monkeypatch):
    adventure = make_adventure()
    dead = _card(adventure["id"], "Morto", "dead")
    missing = _card(adventure["id"], "Sumido", "missing")
    calls = []
    monkeypatch.setattr(
        "app.llm_client.chat_completion",
        lambda *_args, **_kwargs: calls.append(1) or "{}",
    )

    assert npc_life.run_mind(adventure["id"]) == {"updated": 0}
    assert npc_life.tick_day(adventure["id"])["updated"] == 0
    assert calls == []
    with db.session() as conn:
        assert db.list_npc_memories(conn, adventure["id"], dead["id"]) == []
        assert db.list_npc_memories(conn, adventure["id"], missing["id"]) == []


def test_boredom_label_is_portuguese():
    assert life.NEED_BANDS["diversao"][2] == "entediado"


# --- mundo vivo (onda 3) ------------------------------------------------------

def test_tick_follows_the_world_switch_not_the_old_mode(tmp_db):
    from app.errors import GameError
    from app.sim import clock
    adventure = make_adventure(owner=TEST_AUTH_USER)
    sim = state.empty()
    clock.ensure(sim)  # relógio do mundo, Modo Vida antigo desligado
    with db.session() as conn:
        db.set_sim_state(conn, adventure["id"], sim)
    result = runtime.run_tick(adventure["id"], 60, tick_id="world-on")
    assert result["minutes"] == 60 and "events" in result
    sim = _sim(adventure["id"])
    sim["world"] = {"life": {"enabled": False}}
    with db.session() as conn:
        db.set_sim_state(conn, adventure["id"], sim)
    with pytest.raises(GameError) as exc:
        runtime.run_tick(adventure["id"], 60, tick_id="world-off")
    assert exc.value.code == "life_disabled"


def _owner_card(adventure_id: str, title: str = "Nara") -> dict:
    with db.session() as conn:
        return db.insert_card(conn, adventure_id, type="character", title=title,
                              sheet=json.dumps({}), player_username=TEST_AUTH_USER)


def _thirsty_owner(adventure_id: str, deprivation: float) -> None:
    sim = _sim(adventure_id)
    sim["life"]["migrated"] = life.MIGRATION
    sim["life"]["world_on"] = True
    sim["actors"][state.actor_key(TEST_AUTH_USER)] = {
        "name": "Nara", "needs": {**{key: 80 for key in life.NEEDS}, "sede": 0},
        "deprivation": {"fome": 0, "sede": deprivation, "energia": 0},
    }
    with db.session() as conn:
        db.set_sim_state(conn, adventure_id, sim)


def _playback(adventure_id: str) -> dict:
    with db.session() as conn:
        return runtime.get_playback(conn, adventure_id)


def test_idle_ticks_never_kill_the_owner_of_thirst(tmp_db):
    """Tempo automático não é ação do jogador: a privação para uma hora antes do prazo."""
    adventure = _life_adventure()
    _owner_card(adventure["id"])
    _thirsty_owner(adventure["id"], 71)
    with db.session() as conn:
        runtime.set_playback(conn, adventure["id"], True, 20)
    result = runtime.run_tick(adventure["id"], 120, tick_id="sede")
    sim = _sim(adventure["id"])
    actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
    assert not sim.get("ended")
    assert not actor.get("dead")
    assert actor["deprivation"]["sede"] == 71
    assert result["paused"] == "risco de morte"
    assert any("sede" in text for text in result["warnings"])
    assert _playback(adventure["id"])["running"] is False


def test_three_hundred_auto_ticks_leave_the_owner_alive_and_paused(tmp_db):
    from app.sim import ending
    adventure = _life_adventure()
    _owner_card(adventure["id"])
    _thirsty_owner(adventure["id"], 0)
    sim = _sim(adventure["id"])
    sim["actors"][state.actor_key(TEST_AUTH_USER)]["needs"]["sede"] = 80
    with db.session() as conn:
        db.set_sim_state(conn, adventure["id"], sim)
        runtime.set_playback(conn, adventure["id"], True, 20)
    for index in range(300):
        runtime.run_tick(adventure["id"], 20, tick_id=f"auto:{index}")
    sim = _sim(adventure["id"])
    actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
    assert "dead" not in actor
    assert ending.ended(sim) is None
    assert actor["deprivation"]["sede"] <= 71
    assert _playback(adventure["id"])["running"] is False


def test_catch_up_of_a_day_does_not_kill_a_thirsty_owner(tmp_db):
    from app.sim import ending
    adventure = _life_adventure()
    _owner_card(adventure["id"])
    _thirsty_owner(adventure["id"], 60)
    runtime.catch_up(adventure["id"], 24 * 60, key="downtime:1")
    sim = _sim(adventure["id"])
    actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
    assert ending.ended(sim) is None and not actor.get("dead")
    assert actor["deprivation"]["sede"] == 71
    assert sim["life"]["day"] == 2


def test_owner_without_a_card_has_no_body_in_the_idle_clock(tmp_db):
    adventure = _life_adventure()
    _thirsty_owner(adventure["id"], 71)
    runtime.run_tick(adventure["id"], 120, tick_id="sem-card")
    sim = _sim(adventure["id"])
    actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
    assert actor["deprivation"]["sede"] == 71 and actor["needs"]["sede"] == 0
    assert not sim.get("ended")
    # Sem actor, nenhum nasce.
    bare = _life_adventure()
    runtime.run_tick(bare["id"], 60, tick_id="sem-actor")
    assert _sim(bare["id"]).get("actors") in (None, {})


def test_ended_adventure_stops_the_clock_and_pauses(tmp_db):
    adventure = _life_adventure()
    sim = _sim(adventure["id"])
    sim["ended"] = {"result": "lose", "name": "Derrota", "turn": 3, "text": "", "narrated": True}
    with db.session() as conn:
        db.set_sim_state(conn, adventure["id"], sim)
        runtime.set_playback(conn, adventure["id"], True, 1)
    before = _sim(adventure["id"])["life"]
    result = runtime.run_tick(adventure["id"], require_running=True)
    assert result == {"skipped": "ended", "replayed": False}
    assert _sim(adventure["id"])["life"] == before
    assert _playback(adventure["id"])["running"] is False
    assert runtime.run_pending() == 0
    assert runtime.catch_up(adventure["id"], 24 * 60, key="fim")["applied"] == 0
    assert _sim(adventure["id"])["life"] == before
    assert _tick_events(adventure["id"]) == []


def test_tick_history_keeps_the_last_three_hundred(tmp_db):
    adventure = _life_adventure()
    for index in range(400):
        runtime.run_tick(adventure["id"], 1, tick_id=f"t:{index}")
    with db.session() as conn:
        count = conn.execute("SELECT COUNT(*) FROM sim_ticks WHERE adventure_id=?",
                             (adventure["id"],)).fetchone()[0]
        newest = conn.execute("SELECT 1 FROM sim_ticks WHERE adventure_id=? AND tick_id='t:399'",
                              (adventure["id"],)).fetchone()
    assert count <= 300 and newest is not None


def test_tick_payload_lists_at_most_five_activities(tmp_db):
    adventure = _life_adventure()
    for index in range(8):
        _card(adventure["id"], f"NPC {index}")
    result = runtime.run_tick(adventure["id"], 10, tick_id="cinco")
    assert len(result["activities"]) == 5


def test_idle_clock_crossing_midnight_refreshes_feelings_without_the_chronicle(tmp_db, monkeypatch):
    from app import npc_feelings
    adventure = _life_adventure()
    calls = []
    monkeypatch.setattr(npc_feelings, "refresh_all", lambda conn, aid, now: calls.append((aid, now)) or 0)
    runtime.run_tick(adventure["id"], 60, tick_id="tarde")
    assert calls == []
    runtime.run_tick(adventure["id"], 16 * 60, tick_id="meia-noite")
    assert calls == [(adventure["id"], 1440)]
    with db.session() as conn:
        # O tempo automático nunca pede a crônica paga.
        assert db.find_active_job(conn, "world_chronicle", adventure["id"]) is None
