"""Rodada da mesa com regras por jogador: um dado para cada um, uma narração só."""

from __future__ import annotations

import json

import httpx

from app import coop, db
from app.sim import state
from conftest import sse_body
from test_coop_round import _character, _intent, _resolve, _stories, _table
from test_v2 import override_transport

ATTACK = {
    "kind": "attack", "ability": "str", "skill": "", "target": "Ogro", "toughness": "tough",
    "hostile": True, "weapon": "espada", "item": "", "gold": 0, "difficulty": "medium",
    "advantage": "", "minutes": 5, "activity": "other", "shock": "none", "heal": False,
}
VERDICT = {"possible": True, "blockers": [], "risks": [], "notes": ""}
STATS = {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10}


class Bag:
    """d20 15 acerta, dano 6; o revide tira 19 e acerta, dano 3."""

    def __init__(self, rolls=(15, 6, 19, 3)) -> None:
        self.rolls = list(rolls)

    def randint(self, _a: int, _b: int) -> int:
        return self.rolls.pop(0) if self.rolls else 1

    def random(self) -> float:
        return 0.99

    def choice(self, seq):
        return seq[0]


class Narrator:
    """Classificador devolve a intenção pelo texto da ação; o narrador streama uma vez."""

    def __init__(self, intents: dict[str, dict] | None = None, default: dict | None = None) -> None:
        self.intents = intents or {}
        self.default = default or ATTACK
        self.calls: list[dict] = []

    @property
    def streams(self) -> list[dict]:
        return [call for call in self.calls if call.get("stream")]

    @property
    def classified(self) -> list[str]:
        out = []
        for call in self.calls:
            messages = call.get("messages") or [{}]
            if not call.get("stream") and "Classifique" in (messages[0].get("content") or ""):
                out.append(json.loads(messages[-1]["content"])["acao"])
        return out

    def transport(self) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/props"):
                return httpx.Response(200, json={"total_slots": 4})
            if path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "mock-model"}]})
            if path.endswith("/chat/completions"):
                payload = json.loads(request.content.decode("utf-8"))
                self.calls.append(payload)
                if payload.get("stream"):
                    return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                          text=sse_body(("Os dois ", "avançam.")))
                messages = payload.get("messages") or [{}]
                system = messages[0].get("content") or ""
                if "Classifique" in system:
                    action = json.loads(messages[-1]["content"])["acao"]
                    body = next((value for key, value in self.intents.items() if key in action),
                                self.default)
                    return httpx.Response(200, json={
                        "choices": [{"message": {"content": json.dumps(body)}}]})
                return httpx.Response(200, json={
                    "choices": [{"message": {"content": json.dumps(VERDICT)}}]})
            return httpx.Response(404, json={"error": path})

        return httpx.MockTransport(handler)


def _armed_table(client, monkeypatch, *, rolls=(15, 6, 19, 3), instant_death=False):
    """Mesa de dois (Kael do dono, Lira da Mira) com o pack d20 ligado.

    `instant_death`: o mundo desliga a contagem de "morrendo" e a queda mata na hora.
    """
    monkeypatch.setattr("app.sim.rng.gameplay_rng", lambda _state: Bag(rolls))
    aid, mira = _table(client, owner_character=False)
    for who, title in ((client, "Kael"), (mira, "Lira")):
        res = who.put(f"/api/adventures/{aid}/character", json={
            "title": title, "sheet": {"appearance": title, "status": "alive", "stats": STATS}})
        assert res.status_code == 200, res.text
    sim = state.empty()
    sim["pack"] = "d20"
    if instant_death:
        sim["world"] = {"death": {"dying_turns": 0}}
    with db.session() as conn:
        db.set_sim_state(conn, aid, sim)
    return aid, mira


def _sim(aid):
    with db.session() as conn:
        return db.get_adventure(conn, aid)["sim_state"]


def _rules(aid):
    return _stories(aid)[-1]["rules"]


def test_two_players_roll_once_each_and_one_narration(client, monkeypatch):
    aid, mira = _armed_table(client, monkeypatch)
    narrator = Narrator()
    override_transport(client, narrator.transport())
    assert _intent(client, aid, "Ataco o ogro com minha espada", "a").status_code == 200
    assert _intent(mira, aid, "Golpeio o ogro pelo flanco", "b").status_code == 200
    res = _resolve(client, aid)
    assert res.status_code == 200 and "event: done" in res.text, res.text
    assert "event: rules_roll" in res.text

    # Cada jogador passou pelo motor uma vez; o narrador rodou uma vez só.
    assert narrator.classified == ["Ataco o ogro com minha espada", "Golpeio o ogro pelo flanco"]
    assert len(narrator.streams) == 1
    assert len(_stories(aid)) == 1

    rules = _rules(aid)
    assert rules["coop"] is True and "block" not in rules
    assert [row["character"] for row in rules["actors"]] == ["Kael", "Lira"]
    for row in rules["actors"]:
        rolls = [step for step in row["steps"] if step["label"] == "attack"]
        assert len(rolls) == 1 and "d20 15" in rolls[0]["text"]          # um dado para cada um
        assert row["outcome"]["name"] == "Sucesso"
        assert {change["who"] for change in row["changes"]} == {"Ogro", row["character"]}

    # As duas fichas mudaram, cada uma na sua; o perigo levou os dois golpes.
    sim = _sim(aid)
    assert sim["actors"]["tester"]["hp"] == 5 and sim["actors"]["Mira"]["hp"] == 5
    assert sim["actors"]["tester"]["name"] == "Kael" and sim["actors"]["Mira"]["name"] == "Lira"
    assert sim["foes"]["ogro"]["hp"] == 27 and sim["foes"]["ogro"]["hp_max"] == 45

    # O narrador recebeu os dois resultados no mesmo bloco, com o dono de cada um.
    prompt = narrator.streams[0]["messages"][-1]["content"]
    assert prompt.count("[Resolução mecânica da rodada") == 1
    assert "— Kael —" in prompt and "— Lira —" in prompt
    assert "Kael PV 12→5" in prompt and "Lira PV 12→5" in prompt
    assert prompt.count("Regra: narre exatamente estes resultados") == 1


def test_owner_undo_of_a_round_restores_every_sheet_and_reopens_it(client, monkeypatch):
    aid, mira = _armed_table(client, monkeypatch)
    override_transport(client, Narrator().transport())
    _intent(client, aid, "Ataco o ogro com minha espada", "a")
    _intent(mira, aid, "Golpeio o ogro pelo flanco", "b")
    round_id = client.get(f"/api/adventures/{aid}/coop").json()["round"]["id"]
    assert "event: done" in _resolve(client, aid, round_id).text
    assert client.get(f"/api/adventures/{aid}/coop").json()["round"]["number"] == 2
    # Lira já mandou a intenção da rodada 2 em cima da narração que vai sumir.
    _intent(mira, aid, "Recuo para trás do pilar", "c")

    # Convidada não desfaz o turno da mesa.
    denied = mira.post(f"/api/adventures/{aid}/undo")
    assert denied.status_code == 403 and "dono" in denied.json()["error"]["message"]
    assert _sim(aid)["foes"]["ogro"]["hp"] == 27

    undone = client.post(f"/api/adventures/{aid}/undo")
    assert undone.status_code == 200, undone.text
    assert _stories(aid) == []
    sim = _sim(aid)
    # O motor desfez os dois: ninguém perdeu vida e o ogro não existe mais como inimigo ferido.
    for key in ("tester", "Mira"):
        actor = (sim.get("actors") or {}).get(key)
        assert actor is None or actor["hp"] == actor["hp_max"]
    assert (sim.get("foes") or {}).get("ogro", {"hp": 45})["hp"] == 45

    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["round"]["id"] == round_id and view["round"]["number"] == 1
    assert view["round"]["status"] == "open"
    assert [seat["username"] for seat in view["round"]["ready"]] == ["tester", "Mira"]
    assert {item["text"] for item in view["round"]["intents"]} == {
        "Ataco o ogro com minha espada", "Golpeio o ogro pelo flanco"}
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM coop_rounds").fetchone()[0] == 1
    # A rodada reaberta resolve de novo, uma vez.
    assert "event: done" in _resolve(client, aid, round_id).text
    assert len(_stories(aid)) == 1 and _sim(aid)["foes"]["ogro"]["hp"] == 27


def test_say_and_story_intents_ride_along_without_dice(client, monkeypatch):
    aid, mira = _armed_table(client, monkeypatch)
    narrator = Narrator()
    override_transport(client, narrator.transport())
    _intent(client, aid, "Ataco o ogro com minha espada", "a")
    _intent(mira, aid, "A chuva engrossa sobre o pátio.", "b", "story")
    assert "event: done" in _resolve(client, aid).text
    rules = _rules(aid)
    assert [row["character"] for row in rules["actors"]] == ["Kael"]
    assert narrator.classified == ["Ataco o ogro com minha espada"]
    assert "abilities" not in _sim(aid)["actors"].get("Mira", {})    # sem ficha de regras: não rolou
    assert "A chuva engrossa" in _stories(aid)[0]["text"]


def test_pvp_off_refuses_attack_and_theft_between_players(client, monkeypatch):
    aid, mira = _armed_table(client, monkeypatch)
    hit_lira = {**ATTACK, "target": "Lira", "toughness": "normal"}
    rob_lira = {**ATTACK, "kind": "take", "target": "", "item": "bolsa de Lira", "hostile": False}
    narrator = Narrator({"Lira": hit_lira, "bolsa": rob_lira})
    override_transport(client, narrator.transport())
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["pvp"] is False

    # Um ataca a colega, a outra ataca o ogro: só o ataque à colega é recusado.
    _intent(client, aid, "Ataco Lira pelas costas", "a")
    _intent(mira, aid, "Golpeio o ogro pelo flanco", "b")
    assert "event: done" in _resolve(client, aid).text
    kael, lira = _rules(aid)["actors"]
    assert "PvP está desligado" in kael["refused"] and "Lira" in kael["refused"]
    assert kael["steps"] == [] and lira["refused"] == ""
    sim = _sim(aid)
    assert "lira" not in sim["foes"] and sim["foes"]["ogro"]["hp"] == 36
    prompt = narrator.streams[0]["messages"][-1]["content"]
    assert "A ação de Kael não acontece" in prompt
    system = narrator.streams[0]["messages"][0]["content"]
    assert coop.NO_PVP_LINE in system

    # Todos recusados: nada é narrado e a rodada volta aberta para corrigirem.
    _intent(client, aid, "Pego a bolsa de Lira sem ela ver", "c")
    client.post(f"/api/adventures/{aid}/coop/players/Mira", json={"status": "absent"})
    refused = _resolve(client, aid)
    assert "rules_refused" in refused.text and "PvP está desligado" in refused.text
    assert len(_stories(aid)) == 1
    again = client.get(f"/api/adventures/{aid}/coop").json()["round"]
    assert again["status"] == "open" and again["number"] == 2

    # Com PvP ligado o motor deixa passar e a instrução sai do narrador.
    assert mira.patch(f"/api/adventures/{aid}/coop", json={"pvp": True}).status_code == 403
    assert client.patch(f"/api/adventures/{aid}/coop", json={"pvp": True}).json()["pvp"] is True
    _intent(client, aid, "Ataco Lira pelas costas", "d")
    assert "event: done" in _resolve(client, aid).text
    assert _rules(aid)["actors"][0]["refused"] == ""
    assert coop.NO_PVP_LINE not in narrator.streams[-1]["messages"][0]["content"]


def test_pvp_matcher_only_blocks_other_players_characters():
    from app.sim import rules
    cards = [
        {"type": "character", "title": "Lira Vento", "player_username": "Mira"},
        {"type": "character", "title": "Kael", "player_username": "tester"},
        {"type": "character", "title": "Borin", "player_username": ""},
    ]
    assert rules.player_target({"kind": "attack", "target": "Lira"}, cards, "tester") == "Lira Vento"
    assert rules.player_target({"kind": "attack", "target": "lira vento"}, cards, "tester") == "Lira Vento"
    assert rules.player_target({"kind": "take", "item": "adaga da Lira"}, cards, "tester") == "Lira Vento"
    assert rules.player_target({"kind": "attack", "target": "Borin"}, cards, "tester") == ""
    assert rules.player_target({"kind": "attack", "target": "Kael"}, cards, "tester") == ""   # o próprio
    assert rules.player_target({"kind": "skill", "target": "Lira"}, cards, "tester") == ""
    assert rules.player_target({"kind": "take", "item": "tocha"}, cards, "tester") == ""


def test_one_death_keeps_the_table_and_the_dead_player_starts_over(client, monkeypatch):
    # O revide tira 20 e 12 de dano: quem ataca cai a 0 PV e morre (permadeath padrão,
    # com a contagem de "morrendo" desligada pelo mundo).
    aid, mira = _armed_table(client, monkeypatch, rolls=(15, 6, 19, 12), instant_death=True)
    narrator = Narrator()
    override_transport(client, narrator.transport())
    assert client.get(f"/api/adventures/{aid}/coop").status_code == 200   # grava os lugares
    assert sorted(_sim(aid)["seats"]) == ["Mira", "tester"]

    _intent(client, aid, "Ataco o ogro com minha espada", "a")
    client.post(f"/api/adventures/{aid}/coop/players/Mira", json={"status": "absent"})
    assert "event: done" in _resolve(client, aid).text
    sim = _sim(aid)
    assert sim["actors"]["tester"]["dead"] is True
    assert sim.get("ended") is None                      # a mesa continua para a Lira
    assert "[Morte na mesa] Kael morreu de vez" in narrator.streams[0]["messages"][-1]["content"]

    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["me"]["dead"] == {"character": "Kael", "why": "derrubado por Ogro",
                                  "table_over": False}
    assert [row["character"] for row in view["fallen"]] == ["Kael"]
    assert [seat["username"] for seat in view["round"]["waiting"]] == ["Mira"]   # morto não deve ação
    blocked = _intent(client, aid, "Levanto e ataco de novo", "x")
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "character_dead"
    assert "novo personagem" in blocked.json()["error"]["message"]
    seen = mira.get(f"/api/adventures/{aid}/coop").json()
    assert seen["me"]["dead"] is None and seen["fallen"][0]["username"] == "tester"

    # Vivo não aposenta; morto solta a ficha e cria outra na mesma campanha.
    assert mira.post(f"/api/adventures/{aid}/coop/character/retire").status_code == 409
    retired = client.post(f"/api/adventures/{aid}/coop/character/retire")
    assert retired.status_code == 200 and retired.json()["retired"] == "Kael"
    assert client.get(f"/api/adventures/{aid}/character").json()["card"] is None
    with db.session() as conn:
        old = [card for card in db.list_cards(conn, aid) if card["title"] == "Kael"][0]
    assert old["player_username"] == "" and json.loads(old["sheet"])["status"] == "dead"
    assert "tester" not in _sim(aid)["actors"]
    res = client.put(f"/api/adventures/{aid}/character", json={
        "title": "Dara", "sheet": {"appearance": "Dara", "status": "alive", "stats": STATS}})
    assert res.status_code == 200
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["me"]["dead"] is None and view["fallen"] == []
    assert _intent(client, aid, "Dara entra pela porta lateral", "n").status_code == 200


def test_a_fall_at_the_table_starts_the_countdown_and_a_friend_can_rescue(client, monkeypatch):
    # Com a contagem padrão, cair a 0 PV não mata: o personagem fica morrendo e a mesa segue.
    aid, mira = _armed_table(client, monkeypatch, rolls=(15, 6, 19, 12))
    override_transport(client, Narrator().transport())
    client.get(f"/api/adventures/{aid}/coop")
    _intent(client, aid, "Ataco o ogro com minha espada", "a")
    client.post(f"/api/adventures/{aid}/coop/players/Mira", json={"status": "absent"})
    assert "event: done" in _resolve(client, aid).text
    sim = _sim(aid)
    kael = sim["actors"]["tester"]
    assert kael["down"] is True and not kael.get("dead") and kael["dying"]["turns"] == 3
    assert sim.get("ended") is None
    assert client.get(f"/api/adventures/{aid}/coop").json()["me"]["dead"] is None
    # Outro jogador de pé estabiliza quem está morrendo.
    from app.sim import packs, rules, vitality
    pack = packs.load_pack("d20")
    rules.ensure_actor(sim, pack, "Mira", "Lira", STATS)
    sim["foes"]["ogro"]["dead"] = True
    out = rules.resolve(sim, pack, {"kind": "stabilize", "target": "Kael"}, "Mira", [], 0, Bag(()))
    assert out.refusal is None and vitality.state_of(sim["actors"]["tester"]) in ("", "near_death")
    assert sim["actors"]["tester"]["down"] is False


def test_table_ends_only_when_every_seat_is_dead(client, monkeypatch):
    aid, mira = _armed_table(client, monkeypatch, rolls=(15, 6, 19, 12), instant_death=True)
    override_transport(client, Narrator().transport())
    client.get(f"/api/adventures/{aid}/coop")
    _intent(client, aid, "Ataco o ogro com minha espada", "a")
    _intent(mira, aid, "Golpeio o ogro pelo flanco", "b")
    assert "event: done" in _resolve(client, aid).text
    sim = _sim(aid)
    assert sim["actors"]["tester"]["dead"] and sim["actors"]["Mira"]["dead"]
    assert sim["ended"]["result"] == "lose" and sim["ended"]["text"] == "Todos os personagens morreram."
    # Com a mesa encerrada, ninguém troca de personagem até o dono reabrir.
    assert client.post(f"/api/adventures/{aid}/coop/character/retire").status_code == 409
    assert client.get(f"/api/adventures/{aid}/coop").json()["me"]["dead"]["table_over"] is True


def test_solo_permadeath_still_ends_the_adventure():
    from app.sim import ending
    sim = state.empty()
    sim["actors"]["_solo"] = {"name": "Aldric", "hp": 0, "down": True}
    verdict = ending.resolve_player_death(sim, sim["actors"]["_solo"], None, "queda")
    assert verdict["permadeath"] is True and sim["ended"]["result"] == "lose"
    assert sim["ended"]["text"] == "O personagem morreu."
