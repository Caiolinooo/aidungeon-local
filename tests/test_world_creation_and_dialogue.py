"""A generated world enters play with its map, hero and remembered conversations."""
import json
from uuid import uuid4

from app import db, llm_client, world_map
from conftest import TEST_AUTH_USER


def entry(name):
    return {"name": name, "description": "Uma escolha difícil no porto."}


def test_generate_play_and_talk(client, monkeypatch):
    from app import assistant
    blueprint = {"locations": [entry("Porto"), entry("Mina")], "npcs": [entry("Ana")],
                 "heroes": [entry("Brisa")], "equipment": entry("Anel"), "faction": entry("Guarda"),
                 "openings": [entry("Encontro"), entry("Chegada")]}
    monkeypatch.setattr(assistant, "_chat_object", lambda *a, **kw: blueprint)
    generated = client.post("/api/scenarios/world/generate", json={"title": "Costa", "description": "Uma ilha."})
    assert generated.status_code == 201, generated.text
    scenario = generated.json()
    result = client.post("/api/adventures", json={"scenario_id": scenario["id"], "premade_name": "Brisa",
                         "start_id": scenario["story_starts"][1]["id"]})
    assert result.status_code == 201, result.text
    adventure = result.json()
    aid = adventure["id"]
    npc = next(c for c in adventure["story_cards"] if c["title"] == "Ana")
    path = f"/api/adventures/{aid}/cards/{npc['id']}/chat"
    payload = {"text": "Guarde o meu segredo.", "request_id": str(uuid4())}
    monkeypatch.setattr(llm_client, "chat_completion", lambda *a, **kw: "Eu prometo.")
    assert client.post(path, json=payload).status_code == 200
    assert "Eu prometo." in client.post(path, json=payload).json()["text"]
    assert len(client.get(path).json()["lines"]) == 1
    sold = client.post(f"/api/adventures/{aid}/sim/action", json={"kind": "sell", "item": "Anel"})
    assert sold.status_code == 200, sold.text
    assert all(r["name"] != "Anel" for r in sold.json()["actor"]["inventory"])
    with db.session() as conn:
        assert len(db.list_npc_memories(conn, aid, npc["id"])) == 1
        assert len(db.list_actions(conn, aid)) == 1
        assert world_map.current_location(conn, aid)["title"] == "Porto"
        assert db.player_character(conn, aid, TEST_AUTH_USER)["title"] == "Brisa"



def test_creator_import(client, monkeypatch):
    from app import voyage_creator
    draft = {"world": {"title": "Rascunho", "initialGameState": {"entities": {
        "lugar": {"id": "lugar", "components": {"Location": entry("Farol")}},
        "hero": {"id": "hero", "components": {"PremadeCharacter": entry("Ana")}},
        "start": {"id": "start", "components": {"StoryStart": entry("Visita")}},
        "script": {"id": "script", "components": {"TriggerDefinition": entry("Evento")}},
    }}}}
    monkeypatch.setattr(voyage_creator, "fetch", lambda *args: draft)
    r = client.post("/api/scenarios/creator/voyage/worlds/world1/import", headers={"X-Voyage-Key": "test"})
    assert r.status_code == 201, r.text
    assert r.json()["skipped"] == {"TriggerDefinition": 1}
    scenario = client.get("/api/scenarios/" + r.json()["id"]).json()
    assert scenario["world_summary"]["premade"][0]["name"] == "Ana"
    assert scenario["story_starts"][0]["title"] == "Visita"


def test_custom_hero_and_mode_at_creation(client):
    from app import starter_worlds
    from app.sim import state
    with db.session() as conn:
        rows = starter_worlds.seed(conn, TEST_AUTH_USER)
    publication = next(row for row in rows if row["title"] == "O Sertão das Sete Luas")
    r = client.post("/api/adventures", json={"publication_id": publication["publication_id"],
                    "initial_mode": "cabra-macho", "character_name": "Luz", "character_background": "Cantadora."})
    assert r.status_code == 201, r.text
    with db.session() as conn:
        aid = r.json()["id"]
        assert state.load(db.get_adventure(conn, aid))["mode"] == "cabra-macho"
        assert db.player_character(conn, aid, TEST_AUTH_USER)["entry"] == "Cantadora."


def test_public_setup_preserves_selected_openings_and_difficulty(client):
    options = {"title": "Ilha", "description": "Uma vila", "source": "https://voyage.io/world/1/ilha",
               "starts": [entry("Cais"), entry("Praça")], "heroes": [entry("Barqueira")],
               "modes": [entry("Medium"), entry("Hard")]}
    created = client.post("/api/scenarios/world/import-setup", json=options)
    assert created.status_code == 201, created.text
    s = created.json()
    assert [row["title"] for row in s["story_starts"]] == ["Cais", "Praça"]
    assert [row["id"] for row in s["world_summary"]["mode_options"]] == ["medium", "hard"]
    result = client.post("/api/adventures", json={"scenario_id": s["id"], "premade_name": "Barqueira",
                         "start_id": s["story_starts"][1]["id"], "initial_mode": "hard"})
    assert result.status_code == 201, result.text
    with db.session() as conn:
        assert db.player_character(conn, result.json()["id"], TEST_AUTH_USER)["title"] == "Barqueira"


# ------------------------------------------- conversa particular com o NPC

def _login(client, username, password):
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def _say(client, path, text):
    res = client.post(path, json={"text": text, "request_id": str(uuid4())})
    assert res.status_code == 200, res.text
    return res.json()["text"]


def _chat_table(client, transport_capture=None, reply="Eu prometo guardar a chave do farol."):
    """Aventura do tester com a Mira de convidada e a NPC Ana; cada um com personagem."""
    from app import users
    from test_v2 import make_v2_transport, override_transport
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    override_transport(client, make_v2_transport(reply, capture=transport_capture))
    aid = client.post("/api/adventures", json={"title": "Farol"}).json()["id"]
    assert client.post(f"/api/adventures/{aid}/sharing", json={"username": "Mira"}).status_code == 201
    with db.session() as conn:
        ana = db.insert_card(conn, aid, type="character", title="Ana",
                             entry="Guardiã do farol.", triggers=["Ana"])
    owner = client.headers["Authorization"]
    for login, title in ((None, "Tessa"), (("Mira", "mira-pass"), "Mira Vento")):
        if login:
            _login(client, *login)
        assert client.put(f"/api/adventures/{aid}/character", json={
            "title": title, "sheet": {"appearance": title, "status": "alive"}}).status_code == 200
    client.headers["Authorization"] = owner
    return {"adv": aid, "ana": ana["id"], "owner": owner,
            "chat": f"/api/adventures/{aid}/cards/{ana['id']}/chat"}


def test_npc_chat_history_is_private_to_each_player(client):
    calls: list = []
    ids = _chat_table(client, calls)
    mine = _say(client, ids["chat"], "Guarde a chave do farol para mim.")
    assert mine.startswith("Tessa: Guarde a chave do farol para mim.")

    _login(client, "Mira", "mira-pass")
    # A convidada abre a conversa vazia: a fala do dono não aparece para ela.
    assert client.get(ids["chat"]).json() == {"lines": []}
    before = len(calls)
    hers = _say(client, ids["chat"], "Você viu o Tessa passar por aqui?")
    assert hers.startswith("Mira Vento: Você viu o Tessa passar por aqui?")
    # A conversa anterior que foi ao modelo não leva a fala particular do dono.
    assert "Guarde a chave do farol para mim." not in json.dumps(calls[before:], ensure_ascii=False)
    assert client.get(ids["chat"]).json()["lines"] == [hers]
    shown = client.get(f"/api/adventures/{ids['adv']}/cards/{ids['ana']}/memories").json()["memories"]
    assert [row["text"] for row in shown if row["kind"] == "dialogue"] == [hers]

    client.headers["Authorization"] = ids["owner"]
    assert client.get(ids["chat"]).json()["lines"] == [mine]
    shown = client.get(f"/api/adventures/{ids['adv']}/cards/{ids['ana']}/memories").json()["memories"]
    assert [row["text"] for row in shown if row["kind"] == "dialogue"] == [mine]
    # A fala da convidada, mais nova, não derruba a próxima fala do dono.
    again = _say(client, ids["chat"], "Obrigado.")
    assert client.get(ids["chat"]).json()["lines"] == [mine, again]
    with db.session() as conn:
        rows = conn.execute(
            "SELECT username FROM npc_memories WHERE adventure_id=? AND kind='dialogue' "
            "ORDER BY rowid", (ids["adv"],)).fetchall()
    assert [row["username"] for row in rows] == [TEST_AUTH_USER, "Mira", TEST_AUTH_USER]


def test_npc_chat_lines_from_before_the_owner_column_go_to_whoever_spoke(client):
    ids = _chat_table(client)
    with db.session() as conn:
        for text in ("Tessa: Oi, Ana.\nAna: Olá.", "Mira Vento: Tenho um segredo.\nAna: Conte.",
                     "Alguém: linha órfã\nAna: Hm."):
            db.insert_npc_memory(conn, adventure_id=ids["adv"], card_id=ids["ana"],
                                 kind="dialogue", text=text)
    assert client.get(ids["chat"]).json()["lines"] == ["Tessa: Oi, Ana.\nAna: Olá."]
    _login(client, "Mira", "mira-pass")
    assert client.get(ids["chat"]).json()["lines"] == ["Mira Vento: Tenho um segredo.\nAna: Conte."]

    # Aventura sem convidados: o dono continua vendo todo o histórico antigo.
    client.headers["Authorization"] = ids["owner"]
    solo = client.post("/api/adventures", json={"title": "Só eu"}).json()["id"]
    with db.session() as conn:
        bo = db.insert_card(conn, solo, type="character", title="Bo", entry="Barqueiro.")
        db.insert_npc_memory(conn, adventure_id=solo, card_id=bo["id"], kind="dialogue",
                             text="Nome Antigo: Oi.\nBo: Oi.")
    assert len(client.get(f"/api/adventures/{solo}/cards/{bo['id']}/chat").json()["lines"]) == 1


def test_a_promise_made_in_chat_reaches_the_narrator_and_survives_retry_and_undo(client):
    calls: list = []
    ids = _chat_table(client, calls)
    aid = ids["adv"]
    line = _say(client, ids["chat"], "Guarde a chave do farol para mim.")
    assert "Eu prometo guardar a chave do farol." in line

    turn = client.post(f"/api/adventures/{aid}/action", json={"type": "do", "text": "procuro a Ana no farol"})
    assert turn.status_code == 200 and "event: done" in turn.text, turn.text
    narrator = json.dumps([c for c in calls if c.get("stream")][-1], ensure_ascii=False)
    # A promessa feita em particular está no prompt do narrador do turno seguinte.
    assert "Eu prometo guardar a chave do farol." in narrator
    assert "Guarde a chave do farol para mim." in narrator

    # Uma conversa depois do turno não some quando a narração é refeita ou desfeita.
    later = _say(client, ids["chat"], "E não conte a ninguém.")
    retried = client.post(f"/api/adventures/{aid}/retry")
    assert retried.status_code == 200 and "event: done" in retried.text, retried.text
    assert client.get(ids["chat"]).json()["lines"] == [line, later]
    undone = client.post(f"/api/adventures/{aid}/undo")
    assert undone.status_code == 200, undone.text
    assert client.get(ids["chat"]).json()["lines"] == [line, later]
    with db.session() as conn:
        rows = conn.execute(
            "SELECT text, username FROM npc_memories WHERE adventure_id=? AND kind='dialogue' "
            "ORDER BY created_at, rowid", (aid,)).fetchall()
    # Quem falou e a ordem continuam gravados depois do desfazer.
    assert [(row["text"], row["username"]) for row in rows] == [
        (line, TEST_AUTH_USER), (later, TEST_AUTH_USER)]


def test_world_undo_keeps_private_dialogue_newer_than_the_turn(tmp_db):
    from app import game_engine
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Refazer")
        ana = db.insert_card(conn, adv["id"], type="character", title="Ana")
        db.insert_npc_memory(conn, adventure_id=adv["id"], card_id=ana["id"], kind="event", text="antes")
        mark = conn.execute("SELECT MAX(rowid) FROM npc_memories").fetchone()[0]
        db.insert_npc_memory(conn, adventure_id=adv["id"], card_id=ana["id"], kind="event", text="do turno")
        db.insert_npc_memory(conn, adventure_id=adv["id"], card_id=ana["id"], kind="dialogue",
                             text="Tessa: oi\nAna: oi")
        game_engine._world_undo_apply(conn, adv["id"], {"before": {}, "after": {}, "memory_rowid": mark})
        left = [row["text"] for row in conn.execute(
            "SELECT text FROM npc_memories WHERE adventure_id=? ORDER BY rowid", (adv["id"],))]
    assert left == ["antes", "Tessa: oi\nAna: oi"]


# ---------------------------------------------------- frases de abertura

def test_chat_starters_offer_three_lines_cached_per_npc_and_turn(client):
    calls: list = []
    reply = json.dumps(["Ana, o farol aguenta outra tempestade?", "Pode me emprestar a lanterna?",
                        "Há quanto tempo você vive aqui sozinha?", "sobra"], ensure_ascii=False)
    ids = _chat_table(client, calls, reply=reply)
    path = ids["chat"] + "/starters"
    with db.session() as conn:
        before = (len(db.list_actions(conn, ids["adv"])),
                  conn.execute("SELECT COUNT(*) FROM npc_memories").fetchone()[0])

    first = client.get(path)
    assert first.status_code == 200, first.text
    assert first.json() == {"source": "llm", "starters": [
        "Ana, o farol aguenta outra tempestade?", "Pode me emprestar a lanterna?",
        "Há quanto tempo você vive aqui sozinha?"]}
    assert len(calls) == 1
    system = calls[0]["messages"][0]["content"]
    assert "Guardiã do farol." in system and "Tessa" in system
    # Mesmo NPC, mesmo turno: sai do cache, sem outra chamada ao modelo.
    assert client.get(path).json() == first.json()
    assert len(calls) == 1
    # As frases só preenchem o campo: nada foi enviado nem gravado.
    with db.session() as conn:
        assert before == (len(db.list_actions(conn, ids["adv"])),
                          conn.execute("SELECT COUNT(*) FROM npc_memories").fetchone()[0])
    assert client.get(ids["chat"]).json() == {"lines": []}

    # Outro jogador tem as próprias frases; turno novo pede frases novas.
    _login(client, "Mira", "mira-pass")
    assert client.get(path).status_code == 200
    assert len(calls) == 2
    client.headers["Authorization"] = ids["owner"]
    with db.session() as conn:
        db.insert_action(conn, ids["adv"], (db.max_seq(conn, ids["adv"]) or 0) + 1,
                         "continue", "A maré sobe.")
    assert client.get(path).status_code == 200
    assert len(calls) == 3


def test_chat_starters_fall_back_when_the_model_fails_and_skip_who_cannot_talk(client):
    from test_v2 import make_v2_transport, override_transport
    ids = _chat_table(client, reply="isto não é uma lista")
    path = ids["chat"] + "/starters"
    got = client.get(path).json()
    assert got["source"] == "fallback" and len(got["starters"]) == 3
    assert got["starters"][0].startswith("Ana")
    override_transport(client, make_v2_transport(fail="connect"))
    assert client.get(path).json()["source"] == "fallback"
    with db.session() as conn:
        dead = db.insert_card(conn, ids["adv"], type="character", title="Rui",
                              sheet=json.dumps({"status": "dead"}))
    assert client.get(f"/api/adventures/{ids['adv']}/cards/{dead['id']}/chat/starters").json() == {
        "starters": [], "source": "none"}
