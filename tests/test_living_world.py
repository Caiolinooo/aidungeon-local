"""Mundo vivo de ponta a ponta pelo turno real: corpo, morte com exceções, NPCs fora de cena e desfazer."""

from __future__ import annotations

import json

import pytest

from app import db, game_engine
from app.errors import GameError
from app.sim import packs, rules, state

from conftest import add_action, make_adventure, make_llm_transport

HERO = "hero"
WAIT = "Espero 12 horas sem beber nada"


def _adventure(sheet: dict | None = None, world: dict | None = None) -> dict:
    adv = make_adventure(title="Deserto", owner=HERO)
    add_action(adv["id"], 0, "start", "O sol racha a terra do deserto.")
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], type="character", title="Nara",
                              sheet=json.dumps(sheet or {}), player_username=HERO)
        if world is not None:
            sim = state.empty()
            sim["world"] = world
            db.set_sim_state(conn, adv["id"], sim)
    return {**adv, "card_id": card["id"]}


def _events(adventure_id: str, text: str, narration: str = "O tempo passa devagar.",
            capture: list | None = None, user: str = HERO) -> list[dict]:
    return list(game_engine.handle_action(
        adventure_id, "do", text, user=user,
        transport=make_llm_transport(tokens=(narration,), capture=capture)))


def _sim(adventure_id: str) -> dict:
    with db.session() as conn:
        return db.get_adventure(conn, adventure_id)["sim_state"]


def _sheet(adventure_id: str, card_id: str) -> dict:
    with db.session() as conn:
        return json.loads(db.get_card(conn, adventure_id, card_id)["sheet"] or "{}")


def _wait_until(adventure_id: str, stop, limit: int = 12) -> int:
    for turn in range(1, limit + 1):
        names = [event["event"] for event in _events(adventure_id, WAIT)]
        assert "done" in names, names
        if stop(_sim(adventure_id)):
            return turn
    raise AssertionError("o mundo não chegou lá")


def _stream_text(capture: list) -> str:
    streamed = [call for call in capture if call.get("stream")]
    return json.dumps(streamed[-1]["messages"], ensure_ascii=False) if streamed else ""


# (a) sem regras, três dias sem beber matam e a aventura acaba em derrota.
def test_thirst_kills_and_ends_the_adventure_without_rules(tmp_db):
    adv = _adventure()
    _wait_until(adv["id"], lambda sim: bool(sim.get("ended")))
    sim = _sim(adv["id"])
    assert sim["ended"]["result"] == "lose"
    actor = sim["actors"][HERO]
    assert actor["dead"] is True and "hp" not in actor
    assert _sheet(adv["id"], adv["card_id"])["status"] == "dead"
    # O turno seguinte narra o fim; depois, a aventura recusa.
    capture: list = []
    names = [event["event"] for event in _events(adv["id"], "Tento me levantar", capture=capture)]
    assert "done" in names
    assert "Narre a morte sem reverter" in _stream_text(capture)
    # Depois do fim narrado, a aventura recusa antes de gravar a ação (409).
    with pytest.raises(GameError) as refused:
        _events(adv["id"], "Tento de novo")
    assert (refused.value.status, refused.value.code) == (409, "adventure_ended")


# (b) vampiro, deus e anel da imortalidade não morrem de sede.
@pytest.mark.parametrize("sheet", [
    {"race": "vampiro"},
    {"class": "deus da guerra"},
    {"inventory": ["Anel de imortalidade"]},
], ids=["vampiro", "deus", "anel"])
def test_immortals_do_not_die_of_thirst(tmp_db, sheet):
    adv = _adventure(sheet)
    for _ in range(10):
        _events(adv["id"], WAIT)
    sim = _sim(adv["id"])
    assert not sim.get("ended")
    assert not sim["actors"][HERO].get("dead")
    assert _sheet(adv["id"], adv["card_id"]).get("status") != "dead"


def test_immortal_saved_from_thirst_reaches_the_narrator(tmp_db):
    adv = _adventure({"inventory": ["Anel de imortalidade"]})
    _wait_until(adv["id"], lambda sim: any("não pode morrer" in row for row in sim.get("story_queue") or []))
    capture: list = []
    _events(adv["id"], "Olho o horizonte", capture=capture)
    assert "não pode morrer: Anel de imortalidade" in _stream_text(capture)


# (c) a pena de fênix traz de volta uma vez e some do inventário.
def test_phoenix_feather_brings_the_player_back_once(tmp_db):
    adv = _adventure({"inventory": ["Pena de fênix"]})
    _wait_until(adv["id"], lambda sim: any("Volta à vida" in row for row in sim.get("story_queue") or []))
    sim = _sim(adv["id"])
    assert not sim.get("ended")
    actor = sim["actors"][HERO]
    assert not actor.get("dead") and actor["needs"]["sede"] >= 50
    assert actor["deprivation"]["sede"] == 0
    assert _sheet(adv["id"], adv["card_id"])["inventory"] == []
    with db.session() as conn:
        said = [row for row in db.list_actions(conn, adv["id"]) if row["type"] == "do"][-1]
        labels = [row["label"] for row in said["rules"]["effects"]]
    assert "Voltou à vida" in labels
    # Sem a pena, a próxima vez é para sempre.
    _wait_until(adv["id"], lambda s: bool(s.get("ended")), limit=14)
    assert _sim(adv["id"])["ended"]["result"] == "lose"


# (d) o mundo com volta própria não encerra a aventura.
def test_world_without_permadeath_keeps_its_own_return(tmp_db):
    world = {"death": {"permadeath": False, "instructions": "Você acorda no templo, sem o ouro."}}
    adv = _adventure(world=world)
    _wait_until(adv["id"], lambda sim: any(row.startswith("[Queda]") for row in sim.get("story_queue") or []))
    sim = _sim(adv["id"])
    assert not sim.get("ended")
    assert "acorda no templo" in " ".join(sim["story_queue"])
    actor = sim["actors"][HERO]
    assert not actor.get("dead") and actor["deprivation"]["sede"] == 0


# (e) uma noite de sono: NPCs no mesmo lugar se encontram e as fichas mudam. (f) desfazer volta tudo.
def _tavern() -> dict:
    adv = make_adventure(title="Porto", owner=HERO)
    add_action(adv["id"], 0, "start", "A noite cai sobre o porto.")
    sim = state.empty()
    sim["rng"] = {"seed": 7, "counter": 0}
    sim["life"] = {"enabled": False, "world_on": True, "day": 1, "minute": 17 * 60, "wage_per_hour": 5,
                   "npcs": {}, "relations": {}, "relations_day": {}}
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
        db.insert_card(conn, adv["id"], type="character", title="Nara", sheet="{}", player_username=HERO)
        db.insert_card(conn, adv["id"], type="location", title="Taverna do Porto", sheet="{}")
        ids = {}
        for name, other in (("Bia", "Caio"), ("Caio", "Bia")):
            ids[name] = db.insert_card(conn, adv["id"], type="character", title=name, sheet="{}")["id"]
        for name, other in (("Bia", "Caio"), ("Caio", "Bia")):
            sheet = {"profession": "taverneiro",
                     "relations": {ids[other]: {"trust": 70, "fear": 0, "affinity": 85}},
                     "feelings": [{"kind": "paixao", "intensity": 80, "toward": ids[other],
                                   "since": 0, "updated": 0}]}
            db.update_card(conn, adv["id"], ids[name], {"sheet": json.dumps(sheet)})
    return {**adv, "ids": ids}


def _cards(adventure_id: str) -> dict:
    with db.session() as conn:
        return {card["id"]: card["sheet"] for card in db.list_cards(conn, adventure_id)}


def test_a_night_of_sleep_lives_offscreen_and_undo_restores_it(tmp_db):
    adv = _tavern()
    sim_before = _sim(adv["id"])
    cards_before = _cards(adv["id"])
    data = [event for event in _events(adv["id"], "Durmo 8 horas no quarto alugado",
                                       narration="Você dorme pesado até o amanhecer.")
            if event["event"] == "done"]
    assert data
    sim = _sim(adv["id"])
    ids = set(adv["ids"].values())
    events = sim["life"].get("events") or []
    assert any(set(row["actors"]) == ids for row in events), events
    bia = json.loads(_cards(adv["id"])[adv["ids"]["Bia"]])
    assert bia["relations"][adv["ids"]["Caio"]] != {"trust": 70, "fear": 0, "affinity": 85}
    # O corpo do jogador dormiu: energia cheia, sede mais baixa.
    actor = sim["actors"][HERO]
    assert actor["needs"]["energia"] == 100 and actor["needs"]["sede"] < 80
    # (f) desfazer devolve o estado e as fichas de antes do turno.
    game_engine.handle_undo(adv["id"])
    assert _sim(adv["id"]) == sim_before
    assert _cards(adv["id"]) == cards_before


# (g) com pacote d20: 0 PV com a morte padrão encerra; com o anel, sobrevive.
class _Max:
    """d20 sempre 20: o golpe do inimigo é crítico."""

    def randint(self, _a: int, b: int) -> int:
        return b

    def random(self) -> float:
        return 0.0

    def choice(self, seq):
        return seq[0]


def _d20(monkeypatch, inventory: list | None = None) -> dict:
    monkeypatch.setattr("app.sim.rng.gameplay_rng", lambda _state: _Max())
    adv = make_adventure(title="Arena", owner=HERO)
    add_action(adv["id"], 0, "start", "O ogro avança pela arena.")
    sim = state.empty()
    sim["pack"] = "d20"
    actor = rules.ensure_actor(sim, packs.load_pack("d20"), HERO, "Aldric",
                               {"str": 12, "dex": 12, "con": 12, "int": 10, "wis": 10, "cha": 10})
    actor["hp"] = 1
    if inventory:
        actor["inventory"] = inventory
    sim["foes"] = {"ogro": {"name": "Ogro", "hp": 40, "hp_max": 40, "atk": 12, "ac": 10, "dmg": "2d6",
                            "toughness": "normal", "engaged_until": 5}}
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
    return adv


def _say(adventure_id: str, capture: list) -> dict:
    events = list(game_engine.handle_action(
        adventure_id, "say", "Venha, ogro!", user=HERO,
        transport=make_llm_transport(tokens=("O ogro ruge.",), capture=capture)))
    return next(event["data"] for event in events if event["event"] == "rules_roll")


def test_d20_fall_with_default_permadeath_ends_the_adventure(tmp_db, monkeypatch):
    adv = _d20(monkeypatch)
    capture: list = []
    rolled = _say(adv["id"], capture)
    # A queda abre a contagem de "Morrendo": a morte só vem se ninguém socorrer em 3 turnos.
    sim = _sim(adv["id"])
    assert not sim.get("ended") and sim["actors"][HERO]["dying"]["turns"] == 3
    assert "Morrendo" in [row["label"] for row in rolled["effects"]]
    for _ in range(3):
        rolled = _say(adv["id"], capture)
    sim = _sim(adv["id"])
    assert sim["ended"]["result"] == "lose" and sim["actors"][HERO]["dead"] is True
    assert "Narre a morte sem reverter" in _stream_text(capture)
    assert {"ended", "death"} <= {row["kind"] for row in rolled["effects"]}


def test_d20_fall_with_the_ring_survives(tmp_db, monkeypatch):
    adv = _d20(monkeypatch, [{"name": "Anel de imortalidade", "qty": 1}])
    capture: list = []
    rolled = _say(adv["id"], capture)
    sim = _sim(adv["id"])
    actor = sim["actors"][HERO]
    assert not sim.get("ended") and not actor.get("dead") and not actor.get("down")
    assert actor["hp"] == 1
    assert "não pode morrer: Anel de imortalidade" in _stream_text(capture)
    assert "Não pode morrer" in [row["label"] for row in rolled["effects"]]


# Morte narrada: a crônica marca o card do jogador como morto; a natureza decide.
def _narrated_death(adv: dict) -> None:
    from app import npc_chronicle
    payload = {"characters": [{"name": "Nara", "status": "dead",
                               "facts": ["Nara caiu do penhasco e morreu na queda."]}]}
    with db.session() as conn:
        result = npc_chronicle.apply_chronicle(conn, adv["id"], payload, "")
    assert result["player_deaths"][0]["card_id"] == adv["card_id"]
    npc_chronicle.settle_player_deaths(adv["id"], result["player_deaths"], None)


def test_narrated_death_ends_a_mortal_player(tmp_db):
    adv = _adventure()
    _narrated_death(adv)
    sim = _sim(adv["id"])
    assert sim["ended"]["result"] == "lose" and sim["actors"][HERO]["dead"] is True
    assert _sheet(adv["id"], adv["card_id"])["status"] == "dead"


def test_narrated_death_of_a_vampire_is_undone_by_its_nature(tmp_db):
    adv = _adventure({"race": "vampiro"})
    _narrated_death(adv)
    sim = _sim(adv["id"])
    assert not sim.get("ended")
    assert _sheet(adv["id"], adv["card_id"])["status"] == "alive"
    assert any("não pode morrer: Vampiro" in row for row in sim["story_queue"])


def test_d20_fall_with_a_phoenix_feather_comes_back_and_spends_it(tmp_db, monkeypatch):
    adv = _d20(monkeypatch, [{"name": "Pena de fênix", "qty": 1}])
    capture: list = []
    rolled = _say(adv["id"], capture)
    # A pena só é gasta quando a contagem de "Morrendo" acaba sem socorro.
    assert _sim(adv["id"])["actors"][HERO]["inventory"] == [{"name": "Pena de fênix", "qty": 1}]
    for _ in range(3):
        rolled = _say(adv["id"], capture)
    actor = _sim(adv["id"])["actors"][HERO]
    assert actor["hp"] == 1 and not actor.get("dead") and not actor.get("down")
    assert actor.get("inventory") == []
    assert actor["nature"]["revive"] is None
    assert "Voltou à vida" in [row["label"] for row in rolled["effects"]]
