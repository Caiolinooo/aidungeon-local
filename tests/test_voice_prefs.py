"""Velocidade e volume da voz por jogador, gravados no servidor."""

from __future__ import annotations

from app import db, users


def _login(client, username, password):
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def test_voice_speed_and_volume_default_and_save_per_user(client):
    path = "/api/settings/voice/me"
    assert client.get(path).json() == {"voice_speed": 1.0, "voice_volume": 1.0}

    saved = client.put(path, json={"voice_speed": 1.5})
    assert saved.status_code == 200, saved.text
    assert saved.json() == {"voice_speed": 1.5, "voice_volume": 1.0}
    # Campo omitido fica como estava.
    assert client.put(path, json={"voice_volume": 0.4}).json() == {
        "voice_speed": 1.5, "voice_volume": 0.4}
    assert client.get(path).json() == {"voice_speed": 1.5, "voice_volume": 0.4}

    # Jogador comum (não admin) grava a própria preferência, e ela é só dele.
    owner = client.headers["Authorization"]
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    _login(client, "Mira", "mira-pass")
    assert client.get(path).json() == {"voice_speed": 1.0, "voice_volume": 1.0}
    assert client.put(path, json={"voice_speed": 0.75, "voice_volume": 1.5}).status_code == 200
    # A configuração do servidor de voz continua só do admin.
    assert client.put("/api/settings/voice", json={"enabled": False}).status_code == 403
    client.headers["Authorization"] = owner
    assert client.get(path).json() == {"voice_speed": 1.5, "voice_volume": 0.4}
    # A configuração global de voz não ganhou campos pessoais.
    assert "voice_speed" not in client.get("/api/settings/voice").json()


def test_voice_speed_and_volume_reject_values_out_of_range(client):
    path = "/api/settings/voice/me"
    for body in ({"voice_speed": 0.49}, {"voice_speed": 2.01}, {"voice_volume": -0.1},
                 {"voice_volume": 1.6}, {"voice_speed": "rápido"}):
        assert client.put(path, json=body).status_code == 422, body
    assert client.get(path).json() == {"voice_speed": 1.0, "voice_volume": 1.0}
    for body in ({"voice_speed": 0.5}, {"voice_speed": 2.0}, {"voice_volume": 0}, {"voice_volume": 1.5}):
        assert client.put(path, json=body).status_code == 200, body


def test_existing_database_gets_the_052_tables(tmp_path, monkeypatch):
    """Banco de antes da 052: a migration cria a coluna e a tabela sem perder linhas."""
    import sqlite3
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(tmp_path / "old.db"))
    db.init_db()
    raw = sqlite3.connect(tmp_path / "old.db")
    raw.executescript(
        "DROP TABLE user_voice_prefs;"
        "ALTER TABLE npc_memories DROP COLUMN username;"
        "DELETE FROM schema_migrations WHERE number=52;"
        "INSERT INTO npc_memories(id, adventure_id, card_id, kind, text, mood, created_at)"
        " VALUES('m1','a','c','dialogue','Eu: oi','', '2026-01-01');")
    raw.commit()
    raw.close()
    db.init_db()
    with db.session() as conn:
        row = conn.execute("SELECT text, username FROM npc_memories WHERE id='m1'").fetchone()
        assert (row["text"], row["username"]) == ("Eu: oi", "")
        assert conn.execute("SELECT COUNT(*) FROM user_voice_prefs").fetchone()[0] == 0
