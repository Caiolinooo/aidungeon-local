"""Escala de desfechos: faixas por d20/d100, troca de texto pelo mundo, bloco do narrador."""

from __future__ import annotations

import json

from app import action_check, db
from app.sim import outcomes, packs, rules, state

from test_sim_flow import _armed, _events, _Narrator, ATTACK
from test_sim_rules import Script, _actor, _intent


def test_tiers_are_ordered_and_success_starts_at_mixed():
    assert outcomes.TIERS[0] == "impossible"
    assert outcomes.TIERS[-1] == "critical_success"
    assert not outcomes.is_success("failure")
    assert outcomes.is_success("mixed")
    assert outcomes.rank("great_success") > outcomes.rank("success")


def test_d20_skill_margins():
    assert outcomes.d20_skill(20, 0) == "critical_success"
    # O natural não atravessa a CD: 20 que não alcança falha, 1 que alcança passa.
    assert outcomes.d20_skill(20, -5) == "failure"
    assert outcomes.d20_skill(1, 5) == "success"
    assert outcomes.d20_skill(1, -2) == "failure"
    assert outcomes.d20_skill(1, -5) == "critical_failure"
    assert outcomes.d20_skill(12, 10) == "great_success"
    assert outcomes.d20_skill(12, 5) == "success"
    assert outcomes.d20_skill(12, 0) == "basic_success"
    assert outcomes.d20_skill(12, -2) == "mixed"
    assert outcomes.d20_skill(12, -5) == "failure"
    assert outcomes.d20_skill(2, -10) == "critical_failure"


def test_d100_skill_and_attack_labels():
    assert outcomes.d100_skill("EXTREMO", 5, 40) == "great_success"
    assert outcomes.d100_skill("FALHA", 45, 40) == "mixed"
    assert outcomes.d100_skill("FALHA", 70, 40) == "failure"
    assert outcomes.d100_skill("DESASTRE", 100, 40) == "critical_failure"
    assert outcomes.d100_attack("SUCESSO") == "basic_success"
    assert outcomes.d100_attack("FALHA") == "failure"


def test_d20_attack_never_mixed():
    assert outcomes.d20_attack(1, False, 0) == "critical_failure"
    assert outcomes.d20_attack(20, True, 0) == "critical_success"
    assert outcomes.d20_attack(9, False, -1) == "failure"
    assert outcomes.d20_attack(15, True, 6) == "success"


def test_rules_resolve_sets_the_tier():
    sim, pack, key = _actor()
    out = rules.resolve(sim, pack, _intent(
        kind="skill", ability="dex", skill="Furtividade", difficulty="medium",
    ), key, [], 0, Script([13]))
    # 13 + DES 14 (+2) = 15 vs CD 15: margem 0
    assert out.outcome == "basic_success"
    assert out.outcome_kind == "skill"
    assert out.steps[0]["text"].endswith("— SUCESSO BÁSICO")


def test_world_can_rename_a_tier_and_change_its_prompt():
    sim = state.empty()
    sim["world"] = {"success_levels": {"mixed": {"name": "Sucesso amargo", "prompt": "Dói."}}}
    row = outcomes.ladder(sim)["mixed"]
    assert row == {"name": "Sucesso amargo", "prompt": "Dói."}
    assert outcomes.ladder(sim)["failure"]["name"] == "Falha"
    assert outcomes.resolve_name(sim, "sucesso AMARGO") == "mixed"
    assert outcomes.resolve_name(sim, "great success") == "great_success"
    assert outcomes.narrator_line(sim, "mixed") == "Desfecho: Sucesso amargo. Dói."


def test_record_writes_last_outcome():
    sim = state.empty()
    sim["turn"] = 4
    got = outcomes.record(sim, "critical_failure", "attack")
    assert sim["last_outcome"] == got == {
        "tier": "critical_failure", "name": "Falha crítica",
        "success": False, "kind": "attack", "turn": 4,
    }


def test_build_block_carries_extra_lines():
    block = rules.build_block([], [], None, None, ["Desfecho: Falha. Mostre."])
    assert "Desfecho: Falha. Mostre." in block
    assert rules.build_block([], [], None, None, []) == ""


def test_impossible_line_only_when_not_possible():
    no = action_check.Verdict(possible=False, blockers=["parede"], risks=[], notes="")
    yes = action_check.Verdict(possible=True, blockers=[], risks=[], notes="")
    assert "Impossível" in action_check.verdict_block(no, outcomes.narrator_line(None, "impossible"))
    assert "Impossível" not in action_check.verdict_block(yes, outcomes.narrator_line(None, "impossible"))


def test_turn_records_outcome_and_sends_tier_to_narrator(tmp_db, monkeypatch):
    adv = _armed(monkeypatch)
    narrator = _Narrator(ATTACK)
    events = _events(adv["id"], narrator, "Ataco o goblin com minha espada")
    resolution = next(event["data"] for event in events if event["event"] == "rules_roll")
    assert resolution["outcome"]["tier"] in ("basic_success", "success")
    with db.session() as conn:
        stored = db.get_adventure(conn, adv["id"])["sim_state"]
    assert stored["turn"] == 1
    assert stored["last_outcome"]["tier"] == resolution["outcome"]["tier"]
    stream = next(call for call in narrator.calls if call.get("stream"))
    blob = json.dumps(stream["messages"], ensure_ascii=False)
    assert "Desfecho: " + resolution["outcome"]["name"] in blob
