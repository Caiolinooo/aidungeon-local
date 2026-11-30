"""Vozes clonadas: gravar, falar, narrador e apagar."""

from __future__ import annotations

import base64
import json

import httpx

from app import auth, db, deps, settings_store, users
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER

RVQ = base64.b64encode(b"rvq-bytes").decode("ascii")


def _transport(capture: list, *, fail: str | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/audio/voices") and request.method == "POST":
            if fail == "short":
                return httpx.Response(400, json={
                    "error": {"code": "audio_too_short", "message": "curto"},
                })
            return httpx.Response(200, json={
                "id": "ignored",
                "name": "n",
                "ref_text": "t",
                "seconds": 2.5,
                "rvq_b64": RVQ,
            })
        if "/audio/voices/" in path and request.method == "PUT":
            capture.append(("put", json.loads(request.content.decode())))
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1]})
        if "/audio/voices/" in path and request.method == "DELETE":
            capture.append(("delete", path.rsplit("/", 1)[-1]))
            return httpx.Response(200, json={"id": path.rsplit("/", 1)[-1]})
        if path.endswith("/audio/speech"):
            capture.append(("speech", json.loads(request.content.decode())))
            return httpx.Response(200, content=b"ID3fake", headers={"content-type": "audio/mpeg"})
        return httpx.Response(404, json={"error": f"no mock route: {path}"})

    return httpx.MockTransport(handler)


def _use(client, transport) -> None:
    client.app.dependency_overrides[deps.get_http_transport] = lambda: transport


def _as_admin(client) -> None:
    token = auth.make_token(users.ADMIN_USERNAME, TEST_AUTH_SECRET, ttl_h=1)
    client.headers["Authorization"] = f"Bearer {token}"


def _clone(client, name="Clara", ref_text="Olá, esta é a minha voz."):
    return client.post(
        "/api/voices/clone",
        data={"name": name, "ref_text": ref_text},
        files={"file": ("voz.wav", b"RIFFfake-wav", "audio/wav")},
    )


def test_clone_is_listed_apart_from_builtins(client):
    capture: list = []
    _use(client, _transport(capture))
    try:
        resp = _clone(client)
    finally:
        client.app.dependency_overrides.clear()
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "Clara"
    assert body["id"].startswith("cv_")
    assert len(body["id"]) == 11
    with db.session() as conn:
        assert db.get_cloned_voice(conn, body["id"])["owner"] == TEST_AUTH_USER
    listed = client.get("/api/voices")
    assert listed.status_code == 200
    data = listed.json()
    assert data["voices"] == ["M1", "M2", "M3", "F1", "F2", "F3"]
    assert {"id": body["id"], "name": "Clara"} in data["cloned"]


def test_duplicate_name_is_conflict(client):
    capture: list = []
    _use(client, _transport(capture))
    try:
        first = _clone(client, name="Clara")
        second = _clone(client, name="clara")
    finally:
        client.app.dependency_overrides.clear()
    assert first.status_code == 200, first.text
    assert second.status_code == 409, second.text
    assert second.json()["error"]["code"] == "voice_name_taken"


def test_provider_short_audio_is_400(client):
    _use(client, _transport([], fail="short"))
    try:
        resp = _clone(client, name="Curta")
    finally:
        client.app.dependency_overrides.clear()
    assert resp.status_code == 400, resp.text
    assert resp.json()["error"]["code"] == "audio_too_short"


def test_narrator_accepts_cloned_voice_and_rejects_unknown(client):
    capture: list = []
    _use(client, _transport(capture))
    try:
        created = _clone(client, name="Narradora")
        assert created.status_code == 200, created.text
        voice_id = created.json()["id"]
        _as_admin(client)
        ok = client.put("/api/settings/voice", json={"narrator_voice": voice_id})
        bad = client.put("/api/settings/voice", json={"narrator_voice": "cv_00000000"})
    finally:
        client.app.dependency_overrides.clear()
    assert ok.status_code == 200, ok.text
    assert ok.json()["narrator_voice"] == voice_id
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_voice"


def test_tts_pushes_rvq_and_uses_cloned_id(client):
    capture: list = []
    _use(client, _transport(capture))
    try:
        created = _clone(client, name="Fala")
        assert created.status_code == 200, created.text
        voice_id = created.json()["id"]
        spoken = client.post("/api/tts", json={"text": "O vento sopra.", "voice": voice_id})
    finally:
        client.app.dependency_overrides.clear()
    assert spoken.status_code == 200, spoken.text
    puts = [item for item in capture if item[0] == "put"]
    speeches = [item for item in capture if item[0] == "speech"]
    assert len(puts) == 1
    assert puts[0][1]["rvq_b64"] == RVQ
    assert speeches[0][1]["voice"] == voice_id
    assert speeches[0][1]["model"] == "omnivoice"


def test_delete_clears_cards_and_resets_narrator(client):
    capture: list = []
    _use(client, _transport(capture))
    try:
        created = _clone(client, name="Temporaria")
        assert created.status_code == 200, created.text
        voice_id = created.json()["id"]
        with db.session() as conn:
            settings_store.apply_voice_update(conn, {"narrator_voice": voice_id})
            adventure = db.insert_adventure(conn, title="Voz")
            card = db.insert_card(conn, adventure["id"], title="NPC", voice=voice_id)
            adventure_id = adventure["id"]
            card_id = card["id"]
        removed = client.delete(f"/api/voices/{voice_id}")
    finally:
        client.app.dependency_overrides.clear()
    assert removed.status_code == 200, removed.text
    with db.session() as conn:
        assert db.get_cloned_voice(conn, voice_id) is None
        assert db.get_card(conn, adventure_id, card_id)["voice"] == ""
        assert settings_store.effective_voice_settings(conn)["narrator_voice"] == "M1"
    assert ("delete", voice_id) in capture


def _admin_token() -> str:
    return "Bearer " + auth.make_token(users.ADMIN_USERNAME, TEST_AUTH_SECRET, ttl_h=1)


def test_admin_cloned_narrator_speaks_for_every_player(client):
    """O clone que o admin pôs como narrador narra para os outros jogadores,
    e a voz pronta de um NPC continua a do NPC (não vira a do narrador)."""
    capture: list = []
    _use(client, _transport(capture))
    player = client.headers["Authorization"]
    try:
        client.headers["Authorization"] = _admin_token()
        created = _clone(client, name="Narradora")
        assert created.status_code == 200, created.text
        voice_id = created.json()["id"]
        assert client.put("/api/settings/voice",
                          json={"narrator_voice": voice_id}).status_code == 200
        client.headers["Authorization"] = player
        with db.session() as conn:
            adventure_id = db.insert_adventure(conn, title="Minha", owner=TEST_AUTH_USER)["id"]
        narration = client.post("/api/tts", json={"text": "O vento sopra.",
                                                  "adventure_id": adventure_id})
        npc = client.post("/api/tts", json={"text": "Olá.", "voice": "F2",
                                            "adventure_id": adventure_id})
    finally:
        client.app.dependency_overrides.clear()
    assert narration.status_code == 200, narration.text
    assert npc.status_code == 200, npc.text
    spoken = [item[1]["voice"] for item in capture if item[0] == "speech"]
    assert spoken == [voice_id, "F2"]


def test_someone_elses_clone_is_still_refused(client):
    capture: list = []
    _use(client, _transport(capture))
    player = client.headers["Authorization"]
    try:
        client.headers["Authorization"] = _admin_token()
        voice_id = _clone(client, name="Particular").json()["id"]
        client.headers["Authorization"] = player
        spoken = client.post("/api/tts", json={"text": "Oi.", "voice": voice_id})
    finally:
        client.app.dependency_overrides.clear()
    assert spoken.status_code == 404
    assert spoken.json()["error"]["code"] == "voice_not_found"


def test_clone_names_are_unique_per_owner(client):
    capture: list = []
    _use(client, _transport(capture))
    player = client.headers["Authorization"]
    try:
        client.headers["Authorization"] = _admin_token()
        first = _clone(client, name="Clara")
        client.headers["Authorization"] = player
        second = _clone(client, name="clara")
        third = _clone(client, name="CLARA")
    finally:
        client.app.dependency_overrides.clear()
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert third.status_code == 409, third.text


def test_old_global_name_index_is_replaced(tmp_path):
    """Banco de antes da 041: o índice global sai e entra o índice por dono."""
    import sqlite3
    from pathlib import Path

    conn = sqlite3.connect(tmp_path / "old.db")
    conn.executescript(
        "CREATE TABLE cloned_voices (id TEXT PRIMARY KEY, name TEXT NOT NULL, ref_text TEXT NOT NULL,"
        " rvq BLOB NOT NULL, sample_seconds REAL NOT NULL DEFAULT 0, owner TEXT DEFAULT '',"
        " created_at TEXT NOT NULL);"
        "CREATE UNIQUE INDEX idx_cloned_voices_name ON cloned_voices(name COLLATE NOCASE);"
    )
    migration = Path(db.MIGRATIONS_DIR) / "041_cloned_voice_names_per_owner.sql"
    conn.row_factory = sqlite3.Row
    db._apply_migration(conn, migration)
    row = "INSERT INTO cloned_voices(id, name, ref_text, rvq, owner, created_at) VALUES(?,?,?,?,?,?)"
    conn.execute(row, ("cv_00000001", "Clara", "t", b"x", "ana", "now"))
    conn.execute(row, ("cv_00000002", "clara", "t", b"x", "bia", "now"))
    try:
        conn.execute(row, ("cv_00000003", "CLARA", "t", b"x", "bia", "now"))
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("o mesmo dono não pode repetir o nome")
    finally:
        conn.close()


def test_tts_plan_gives_npc_lines_their_voice(client):
    capture: list = []
    _use(client, _transport(capture))
    try:
        voice_id = _clone(client, name="Voz do Bruno").json()["id"]
        with db.session() as conn:
            adventure_id = db.insert_adventure(conn, title="Plano", owner=TEST_AUTH_USER)["id"]
            db.insert_card(conn, adventure_id, title="Marina", type="character", voice="F1")
            db.insert_card(conn, adventure_id, title="Bruno", type="character", voice=voice_id)
            db.insert_card(conn, adventure_id, title="Tom", type="character", voice="cv_00000000")
        planned = client.post("/api/tts/plan", json={
            "adventure_id": adventure_id,
            "text": 'A porta rangeu. "Quem é?", perguntou Marina. Bruno disse: "Sou eu." '
                    '"Fiquem", pediu Tom.',
        })
        alone = client.post("/api/tts/plan", json={"text": '"Oi", disse Marina.'})
    finally:
        client.app.dependency_overrides.clear()
    assert planned.status_code == 200, planned.text
    segments = [(item["text"], item["voice"]) for item in planned.json()["segments"]]
    assert segments == [
        ("A porta rangeu.", None),
        ("Quem é?", "F1"),
        ("perguntou Marina. Bruno disse:", None),
        ("Sou eu.", voice_id),
        # Voz que não existe (ou de outra pessoa) fica com o narrador.
        ("Fiquem, pediu Tom.", None),
    ]
    # Sem aventura não há NPCs: um trecho só, do narrador.
    assert [(item["text"], item["voice"]) for item in alone.json()["segments"]] == [
        ('"Oi", disse Marina.', None)]


def test_refused_voice_key_says_what_to_fix(client):
    """401 do servidor de voz (chave errada) vira uma frase em português."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"code": "unauthorized"}})

    _use(client, httpx.MockTransport(handler))
    try:
        spoken = client.post("/api/tts", json={"text": "Oi.", "voice": "M1"})
    finally:
        client.app.dependency_overrides.clear()
    assert spoken.status_code == 502
    error = spoken.json()["error"]
    assert error["code"] == "auth_error"
    assert "recusou a chave" in error["message"]
