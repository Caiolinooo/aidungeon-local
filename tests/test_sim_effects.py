"""Efeitos públicos do turno e barra da cena (/sim/hud)."""

from __future__ import annotations

import copy

from app import db
from app.sim import effects, state

from conftest import TEST_AUTH_USER, make_adventure


def _sim() -> dict:
    sim = state.empty()
    sim["pack"] = "d20"
    sim["turn"] = 3
    sim["actors"] = {"hero": {
        "name": "Ana", "hp": 12, "hp_max": 15, "level": 1, "xp": 80,
        "resources": {"gold": 5, "Mana": 4},
        "inventory": [{"name": "Poção", "qty": 2}, {"name": "Corda"}],
        "skill_levels": {"furtividade": {"name": "Furtividade", "level": 0, "xp": 10}},
    }}
    sim["quests"] = [
        {"id": "q1", "title": "O farol", "status": "accepted", "progress": {"value": 1, "target": 3}},
        {"id": "q2", "title": "Segredo do porto", "status": "hidden"},
        {"id": "q3", "title": "A carta", "status": "planned"},
    ]
    sim["factions"] = {"guarda": {"name": "Guarda", "rep": 5}}
    sim["foes"] = {"f1": {"name": "Bandido", "hp": 4, "hp_max": 9}}
    sim["arcs"] = {"a1": {"title": "Arco", "secrets": ["O prefeito mente", "O farol é falso"], "revealed": []}}
    sim["events"] = {"e1": {"title": "Tempestade", "status": "pending"}}
    sim["flags"] = {"traidor": True}
    return sim


def _kinds(rows):
    return [row["kind"] for row in rows]


def test_turn_effects_cover_actor_and_world():
    before = _sim()
    after = copy.deepcopy(before)
    hero = after["actors"]["hero"]
    hero.update(hp=8, level=2, xp=130, title="Aventureira")
    hero["resources"] = {"gold": 15, "Mana": 1}
    hero["inventory"] = [{"name": "Poção", "qty": 1}, {"name": "Corda"}, {"name": "Espada curta"}]
    hero["skill_levels"]["furtividade"]["level"] = 1
    after["quests"][0]["progress"]["value"] = 2
    after["factions"]["guarda"]["rep"] = 30
    after["foes"]["f1"]["dead"] = True
    after["arcs"]["a1"]["revealed"] = [0]
    after["events"]["e1"]["status"] = "active"

    rows = effects.compute(before, after, "hero")
    by_kind = {row["kind"]: row for row in rows}
    assert by_kind["hp"] == {"kind": "hp", "tone": "bad", "label": "-4 PV", "delta": -4, "detail": "8/15"}
    assert by_kind["level"]["label"] == "Nível 2"
    assert by_kind["xp"]["delta"] == 50
    assert by_kind["gold"]["label"] == "+10 Ouro"
    assert by_kind["resource"]["label"] == "-3 Mana"
    assert by_kind["item_gained"]["label"] == "Espada curta"
    assert by_kind["item_lost"] == {"kind": "item_lost", "tone": "bad", "label": "Poção", "delta": -1}
    assert by_kind["skill_level"]["detail"] == "nível 1"
    assert by_kind["quest_progress"]["detail"] == "2/3"
    assert by_kind["faction"]["delta"] == 25 and "→" in by_kind["faction"]["detail"]
    assert by_kind["foe_defeated"]["label"] == "Bandido"
    assert by_kind["event_started"]["label"] == "Tempestade"
    assert by_kind["arc_revealed"]["detail"] == "O prefeito mente"
    assert all(row["kind"] in effects.KINDS for row in rows)


def test_hidden_state_never_becomes_an_effect():
    before = _sim()
    after = copy.deepcopy(before)
    after["quests"][1]["title"] = "Segredo do porto (mudou)"
    after["quests"][2]["status"] = "planned"
    after["flags"]["traidor"] = False
    after["triggers"] = [{"id": "t1", "when": [], "apply": []}]
    after["arcs"]["a1"]["secrets"].append("Nunca revelado")
    rows = effects.compute(before, after, "hero")
    text = repr(rows)
    assert rows == []
    assert "Segredo" not in text and "traidor" not in text and "Nunca" not in text


def test_quest_that_becomes_visible_is_announced():
    before = _sim()
    after = copy.deepcopy(before)
    after["quests"][1]["status"] = "available"
    after["quests"][0]["status"] = "completed"
    rows = effects.compute(before, after, "hero")
    assert {"quest_started", "quest_done"} <= set(_kinds(rows))


def test_new_actor_is_not_reported_as_gains():
    before = _sim()
    after = copy.deepcopy(before)
    after["actors"]["novo"] = {"name": "Bia", "hp": 10, "inventory": [{"name": "Faca"}], "xp": 0}
    assert effects.compute(before, after, "novo") == []


def test_outcome_rank_on_the_ladder():
    assert effects.decorate_outcome({"tier": "critical_success", "name": "x"})["rank"] == 8
    assert effects.decorate_outcome({"tier": "impossible"})["ladder"] == 8
    assert effects.decorate_outcome(None) is None


def test_old_action_history_gets_effects_without_snapshots(tmp_db):
    before = _sim()
    after = copy.deepcopy(before)
    after["turn"] = 4
    after["actors"]["hero"]["hp"] = 10
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Antiga")
        action = db.insert_action(conn, adv["id"], 0, "do", "> You attack")
        db.set_action_rules(conn, int(action["id"]), {
            "before": before, "after": after, "cards": {},
            "resolution": {"outcome": {"tier": "failure", "name": "Falha", "success": False},
                           "block": "[segredo do narrador]"},
        })
        rules = db.list_actions(conn, adv["id"])[0]["rules"]
    assert rules["effects"] == [{"kind": "hp", "tone": "bad", "label": "-2 PV", "delta": -2, "detail": "10/15"}]
    assert rules["outcome"]["rank"] == 3
    assert rules["turn"] == 4
    assert "block" not in rules and "before" not in rules and "after" not in rules


def test_hud_shows_public_state_only(client):
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    sim = _sim()
    sim["actors"] = {state.actor_key(TEST_AUTH_USER): sim["actors"]["hero"]}
    sim["foes"]["f1"]["engaged_until"] = 10
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
    res = client.get(f"/api/adventures/{adv['id']}/sim/hud")
    assert res.status_code == 200, res.text
    hud = res.json()
    assert hud["engine"] is True and hud["turn"] == 3
    assert hud["actor"]["hp"] == 12 and hud["actor"]["gold"] == 5
    assert hud["quest"] == {"id": "q1", "title": "O farol", "status": "accepted",
                            "progress": {"value": 1, "target": 3}}
    assert hud["quests_open"] == 1
    assert hud["foes"] == [{"name": "Bandido", "hp": 4, "hp_max": 9}]
    body = res.text
    assert "Segredo do porto" not in body and "traidor" not in body and "prefeito" not in body


def test_hud_without_engine_and_for_strangers(client):
    adv = make_adventure(title="Livre", owner=TEST_AUTH_USER)
    res = client.get(f"/api/adventures/{adv['id']}/sim/hud")
    assert res.status_code == 200, res.text
    assert res.json()["engine"] is False and res.json()["actor"] is None
    other = make_adventure(title="Alheia", owner="outra_pessoa")
    assert client.get(f"/api/adventures/{other['id']}/sim/hud").status_code in (403, 404)


def test_starting_values_are_not_reported_as_gains():
    # Mana criada agora (ensure_resources) e nível herdado da ficha antiga.
    before = _sim()
    after = copy.deepcopy(before)
    hero = after["actors"]["hero"]
    hero["resources"]["Fé"] = 10
    hero.update(sheet_seeded=True, level=5, xp=2400, hp=30, hp_max=30)
    rows = effects.compute(before, after, "hero")
    assert not any(row["kind"] in ("resource", "level", "xp", "hp") for row in rows), rows


def test_broken_state_does_not_break_the_turn(tmp_db, monkeypatch):
    from app.sim import engine, packs, rules
    from test_sim_rng import ATTACK, add_action

    def boom(*args, **kwargs):
        raise TypeError("estado importado estranho")

    monkeypatch.setattr("app.sim.intent.classify", lambda *args, **kwargs: dict(ATTACK))
    monkeypatch.setattr(engine.effects, "compute", boom)
    adv = make_adventure(title="Turno", owner="hero")
    action = add_action(adv["id"], 0, "do", "Ataco o goblin com a espada")
    sim = state.empty()
    sim["pack"] = "d20"
    rules.ensure_actor(sim, packs.load_pack("d20"), "hero", "Aldric",
                       {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10})
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
        adventure = db.get_adventure(conn, adv["id"])
    out = engine.run_turn(adv["id"], adventure, action, [action], "hero", {},
                          {"sim": {"enabled": True, "min_words": 3}}, None)
    assert out["resolution"]["effects"] == []
    assert out["resolution"]["steps"]
    with db.session() as conn:
        assert db.get_adventure(conn, adv["id"])["sim_state"]["turn"] == 1


def test_overflowing_resource_is_ignored():
    before = _sim()
    after = copy.deepcopy(before)
    after["actors"]["hero"]["resources"]["Mana"] = float("inf")
    rows = effects.compute(before, after, "hero")
    assert all(row["kind"] != "resource" for row in rows)
