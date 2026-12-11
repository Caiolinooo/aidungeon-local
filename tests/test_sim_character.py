"""Personagem: nível único, equipamento, recursos, traços, poderes, grupo, viagem e fim."""

from __future__ import annotations

import json

import pytest

from app import context_builder, db, world_map
from app.sim import (
    ending, gear, packs, party, progress, quests, rules, state, traits, travel, triggers, world,
)

from conftest import TEST_AUTH_USER, make_adventure
from test_sim_rules import Script, _actor, _intent


def _hero(sim):
    return sim["actors"]["hero"]


# --- F6 nível ---------------------------------------------------------------

def test_d20_level_follows_pack_curve_and_grants_points():
    sim, pack, _key = _actor()
    actor = _hero(sim)
    hp_max = actor["hp_max"]
    notes = progress.gain(sim, actor, pack, 2700)
    assert actor["level"] == 4
    assert actor["hp_max"] > hp_max
    assert actor["points"] == {"attribute": 2, "trait": 1}
    assert "Aldric chegou ao nível 4!" in notes
    assert progress.view(sim, actor, pack)["next_xp"] == 6500


def test_world_curve_titles_and_attribute_spend():
    sim, pack, _key = _actor()
    sim["world"] = {"level_progression": {
        "first_level_xp": 100, "extra_xp_per_level": 0, "attribute_every": 1,
        "titles": [{"level": 2, "title": "Escudeiro"}],
    }}
    actor = _hero(sim)
    notes = progress.gain(sim, actor, pack, 100)
    assert actor["level"] == 2 and actor["title"] == "Escudeiro"
    assert "Novo título: Escudeiro." in notes
    before_ac = actor["ac"]
    progress.spend_attribute(sim, actor, pack, "dex")
    progress.spend_attribute(sim, actor, pack, "dex")
    assert actor["abilities"]["dex"] == 16 and actor["ac"] == before_ac + 1
    with pytest.raises(quests.QuestError):
        progress.spend_attribute(sim, actor, pack, "dex")


def test_kill_xp_goes_through_unified_level():
    sim, pack, key = _actor()
    actor = _hero(sim)
    actor["xp"] = 290
    out = rules.resolve(sim, pack, _intent(
        kind="attack", target="Goblin", toughness="weak", weapon="espada",
    ), key, [], 0, Script([15, 8, 3]))
    assert actor["level"] == 2
    assert any(step["text"] == "Nível 2!" for step in out.steps)
    assert "Aldric chegou ao nível 2!" in out.notes


def test_completed_quest_pays_xp_once():
    sim, pack, _key = _actor()
    quest = quests.create(sim, {"title": "Achar o sino", "status": "accepted", "xp": 40})
    before = state.snapshot(sim)
    quests.transition(sim, quest["id"], {"status": "completed"})
    notes = progress.on_quests(sim, before, pack)
    assert _hero(sim)["xp"] == 40 and "Missão concluída: Achar o sino (+40 XP)." in notes
    assert progress.on_quests(sim, state.snapshot(sim), pack) == []


def test_narrator_reads_actor_level_instead_of_sheet(tmp_db):
    adv = make_adventure(owner=TEST_AUTH_USER)
    sim, _pack, _key = _actor()
    sim["actors"] = {TEST_AUTH_USER: {**_hero(sim), "level": 3, "xp": 950}}
    with db.session() as conn:
        db.insert_card(conn, adv["id"], type="character", title="Aldric",
                       player_username=TEST_AUTH_USER,
                       sheet=json.dumps({"progression": {"level": 9, "xp": 900}}))
        db.set_sim_state(conn, adv["id"], sim)
        text = context_builder.player_body_block(conn, db.get_adventure(conn, adv["id"]))
    assert "Level 3 (XP 950)" in text and "Level 9" not in text


# --- F7 equipamento e recursos ---------------------------------------------

def test_armor_and_weapon_bonuses_reach_the_rolls():
    sim, pack, key = _actor()
    actor = _hero(sim)
    rules._add_item(actor, "cota de malha", 1)
    rules._add_item(actor, "machado", 1)
    gear.equip(sim, actor, pack, "cota de malha")
    gear.equip(sim, actor, pack, "machado")
    assert gear.armor_class(actor) == actor["ac"] + 3
    # Sem arma citada, ataca com a equipada; o revide mira a CA com armadura.
    out = rules.resolve(sim, pack, _intent(kind="attack", target="Orc", hostile=True),
                        key, [], 0, Script([10, 4, 5]))
    assert out.steps[0]["text"].startswith("Ataque (machado)")
    counter = next(step["text"] for step in out.steps if step["text"].startswith("Ataque de Orc"))
    assert f"vs CA {actor['ac'] + 3}" in counter


def test_equipping_a_full_slot_returns_the_old_item():
    sim, pack, _key = _actor()
    actor = _hero(sim)
    rules._add_item(actor, "armadura de couro", 1)
    rules._add_item(actor, "armadura de placas", 1)
    gear.equip(sim, actor, pack, "armadura de couro")
    note = gear.equip(sim, actor, pack, "armadura de placas")
    assert "armadura de couro volta para a mochila." in note
    assert [row["name"] for row in gear.equipped(actor)] == ["armadura de placas"]
    with pytest.raises(quests.QuestError):
        gear.equip(sim, actor, pack, "pocao de cura")


def test_world_resource_recharges_rests_and_grows_with_level():
    sim, pack, _key = _actor()
    sim["world"] = {"resources": [{"name": "Mana", "max": 10, "initial": 4, "recharge": 1, "gain_per_level": 2}]}
    actor = _hero(sim)
    gear.refresh(sim, actor, pack)
    assert actor["resources"]["Mana"] == 4
    gear.tick(sim, actor)
    assert actor["resources"]["Mana"] == 5
    assert gear.rest(sim, actor, 400) == ["Mana 5→10"]
    progress.gain(sim, actor, pack, 300)
    assert gear.public_resources(sim, actor)[0] == {
        "name": "Mana", "value": 12, "max": 12, "color": "", "usage": "", "recharge": 1}


# --- F8 traços e poderes ----------------------------------------------------

def test_pack_class_is_free_once_then_costs_a_pick():
    sim, pack, _key = _actor()
    actor = _hero(sim)
    traits.choose(sim, actor, pack, "Ladino")
    assert any(row["name"] == "adaga" for row in actor["inventory"])
    assert gear.skill_bonus(actor, "furtividade") == 2
    with pytest.raises(quests.QuestError):
        traits.choose(sim, actor, pack, "Mago")
    actor["points"] = {"attribute": 0, "trait": 1}
    traits.choose(sim, actor, pack, "Mago")
    assert actor["points"]["trait"] == 0


def test_power_adds_bonus_then_cools_down():
    sim, pack, key = _actor()
    actor = _hero(sim)
    traits.choose(sim, actor, pack, "Guerreiro")
    sim["turn"] = 1
    out = rules.resolve(sim, pack, _intent(
        kind="attack", target="Orc", weapon="espada", power="Golpe Poderoso",
    ), key, [], 0, Script([10, 4, 3, 1]))
    assert out.steps[0]["text"] == "Poder: Golpe Poderoso (+2)."
    # FOR 16 (+3) + prof 2 + classe 1 + poder 2 = +8
    assert "d20 10 +8 = 18" in out.steps[1]["text"]
    sim["turn"] = 2
    out = rules.resolve(sim, pack, _intent(
        kind="attack", target="Orc", weapon="espada", power="Golpe Poderoso",
    ), key, [], 0, Script([10, 4, 1]))
    assert "ainda recarrega" in out.steps[0]["text"]


def test_power_cost_needs_the_resource():
    sim, pack, key = _actor()
    sim["world"] = {
        "resources": [{"name": "Mana", "max": 5, "initial": 2}],
        "traits": [{"name": "Bruxa", "category": "classe", "powers": ["Raio"]}],
        "powers": [{"name": "Raio", "bonus": 3, "kinds": ["skill"], "cost": {"resource": "Mana", "amount": 3}}],
    }
    actor = _hero(sim)
    traits.choose(sim, actor, pack, "Bruxa")
    out = rules.resolve(sim, pack, _intent(kind="skill", skill="Arcanismo", ability="int", power="raio"),
                        key, [], 0, Script([10]))
    assert out.steps[0]["text"] == "Raio: falta Mana, sem efeito."


# --- F9 grupo ---------------------------------------------------------------

def test_companion_attacks_and_can_be_targeted():
    sim, pack, key = _actor()
    party.join(sim, pack, card_id="c1", name="Bram")
    # Jogador erra (2); Bram acerta (15) e fere (3); o Orc mira Bram (random 0) e acerta (18, 4).
    out = rules.resolve(sim, pack, _intent(kind="attack", target="Orc", hostile=True, weapon="espada"),
                        key, [], 0, Script([2, 15, 3, 18, 4]))
    texts = [step["text"] for step in out.steps]
    assert any(text.startswith("Bram ataca Orc") for text in texts)
    assert any(text.startswith("Ataque de Orc em Bram") for text in texts)
    assert "Grupo do jogador: Bram" in party.narrator_line(sim)


# --- F10 viagem -------------------------------------------------------------

def test_travel_shows_distance_pays_discovery_and_queues_encounter(tmp_db):
    sim, _pack, _key = _actor()
    sim["world"] = {
        "location_settings": {"encounter_chance": 1.0},
        "encounters": [{"name": "Contrabandistas", "hostile": True, "toughness": "weak",
                        "description": "Caixas molhadas."}],
    }
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Porto")
        a = db.insert_card(conn, adv["id"], type="location", title="Cais",
                           sheet=json.dumps({"coordinates": {"x": 0, "y": 0}}))
        b = db.insert_card(conn, adv["id"], type="location", title="Farol",
                           sheet=json.dumps({"coordinates": {"x": 3, "y": 4}}))
        world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
        world_map.set_current_location(conn, adv["id"], a["id"])
        db.set_sim_state(conn, adv["id"], sim)
        result = world_map.travel(conn, adv["id"], b["id"])
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert result["trip"]["distance_km"] == 5.0 and result["trip"]["minutes"] == 60
    assert result["trip"]["encounter"] == {"name": "Contrabandistas", "hostile": True}
    assert saved["actors"]["hero"]["xp"] == progress.DEFAULTS["discovery_xp"]
    assert "contrabandistas" in saved["foes"]
    assert any("Contrabandistas" in line for line in saved["story_queue"])


def test_travel_without_any_engine_writes_nothing(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Sem motor")
        a = db.insert_card(conn, adv["id"], type="location", title="A")
        b = db.insert_card(conn, adv["id"], type="location", title="B")
        world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
        world_map.set_current_location(conn, adv["id"], a["id"])
        result = world_map.travel(conn, adv["id"], b["id"])
        assert not (db.get_adventure(conn, adv["id"]).get("sim_state") or {}).get("visited")
    assert result["trip"]["encounter"] is None


# --- F11 fim de jogo e gatilhos ---------------------------------------------

def test_permadeath_ends_the_game_and_refuses_turns():
    sim, pack, _key = _actor()
    sim["world"] = {"death": {"permadeath": True}}
    actor = _hero(sim)
    actor["hp"], actor["down"] = 0, True
    notes = ending.on_down(sim, actor, was_down=False)
    assert notes == ["Fim de jogo: Derrota."]
    # Um turno ainda passa para o narrador fechar a história; depois, recusa.
    assert ending.refusal(sim) == ""
    sim["ended"]["narrated"] = True
    assert "A aventura terminou (Derrota)" in ending.refusal(sim)
    assert ending.reopen(sim) == "Aventura reaberta." and not ending.refusal(sim)


def test_knockout_without_permadeath_queues_instructions():
    sim, _pack, _key = _actor()
    # A morte é permanente por padrão; só o mundo que diz false tem a volta própria.
    sim["world"] = {"death": {"permadeath": False}}
    actor = _hero(sim)
    actor["down"] = True
    assert ending.on_down(sim, actor, was_down=False) == []
    assert sim["story_queue"][0].startswith("[Queda]")
    assert not ending.ended(sim)


def test_knockout_in_a_world_that_says_nothing_is_permanent_death():
    sim, _pack, _key = _actor()
    actor = _hero(sim)
    actor["down"] = True
    assert ending.on_down(sim, actor, was_down=False) == ["Fim de jogo: Derrota."]
    assert ending.ended(sim)["result"] == "lose"


def test_trigger_effects_reach_the_actor_and_end_the_game():
    sim, _pack, _key = _actor()
    quests.add_trigger(sim, {
        "id": "nivel", "when": [{"fact": "level", "value": 1}],
        "apply": [
            {"type": "xp", "amount": 10},
            {"type": "item", "name": "Chave de bronze"},
            {"type": "resource", "name": "gold", "delta": 5},
            {"type": "party_add", "name": "Bram"},
            {"type": "end_game", "result": "win", "text": "O sino calou."},
        ],
    })
    hits = triggers.evaluate(sim, triggers.build_facts(sim, user="hero"))
    actor = _hero(sim)
    assert hits and actor["xp"] == 10
    assert any(row["name"] == "Chave de bronze" for row in actor["inventory"])
    assert actor["resources"]["gold"] == 20
    assert party.find(sim, "Bram")
    assert ending.ended(sim)["result"] == "win"
    facts = triggers.build_facts(sim, user="hero")
    assert triggers._clause_ok({"fact": "party", "name": "Bram", "value": True}, facts, sim)
    assert triggers._clause_ok({"fact": "ended", "value": "win"}, facts, sim)


def test_failed_effect_rolls_back_actor_in_place():
    sim, _pack, _key = _actor()
    actor = _hero(sim)
    with pytest.raises(quests.QuestError):
        triggers.apply_effects(sim, [
            {"type": "xp", "amount": 50},
            {"type": "resource", "name": "Inexistente", "delta": 1},
        ], "hero")
    assert actor["xp"] == 0 and sim["actors"]["hero"] is actor


def test_world_validation_covers_new_sections():
    _clean, errors, _warnings = world.validate({
        "resources": [{"name": "gold"}],
        "powers": [{"name": "Raio", "damage": "abc"}],
        "death": {"permadeath": "sim"},
        "end_game": {"empate": {}},
    })
    assert any(e.startswith("resources[0]") for e in errors)
    assert any(e.startswith("powers[0]") for e in errors)
    assert "death.permadeath: true ou false" in errors
    assert "end_game.empate: use win, lose ou end" in errors


# --- rotas ------------------------------------------------------------------

def test_character_routes(client):
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    view = client.post(f"{base}/actor/traits", json={"name": "Guerreiro"}).json()
    assert view["traits"]["chosen"] == ["Guerreiro"]
    assert [row["name"] for row in view["traits"]["powers"]] == ["Golpe Poderoso"]
    view = client.post(f"{base}/actor/equip", json={"name": "cota de malha"}).json()
    assert view["armor_class"] == view["actor"]["ac"] + 3
    assert any(row["equipped"] == "armadura" for row in view["items"])
    assert client.post(f"{base}/actor/attribute", json={"name": "str"}).status_code == 409
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], type="character", title="Bram")
    view = client.post(f"{base}/party", json={"card_id": card["id"]}).json()
    assert view["party"][0]["name"] == "Bram"
    view = client.post(f"{base}/ending", json={"result": "win"}).json()
    assert view["ended"]["result"] == "win"
    refused = client.post(f"{base}/action", json={"kind": "rest", "minutes": 60})
    assert refused.status_code == 409
    view = client.post(f"{base}/ending", json={"reopen": True}).json()
    assert view["ended"] is None


def test_cooldown_blocks_exactly_the_next_n_turns():
    sim, pack, key = _actor()
    sim["world"] = {
        "traits": [{"name": "Rápido", "category": "classe", "powers": ["Esquiva"]}],
        "powers": [{"name": "Esquiva", "bonus": 1, "cooldown": 1, "kinds": ["skill"]}],
    }
    actor = _hero(sim)
    traits.choose(sim, actor, pack, "Rápido")
    power = traits.power_catalog(sim, pack)["esquiva"]
    for turn, blocked in ((1, False), (2, True), (3, False)):
        sim["turn"] = turn
        out = rules.resolve(sim, pack, _intent(kind="skill", skill="Acrobacia", ability="dex", power="Esquiva"),
                            key, [], 0, Script([10]))
        assert ("ainda recarrega" in out.steps[0]["text"]) is blocked
    assert traits.ready_in(sim, actor, power) == 1


def test_d100_power_bonus_is_five_points_per_point():
    sim, pack, key = _actor("d100")
    sim["world"] = {
        "traits": [{"name": "Atento", "category": "classe", "powers": ["Foco"]}],
        "powers": [{"name": "Foco", "bonus": 2, "kinds": ["skill"]}],
    }
    actor = _hero(sim)
    traits.choose(sim, actor, pack, "Atento")
    plain = rules.resolve(sim, pack, _intent(kind="skill", skill="Escutar"), key, [], 0, Script([50]))
    sim["turn"] = 5
    boosted = rules.resolve(sim, pack, _intent(kind="skill", skill="Escutar", power="Foco"), key, [], 0, Script([50]))
    target = lambda out: int(out.steps[-1]["text"].split(" vs ")[1].split(" ")[0])
    assert target(boosted) == target(plain) + 10


def test_travel_has_no_encounter_unless_the_world_asks(tmp_db):
    sim, _pack, _key = _actor()
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Calmo")
        a = db.insert_card(conn, adv["id"], type="location", title="A")
        b = db.insert_card(conn, adv["id"], type="location", title="B")
        world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
        world_map.set_current_location(conn, adv["id"], a["id"])
        db.set_sim_state(conn, adv["id"], sim)
        rng_before = dict(sim.get("rng") or {})
        result = world_map.travel(conn, adv["id"], b["id"])
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert result["trip"]["encounter"] is None
    assert (saved.get("rng") or {}) == rng_before
    assert saved["actors"]["hero"]["xp"] == progress.DEFAULTS["discovery_xp"]


def test_old_sheet_level_is_inherited_once():
    sim, pack, _key = _actor()
    actor = _hero(sim)
    progress.seed_from_sheet(sim, actor, pack, {"progression": {"level": 3, "xp": 250}})
    assert actor["level"] == 3 and actor["xp"] == 900
    progress.seed_from_sheet(sim, actor, pack, {"progression": {"level": 9}})
    assert actor["level"] == 3


def test_malformed_world_sections_are_422_not_500(client):
    bad = {"powers": [{"name": "X", "kinds": 5}], "traits": [{"name": "Y", "items": 3}]}
    res = client.post("/api/scenarios/world/validate", json={"config": bad})
    assert res.status_code == 200
    _clean, errors, _w = world.validate({"traits": [{"name": "Y", "attributes": 4}]})
    assert errors


def test_effect_without_a_matching_actor_does_nothing():
    sim, _pack, _key = _actor()
    sim["actors"]["other"] = dict(_hero(sim), xp=0)
    assert triggers.apply_effect(sim, {"type": "xp", "amount": 10}, "ghost") == ""
    assert _hero(sim)["xp"] == 0


def test_owner_ending_is_narrated_once_then_turns_are_refused(tmp_db, monkeypatch):
    from test_sim_flow import ATTACK, _armed, _events, _Narrator
    adv = _armed(monkeypatch)
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adv["id"]))
        ending.finish(sim, "win", "O sino calou.")
        db.set_sim_state(conn, adv["id"], sim)
    narrator = _Narrator(ATTACK)
    events = _events(adv["id"], narrator, "Olho o porto em silêncio")
    assert "refused" not in [event["event"] for event in events]
    stream = next(call for call in narrator.calls if call.get("stream"))
    assert "[Fim de jogo: Vitória]" in json.dumps(stream["messages"], ensure_ascii=False)
    with db.session() as conn:
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert saved["ended"]["narrated"] is True
    with db.session() as conn:
        seq_before = db.max_seq(conn, adv["id"])
    # Fim narrado: recusa com 409 antes do stream, sem gravar a ação do jogador.
    from app import game_engine
    from app.errors import GameError
    with pytest.raises(GameError) as refused:
        _events(adv["id"], _Narrator(ATTACK), "Ataco o goblin com minha espada")
    assert refused.value.code == "adventure_ended"
    assert refused.value.status == 409
    with pytest.raises(GameError) as refused_continue:
        game_engine.handle_continue(adv["id"], transport=_Narrator(ATTACK).transport())
    assert refused_continue.value.code == "adventure_ended"
    with db.session() as conn:
        assert db.max_seq(conn, adv["id"]) == seq_before
