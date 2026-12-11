"""Evolução, estados perto da morte, dificuldade nos dados, recompensas,
cadeia de missões, gatilhos novos, categorias de item e ajuste do combate."""

from __future__ import annotations

import pytest

from app import db, world_map
from app.sim import (
    combat, creatures, effects, gear, packs, party, progress, quests, rules, state, traits,
    triggers, vitality, world,
)

from conftest import TEST_AUTH_USER, make_adventure
from test_sim_rules import Script, _actor, _intent


def _hero(sim):
    return sim["actors"]["hero"]


TITLES = {"level_progression": {
    "first_level_xp": 100, "extra_xp_per_level": 0,
    "titles": [{"level": 1, "title": "Novato"}, {"level": 2, "title": "Escudeiro"},
               {"level": 4, "title": "Mestre"}],
}}


# --- 1. título escolhido ----------------------------------------------------

def test_player_title_is_kept_on_level_up_and_locked_titles_are_refused():
    sim, pack, _key = _actor()
    sim["world"] = dict(TITLES)
    actor = _hero(sim)
    progress.gain(sim, actor, pack, 100)
    assert actor["title"] == "Escudeiro"
    seen = progress.view(sim, actor, pack)
    assert seen["titles"] == ["Novato", "Escudeiro"] and seen["title_chosen"] is False
    assert progress.choose_title(sim, actor, "novato") == "Título: Novato."
    with pytest.raises(quests.QuestError) as locked:
        progress.choose_title(sim, actor, "Mestre")
    assert locked.value.code == "title_locked"
    notes = progress.gain(sim, actor, pack, 200)
    assert actor["level"] == 4
    # O título escolhido fica; o novo só é avisado.
    assert actor["title"] == "Novato"
    assert "Novo título disponível: Mestre." in notes
    assert progress.view(sim, actor, pack)["title_chosen"] is True
    progress.choose_title(sim, actor, "")
    assert actor["title"] == "Mestre" and "title_chosen" not in actor


def test_title_route_and_level_card_fields(client):
    adv = make_adventure(title="Títulos", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    with db.session() as conn:
        sim = db.get_adventure(conn, adv["id"])["sim_state"]
        sim["world"] = dict(TITLES)
        actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
        progress.gain(sim, actor, packs.load_pack("d20"), 100)
        db.set_sim_state(conn, adv["id"], sim)
    view = client.post(f"{base}/actor/title", json={"title": "Novato"})
    assert view.status_code == 200, view.text
    shown = view.json()["progress"]
    assert shown["title"] == "Novato" and shown["titles"] == ["Novato", "Escudeiro"]
    assert shown["attribute_cap"] == 20 and shown["attribute_step"] == 1
    locked = client.post(f"{base}/actor/title", json={"title": "Mestre"})
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "title_locked"


# --- 2. quase morto, morrendo, estabilizado ---------------------------------

def _fall(sim, pack, key):
    """Erro natural e contra-ataque que derruba (mesmos dados de test_sim_rules)."""
    sim["actors"][key]["hp"] = 4
    return rules.resolve(sim, pack, _intent(
        kind="attack", target="Goblin", toughness="weak", weapon="espada", hostile=True,
    ), key, [], 0, Script([1, 18, 4]))


def test_near_death_is_a_label_at_fifteen_percent_or_less():
    actor = {"name": "Aldric", "hp": 3, "hp_max": 20}
    assert vitality.public(actor) == {"state": "near_death", "state_label": "Quase morto", "dying_turns": 0}
    actor["hp"] = 4
    assert vitality.state_of(actor) == ""
    assert " Condição: quase morto" in vitality.narrator_condition({**actor, "hp": 2})


def test_fall_starts_a_countdown_and_running_out_makes_death_due():
    sim, pack, key = _actor()
    before = state.snapshot(sim)
    out = _fall(sim, pack, key)
    actor = sim["actors"][key]
    assert actor["down"] is True and actor["dying"]["turns"] == 3
    assert out.death_due is False and not vitality.death_due(actor, False, out)
    assert any(step["label"] == "dying" and "3 turno(s)" in step["text"] for step in out.steps)
    assert vitality.public(actor) == {"state": "dying", "state_label": "Morrendo", "dying_turns": 3}
    row = next(row for row in effects.compute(before, sim, key) if row["kind"] == "down")
    assert row["label"] == "Morrendo"
    # Dois turnos sem socorro: a contagem anda. No terceiro, a morte é devida.
    for left in (2, 1):
        out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Script([]))
        assert actor["dying"]["turns"] == left and out.death_due is False
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Script([]))
    assert out.death_due is True and "dying" not in actor
    assert vitality.death_due(actor, True, out)
    assert out.steps[-1]["text"] == "Ninguém socorreu a tempo."


def test_healing_stops_the_countdown_and_stands_at_35_percent():
    sim, pack, key = _actor()
    _fall(sim, pack, key)
    sim["foes"]["goblin"]["dead"] = True
    actor = sim["actors"][key]
    actor["inventory"] = [{"name": "poção de cura", "qty": 1}]
    before = state.snapshot(sim)
    # Poção 2d4+2 com 1 e 1 cura 4; estabilizar garante 35% do máximo.
    out = rules.resolve(sim, pack, _intent(kind="use_item", item="poção"), key, [], 0, Script([1, 1]))
    assert out.refusal is None
    assert "dying" not in actor and actor["down"] is False
    assert actor["hp"] == vitality.stable_hp(actor) == 5
    assert any(step["label"] == "stabilized" for step in out.steps)
    row = next(row for row in effects.compute(before, sim, key) if row["kind"] == "stabilized")
    assert row["label"] == "Estabilizado" and row["tone"] == "good"


def test_a_standing_companion_stabilises_on_the_next_turn():
    sim, pack, key = _actor()
    _fall(sim, pack, key)
    sim["foes"]["goblin"]["dead"] = True
    party.join(sim, pack, name="Bram")
    out = rules.resolve(sim, pack, _intent(kind="none"), key, [], 0, Script([]))
    actor = sim["actors"][key]
    assert actor["down"] is False and "dying" not in actor
    assert actor["hp"] == 5 and out.death_due is False
    assert any(step["text"].startswith("Bram estabiliza Aldric") for step in out.steps)


def test_another_player_stabilises_a_dying_one():
    sim, pack, key = _actor()
    rules.ensure_actor(sim, pack, "mira", "Mira", {"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 14, "cha": 10})
    _fall(sim, pack, key)
    sim["foes"]["goblin"]["dead"] = True
    assert vitality.allies(sim, "mira") == [
        {"name": "Aldric", "state": "dying", "state_label": "Morrendo", "dying_turns": 3}]
    missed = rules.resolve(sim, pack, _intent(kind="stabilize", target="Ninguém"), "mira", [], 0, Script([]))
    assert missed.refusal == "Ninguém com esse nome precisa de socorro."
    out = rules.resolve(sim, pack, _intent(kind="stabilize", target="aldric"), "mira", [], 0, Script([]))
    actor = sim["actors"][key]
    assert out.refusal is None and actor["down"] is False and actor["hp"] == 5
    assert any(step["text"].startswith("Mira estabiliza Aldric") for step in out.steps)
    assert vitality.allies(sim, "mira") == []


def test_world_can_turn_the_countdown_off():
    sim, pack, key = _actor()
    sim["world"] = {"death": {"dying_turns": 0}}
    out = _fall(sim, pack, key)
    assert out.death_due is True and "dying" not in sim["actors"][key]


def test_hud_and_view_expose_the_vital_state(client):
    adv = make_adventure(title="Vida", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    key = state.actor_key(TEST_AUTH_USER)
    with db.session() as conn:
        sim = db.get_adventure(conn, adv["id"])["sim_state"]
        actor = sim["actors"][key]
        actor["hp"], actor["down"], actor["dying"] = 0, True, {"turns": 2, "by": ""}
        db.set_sim_state(conn, adv["id"], sim)
    hud = client.get(f"{base}/hud").json()
    assert hud["actor"]["state"] == "dying"
    assert hud["actor"]["state_label"] == "Morrendo" and hud["actor"]["dying_turns"] == 2
    view = client.get(base).json()
    assert view["vital"] == {"state": "dying", "state_label": "Morrendo", "dying_turns": 2}
    # PV posto à mão no Diário levanta o personagem e para a contagem.
    fixed = client.put(f"{base}/actor", json={"hp": 1}).json()
    assert fixed["vital"]["state"] == "near_death" and fixed["actor"]["down"] is False


def test_stabilize_button_rescues_another_player(client):
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    with db.session() as conn:
        sim = db.get_adventure(conn, adv["id"])["sim_state"]
        mira = rules.ensure_actor(sim, packs.load_pack("d20"), "Mira", "Mira",
                                  {"str": 10, "dex": 10, "con": 10, "int": 10, "wis": 10, "cha": 10})
        mira["hp"], mira["down"], mira["dying"] = 0, True, {"turns": 2, "by": ""}
        db.set_sim_state(conn, adv["id"], sim)
    view = client.get(base).json()
    assert view["allies_down"] == [{"name": "Mira", "state": "dying", "state_label": "Morrendo", "dying_turns": 2}]
    res = client.post(f"{base}/action", json={"kind": "stabilize", "target": "Mira"})
    assert res.status_code == 200, res.text
    assert res.json()["allies_down"] == []
    with db.session() as conn:
        mira = db.get_adventure(conn, adv["id"])["sim_state"]["actors"]["Mira"]
    assert mira["down"] is False and "dying" not in mira and mira["hp"] == vitality.stable_hp(mira)
    nobody = client.post(f"{base}/action", json={"kind": "stabilize", "target": "Mira"})
    assert nobody.status_code == 409


# --- 3. dificuldade do modo nos dados ---------------------------------------

def test_easy_mode_lowers_the_d20_target_and_shows_among_the_steps():
    sim, pack, key = _actor()
    plain = rules.resolve(sim, pack, _intent(kind="skill", ability="wis", difficulty="medium"),
                          key, [], 0, Script([10]))
    assert "vs CD 15" in plain.steps[-1]["text"]
    assert not any(step["label"] == "mode" for step in plain.steps)
    sim["mode"] = "historia"
    easy = rules.resolve(sim, pack, _intent(kind="skill", ability="wis", difficulty="medium"),
                         key, [], 0, Script([10]))
    mode = next(step for step in easy.steps if step["label"] == "mode")
    assert mode["text"] == "Modo História (fácil): +10% na rolagem (CD -2)."
    assert "vs CD 13" in easy.steps[-1]["text"]
    sim["mode"] = "brutal"
    hard = rules.resolve(sim, pack, _intent(kind="skill", ability="wis", difficulty="medium"),
                         key, [], 0, Script([10]))
    assert "vs CD 17" in hard.steps[-1]["text"]
    assert rules.roll_shift(sim) == -10


def test_mode_shifts_the_attack_armor_class():
    sim, pack, key = _actor()
    sim["mode"] = "brutal"
    out = rules.resolve(sim, pack, _intent(kind="attack", target="Orc", toughness="normal", weapon="espada"),
                        key, [], 0, Script([10, 3]))
    base_ac = int(pack["toughness"]["normal"]["ac"])
    mode = next(step for step in out.steps if step["label"] == "mode")
    assert mode["text"] == "Modo Brutal (difícil): -10% na rolagem (CA +2)."
    assert any(f"vs CA {base_ac + 2}" in step["text"] for step in out.steps)


def test_mode_shifts_the_d100_target():
    sim, pack, key = _actor("d100")
    sim["actors"][key]["skills"] = {"furtividade": 40}

    def roll(mode: str | None) -> list[dict]:
        if mode:
            sim["mode"] = mode
        return rules.resolve(sim, pack, _intent(kind="skill", skill="Furtividade", difficulty="medium"),
                             key, [], 0, Script([45])).steps

    assert roll(None)[-1]["text"] == "Furtividade: d100 45 vs 40 — SUCESSO COM CUSTO"
    easy = roll("historia")
    assert any(step["label"] == "mode" and "+10 no alvo" in step["text"] for step in easy)
    assert easy[-1]["text"] == "Furtividade: d100 45 vs 50 — SUCESSO"
    assert "vs 30" in roll("brutal")[-1]["text"]


# --- 4. recompensa das missões ----------------------------------------------

def test_quest_shows_and_pays_its_reward_once():
    sim, pack, _key = _actor()
    quest = quests.create(sim, {
        "title": "Achar o sino", "status": "accepted", "xp": 40,
        "reward": {"gold": 30, "items": [{"name": "Chave de bronze"}, {"name": "Tocha", "qty": 2}]},
    })
    shown = quests.public_quest(quest, sim)
    assert shown["xp"] == 40
    assert shown["reward"] == {"xp": 40, "gold": 30, "items": [
        {"name": "Chave de bronze", "qty": 1}, {"name": "Tocha", "qty": 2}]}
    before = state.snapshot(sim)
    gold = _hero(sim)["resources"]["gold"]
    quests.transition(sim, quest["id"], {"status": "completed"})
    notes = progress.on_quests(sim, before, pack)
    assert notes[:2] == ["Missão concluída: Achar o sino (+40 XP).",
                         "Recompensa de Achar o sino: 30 de ouro, Chave de bronze, Tocha ×2."]
    actor = _hero(sim)
    assert actor["resources"]["gold"] == gold + 30
    assert {row["name"]: row["qty"] for row in actor["inventory"]} == {"Chave de bronze": 1, "Tocha": 2}
    assert progress.on_quests(sim, state.snapshot(sim), pack) == []
    assert actor["resources"]["gold"] == gold + 30


def test_quest_without_xp_shows_the_world_default_and_bad_reward_is_refused():
    sim, _pack, _key = _actor()
    quest = quests.create(sim, {"title": "Sem número", "status": "available"})
    assert quests.public_quest(quest, sim)["xp"] == progress.settings(sim)["quest_xp"]
    with pytest.raises(quests.QuestError):
        quests.create(sim, {"title": "Ruim", "reward": {"gold": -5}})


# --- 6. cadeia de missões e gatilhos novos ----------------------------------

def test_required_quest_unlocks_the_next_one_once():
    sim, pack, _key = _actor()
    first = quests.create(sim, {"id": "um", "title": "Primeira", "status": "accepted"})
    second = quests.create(sim, {"id": "dois", "title": "Segunda", "status": "available", "requires": ["um"]})
    # Pedida como disponível, mas a exigida não está concluída: espera.
    assert second["status"] == "planned"
    assert quests.public_quest(second, sim, owner=True)["requires"] == [
        {"id": "um", "title": "Primeira", "done": False}]
    assert quests.public_quests(sim) == [quests.public_quest(first, sim)]
    before = state.snapshot(sim)
    quests.transition(sim, "um", {"status": "completed"})
    notes = progress.on_quests(sim, before, pack)
    assert second["status"] == "available" and "Nova missão disponível: Segunda." in notes
    # O dono escondeu de novo: a cadeia não reabre sozinha.
    second["status"] = "hidden"
    assert quests.unlock_chained(sim) == []
    with pytest.raises(quests.QuestError):
        quests.create(sim, {"id": "tres", "title": "Laço", "requires": ["tres"]})


def _fires(sim, clause, cards=None) -> bool:
    facts = triggers.build_facts(sim, user="hero", cards=cards)
    return triggers._clause_ok(quests._normalize_clause(clause), facts, sim)


def test_new_trigger_facts():
    sim, pack, key = _actor()
    actor = sim["actors"][key]
    cards = [{"id": "rei", "type": "character", "title": "Rei Oto", "sheet": '{"status": "dead"}'},
             {"id": "mira", "type": "character", "title": "Mira"}]
    # npc_state: pelo card ou pelo nome; o padrão é "dead".
    assert _fires(sim, {"fact": "npc_state", "card_id": "rei"}, cards)
    assert _fires(sim, {"fact": "npc_state", "name": "rei oto", "value": "dead"}, cards)
    assert not _fires(sim, {"fact": "npc_state", "card_id": "mira"}, cards)
    assert _fires(sim, {"fact": "npc_state", "card_id": "mira", "value": "dead", "op": "ne"}, cards)
    # xp, attribute e skill comparam com "pelo menos" por padrão.
    actor["xp"] = 120
    assert _fires(sim, {"fact": "xp", "value": 100}) and not _fires(sim, {"fact": "xp", "value": 121})
    assert _fires(sim, {"fact": "attribute", "name": "STR", "value": 16})
    assert not _fires(sim, {"fact": "attribute", "name": "str", "value": 17})
    assert _fires(sim, {"fact": "attribute", "name": "dex", "op": "lt", "value": 15})
    actor["skill_levels"] = {"forja": {"name": "Forja", "level": 3, "xp": 0}}
    assert _fires(sim, {"fact": "skill", "name": "Forja", "value": 3})
    assert not _fires(sim, {"fact": "skill", "name": "Forja", "value": 4})
    # in_combat e foe_type olham os inimigos do estado.
    assert _fires(sim, {"fact": "in_combat", "value": False})
    assert not _fires(sim, {"fact": "in_combat"})
    sim["world"] = {"npc_types": [{"name": "Morto-vivo"}]}
    rules.resolve(sim, pack, _intent(kind="attack", target="Esqueleto", weapon="espada", hostile=True,
                                     creature="morto-vivo"), key, [], 0, Script([2, 2, 1]))
    assert _fires(sim, {"fact": "in_combat"})
    assert _fires(sim, {"fact": "foe_type", "value": "morto-vivo"})
    assert not _fires(sim, {"fact": "foe_type", "value": "Morto-vivo", "state": "defeated"})
    sim["foes"]["esqueleto"]["dead"] = True
    assert _fires(sim, {"fact": "foe_type", "value": "Morto-vivo", "state": "defeated"})
    assert not _fires(sim, {"fact": "in_combat"})


def test_new_facts_are_validated():
    for bad in (
        {"fact": "npc_state"},
        {"fact": "npc_state", "card_id": "x", "value": "feliz"},
        {"fact": "foe_type"},
        {"fact": "foe_type", "value": "Lobo", "state": "longe"},
        {"fact": "skill", "name": "Forja"},
        {"fact": "attribute", "value": 3},
        {"fact": "xp"},
    ):
        with pytest.raises(quests.QuestError):
            quests._normalize_clause(bad)


def test_attribute_and_skill_effects_change_the_character():
    sim, _pack, key = _actor()
    actor = sim["actors"][key]
    notes = triggers.apply_effects(sim, [
        {"type": "attribute", "name": "str", "delta": 2},
        {"type": "skill", "name": "Forja", "delta": 2},
    ], "hero")
    assert actor["abilities"]["str"] == 18
    assert actor["skill_levels"]["forja"]["level"] == 2
    assert notes == ["STR 16→18.", "Forja: nível 0→2."]
    # O teto do mundo vale também aqui; nome desconhecido desfaz o gatilho inteiro.
    triggers.apply_effects(sim, [{"type": "attribute", "name": "str", "delta": 50}], "hero")
    assert actor["abilities"]["str"] == progress.attribute_cap(sim, packs.load_pack("d20"))
    with pytest.raises(quests.QuestError):
        triggers.apply_effects(sim, [{"type": "attribute", "name": "sorte", "delta": 1}], "hero")
    for bad in ({"type": "attribute", "name": "str"}, {"type": "skill", "delta": 1}, {"type": "location_move"}):
        with pytest.raises(quests.QuestError):
            quests.normalize_effect(bad, "")


def test_d100_skill_effect_adds_to_the_percent_value():
    sim, _pack, key = _actor("d100")
    sim["actors"][key]["skills"] = {"Furtividade": 40}
    notes = triggers.apply_effects(sim, [{"type": "skill", "name": "furtividade", "delta": 15}], "hero")
    assert sim["actors"][key]["skills"]["Furtividade"] == 55 and notes == ["Furtividade 40→55."]


def test_location_move_effect_takes_the_player_there(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Portal", owner=TEST_AUTH_USER)
        here = db.insert_card(conn, adv["id"], type="location", title="Praça")
        there = db.insert_card(conn, adv["id"], type="location", title="Torre Alta")
        world_map.set_current_location(conn, adv["id"], here["id"])
        sim, _pack, _key = _actor()
        quests.add_trigger(sim, {
            "id": "portal", "when": [{"fact": "level", "value": 1}],
            "apply": [{"type": "location_move", "title": "torre alta", "text": "Um clarão."}],
        })
        hits = triggers.refresh(conn, adv["id"], sim, user="hero")
        assert hits and "pending_move" not in sim
        assert world_map.current_location(conn, adv["id"])["id"] == there["id"]
        assert sim["here"]["card_id"] == there["id"] and there["id"] in sim["visited"]
        assert any("Torre Alta" in line and "Um clarão." in line for line in sim["story_queue"])
        # Local que não existe: o pedido some sem erro e o jogador fica onde está.
        sim["pending_move"] = {"title": "Lugar nenhum"}
        assert triggers.apply_moves(conn, adv["id"], sim) == []
        assert world_map.current_location(conn, adv["id"])["id"] == there["id"]


# --- 7. categorias de item e uso dos recursos -------------------------------

def test_author_item_categories_and_colours_reach_the_item_list():
    sim, pack, _key = _actor()
    sim["world"] = {
        "item_settings": {"categories": [
            {"name": "Relíquia", "color": "#C9A227"}, {"name": "Erva", "color": "vermelho"},
            {"name": "relíquia", "color": "#000"}, {"color": "#fff"}]},
        "items": [{"name": "Cálice", "category": "relíquia", "tier": "raro"}],
        "resources": [{"name": "Mana", "max": 10, "usage": "Gasta ao lançar magias.", "recharge": 2}],
    }
    # Cor só em hexadecimal; nome repetido e linha sem nome saem.
    assert gear.categories(sim) == [{"name": "Relíquia", "color": "#C9A227"}, {"name": "Erva", "color": ""}]
    actor = _hero(sim)
    actor["inventory"] = [{"name": "Cálice", "qty": 1}, {"name": "corda", "qty": 1}]
    rows = {row["name"]: row for row in gear.public_items(sim, actor, pack)}
    assert rows["Cálice"]["category"] == "relíquia" and rows["Cálice"]["category_color"] == "#C9A227"
    assert rows["corda"]["category_color"] == ""
    gear.refresh(sim, actor, pack)
    mana = gear.public_resources(sim, actor)[0]
    assert mana["usage"] == "Gasta ao lançar magias." and mana["recharge"] == 2


def test_view_lists_the_item_categories(client):
    adv = make_adventure(title="Itens", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    with db.session() as conn:
        sim = db.get_adventure(conn, adv["id"])["sim_state"]
        sim["world"] = {"item_settings": {"categories": [{"name": "Relíquia", "color": "#abc"}]}}
        db.set_sim_state(conn, adv["id"], sim)
    assert client.get(base).json()["item_categories"] == [{"name": "Relíquia", "color": "#abc"}]


# --- 8. ajuste do combate pelo autor ----------------------------------------

def test_combat_section_defaults_and_validation():
    assert combat.settings({}) == {"xp_by_type": {}, "heal_mult": 1.0, "npc_daily_heal": 0.0}
    clean, errors, _warnings = world.validate({"combat": {
        "xp_by_type": {"Weak": 5, "Morto-vivo": 80}, "heal_mult": 0.5, "npc_daily_heal": 0.25}})
    assert not errors
    assert clean["combat"] == {"xp_by_type": {"weak": 5, "morto-vivo": 80}, "heal_mult": 0.5,
                               "npc_daily_heal": 0.25}
    for bad, field in (
        ({"heal_mult": 9}, "combat.heal_mult"),
        ({"npc_daily_heal": "muito"}, "combat.npc_daily_heal"),
        ({"xp_by_type": {"weak": -1}}, "combat.xp_by_type.weak"),
        ("forte", "combat"),
    ):
        _clean, errors, _warnings = world.validate({"combat": bad})
        assert any(error.startswith(field) for error in errors), (bad, errors)


def test_world_sets_kill_xp_by_band_and_by_creature_type():
    sim, pack, key = _actor()
    sim["world"] = {"combat": {"xp_by_type": {"weak": 7, "morto-vivo": 80}},
                    "npc_types": [{"name": "Morto-vivo"}]}
    rules.resolve(sim, pack, _intent(kind="attack", target="Goblin", toughness="weak", weapon="espada"),
                  key, [], 0, Script([15, 6, 4]))
    assert sim["foes"]["goblin"]["dead"] and sim["actors"][key]["xp"] == 7
    foe = rules._find_or_create_foe(sim, pack, {"target": "Esqueleto", "toughness": "weak",
                                               "creature": "morto-vivo"}, [], Script([]))
    assert foe["xp"] == 80
    # Sem a seção, vale a tabela do pacote.
    assert combat.foe_xp({}, "weak", 25) == 25 and combat.foe_xp({}, "weak", 25, "Lobo", 3) == 25


def test_heal_mult_scales_potions_and_rest():
    sim, pack, key = _actor()
    sim["world"] = {"combat": {"heal_mult": 0.5}}
    actor = sim["actors"][key]
    actor["hp"] = 1
    actor["inventory"] = [{"name": "poção de cura", "qty": 1}]
    rules.resolve(sim, pack, _intent(kind="use_item", item="poção"), key, [], 0, Script([4, 4]))
    assert actor["hp"] == 1 + 5  # (4+4+2) pela metade
    assert combat.healing({"world": {"combat": {"heal_mult": 2}}}, 3) == 6
    assert combat.healing({"world": {"combat": {"heal_mult": 0.1}}}, 3) == 1
    assert combat.healing({}, 3) == 3


def test_npcs_recover_a_share_of_life_per_world_day():
    sim, pack, _key = _actor()
    sim["world"] = {"combat": {"npc_daily_heal": 0.25}}
    sim["life"] = {"day": 3}
    sim["foes"] = {
        "lobo": {"name": "Lobo", "hp": 4, "hp_max": 20, "dead": False},
        "morto": {"name": "Morto", "hp": 0, "hp_max": 20, "dead": True},
    }
    party.join(sim, pack, name="Bram")
    bram = party.find(sim, "Bram")[1]
    bram["hp"] = 1
    combat.daily_heal(sim)  # primeiro dia visto: só marca
    assert sim["foes"]["lobo"]["hp"] == 4
    sim["life"]["day"] = 5
    combat.daily_heal(sim)
    assert sim["foes"]["lobo"]["hp"] == 14  # 2 dias × 25% de 20
    assert sim["foes"]["morto"]["hp"] == 0
    assert bram["hp"] == min(bram["hp_max"], 1 + max(1, round(bram["hp_max"] * 0.5)))
    combat.daily_heal(sim)
    assert sim["foes"]["lobo"]["hp"] == 14
    # Padrão do motor: ninguém se recupera sozinho e nada é gravado.
    plain = {"life": {"day": 9}, "foes": {"lobo": {"hp": 4, "hp_max": 20}}}
    combat.daily_heal(plain)
    assert plain["foes"]["lobo"]["hp"] == 4 and "npc_heal_day" not in plain


def test_creature_type_tunes_attack_defence_and_the_player_roll():
    row = creatures.normalize_type({"name": "Dragão", "atk_mult": 2, "def_bonus": 3, "success_mod": -2})
    assert (row["atk_mult"], row["def_bonus"], row["success_mod"]) == (2.0, 3, -2)
    assert creatures.normalize_type({"name": "Lobo", "atk_mult": 99, "def_bonus": -50})["atk_mult"] == 4.0
    sim, pack, key = _actor()
    sim["world"] = {"npc_types": [{"name": "Dragão", "atk_mult": 2, "def_bonus": 3, "success_mod": -2}]}
    base = pack["toughness"]["normal"]
    out = rules.resolve(sim, pack, _intent(kind="attack", target="Smaug", toughness="normal",
                                           weapon="espada", creature="dragão"), key, [], 0, Script([12, 3]))
    foe = sim["foes"]["smaug"]
    assert foe["ac"] == int(base["ac"]) + 3 and foe["dmg_mult"] == 2.0 and foe["success_mod"] == -2
    # d20 12 + FOR 3 + proficiência 2 − 2 do tipo = 15.
    attack = next(step["text"] for step in out.steps if step["label"] == "attack")
    assert "= 15 vs CA" in attack


def test_trait_requires_another_trait_first():
    sim, pack, _key = _actor()
    sim["world"] = {"traits": [
        {"name": "Aprendiz", "category": "talento"},
        {"name": "Arquimago", "category": "talento", "requires": ["Aprendiz"]},
    ]}
    actor = _hero(sim)
    actor["points"] = {"attribute": 0, "trait": 3}
    with pytest.raises(quests.QuestError) as locked:
        traits.choose(sim, actor, pack, "Arquimago")
    assert locked.value.code == "trait_locked" and "Aprendiz" in str(locked.value)
    traits.choose(sim, actor, pack, "Aprendiz")
    traits.choose(sim, actor, pack, "Arquimago")
    assert traits.chosen(actor) == ["Aprendiz", "Arquimago"]
    # A ficha recebe a exigência para mostrar o traço como trancado.
    shown = {row["name"]: row for row in traits.public(sim, actor, pack)["catalog"]}
    assert shown["Arquimago"]["requires"] == ["Aprendiz"] and shown["Aprendiz"]["requires"] == []
