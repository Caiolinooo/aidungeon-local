"""Relógio, necessidades, corpo, natureza e a vida dos NPCs dentro de `life.advance`."""

from __future__ import annotations

import json

from app.sim import intent, life, nature, state


class Always:
    def random(self) -> float:
        return 0.0

    def randint(self, a: int, _b: int) -> int:
        return a


def _needs(energia: int = 80) -> dict:
    return {key: (energia if key == "energia" else 80) for key in life.NEEDS}


def _actor(energia: int = 80, gold: int = 0) -> dict:
    return {
        "name": "Aldric",
        "resources": {"gold": gold, "san": None},
        "needs": _needs(energia),
        "inventory": [],
    }


def test_eight_hours_of_sleep_fills_energy_and_crosses_midnight():
    sim = state.empty()
    life.enable(sim, 5)
    sim["life"]["minute"] = 20 * 60
    sim["actors"]["_solo"] = _actor(30)
    jumped = life.advance(sim, 480, "sleep", "_solo", [], Always(), 0)
    assert sim["actors"]["_solo"]["needs"]["energia"] == 100
    assert jumped["crossed_midnight"] is True
    assert sim["life"]["day"] == 2
    assert sim["life"]["minute"] == 4 * 60


def test_full_day_keeps_the_clock():
    sim = state.empty()
    life.enable(sim, 5)
    sim["life"]["minute"] = 100
    sim["actors"]["_solo"] = _actor()
    jumped = life.advance(sim, 24 * 60, "other", "_solo", [], Always(), 0)
    assert sim["life"]["minute"] == 100
    assert sim["life"]["day"] == 2
    assert jumped["crossed_midnight"] is True
    assert jumped["minutes"] == 1440


def test_penalty_caps_at_two():
    actor = _actor()
    actor["needs"]["fome"] = 10
    actor["needs"]["energia"] = 14
    actor["needs"]["higiene"] = 0
    assert life.penalty(actor, None) == 2
    actor["needs"] = _needs()
    assert life.penalty(actor, None) == 0
    assert life.penalty({"needs": None}, None) == 0


def test_work_two_hours_pays_ten_coins():
    sim = state.empty()
    life.enable(sim, 5)
    sim["actors"]["_solo"] = _actor(gold=0)
    life.advance(sim, 120, "work", "_solo", [], Always(), 0)
    assert sim["actors"]["_solo"]["resources"]["gold"] == 10


def test_crossing_25_warns_once_and_15_escalates():
    sim = state.empty()
    life.enable(sim, 5)
    actor = _actor()
    actor["needs"]["fome"] = 27
    sim["actors"]["_solo"] = actor
    jumped = life.advance(sim, 60, "other", "_solo", [], Always(), 0)
    # 1h de "other" tira 4 de fome: 27 -> 23, cruza o aviso de 25
    assert sim["actors"]["_solo"]["needs"]["fome"] == 23
    assert jumped["reactions"] == ["A fome aperta."]
    assert sim["life"]["reactions"][-1]["text"] == "A fome aperta."
    # mais 2h: 23 -> 15, nada novo (já avisou em 25); depois 15 -> 11, crítico
    jumped = life.advance(sim, 120, "other", "_solo", [], Always(), 0)
    assert jumped["reactions"] == []
    jumped = life.advance(sim, 120, "other", "_solo", [], Always(), 0)
    assert sim["actors"]["_solo"]["needs"]["fome"] == 7
    assert jumped["reactions"] == ["Fome crítica — forças se esvaindo."]


def test_bladder_at_zero_is_an_accident():
    sim = state.empty()
    life.enable(sim, 5)
    actor = _actor()
    actor["needs"]["bexiga"] = 4
    actor["needs"]["higiene"] = 80
    sim["actors"]["_solo"] = actor
    jumped = life.advance(sim, 60, "other", "_solo", [], Always(), 0)
    needs = sim["actors"]["_solo"]["needs"]
    assert needs["bexiga"] == 20
    assert needs["higiene"] == 38  # 80 - 2 da hora - 40 do acidente
    assert "acidente" in jumped["reactions"][-1]


def test_energy_at_zero_collapses_into_sleep():
    sim = state.empty()
    life.enable(sim, 5)
    actor = _actor(energia=2)
    sim["actors"]["_solo"] = actor
    jumped = life.advance(sim, 60, "other", "_solo", [], Always(), 0)
    assert sim["actors"]["_solo"]["needs"]["energia"] == 25
    assert "Desabou de exaustão" in jumped["reactions"][-1]


def test_reactions_feed_caps_at_ten():
    sim = state.empty()
    life.enable(sim, 5)
    for index in range(15):
        sim["life"].setdefault("reactions", []).append(
            {"day": 1, "clock": "08:00", "text": f"evento {index}"}
        )
    actor = _actor()
    actor["needs"]["fome"] = 26
    sim["actors"]["_solo"] = actor
    life.advance(sim, 60, "other", "_solo", [], Always(), 0)
    assert len(sim["life"]["reactions"]) == 10
    assert sim["life"]["reactions"][-1]["text"] == "A fome aperta."


def test_render_includes_recent_reactions():
    sim = state.empty()
    life.enable(sim, 5)
    sim["actors"]["_solo"] = _actor()
    sim["life"]["reactions"] = [
        {"day": 1, "clock": "09:00", "text": "A fome aperta."},
        {"day": 1, "clock": "10:00", "text": "A bexiga reclama."},
    ]
    block = life.render(sim, "_solo", [])
    assert "Recente: A fome aperta. A bexiga reclama." in block


# --- mundo vivo (onda 3) ------------------------------------------------------

def _plain(**needs) -> dict:
    base = {key: 80 for key in life.NEEDS}
    base.update(needs)
    return {"name": "Aldric", "needs": base, "deprivation": {"fome": 0, "sede": 0, "energia": 0}}


def _fresh(minute: int = 8 * 60) -> dict:
    sim = state.empty()
    life.enable(sim, 5)
    sim["life"]["minute"] = minute
    return sim


def test_thirst_is_a_need_and_drinking_fills_it():
    assert "sede" in life.NEEDS and life.BASE_RATES["sede"] == -6.0
    assert life.ACTIVITY_RATES["drink"] == {"sede": 300.0, "bexiga": -10.0}
    assert {"drink", "feed"} <= set(intent.ACTIVITIES)
    assert intent.normalize({"activity": "drink"})["activity"] == "drink"
    sim = _fresh()
    sim["actors"]["_solo"] = _plain(sede=20)
    life.advance(sim, 60, "other", "_solo", [], Always(), 0)
    assert sim["actors"]["_solo"]["needs"]["sede"] == 14
    life.advance(sim, 15, "drink", "_solo", [], Always(), 0)
    assert sim["actors"]["_solo"]["needs"]["sede"] == 89


def test_deprivation_counts_hours_at_zero_and_warns():
    sim = _fresh()
    sim["actors"]["_solo"] = _plain(sede=0)
    out = life.advance(sim, 30 * 60, "other", "_solo", [], Always(), 0)
    actor = sim["actors"]["_solo"]
    assert actor["deprivation"]["sede"] == 30
    assert any("desidratando" in text for text in out["warnings"])
    assert {row["kind"] for row in out["conditions"]} >= {"desidratacao"}
    assert out["lethal"] is None
    out = life.advance(sim, 42 * 60, "other", "_solo", [], Always(), 0)
    assert out["lethal"] == "sede"


def test_god_never_thirsts_and_vampire_only_drinks_blood():
    sim = _fresh()
    sim["actors"]["_solo"] = _plain(sede=5)
    god = nature.from_keywords({"race": "deus"})
    out = life.advance(sim, 24 * 60, "other", "_solo", [], Always(), 0, player_nature=god)
    actor = sim["actors"]["_solo"]
    assert actor["needs"]["sede"] == 100 and actor["deprivation"]["sede"] == 0
    assert out["lethal"] is None and out["warnings"] == []
    vampire = nature.from_keywords({"race": "vampiro"})
    sim["actors"]["_solo"] = _plain(sede=10)
    life.advance(sim, 60, "drink", "_solo", [], Always(), 0, player_nature=vampire)
    assert sim["actors"]["_solo"]["needs"]["sede"] == 4  # água não mata sede de sangue
    life.advance(sim, 60, "feed", "_solo", [], Always(), 0, player_nature=vampire)
    assert sim["actors"]["_solo"]["needs"]["sede"] == 100
    assert sim["actors"]["_solo"]["nature"]["label"] == "Vampiro"


def test_survival_off_keeps_needs_still():
    sim = _fresh()
    sim["world"] = {"survival": {"enabled": False}}
    sim["actors"]["_solo"] = _plain(sede=0)
    out = life.advance(sim, 80 * 60, "other", "_solo", [], Always(), 0)
    assert sim["actors"]["_solo"]["needs"]["sede"] == 0
    assert out["lethal"] is None and out["warnings"] == []


def test_minimal_player_actor_has_needs_and_no_hp():
    sim = state.empty()
    actor = life.ensure_player(sim, "_solo", "Nara")
    assert actor["name"] == "Nara" and set(actor["needs"]) == set(life.NEEDS)
    assert actor["deprivation"] == {"fome": 0, "sede": 0, "energia": 0}
    assert "hp" not in actor
    assert life.ensure_player(sim, "_solo", "Outro") is actor


def test_player_nature_reads_card_items_and_profile():
    card = {"id": "p", "type": "character", "title": "Nara", "player_username": "nara",
            "entry": "", "sheet": json.dumps({"inventory": ["Pena de fênix", "Poção de ressurreição"]})}
    got = life.player_nature(state.empty(), {"inventory": [{"name": "Anel de imortalidade", "qty": 1}]}, card)
    assert got["death"] == "immortal" and got["revive"]["uses"] == 2
    stale = {"life_profile": {"nature": {"death": "revives", "revive": {"source": "Pena de fênix", "uses": 1},
                                         "sources": ["item: Pena de fênix"]}}}
    card["sheet"] = json.dumps(stale)
    # O item já saiu do inventário: o perfil velho não traz a volta de novo.
    assert life.player_nature(state.empty(), {}, card)["revive"] is None


def test_activity_from_words():
    assert life.activity_of("Bebo água do cantil", "") == "drink"
    assert life.activity_of("Como o pão", "") == "eat"
    assert life.activity_of("Durmo na estalagem", "") == "sleep"
    assert life.activity_of("Trabalho na forja", "") == "work"
    assert life.activity_of("Tomo um banho", "") == "wash"
    assert life.activity_of("Olho o mar", "Você bebe um gole do cantil.") == "drink"
    assert life.activity_of("Olho o mar", "Tomás bebe sozinho.") == "other"
    assert life.activity_of("Look around", "You come closer to the fire.") == "other"
    assert life.activity_of("Olho o mar", "Você come o pão em silêncio.") == "eat"
    vampire = nature.from_keywords({"race": "vampiro"})
    assert life.activity_of("Bebo o sangue do servo", "", nature=vampire) == "feed"
    # Sem natureza trocada, "sangue" não é atividade: beber é beber.
    assert life.activity_of("Bebo o sangue do servo", "") == "drink"


def _npc(cid: str, title: str, **sheet) -> dict:
    return {"id": cid, "type": "character", "title": title, "entry": "", "sheet": json.dumps(sheet)}


def test_npcs_live_inside_advance_and_return_changes_for_the_sheets():
    sim = _fresh(17 * 60)
    sim["actors"]["_solo"] = _plain()
    tavern = {"id": "tav", "type": "location", "title": "Taverna do Porto", "entry": "", "sheet": ""}
    cards = [
        _npc("bia", "Bia", profession="taverneiro", relations={"caio": {"affinity": 85, "trust": 70}},
             feelings=[{"kind": "paixao", "intensity": 80, "toward": "caio", "since": 0, "updated": 0}]),
        _npc("caio", "Caio", profession="taverneiro", relations={"bia": {"affinity": 85, "trust": 70}},
             feelings=[{"kind": "paixao", "intensity": 80, "toward": "bia", "since": 0, "updated": 0}]),
    ]
    import random
    out = life.advance(sim, 5 * 60, "sleep", "_solo", cards, random.Random(3), 0.25,
                       locations=[tavern])
    assert set(sim["life"]["npcs"]) == {"bia", "caio"}
    assert sim["life"]["npcs"]["bia"]["place"] == "tav"
    assert out["relations"] and out["events"]
    assert all(set(event["actors"]) == {"bia", "caio"} for event in out["events"])
    assert {"events", "deaths", "warnings", "conditions", "feelings", "relations", "desires"} <= set(out)
    assert out["crossed_midnight"] is False and out["to"] == "22:00"


def test_pinned_npc_stays_put():
    sim = _fresh(17 * 60)
    cards = [_npc("bia", "Bia", profession="taverneiro")]
    tavern = {"id": "tav", "type": "location", "title": "Taverna do Porto", "entry": "", "sheet": ""}
    life.advance(sim, 3 * 60, "other", "_solo", cards, Always(), 0, locations=[tavern], pinned={"bia"})
    rec = sim["life"]["npcs"]["bia"]
    assert rec["place"] == "" and rec["needs"]["fome"] == 80


def test_first_advance_migrates_needs_and_keeps_relations_for_the_sheets():
    sim = state.empty()
    sim["life"] = {"enabled": True, "day": 1, "minute": 480, "npcs": {"bia": {"needs": {"fome": 3}}},
                   "relations": {"bia|caio": 40}, "relations_day": {}}
    sim["actors"]["_solo"] = {"name": "A", "needs": {"fome": 2}}
    life.advance(sim, 0, "other", "_solo", [], Always(), 0)
    assert sim["life"]["world_on"] is True
    assert sim["actors"]["_solo"]["needs"] == {key: 80 for key in life.NEEDS}
    assert sim["actors"]["_solo"]["deprivation"] == {"fome": 0, "sede": 0, "energia": 0}
    # Sem os cards à mão, as relações esperam quem grava as fichas.
    assert sim["life"]["relations"] == {"bia|caio": 40}


def test_relations_migrate_to_sheets():
    sim = state.empty()
    sim["life"] = {"enabled": True, "day": 1, "minute": 480, "npcs": {},
                   "relations": {"bia|caio": 40, "bia|sumido": 10}, "relations_day": {}}
    cards = [_npc("bia", "Bia"), _npc("caio", "Caio", relations={"bia": {"affinity": 50}})]
    deltas = life.migrate_relations(sim, cards)
    by_pair = {(row["a"], row["b"]): row["affinity"] for row in deltas}
    # Sem relação na ficha: afinidade (40 + 100) / 2 = 70, partindo do padrão 30.
    assert by_pair[("bia", "caio")] == 40
    # Com relação: soma metade do valor antigo.
    assert by_pair[("caio", "bia")] == 20
    assert sim["life"]["relations"] == {"bia|sumido": 10}


def test_penalty_counts_survival_conditions():
    actor = {"needs": {key: 80 for key in life.NEEDS}, "deprivation": {"sede": 30, "fome": 0, "energia": 0}}
    assert life.penalty(actor, None) == 2
    actor["needs"]["fome"] = 5
    assert life.penalty(actor, None) == 3


def test_world_on_follows_world_switch():
    sim = _fresh()
    assert life.world_on(sim) is True
    sim["world"] = {"life": {"enabled": False}}
    assert life.world_on(sim) is False
    assert life.world_on(state.empty()) is False


# --- revisão: atividade pelas palavras certas ------------------------------------

def test_activity_drink_and_eat_phrasings():
    assert life.activity_of("Bebo água e limpo o sangue do rosto", "") == "drink"
    assert life.activity_of("Tomo a água do cantil", "") == "drink"
    assert life.activity_of("Mato a sede no riacho", "") == "drink"
    assert life.activity_of("Tomo o vinho", "") == "drink"
    assert life.activity_of("Tomo café da manhã", "") == "eat"
    assert life.activity_of("Devoro o pão", "") == "eat"
    assert life.activity_of("Faço uma refeição na taverna", "") == "eat"
    assert life.activity_of("I eat the apple", "") == "eat"
    assert life.activity_of("I drink from the well", "") == "drink"
    assert life.activity_of("I quench my thirst", "") == "drink"
    assert life.activity_of("We have a meal together", "") == "eat"


def test_activity_negation_quotes_and_false_friends():
    assert life.activity_of("Espero 12 horas sem beber nada", "") == "other"
    assert life.activity_of("Recuso a comida e não bebo", "") == "other"
    assert life.activity_of("Fico sem comer, em jejum", "") == "other"
    assert life.activity_of("Não vou dormir", "") == "other"
    assert life.activity_of("Pego o bebê no colo", "") == "other"
    assert life.activity_of("Pego o bebe no colo", "") == "other"
    assert life.activity_of('"Como a cidade mudou!"', "") == "other"
    assert life.activity_of("Vou até o dormitório", "") == "other"


def test_feed_only_for_a_replaced_need_and_then_it_wins():
    vampire = nature.from_keywords({"race": "vampiro"})
    assert life.activity_of("Mordo o pescoço do guarda", "", nature=vampire) == "feed"
    assert life.activity_of("Bebo o sangue da taça", "", nature=vampire) == "feed"
    assert life.activity_of("Mordo o pescoço do guarda", "") == "other"
    assert life.activity_of("Bebo água", "", nature=vampire) == "drink"


def test_activity_from_narration_of_the_player():
    assert life.activity_of("Olho em volta", "Você toma a sopa quente.") == "eat"
    assert life.activity_of("Olho em volta", "Você mata a sede no riacho.") == "drink"
    assert life.activity_of("Olho em volta", "Você toma um longo gole") == "drink"
    assert life.activity_of("Olho em volta", "Você devora o pão") == "eat"
    assert life.activity_of("Olho em volta", "A água fresca alivia sua garganta seca.") == "drink"
    assert life.activity_of("Olho em volta", "Nara bebe longamente a água do cantil.", names=["Nara"]) == "drink"
    assert life.activity_of("Olho em volta", "Ela bebe longamente a água do cantil.", third_person=True) == "drink"
    # Outra pessoa bebendo, ou fala de quem bebe, não é o jogador.
    assert life.activity_of("Olho em volta", "Nara bebe longamente a água do cantil.") == "other"
    assert life.activity_of("Olho em volta", "Ela bebe longamente a água do cantil.") == "other"
    assert life.activity_of("Olho em volta", "— Você bebe demais — diz Tomás.") == "other"
    assert life.activity_of("Olho em volta", "Você não come nada desde ontem.") == "other"


# --- revisão: comer e beber possíveis ------------------------------------------

def test_ui_inventory_reads_the_panel_widgets():
    assert life.ui_inventory({"inventory": [{"name": "Pão", "qty": 2}]}) == [{"name": "Pão", "qty": 2}]
    ui = {"bag": [{"name": "Cantil", "qty": 1}], "belt": [{"name": "Adaga"}], "_hud": [{"name": "x"}],
          "hp": {"value": 3}, "world_effects": [{"summary": "Maldição", "name": "m"}]}
    assert [row["name"] for row in life.ui_inventory(ui)] == ["Cantil", "Adaga"]
    assert life.ui_inventory(None) == [] and life.ui_inventory({}) == []


def _scene(place=None, items=(), nature_=None) -> dict:
    return {"card": None, "place": place, "nature": nature_ or nature.DEFAULT, "pinned": set(), "locations": [],
            "ui_items": list(items)}


def test_feasible_without_economy_and_without_place():
    sim = _fresh()
    actor = life.ensure_player(sim, "_solo", "Nara")  # sem resources: sem economia
    tavern = {"id": "t", "type": "location", "title": "Taverna do Javali", "entry": "", "sheet": ""}
    assert life.feasible(sim, "drink", actor, _scene(tavern)) == "drink"
    # Sem lugar e sem item, o turno narrado confia no jogador; o botão não.
    assert life.feasible(sim, "drink", actor, _scene()) == "other"
    assert life.feasible(sim, "drink", actor, _scene(), "A tarde passa.") == "drink"
    sim["world"] = {"scarcity": "escassez"}
    assert life.feasible(sim, "drink", actor, _scene(), "A tarde passa.") == "other"


def test_feasible_reads_the_panel_inventory_and_the_third_person_narration():
    sim = _fresh()
    actor = life.ensure_player(sim, "_solo", "Nara")
    desert = {"id": "d", "type": "location", "title": "Deserto Vermelho", "entry": "Areia.",
              "sheet": json.dumps({"place_kind": "ermo"})}
    assert life.feasible(sim, "drink", actor, _scene(desert, [{"name": "Cantil de água", "qty": 1}])) == "drink"
    assert life.feasible(sim, "drink", actor, _scene(desert)) == "other"
    told = "Nara bebe longamente a água do cantil."
    assert life.feasible(sim, "drink", actor, _scene(desert), told) == "other"
    assert life.feasible(sim, "drink", actor, _scene(desert), told, names=["Nara"]) == "drink"


# --- revisão: os outros jogadores andam junto, sem morrer ----------------------

def test_other_players_live_with_the_clock_but_never_die():
    sim = _fresh(10 * 60)
    sim["actors"]["ana"] = _plain()
    sim["actors"]["bia"] = _plain(sede=0)
    sim["actors"]["bia"]["deprivation"]["sede"] = 70
    human = nature.from_keywords({})
    out = life.advance(sim, 10 * 60, "other", "ana", [], Always(), 0, others={"bia": human})
    bia = sim["actors"]["bia"]
    assert bia["needs"]["sede"] == 0 and not bia.get("dead")
    assert bia["deprivation"]["sede"] == 71  # trava 1 h antes do prazo letal (72 h)
    assert out["lethal"] is None
    assert any("sede" in text for text in out["other_warnings"]["bia"])
    # Das 22h às 6h o outro dorme: a energia sobe.
    sim["life"]["minute"] = 22 * 60
    sim["actors"]["bia"]["needs"]["energia"] = 10
    life.advance(sim, 8 * 60, "other", "ana", [], Always(), 0, others={"bia": human})
    assert sim["actors"]["bia"]["needs"]["energia"] == 100
    # Sem `others`, ninguém além do jogador anda.
    before = json.loads(json.dumps(sim["actors"]["bia"]))
    life.advance(sim, 60, "other", "ana", [], Always(), 0)
    assert sim["actors"]["bia"] == before


def test_write_out_without_deaths_does_not_parse_every_sheet(monkeypatch):
    calls = []
    real = life._sheet_of

    def counting(card):
        calls.append(card.get("id") if isinstance(card, dict) else None)
        return real(card)

    monkeypatch.setattr(life, "_sheet_of", counting)
    cards = [_npc(f"n{i}", f"NPC {i}") for i in range(5)]
    life.write_out(None, "adv", {"events": [], "feelings": {}, "relations": [], "deaths": [], "revived": []},
                   cards=cards, state=_fresh())
    # Uma leitura por card no laço das mudanças; nenhuma segunda passada de fichas.
    assert len(calls) == len(cards)
