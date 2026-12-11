"""Gerenciamento de aventuras: PATCH (rename), DELETE, backup completo
(export-all) e import multi-aventura com round-trip."""

from __future__ import annotations

import io
import json
import zipfile

from conftest import add_action, make_adventure

from app import db


# ------------------------------------------------------------------ PATCH
def test_patch_adventure_renames(client):
    adv = make_adventure(title="Old Title", description="d", tags=["a"])
    res = client.patch(f"/api/adventures/{adv['id']}", json={"title": "New Title"})
    assert res.status_code == 200
    assert res.json()["title"] == "New Title"
    # campos ausentes não mudam
    assert res.json()["description"] == "d"
    assert res.json()["tags"] == ["a"]


def test_patch_adventure_tags_and_description(client):
    adv = make_adventure()
    res = client.patch(f"/api/adventures/{adv['id']}",
                       json={"description": "nova", "tags": ["x", "y"]})
    assert res.status_code == 200
    body = res.json()
    assert body["description"] == "nova"
    assert body["tags"] == ["x", "y"]


def test_patch_adventure_not_found(client):
    res = client.patch("/api/adventures/nope", json={"title": "x"})
    assert res.status_code == 404


def test_patch_adventure_empty_title_rejected(client):
    adv = make_adventure()
    res = client.patch(f"/api/adventures/{adv['id']}", json={"title": ""})
    assert res.status_code == 422


# ----------------------------------------------------------------- DELETE
def _dependents(adventure_id: str) -> dict[str, int]:
    with db.session() as conn:
        return {
            table: conn.execute(
                f"SELECT COUNT(*) AS c FROM {table} WHERE adventure_id=?",
                (adventure_id,)).fetchone()["c"]
            for table in ("actions", "story_cards", "memories", "npc_memories", "images", "jobs")
        }


def _full_adventure() -> dict:
    adv = make_adventure(title="Farol", owner="tester")
    add_action(adv["id"], 0, "start", "Once upon a time.")
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], title="NPC", entry="e")
        db.insert_memory(conn, adv["id"], "mem")
        db.insert_npc_memory(conn, adventure_id=adv["id"], card_id=card["id"],
                             kind="event", text="viu o rio")
    return adv


def test_delete_adventure_goes_to_trash_and_keeps_dependents(client):
    """Apagar manda para a lixeira: some das listas e do jogo, mas nada é destruído."""
    adv = _full_adventure()

    res = client.delete(f"/api/adventures/{adv['id']}")
    assert res.status_code == 200
    body = res.json()
    assert body["deleted"] is True and body["id"] == adv["id"] and body["purged"] is False
    assert body["deleted_at"] and body["purge_at"] > body["deleted_at"]

    assert client.get(f"/api/adventures/{adv['id']}").status_code == 404
    assert all(a["id"] != adv["id"] for a in client.get("/api/adventures").json())
    counts = _dependents(adv["id"])
    assert counts["actions"] == 1 and counts["story_cards"] == 1
    assert counts["memories"] == 1 and counts["npc_memories"] == 1


def test_deleted_adventure_is_unreachable_for_play(client):
    adv = _full_adventure()
    client.delete(f"/api/adventures/{adv['id']}")
    base = f"/api/adventures/{adv['id']}"
    assert client.post(f"{base}/action", json={"type": "do", "text": "andar"}).status_code == 404
    assert client.post(f"{base}/undo").status_code == 404
    assert client.patch(base, json={"title": "x"}).status_code == 404
    assert client.get(f"{base}/character").status_code == 404
    assert client.get(f"{base}/cards").status_code == 404
    assert client.get(f"{base}/export").status_code == 404
    assert client.get(f"{base}/package").status_code == 404
    # O backup completo também não leva o que está na lixeira.
    backup = client.get("/api/adventures/export")
    assert backup.headers["X-Adventure-Count"] == "0"
    # Apagar de novo, sem pedir para apagar de vez, não faz nada.
    assert client.delete(base).status_code == 409


def test_trash_lists_deleted_adventures_with_purge_date(client):
    kept = make_adventure(title="Fica", owner="tester")
    adv = _full_adventure()
    client.delete(f"/api/adventures/{adv['id']}")

    rows = client.get("/api/adventures?trash=1").json()
    assert [row["id"] for row in rows] == [adv["id"]]
    assert rows[0]["title"] == "Farol" and rows[0]["action_count"] == 1
    assert rows[0]["deleted_at"] and rows[0]["purge_at"]
    assert [a["id"] for a in client.get("/api/adventures").json()] == [kept["id"]]


def test_restore_brings_the_adventure_back_whole(client):
    adv = _full_adventure()
    before = client.get(f"/api/adventures/{adv['id']}").json()
    client.delete(f"/api/adventures/{adv['id']}")

    res = client.post(f"/api/adventures/{adv['id']}/restore")
    assert res.status_code == 200
    assert res.json() == {"restored": True, "id": adv["id"], "title": "Farol"}

    after = client.get(f"/api/adventures/{adv['id']}").json()
    assert after["actions"] == before["actions"]
    assert [c["id"] for c in after["story_cards"]] == [c["id"] for c in before["story_cards"]]
    assert after["updated_at"] == before["updated_at"]
    assert client.get("/api/adventures?trash=1").json() == []
    assert any(a["id"] == adv["id"] for a in client.get("/api/adventures").json())
    # Restaurar o que não está na lixeira responde 404.
    assert client.post(f"/api/adventures/{adv['id']}/restore").status_code == 404


def test_purge_removes_dependents_and_image_files(client, tmp_path):
    adv = _full_adventure()
    picture = tmp_path / "cena.png"
    picture.write_bytes(b"png")
    with db.session() as conn:
        db.insert_image(conn, adventure_id=adv["id"], action_seq=0, file_path=str(picture))
    # Apagar de vez só vale para o que já está na lixeira.
    assert client.delete(f"/api/adventures/{adv['id']}?purge=1").status_code == 409
    client.delete(f"/api/adventures/{adv['id']}")

    res = client.delete(f"/api/adventures/{adv['id']}?purge=1")
    assert res.status_code == 200
    assert res.json() == {"deleted": True, "id": adv["id"], "purged": True}
    assert _dependents(adv["id"]) == {
        "actions": 0, "story_cards": 0, "memories": 0, "npc_memories": 0, "images": 0, "jobs": 0}
    with db.session() as conn:
        assert conn.execute("SELECT 1 FROM adventures WHERE id=?", (adv["id"],)).fetchone() is None
    assert client.get("/api/adventures?trash=1").json() == []
    assert client.post(f"/api/adventures/{adv['id']}/restore").status_code == 404


def test_trash_purges_after_thirty_days(client):
    """Passado o prazo, listar a lixeira (ou subir o servidor) apaga de vez."""
    from datetime import datetime, timedelta, timezone

    from app import trash
    old = _full_adventure()
    recent = make_adventure(title="Recente", owner="tester")
    for adv in (old, recent):
        client.delete(f"/api/adventures/{adv['id']}")
    stale = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat(
        timespec="milliseconds").replace("+00:00", "Z")
    with db.session() as conn:
        conn.execute("UPDATE adventures SET deleted_at=? WHERE id=?", (stale, old["id"]))

    rows = client.get("/api/adventures?trash=1").json()
    assert [row["id"] for row in rows] == [recent["id"]]
    assert _dependents(old["id"])["actions"] == 0
    # O mesmo passe roda no boot e não toca no que ainda está no prazo.
    trash.purge_expired_at_startup()
    assert [row["id"] for row in client.get("/api/adventures?trash=1").json()] == [recent["id"]]


def test_trash_belongs_to_the_owner(client):
    """Jogador convidado não vê, não restaura e não apaga a lixeira do dono."""
    from app import auth, users
    from conftest import TEST_AUTH_SECRET
    with db.session() as conn:
        users.create_user(conn, "Ana", "senha-da-ana-123")
    adv = make_adventure(title="Da Ana", owner="Ana")
    with db.session() as conn:
        db.share_adventure(conn, adv["id"], "tester")
    ana = {"Authorization": f"Bearer {auth.make_token('Ana', TEST_AUTH_SECRET, ttl_h=1)}"}
    # Convidado não manda a aventura do dono para a lixeira.
    assert client.delete(f"/api/adventures/{adv['id']}").status_code == 403
    assert client.delete(f"/api/adventures/{adv['id']}", headers=ana).status_code == 200

    assert client.get("/api/adventures?trash=1").json() == []
    assert client.post(f"/api/adventures/{adv['id']}/restore").status_code == 403
    assert client.delete(f"/api/adventures/{adv['id']}?purge=1").status_code == 403
    assert [row["id"] for row in client.get("/api/adventures?trash=1", headers=ana).json()] == [adv["id"]]
    assert client.post(f"/api/adventures/{adv['id']}/restore", headers=ana).status_code == 200
    # De volta, o convidado joga de novo.
    assert client.get(f"/api/adventures/{adv['id']}").status_code == 200


def test_delete_adventure_not_found(client):
    assert client.delete("/api/adventures/nope").status_code == 404


# ------------------------------------------------------ backup completo
def _zip_members(blob: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        return zf.namelist()


def test_export_all_zip_one_folder_per_adventure(client):
    a1 = make_adventure(title="Alpha Quest")
    a2 = make_adventure(title="Beta Tale")
    add_action(a1["id"], 0, "start", "Alpha begins.")
    add_action(a2["id"], 0, "start", "Beta begins.")
    add_action(a2["id"], 1, "continue", "Beta continues.")

    res = client.get("/api/adventures/export")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"
    members = _zip_members(res.content)
    for slug in ("Alpha-Quest", "Beta-Tale"):
        assert any(m.endswith(f"-{slug}/metadata.json") for m in members), slug
        assert any(m.endswith(f"-{slug}/actions-001.json") for m in members), slug


def test_export_all_route_not_shadowed_by_adventure_id(client):
    """GET /adventures/export não pode cair no handler /{adventure_id}."""
    make_adventure()
    res = client.get("/api/adventures/export")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/zip"


def test_backup_all_round_trip_restores_everything(client):
    a1 = make_adventure(title="Keep Me", plot_essentials="plot alpha")
    a2 = make_adventure(title="And Me", plot_essentials="plot beta")
    add_action(a1["id"], 0, "start", "Alpha opening.")
    add_action(a1["id"], 1, "continue", "Alpha continues.")
    add_action(a2["id"], 0, "start", "Beta opening.")
    with db.session() as conn:
        db.insert_card(conn, a1["id"], title="Hero", entry="the chosen one",
                       triggers=["hero"])

    blob = client.get("/api/adventures/export").content
    for aid in (a1["id"], a2["id"]):
        client.delete(f"/api/adventures/{aid}")
    assert client.get("/api/adventures").json() == []

    res = client.post("/api/import/aidungeon",
                      files={"file": ("backup.zip", blob, "application/zip")})
    assert res.status_code == 201
    report = res.json()
    assert report["multi"] is True
    assert report["imported"] == 2

    titles = {a["title"] for a in client.get("/api/adventures").json()}
    assert titles == {"Keep Me", "And Me"}
    restored = {a["title"]: a["id"] for a in client.get("/api/adventures").json()}
    state = client.get(f"/api/adventures/{restored['Keep Me']}").json()
    assert [a["text"] for a in state["actions"]] == ["Alpha opening.", "Alpha continues."]
    assert state["plot_essentials"] == "plot alpha"
    assert state["story_cards"][0]["title"] == "Hero"
    assert state["story_cards"][0]["triggers"] == ["hero"]


def test_import_multi_partial_failure_still_imports_valid(client):
    """Uma pasta corrompida não derruba as aventuras válidas do backup."""
    adv = make_adventure(title="Good One")
    add_action(adv["id"], 0, "start", "Opening.")
    good = client.get(f"/api/adventures/{adv['id']}/export").content

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        with zipfile.ZipFile(io.BytesIO(good)) as src:
            for name in src.namelist():
                zf.writestr(f"001-good/{name}", src.read(name))
        zf.writestr("002-broken/metadata.json", "{not json")
    res = client.post("/api/import/aidungeon",
                      files={"file": ("b.zip", buf.getvalue(), "application/zip")})
    assert res.status_code == 201
    report = res.json()
    assert report["imported"] == 1
    assert any("error" in r for r in report["results"])
    assert any(a["title"] == "Good One" and a["id"] != adv["id"]
               for a in client.get("/api/adventures").json())


def test_create_survives_portrait_job_failure(client, monkeypatch):
    """Um job de retrato que levanta não pode apagar a aventura já gravada."""
    created = client.post("/api/scenarios", json={
        "title": "Harbor Draft",
        "opening_text": "The tide is out.",
        "story_cards": [{
            "title": "Harbor",
            "type": "location",
            "triggers": ["harbor"],
            "entry": "Wet stone.",
        }],
    })
    assert created.status_code == 201, created.text

    def boom(conn, adventure_id):
        raise RuntimeError("queue down")

    monkeypatch.setattr("app.routes.adventures.jobs.enqueue_all_portraits", boom)
    made = client.post("/api/adventures", json={"scenario_id": created.json()["id"]})
    assert made.status_code == 201, made.text
    adventure_id = made.json()["id"]
    got = client.get(f"/api/adventures/{adventure_id}")
    assert got.status_code == 200, got.text
    assert got.json()["title"] == "Harbor Draft"
