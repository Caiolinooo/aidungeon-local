"""Onda 3 do mundo vivo, por peça: morte do jogador, efeitos do corpo, gatilhos e seções do mundo."""

from __future__ import annotations

from app.sim import effects, ending, engine, intent, life, nature, state, triggers, world

from conftest import make_adventure


def _actor(**extra) -> dict:
    actor = {"name": "Aldric", "hp": 0, "hp_max": 10, "down": True,
             "needs": {key: 80 for key in life.NEEDS}, "deprivation": {"fome": 0, "sede": 0, "energia": 0}}
    actor.update(extra)
    return actor


def test_death_is_permanent_unless_the_world_says_false():
    sim = state.empty()
    assert ending.death_rules(sim)["permadeath"] is True
    sim["world"] = {"death": {"permadeath": False}}
    assert ending.death_rules(sim)["permadeath"] is False
    sim["world"]["game_modes"] = [{"id": "duro", "name": "Duro", "permadeath": True}]
    sim["world"]["default_mode"] = "duro"
    # O modo de jogo endurece mesmo com o mundo em false.
    assert world.mode(sim).get("permadeath") is True
    assert ending.death_rules(sim)["permadeath"] is True


def test_mortal_fall_ends_the_adventure():
    sim = state.empty()
    actor = _actor()
    verdict = ending.resolve_player_death(sim, actor, None, "queda")
    assert verdict["result"] == "dies" and verdict["permadeath"] is True
    assert actor["dead"] is True and sim["ended"]["result"] == "lose"
    assert ending.PERMADEATH_LINE in sim["story_queue"]
    assert verdict["notes"] == ["Fim de jogo: Derrota."]


def test_world_return_keeps_the_fall_and_refills_thirst():
    sim = state.empty()
    sim["world"] = {"death": {"permadeath": False, "instructions": "Acorda no templo."}}
    actor = _actor(needs={key: 0 for key in life.NEEDS}, deprivation={"fome": 10, "sede": 72, "energia": 0})
    verdict = ending.resolve_player_death(sim, actor, None, "sede")
    assert verdict["result"] == "dies" and not sim.get("ended")
    assert sim["story_queue"] == ["[Queda] Acorda no templo."]
    assert actor["needs"]["sede"] == 50 and actor["deprivation"]["sede"] == 0


def test_immortal_ring_survives_and_tells_the_narrator():
    sim = state.empty()
    actor = _actor(inventory=[{"name": "Anel de imortalidade", "qty": 1}])
    nat = nature.from_keywords({}, items=actor["inventory"])
    notes = ending.on_down(sim, actor, was_down=False, nature=nat)
    assert notes == [] and not sim.get("ended")
    assert actor["hp"] == 1 and actor["down"] is False
    assert "não pode morrer: Anel de imortalidade" in sim["story_queue"][0]


def test_phoenix_feather_is_spent_and_brings_one_hp():
    sim = state.empty()
    actor = _actor(inventory=[{"name": "Pena de fênix", "qty": 2}])
    nat = nature.from_keywords({}, items=actor["inventory"])
    verdicts: list = []
    ending.on_down(sim, actor, was_down=False, nature=nat, verdicts=verdicts)
    assert verdicts[0]["result"] == "revives" and verdicts[0]["consumed"] is True
    assert actor["inventory"] == [{"name": "Pena de fênix", "qty": 1}]
    assert actor["hp"] == 1 and not sim.get("ended")


def test_consume_takes_one_unit_by_folded_name():
    assert ending.consume(["Pena de Fênix", "Pão"], "pena de fenix") == ["Pão"]
    assert ending.consume(["Pão"], "Pena de fênix") is None


def test_effects_for_verdicts_and_body():
    rows = effects.from_verdicts([
        {"result": "survives", "reason": "Vampiro"},
        {"result": "revives", "used": "Pena de fênix"},
        {"result": "dies", "permadeath": True, "cause": "sede"},
        {"result": "dies", "permadeath": False, "cause": "queda"},
    ])
    assert [(row["kind"], row["tone"], row["label"], row.get("detail")) for row in rows] == [
        ("immortal", "info", "Não pode morrer", "Vampiro"),
        ("revive", "info", "Voltou à vida", "Pena de fênix"),
        ("death", "bad", "Morreu", "sede"),
    ]
    assert {"need", "revive", "immortal", "death"} <= set(effects.KINDS)
    old = {"needs": {**{key: 80 for key in life.NEEDS}, "sede": 30}, "deprivation": {"sede": 0}}
    new = {"needs": {**{key: 80 for key in life.NEEDS}, "sede": 0}, "deprivation": {"sede": 30}, "dead": False}
    labels = [row["label"] for row in effects.body(old, new, state.empty())]
    assert "Desidratando" in labels and "Desidratação" in labels
    # Piorar dentro do mesmo estágio não repete o aviso.
    assert effects.body(new, {**new, "deprivation": {"sede": 31}}, state.empty()) == []


def test_turn_effects_show_the_body_and_dedupe_the_death():
    before = state.empty()
    before["actors"]["_solo"] = {"name": "A", "needs": {key: 80 for key in life.NEEDS}}
    after = state.empty()
    after["actors"]["_solo"] = {"name": "A", "needs": {**{key: 80 for key in life.NEEDS}, "fome": 5},
                                "dead": True}
    rows = effects.compute(before, after, "_solo")
    assert ("need", "Morrendo de fome") in [(row["kind"], row["label"]) for row in rows]
    merged = effects.merge(rows, effects.from_verdicts([{"result": "dies", "permadeath": True, "cause": "x"}]))
    assert [row["kind"] for row in merged].count("death") == 1


def test_relation_trigger_reads_the_sheets_of_both_sides():
    facts = {"cards": {
        "bia": {"id": "bia", "title": "Bia", "relations": {"caio": {"affinity": 80}}, "bonds": {}},
        "caio": {"id": "caio", "title": "Caio", "relations": {"bia": {"affinity": 60}}, "bonds": {}},
    }, "life_relations": {"bia|caio": -90}}
    assert triggers._relation_value(facts, {"a": "bia", "b": "caio"}) == 40
    # Só um lado tem relação: vale ele.
    facts["cards"]["caio"]["relations"] = {}
    assert triggers._relation_value(facts, {"a": "Bia", "b": "Caio"}) == 60
    # Sem relação nas fichas, o valor antigo de life.relations.
    facts["cards"]["bia"]["relations"] = {}
    assert triggers._relation_value(facts, {"a": "bia", "b": "caio"}) == -90


def test_world_accepts_living_world_sections():
    config = {"climate": " Arido ", "scarcity": "escassez",
              "survival": {"thirst_death_days": 4}, "life": {"enabled": True, "offscreen_deaths": False}}
    clean, errors, warnings = world.validate(config)
    assert errors == [] and warnings == []
    sim = state.empty()
    world.install(sim, config)
    assert world.section(sim, "climate") == "arido"
    assert world.section(sim, "survival") == {"thirst_death_days": 4}
    assert world.section(sim, "life")["offscreen_deaths"] is False
    assert world.section(sim, "scarcity") == "escassez"
    _clean, errors, _warnings = world.validate({"climate": "lava", "scarcity": "muita"})
    assert len(errors) == 2


def test_intent_knows_drinking_and_feeding():
    assert intent.normalize({"activity": "drink"})["activity"] == "drink"
    assert intent.normalize({"activity": "feed"})["activity"] == "feed"


def test_old_life_mode_no_longer_turns_on_the_engine(tmp_db):
    adv = make_adventure(title="Sem regras")
    sim = state.empty()
    life.enable(sim)
    adv["sim_state"] = sim

    def no_call(*_args, **_kwargs):
        raise AssertionError("sem pack, nada de chamada de intenção")

    got = engine.run_turn(adv["id"], adv, {"id": 1, "type": "do", "text": "> You bebo água"}, [], "",
                          {}, {"sim": {"enabled": True}}, no_call)
    assert got is None


# --- revisão ------------------------------------------------------------------

def test_refusal_points_to_the_journal():
    sim = state.empty()
    ending.finish(sim, "lose", "x")
    sim["ended"]["narrated"] = True
    assert ending.refusal(sim).endswith("O dono pode reabri-la no Diário.")


def test_on_down_passes_the_cause_to_the_nature():
    sim = state.empty()
    vampire = nature.from_keywords({"race": "vampiro"})
    actor = _actor()
    verdicts: list = []
    ending.on_down(sim, actor, was_down=False, nature=vampire, verdicts=verdicts, cause="queda: fogo Dragão")
    # Fogo é fraqueza do vampiro: morre mesmo sendo imortal.
    assert verdicts[0]["result"] == "dies" and verdicts[0]["cause"] == "queda: fogo Dragão"
    sim = state.empty()
    actor = _actor()
    ending.on_down(sim, actor, was_down=False, nature=vampire, verdicts=verdicts)
    assert verdicts[-1]["result"] == "survives" and verdicts[-1]["cause"] == "queda"


def test_undo_never_moves_the_clock_back_because_of_a_later_change():
    before = {"life": {"day": 1, "minute": 1430}}
    after = {"life": {"day": 2, "minute": 20}}
    current = {"life": {"day": 2, "minute": 25}}
    got = engine.undo_state(before, after, current)
    assert (got["life"]["day"], got["life"]["minute"]) == (2, 25)
    # Nada andou depois do turno: o relógio volta ao de antes.
    got = engine.undo_state(before, after, {"life": {"day": 2, "minute": 20}})
    assert (got["life"]["day"], got["life"]["minute"]) == (1, 1430)


def test_lean_snapshot_drops_the_heavy_life_keys():
    sim = state.empty()
    sim["world"] = {"x": 1}
    sim["life"] = {"day": 1, "minute": 5, "npcs": {"a": {}}, "events": [{"id": "e"}], "known": [{"id": "e"}],
                   "weather": {"kind": "chuva"}}
    lean = engine._lean(sim)
    assert "world" not in lean and set(lean["life"]) == {"day", "minute", "weather"}
    assert "npcs" in sim["life"]  # não muta o original
