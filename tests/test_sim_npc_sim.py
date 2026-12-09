"""Núcleo da vida dos NPCs fora de cena (npc_sim), sem IA."""

from __future__ import annotations

import copy
import json
import random
import time

from app import npc_feelings
from app.sim import npc_sim


def _card(cid, title, sheet=None, type_="character", entry=""):
    return {"id": cid, "type": type_, "title": title, "entry": entry, "triggers": [],
            "sheet": json.dumps(sheet or {}, ensure_ascii=False)}


def _loc(cid, title, sheet=None):
    return _card(cid, title, sheet, type_="location")


def _state(minute=480, day=1, world=None, weather=None):
    life = {"world_on": True, "day": day, "minute": minute, "npcs": {}, "events": []}
    if weather:
        life["weather_override"] = {"day": day, "weather": weather}
    return {"world": world or {}, "life": life, "rng": {"seed": 7, "counter": 0}}


def _now(state):
    life = state["life"]
    return (life["day"] - 1) * 1440 + life["minute"]


def _step(state, cards, locations, *, pinned=(), seed=1, slice_min=60):
    return npc_sim.step(state, cards=cards, locations=locations, slice_min=slice_min,
                        hour=(state["life"]["minute"] // 60) % 24, now=_now(state),
                        rng=random.Random(seed), pinned=set(pinned))


def _run(state, cards, locations, hours, *, pinned=(), seed=1):
    """Roda `hours` fatias de 1 hora, andando o relógio como life.advance."""
    rng = random.Random(seed)
    life = state["life"]
    results = []
    for _ in range(hours):
        results.append(npc_sim.step(state, cards=cards, locations=locations, slice_min=60,
                                    hour=(life["minute"] // 60) % 24, now=_now(state), rng=rng,
                                    pinned=set(pinned)))
        life["minute"] += 60
        if life["minute"] >= 1440:
            life["minute"] -= 1440
            life["day"] += 1
    return results


def _feel(kind, intensity, toward=None):
    return npc_feelings.normalize({"kind": kind, "intensity": intensity, "toward": toward}, 0)


def _kinds(results):
    return [event["kind"] for result in results for event in result["events"]]


# --- perfil e lugares ----------------------------------------------------------

def test_profile_defaults_and_keyword_nature():
    plain = npc_sim.profile_of(_card("a", "Ana"))
    assert plain["traits"] == {name: 50 for name in npc_sim.TRAITS}
    assert (plain["desires"], plain["home"], plain["work"]) == ([], "", "")
    assert plain["nature"]["death"] == "mortal"
    vamp = npc_sim.profile_of(_card("v", "Vlad", {"race": "Vampiro"}))
    assert vamp["nature"]["needs"]["sede"] == {"replaced_by": "sangue"}


def test_profile_clamps_traits_and_cleans_desires():
    sheet = {"life_profile": {
        "traits": {"impulsivo": 140, "leal": -5, "inventado": 3},
        "desires": [{"kind": "Vingança", "target": "b", "intensity": 300, "progress": 20},
                    {"kind": "voar"}, {"kind": "fama"}, {"kind": "fe"}, {"kind": "amor"}],
    }}
    profile = npc_sim.profile_of(_card("a", "Ana", sheet))
    assert profile["traits"]["impulsivo"] == 100 and profile["traits"]["leal"] == 0
    assert "inventado" not in profile["traits"]
    assert [d["kind"] for d in profile["desires"]] == ["vinganca", "fama", "fe"]
    assert profile["desires"][0]["intensity"] == 100 and profile["desires"][0]["progress"] == 20


def test_assign_places_profile_then_profession_then_first_home():
    locs = [_loc("c1", "Casa Velha"), _loc("c2", "Casa de Bia"), _loc("q", "Quartel"),
            _loc("t", "Taverna do Porto")]
    cards = [
        _card("a", "Ana", {"life_profile": {"home": "c2", "work": "t"}}),
        _card("b", "Bia", {"profession": "guarda"}),
        _card("c", "Caio", {}),
    ]
    life = {"npcs": {}}
    npc_sim.assign_places(life, cards, locs)
    npcs = life["npcs"]
    assert (npcs["a"]["home"], npcs["a"]["work"]) == ("c2", "t")
    assert (npcs["b"]["home"], npcs["b"]["work"]) == ("c2", "q")  # a casa com o nome dela
    assert (npcs["c"]["home"], npcs["c"]["work"]) == ("c1", "")
    bare = {"npcs": {}}
    npc_sim.assign_places(bare, cards, [])
    assert (bare["npcs"]["b"]["home"], bare["npcs"]["b"]["work"]) == ("", "")


# --- ação por utilidade ----------------------------------------------------------

_TOWN = [_loc("casa", "Casa de Tomás"), _loc("forja", "Forja"), _loc("tav", "Taverna do Porto"),
         _loc("praca", "Praça Central")]


def test_hungry_npc_goes_to_eat():
    cards = [_card("n1", "Tomás", {"profession": "ferreiro"})]
    st = _state(minute=600)
    _step(st, cards, _TOWN)
    rec = st["life"]["npcs"]["n1"]
    assert (rec["activity"], rec["place"], rec["place_name"]) == ("work", "forja", "Forja")
    st = _state(minute=600)
    st["life"]["npcs"]["n1"] = {"needs": {"fome": 5}}
    _step(st, cards, _TOWN)
    rec = st["life"]["npcs"]["n1"]
    assert rec["activity"] == "eat" and rec["place"] in ("casa", "tav")
    assert rec["needs"]["fome"] > 50


def test_night_means_sleeping_at_home():
    st = _state(minute=23 * 60)
    _step(st, [_card("n1", "Tomás", {"profession": "ferreiro"})], _TOWN)
    rec = st["life"]["npcs"]["n1"]
    assert (rec["activity"], rec["place"]) == ("sleep", "casa")


def test_rain_pulls_to_a_covered_place():
    cards = [_card("n1", "Tomás")]
    dry = _state(minute=18 * 60, weather="limpo")
    _step(dry, cards, _TOWN)
    assert dry["life"]["npcs"]["n1"]["place"] == "praca"
    wet = _state(minute=18 * 60, weather="chuva")
    _step(wet, cards, _TOWN)
    rec = wet["life"]["npcs"]["n1"]
    assert rec["place"] == "tav" and rec["activity"] == "social"


def test_vampire_is_not_fed_by_water():
    cards = [_card("v", "Vlad", {"race": "Vampiro"})]
    st = _state(minute=20 * 60)
    st["life"]["npcs"]["v"] = {"needs": {"sede": 5}}
    _step(st, cards, _TOWN)
    rec = st["life"]["npcs"]["v"]
    assert rec["activity"] == "feed" and rec["place"] != "casa"
    assert rec["needs"]["sede"] > 5 and rec["needs"]["fome"] == 100


def test_pinned_npc_does_not_move_nor_die():
    cards = [_card("n1", "Tomás", {"profession": "ferreiro"})]
    st = _state(minute=600, world={"scarcity": "fome"})
    st["life"]["npcs"]["n1"] = {"place": "praca", "place_name": "Praça Central", "activity": "social",
                                "needs": {"sede": 0}, "deprivation": {"sede": 100}}
    result = _step(st, cards, _TOWN, pinned={"n1"})
    rec = st["life"]["npcs"]["n1"]
    assert (rec["place"], rec["activity"]) == ("praca", "social")
    assert result["deaths"] == []
    # Na cena o corpo fica com a história: nada vence enquanto está preso.
    assert (rec["needs"]["fome"], rec["deprivation"]["sede"]) == (80, 100)
    st["life"]["npcs"]["n1"]["pinned_until"] = _now(st) + 120
    _step(st, cards, _TOWN)
    assert st["life"]["npcs"]["n1"]["place"] == "praca"


# --- encontros e relações ----------------------------------------------------------

def test_anger_can_turn_into_a_fight():
    a = _card("a", "Rui", {"profession": "guarda",
                           "life_profile": {"traits": {"impulsivo": 95, "empatico": 10}},
                           "feelings": [_feel("raiva", 95, "b")],
                           "relations": {"b": {"trust": 5, "fear": 0, "affinity": 5}}})
    b = _card("b", "Gil", {"profession": "guarda", "relations": {"a": {"trust": 20, "affinity": 20}}})
    st = _state(minute=9 * 60)
    results = _run(st, [a, b], [_loc("q", "Quartel da Guarda")], 8)
    assert "briga" in _kinds(results)
    fight = next(e for r in results for e in r["events"] if e["kind"] == "briga")
    assert set(fight["actors"]) == {"a", "b"} and fight["place"] == "q"
    deltas = [x for r in results for x in r["relations"] if {x["a"], x["b"]} == {"a", "b"}]
    assert any(x["affinity"] < 0 and x["trust"] < 0 for x in deltas)


def test_affinity_and_passion_become_romance():
    a = _card("a", "Lia", {"life_profile": {"traits": {"sociavel": 80}},
                           "feelings": [_feel("paixao", 70, "b")],
                           "relations": {"b": {"affinity": 85, "trust": 70}}})
    b = _card("b", "Davi", {"life_profile": {"traits": {"sociavel": 80}},
                            "relations": {"a": {"affinity": 80, "trust": 70}}})
    st = _state(minute=18 * 60, weather="limpo")
    results = _run(st, [a, b], _TOWN, 4)
    assert _kinds(results).count("romance") == 1  # namoro começa uma vez só
    npcs = st["life"]["npcs"]
    assert npcs["a"]["partner"] == "b" and npcs["b"]["partner"] == "a"
    assert any(d["kind"] == "amor" and d["target"] == "b" for d in npcs["a"]["desires"])


def test_relations_go_up_and_down():
    friends = [
        _card("a", "Ana", {"profession": "bardo", "life_profile": {"traits": {"sociavel": 90}},
                           "relations": {"b": {"affinity": 70, "trust": 60}}}),
        _card("b", "Bia", {"profession": "bardo", "life_profile": {"traits": {"sociavel": 90}},
                           "relations": {"a": {"affinity": 70, "trust": 60}}}),
    ]
    st = _state(minute=16 * 60, weather="limpo")
    ups = [x for r in _run(st, friends, _TOWN, 6) for x in r["relations"]]
    assert ups and any(x["affinity"] > 0 for x in ups)
    rivals = [
        _card("c", "Caio", {"profession": "guarda", "life_profile": {"traits": {"impulsivo": 40}},
                            "feelings": [_feel("ressentimento", 70, "d")],
                            "relations": {"d": {"affinity": 10, "trust": 15}}}),
        _card("d", "Davi", {"profession": "guarda", "relations": {"c": {"affinity": 15, "trust": 20}}}),
    ]
    st = _state(minute=8 * 60)  # o turno inteiro dos guardas
    downs = [x for r in _run(st, rivals, [_loc("q", "Quartel")], 10) for x in r["relations"]]
    assert any(x["affinity"] < 0 for x in downs)
    assert all(set(x) == {"a", "b", "trust", "fear", "affinity", "reason"} for x in ups + downs)


# --- desejos --------------------------------------------------------------------

def test_desire_at_100_is_realized():
    sheet = {"life_profile": {"desires": [{"kind": "riqueza", "intensity": 80, "progress": 100,
                                           "origin": "pobreza"}]}}
    st = _state(minute=600)
    result = _step(st, [_card("a", "Ana", sheet)], _TOWN)
    event = next(e for e in result["events"] if e["kind"] == "desejo_realizado")
    assert event["actors"] == ["a"] and event["importance"] >= 3
    assert result["desires"]["a"] == []
    assert {"alegria", "orgulho"} <= {f["kind"] for f in result["feelings"]["a"]}


def test_working_advances_a_wealth_desire():
    sheet = {"profession": "ferreiro",
             "life_profile": {"desires": [{"kind": "riqueza", "intensity": 80, "progress": 10}]}}
    st = _state(minute=600)
    result = _step(st, [_card("a", "Tomás", sheet)], _TOWN)
    assert result["desires"]["a"][0]["progress"] > 10


# --- corpo e morte ----------------------------------------------------------------

def _thirsty(st, *ids):
    for cid in ids:
        st["life"]["npcs"][cid] = {"needs": {"sede": 0}, "deprivation": {"sede": 80}}


def test_death_goes_through_nature():
    cards = [_card("m", "Caio"), _card("i", "Iara", {"race": "Imortal"}),
             _card("f", "Fê", {"inventory": ["Pena de fênix"]})]
    st = _state(minute=600, world={"scarcity": "fome"})  # sem onde beber
    _thirsty(st, "m", "i", "f")
    result = _step(st, cards, [])
    assert result["deaths"] == [{"card_id": "m", "cause": "sede"}]
    assert [item["card_id"] for item in result["revived"]] == ["f"]
    assert any(e["kind"] == "morte" and e["actors"] == ["m"] for e in result["events"])
    assert st["life"]["npcs"]["m"]["status"] == "dead"
    again = _step(st, cards, [])  # morto não age nem morre de novo
    assert again["deaths"] == [] and st["life"]["npcs"]["m"]["activity"] == ""


def test_fight_death_respects_nature(monkeypatch):
    monkeypatch.setattr(npc_sim, "BRIGA_DEATH_CHANCE", 1.0)
    rage = {"impulsivo": 95, "empatico": 5, "corajoso": 90}
    a = _card("a", "Rui", {"profession": "guarda", "life_profile": {"traits": rage},
                           "feelings": [_feel("raiva", 95, "b")], "relations": {"b": {"trust": 0}}})
    b = _card("b", "Gil", {"profession": "guarda", "race": "Imortal", "life_profile": {"traits": rage},
                           "feelings": [_feel("raiva", 95, "a")], "relations": {"a": {"trust": 0}}})
    st = _state(minute=9 * 60)
    results = _run(st, [a, b], [_loc("q", "Quartel")], 8)
    assert "briga" in _kinds(results)
    deaths = [d for r in results for d in r["deaths"]]
    assert all(d == {"card_id": "a", "cause": "briga"} for d in deaths)


def test_offscreen_deaths_can_be_turned_off():
    st = _state(minute=600, world={"scarcity": "fome", "life": {"offscreen_deaths": False}})
    _thirsty(st, "m")
    assert _step(st, [_card("m", "Caio")], [])["deaths"] == []


def test_world_without_life_does_nothing():
    st = _state(minute=600, world={"life": {"enabled": False}})
    assert _step(st, [_card("m", "Caio")], [])["events"] == [] and st["life"]["npcs"] == {}


def test_survival_off_freezes_needs():
    st = _state(minute=600, world={"survival": {"enabled": False}})
    _step(st, [_card("m", "Caio")], [])
    assert st["life"]["npcs"]["m"]["needs"]["fome"] == 80


# --- escala, isolamento e desempenho -------------------------------------------------

def test_only_40_most_recent_are_active():
    cards = [_card(f"n{i:02d}", f"NPC {i}", {"life": {"last_tick": f"2026-12-09T10:{i:02d}:00"}})
             for i in range(45)]
    st = _state(minute=600)
    _step(st, cards, _TOWN)
    npcs = st["life"]["npcs"]
    dormant = {cid for cid, rec in npcs.items() if rec["dormant"]}
    assert dormant == {f"n{i:02d}" for i in range(5)}
    assert all(npcs[cid]["needs"]["fome"] == 80 for cid in dormant)
    assert sum(1 for rec in npcs.values() if not rec["dormant"]) == npc_sim.MAX_ACTIVE


def test_step_does_not_write_sheets_and_is_deterministic():
    cards = [_card("a", "Ana", {"profession": "bardo"}), _card("b", "Bia", {"profession": "bardo"})]
    frozen = copy.deepcopy(cards)
    one, two = _state(minute=17 * 60), _state(minute=17 * 60)
    first = _run(one, cards, _TOWN, 6, seed=3)
    second = _run(two, cards, _TOWN, 6, seed=3)
    assert cards == frozen
    assert first == second and one["life"] == two["life"]


def test_apply_to_cards_lets_the_next_slice_see_the_result():
    cards = [_card("a", "Ana"), _card("b", "Bia")]
    result = {"feelings": {"a": [{"kind": "raiva", "intensity": 40, "toward": "b", "cause": "briga"}]},
              "relations": [{"a": "a", "b": "b", "trust": -5, "fear": 2, "affinity": -6, "reason": "briga"}],
              "deaths": [{"card_id": "b", "cause": "briga"}]}
    out = npc_sim.apply_to_cards(cards, result, 100)
    sheet_a, sheet_b = (json.loads(card["sheet"]) for card in out)
    assert sheet_a["feelings"][0]["kind"] == "raiva" and sheet_a["feelings"][0]["toward"] == "b"
    assert sheet_a["relations"]["b"]["affinity"] == 24 and sheet_a["relations"]["b"]["trust"] == 35
    assert sheet_b["status"] == "dead"
    assert json.loads(cards[0]["sheet"]) == {}


def test_24_hours_with_40_npcs_is_fast():
    professions = ["guarda", "taverneiro", "ferreiro", "mercador", "sacerdote", "bardo", "", ""]
    locs = [_loc("h1", "Casa Grande"), _loc("h2", "Cabana"), _loc("t", "Taverna"), _loc("p", "Praça"),
            _loc("m", "Mercado"), _loc("q", "Quartel"), _loc("f", "Forja"), _loc("tp", "Templo")]
    cards = []
    for i in range(40):
        other = f"n{(i + 1) % 40}"
        cards.append(_card(f"n{i}", f"NPC {i}", {
            "profession": professions[i % len(professions)],
            "life_profile": {"traits": {"sociavel": (i * 13) % 100, "impulsivo": (i * 29) % 100},
                             "desires": [{"kind": "riqueza", "intensity": 60}]},
            "feelings": [_feel("raiva" if i % 3 else "paixao", 60, other)],
            "relations": {other: {"affinity": (i * 17) % 100, "trust": (i * 7) % 100}},
        }))
    st = _state(minute=0)
    # Tempo de CPU deste processo: outros testes rodando na máquina não contam.
    start = time.process_time()
    _run(st, cards, locs, 24)
    elapsed = time.process_time() - start
    assert elapsed < 0.5, f"24 horas levaram {elapsed:.3f}s"
    assert len(st["life"]["events"]) <= 300
    assert sum(1 for rec in st["life"]["npcs"].values() if not rec["dormant"]) == 40


def test_week_long_world_keeps_its_invariants():
    """Spec 8: 8 NPCs, 4 lugares, 7 dias, com o resultado aplicado nas fichas a cada fatia."""
    locs = [_loc("h", "Casa Grande"), _loc("t", "Taverna"), _loc("p", "Praça"), _loc("c", "Caverna Escura")]
    professions = ["guarda", "taverneiro", "ferreiro", "mercador", "sacerdote", "bardo", "", ""]
    wishes = ["riqueza", "amor", "vinganca", "fe", "fama", "pertencer", "status", "conhecimento"]
    cards = []
    for i in range(8):
        other = f"n{(i + 1) % 8}"
        cards.append(_card(f"n{i}", f"NPC {i}", {
            "profession": professions[i],
            "life_profile": {"traits": {"sociavel": (i * 23) % 100, "impulsivo": (i * 37) % 100,
                                        "empatico": (i * 53) % 100, "corajoso": (i * 31) % 100},
                             "desires": [{"kind": wishes[i], "target": other, "intensity": 70}]},
            "feelings": [_feel("raiva" if i % 2 else "paixao", 70, other)],
            "relations": {other: {"affinity": (i * 29) % 100, "trust": (i * 13) % 100}},
        }))
    st = _state(minute=0)
    st["life"]["npcs"]["n7"] = {"place": "p", "place_name": "Praça"}
    rng = random.Random(5)
    dead: set[str] = set()
    start = time.process_time()
    for _ in range(24 * 7):
        life, now = st["life"], _now(st)
        result = npc_sim.step(st, cards=cards, locations=locs, slice_min=60, hour=life["minute"] // 60,
                              now=now, rng=rng, pinned={"n7"})
        assert not any(set(e["actors"][:1]) & dead for e in result["events"])  # morto não age
        dead |= {d["card_id"] for d in result["deaths"]}
        cards = npc_sim.apply_to_cards(cards, result, now)
        life["minute"] += 60
        if life["minute"] >= 1440:
            life["minute"] -= 1440
            life["day"] += 1
    assert time.process_time() - start < 7 * 24 * 0.05  # meta: 50 ms por hora de jogo
    life = st["life"]
    assert len(life["events"]) <= 300
    assert (life["npcs"]["n7"]["place"], life["npcs"]["n7"]["needs"]["fome"]) == ("p", 80)
    for rec in life["npcs"].values():
        assert all(0 <= value <= 100 for value in rec["needs"].values())
        assert all(0 <= wish["progress"] <= 100 for wish in rec["desires"])
    for card in cards:
        for rel in json.loads(card["sheet"]).get("relations", {}).values():
            assert all(0 <= rel.get(key, 0) <= 100 for key in ("trust", "fear", "affinity"))


# --- revisão: memória, grupo, preso, ferido e relações ------------------------------

def test_parse_cache_keeps_one_version_per_card():
    npc_sim._PARSED.clear()
    npc_sim._NEXT.clear()
    npc_sim._AGENDA.clear()
    cards = [_card("ca", "Ana", {"profession": "bardo"}), _card("cb", "Bia", {"profession": "bardo"}),
             _card("cc", "Caio", {"profession": "ferreiro"})]
    st = _state(minute=8 * 60)
    rng = random.Random(4)
    for index in range(50):
        life, now = st["life"], _now(st)
        result = npc_sim.step(st, cards=cards, locations=_TOWN, slice_min=60, hour=life["minute"] // 60,
                              now=now, rng=rng, pinned=set())
        # A ficha muda a cada fatia (sentimento novo): a versão velha sai do cache.
        result["feelings"].setdefault("ca", []).append(
            {"kind": "alegria", "intensity": 10 + index, "toward": None, "cause": f"fatia {index}"})
        cards = npc_sim.apply_to_cards(cards, result, now)
        life["minute"] += 60
        if life["minute"] >= 1440:
            life["minute"] -= 1440
            life["day"] += 1
    assert sorted(npc_sim._PARSED) == ["ca", "cb", "cc"]
    assert len(npc_sim._NEXT) <= 256 and len(npc_sim._AGENDA) <= 256
    for _ in range(300):  # dias novos sem fim não crescem o cache da agenda
        npc_sim._agenda_next("bardo", 10 + _, 600)
    assert len(npc_sim._NEXT) <= 256


def test_party_member_does_not_move_nor_die_offscreen():
    cards = [_card("m", "Bram", {"profession": "ferreiro"})]
    st = _state(minute=600, world={"scarcity": "fome"})
    st["party"] = {"m": {"name": "Bram", "card_id": "m", "band": "normal", "down": False}}
    st["life"]["npcs"]["m"] = {"place": "praca", "place_name": "Praça Central", "activity": "social",
                               "needs": {"sede": 0}, "deprivation": {"sede": 100}}
    for _ in range(3):
        result = _step(st, cards, _TOWN)
        assert result["deaths"] == []
    rec = st["life"]["npcs"]["m"]
    assert (rec["place"], rec["activity"]) == ("praca", "social")
    assert "party" in st and set(st) >= {"life", "party"}
    plain = _state(minute=600)
    _step(plain, cards, _TOWN)
    assert "party" not in plain  # ler o grupo não cria a chave


def test_prisoner_does_not_die_of_thirst():
    cards = [_card("p", "Rui", {"status": "imprisoned"})]
    st = _state(minute=600, world={"scarcity": "fome"})
    st["life"]["npcs"]["p"] = {"needs": {"sede": 10, "fome": 10}}
    results = _run(st, cards, _TOWN, 24 * 5)
    assert not any(r["deaths"] for r in results)
    rec = st["life"]["npcs"]["p"]
    assert rec["needs"]["sede"] >= 30 and rec["needs"]["fome"] >= 30
    assert rec["deprivation"]["sede"] == 0 and rec["activity"] == "rest"


def test_injured_rests_at_home_and_does_not_fight(monkeypatch):
    rage = {"impulsivo": 95, "empatico": 5, "corajoso": 90}
    a = _card("a", "Rui", {"profession": "guarda", "status": "injured", "life_profile": {"traits": rage},
                           "feelings": [_feel("raiva", 95, "b")], "relations": {"b": {"trust": 0}}})
    b = _card("b", "Gil", {"profession": "guarda", "life_profile": {"traits": rage},
                           "feelings": [_feel("raiva", 95, "a")], "relations": {"a": {"trust": 0}}})
    town = [_loc("casa", "Casa de Rui"), _loc("q", "Quartel")]
    st = _state(minute=9 * 60)
    st["life"]["npcs"]["b"] = {"place": "casa", "place_name": "Casa de Rui"}
    monkeypatch.setattr(npc_sim, "_choose", lambda npc, *_a, **_k: ("social", npc.home, "visita"))
    results = _run(st, [a, b], town, 8)
    assert "briga" not in _kinds(results)
    rec = st["life"]["npcs"]["a"]
    assert rec["place"] == "casa" and rec["activity"] in ("rest", "eat", "drink", "sleep")
    monkeypatch.undo()
    st = _state(minute=10 * 60)
    _step(st, [a], town)
    rec = st["life"]["npcs"]["a"]
    assert (rec["place"], rec["activity"]) == ("casa", "rest")


def test_small_talk_does_not_grow_relation_history(monkeypatch):
    monkeypatch.setattr(npc_sim, "_pick_meet", lambda a, b, view, place, ctx: ("conversa", a, b))
    monkeypatch.setattr(npc_sim, "MEET_CHANCE", 5.0)
    social = {"life_profile": {"traits": {"sociavel": 90}}, "profession": "bardo"}
    cards = [_card("a", "Ana", social), _card("b", "Bia", social)]
    st = _state(minute=18 * 60, weather="limpo")
    results = _run(st, cards, _TOWN, 3)
    talks = [item for r in results for item in r["relations"]]
    assert talks and all(item["reason"] == "" for item in talks)
    out = cards
    for result in results:
        out = npc_sim.apply_to_cards(out, result, 0)
    sheet = json.loads(out[0]["sheet"])
    assert sheet["relations"]["b"]["affinity"] > 30 and sheet["relations"]["b"]["history"] == []


def test_apply_to_cards_keeps_the_16_strongest_npc_relations_and_the_player():
    relations = {f"n{i}": {"trust": 40, "fear": 10, "affinity": 50 + i} for i in range(30)}
    relations["hero"] = {"trust": 0, "fear": 0, "affinity": 50}
    cards = [_card("a", "Ana", {"relations": relations}),
             {**_card("hero", "Lia"), "player_username": "lia"}]
    result = {"relations": [{"a": "a", "b": "n0", "trust": 1, "fear": 0, "affinity": 0, "reason": ""}]}
    out = npc_sim.apply_to_cards(cards, result, 0)
    kept = json.loads(out[0]["sheet"])["relations"]
    assert "hero" in kept
    others = [key for key in kept if key != "hero"]
    assert len(others) == 16
    assert set(others) == {f"n{i}" for i in range(14, 30)}
