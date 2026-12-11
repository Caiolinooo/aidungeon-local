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
                                      "deadline": None, "expired": False}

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


def test_game_master_still_resolves_after_the_timer(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira = _table(client, dm=True, owner_character=False)
    with db.session() as conn:
        users.create_user(conn, "Rui", "rui-pass")
    client.post(f"/api/adventures/{aid}/sharing", json={"username": "Rui"})
    rui = _second(client, "Rui", "rui-pass")
    _character(rui, aid, "Tavo")
    client.patch(f"/api/adventures/{aid}/coop", json={"round_timer_s": 60})
    _intent(mira, aid, "observa", "a")
    _later(monkeypatch, 90)
    assert mira.get(f"/api/adventures/{aid}/coop").json()["round"]["can_resolve"] is False
    assert _resolve(mira, aid).status_code == 409
    assert "event: done" in _resolve(client, aid).text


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
