"""Trilha no servidor: faixas por mundo e campanha, o que toca agora, gatilho e música gerada."""

from __future__ import annotations

import io
import json
import wave

import httpx

from app import auth, db, media_jobs, soundtrack, world_map
from app.sim import combat, quests, state, triggers, world
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER
from test_v3 import use_tmp_storage


def _user(name: str, role: str = "user") -> dict:
    with db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role, created_at)"
                     " VALUES(?,?,?,?)", (name, "x", role, "now"))
    return {"Authorization": f"Bearer {auth.make_token(name, TEST_AUTH_SECRET, ttl_h=1)}"}


def _wav(seconds: float = 0.5, rate: int = 8000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"\x00\x01" * int(rate * seconds))
    return out.getvalue()


def _scenario(client, **extra) -> dict:
    made = client.post("/api/scenarios", json={
        "title": "Costa Cinzenta", "opening_text": "A maré sobe no porto.",
        "story_cards": [
            {"title": "Porto Cinzento", "type": "location", "entry": "Cais de pedra, mercado e taverna."},
            {"title": "Gruta Funda", "type": "location", "entry": "Caverna escura, covil de monstros."},
        ], **extra})
    assert made.status_code == 201, made.text
    return made.json()


def _adventure(client, scenario_id: str) -> str:
    made = client.post("/api/adventures", json={"scenario_id": scenario_id})
    assert made.status_code == 201, made.text
    body = made.json()
    return body.get("id") or body["adventure"]["id"]


def _upload(client, path: str, name: str, use: str = "", content: bytes | None = None,
            filename: str = "faixa.wav", headers: dict | None = None):
    return client.post(path, data={"name": name, "use": use},
                       files={"file": (filename, content if content is not None else _wav(), "audio/wav")},
                       headers=headers or {})


# ---------------------------------------------------------------- biblioteca
def test_world_and_campaign_tracks_upload_rename_assign_delete(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    world_path = f"/api/scenarios/{scenario['id']}/soundtrack"

    sent = _upload(client, world_path + "/tracks", "Maré baixa", "exploracao")
    assert sent.status_code == 201, sent.text
    first = sent.json()
    assert first["scope"] == "world" and first["use"] == "exploracao" and first["mime"] == "audio/wav"
    assert first["duration"] == 0.5 and "file_path" not in first and "owner" not in first

    # O mesmo uso muda de faixa: a antiga fica guardada, sem uso.
    second = _upload(client, world_path + "/tracks", "Maré alta", "Exploração").json()
    listed = {row["name"]: row for row in client.get(world_path).json()["tracks"]}
    assert listed["Maré alta"]["use"] == "exploracao" and listed["Maré baixa"]["use"] == ""

    # Renomear e escolher o uso (inclusive um lugar).
    patched = client.patch(f"/api/soundtrack/tracks/{first['id']}",
                           json={"name": "Cais", "use": "local: Porto  Cinzento"})
    assert patched.status_code == 200, patched.text
    assert patched.json()["name"] == "Cais" and patched.json()["use"] == "local:Porto Cinzento"
    assert patched.json()["use_label"] == "Lugar: Porto Cinzento"
    assert client.patch(f"/api/soundtrack/tracks/{first['id']}", json={"use": "festa"}).status_code == 400

    # Ouvir e baixar o mesmo arquivo.
    heard = client.get(first["url"])
    assert heard.status_code == 200 and heard.content[:4] == b"RIFF"
    saved = client.get(first["url"] + "?download=1")
    assert "attachment" in saved.headers["content-disposition"]
    assert "Cais.wav" in saved.headers["content-disposition"]

    # A campanha enxerga as faixas do mundo e guarda as próprias.
    adventure_id = _adventure(client, scenario["id"])
    own = _upload(client, f"/api/adventures/{adventure_id}/soundtrack/tracks", "Briga", "combate").json()
    library = client.get(f"/api/adventures/{adventure_id}/soundtrack").json()
    assert [row["id"] for row in library["tracks"]] == [own["id"]]
    assert {row["id"] for row in library["world_tracks"]} == {first["id"], second["id"]}
    assert library["can_edit"] is True and library["generation"] is False
    assert [use["id"] for use in library["uses"]] == list(soundtrack.USES)

    # Apagar tira a linha e o arquivo.
    with db.session() as conn:
        path = soundtrack.track_path(soundtrack.get_track(conn, own["id"]))
    assert path.is_file()
    assert client.delete(f"/api/soundtrack/tracks/{own['id']}").status_code == 204
    assert not path.exists()
    assert client.get(own["url"]).status_code == 404


def test_upload_refuses_what_is_not_audio_or_is_too_big(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    path = f"/api/scenarios/{scenario['id']}/soundtrack/tracks"
    text = _upload(client, path, "Texto", content=b"isto nao e musica", filename="musica.mp3")
    assert text.status_code == 422 and text.json()["error"]["code"] == "invalid_audio"
    assert _upload(client, path, "Vazio", content=b"").status_code in (400, 422)
    monkeypatch.setattr(soundtrack, "MAX_BYTES", 64)
    big = _upload(client, path, "Grande")
    assert big.status_code == 413 and big.json()["error"]["code"] == "audio_too_large"
    assert client.get(f"/api/scenarios/{scenario['id']}/soundtrack").json()["tracks"] == []
    # Outros formatos conhecidos passam pelo conteúdo, não pela extensão.
    monkeypatch.setattr(soundtrack, "MAX_BYTES", 40 * 1024 * 1024)
    ogg = _upload(client, path, "Ogg", content=b"OggS" + b"\x00" * 60, filename="x.bin")
    assert ogg.status_code == 201 and ogg.json()["mime"] == "audio/ogg"


def test_only_owner_changes_and_only_players_hear(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    adventure_id = _adventure(client, scenario["id"])
    world_track = _upload(client, f"/api/scenarios/{scenario['id']}/soundtrack/tracks", "Mundo").json()
    own = _upload(client, f"/api/adventures/{adventure_id}/soundtrack/tracks", "Campanha").json()
    stranger, guest = _user("estranha"), _user("convidado")

    # Quem não joga não lista, não ouve, não mexe.
    assert client.get(f"/api/scenarios/{scenario['id']}/soundtrack", headers=stranger).status_code == 403
    assert client.get(f"/api/adventures/{adventure_id}/soundtrack", headers=stranger).status_code == 404
    for track in (world_track, own):
        assert client.get(track["url"], headers=stranger).status_code == 404
        assert client.patch(f"/api/soundtrack/tracks/{track['id']}", json={"name": "x"},
                            headers=stranger).status_code == 404
        assert client.delete(f"/api/soundtrack/tracks/{track['id']}", headers=stranger).status_code == 404
    assert _upload(client, f"/api/scenarios/{scenario['id']}/soundtrack/tracks", "Invasão",
                   headers=stranger).status_code == 403

    # Convidado da mesa ouve as duas, mas não muda nada.
    with db.session() as conn:
        db.share_adventure(conn, adventure_id, "convidado")
    library = client.get(f"/api/adventures/{adventure_id}/soundtrack", headers=guest)
    assert library.status_code == 200 and library.json()["can_edit"] is False
    for track in (world_track, own):
        assert client.get(track["url"], headers=guest).status_code == 200
        assert client.patch(f"/api/soundtrack/tracks/{track['id']}", json={"name": "x"},
                            headers=guest).status_code == 403
        assert client.delete(f"/api/soundtrack/tracks/{track['id']}", headers=guest).status_code == 403
    assert _upload(client, f"/api/adventures/{adventure_id}/soundtrack/tracks", "Minha",
                   headers=guest).status_code == 403


# ------------------------------------------------------------ o que toca agora
def _track(name: str, use: str = "", track_id: str = "") -> dict:
    return {"id": track_id or name, "name": name, "use": use}


def test_pick_follows_trigger_combat_place_creation_then_default():
    tracks = [_track("Calma", "exploracao"), _track("Briga", "combate"), _track("Feira", "cidade"),
              _track("Medo", "tensao"), _track("Ficha", "criacao"), _track("Cais", "local:Porto Cinzento"),
              _track("Final")]
    scene = {"use": "exploracao", "combat": False, "creating": False, "location": "", "fixed": "",
             "world_music": {}}

    def chosen(**changes) -> tuple[str, str]:
        got = soundtrack.pick(tracks, {**scene, **changes})
        return got["reason"], (got["track"] or {}).get("name") or got["theme"] or ""

    assert chosen() == ("exploracao", "Calma")
    assert chosen(use="cidade", location="Vila") == ("cidade", "Feira")
    assert chosen(use="tensao", location="Gruta") == ("tensao", "Medo")
    assert chosen(use="cidade", location="porto  cinzento") == ("local", "Cais")
    assert chosen(use="criacao", creating=True) == ("criacao", "Ficha")
    assert chosen(use="combate", combat=True, location="Porto Cinzento") == ("combate", "Briga")
    assert chosen(use="combate", combat=True, fixed="final") == ("gatilho", "Final")
    # Gatilho que aponta para faixa que não existe não cala a trilha.
    assert chosen(fixed="Sumida") == ("exploracao", "Calma")

    # Sem faixa de combate, a de tensão cobre; sem nenhuma, o mundo decide.
    assert soundtrack.pick([_track("Medo", "tensao")], {**scene, "combat": True})["track"]["name"] == "Medo"
    music = {"default": "estrada", "character_creation": "Tema", "by_location": {"Gruta Funda": "cripta"}}
    bare = [_track("Tema")]
    assert soundtrack.pick(bare, {**scene, "world_music": music}) == \
        {"reason": "padrao", "track": None, "theme": "estrada"}
    assert soundtrack.pick(bare, {**scene, "world_music": music, "location": "gruta funda"})["theme"] == "cripta"
    assert soundtrack.pick(bare, {**scene, "world_music": music, "creating": True})["track"]["name"] == "Tema"
    assert soundtrack.pick([], scene) == {"reason": "", "track": None, "theme": None}


def test_now_follows_place_and_combat_in_a_real_adventure(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    world_path = f"/api/scenarios/{scenario['id']}/soundtrack/tracks"
    _upload(client, world_path, "Feira", "cidade")
    _upload(client, world_path, "Medo", "tensao")
    _upload(client, world_path, "Calma", "exploracao")
    adventure_id = _adventure(client, scenario["id"])
    path = f"/api/adventures/{adventure_id}/soundtrack"

    def now() -> dict:
        return client.get(path).json()["now"]

    with db.session() as conn:
        cards = {card["title"]: card for card in db.list_cards(conn, adventure_id)}
        world_map.set_current_location(conn, adventure_id, cards["Porto Cinzento"]["id"])
    got = now()
    assert (got["use"], got["track"]["name"], got["location"]) == ("cidade", "Feira", "Porto Cinzento")
    with db.session() as conn:
        world_map.set_current_location(conn, adventure_id, cards["Gruta Funda"]["id"])
    assert (now()["use"], now()["track"]["name"]) == ("tensao", "Medo")

    # A campanha vence o mundo no mesmo uso; combate vence o lugar.
    _upload(client, path + "/tracks", "Minha gruta", "local:Gruta Funda")
    _upload(client, path + "/tracks", "Briga", "combate")
    assert now()["track"]["name"] == "Minha gruta" and now()["reason"] == "local"
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adventure_id))
        sim["foes"] = {"lobo": {"name": "Lobo", "hp": 6, "hp_max": 6}}
        combat.engage(sim, sim["foes"]["lobo"])
        db.set_sim_state(conn, adventure_id, sim)
    got = now()
    assert got["use"] == "combate" and got["track"]["name"] == "Briga"
    assert "file_path" not in got["track"]


# ------------------------------------------------- mundo: chave music e gatilho
def test_world_music_key_is_validated_and_installed():
    clean, errors, _warnings = world.validate({"music": {
        "default": " estrada ", "character_creation": "Tema da ficha",
        "by_location": {"Porto  Cinzento": "Cais", "": "x"}}})
    assert errors == ["music.by_location.: nome ou id de uma faixa"]
    assert clean["music"] == {"default": "estrada", "character_creation": "Tema da ficha",
                              "by_location": {"Porto Cinzento": "Cais"}}
    assert world.validate({"music": "alta"})[1] == ["music: objeto {default, character_creation, by_location}"]
    sim = state.empty()
    world.install(sim, {"music": {"default": "cripta"}})
    assert sim["world"]["music"] == {"default": "cripta"}


def test_music_trigger_sets_and_clears_the_track_and_rolls_back():
    sim = state.empty()
    sim["turn"] = 4
    quests.add_trigger(sim, {"when": [{"fact": "turn", "op": "gte", "value": 1}],
                             "apply": [{"type": "music", "track": "  Tema  do Rei "}]})
    assert sim["triggers"][0]["apply"] == [{"type": "music", "track": "Tema do Rei"}]
    hits = triggers.evaluate(sim, triggers.build_facts(sim, user="hero"))
    assert len(hits) == 1 and sim["music"] == {"track": "Tema do Rei", "turn": 4}
    assert triggers.apply_effect(sim, {"type": "music", "clear": True}) == ""
    assert "music" not in sim

    try:
        quests.add_trigger(sim, {"when": [{"fact": "turn", "op": "gte", "value": 1}],
                                 "apply": [{"type": "music"}]})
    except quests.QuestError as exc:
        assert "music precisa de track" in exc.message
    else:
        raise AssertionError("efeito music sem faixa devia ser recusado")

    # Um efeito inválido depois do music desfaz a troca de faixa junto.
    try:
        triggers.apply_effects(sim, [{"type": "music", "track": "Outra"},
                                     {"type": "item", "name": "Chave", "qty": 1}], "ninguem",
                               exact_items=True)
    except quests.QuestError:
        pass
    else:
        raise AssertionError("o segundo efeito devia falhar")
    assert "music" not in sim


def test_trigger_track_wins_in_the_adventure(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    adventure_id = _adventure(client, scenario["id"])
    path = f"/api/adventures/{adventure_id}/soundtrack"
    _upload(client, path + "/tracks", "Calma", "exploracao")
    _upload(client, path + "/tracks", "Tema do Rei")
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adventure_id))
        triggers.apply_effect(sim, {"type": "music", "track": "tema do rei"})
        db.set_sim_state(conn, adventure_id, sim)
    got = client.get(path).json()["now"]
    assert got["reason"] == "gatilho" and got["track"]["name"] == "Tema do Rei"
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adventure_id))
        triggers.apply_effect(sim, {"type": "music", "clear": True})
        db.set_sim_state(conn, adventure_id, sim)
    assert client.get(path).json()["now"]["track"]["name"] == "Calma"


# ------------------------------------------------------------- música gerada
def _music_endpoint(calls: list, *, status: int = 200, as_json: bool = False) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(json.loads(request.content))
        if status != 200:
            return httpx.Response(status, text="sem GPU")
        if as_json:
            import base64
            return httpx.Response(200, json={"audio": base64.b64encode(_wav(0.25)).decode()})
        return httpx.Response(200, content=_wav(0.25), headers={"content-type": "audio/wav"})
    return httpx.MockTransport(handler)


def test_generated_music_is_off_until_an_endpoint_is_set(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    adventure_id = _adventure(client, scenario["id"])
    path = f"/api/adventures/{adventure_id}/soundtrack"

    assert client.get("/api/settings/music").json() == {"enabled": False, "endpoint": "", "can_configure": False}
    refused = client.post(path + "/generate", json={"prompt": "alaúde lento"})
    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "music_generation_unavailable"
    assert media_jobs.process_pending(None) == 0
    # Só o admin configura o endpoint.
    assert client.put("/api/settings/music", json={"endpoint": "http://127.0.0.1:9/music"}).status_code == 403
    admin = _user("chefe", role="admin")
    assert client.put("/api/settings/music", json={"endpoint": "ftp://x"}, headers=admin).status_code == 400
    saved = client.put("/api/settings/music", json={"endpoint": "http://127.0.0.1:9/music"}, headers=admin)
    assert saved.status_code == 200 and saved.json()["enabled"] is True
    # O jogador sabe que existe, mas não vê o endereço.
    assert client.get("/api/settings/music").json() == {"enabled": True, "endpoint": "", "can_configure": False}
    assert client.get("/api/settings/music", headers=admin).json() == {
        "enabled": True, "endpoint": "http://127.0.0.1:9/music", "can_configure": True}
    assert client.get(path).json()["generation"] is True

    # Duas tomadas com nome; cada uma vira faixa guardada sem uso.
    calls: list = []
    for name in ("Tomada lenta", "Tomada viva"):
        queued = client.post(path + "/generate", json={"prompt": "alaúde lento", "name": name, "seconds": 20})
        assert queued.status_code == 202, queued.text
    assert [job["status"] for job in client.get(path).json()["jobs"]] == ["pending", "pending"]
    assert media_jobs.process_pending(_music_endpoint(calls)) == 2
    assert calls == [{"prompt": "alaúde lento", "duration": 20}] * 2
    library = client.get(path).json()
    takes = {row["name"]: row for row in library["tracks"]}
    assert set(takes) == {"Tomada lenta", "Tomada viva"}
    assert all(row["source"] == "generated" and row["use"] == "" for row in takes.values())
    assert all(job["status"] == "done" and job["track_id"] for job in library["jobs"])

    # Escolher uma tomada como a faixa de um uso.
    chosen = client.patch(f"/api/soundtrack/tracks/{takes['Tomada viva']['id']}", json={"use": "combate"})
    assert chosen.json()["use"] == "combate"

    # Resposta em JSON base64 também vale; erro do modelo aparece na fila e não cria faixa.
    client.post(path + "/generate", json={"prompt": "tambores", "name": "Json"})
    assert media_jobs.process_pending(_music_endpoint(calls, as_json=True)) == 1
    client.post(path + "/generate", json={"prompt": "tambores", "name": "Falha"})
    assert media_jobs.process_pending(_music_endpoint(calls, status=500)) == 1
    library = client.get(path).json()
    assert {row["name"] for row in library["tracks"]} == {"Tomada lenta", "Tomada viva", "Json"}
    failed = next(job for job in library["jobs"] if job["name"] == "Falha")
    assert failed["status"] == "error" and "500" in failed["error"]

    # Desligar o endpoint volta ao estado sem geração.
    assert client.put("/api/settings/music", json={"endpoint": ""}, headers=admin).json()["enabled"] is False
    assert client.post(path + "/generate", json={"prompt": "x"}).status_code == 503


def test_turn_payload_carries_the_music_a_trigger_set(tmp_db, monkeypatch):
    from app.sim import engine, packs, rules
    from conftest import make_adventure
    from test_sim_rng import ATTACK, add_action

    monkeypatch.setattr("app.sim.intent.classify", lambda *args, **kwargs: dict(ATTACK))
    adv = make_adventure(title="Turno", owner="hero")
    sim = state.empty()
    sim["pack"] = "d20"
    rules.ensure_actor(sim, packs.load_pack("d20"), "hero", "Aldric",
                       {"str": 16, "dex": 14, "con": 14, "int": 10, "wis": 10, "cha": 10})
    quests.add_trigger(sim, {"when": [{"fact": "turn", "op": "gte", "value": 1}],
                             "apply": [{"type": "music", "track": "Tema do Rei"}]})
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)

    def turn(seq: int) -> dict:
        action = add_action(adv["id"], seq, "do", "Ataco o goblin com a espada")
        with db.session() as conn:
            adventure = db.get_adventure(conn, adv["id"])
        return engine.run_turn(adv["id"], adventure, action, [action], "hero", {},
                               {"sim": {"enabled": True, "min_words": 3}}, None)

    assert turn(0)["resolution"]["music"] == {"track": "Tema do Rei", "turn": 1}
    # A faixa continua fixa, mas o turno seguinte não repete o aviso.
    assert "music" not in (turn(1).get("resolution") or {})
    with db.session() as conn:
        assert db.get_adventure(conn, adv["id"])["sim_state"]["music"]["track"] == "Tema do Rei"
