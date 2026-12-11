"""Partidas de uma publicação ficam registradas: a contagem e os números do
autor não caem quando o save é apagado, vai para a lixeira ou sai de vez."""

from __future__ import annotations

import json
import sqlite3

import pytest

from app import auth as auth_core
from app import community, db, playtest, portability, users
from app.routes import adventures as adventure_routes
from app.sim import ending

from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER


@pytest.fixture(autouse=True)
def _quiet_creation(monkeypatch):
    monkeypatch.setattr(adventure_routes, "_enqueue_creation_jobs", lambda _aid: None)
    monkeypatch.setattr(adventure_routes.consistency, "audit", lambda *_args: {})


def _as(client, name: str):
    token = auth_core.make_token(name, TEST_AUTH_SECRET, ttl_h=1)
    client.headers["Authorization"] = f"Bearer {token}"
    return client


@pytest.fixture
def world(client):
    """Um mundo publicado pelo tester e a conta Mira para jogar."""
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass-1")
        scenario = db.insert_scenario(conn, title="Porto Velho", description="neblina no cais",
                                      opening_text="A maré sobe.", owner=TEST_AUTH_USER)
    res = client.post("/api/publications", json={"kind": "scenario", "source_id": scenario["id"]})
    assert res.status_code == 201, res.text
    return {"scenario": scenario, "pub": res.json()["id"]}


def _play(client, publication_id: str) -> str:
    res = client.post("/api/adventures", json={"publication_id": publication_id})
    assert res.status_code == 201, res.text
    return res.json()["id"]


def _count(client, publication_id: str) -> int:
    listed = {item["id"]: item for item in client.get("/api/publications").json()}
    detail = client.get(f"/api/publications/{publication_id}").json()
    assert listed[publication_id]["play_count"] == detail["play_count"]
    return detail["play_count"]


def test_play_count_survives_delete_trash_and_purge(client, world):
    pub = world["pub"]
    _as(client, "Mira")
    first, second = _play(client, pub), _play(client, pub)
    with db.session() as conn:
        db.insert_action(conn, first, 1, "do", "> You abre a porta")
        db.insert_action(conn, first, 2, "continue", "A porta range.")
        sim = json.loads(conn.execute(
            "SELECT sim_state FROM adventures WHERE id=?", (first,)).fetchone()[0] or "{}")
        assert ending.finish(sim, ending.RESULTS[0])
        conn.execute("UPDATE adventures SET sim_state=? WHERE id=?", (json.dumps(sim), first))
    assert _count(client, pub) == 2

    # Lixeira: a contagem fica.
    assert client.delete(f"/api/adventures/{first}").json()["purged"] is False
    assert _count(client, pub) == 2
    # Esvaziar a lixeira: a contagem continua 2.
    assert client.delete(f"/api/adventures/{first}?purge=1").json()["purged"] is True
    with db.session() as conn:
        assert conn.execute("SELECT 1 FROM adventures WHERE id=?", (first,)).fetchone() is None
    assert _count(client, pub) == 2
    detail = client.get(f"/api/publications/{pub}").json()
    assert detail["played"] is True

    # Os números do autor guardam os turnos e o final da partida apagada.
    _as(client, TEST_AUTH_USER)
    data = client.get(f"/api/publications/{pub}/analytics").json()
    assert (data["plays"], data["players"], data["turns"], data["completed"]) == (2, 1, 2, 1)
    assert data["turns_per_play"] == 1.0 and data["completion"] == 0.5
    assert data["versions"][0]["plays"] == 2 and data["versions"][0]["completed"] == 1
    assert client.get("/api/publications?sort=plays").json()[0]["id"] == pub

    # Apagar a conta de quem jogou leva os saves, não a contagem.
    with db.session() as conn:
        users.delete_user(conn, "Mira")
        assert conn.execute("SELECT 1 FROM adventures WHERE id=?", (second,)).fetchone() is None
    assert _count(client, pub) == 2


def test_who_played_still_rates_after_deleting_the_save(client, world):
    pub = world["pub"]
    _as(client, "Mira")
    assert client.post(f"/api/publications/{pub}/feedback",
                       json={"rating": 4}).json()["error"]["code"] == "not_played"
    save = _play(client, pub)
    client.delete(f"/api/adventures/{save}")
    client.delete(f"/api/adventures/{save}?purge=1")
    assert client.get(f"/api/publications/{pub}/feedback").json()["can_rate"] is True
    assert client.post(f"/api/publications/{pub}/feedback", json={"rating": 4}).status_code == 201


def test_playtests_and_copies_never_count(client, world):
    pub = world["pub"]
    save = _play(client, pub)
    assert _count(client, pub) == 1

    # Partida de teste feita de um save que veio do catálogo.
    test = playtest.create(world["scenario"], TEST_AUTH_USER, from_adventure_id=save)
    with db.session() as conn:
        row = conn.execute("SELECT source, publication_id FROM adventures WHERE id=?",
                           (test["id"],)).fetchone()
        assert row["source"] == "playtest"
        assert community.record_play(conn, {**dict(row), "id": test["id"]}) is False
    assert _count(client, pub) == 1
    assert playtest.discard(test["id"]) is True
    assert _count(client, pub) == 1

    # Duplicar o save é a mesma partida, não outra.
    copy = portability.duplicate(save, user=TEST_AUTH_USER)
    with db.session() as conn:
        assert conn.execute("SELECT publication_id FROM adventures WHERE id=?",
                            (copy["id"],)).fetchone()[0] == pub
    assert _count(client, pub) == 1


def test_deleting_the_publication_drops_its_play_records(client, world):
    pub = world["pub"]
    _play(client, pub)
    assert client.delete(f"/api/publications/{pub}").status_code in (200, 204)
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM publication_plays").fetchone()[0] == 0


def test_migration_backfills_plays_from_existing_saves(tmp_path, monkeypatch):
    """Banco de antes da 061: cada save ligado a uma publicação vira uma
    partida, menos a de teste; o link de cena ganha quem o criou."""
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.executescript(db.SCHEMA_PATH.read_text(encoding="utf-8"))
    numbers = [number for number, _ in db._migration_files()]
    conn.execute("CREATE TABLE schema_migrations(number INTEGER PRIMARY KEY, applied_at TEXT)")
    conn.executemany("INSERT INTO schema_migrations VALUES(?, 'x')",
                     [(number,) for number in numbers if number != 61])
    conn.execute("DROP TABLE publication_plays")
    conn.execute("INSERT INTO publications(id, kind, source_id, owner, title, created_at, updated_at)"
                 " VALUES('p1','scenario','s1','ana','Porto','t','t')")
    for aid, owner, source, pub, deleted in (
            ("a1", "mira", "new", "p1", None), ("a2", "davi", "new", "p1", "2026-01-01"),
            ("a3", "ana", "playtest", "p1", None), ("a4", "mira", "new", None, None)):
        conn.execute(
            "INSERT INTO adventures(id, title, owner, source, publication_id, publication_version,"
            " created_at, deleted_at) VALUES(?,?,?,?,?,?,?,?)",
            (aid, "x", owner, source, pub, 2 if pub else None, "2026-01-01T00:00:00.000Z", deleted))
    conn.execute("INSERT INTO scene_shares(token, adventure_id, owner, from_seq, to_seq, created_at)"
                 " VALUES('tok','a1','mira',0,1,'t')")
    conn.commit()
    conn.close()
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(path))

    db.init_db()
    db.init_db()  # rodar de novo não duplica

    with db.session() as conn:
        rows = conn.execute(
            "SELECT adventure_id, username, version, started_at FROM publication_plays"
            " ORDER BY adventure_id").fetchall()
        assert [tuple(row) for row in rows] == [
            ("a1", "mira", 2, "2026-01-01T00:00:00.000Z"),
            ("a2", "davi", 2, "2026-01-01T00:00:00.000Z"),
        ]
        assert conn.execute("SELECT created_by FROM scene_shares").fetchone()[0] == "mira"
        assert 61 in {row[0] for row in conn.execute("SELECT number FROM schema_migrations")}
