"""Vozes do mundo: etiquetas, filtro e `voice_id` resolvido quando a aventura nasce."""

from __future__ import annotations

from app import auth, db, world_voices
from app.sim import state, world
from conftest import TEST_AUTH_SECRET

VOICES = [
    {"id": "Capitã", "name": "Capitã do porto", "voice": "F2", "speed": 0.9,
     "tags": ["Feminina", "adulta", "firme", "firme"]},
    {"name": "Velho pescador", "voice": "M3", "tags": ["masculina", "idosa", "rouca"]},
    {"id": "eco", "name": "Eco", "voice": "F1", "speed": 9},
]


def _user(name: str) -> dict:
    with db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role, created_at)"
                     " VALUES(?,?,?,?)", (name, "x", "user", "now"))
    return {"Authorization": f"Bearer {auth.make_token(name, TEST_AUTH_SECRET, ttl_h=1)}"}


def test_voices_key_is_cleaned_tagged_and_filtered():
    clean, errors, _warnings = world.validate({"voices": VOICES + [
        {"id": "capita", "name": "Repetida", "voice": "F3"}, {"name": "Sem voz"}, "x"]})
    assert errors == ["voices[3]: id repetido (capita)", "voices[4]: precisa de id (ou name) e voice",
                      "voices[5]: objeto {id, name, voice}"]
    assert clean["voices"] == [
        {"id": "capita", "name": "Capitã do porto", "voice": "F2", "speed": 0.9,
         "tags": ["feminina", "adulta", "firme"]},
        {"id": "velho-pescador", "name": "Velho pescador", "voice": "M3", "speed": 1.0,
         "tags": ["masculina", "idosa", "rouca"]},
        {"id": "eco", "name": "Eco", "voice": "F1", "speed": 2.0, "tags": []},
    ]
    assert world.validate({"voices": {}})[1] == ["voices: lista de {id, name, voice, speed, tags}"]
    voices = clean["voices"]
    assert [row["id"] for row in world_voices.filter_by_tags(voices, ["feminina"])] == ["capita"]
    assert [row["id"] for row in world_voices.filter_by_tags(voices, ["idosa", "rouca"])] == ["velho-pescador"]
    assert world_voices.filter_by_tags(voices, ["feminina", "idosa"]) == []
    assert len(world_voices.filter_by_tags(voices, [])) == 3
    assert world_voices.find(voices, "Capitã")["voice"] == "F2"
    assert world_voices.find(voices, "ninguem") is None
    sim = state.empty()
    world.install(sim, {"voices": VOICES})
    assert [row["id"] for row in sim["world"]["voices"]] == ["capita", "velho-pescador", "eco"]


def test_voice_ids_become_card_voices_when_the_adventure_is_created(client):
    made = client.post("/api/scenarios", json={
        "title": "Costa Cinzenta", "opening_text": "A maré sobe.",
        "story_cards": [
            {"title": "Ada Vane", "type": "character", "entry": "Capitã.", "voice_id": "capita"},
            {"title": "Tomé", "type": "character", "entry": "Pescador.", "voice_id": "sumida"},
            {"title": "Lia", "type": "character", "entry": "Cantora.", "voice": "F3", "voice_id": "eco"},
            {"title": "Porto", "type": "location", "entry": "Cais."},
        ]})
    assert made.status_code == 201, made.text
    scenario = made.json()
    assert {card["title"]: card.get("voice_id") for card in scenario["story_cards"]}["Ada Vane"] == "capita"
    config = {"rules": "d20", "voices": VOICES, "premade_characters": [
        {"name": "Bento", "description": "Marujo.", "voice_id": "velho-pescador"}]}
    saved = client.put(f"/api/scenarios/{scenario['id']}/world", json={"config": config})
    assert saved.status_code == 200, saved.text

    listed = client.get(f"/api/scenarios/{scenario['id']}/world-voices").json()
    assert [row["id"] for row in listed["voices"]] == ["capita", "velho-pescador", "eco"]
    assert listed["tag_groups"]["genero"] == ["feminina", "masculina", "neutra"]
    assert client.get(f"/api/scenarios/{scenario['id']}/world-voices",
                      headers=_user("estranha")).status_code == 403

    created = client.post("/api/adventures", json={"scenario_id": scenario["id"], "premade_name": "Bento"})
    assert created.status_code == 201, created.text
    body = created.json()
    adventure_id = body.get("id") or body["adventure"]["id"]
    with db.session() as conn:
        voices = {card["title"]: card["voice"] for card in db.list_cards(conn, adventure_id)}
    # id conhecido vira a voz; id desconhecido fica sem voz; voz escolhida à mão vale sem o id.
    assert voices["Ada Vane"] == "F2" and voices["Tomé"] == "" and voices["Porto"] == ""
    assert voices["Lia"] == "F1"
    assert voices["Bento"] == "M3"

    in_game = client.get(f"/api/adventures/{adventure_id}/world-voices")
    assert in_game.status_code == 200
    first = dict(in_game.json()["voices"][0])
    assert len(first.pop("voyage_id")) == 8   # id estável posto ao salvar o mundo
    assert first == {"id": "capita", "name": "Capitã do porto", "voice": "F2",
                     "speed": 0.9, "tags": ["feminina", "adulta", "firme"]}
    assert client.get(f"/api/adventures/{adventure_id}/world-voices",
                      headers=_user("estranha")).status_code == 404


def test_card_speed_follows_the_linked_world_voice():
    voices = world_voices.clean([
        {"id": "velho", "name": "Velho", "voice": "M1", "speed": 0.8},
        {"id": "garoto", "name": "Garoto", "voice": "M1", "speed": 1.3},
        {"id": "capita", "name": "Capitã", "voice": "F2", "speed": 0.9},
    ])[0]
    speed = world_voices.card_speed
    assert speed(voices, {"voice": "M1", "world_voice_id": "garoto"}) == 1.3
    assert speed(voices, {"voice": "M1", "world_voice_id": "velho"}) == 0.8
    # Voz trocada à mão depois da ligação: a ligação não vale mais.
    assert speed(voices, {"voice": "M3", "world_voice_id": "velho"}) == 1.0
    # Sem ligação: só vale quando uma única voz do mundo usa aquela voz do servidor.
    assert speed(voices, {"voice": "F2", "world_voice_id": ""}) == 0.9
    assert speed(voices, {"voice": "M1"}) == 1.0
    assert speed(voices, {"voice": ""}) == 1.0 and speed([], {"voice": "F2"}) == 1.0


def _adventure_with_cast(client) -> tuple[str, dict]:
    made = client.post("/api/scenarios", json={
        "title": "Feira", "opening_text": "A feira abre.",
        "story_cards": [
            {"title": "Velho Nilo", "type": "character", "entry": "Feirante.", "voice_id": "velho"},
            {"title": "Garoto Tito", "type": "character", "entry": "Ajudante.", "voice_id": "garoto"},
            {"title": "Dona Rosa", "type": "character", "entry": "Freguesa.", "voice": "F2"},
        ]}).json()
    config = {"rules": "d20", "voices": [
        {"id": "velho", "name": "Velho", "voice": "M1", "speed": 0.8},
        {"id": "garoto", "name": "Garoto", "voice": "M1", "speed": 1.3},
        {"id": "capita", "name": "Capitã", "voice": "F2", "speed": 0.9},
    ]}
    assert client.put(f"/api/scenarios/{made['id']}/world", json={"config": config}).status_code == 200
    body = client.post("/api/adventures", json={"scenario_id": made["id"]}).json()
    adventure_id = body.get("id") or body["adventure"]["id"]
    with db.session() as conn:
        cards = {card["title"]: card for card in db.list_cards(conn, adventure_id)}
    return adventure_id, cards


def test_plan_sends_the_world_voice_speed_of_each_speaker(client):
    adventure_id, cards = _adventure_with_cast(client)
    assert cards["Velho Nilo"]["world_voice_id"] == "velho" and cards["Velho Nilo"]["voice"] == "M1"
    assert cards["Garoto Tito"]["world_voice_id"] == "garoto"
    assert cards["Dona Rosa"]["world_voice_id"] == ""
    text = '"Devagar", disse Velho Nilo. "Depressa!", gritou Garoto Tito. "Bom dia", disse Dona Rosa.'
    planned = client.post("/api/tts/plan", json={"text": text, "adventure_id": adventure_id})
    assert planned.status_code == 200, planned.text
    voiced = [(item["text"], item["voice"], item["speed"])
              for item in planned.json()["segments"] if item["voice"]]
    # Duas vozes do mundo no mesmo preset saem cada uma na sua velocidade; a
    # ficha sem ligação pega a da única voz do mundo naquele preset.
    assert voiced == [("Devagar", "M1", 0.8), ("Depressa!", "M1", 1.3), ("Bom dia", "F2", 0.9)]
    assert all(item["speed"] == 1.0 for item in planned.json()["segments"] if not item["voice"])
    # A lista de fichas leva a velocidade de quem tem voz (fala solta da ficha).
    listed = {card["title"]: card for card in client.get(f"/api/adventures/{adventure_id}/cards").json()}
    assert listed["Velho Nilo"]["voice_speed"] == 0.8 and listed["Garoto Tito"]["voice_speed"] == 1.3
    assert listed["Dona Rosa"]["voice_speed"] == 0.9
    # Sem aventura: narrador só, em 1,0.
    alone = client.post("/api/tts/plan", json={"text": text}).json()["segments"]
    assert [(item["voice"], item["speed"]) for item in alone] == [(None, 1.0)]


def test_card_patch_links_and_unlinks_the_world_voice(client):
    adventure_id, cards = _adventure_with_cast(client)
    rosa, nilo = cards["Dona Rosa"]["id"], cards["Velho Nilo"]["id"]
    # Escolher uma voz do mundo: a voz do servidor vem junto.
    linked = client.patch(f"/api/adventures/{adventure_id}/cards/{rosa}", json={"voice_id": "garoto"})
    assert linked.status_code == 200, linked.text
    assert (linked.json()["voice"], linked.json()["world_voice_id"]) == ("M1", "garoto")
    # Trocar a voz à mão desfaz a ligação; outro campo não mexe nela.
    renamed = client.patch(f"/api/adventures/{adventure_id}/cards/{nilo}", json={"entry": "Feirante antigo."})
    assert renamed.json()["world_voice_id"] == "velho"
    by_hand = client.patch(f"/api/adventures/{adventure_id}/cards/{nilo}", json={"voice": "M3"})
    assert (by_hand.json()["voice"], by_hand.json()["world_voice_id"]) == ("M3", "")
    # Id que o mundo não tem: a voz dada fica, sem ligação.
    unknown = client.patch(f"/api/adventures/{adventure_id}/cards/{rosa}",
                           json={"voice": "F3", "voice_id": "sumida"})
    assert (unknown.json()["voice"], unknown.json()["world_voice_id"]) == ("F3", "")
    text = '"Depressa!", gritou Dona Rosa. "Devagar", disse Velho Nilo.'
    segments = client.post("/api/tts/plan", json={"text": text, "adventure_id": adventure_id}).json()["segments"]
    assert [(item["voice"], item["speed"]) for item in segments if item["voice"]] == [("F3", 1.0), ("M3", 1.0)]


def test_existing_database_gains_the_card_world_voice_column(tmp_path):
    import sqlite3
    from pathlib import Path
    sql = (Path(db.__file__).resolve().parents[1] / "migrations" / "060_card_world_voice.sql").read_text()
    conn = sqlite3.connect(tmp_path / "old.db")
    conn.execute("CREATE TABLE story_cards(id TEXT PRIMARY KEY, voice TEXT DEFAULT '')")
    conn.execute("INSERT INTO story_cards(id, voice) VALUES('a', 'M1')")
    conn.executescript(sql)
    assert conn.execute("SELECT world_voice_id FROM story_cards").fetchone()[0] == ""


# ------------------------------------------------- editor de vozes do mundo
def _cast_scenario(client) -> dict:
    made = client.post("/api/scenarios", json={
        "title": "Feira", "opening_text": "A feira abre.",
        "story_cards": [
            {"title": "Velho Nilo", "type": "character", "entry": "Feirante.", "voice_id": "velho"},
            {"title": "Garoto Tito", "type": "character", "entry": "Ajudante.", "voice_id": "garoto"},
        ]}).json()
    config = {"rules": "d20", "summary_focus": "A feira.", "lore": "Uma feira antiga.", "voices": [
        {"id": "velho", "name": "Velho", "voice": "M1", "speed": 0.8, "tags": ["idosa"]},
        {"id": "garoto", "name": "Garoto", "voice": "M1", "speed": 1.3},
    ], "premade_characters": [{"name": "Bento", "description": "Marujo.", "voice_id": "garoto"}]}
    assert client.put(f"/api/scenarios/{made['id']}/world", json={"config": config}).status_code == 200
    return made


def test_voices_editor_adds_renames_retunes_and_keeps_the_rest_of_the_world(client):
    scenario = _cast_scenario(client)
    path = f"/api/scenarios/{scenario['id']}/world-voices"
    listed = client.get(path).json()
    assert listed["unknown_voices"] == []
    voices = listed["voices"]
    voices[0] = {**voices[0], "name": "Velho feirante", "speed": 0.75, "tags": ["Idosa", "rouca"]}
    voices.append({"name": "Dona Rosa", "voice": "F2", "speed": 1.1, "tags": ["feminina"]})
    saved = client.put(path, json={"voices": voices})
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert [(row["id"], row["name"], row["voice"], row["speed"], row["tags"]) for row in body["voices"]] == [
        ("velho", "Velho feirante", "M1", 0.75, ["idosa", "rouca"]),
        ("garoto", "Garoto", "M1", 1.3, []),
        ("dona-rosa", "Dona Rosa", "F2", 1.1, ["feminina"]),
    ]
    assert body["removed"] == [] and body["tag_groups"]["idade"]
    # O resto do JSON de mundo fica como estava, e o id estável da voz também.
    world = client.get(f"/api/scenarios/{scenario['id']}/world").json()["config"]
    assert world["summary_focus"] == "A feira." and world["rules"] == "d20"
    # Chave que o motor não conhece continua guardada.
    assert world["_unknown"]["lore"] == "Uma feira antiga."
    assert world["voices"][0]["voyage_id"] == listed["voices"][0]["voyage_id"]
    # A aventura criada depois fala na velocidade nova.
    made = client.post("/api/adventures", json={"scenario_id": scenario["id"]}).json()
    adventure_id = made.get("id") or made["adventure"]["id"]
    planned = client.post("/api/tts/plan", json={
        "text": '"Devagar", disse Velho Nilo.', "adventure_id": adventure_id}).json()["segments"]
    assert [(item["voice"], item["speed"]) for item in planned if item["voice"]] == [("M1", 0.75)]


def test_removing_a_world_voice_releases_the_cards_that_used_it(client):
    scenario = _cast_scenario(client)
    path = f"/api/scenarios/{scenario['id']}/world-voices"
    voices = [row for row in client.get(path).json()["voices"] if row["id"] != "garoto"]
    saved = client.put(path, json={"voices": voices})
    assert saved.status_code == 200, saved.text
    assert saved.json()["removed"] == ["garoto"]
    after = client.get(f"/api/scenarios/{scenario['id']}").json()
    by_title = {card["title"]: card.get("voice_id") for card in after["story_cards"]}
    assert by_title == {"Velho Nilo": "velho", "Garoto Tito": None}
    world = client.get(f"/api/scenarios/{scenario['id']}/world").json()["config"]
    assert "voice_id" not in world["premade_characters"][0]
    # Tirar todas: a chave some do mundo, o resto fica.
    assert client.put(path, json={"voices": []}).json()["voices"] == []
    world = client.get(f"/api/scenarios/{scenario['id']}/world").json()["config"]
    assert "voices" not in world and world["summary_focus"] == "A feira."


def test_voices_editor_refuses_bad_rows_unknown_server_voices_and_strangers(client):
    scenario = _cast_scenario(client)
    path = f"/api/scenarios/{scenario['id']}/world-voices"
    voices = client.get(path).json()["voices"]
    stranger = _user("estranha")
    assert client.put(path, json={"voices": voices}, headers=stranger).status_code == 403
    assert client.put("/api/scenarios/" + "0" * 32 + "/world-voices", json={"voices": []}).status_code == 404
    repeated = client.put(path, json={"voices": voices + [{"id": "velho", "name": "Outro", "voice": "M2"}]})
    assert repeated.status_code == 422 and repeated.json()["error"]["code"] == "invalid_voices"
    nameless = client.put(path, json={"voices": [{"name": "", "voice": "M1"}]})
    assert nameless.status_code == 422
    # Voz nova precisa existir no servidor de voz; clone de outra pessoa não serve.
    ghost = client.put(path, json={"voices": voices + [{"name": "Fantasma", "voice": "X9"}]})
    assert ghost.status_code == 422 and ghost.json()["error"]["code"] == "unknown_server_voice"
    assert "Fantasma" in ghost.json()["error"]["message"]
    with db.session() as conn:
        db.insert_cloned_voice(conn, voice_id="cv_alheia", name="Alheia", ref_text="oi", rvq=b"x",
                               sample_seconds=3.0, owner="estranha")
        db.insert_cloned_voice(conn, voice_id="cv_minha", name="Minha", ref_text="oi", rvq=b"x",
                               sample_seconds=3.0, owner="tester")
    foreign = client.put(path, json={"voices": voices + [{"name": "Alheia", "voice": "cv_alheia"}]})
    assert foreign.status_code == 422
    mine = client.put(path, json={"voices": voices + [{"name": "Minha", "voice": "cv_minha"}]})
    assert mine.status_code == 200, mine.text
    # Uma voz já gravada cujo clone sumiu não trava a edição das outras: só é apontada.
    with db.session() as conn:
        db.delete_cloned_voice(conn, "cv_minha")
    kept = mine.json()["voices"]
    kept[0] = {**kept[0], "speed": 1.0}
    again = client.put(path, json={"voices": kept})
    assert again.status_code == 200, again.text
    assert again.json()["unknown_voices"] == ["minha"]
    assert client.get(path).json()["unknown_voices"] == ["minha"]
    # Nada foi gravado pelos pedidos recusados.
    assert [row["id"] for row in client.get(path).json()["voices"]] == ["velho", "garoto", "minha"]
