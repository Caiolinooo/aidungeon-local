"""NPCs em combate: engajamento, ações por porte, fuga, rendição e plano do modelo."""

from __future__ import annotations

import json

from app import db
from app.sim import combat, rules, state

from conftest import add_action
from test_sim_flow import _armed, _events, _Narrator
from test_sim_rules import Script, _actor, _intent


class Coin(Script):
    def __init__(self, rolls, coin: float) -> None:
        super().__init__(rolls)
        self.coin = coin

    def random(self) -> float:
        return self.coin


def _foe(sim: dict, slug: str, **over) -> dict:
    foe = {
        "name": slug.title(), "toughness": "normal", "hp": 18, "hp_max": 18,
        "ac": 13, "atk": 4, "dmg": "1d6+2", "xp": 50, "gold": "", "card_id": None,
        "dead": False,
    }
    foe.update(over)
    sim.setdefault("foes", {})[slug] = foe
    return foe


def test_hostile_attack_engages_and_the_foe_strikes_back():
    sim, pack, key = _actor()
    out = rules.resolve(sim, pack, _intent(
        kind="attack", target="Orc", toughness="normal", weapon="espada", hostile=True,
    ), key, [], 0, Script([2, 15, 3]))
    foe = sim["foes"]["orc"]
    assert foe["engaged_until"] == combat.ENGAGE_TURNS
    assert any(step["text"].startswith("Ataque de Orc:") for step in out.steps)


def test_engaged_foe_acts_even_when_the_player_does_something_else():
    sim, pack, key = _actor()
    _foe(sim, "orc", engaged_until=3)
    sim["turn"] = 2
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Script([15, 3]))
    assert [step["label"] for step in out.steps] == ["counter", "counter-damage"]


def test_engagement_expires():
    sim, pack, key = _actor()
    _foe(sim, "orc", engaged_until=3)
    sim["turn"] = 4
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Script([]))
    assert out.steps == []


def test_boss_acts_three_times_and_stops_when_the_player_falls():
    sim, pack, key = _actor()
    _foe(sim, "dragao", toughness="boss", hp=110, hp_max=110, atk=8, dmg="1d4", engaged_until=5)
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0,
                        Script([15, 1, 15, 1, 15, 1]))
    assert sum(1 for step in out.steps if step["label"] == "counter") == 3
    sim["actors"][key]["hp"] = 1
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Script([15, 4]))
    assert sum(1 for step in out.steps if step["label"] == "counter") == 1
    assert sim["actors"][key]["down"] is True


def test_wounded_weak_foe_flees_and_normal_may_surrender():
    sim, pack, key = _actor()
    _foe(sim, "rato", toughness="weak", hp=1, hp_max=6, engaged_until=5)
    _foe(sim, "bandido", hp=2, hp_max=18, engaged_until=5)
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Coin([], 0.1))
    texts = [step["text"] for step in out.steps]
    assert "Rato foge da luta." in texts
    assert "Bandido se rende." in texts
    assert combat.active_foes(sim) == []
    assert "rendido" in combat.foe_label(sim["foes"]["bandido"])


def test_plan_overrides_the_policy_and_is_consumed():
    sim, pack, key = _actor()
    _foe(sim, "orc", engaged_until=5)
    sim["npc_plans"] = {"orc": {"action": "hold", "tactic": "Recue para trás da mesa."}}
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Script([]))
    texts = [step["text"] for step in out.steps]
    assert texts == ["Orc: Recue para trás da mesa.", "Orc recua e não ataca neste turno."]
    assert "npc_plans" not in sim


def test_hostile_stance_npc_starts_a_fight(tmp_db, monkeypatch):
    adv = _armed(monkeypatch)
    hostile = {"relationship": 10, "trust": 5, "distrust": 80, "fear": 5,
               "desire": 5, "boldness": 90}
    with db.session() as conn:
        db.insert_card(conn, adv["id"], title="Brutus", type="character", entry="capanga",
                       sheet=json.dumps({"status": "alive", "bonds": hostile}))
    add_action(adv["id"], 1, "continue", "Brutus cospe no chão e fecha os punhos.")
    narrator = _Narrator({"kind": "none"})
    events = _events(adv["id"], narrator, "olho em volta procurando a saída")
    resolution = next(event["data"] for event in events if event["event"] == "rules_roll")
    assert "Brutus parte para a briga." in resolution["notes"]
    assert any(step["text"].startswith("Ataque de Brutus") for step in resolution["steps"])
    with db.session() as conn:
        stored = db.get_adventure(conn, adv["id"])["sim_state"]
    assert combat.is_active(stored, stored["foes"]["brutus"])


def test_llm_plans_parse_and_ignore_unknown_ids(monkeypatch):
    sim = state.empty()
    sim["turn"] = 1
    _foe(sim, "orc", engaged_until=3)
    from app import llm_client
    monkeypatch.setattr(llm_client, "chat_completion", lambda *a, **k: json.dumps({"plans": [
        {"id": "orc", "action": "flee", "tactic": "Corra para a porta."},
        {"id": "fantasma", "action": "attack"},
    ]}))
    plans = combat.llm_plans(sim, "", {}, None, {})
    assert plans == {"orc": {"action": "flee", "tactic": "Corra para a porta."}}


def test_options_route_toggles_model_tactics(client):
    from conftest import TEST_AUTH_USER, make_adventure
    adv = make_adventure(title="Arena", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.get(base).json()["options"] == {"npc_tactics_llm": False}
    res = client.put(f"{base}/options", json={"npc_tactics_llm": True})
    assert res.status_code == 200, res.text
    assert res.json()["options"] == {"npc_tactics_llm": True}


def _feeling(kind: str, intensity: int, at: int = 0) -> dict:
    return {"kind": kind, "label": kind.title(), "intensity": intensity, "toward": "player",
            "cause": "", "since": at, "updated": at}


def _wary_card(*feelings: dict) -> dict:
    # Postura antiga `resist`: confiança baixa, mas não no corte do ataque.
    bonds = {"relationship": 40, "trust": 30, "distrust": 30, "fear": 15, "desire": 15, "boldness": 60}
    return {"id": "card-tomas", "title": "Tomás", "type": "character", "triggers": [],
            "entry": "estivador", "sheet": json.dumps({"status": "alive", "bonds": bonds,
                                                       "feelings": list(feelings)})}


def test_mild_anger_does_not_engage_a_wary_npc():
    sim, pack, _key = _actor()
    from app import npc_bonds
    card = _wary_card(_feeling("raiva", 40))
    assert npc_bonds._legacy_stance(npc_bonds.read_bonds(json.loads(card["sheet"]))) == "resist"
    assert combat.stance_aggressors(sim, pack, [card], "Tomás encara você.") == []
    assert sim["foes"] == {}


def test_strong_anger_engages_a_wary_npc():
    sim, pack, _key = _actor()
    card = _wary_card(_feeling("raiva", 90), _feeling("ressentimento", 90))
    assert combat.stance_aggressors(sim, pack, [card], "Tomás encara você.") == ["Tomás"]
    (foe,) = sim["foes"].values()
    assert combat.is_active(sim, foe)


def test_old_anger_fades_with_the_world_clock():
    sim, pack, _key = _actor()
    sim["life"] = {"day": 4, "minute": 0}  # 3 dias depois: raiva 90 decai para 30
    card = _wary_card(_feeling("raiva", 90), _feeling("ressentimento", 90))
    assert combat.stance_aggressors(sim, pack, [card], "Tomás encara você.") == []
