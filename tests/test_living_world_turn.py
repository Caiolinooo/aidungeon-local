"""Mundo vivo pelo turno real, revisão: comer e beber possíveis e gastos, falha do
narrador, fim narrado por Continuar, retry, mesa com vários jogadores, morte de NPC
em combate, fotos enxutas e boatos."""

from __future__ import annotations

import json

import pytest

from app import db, game_engine
from app.errors import GameError
from app.sim import intent, life, packs, rules, state

from conftest import add_action, make_adventure, make_llm_transport

HERO = "hero"
STATS = {"str": 12, "dex": 12, "con": 12, "int": 10, "wis": 10, "cha": 10}
WAIT = "Espero 12 horas sem beber nada"


def _adv(*, pack: str = "", sheet: dict | None = None, sede: int = 20, fome: int = 80, ui: dict | None = None,
         third: bool = False, places=(), deprivation: float = 0, minute: int = 600) -> dict:
    adv = make_adventure(title="Estrada", owner=HERO, third_person=third)
    add_action(adv["id"], 0, "start", "A estrada segue entre as colinas.")
    sim = state.empty()
    life.enable(sim, 5)
    sim["life"]["minute"] = minute
    if pack:
        sim["pack"] = pack
        rules.ensure_actor(sim, packs.load_pack(pack), HERO, "Nara", STATS)
    actor = sim["actors"].setdefault(HERO, {"name": "Nara"})
    actor["needs"] = {**{key: 80 for key in life.NEEDS}, "sede": sede, "fome": fome}
    actor["deprivation"] = {"fome": 0, "sede": deprivation, "energia": 0}
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
        card = db.insert_card(conn, adv["id"], type="character", title="Nara", sheet=json.dumps(sheet or {}),
                              player_username=HERO)
        for title, kind, entry in places:
            db.insert_card(conn, adv["id"], type="location", title=title, entry=entry,
                           sheet=json.dumps({"place_kind": kind}))
        if ui is not None:
            db.update_adventure_ui_state(conn, adv["id"], ui)
    return {**adv, "card_id": card["id"]}


def _turn(adventure_id: str, text: str, narration: str = "O tempo passa.", *, type_: str = "do",
          user: str = HERO, capture: list | None = None, transport=None) -> list[dict]:
    return list(game_engine.handle_action(
        adventure_id, type_, text, user=user,
        transport=transport or make_llm_transport(tokens=(narration,), capture=capture)))


def _continue(adventure_id: str, narration: str = "O tempo passa.", capture: list | None = None) -> list[dict]:
    return list(game_engine.handle_continue(
        adventure_id, transport=make_llm_transport(tokens=(narration,), capture=capture)))


def _sim(adventure_id: str) -> dict:
    with db.session() as conn:
        return db.get_adventure(conn, adventure_id)["sim_state"]


def _adventure(adventure_id: str) -> dict:
    with db.session() as conn:
        return db.get_adventure(conn, adventure_id)


def _sheet(adventure_id: str, card_id: str) -> dict:
    with db.session() as conn:
        return json.loads(db.get_card(conn, adventure_id, card_id)["sheet"] or "{}")


def _names(events: list[dict]) -> list[str]:
    return [event["event"] for event in events]


def _intent(monkeypatch, **raw) -> None:
    monkeypatch.setattr("app.sim.intent.classify", lambda *_a, **_k: intent.normalize(raw))


def _stream_text(capture: list) -> str:
    streamed = [call for call in capture if call.get("stream")]
    return json.dumps(streamed[-1]["messages"], ensure_ascii=False) if streamed else ""


# --- 4: comer e beber possíveis -----------------------------------------------

def test_panel_canteen_quenches_thirst_without_rules_or_place(tmp_db):
    adv = _adv(ui={"inventory": [{"name": "Cantil de água", "qty": 1}]})
    assert "done" in _names(_turn(adv["id"], "Bebo a água do meu cantil", "A estrada segue vazia."))
    assert _sim(adv["id"])["actors"][HERO]["needs"]["sede"] > 20
    # O cantil não some: gasta uma carga (3 no primeiro uso).
    assert _adventure(adv["id"])["ui_state"]["inventory"] == [{"name": "Cantil de água", "qty": 1, "charges": 2}]


def test_third_person_narration_of_the_player_drinking_counts(tmp_db):
    adv = _adv(third=True)
    _turn(adv["id"], "Olho em volta", "Nara bebe longamente a água do cantil.")
    assert _sim(adv["id"])["actors"][HERO]["needs"]["sede"] > 20
    other = _adv(third=True)
    _turn(other["id"], "Olho em volta", "Tomás bebe longamente a água do cantil.")
    assert _sim(other["id"])["actors"][HERO]["needs"]["sede"] < 20


def test_tavern_without_rules_serves_water(tmp_db):
    adv = _adv(places=[("Taverna do Javali", "comida_bebida", "Mesas e um balcão de carvalho.")])
    _turn(adv["id"], "Peço uma caneca de água e bebo tudo", "Na Taverna do Javali, a caneca chega gelada.")
    assert _sim(adv["id"])["actors"][HERO]["needs"]["sede"] > 20


def test_d100_drink_without_place_is_confirmed_by_the_narration(tmp_db, monkeypatch):
    _intent(monkeypatch, kind="none", activity="drink", minutes=10)
    adv = _adv(pack="d100", deprivation=0)
    assert "done" in _names(_turn(adv["id"], "Pego o cantil e bebo um pouco", "Você toma um longo gole"))
    actor = _sim(adv["id"])["actors"][HERO]
    assert actor["needs"]["sede"] > 20 and actor["deprivation"]["sede"] == 0
    with db.session() as conn:
        did = [row for row in db.list_actions(conn, adv["id"]) if row["type"] == "do"][-1]
        assert db.get_action_rules(conn, did["id"])["resolution"]["time"]["wanted"] == "drink"


# --- 5: o que se come e se bebe acaba ------------------------------------------

def test_eating_bread_spends_one_from_the_sheet(tmp_db):
    adv = _adv(sheet={"inventory": [{"name": "Pão", "qty": 2}]}, fome=20)
    _turn(adv["id"], "Como o pão", "A estrada segue.")
    assert _sheet(adv["id"], adv["card_id"])["inventory"] == [{"name": "Pão", "qty": 1}]
    assert _sim(adv["id"])["actors"][HERO]["needs"]["fome"] > 20


def test_canteen_runs_dry_and_a_river_fills_it_again(tmp_db):
    desert = ("Deserto Vermelho", "ermo", "Areia e pedra até o horizonte.")
    river = ("Rio Claro", "ermo", "Água corrente entre as pedras.")
    adv = _adv(sheet={"inventory": ["Cantil de água"]}, places=[desert, river])
    for _ in range(3):
        _turn(adv["id"], "Bebo água do cantil", "A areia brilha no Deserto Vermelho.")
    assert _sheet(adv["id"], adv["card_id"])["inventory"] == [{"name": "Cantil de água", "qty": 1, "charges": 0}]
    before = _sim(adv["id"])["actors"][HERO]["needs"]["sede"]
    _turn(adv["id"], "Bebo água do cantil", "A areia brilha no Deserto Vermelho.")
    assert _sim(adv["id"])["actors"][HERO]["needs"]["sede"] < before  # cantil vazio: não bebeu
    _turn(adv["id"], "Bebo água do rio", "No Rio Claro, a água corre fria.")
    assert _sheet(adv["id"], adv["card_id"])["inventory"] == [{"name": "Cantil de água", "qty": 1, "charges": 3}]


# --- 6: narrador falhou depois do motor -----------------------------------------

def test_narrator_failure_after_the_engine_restores_sheets_and_body(tmp_db, monkeypatch):
    _intent(monkeypatch, kind="none", activity="other", minutes=30)
    adv = _adv(pack="d20", sheet={"inventory": ["Pena de fênix"]}, sede=0, deprivation=71.9)
    events = _turn(adv["id"], "Espero sentado na pedra", transport=make_llm_transport(fail="http500"))
    assert "error" in _names(events) and "done" not in _names(events)
    assert _sheet(adv["id"], adv["card_id"])["inventory"] == ["Pena de fênix"]
    sim = _sim(adv["id"])
    assert sim["actors"][HERO]["deprivation"]["sede"] == 71.9
    assert sim.get("ended") is None


# --- 7: fim narrado por Continuar, e depois tudo recusa -----------------------------

def test_continue_narrates_a_death_from_the_hook_then_the_adventure_refuses(tmp_db):
    adv = _adv(sede=0, deprivation=71.9)
    _turn(adv["id"], "Espero 12 horas", "O sol se arrasta.")
    sim = _sim(adv["id"])
    assert sim["ended"]["result"] == "lose" and sim["ended"]["narrated"] is False
    capture: list = []
    assert "done" in _names(_continue(adv["id"], "A areia cobre o corpo.", capture=capture))
    assert "O personagem do jogador morreu" in _stream_text(capture)
    assert _sim(adv["id"])["ended"]["narrated"] is True
    for call in (lambda: _continue(adv["id"]),
                 lambda: _turn(adv["id"], "E então a história segue.", type_="story"),
                 lambda: _turn(adv["id"], "Levanto")):
        with pytest.raises(GameError) as refused:
            call()
        assert (refused.value.status, refused.value.code) == (409, "adventure_ended")
        assert "no Diário" in refused.value.message


# --- 8: retry desfaz o mundo da narração descartada -----------------------------

def test_retry_drops_the_world_of_the_discarded_narration(tmp_db):
    adv = _adv(minute=480)
    _turn(adv["id"], "Olho o mapa", "Na manhã seguinte, partimos.")
    got = _sim(adv["id"])["life"]
    assert (got["day"], got["minute"]) == (2, 480)
    events = list(game_engine.handle_retry(
        adv["id"], transport=make_llm_transport(tokens=("Você olha em volta.",))))
    assert "done" in _names(events)
    got = _sim(adv["id"])["life"]
    assert got["day"] == 1 and 480 < got["minute"] <= 510
    # O retry do retry também parte do começo do turno.
    list(game_engine.handle_retry(adv["id"], transport=make_llm_transport(tokens=("Ao meio-dia, partimos.",))))
    got = _sim(adv["id"])["life"]
    assert (got["day"], got["minute"]) == (1, 720)


# --- 10: mesa com vários jogadores ------------------------------------------------

def _table(owner: str, players: dict[str, dict]) -> dict:
    adv = make_adventure(title="Mesa", owner=owner)
    add_action(adv["id"], 0, "start", "A caravana para no oásis.")
    sim = state.empty()
    life.enable(sim, 5)
    with db.session() as conn:
        for username, sheet in players.items():
            db.insert_card(conn, adv["id"], type="character", title=username.title(), sheet=json.dumps(sheet),
                           player_username=username)
        db.set_sim_state(conn, adv["id"], sim)
    return adv


def test_other_players_get_thirsty_but_never_die_off_turn(tmp_db):
    adv = _table("ana", {"ana": {"race": "deus"}, "bia": {}})
    for _ in range(10):
        assert "done" in _names(_turn(adv["id"], "Espero 10 horas", user="ana"))
    sim = _sim(adv["id"])
    bia = sim["actors"]["bia"]
    assert bia["needs"]["sede"] == 0 and not bia.get("dead")
    assert bia["deprivation"]["sede"] <= 71
    assert sim.get("ended") is None


def test_owner_without_a_character_gets_no_ghost_body(tmp_db):
    adv = _table("dono", {"ana": {}})
    sim = _sim(adv["id"])
    sim["actors"]["ana"] = {"name": "Ana", "needs": {**{key: 80 for key in life.NEEDS}, "sede": 0},
                            "deprivation": {"fome": 0, "sede": 70, "energia": 0}}
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
    for _ in range(20):
        assert "done" in _names(_continue(adv["id"], "Horas depois, nada muda."))
    sim = _sim(adv["id"])
    assert "dono" not in sim["actors"] and "_solo" not in sim["actors"]
    assert sim.get("ended") is None and not sim["actors"]["ana"].get("dead")


# --- 11: NPC morto em combate passa pela natureza ----------------------------------

class _Max:
    def randint(self, _a: int, b: int) -> int:
        return b

    def random(self) -> float:
        return 0.0

    def choice(self, seq):
        return seq[0]


def _arena(monkeypatch, npc: str, sheet: dict) -> dict:
    monkeypatch.setattr("app.sim.rng.gameplay_rng", lambda _state: _Max())
    _intent(monkeypatch, kind="attack", ability="str", target=npc, toughness="weak", weapon="espada", minutes=5)
    adv = _adv(pack="d20", sede=80)
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], type="character", title=npc, sheet=json.dumps(sheet))
    return {**adv, "npc": card["id"]}


def test_vampire_at_zero_hp_does_not_die(tmp_db, monkeypatch):
    adv = _arena(monkeypatch, "Vlad", {"race": "Vampiro"})
    events = _turn(adv["id"], "Ataco Vlad com a espada", "A lâmina corta fundo.")
    rolled = next(event["data"] for event in events if event["event"] == "rules_roll")
    assert _sheet(adv["id"], adv["npc"]).get("status") != "dead"
    assert any("Vlad não pode morrer" in note for note in rolled["notes"])
    foe = _sim(adv["id"])["foes"]["vlad"]
    assert foe["dead"] is False and foe["hp"] >= 1


def test_npc_with_a_phoenix_feather_comes_back_and_loses_it(tmp_db, monkeypatch):
    adv = _arena(monkeypatch, "Bram", {"inventory": ["Pena de fênix"]})
    _turn(adv["id"], "Ataco Bram com a espada", "A lâmina corta fundo.")
    sheet = _sheet(adv["id"], adv["npc"])
    assert sheet.get("status") != "dead" and sheet["inventory"] == []


def test_plain_npc_still_dies_in_combat(tmp_db, monkeypatch):
    adv = _arena(monkeypatch, "Goblin", {})
    _turn(adv["id"], "Ataco Goblin com a espada", "A lâmina corta fundo.")
    assert _sheet(adv["id"], adv["npc"])["status"] == "dead"


# --- 12: sem pacote, nada de antes/depois por turno ------------------------------

def test_turns_without_rules_store_no_before_after(tmp_db):
    adv = _adv(sede=0)
    for index in range(10):
        _turn(adv["id"], f"Olho em volta {index}", "O vento sopra.")
    with db.session() as conn:
        for row in db.list_actions(conn, adv["id"]):
            assert "before" not in (db.get_action_rules(conn, row["id"]) or {}), row["type"]
    assert not any("[Corpo do jogador]" in line for line in _sim(adv["id"]).get("story_queue") or [])


def test_world_turn_without_rules_keeps_a_lean_record(tmp_db):
    adv = _adv()
    sim = _sim(adv["id"])
    sim["triggers"] = [{"id": "t1", "when": {"flag": "nunca"}, "effects": []}]
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
    _turn(adv["id"], "Olho em volta", "O vento sopra.")
    with db.session() as conn:
        did = [row for row in db.list_actions(conn, adv["id"]) if row["type"] == "do"][-1]
        stored = db.get_action_rules(conn, did["id"]) or {}
    assert "before" not in stored and "after" not in stored


# --- 13: o desfazer com pacote devolve NPCs e eventos -----------------------------

def test_rules_turn_undo_restores_npcs_and_events(tmp_db, monkeypatch):
    # Personalidades e encontros usam as IDs e a semente do mundo. Este cenário
    # precisa produzir um evento para exercitar sua remoção durante o desfazer.
    from itertools import count
    ids_do_teste = count(1)
    monkeypatch.setattr(db, "new_id", lambda: f"{next(ids_do_teste):032x}")
    _intent(monkeypatch, kind="none", activity="sleep", minutes=300)
    adv = _adv(pack="d20", sede=80, minute=17 * 60)
    with db.session() as conn:
        db.insert_card(conn, adv["id"], type="location", title="Taverna do Porto", sheet="{}")
        ids = {name: db.insert_card(conn, adv["id"], type="character", title=name, sheet="{}")["id"]
               for name in ("Bia", "Caio")}
        for name, other in (("Bia", "Caio"), ("Caio", "Bia")):
            sheet = {"profession": "taverneiro",
                     "relations": {ids[other]: {"trust": 70, "fear": 0, "affinity": 85}},
                     "feelings": [{"kind": "paixao", "intensity": 80, "toward": ids[other], "since": 0, "updated": 0}]}
            db.update_card(conn, adv["id"], ids[name], {"sheet": json.dumps(sheet)})
    with db.session() as conn:
        configured = db.get_adventure(conn, adv["id"])["sim_state"]
        configured["rng"] = {"seed": 1, "counter": 0}
        db.set_sim_state(conn, adv["id"], configured)
    life_before = _sim(adv["id"])["life"]
    _turn(adv["id"], "Durmo no quarto alugado", "O porto dorme.")
    moved = _sim(adv["id"])["life"]
    assert moved.get("npcs") and moved.get("events")
    with db.session() as conn:
        did = [row for row in db.list_actions(conn, adv["id"]) if row["type"] == "do"][-1]
        stored = db.get_action_rules(conn, did["id"])
    assert "npcs" not in stored["after"]["life"] and "events" not in stored["after"]["life"]
    game_engine.handle_undo(adv["id"])
    back = _sim(adv["id"])["life"]
    assert back.get("npcs") == life_before.get("npcs") and back.get("events") == life_before.get("events")
    assert (back["day"], back["minute"]) == (life_before["day"], life_before["minute"])


# --- 14: volta por efeito vale uma vez ------------------------------------------------

def _until(adventure_id: str, stop, limit: int = 14) -> None:
    for _ in range(limit):
        assert "done" in _names(_turn(adventure_id, WAIT))
        if stop(_sim(adventure_id)):
            return
    raise AssertionError("o mundo não chegou lá")


def test_revive_effect_brings_back_once_then_death_is_final(tmp_db):
    effect = {"summary": "Ressurreição ativa", "target": "Nara", "kind": "blessing"}
    adv = _adv(sede=0, deprivation=60, ui={"world_effects": [effect]})
    _until(adv["id"], lambda sim: any("Volta à vida" in row for row in sim.get("story_queue") or []))
    sim = _sim(adv["id"])
    assert not sim.get("ended") and sim["actors"][HERO]["spent_effects"] == ["ressurreicao ativa"]
    _until(adv["id"], lambda s: bool(s.get("ended")))
    assert _sim(adv["id"])["ended"]["result"] == "lose"


# --- 15: boatos também nos turnos com pacote --------------------------------------------

def test_player_hears_rumors_on_a_rules_turn_without_time_marks(tmp_db):
    adv = _adv(pack="d20", sede=80, places=[("Taverna do Porto", "comida_bebida", "Mesas e um balcão.")])
    with db.session() as conn:
        bia = db.insert_card(conn, adv["id"], type="character", title="Bia", sheet="{}")["id"]
        sim = state.load(db.get_adventure(conn, adv["id"]))
        sim["life"]["events"] = [{"id": "e1", "kind": "briga", "importance": 2, "day": 1, "minute": 500,
                                  "actors": [bia], "witnesses": [bia], "known_by": [bia], "public": False,
                                  "text": "Bia brigou no cais."}]
        db.set_sim_state(conn, adv["id"], sim)
    _turn(adv["id"], "Olá, Bia", "Bia sorri do balcão da Taverna do Porto.", type_="say")
    known = [row.get("id") if isinstance(row, dict) else row for row in _sim(adv["id"])["life"].get("known") or []]
    assert "e1" in known
