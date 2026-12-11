"""Perguntar ao narrador fora da ficção: responde sem gravar nada e só com o que
quem pergunta pode ver."""

from __future__ import annotations

import json

from app import db, users, world_map
from app.sim import state as sim_state, world
from test_v2 import make_v2_transport, override_transport

SECRET_PLACE = "Cripta-Que-Ninguem-Achou"
SECRET_ENTRY = "ossos-sob-a-capela-ZX81"


def _login(client, username, password):
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def _table(client) -> dict:
    """Aventura do tester com a Mira de convidada e um local ainda na névoa."""
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    adv = client.post("/api/adventures", json={
        "title": "Vale", "plot_essentials": "Um vale cercado por montanhas."}).json()
    aid = adv["id"]
    assert client.post(f"/api/adventures/{aid}/sharing", json={"username": "Mira"}).status_code == 201
    with db.session() as conn:
        db.update_adventure(conn, aid, story_summary="O grupo chegou à vila ao anoitecer.")
        village = db.insert_card(conn, aid, type="location", title="Vila", entry="Casas de pedra.")
        crypt = db.insert_card(conn, aid, type="location", title=SECRET_PLACE, entry=SECRET_ENTRY)
        db.insert_card(conn, aid, type="character", title="Ferreira Ana",
                       entry="Forja as ferraduras da vila.", triggers=["Ana"])
        world_map.set_current_location(conn, aid, village["id"])
        world_map.ensure_link(conn, aid, village["id"], crypt["id"], discovered=False)
        seq = (db.max_seq(conn, aid) or 0) + 1
        db.insert_action(conn, aid, seq, "do", "\n> You bato na porta da forja\n")
        db.insert_action(conn, aid, seq + 1, "continue", "Ana abre a porta com um martelo na mão.")
    return {"adv": aid, "crypt": crypt["id"]}


def _snapshot(adventure_id) -> dict:
    with db.session() as conn:
        count = lambda table: conn.execute(  # noqa: E731
            f"SELECT COUNT(*) FROM {table} WHERE adventure_id=?", (adventure_id,)).fetchone()[0]
        adventure = db.get_adventure(conn, adventure_id)
        return {
            "actions": [(a["id"], a["seq"], a["type"], a["text"]) for a in db.list_actions(conn, adventure_id)],
            "memories": count("memories"),
            "npc_memories": count("npc_memories"),
            "intents": count("pending_intents"),
            "journal": count("journal_entries"),
            "summary": adventure["story_summary"],
            "sim": adventure.get("sim_state"),
            "turn_user": adventure.get("turn_user"),
        }


def _system(payload: dict) -> str:
    return next(m["content"] for m in payload["messages"] if m["role"] == "system")


def test_ask_answers_from_the_story_and_writes_nothing(client):
    calls: list = []
    override_transport(client, make_v2_transport("Você bateu na forja e Ana abriu.", capture=calls))
    ids = _table(client)
    assert client.put(f"/api/adventures/{ids['adv']}/character", json={
        "title": "Tessa", "entry": "Caçadora de recompensas.",
        "sheet": {"appearance": "capa verde", "status": "alive"}}).status_code == 200
    before = _snapshot(ids["adv"])

    res = client.post(f"/api/adventures/{ids['adv']}/ask",
                      json={"question": "O que aconteceu na forja?"})

    assert res.status_code == 200, res.text
    assert res.json() == {"answer": "Você bateu na forja e Ana abriu."}
    # Nenhuma ação, memória, intenção ou entrada de journal: a história não andou.
    assert _snapshot(ids["adv"]) == before
    assert len(calls) == 1 and not calls[0].get("stream")
    system = _system(calls[0])
    assert "fora da ficção" in system
    assert "O grupo chegou à vila ao anoitecer." in system          # resumo
    assert "Ana abre a porta com um martelo na mão." in system      # últimos turnos
    assert "Forja as ferraduras da vila." in system                 # card visível
    assert "Tessa" in system and "capa verde" in system              # a própria ficha
    assert calls[0]["messages"][-1] == {"role": "user", "content": "O que aconteceu na forja?"}
    # A narração seguinte não vê a pergunta: ela nunca entrou na história.
    turn = client.post(f"/api/adventures/{ids['adv']}/action", json={"type": "do", "text": "entro"})
    assert turn.status_code == 200 and "event: done" in turn.text
    narrator = json.dumps([c for c in calls if c.get("stream")][-1], ensure_ascii=False)
    assert "O que aconteceu na forja?" not in narrator


def test_ask_hides_from_a_guest_the_cards_the_guest_cannot_see(client):
    calls: list = []
    override_transport(client, make_v2_transport("Não sei.", capture=calls))
    ids = _table(client)
    owner = client.headers["Authorization"]

    assert client.post(f"/api/adventures/{ids['adv']}/ask",
                       json={"question": f"O que é {SECRET_PLACE}?"}).status_code == 200
    # O dono vê o local escondido, como na lista de cards dele.
    assert SECRET_ENTRY in _system(calls[-1])

    _login(client, "Mira", "mira-pass")
    listed = client.get(f"/api/adventures/{ids['adv']}/cards").json()
    assert ids["crypt"] not in {card["id"] for card in listed}
    before = _snapshot(ids["adv"])
    res = client.post(f"/api/adventures/{ids['adv']}/ask",
                      json={"question": f"O que é {SECRET_PLACE}?"})
    assert res.status_code == 200, res.text
    guest = json.dumps(calls[-1]["messages"][0], ensure_ascii=False)
    assert SECRET_ENTRY not in guest
    # O nome só aparece na pergunta que a própria convidada digitou.
    assert SECRET_PLACE not in guest
    assert "Casas de pedra." in guest and "Forja as ferraduras da vila." in guest
    assert _snapshot(ids["adv"]) == before

    # Depois que o mapa revela o local, a convidada passa a tê-lo no material.
    client.headers["Authorization"] = owner
    assert client.post(f"/api/adventures/{ids['adv']}/map/reveal/{ids['crypt']}").status_code == 200
    _login(client, "Mira", "mira-pass")
    client.post(f"/api/adventures/{ids['adv']}/ask", json={"question": "E a cripta?"})
    assert SECRET_ENTRY in _system(calls[-1])


def test_ask_is_closed_to_people_outside_the_table_and_validates_the_question(client):
    override_transport(client, make_v2_transport("ok"))
    ids = _table(client)
    assert client.post(f"/api/adventures/{ids['adv']}/ask", json={"question": "   "}).status_code == 400
    assert client.post(f"/api/adventures/{ids['adv']}/ask", json={"question": ""}).status_code == 422
    assert client.post(f"/api/adventures/{ids['adv']}/ask",
                       json={"question": "x" * 601}).status_code == 422
    with db.session() as conn:
        users.create_user(conn, "Nina", "nina-pass")
    _login(client, "Nina", "nina-pass")
    assert client.post(f"/api/adventures/{ids['adv']}/ask",
                       json={"question": "Quem é Ana?"}).status_code == 404


def test_ask_prepends_the_world_prompt_and_carries_the_session_history(client):
    calls: list = []
    override_transport(client, make_v2_transport("Use o d20.", capture=calls))
    ids = _table(client)
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, ids["adv"]))
        world.install(sim, {"ask_narrator_prompt": "Responda como o Arquivista do Vale."})
        db.set_sim_state(conn, ids["adv"], sim)

    res = client.post(f"/api/adventures/{ids['adv']}/ask", json={
        "question": "E para escalar?",
        "history": [{"question": "Como funciona um teste?", "answer": "Rola-se um dado."}],
    })

    assert res.status_code == 200, res.text
    messages = calls[-1]["messages"]
    assert messages[0]["content"].startswith("Responda como o Arquivista do Vale.")
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert messages[1]["content"] == "Como funciona um teste?"
    assert messages[2]["content"] == "Rola-se um dado."
    assert messages[3]["content"] == "E para escalar?"


def test_world_config_accepts_the_play_screen_keys():
    clean, errors, warnings = world.validate({
        "ask_narrator_prompt": "  Fale  pouco. ", "start_view": "cena"})
    assert not errors and not warnings
    assert clean == {"ask_narrator_prompt": "Fale pouco.", "start_view": "cena"}
    _clean, errors, _warnings = world.validate({"start_view": "filme", "ask_narrator_prompt": 3})
    assert len(errors) == 2
    sim = sim_state.empty()
    world.install(sim, {"start_view": "cena"})
    assert world.section(sim, "start_view") == "cena"
