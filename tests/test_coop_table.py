"""Mesa compartilhada: chat sempre, lugares, cronômetro, vez pulada, fala de NPC e desfazer."""

from __future__ import annotations

import json
from datetime import timedelta

from app import coop, db, events, users
from test_coop_round import _character, _intent, _resolve, _second, _stories, _table
from test_v2 import make_v2_transport, override_transport


def _shared(client, *, turn=False):
    """Dono `tester` (Kael) + Mira (Lira), rodada simultânea DESLIGADA."""
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    aid = client.post("/api/adventures", json={"title": "Mesa"}).json()["id"]
    with db.session() as conn:
        db.insert_action(conn, aid, 0, "start", "O portão range.")
    assert client.post(f"/api/adventures/{aid}/sharing", json={"username": "Mira"}).status_code == 201
    _character(client, aid, "Kael")
    mira = _second(client, "Mira", "mira-pass")
    _character(mira, aid, "Lira")
    if turn:
        assert client.patch(f"/api/adventures/{aid}", json={"turn_mode": True}).status_code == 200
    return aid, mira


def _later(monkeypatch, seconds):
    real = coop._now
    monkeypatch.setattr(coop, "_now", lambda: real() + timedelta(seconds=seconds))


def _chat(c, aid, text, **extra):
    return c.post(f"/api/adventures/{aid}/coop/chat", json={"text": text, **extra})


def _messages(c, aid, after=0):
    return c.get(f"/api/adventures/{aid}/coop/chat", params={"after": after}).json()["messages"]


# ------------------------------------------------------------------ item 1
def test_chat_works_on_a_shared_table_without_simultaneous_rounds(client):
    aid, mira = _shared(client)
    view = mira.get(f"/api/adventures/{aid}/coop").json()
    assert view["enabled"] is False and view["shared"] is True and "round" not in view
    assert view["characters"] == {"tester": "Kael", "Mira": "Lira"}
    assert _chat(mira, aid, "alguém aí?").status_code == 201
    assert [m["text"] for m in _messages(client, aid)] == ["alguém aí?"]
    solo = client.post("/api/adventures", json={"title": "Solo"}).json()["id"]
    assert client.get(f"/api/adventures/{solo}/coop").json()["shared"] is False


def test_hidden_tab_reads_do_not_count_as_presence(client, monkeypatch):
    aid, mira = _shared(client)
    coop.reset()
    monkeypatch.setattr(coop, "_STARTED", coop._STARTED - 10_000)   # carência do boot já passou
    assert mira.get(f"/api/adventures/{aid}/coop", params={"passive": "true"}).status_code == 200
    assert mira.get(f"/api/adventures/{aid}/coop/chat", params={"passive": "true"}).status_code == 200
    assert coop.is_present(aid, "Mira") is False
    assert mira.get(f"/api/adventures/{aid}/coop").status_code == 200
    assert coop.is_present(aid, "Mira") is True


# ------------------------------------------------------------------ item 3
def test_guest_cannot_undo_a_shared_turn_but_owner_and_solo_can(client):
    override_transport(client, make_v2_transport())
    aid, mira = _shared(client)
    assert "event: done" in mira.post(f"/api/adventures/{aid}/action",
                                      json={"type": "do", "text": "abre o portão"}).text
    with db.session() as conn:
        before = len(db.list_actions(conn, aid))
    denied = mira.post(f"/api/adventures/{aid}/undo")
    assert denied.status_code == 403
    assert denied.json()["error"]["message"] == "Só o dono da mesa pode desfazer um turno compartilhado."
    with db.session() as conn:
        assert len(db.list_actions(conn, aid)) == before
    assert client.post(f"/api/adventures/{aid}/undo").status_code == 200
    with db.session() as conn:
        assert len(db.list_actions(conn, aid)) == before - 2

    # Fora da mesa: 404, nunca desfaz a aventura dos outros. Solo continua igual.
    with db.session() as conn:
        users.create_user(conn, "Nina", "nina-pass")
    assert _second(client, "Nina", "nina-pass").post(f"/api/adventures/{aid}/undo").status_code == 404
    solo = client.post("/api/adventures", json={"title": "Solo"}).json()["id"]
    assert "event: done" in client.post(f"/api/adventures/{solo}/action",
                                        json={"type": "do", "text": "look"}).text
    assert client.post(f"/api/adventures/{solo}/undo").status_code == 200


def test_owner_undo_reopens_the_resolved_round_and_drops_the_next_one(client):
    override_transport(client, make_v2_transport())
    aid, mira = _table(client)
    _intent(client, aid, "empurra o portão", "a")
    _intent(mira, aid, "segura a tocha", "b")
    round_id = client.get(f"/api/adventures/{aid}/coop").json()["round"]["id"]
    assert "event: done" in _resolve(client, aid, round_id).text
    _intent(mira, aid, "entra correndo", "c")           # já na rodada 2
    assert mira.post(f"/api/adventures/{aid}/undo").status_code == 403
    sub = events.subscribe(aid)
    assert client.post(f"/api/adventures/{aid}/undo").status_code == 200
    seen = []
    while (event := sub.get(timeout=0)) is not None:
        seen.append(event.type)
    assert "coop_changed" in seen
    assert _stories(aid) == []
    view = mira.get(f"/api/adventures/{aid}/coop").json()
    assert view["round"]["id"] == round_id and view["round"]["status"] == "open"
    assert view["round"]["my_intent"]["text"] == "segura a tocha"
    assert view["last_round"] is None
    assert "event: done" in _resolve(client, aid, round_id).text
    assert len(_stories(aid)) == 1


# ------------------------------------------------------------------ item 4
def test_seat_limit_on_share_and_on_invite_code(client):
    aid = client.post("/api/adventures", json={"title": "Mesa"}).json()["id"]
    names = ["Ana", "Bia", "Caio2", "Davi", "Eva"]
    with db.session() as conn:
        for name in names:
            users.create_user(conn, name, f"{name}-pass")
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["max_seats"] == 5 and view["seats_taken"] == 1
    for name in names[:3]:
        assert client.post(f"/api/adventures/{aid}/sharing", json={"username": name}).status_code == 201
    code = client.post(f"/api/adventures/{aid}/coop/invites").json()["code"]
    davi = _second(client, "Davi", "Davi-pass")
    assert davi.post("/api/coop/join", json={"code": code}).json()["joined"] is True   # 5 de 5

    full = client.post(f"/api/adventures/{aid}/sharing", json={"username": "Eva"})
    assert full.status_code == 409 and full.json()["error"]["code"] == "table_full"
    assert full.json()["error"]["message"] == (
        "A mesa está cheia (5 de 5 lugares). O dono pode aumentar o limite.")
    eva = _second(client, "Eva", "Eva-pass")
    refused = eva.post("/api/coop/join", json={"code": code})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "table_full"
    assert eva.get(f"/api/adventures/{aid}").status_code == 404
    # Quem já está dentro reentra pelo código sem esbarrar no limite.
    assert davi.post("/api/coop/join", json={"code": code}).json()["joined"] is False
    again = client.post(f"/api/adventures/{aid}/sharing", json={"username": "Ana"})
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_shared"

    # Só o dono muda o limite, de 2 a 8, e nunca abaixo de quem já está na mesa.
    assert davi.patch(f"/api/adventures/{aid}/coop", json={"max_seats": 8}).status_code == 403
    assert client.patch(f"/api/adventures/{aid}/coop", json={"max_seats": 9}).status_code == 422
    assert client.patch(f"/api/adventures/{aid}/coop", json={"max_seats": 1}).status_code == 422
    low = client.patch(f"/api/adventures/{aid}/coop", json={"max_seats": 3})
    assert low.status_code == 409 and low.json()["error"]["code"] == "seats_below_players"
    assert client.patch(f"/api/adventures/{aid}/coop", json={"max_seats": 6}).json()["max_seats"] == 6
    assert eva.post("/api/coop/join", json={"code": code}).json()["joined"] is True


# ------------------------------------------------------------------ item 6
def test_round_timer_counts_from_first_intent_and_skips_who_is_late(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira = _table(client)
    assert mira.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 60}).status_code == 403
    assert client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 45}).status_code == 422
    view = client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 60}).json()
    assert view["round_timer_s"] == 60
    assert view["round"]["timer"] == {"seconds": 60, "running": False, "remaining_s": 60,
                                      "deadline": None, "expired": False, "paused": False}

    _intent(client, aid, "acende a tocha", "a")
    seen = mira.get(f"/api/adventures/{aid}/coop").json()["round"]     # todos veem a contagem
    assert seen["timer"]["running"] is True and 55 <= seen["timer"]["remaining_s"] <= 60
    assert seen["timer"]["deadline"] and seen["can_resolve"] is False

    _later(monkeypatch, 61)
    late = mira.get(f"/api/adventures/{aid}/coop").json()["round"]
    assert late["timer"]["expired"] is True and late["timer"]["remaining_s"] == 0
    assert late["waiting"] == []
    assert [(s["username"], s.get("timed_out")) for s in late["absent"]] == [("Mira", True)]
    assert late["can_resolve"] is True                                  # qualquer um dispara
    assert "event: done" in _resolve(mira, aid).text
    text = _stories(aid)[0]["text"]
    assert "acende a tocha" in text and "Lira (ausente) fica em segundo plano" in text
    # Rodada nova: o relógio só volta a contar quando alguém ficar pronto.
    fresh = client.get(f"/api/adventures/{aid}/coop").json()["round"]
    assert fresh["number"] == 2 and fresh["timer"]["running"] is False

    # Quem desiste zera a contagem; desligar o tempo tira o cronômetro.
    _intent(client, aid, "segue em frente", "b")
    client.delete(f"/api/adventures/{aid}/coop/intent")
    assert client.get(f"/api/adventures/{aid}/coop").json()["round"]["timer"]["running"] is False
    off = client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 0}).json()
    assert off["round"]["timer"] is None


def _gm_table(client, **config):
    """Mestre `tester` (sem personagem) + Mira (Lira) + Rui (Tavo), cronômetro de 60 s."""
    aid, mira = _table(client, dm=True, owner_character=False)
    with db.session() as conn:
        users.create_user(conn, "Rui", "rui-pass")
    client.post(f"/api/adventures/{aid}/sharing", json={"username": "Rui"})
    rui = _second(client, "Rui", "rui-pass")
    _character(rui, aid, "Tavo")
    res = client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 60, **config})
    assert res.status_code == 200, res.text
    return aid, mira, rui


def _round(c, aid):
    return c.get(f"/api/adventures/{aid}/coop").json()["round"]


def test_game_master_still_resolves_after_the_timer(client, monkeypatch):
    # Regra "esperar o mestre": o tempo zera e só o mestre resolve.
    override_transport(client, make_v2_transport())
    aid, mira, _rui = _gm_table(client, gm_timeout="wait")
    view = mira.get(f"/api/adventures/{aid}/coop").json()
    assert view["gm_timeout"] == "wait" and "espera o mestre" in view["gm_timeout_text"]
    _intent(mira, aid, "observa", "a")
    _later(monkeypatch, 90)
    late = _round(mira, aid)
    assert late["timer"]["expired"] is True and late["can_resolve"] is False
    assert late["blocked_reason"] == "o mestre resolve a rodada"
    assert _resolve(mira, aid).status_code == 409
    assert _stories(aid) == []
    assert "event: done" in _resolve(client, aid).text


def test_timer_with_a_game_master_resolves_on_its_own_by_default(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira, rui = _gm_table(client)
    view = rui.get(f"/api/adventures/{aid}/coop").json()
    assert view["gm_timeout"] == "resolve" and "resolve sozinha" in view["gm_timeout_text"]
    # Só o dono troca a regra, e só para um dos dois valores.
    assert mira.patch(f"/api/adventures/{aid}/coop", json={"gm_timeout": "wait"}).status_code == 403
    assert client.patch(f"/api/adventures/{aid}/coop", json={"gm_timeout": "talvez"}).status_code == 422

    _intent(mira, aid, "observa a ponte", "a")
    # Antes do tempo acabar a rodada ainda é do mestre.
    early = _round(mira, aid)
    assert early["can_resolve"] is False and early["blocked_reason"] == "o mestre resolve a rodada"
    assert _resolve(rui, aid).status_code == 409

    _later(monkeypatch, 61)
    late = _round(rui, aid)
    assert late["timer"]["expired"] is True and late["waiting"] == []
    assert [(s["username"], s.get("timed_out")) for s in late["absent"]] == [("Rui", True)]
    assert late["can_resolve"] is True          # qualquer lugar dispara, mesmo quem não enviou
    assert "event: done" in _resolve(rui, aid).text
    stories = _stories(aid)
    assert len(stories) == 1 and stories[0]["actor"] == "Mira"   # assinada por quem agiu
    assert "observa a ponte" in stories[0]["text"]
    assert "Tavo (ausente) fica em segundo plano" in stories[0]["text"]
    fresh = _round(client, aid)
    assert fresh["number"] == 2 and fresh["timer"]["running"] is False


def test_timer_with_a_game_master_follows_the_absence_policy_and_returned_actions(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira, rui = _gm_table(client, absence_policy="present")
    with db.session() as conn:
        users.create_user(conn, "Nina", "nina-pass")
    client.post(f"/api/adventures/{aid}/sharing", json={"username": "Nina"})
    nina = _second(client, "Nina", "nina-pass")
    _character(nina, aid, "Odara")
    real = coop.is_present
    monkeypatch.setattr(coop, "is_present",
                        lambda adv, user: False if user == "Rui" else real(adv, user))
    _intent(mira, aid, "acende a tocha", "a")
    _intent(nina, aid, "mata o rei", "n")
    # O mestre devolveu a ação da Nina: ela não vale como aprovada.
    client.post(f"/api/adventures/{aid}/coop/players/Nina",
                json={"status": "returned", "reply": "o rei não está aqui"})
    before = _round(mira, aid)
    # Rui some pela política de presença (sem esperar o relógio); Nina ainda deve ação.
    assert [(s["username"], s.get("timed_out")) for s in before["absent"]] == [("Rui", None)]
    assert [s["username"] for s in before["waiting"]] == ["Nina"]
    assert before["can_resolve"] is False

    _later(monkeypatch, 61)
    late = _round(mira, aid)
    assert sorted((s["username"], bool(s.get("timed_out"))) for s in late["absent"]) == [
        ("Nina", True), ("Rui", False)]
    assert late["can_resolve"] is True
    assert "event: done" in _resolve(mira, aid).text
    text = _stories(aid)[0]["text"]
    assert "acende a tocha" in text and "mata o rei" not in text
    assert "Tavo (ausente) fica em segundo plano" in text
    assert "Odara (ausente) fica em segundo plano" in text


def test_game_master_pauses_and_resumes_the_round_timer(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira, rui = _gm_table(client)
    pause = lambda c, paused: c.put(f"/api/adventures/{aid}/coop/timer", json={"paused": paused})
    assert pause(mira, True).status_code == 403                    # só o dono/mestre
    _intent(mira, aid, "observa a ponte", "a")
    _later(monkeypatch, 20)
    paused = pause(client, True)
    assert paused.status_code == 200, paused.text
    timer = paused.json()["round"]["timer"]
    assert timer["paused"] is True and timer["running"] is False
    assert timer["remaining_s"] == 40 and timer["deadline"] is None

    # Pausado, o tempo não anda nem zera: ninguém resolve no lugar do mestre.
    _later(monkeypatch, 300)
    held = _round(rui, aid)
    assert held["timer"] == {"seconds": 60, "running": False, "remaining_s": 40,
                             "deadline": None, "expired": False, "paused": True}
    assert [s["username"] for s in held["waiting"]] == ["Rui"] and held["absent"] == []
    assert held["can_resolve"] is False and _resolve(rui, aid).status_code == 409
    assert pause(client, True).json()["round"]["timer"]["remaining_s"] == 40   # pausar de novo não muda

    # Retomar devolve o tempo que faltava.
    resumed = pause(client, False).json()["round"]["timer"]
    assert resumed["paused"] is False and resumed["running"] is True
    assert resumed["remaining_s"] == 40 and resumed["deadline"]
    _later(monkeypatch, 39)
    assert _round(rui, aid)["can_resolve"] is False
    _later(monkeypatch, 2)
    assert _round(rui, aid)["timer"]["expired"] is True
    assert "event: done" in _resolve(rui, aid).text
    # A rodada seguinte começa sem pausa.
    assert _round(client, aid)["timer"]["paused"] is False


def test_pause_before_the_first_action_holds_the_full_time(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira, _rui = _gm_table(client)
    url = f"/api/adventures/{aid}/coop/timer"
    assert client.put(url, json={"paused": True}).json()["round"]["timer"] == {
        "seconds": 60, "running": False, "remaining_s": 60, "deadline": None,
        "expired": False, "paused": True}
    _later(monkeypatch, 30)
    _intent(mira, aid, "observa", "a")           # o relógio liga já pausado, com o tempo cheio
    _later(monkeypatch, 200)
    held = _round(mira, aid)["timer"]
    assert held["paused"] is True and held["remaining_s"] == 60 and held["expired"] is False
    # Trocar o tempo com a rodada pausada mantém a pausa e recomeça cheio.
    changed = client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 120}).json()
    assert changed["round"]["timer"]["paused"] is True
    assert changed["round"]["timer"]["remaining_s"] == 120
    resumed = client.put(url, json={"paused": False}).json()["round"]["timer"]
    assert resumed["running"] is True and 118 <= resumed["remaining_s"] <= 120

    # Sem cronômetro não há o que pausar, e desligar o tempo esquece a pausa.
    client.put(url, json={"paused": True})
    assert client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 0}).json()["round"]["timer"] is None
    off = client.put(url, json={"paused": True})
    assert off.status_code == 409 and off.json()["error"]["code"] == "timer_off"
    back = client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 60}).json()
    assert back["round"]["timer"]["paused"] is False and back["round"]["timer"]["running"] is True


def test_owner_pauses_the_timer_on_a_table_without_a_game_master(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira = _table(client)
    client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 60})
    assert client.get(f"/api/adventures/{aid}/coop").json()["gm_timeout_text"] == ""   # regra só com mestre
    _intent(client, aid, "acende a tocha", "a")
    client.put(f"/api/adventures/{aid}/coop/timer", json={"paused": True})
    _later(monkeypatch, 120)
    held = _round(mira, aid)
    assert held["timer"]["paused"] is True and held["can_resolve"] is False
    assert [s["username"] for s in held["waiting"]] == ["Mira"]
    client.put(f"/api/adventures/{aid}/coop/timer", json={"paused": False})
    _later(monkeypatch, 61)
    assert _round(mira, aid)["can_resolve"] is True


# ------------------------------------------------------------------ item 7
def test_owner_skips_an_absent_players_turn_and_it_is_visible(client):
    override_transport(client, make_v2_transport())
    aid, mira = _shared(client, turn=True)
    assert "event: done" in client.post(f"/api/adventures/{aid}/action",
                                        json={"type": "do", "text": "olha"}).text
    assert client.get(f"/api/adventures/{aid}").json()["turn_user"] == "Mira"
    blocked = client.post(f"/api/adventures/{aid}/action", json={"type": "do", "text": "anda"})
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "not_your_turn"

    assert mira.post(f"/api/adventures/{aid}/coop/turn/skip").status_code == 403
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["turn"]["user"] == "Mira" and view["turn"]["character"] == "Lira"
    assert view["turn"]["can_skip"] is True
    assert mira.get(f"/api/adventures/{aid}/coop").json()["turn"]["can_skip"] is False

    sub = events.subscribe(aid)
    skipped = client.post(f"/api/adventures/{aid}/coop/turn/skip")
    assert skipped.status_code == 200, skipped.text
    body = skipped.json()
    assert body["skipped"]["turn_user"] == "tester" and body["skipped"]["skipped"] == "Mira"
    assert body["skipped"]["reason"] == "owner"
    assert body["coop"]["turn"]["user"] == "tester"
    turn_events = []
    while (event := sub.get(timeout=0)) is not None:
        if event.type == "turn_changed":
            turn_events.append(event.data)
    assert turn_events and turn_events[0]["skipped"] == "Mira"
    # Fica registrado para a mesa inteira ver.
    lines = [m for m in _messages(mira, aid) if m["kind"] == "system"]
    assert lines and lines[-1]["text"] == (
        "Vez pulada: Lira (pelo dono da mesa). Agora é a vez de Kael.")
    assert client.post(f"/api/adventures/{aid}/action",
                       json={"type": "do", "text": "anda"}).status_code == 200


def test_turn_timeout_advances_the_wheel(client, monkeypatch):
    aid, mira = _shared(client, turn=True)
    assert client.patch(f"/api/adventures/{aid}/coop", json={"turn_timeout_s": 120}).status_code == 200
    view = client.get(f"/api/adventures/{aid}/coop").json()                # a vez começa a contar
    assert view["turn"]["user"] == "tester" and view["turn"]["timeout_s"] == 120
    assert 115 <= client.get(f"/api/adventures/{aid}/coop").json()["turn"]["remaining_s"] <= 120
    _later(monkeypatch, 60)
    assert mira.get(f"/api/adventures/{aid}/coop").json()["turn"]["user"] == "tester"
    _later(monkeypatch, 121)
    after = mira.get(f"/api/adventures/{aid}/coop").json()
    assert after["turn"]["user"] == "Mira"
    assert 115 <= after["turn"]["remaining_s"] <= 120                       # tempo novo para ela
    system = [m["text"] for m in _messages(client, aid) if m["kind"] == "system"]
    assert system == ["Vez pulada: Kael (tempo esgotado). Agora é a vez de Lira."]
    # Sem tempo de vez configurado, ninguém é pulado sozinho.
    client.patch(f"/api/adventures/{aid}/coop", json={"turn_timeout_s": 0})
    _later(monkeypatch, 5000)
    assert mira.get(f"/api/adventures/{aid}/coop").json()["turn"]["user"] == "Mira"
    off = client.post("/api/adventures", json={"title": "Solo"}).json()["id"]
    assert client.post(f"/api/adventures/{off}/coop/turn/skip").status_code == 409


# ------------------------------------------------------------------ item 8
def test_chat_edit_delete_reply_and_whisper(client):
    aid, mira = _shared(client)
    with db.session() as conn:
        users.create_user(conn, "Rui", "rui-pass")
    client.post(f"/api/adventures/{aid}/sharing", json={"username": "Rui"})
    rui = _second(client, "Rui", "rui-pass")

    first = _chat(mira, aid, "vamos pelo túnel @tester").json()["message"]
    assert first["edited"] is False and first["deleted"] is False and first["kind"] == "chat"
    rev = client.get(f"/api/adventures/{aid}/coop").json()["chat_rev"]

    # Só o autor edita; a mensagem ganha a marca e os clientes sabem que precisam reler.
    assert client.patch(f"/api/adventures/{aid}/coop/chat/{first['id']}",
                        json={"text": "x"}).status_code == 403
    edited = mira.patch(f"/api/adventures/{aid}/coop/chat/{first['id']}",
                        json={"text": "vamos pela ponte @tester"}).json()["message"]
    assert edited["text"] == "vamos pela ponte @tester" and edited["edited"] is True
    assert client.get(f"/api/adventures/{aid}/coop").json()["chat_rev"] == rev + 1
    assert mira.patch(f"/api/adventures/{aid}/coop/chat/{first['id']}",
                      json={"text": "   "}).status_code == 400

    # Resposta aponta para a mensagem; resposta a mensagem de outra mesa não passa.
    reply = _chat(client, aid, "pela ponte, então", reply_to=first["id"]).json()["message"]
    assert reply["reply_to"] == first["id"]
    assert _chat(client, aid, "?", reply_to=99999).status_code == 404

    # Sussurro: só quem mandou e quem recebeu leem; o terceiro não vê nem o dono vê o alheio.
    whisper = _chat(mira, aid, "tenho a chave", to_user="Rui")
    assert whisper.status_code == 201 and whisper.json()["message"]["to_user"] == "Rui"
    assert _chat(mira, aid, "eu", to_user="Mira").status_code == 400
    assert _chat(mira, aid, "oi", to_user="Nobody").status_code == 404
    assert "tenho a chave" in json.dumps(_messages(rui, aid), ensure_ascii=False)
    assert "tenho a chave" in json.dumps(_messages(mira, aid), ensure_ascii=False)
    assert "tenho a chave" not in json.dumps(_messages(client, aid), ensure_ascii=False)
    assert _chat(client, aid, "hã?", reply_to=whisper.json()["message"]["id"]).status_code == 404

    # Apagar: só o autor; o texto some para todos e a linha fica como apagada.
    assert client.delete(f"/api/adventures/{aid}/coop/chat/{first['id']}").status_code == 403
    gone = mira.delete(f"/api/adventures/{aid}/coop/chat/{first['id']}").json()["message"]
    assert gone["deleted"] is True and gone["text"] == "" and gone["edited"] is False
    listed = {m["id"]: m for m in _messages(client, aid)}
    assert listed[first["id"]]["deleted"] is True and listed[first["id"]]["text"] == ""
    assert mira.patch(f"/api/adventures/{aid}/coop/chat/{first['id']}",
                      json={"text": "volta"}).status_code == 404
    with db.session() as conn:
        stored = conn.execute("SELECT text FROM coop_chat WHERE id=?", (first["id"],)).fetchone()
    assert stored["text"] == ""


def test_typing_notice_is_ephemeral_and_throttled(client):
    aid, mira = _shared(client)
    sub = events.subscribe(aid)
    assert mira.post(f"/api/adventures/{aid}/coop/typing").json() == {"sent": True}
    assert mira.post(f"/api/adventures/{aid}/coop/typing").json() == {"sent": False}
    assert client.post(f"/api/adventures/{aid}/coop/typing").json() == {"sent": True}
    seen = []
    while (event := sub.get(timeout=0)) is not None:
        seen.append((event.type, event.data, event.durable))
    assert seen == [("coop_typing", {"user": "Mira"}, False),
                    ("coop_typing", {"user": "tester"}, False)]
    with db.session() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM world_events WHERE type='coop_typing'").fetchone()[0] == 0
        users.create_user(conn, "Nina", "nina-pass")
    assert _second(client, "Nina", "nina-pass").post(
        f"/api/adventures/{aid}/coop/typing").status_code == 404


def test_chat_notice_says_what_changed_without_the_text(client):
    aid, mira = _shared(client)
    sub = events.subscribe(aid)
    _chat(mira, aid, "segredo do plano")
    seen = []
    while (event := sub.get(timeout=0)) is not None:
        seen.append((event.type, event.data))
    assert seen == [("coop_changed", {"by": "Mira", "what": "chat"})]


# ----------------------------------------------------------------- item 11
def _npc(aid, title="Borin", **sheet):
    with db.session() as conn:
        return db.insert_card(conn, aid, title=title, type="character", entry="ferreiro",
                              sheet=json.dumps({"status": "alive", **sheet}))


def test_game_master_speaks_as_npc_inside_the_round(client):
    capture: list = []
    override_transport(client, make_v2_transport(capture=capture))
    aid, mira = _table(client, dm=True, owner_character=False)
    borin = _npc(aid)
    dead = _npc(aid, "Alok", status="dead")
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert {"id": borin["id"], "title": "Borin"} in view["cast"]
    assert all(row["title"] not in ("Alok", "Lira") for row in view["cast"])
    assert "cast" not in mira.get(f"/api/adventures/{aid}/coop").json()

    body = {"npc_id": borin["id"], "text": "A forja não abre hoje."}
    assert mira.post(f"/api/adventures/{aid}/coop/npc-line", json=body).status_code == 403
    for bad in (dead["id"], "nope"):
        assert client.post(f"/api/adventures/{aid}/coop/npc-line",
                           json={"npc_id": bad, "text": "oi"}).status_code == 404
    with db.session() as conn:
        lira = db.player_character(conn, aid, "Mira")
    assert client.post(f"/api/adventures/{aid}/coop/npc-line",
                       json={"npc_id": lira["id"], "text": "oi"}).status_code == 404   # nunca um jogador
    added = client.post(f"/api/adventures/{aid}/coop/npc-line", json=body)
    assert added.status_code == 201, added.text
    assert added.json()["action"] is None
    assert added.json()["coop"]["round"]["npc_lines"] == [{"npc": "Borin", "text": "A forja não abre hoje."}]
    client.post(f"/api/adventures/{aid}/coop/npc-line", json={"npc_id": borin["id"], "text": "Fora!"})
    assert len(client.delete(f"/api/adventures/{aid}/coop/npc-line/1").json()["round"]["npc_lines"]) == 1
    assert mira.get(f"/api/adventures/{aid}/coop").json()["round"]["npc_lines"] == []   # só o mestre vê antes

    _intent(mira, aid, "bate na porta da forja", "m")
    assert "event: done" in _resolve(client, aid).text
    text = _stories(aid)[0]["text"]
    assert '> Borin (NPC) says "A forja não abre hoje."' in text and "Fora!" not in text
    assert "A forja não abre hoje." in json.dumps(capture[-1], ensure_ascii=False)
    assert client.get(f"/api/adventures/{aid}/coop").json()["round"]["npc_lines"] == []   # rodada nova


def test_npc_line_outside_rounds_becomes_an_attributed_story_line(client):
    capture: list = []
    override_transport(client, make_v2_transport(capture=capture))
    aid, mira = _shared(client)
    borin = _npc(aid)
    body = {"npc_id": borin["id"], "text": "  Quem vem lá?  "}
    assert mira.post(f"/api/adventures/{aid}/coop/npc-line", json=body).status_code == 403
    sub = events.subscribe(aid)
    spoken = client.post(f"/api/adventures/{aid}/coop/npc-line", json=body)
    assert spoken.status_code == 201, spoken.text
    action = spoken.json()["action"]
    assert action["type"] == "story" and action["text"] == "Borin: “Quem vem lá?”"
    assert capture == []                                    # não gastou narração
    kinds = []
    while (event := sub.get(timeout=0)) is not None:
        kinds.append(event.type)
    assert "player_action" in kinds
    state = mira.get(f"/api/adventures/{aid}").json()
    assert state["actions"][-1]["text"] == "Borin: “Quem vem lá?”"
    # A próxima narração lê a fala como parte da história.
    assert "event: done" in mira.post(f"/api/adventures/{aid}/action",
                                      json={"type": "say", "text": "Sou eu, Lira."}).text
    assert "Quem vem lá?" in json.dumps(capture[-1], ensure_ascii=False)
    assert client.post(f"/api/adventures/{aid}/coop/npc-line",
                       json={"npc_id": borin["id"], "text": "   "}).status_code == 400


# ------------------------------------------------------- PvP e o narrador
def _system_prompt(aid) -> str:
    """A system que o narrador receberia agora para esta aventura."""
    from app import context_builder, settings_store
    with db.session() as conn:
        adv = db.get_adventure(conn, aid)
        built = context_builder.build_context(
            adv, db.list_actions(conn, aid), settings_store.runtime_config(conn), conn)
    assert built.messages[0]["role"] == "system"
    return built.messages[0]["content"]


def test_narrator_is_told_players_cannot_harm_each_other_while_pvp_is_off(client):
    aid, mira = _shared(client)
    assert client.get(f"/api/adventures/{aid}/coop").json()["pvp"] is False     # padrão da mesa
    system = _system_prompt(aid)
    assert "[Table]\n" + coop.NO_PVP_LINE in system
    # O texto diz o que não pode e o que narrar se alguém tentar.
    assert "PvP is off at this table" in system
    assert "player characters cannot attack, harm or rob one another" in system
    assert "If a player tries, narrate that it does not happen." in system
    # A instrução vem depois da lista de quem joga, que é a quem ela se refere.
    assert system.index("[Players]") < system.index("[Table]")
    assert "Kael" in system and "Lira" in system


def test_narrator_gets_no_pvp_instruction_when_pvp_is_on_or_the_game_is_solo(client):
    aid, mira = _shared(client)
    assert client.patch(f"/api/adventures/{aid}/coop", json={"pvp": True}).json()["pvp"] is True
    system = _system_prompt(aid)
    assert coop.NO_PVP_LINE not in system and "[Table]" not in system and "PvP" not in system
    assert "[Players]" in system                      # o resto da mesa continua no prompt
    # Desligar de novo devolve a instrução.
    client.patch(f"/api/adventures/{aid}/coop", json={"pvp": False})
    assert coop.NO_PVP_LINE in _system_prompt(aid)

    # Aventura de um jogador só: não há outro personagem de jogador para proteger.
    solo = client.post("/api/adventures", json={"title": "Solo"}).json()["id"]
    with db.session() as conn:
        db.insert_action(conn, solo, 0, "start", "A estrada está vazia.")
    _character(client, solo, "Kael")
    alone = _system_prompt(solo)
    assert coop.NO_PVP_LINE not in alone and "[Table]" not in alone


def test_pvp_instruction_reaches_the_narrator_on_a_real_turn_and_on_a_round(client):
    capture: list = []
    override_transport(client, make_v2_transport(capture=capture))
    aid, mira = _shared(client)

    def narrated():
        return [call for call in capture if call.get("stream")][-1]["messages"][0]["content"]

    # Turno comum numa mesa compartilhada (rodada simultânea desligada).
    assert "event: done" in mira.post(f"/api/adventures/{aid}/action",
                                      json={"type": "do", "text": "empurra Kael"}).text
    assert coop.NO_PVP_LINE in narrated()
    client.patch(f"/api/adventures/{aid}/coop", json={"pvp": True})
    assert "event: done" in client.post(f"/api/adventures/{aid}/action",
                                        json={"type": "do", "text": "revida"}).text
    assert coop.NO_PVP_LINE not in narrated()

    # Rodada simultânea: a mesma regra vale para a narração única da rodada.
    client.patch(f"/api/adventures/{aid}/coop", json={"enabled": True, "pvp": False})
    _intent(client, aid, "saca a espada", "a")
    _intent(mira, aid, "recua", "b")
    assert "event: done" in _resolve(client, aid).text
    assert coop.NO_PVP_LINE in narrated()
    client.patch(f"/api/adventures/{aid}/coop", json={"pvp": True})
    _intent(client, aid, "ataca Lira", "c")
    _intent(mira, aid, "apara o golpe", "d")
    assert "event: done" in _resolve(client, aid).text
    assert coop.NO_PVP_LINE not in narrated()


def test_migration_049_adds_the_table_columns_to_an_old_database(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(path))
    db.init_db()
    conn = sqlite3.connect(path)
    for table, column in (("coop_tables", "max_seats"), ("coop_tables", "pvp"),
                          ("coop_rounds", "npc_lines"), ("coop_chat", "to_user")):
        conn.execute(f"ALTER TABLE {table} DROP COLUMN {column}")
    conn.execute("DELETE FROM schema_migrations WHERE number=49")
    conn.commit()
    conn.close()
    db.init_db()
    conn = sqlite3.connect(path)
    cols = {table: {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
            for table in ("coop_tables", "coop_rounds", "coop_chat")}
    conn.close()
    assert {"max_seats", "round_timer_s", "turn_timeout_s", "pvp", "chat_rev"} <= cols["coop_tables"]
    assert {"timer_started_at", "npc_lines"} <= cols["coop_rounds"]
    assert {"kind", "to_user", "reply_to", "edited_at", "deleted_at"} <= cols["coop_chat"]


def test_migration_058_adds_the_gm_timeout_rule_and_the_timer_pause(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(path))
    db.init_db()
    conn = sqlite3.connect(path)
    conn.execute("INSERT INTO adventures(id, title, created_at, updated_at) VALUES('a1','Mesa','x','x')")
    conn.execute("INSERT INTO coop_tables(adventure_id, enabled, updated_at) VALUES('a1', 1, 'x')")
    conn.execute("ALTER TABLE coop_tables DROP COLUMN gm_timeout")
    conn.execute("ALTER TABLE coop_rounds DROP COLUMN timer_paused_at")
    conn.execute("DELETE FROM schema_migrations WHERE number=58")
    conn.commit()
    conn.close()
    db.init_db()
    with db.session() as conn:
        # Mesa que já existia ganha o padrão: resolver sozinha.
        assert coop.table_config(conn, "a1")["gm_timeout"] == "resolve"
        assert coop.current_round(conn, "a1")["timer_paused_at"] is None
