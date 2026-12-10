"""Mesa cooperativa: rodada simultânea, uma resolução, chat fora da história."""

from __future__ import annotations

import json
import threading
import time

import httpx
from fastapi.testclient import TestClient

from app import coop, db, users
from conftest import sse_body
from test_v2 import make_v2_transport, override_transport


def _login(client, username, password):
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def _second(client, username, password) -> TestClient:
    other = TestClient(client.app)
    _login(other, username, password)
    return other


def _character(c, aid, title):
    res = c.put(f"/api/adventures/{aid}/character",
                json={"title": title, "sheet": {"appearance": title, "status": "alive"}})
    assert res.status_code == 200, res.text


def _table(client, *, dm=False, owner_character=True, policy=None):
    """Dono `tester` (Kael) + Mira (Lira) numa mesa com rodada ligada."""
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    aid = client.post("/api/adventures", json={"title": "Mesa"}).json()["id"]
    with db.session() as conn:
        db.insert_action(conn, aid, 0, "start", "O portão range.")
    assert client.post(f"/api/adventures/{aid}/sharing",
                       json={"username": "Mira"}).status_code == 201
    if owner_character:
        _character(client, aid, "Kael")
    if dm:
        assert client.patch(f"/api/adventures/{aid}", json={"dm_mode": True}).status_code == 200
    body = {"enabled": True, **({"absence_policy": policy} if policy else {})}
    res = client.patch(f"/api/adventures/{aid}/coop", json=body)
    assert res.status_code == 200, res.text
    mira = _second(client, "Mira", "mira-pass")
    _character(mira, aid, "Lira")
    return aid, mira


def _intent(c, aid, text, client_id="", type_="do"):
    return c.put(f"/api/adventures/{aid}/coop/intent",
                 json={"type": type_, "text": text, "client_id": client_id})


def _resolve(c, aid, round_id=""):
    return c.post(f"/api/adventures/{aid}/coop/resolve", json={"round_id": round_id})


def _stories(aid):
    with db.session() as conn:
        return [a for a in db.list_actions(conn, aid) if a["type"] == "story"]


def test_solo_adventure_keeps_the_old_flow(client):
    override_transport(client, make_v2_transport())
    aid = client.post("/api/adventures", json={"title": "Solo"}).json()["id"]
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["enabled"] is False and "round" not in view
    res = client.post(f"/api/adventures/{aid}/action", json={"type": "do", "text": "look"})
    assert res.status_code == 200 and "event: done" in res.text
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM coop_rounds").fetchone()[0] == 0


def test_access_owner_only_settings_and_outsider_404(client):
    aid, mira = _table(client)
    assert mira.patch(f"/api/adventures/{aid}/coop", json={"enabled": False}).status_code == 403
    assert mira.post(f"/api/adventures/{aid}/coop/invites").status_code == 403
    assert mira.post(f"/api/adventures/{aid}/coop/players/tester",
                     json={"status": "absent"}).status_code == 403
    with db.session() as conn:
        users.create_user(conn, "Nina", "nina-pass")
    nina = _second(client, "Nina", "nina-pass")
    assert nina.get(f"/api/adventures/{aid}/coop").status_code == 404
    assert _intent(nina, aid, "roubar").status_code == 404
    assert nina.post(f"/api/adventures/{aid}/coop/chat",
                     json={"text": "oi"}).status_code == 404
    assert _resolve(nina, aid).status_code == 404


def test_two_players_one_resolution_with_both_intents(client):
    capture: list = []
    override_transport(client, make_v2_transport(capture=capture))
    aid, mira = _table(client)

    blocked = client.post(f"/api/adventures/{aid}/action", json={"type": "do", "text": "x"})
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "coop_round"

    assert _intent(client, aid, "empurra o portão", "c-1").status_code == 200
    seen = mira.get(f"/api/adventures/{aid}/coop").json()
    assert "empurra o portão" not in json.dumps(seen, ensure_ascii=False)   # texto alheio fica oculto
    assert [p["username"] for p in seen["round"]["ready"]] == ["tester"]
    assert seen["round"]["can_resolve"] is False
    assert "Lira" in seen["round"]["blocked_reason"]
    early = _resolve(client, aid)
    assert early.status_code == 409 and early.json()["error"]["code"] == "round_not_ready"

    assert _intent(mira, aid, "Cuidado!", "m-1", "say").status_code == 200
    owner_view = client.get(f"/api/adventures/{aid}/coop").json()
    assert owner_view["round"]["can_resolve"] is True
    assert {i["text"] for i in owner_view["round"]["intents"]} == {"empurra o portão", "Cuidado!"}

    round_id = owner_view["round"]["id"]
    res = _resolve(mira, aid, round_id)
    assert res.status_code == 200, res.text
    assert "event: done" in res.text

    stories = _stories(aid)
    assert len(stories) == 1
    text = stories[0]["text"]
    assert "> Kael: empurra o portão" in text and '> Lira says "Cuidado!"' in text
    prompt = json.dumps(capture[-1], ensure_ascii=False)
    assert "empurra o portão" in prompt and "Cuidado!" in prompt

    with db.session() as conn:
        done = coop.get_round(conn, round_id)
    assert done["status"] == "resolved" and done["action_id"] == stories[0]["id"]
    nxt = client.get(f"/api/adventures/{aid}/coop").json()
    assert nxt["round"]["number"] == 2 and nxt["round"]["ready"] == []
    assert nxt["last_round"]["action_id"] == stories[0]["id"]
    # Depois de resolvida, o texto dos dois fica na história para todos.
    assert "empurra o portão" in json.dumps(mira.get(f"/api/adventures/{aid}").json(), ensure_ascii=False)


def test_retries_are_idempotent(client):
    override_transport(client, make_v2_transport())
    aid, mira = _table(client)
    first = _intent(mira, aid, "abre a porta", "same").json()["intent"]
    again = _intent(mira, aid, "abre a porta", "same").json()["intent"]
    assert first["replayed"] is False and again["replayed"] is True
    _intent(client, aid, "vigia", "own")
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM coop_intents").fetchone()[0] == 2
    round_id = client.get(f"/api/adventures/{aid}/coop").json()["round"]["id"]
    assert _resolve(client, aid, round_id).status_code == 200
    # A rede caiu e o cliente reenvia o mesmo pedido: nada cai na rodada 2.
    late = _intent(mira, aid, "abre a porta", "same").json()
    assert late["intent"]["replayed"] is True and late["intent"]["round_id"] == round_id
    assert late["coop"]["round"]["ready"] == []
    repeat = _resolve(client, aid, round_id)
    assert repeat.status_code == 409
    assert repeat.json()["error"]["code"] == "round_already_resolved"
    assert len(_stories(aid)) == 1


def test_concurrent_resolvers_produce_exactly_one_turn(client):
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "mock-model"}]})
        payload = json.loads(request.content.decode("utf-8"))
        if payload.get("stream"):
            time.sleep(0.3)
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=sse_body(("O portão", " cede.")))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    override_transport(client, httpx.MockTransport(handler))
    aid, mira = _table(client)
    _intent(client, aid, "empurra", "a")
    _intent(mira, aid, "puxa", "b")
    round_id = client.get(f"/api/adventures/{aid}/coop").json()["round"]["id"]
    results: list = []
    barrier = threading.Barrier(4)

    def go(c):
        barrier.wait()
        results.append(_resolve(c, aid, round_id))

    threads = [threading.Thread(target=go, args=(c,))
               for c in (client, mira, client, mira)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    ok = [r for r in results if r.status_code == 200]
    assert len(ok) == 1, [(r.status_code, r.text[:120]) for r in results]
    assert all(r.status_code == 409 for r in results if r not in ok)
    assert len(_stories(aid)) == 1
    with db.session() as conn:
        assert coop.get_round(conn, round_id)["status"] == "resolved"


def test_failed_narration_keeps_one_turn_and_cancel_reopens(client):
    aid, mira = _table(client)
    _intent(client, aid, "salta", "a")
    _intent(mira, aid, "corre", "b")
    round_id = client.get(f"/api/adventures/{aid}/coop").json()["round"]["id"]
    override_transport(client, make_v2_transport(fail="connect"))
    failed = _resolve(client, aid, round_id)
    assert "event: error" in failed.text
    # O motor guarda a ação do jogador quando o narrador cai: a rodada não se repete.
    stories = _stories(aid)
    assert len(stories) == 1
    with db.session() as conn:
        rnd = coop.get_round(conn, round_id)
    assert rnd["status"] == "resolved" and rnd["action_id"] == stories[0]["id"]
    override_transport(client, make_v2_transport())
    again = _resolve(client, aid, round_id)
    assert again.json()["error"]["code"] == "round_already_resolved"
    assert len(_stories(aid)) == 1

    # Cancelamento apaga a ação: a rodada volta aberta com as intenções.
    _intent(client, aid, "pula o fosso", "c")
    _intent(mira, aid, "joga a corda", "d")
    view = client.get(f"/api/adventures/{aid}/coop").json()
    second = view["round"]["id"]
    with db.session() as conn:
        adv = db.get_adventure(conn, aid)
        coop.begin(conn, adv, "tester", second)
    with db.session() as conn:
        assert coop.settle(conn, second) == "open"
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["round"]["id"] == second and len(view["round"]["ready"]) == 2
    assert "event: done" in _resolve(client, aid, second).text
    assert len(_stories(aid)) == 2


def test_table_chat_never_spends_a_turn_or_reaches_the_narrator(client):
    capture: list = []
    override_transport(client, make_v2_transport(capture=capture))
    aid, mira = _table(client)
    sent = mira.post(f"/api/adventures/{aid}/coop/chat",
                     json={"text": "plano secreto: flanquear", "client_id": "k1"})
    assert sent.status_code == 201
    dup = mira.post(f"/api/adventures/{aid}/coop/chat",
                    json={"text": "plano secreto: flanquear", "client_id": "k1"})
    assert dup.json()["message"]["id"] == sent.json()["message"]["id"]
    got = client.get(f"/api/adventures/{aid}/coop/chat").json()["messages"]
    assert [m["text"] for m in got] == ["plano secreto: flanquear"]
    after = client.get(f"/api/adventures/{aid}/coop/chat",
                       params={"after": got[-1]["id"]}).json()["messages"]
    assert after == []
    with db.session() as conn:
        assert len(db.list_actions(conn, aid)) == 1
        events_text = json.dumps([dict(r) for r in conn.execute(
            "SELECT payload_json FROM world_events").fetchall()])
    assert "flanquear" not in events_text
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["round"]["ready"] == []
    _intent(client, aid, "avança", "a")
    _intent(mira, aid, "segue", "b")
    assert "event: done" in _resolve(client, aid).text
    assert capture and all("flanquear" not in json.dumps(p, ensure_ascii=False) for p in capture)


def test_absence_policies_are_explicit(client, monkeypatch):
    override_transport(client, make_v2_transport())
    aid, mira = _table(client)
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["absence_policy"] == "wait" and "espera todos" in view["policy_text"]
    _intent(client, aid, "acende a tocha", "a")
    assert client.get(f"/api/adventures/{aid}/coop").json()["round"]["can_resolve"] is False
    marked = client.post(f"/api/adventures/{aid}/coop/players/Mira", json={"status": "absent"})
    assert marked.status_code == 200
    assert marked.json()["round"]["can_resolve"] is True
    back = client.post(f"/api/adventures/{aid}/coop/players/Mira", json={"status": "present"})
    assert back.json()["round"]["can_resolve"] is False

    client.patch(f"/api/adventures/{aid}/coop", json={"absence_policy": "present"})
    real = coop.is_present
    monkeypatch.setattr(coop, "is_present",
                        lambda adv, user: False if user == "Mira" else real(adv, user))
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert "pulado" in view["policy_text"]
    assert [p["username"] for p in view["round"]["absent"]] == ["Mira"]
    assert view["round"]["can_resolve"] is True
    assert "event: done" in _resolve(client, aid).text
    assert "Lira (ausente) fica em segundo plano" in _stories(aid)[0]["text"]


def test_game_master_reviews_before_resolving(client):
    capture: list = []
    override_transport(client, make_v2_transport(capture=capture))
    aid, mira = _table(client, dm=True, owner_character=False)
    gm = client.get(f"/api/adventures/{aid}/coop").json()
    assert gm["me"]["is_gm"] is True
    assert [s["username"] for s in gm["round"]["waiting"]] == ["Mira"]   # mestre não deve ação

    assert _intent(client, aid, "raio", "g").json()["error"]["code"] == "gm_uses_note"
    _intent(mira, aid, "mata o rei", "m1")
    assert mira.get(f"/api/adventures/{aid}/coop").json()["round"]["can_resolve"] is False
    assert _resolve(mira, aid).json()["error"]["code"] == "round_not_ready"
    client.post(f"/api/adventures/{aid}/coop/players/Mira",
                json={"status": "returned", "reply": "o rei está cercado de guardas"})
    mine = mira.get(f"/api/adventures/{aid}/coop").json()["round"]
    assert mine["my_intent"]["status"] == "returned"
    assert mine["my_intent"]["gm_reply"] == "o rei está cercado de guardas"
    assert mine["waiting"][0]["returned"] is True
    _intent(mira, aid, "observa os guardas", "m2")
    client.put(f"/api/adventures/{aid}/coop/note", json={"gm_note": "uma tempestade chega"})
    assert "tempestade" not in json.dumps(mira.get(f"/api/adventures/{aid}/coop").json(), ensure_ascii=False)
    assert "event: done" in _resolve(client, aid).text
    text = _stories(aid)[0]["text"]
    assert "observa os guardas" in text and "mata o rei" not in text
    assert "[Mestre: uma tempestade chega]" in text


def test_round_state_persists_and_stale_resolution_recovers(client):
    override_transport(client, make_v2_transport())
    aid, mira = _table(client)
    _intent(client, aid, "escala o muro", "a")
    _intent(mira, aid, "dá cobertura", "b")
    round_id = client.get(f"/api/adventures/{aid}/coop").json()["round"]["id"]
    with db.session() as conn:
        adv = db.get_adventure(conn, aid)
        coop.begin(conn, adv, "tester", round_id)
        conn.execute("UPDATE coop_rounds SET started_at='2020-01-01T00:00:00.000Z'")
    coop.reset()   # "reinício": presença em memória some, o banco fica
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["round"]["id"] == round_id and view["round"]["status"] == "open"
    assert len(view["round"]["ready"]) == 2

    with db.session() as conn:
        adv = db.get_adventure(conn, aid)
        _, text, _ = coop.begin(conn, adv, "tester", round_id)
        conn.execute("UPDATE coop_rounds SET started_at='2020-01-01T00:00:00.000Z'")
        db.insert_action(conn, aid, 1, "story", text, actor="tester")
    view = client.get(f"/api/adventures/{aid}/coop").json()
    assert view["round"]["number"] == 2
    with db.session() as conn:
        assert coop.get_round(conn, round_id)["status"] == "resolved"


def test_local_invite_code_joins_and_can_be_revoked(client):
    aid = client.post("/api/adventures", json={"title": "Mesa"}).json()["id"]
    with db.session() as conn:
        users.create_user(conn, "Nina", "nina-pass")
        users.create_user(conn, "Rui", "rui-pass")
    code = client.post(f"/api/adventures/{aid}/coop/invites").json()["code"]
    nina = _second(client, "Nina", "nina-pass")
    joined = nina.post("/api/coop/join", json={"code": code.lower()})
    assert joined.status_code == 200, joined.text
    assert joined.json() == {"adventure_id": aid, "joined": True, "needs_character": True}
    assert nina.get(f"/api/adventures/{aid}").status_code == 200
    assert nina.post("/api/coop/join", json={"code": code}).json()["joined"] is False
    assert client.delete(f"/api/adventures/{aid}/coop/invites/{code}").status_code == 200
    rui = _second(client, "Rui", "rui-pass")
    refused = rui.post("/api/coop/join", json={"code": code})
    assert refused.status_code == 404
    assert rui.get(f"/api/adventures/{aid}").status_code == 404
