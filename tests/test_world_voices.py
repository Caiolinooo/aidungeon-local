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
