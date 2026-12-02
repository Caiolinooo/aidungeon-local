"""Facções, estágios de relação e perícias aprendidas."""

from __future__ import annotations

import json

import pytest

from app import db, npc_bonds
from app.sim import quests, rules, society, state, triggers

from conftest import TEST_AUTH_USER, make_adventure
from test_sim_rules import Script, _actor, _intent


class Coin(Script):
    def __init__(self, rolls, coin: float) -> None:
        super().__init__(rolls)
        self.coin = coin

    def random(self) -> float:
        return self.coin


def test_faction_stage_changes_are_reported():
    sim = state.empty()
    society.define_faction(sim, {"name": "Guarda da Cidade", "members": ["Capitão Rho"]})
    assert society.adjust(sim, "guarda-da-cidade", 5) == "Guarda da Cidade: reputação 0 → 5."
    assert society.adjust(sim, "guarda-da-cidade", -30) == "Guarda da Cidade: Neutra → Desconfiada."
    assert society.adjust(sim, "guarda-da-cidade", -500) == "Guarda da Cidade: Desconfiada → Hostil."
    assert sim["factions"]["guarda-da-cidade"]["rep"] == -100
    with pytest.raises(quests.QuestError):
        society.adjust(sim, "nada", 5)


def test_killing_a_member_costs_reputation():
    sim = state.empty()
    society.define_faction(sim, {"id": "guarda", "name": "Guarda", "members": ["Capitão Rho"]})
    before = state.snapshot(sim)
    sim["foes"] = {"capitao-rho": {"name": "Capitão Rho", "dead": True, "card_id": None}}
    assert society.on_kills(sim, before) == ["Guarda: Neutra → Desconfiada."]
    # Morto antes do turno não conta de novo.
    assert society.on_kills(sim, state.snapshot(sim)) == []


def test_faction_trigger_effect_and_condition():
    sim = state.empty()
    sim["turn"] = 1
    society.define_faction(sim, {"id": "guarda", "name": "Guarda"})
    quests.add_trigger(sim, {
        "when": [{"fact": "turn", "value": 1}],
        "apply": [{"type": "faction", "faction_id": "guarda", "delta": 30}],
    })
    quests.add_trigger(sim, {
        "when": [{"fact": "faction", "faction_id": "guarda", "op": "gte", "value": 20}],
        "apply": [{"type": "story", "text": "Um guarda acena para você."}],
    })
    lines, notes = triggers.advance_world(None, "", sim)
    assert "Guarda: Neutra → Amistosa." in notes
    assert lines == ["Um guarda acena para você."]
    assert "Amistosa" in society.factions_block(sim)


def test_relationship_stage_names_and_world_override():
    stages = society.relationship_stages(None)
    assert society.stage_name(stages, 0) == "Inimigo"
    assert society.stage_name(stages, 62) == "Amigo"
    assert society.stage_name(stages, 100) == "Íntimo"
    sim = state.empty()
    sim["world"] = {"relationship_stages": [{"name": "Estranho", "min": 0}, {"name": "Irmão", "min": 80}]}
    assert society.stage_name(society.relationship_stages(sim), 85) == "Irmão"


def test_stage_condition_reads_the_card_bonds():
    sim = state.empty()
    card = {"id": "c1", "title": "Mira", "type": "character",
            "sheet": json.dumps({"bonds": {"relationship": 78}})}
    quests.add_trigger(sim, {
        "when": [{"fact": "stage", "card_id": "Mira", "value": "Amigo"}],
        "apply": [{"type": "flag", "name": "mira_amiga"}],
    })
    facts = triggers.build_facts(sim, cards=[card])
    assert triggers.evaluate(sim, facts)
    assert sim["flags"] == {"mira_amiga": True}


def test_moment_line_names_the_bond_stage():
    card = {"type": "character", "title": "Elara", "triggers": ["Elara"],
            "sheet": json.dumps({"bonds": {"relationship": 92}})}
    assert "bond Íntimo" in npc_bonds.format_moment([card], "Elara está na pista.")


def test_known_skill_gains_xp_levels_and_pays_character_xp():
    sim, pack, key = _actor()
    actor = sim["actors"][key]
    actor["proficient"] = ["Furtividade"]
    notes, char_xp = society.train(sim, actor, "Furtividade", "critical_success", Script([]))
    assert notes == ["Furtividade subiu para o nível 1."]
    assert char_xp == 5
    assert actor["skill_levels"]["furtividade"] == {"name": "Furtividade", "level": 1, "xp": 50}
    assert society.check_bonus(sim, actor, "furtividade", "d20") == 1
    assert society.check_bonus(sim, actor, "furtividade", "d100") == 5


def test_unknown_skill_is_learned_only_by_chance():
    sim, pack, key = _actor()
    actor = sim["actors"][key]
    assert society.train(sim, actor, "Alquimia", "success", Coin([], 0.5)) == ([], 0)
    assert "alquimia" not in actor.get("skill_levels", {})
    notes, _ = society.train(sim, actor, "Alquimia", "success", Coin([], 0.05))
    assert notes == ["Aprendeu a perícia Alquimia."]
    assert actor["skill_levels"]["alquimia"]["xp"] == 60


def test_skill_level_adds_to_the_d20_check():
    sim, pack, key = _actor()
    actor = sim["actors"][key]
    actor["skill_levels"] = {"furtividade": {"name": "Furtividade", "level": 3, "xp": 0}}
    out = rules.resolve(sim, pack, _intent(
        kind="skill", ability="dex", skill="Furtividade", difficulty="medium",
    ), key, [], 0, Script([10]))
    # 10 + DES (+2) + nível 3 = 15 vs CD 15
    assert "= 15 vs CD 15" in out.steps[0]["text"]


def test_faction_routes(client):
    adv = make_adventure(title="Cidade", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    res = client.post(f"{base}/factions", json={"name": "Guilda", "members": ["Ivo"]})
    assert res.status_code == 200, res.text
    assert res.json()["factions"][0]["stage"] == "Neutra"
    res = client.post(f"{base}/factions/guilda/rep", json={"delta": 25})
    assert res.json()["factions"][0]["stage"] == "Amistosa"
    assert client.post(f"{base}/factions/x/rep", json={"delta": 5}).status_code == 404
    with db.session() as conn:
        stored = db.get_adventure(conn, adv["id"])["sim_state"]
    assert stored["factions"]["guilda"]["rep"] == 25
