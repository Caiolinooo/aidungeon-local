"""Pacote do cenário com mídia, duplicação e trilha dentro das publicações."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import wave
import zipfile

from PIL import Image

from app import auth, db, media_store, scenario_package, soundtrack
from app.routes import adventures as adventure_routes
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER
from test_v3 import use_tmp_storage
from voyage_samples import rich_world

VOICE = "cv_abc12345"


def _token(name: str) -> dict:
    return {"Authorization": f"Bearer {auth.make_token(name, TEST_AUTH_SECRET, ttl_h=1)}"}


def _user(name: str, role: str = "user") -> dict:
    with db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role, created_at)"
                     " VALUES(?,?,?,?)", (name, "x", role, "now"))
    return _token(name)


def _jpeg(color=(120, 40, 200), size=(40, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, format="JPEG")
    return out.getvalue()


def _wav(seconds: float = 0.5, rate: int = 8000, sample: bytes = b"\x00\x01") -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(sample * int(rate * seconds))
    return out.getvalue()


def _art(client, sid: str, title: str, card_type: str, color) -> str:
    sent = client.post(f"/api/scenarios/{sid}/media/cards",
                       data={"mode": "upload", "title": title, "card_type": card_type},
                       files={"file": ("arte.jpg", _jpeg(color), "image/jpeg")})
    assert sent.status_code == 200, sent.text
    return sent.json()["image"]["id"]


def _track(client, sid: str, name: str, use: str = "", sample: bytes = b"\x00\x01") -> str:
    sent = client.post(f"/api/scenarios/{sid}/soundtrack/tracks", data={"name": name, "use": use},
                       files={"file": ("faixa.wav", _wav(sample=sample), "audio/wav")})
    assert sent.status_code == 201, sent.text
    return sent.json()["id"]


def _cover(sid: str, owner: str = TEST_AUTH_USER) -> str:
    """Capa própria do cenário (hoje ela nasce de um pacote ou de uma cópia)."""
    png, width, height = media_store.png_from_upload(_jpeg((10, 200, 90), (64, 36)))
    with db.session() as conn:
        image = media_store.save_media_image(conn, png, owner=owner, scope="cover", kind="cover",
                                             width=width, height=height)
        conn.execute("UPDATE scenarios SET cover_image=? WHERE id=?", (image["url"], sid))
    return image["url"]


def _clone(owner: str = TEST_AUTH_USER, voice_id: str = VOICE, name: str = "Voz da guia") -> None:
    with db.session() as conn:
        db.insert_cloned_voice(conn, voice_id=voice_id, name=name, ref_text="Boa noite, viajante.",
                               rvq=b"\x01\x02\x03rvq", sample_seconds=4.5, owner=owner)


def _full_scenario(client, *, private: bool = False) -> dict:
    """Cenário com arte nas fichas, capa, duas faixas, voz clonada e o mundo citando tudo."""
    sheet = {"real_person": True} if private else {}
    made = client.post("/api/scenarios", json={
        "title": "Costa Cinzenta", "description": "Porto frio.", "opening_text": "A maré sobe no porto.",
        "story_cards": [
            {"title": "Ada Vane", "type": "character", "entry": "Capitã do porto.", "voice": VOICE, "sheet": sheet},
            {"title": "Porto Cinzento", "type": "location", "entry": "Cais de pedra e neblina."},
            {"title": "Guilda", "type": "faction", "entry": "Mercadores."},
        ]})
    assert made.status_code == 201, made.text
    sid = made.json()["id"]
    portrait = _art(client, sid, "Ada Vane", "character", (200, 30, 30))
    place = _art(client, sid, "Porto Cinzento", "location", (30, 30, 200))
    calm = _track(client, sid, "Maré baixa", "exploracao")
    storm = _track(client, sid, "Tempestade", sample=b"\x07\x09")
    _clone()
    config = {
        "rules": "d20",
        "music": {"default": calm, "character_creation": "Tempestade", "by_location": {"Porto Cinzento": storm}},
        "triggers": [{"id": "sino", "when": [{"fact": "turn", "value": 3}],
                      "apply": [{"type": "music", "track": storm}]}],
        "voices": [{"id": "guia", "name": "Guia", "voice": VOICE}, {"id": "padrao", "name": "Padrão", "voice": "F1"}],
        "shops": [{"name": "Armazém", "gold": 10, "stock": [{"name": "Corda", "qty": 1, "price": 3}]}],
        "items": [{"name": "Corda"}],
    }
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": config})
    assert saved.status_code == 200, saved.text
    return {"id": sid, "portrait": portrait, "place": place, "calm": calm, "storm": storm,
            "cover": _cover(sid), "config": saved.json()["config"]}


def _zip(client, sid: str, query: str = "", headers: dict | None = None) -> zipfile.ZipFile:
    got = client.get(f"/api/scenarios/{sid}/package/file{query}", headers=headers or {})
    assert got.status_code == 200, got.text
    assert got.headers["content-type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(got.content))


def _send(client, data: bytes, headers: dict | None = None):
    return client.post("/api/scenarios/import-package/file", headers=headers or {},
                       files={"file": ("pacote.aidl-cenario.zip", data, "application/zip")})


def _rezip(source: zipfile.ZipFile, change) -> bytes:
    """O mesmo pacote com o manifest (ou um arquivo) alterado por `change(nome, bytes)`."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as target:
        for info in source.infolist():
            data = change(info.filename, source.read(info))
            if data is not None:
                target.writestr(info.filename, data)
    return out.getvalue()


def _image_bytes(client, image_id: str) -> bytes:
    got = client.get(f"/api/media/images/{image_id}")
    assert got.status_code == 200, got.text
    return got.content


def _track_bytes(client, track_id: str, headers: dict | None = None) -> bytes:
    got = client.get(f"/api/soundtrack/tracks/{track_id}/file", headers=headers or {})
    assert got.status_code == 200, got.text
    return got.content


# --- pacote com mídia ------------------------------------------------------------------

def test_zip_package_restores_art_cover_tracks_and_voices_on_a_clean_database(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    made = _full_scenario(client)
    sid = made["id"]
    original = client.get(f"/api/scenarios/{sid}").json()
    art = {key: _image_bytes(client, made[key]) for key in ("portrait", "place")}
    audio = {key: _track_bytes(client, made[key]) for key in ("calm", "storm")}
    cover = client.get(made["cover"]).content

    package = _zip(client, sid)
    raw = package.fp.getvalue()
    manifest = json.loads(package.read("manifest.json"))
    assert manifest["format"] == "aidl-scenario" and manifest["version"] == 2 and manifest["omitted"] == []
    assert [row["id"] for row in manifest["images"]] == [made["portrait"], made["place"]]
    assert {row["name"] for row in manifest["tracks"]} == {"Maré baixa", "Tempestade"}
    assert [row["id"] for row in manifest["voices"]] == [VOICE] and manifest["cover"]["asset"]
    for row in [*manifest["images"], *manifest["tracks"], manifest["cover"]]:
        assert hashlib.sha256(package.read(row["asset"])).hexdigest() == row["sha256"]
    # Nada de caminho do disco nem de dono dentro do arquivo.
    assert "file_path" not in json.dumps(manifest) and TEST_AUTH_USER not in json.dumps(manifest)

    # Banco limpo e pasta de mídia vazia: só o arquivo do pacote atravessa.
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(tmp_path / "limpo.db"))
    db.init_db()
    use_tmp_storage(tmp_path / "outra-maquina")
    other = _user("visita")
    assert client.get("/api/scenarios", headers=other).json() == []

    done = _send(client, raw, other)
    assert done.status_code == 201, done.text
    report = done.json()
    assert report["title"] == "Costa Cinzenta" and report["warnings"] == [] and report["omitted"] == []
    assert report["counts"] == {"images": 2, "tracks": 2, "voices": 1, "cover": 1}
    twin = client.get(f"/api/scenarios/{report['id']}", headers=other).json()
    assert twin["owner"] == "visita"
    for key in ("description", "opening_text", "story_starts", "tags"):
        assert twin[key] == original[key], key

    # A mesma arte, em arquivos e ids novos.
    cards = {card["title"]: card for card in twin["story_cards"]}
    assert cards["Ada Vane"]["image_id"] not in (made["portrait"], "")
    assert Image.open(io.BytesIO(_image_bytes(client, cards["Ada Vane"]["image_id"]))).tobytes() == \
        Image.open(io.BytesIO(art["portrait"])).tobytes()
    assert Image.open(io.BytesIO(_image_bytes(client, cards["Porto Cinzento"]["image_id"]))).tobytes() == \
        Image.open(io.BytesIO(art["place"])).tobytes()
    assert "image_id" not in cards["Guilda"]
    with db.session() as conn:
        rows = conn.execute("SELECT owner, scope, scenario_id, kind FROM media_images ORDER BY kind").fetchall()
    assert [(row["owner"], row["scope"], row["kind"]) for row in rows] == [
        ("visita", "cover", "cover"), ("visita", "scenario", "location"), ("visita", "scenario", "portrait")]
    assert twin["cover_image"].startswith("/api/media/covers/") and twin["cover_image"] != made["cover"]
    assert Image.open(io.BytesIO(client.get(twin["cover_image"]).content)).tobytes() == \
        Image.open(io.BytesIO(cover)).tobytes()

    # As mesmas faixas, com o uso de cada uma, e o mundo citando os ids novos.
    library = client.get(f"/api/scenarios/{report['id']}/soundtrack", headers=other).json()["tracks"]
    tracks = {row["name"]: row for row in library}
    assert set(tracks) == {"Maré baixa", "Tempestade"} and tracks["Maré baixa"]["use"] == "exploracao"
    assert _track_bytes(client, tracks["Maré baixa"]["id"], other) == audio["calm"]
    assert _track_bytes(client, tracks["Tempestade"]["id"], other) == audio["storm"]
    config = client.get(f"/api/scenarios/{report['id']}/world", headers=other).json()["config"]
    assert config["music"] == {"default": tracks["Maré baixa"]["id"], "character_creation": "Tempestade",
                               "by_location": {"Porto Cinzento": tracks["Tempestade"]["id"]}}
    assert config["triggers"][0]["apply"] == [{"type": "music", "track": tracks["Tempestade"]["id"]}]
    expected = copy.deepcopy(made["config"])
    expected["music"], expected["triggers"][0]["apply"] = config["music"], config["triggers"][0]["apply"]

    # A voz clonada virou um clone de quem restaurou, e o elenco aponta para ele.
    with db.session() as conn:
        voices = db.list_cloned_voices(conn, owner="visita")
        clone = db.get_cloned_voice(conn, voices[0]["id"])
    assert len(voices) == 1 and clone["rvq"] == b"\x01\x02\x03rvq" and clone["ref_text"] == "Boa noite, viajante."
    assert cards["Ada Vane"]["voice"] == clone["id"]
    assert [row["voice"] for row in config["voices"]] == [clone["id"], "F1"]
    expected["voices"][0]["voice"] = clone["id"]
    assert config == expected

    # A aventura criada do cenário restaurado toca a faixa e abre com a arte.
    monkeypatch.setattr(adventure_routes, "_enqueue_creation_jobs", lambda _aid: None)
    monkeypatch.setattr(adventure_routes.consistency, "audit", lambda *_args: {})
    started = client.post("/api/adventures", json={"scenario_id": report["id"]}, headers=other)
    assert started.status_code == 201, started.text
    now = client.get(f"/api/adventures/{started.json()['id']}/soundtrack", headers=other).json()
    assert {row["name"] for row in now["world_tracks"]} == {"Maré baixa", "Tempestade"}
    with db.session() as conn:
        portraits = conn.execute(
            "SELECT COUNT(*) AS n FROM story_cards WHERE adventure_id=? AND portrait_image_id IS NOT NULL"
            " AND portrait_image_id != ''", (started.json()["id"],)).fetchone()["n"]
    assert portraits == 1

    # Restaurar de novo cria outro cenário e reaproveita o clone que já é dele.
    again = _send(client, raw, other).json()
    assert again["title"] == "Costa Cinzenta (2)" and again["id"] != report["id"]
    with db.session() as conn:
        assert len(db.list_cloned_voices(conn, owner="visita")) == 1


def test_package_keeps_the_source_document_and_the_json_package_still_works(client, tmp_path):
    use_tmp_storage(tmp_path)
    source = rich_world()
    sid = client.post("/api/scenarios/world/import-file", json={"document": copy.deepcopy(source)}).json()["id"]
    package = _zip(client, sid)
    assert json.loads(package.read("source.json")) == source
    manifest = json.loads(package.read("manifest.json"))
    assert manifest["source"]["format"] == "voyage-v38" and "document" not in manifest["source"]
    made = _send(client, package.fp.getvalue())
    assert made.status_code == 201 and made.json()["has_source"] is True
    # Só o título muda (já existe um "Costa do Farol" nesta conta); o resto do documento volta igual.
    renamed = copy.deepcopy(source)
    renamed["world"]["title"] = made.json()["title"]
    assert made.json()["title"] == "Costa do Farol (2)"
    assert client.get(f"/api/scenarios/{made.json()['id']}/world/export-v38").json()["document"] == renamed
    # O pacote JSON (sem mídia) continua saindo e entrando.
    old = client.get(f"/api/scenarios/{sid}/package").json()
    assert old["version"] == 1
    assert client.post("/api/scenarios/import-package", json={"package": old}).status_code == 201


def test_package_leaves_private_art_and_voices_of_other_accounts_out(client, tmp_path):
    use_tmp_storage(tmp_path)
    made = _full_scenario(client, private=True)
    sid = made["id"]

    # Ficha de pessoa real: nem a arte nem a voz dela entram no arquivo, nem para o dono.
    package = _zip(client, sid)
    manifest = json.loads(package.read("manifest.json"))
    assert [row["id"] for row in manifest["images"]] == [made["place"]]
    cards = {card["title"]: card for card in manifest["scenario"]["story_cards"]}
    assert "image_id" not in cards["Ada Vane"] and "voice" not in cards["Ada Vane"]
    assert {"kind": "image", "card": "Ada Vane", "reason": "private_identity"} in manifest["omitted"]
    assert {"kind": "voice", "card": "Ada Vane", "reason": "private_identity"} in manifest["omitted"]
    # O elenco do mundo não é ficha de pessoa real: a voz do dono segue.
    assert [row["id"] for row in manifest["voices"]] == [VOICE]
    assert len([name for name in package.namelist() if name.startswith("assets/images/")]) == 2  # local + capa

    # Admin baixa o cenário de outra conta: o clone de voz do dono não vai junto.
    admin = _user("chefe", "admin")
    foreign = json.loads(_zip(client, sid, headers=admin).read("manifest.json"))
    assert foreign["voices"] == []
    assert [row["id"] for row in foreign["scenario"]["world_config"]["voices"]] == ["padrao"]
    assert {"kind": "voice", "name": "Guia", "reason": "foreign_owner"} in foreign["omitted"]

    # Dá para deixar a mídia e as vozes de fora.
    bare = _zip(client, sid, "?media=false&voices=false")
    plain = json.loads(bare.read("manifest.json"))
    assert bare.namelist() == ["manifest.json"]
    assert plain["images"] == [] and plain["tracks"] == [] and plain["voices"] == [] and plain["cover"] is None
    assert {row["reason"] for row in plain["omitted"]} == {"media_off", "voices_off"}

    # Só o dono ou o admin baixa o pacote.
    assert client.get(f"/api/scenarios/{sid}/package/file", headers=_user("curioso")).status_code == 403


def test_bad_packages_are_refused_and_damaged_files_are_left_out(client, tmp_path):
    use_tmp_storage(tmp_path)
    made = _full_scenario(client)
    package = _zip(client, made["id"])
    before = len(client.get("/api/scenarios").json())

    assert _send(client, b"isto nao e um zip").status_code == 422
    assert _send(client, _rezip(package, lambda name, data: None if name == "manifest.json" else data)).status_code == 422

    def edited(change):
        def apply(name, data):
            if name != "manifest.json":
                return data
            manifest = json.loads(data)
            change(manifest)
            return json.dumps(manifest).encode()
        return _rezip(package, apply)

    assert _send(client, edited(lambda m: m.update(format="outra-coisa"))).status_code == 422
    assert _send(client, edited(lambda m: m.update(version=99))).status_code == 422
    assert _send(client, edited(lambda m: m["scenario"]["world_config"].update(items="não é lista"))).status_code == 422
    assert len(client.get("/api/scenarios").json()) == before
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM media_images").fetchone()["n"] == 3

    # Arquivo trocado dentro do zip (sha256 não confere) ou que não é imagem/áudio:
    # o cenário entra, a parte estragada fica de fora com aviso.
    manifest = json.loads(package.read("manifest.json"))
    portrait = manifest["images"][0]["asset"]
    calm = next(row["asset"] for row in manifest["tracks"] if row["name"] == "Maré baixa")
    damaged = _rezip(package, lambda name, data: b"lixo" if name in (portrait, calm) else data)
    done = _send(client, damaged)
    assert done.status_code == 201, done.text
    report = done.json()
    assert report["counts"] == {"images": 1, "tracks": 1, "voices": 1, "cover": 1}
    assert len(report["warnings"]) == 2 and "Ada Vane" in report["warnings"][0] and "Maré baixa" in report["warnings"][1]
    twin = client.get(f"/api/scenarios/{report['id']}").json()
    assert "image_id" not in {card["title"]: card for card in twin["story_cards"]}["Ada Vane"]

    # Um caminho que não é asset do pacote nunca é lido.
    def escape(manifest):
        manifest["images"][0]["asset"] = "../../etc/passwd"
        manifest["tracks"][0]["asset"] = "manifest.json"
    report = _send(client, edited(escape)).json()
    assert report["counts"]["images"] == 1 and report["counts"]["tracks"] == 1


# --- duplicar ----------------------------------------------------------------------------

def test_duplicate_keeps_world_art_cover_tracks_and_stays_independent(client, tmp_path):
    use_tmp_storage(tmp_path)
    made = _full_scenario(client, private=True)
    sid = made["id"]
    client.put(f"/api/scenarios/{sid}/notes", json={"notes": "lembrar do farol"})
    original = client.get(f"/api/scenarios/{sid}").json()

    done = client.post(f"/api/scenarios/{sid}/duplicate")
    assert done.status_code == 201, done.text
    report = done.json()
    assert report["title"] == "Costa Cinzenta (cópia)" and report["omitted"] == []
    assert report["counts"] == {"images": 2, "tracks": 2, "voices": 1, "cover": 1}
    twin = client.get(f"/api/scenarios/{report['id']}").json()
    assert twin["id"] != sid and twin["owner"] == TEST_AUTH_USER
    for key in ("description", "opening_text", "story_starts", "tags"):
        assert twin[key] == original[key], key

    # O dono conserva a arte e a voz da ficha de pessoa real na própria cópia.
    cards = {card["title"]: card for card in twin["story_cards"]}
    assert cards["Ada Vane"]["image_id"] not in ("", made["portrait"]) and cards["Ada Vane"]["voice"] == VOICE
    assert _image_bytes(client, cards["Ada Vane"]["image_id"]) == _image_bytes(client, made["portrait"])
    assert cards["Ada Vane"]["sheet"]["voyage_id"] == \
        {card["title"]: card for card in original["story_cards"]}["Ada Vane"]["sheet"]["voyage_id"]
    assert twin["cover_image"] and twin["cover_image"] != made["cover"]
    assert client.get(f"/api/scenarios/{report['id']}/notes").json()["notes"] == "lembrar do farol"

    # O mundo é o mesmo, citando as faixas da cópia; nenhum clone novo foi criado.
    tracks = {row["name"]: row["id"] for row in client.get(f"/api/scenarios/{report['id']}/soundtrack").json()["tracks"]}
    assert set(tracks.values()).isdisjoint({made["calm"], made["storm"]})
    config = client.get(f"/api/scenarios/{report['id']}/world").json()["config"]
    expected = copy.deepcopy(made["config"])
    expected["music"]["default"], expected["music"]["by_location"]["Porto Cinzento"] = tracks["Maré baixa"], tracks["Tempestade"]
    expected["triggers"][0]["apply"][0]["track"] = tracks["Tempestade"]
    assert config == expected
    with db.session() as conn:
        assert len(db.list_cloned_voices(conn, owner=TEST_AUTH_USER)) == 1
        assert len(scenario_package.scenario_store.list_revisions(conn, report["id"])) == 1

    # Apagar a arte e a faixa do original não derruba as da cópia.
    assert client.delete(f"/api/media/images/{made['portrait']}").status_code == 204
    assert client.delete(f"/api/soundtrack/tracks/{made['calm']}").status_code == 204
    assert _image_bytes(client, cards["Ada Vane"]["image_id"])
    assert _track_bytes(client, tracks["Maré baixa"])
    assert client.get(f"/api/scenarios/{sid}").json()["title"] == "Costa Cinzenta"

    # Campos ainda não salvos do formulário entram na cópia; o original não muda.
    cards_form = [dict(card, entry="Capitã aposentada.") if card["title"] == "Ada Vane" else card
                  for card in twin["story_cards"]]
    edited = client.post(f"/api/scenarios/{report['id']}/duplicate", json={
        "title": "Costa de Teste", "fields": {"description": "Versão de teste.", "story_cards": cards_form}})
    assert edited.status_code == 201, edited.text
    third = client.get(f"/api/scenarios/{edited.json()['id']}").json()
    assert third["title"] == "Costa de Teste" and third["description"] == "Versão de teste."
    assert {card["title"]: card for card in third["story_cards"]}["Ada Vane"]["entry"] == "Capitã aposentada."
    assert client.get(f"/api/scenarios/{report['id']}").json()["description"] == "Porto frio."

    # Outra conta não duplica; o admin duplica, mas sem a arte privada nem a voz do dono.
    assert client.post(f"/api/scenarios/{sid}/duplicate", headers=_user("curioso")).status_code == 403
    admin = _user("chefe", "admin")
    foreign = client.post(f"/api/scenarios/{report['id']}/duplicate", headers=admin)
    assert foreign.status_code == 201, foreign.text
    copy_cards = {card["title"]: card for card in
                  client.get(f"/api/scenarios/{foreign.json()['id']}").json()["story_cards"]}
    assert "image_id" not in copy_cards["Ada Vane"] and "voice" not in copy_cards["Ada Vane"]
    assert copy_cards["Porto Cinzento"]["image_id"]
    assert {row["reason"] for row in foreign.json()["omitted"]} == {"private_identity", "foreign_owner"}
    assert client.get(f"/api/scenarios/{foreign.json()['id']}/notes", headers=admin).json()["notes"] == ""


def test_duplicate_of_an_imported_world_keeps_its_source_document(client, tmp_path):
    use_tmp_storage(tmp_path)
    source = rich_world()
    sid = client.post("/api/scenarios/world/import-file", json={"document": copy.deepcopy(source)}).json()["id"]
    done = client.post(f"/api/scenarios/{sid}/duplicate", json={})
    assert done.status_code == 201 and done.json()["has_source"] is True
    twin_id = done.json()["id"]
    renamed = copy.deepcopy(source)
    renamed["world"]["title"] = "Costa do Farol (cópia)"
    assert client.get(f"/api/scenarios/{twin_id}/world/export-v38").json()["document"] == renamed
    assert client.get(f"/api/scenarios/{twin_id}/world").json()["config"] == \
        client.get(f"/api/scenarios/{sid}/world").json()["config"]
    assert client.get(f"/api/scenarios/{twin_id}").json()["story_cards"] == \
        client.get(f"/api/scenarios/{sid}").json()["story_cards"]
    assert client.post("/api/scenarios/nao-existe/duplicate").status_code == 404


def test_remap_tracks_only_touches_music_references():
    config = {"music": {"default": "a", "character_creation": "Tema", "by_location": {"Cais": "b", "a": "lareira"}},
              "triggers": [{"apply": [{"type": "music", "track": "b"}, {"type": "music", "clear": True},
                                      {"type": "xp", "track": "a", "amount": 1}]}],
              "quests": [{"id": "a", "on_complete": [{"type": "music", "track": "a"}]}]}
    before = copy.deepcopy(config)
    out = scenario_package.remap_tracks(config, {"a": "A2", "b": "B2"})
    assert config == before
    assert out["music"] == {"default": "A2", "character_creation": "Tema", "by_location": {"Cais": "B2", "a": "lareira"}}
    assert out["triggers"][0]["apply"] == [{"type": "music", "track": "B2"}, {"type": "music", "clear": True},
                                           {"type": "xp", "track": "a", "amount": 1}]
    assert out["quests"] == [{"id": "a", "on_complete": [{"type": "music", "track": "A2"}]}]
    assert scenario_package.remap_tracks(config, {}) is config


# --- publicação com trilha -------------------------------------------------------------------

def test_publication_carries_the_world_tracks_to_adventures_and_remixes(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    monkeypatch.setattr(adventure_routes, "_enqueue_creation_jobs", lambda _aid: None)
    monkeypatch.setattr(adventure_routes.consistency, "audit", lambda *_args: {})
    made = _full_scenario(client)
    sid = made["id"]
    twin_name = _track(client, sid, "Tempestade", sample=b"\x11\x22")  # mesmo nome, outra faixa
    audio = {key: _track_bytes(client, made[key]) for key in ("calm", "storm")}

    published = client.post("/api/publications", json={"kind": "scenario", "source_id": sid})
    assert published.status_code == 201, published.text
    publication = published.json()
    snapshot = publication["snapshot"]
    tracks = {row["name"]: row for row in snapshot["tracks"]}
    # A faixa mais nova fica com o nome; a mais antiga de mesmo nome ganha um número.
    assert set(tracks) == {"Maré baixa", "Tempestade", "Tempestade (2)"}
    assert tracks["Maré baixa"]["use"] == "exploracao" and tracks["Maré baixa"]["sha256"] == hashlib.sha256(audio["calm"]).hexdigest()
    assert tracks["Tempestade (2)"]["sha256"] == hashlib.sha256(audio["storm"]).hexdigest()
    assert all(set(row) == {"name", "use", "mime", "duration", "size", "sha256", "ext"} for row in snapshot["tracks"])
    # Na fotografia o mundo cita as faixas pelo nome, não pelo id do cenário de origem.
    music = snapshot["world_config"]["music"]
    assert music == {"default": "Maré baixa", "character_creation": "Tempestade",
                     "by_location": {"Porto Cinzento": "Tempestade (2)"}}
    assert snapshot["world_config"]["triggers"][0]["apply"] == [{"type": "music", "track": "Tempestade (2)"}]
    assert made["calm"] not in json.dumps(snapshot) and twin_name not in json.dumps(snapshot)
    # Publicar de novo sem mudar nada não cria versão.
    assert client.post("/api/publications", json={"kind": "scenario", "source_id": sid}).json()["latest_version"] == 1

    # O autor apaga as faixas do cenário: a publicação continua com as dela.
    for track_id in (made["calm"], made["storm"], twin_name):
        assert client.delete(f"/api/soundtrack/tracks/{track_id}").status_code == 204

    player = _user("jogadora")
    started = client.post("/api/adventures", json={"publication_id": publication["id"]}, headers=player)
    assert started.status_code == 201, started.text
    aid = started.json()["id"]
    library = client.get(f"/api/adventures/{aid}/soundtrack", headers=player).json()
    mine = {row["name"]: row for row in library["tracks"]}
    assert set(mine) == {"Maré baixa", "Tempestade", "Tempestade (2)"} and mine["Maré baixa"]["use"] == "exploracao"
    assert _track_bytes(client, mine["Maré baixa"]["id"], player) == audio["calm"]
    assert _track_bytes(client, mine["Tempestade (2)"]["id"], player) == audio["storm"]
    assert library["now"]["track"]["name"] in mine
    with db.session() as conn:
        rows = conn.execute("SELECT owner, source FROM soundtrack_tracks WHERE adventure_id=?", (aid,)).fetchall()
        adventure = db.get_adventure(conn, aid)
    assert {(row["owner"], row["source"]) for row in rows} == {("jogadora", "publication")}
    # O padrão do mundo acha a faixa pelo nome dentro da aventura.
    scene = {"use": "outro", "combat": False, "creating": False, "location": "Porto Cinzento", "place_kind": "outro",
             "fixed": "", "world_music": music}
    with db.session() as conn:
        picked = soundtrack.pick(soundtrack.tracks_for_adventure(conn, adventure), scene)
    assert picked["track"]["name"] == "Tempestade (2)" and picked["reason"] == "local"

    # Apagar a faixa da aventura não mexe na cópia publicada: outra aventura ainda toca.
    assert client.delete(f"/api/soundtrack/tracks/{mine['Maré baixa']['id']}", headers=player).status_code == 204
    second = client.post("/api/adventures", json={"publication_id": publication["id"]}, headers=player).json()["id"]
    again = {row["name"]: row for row in client.get(f"/api/adventures/{second}/soundtrack", headers=player).json()["tracks"]}
    assert _track_bytes(client, again["Maré baixa"]["id"], player) == audio["calm"]

    # O remix vira um cenário de quem remixou, com as faixas e a primeira revisão.
    remix = client.post(f"/api/publications/{publication['id']}/remix", headers=player)
    assert remix.status_code == 201, remix.text
    remix_id = remix.json()["scenario_id"]
    remixed = client.get(f"/api/scenarios/{remix_id}/soundtrack", headers=player).json()["tracks"]
    assert {row["name"] for row in remixed} == {"Maré baixa", "Tempestade", "Tempestade (2)"}
    assert len(client.get(f"/api/scenarios/{remix_id}/revisions", headers=player).json()["revisions"]) == 1


def test_publication_without_tracks_keeps_its_snapshot_and_hash(client, tmp_path):
    use_tmp_storage(tmp_path)
    from app import publication_tracks, publications
    sid = client.post("/api/scenarios", json={"title": "Sem trilha", "opening_text": "Silêncio."}).json()["id"]
    with db.session() as conn:
        source, snapshot = publications._load_source(conn, "scenario", sid)
        assert publication_tracks.attach(conn, "scenario", source, snapshot) is snapshot
        assert publication_tracks.attach(conn, "adventure", source, snapshot) is snapshot
        # Fotografia antiga (sem `tracks`) ou com linha estranha não cria nada.
        assert publication_tracks.install(conn, snapshot, scenario_id=sid) == 0
        assert publication_tracks.install(conn, {"tracks": [{"sha256": "../x", "ext": ".mp3"}, "x",
                                                            {"sha256": "a" * 64, "ext": ".exe"},
                                                            {"sha256": "b" * 64, "ext": ".mp3"}]}, scenario_id=sid) == 0
    published = client.post("/api/publications", json={"kind": "scenario", "source_id": sid}).json()
    assert "tracks" not in published["snapshot"]
