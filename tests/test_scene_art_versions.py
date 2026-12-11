"""Versões da arte de cena: nada é destruído, uma é a atual, dá para voltar."""

from __future__ import annotations

from pathlib import Path

from app import db, jobs
from test_scene import _seed, _stub_painter, pipeline_transport
from test_v3 import use_tmp_storage


def _ready_scene(client, tmp_path, monkeypatch) -> tuple[dict, dict]:
    use_tmp_storage(tmp_path)
    _stub_painter(monkeypatch, tmp_path)
    adv = _seed("The tavern is quiet tonight.")
    client.post(f"/api/adventures/{adv['id']}/scene", json={})
    jobs.process_pending(pipeline_transport())
    scene = client.post(f"/api/adventures/{adv['id']}/scene", json={}).json()
    assert scene["backdrop"]["status"] == "ready"
    return adv, scene


def test_generate_another_keeps_the_first_and_makes_the_new_one_current(
        client, tmp_path, monkeypatch):
    adv, scene = _ready_scene(client, tmp_path, monkeypatch)
    first_id = scene["backdrop"]["image"]["id"]
    base = f"/api/adventures/{adv['id']}/scene-art/{scene['signature']}"

    listed = client.get(base).json()
    assert [v["id"] for v in listed["versions"]] == [first_id]
    assert listed["current_id"] == first_id and listed["previous_id"] == ""

    queued = client.post(f"{base}/generate")
    assert queued.status_code == 202, queued.text
    assert queued.json()["pending"] is True
    # Segundo clique enquanto pinta não abre outro job.
    assert client.post(f"{base}/generate").json()["job_id"] == queued.json()["job_id"]
    # Enquanto a outra pinta, a faixa segue mostrando a arte atual.
    meanwhile = client.post(f"/api/adventures/{adv['id']}/scene", json={}).json()
    assert meanwhile["backdrop"]["image"]["id"] == first_id
    assert client.get(base).json()["pending"] is True

    assert jobs.process_pending(pipeline_transport()) == 1
    after = client.get(base).json()
    assert len(after["versions"]) == 2
    second_id = after["current_id"]
    assert second_id != first_id and after["previous_id"] == first_id
    assert after["pending"] is False
    with db.session() as conn:
        first = db.get_image(conn, first_id)
    assert first is not None and Path(first["file_path"]).is_file()

    shown = client.post(f"/api/adventures/{adv['id']}/scene", json={}).json()
    assert shown["signature"] == scene["signature"]
    assert shown["backdrop"] == {"status": "ready", "error": None,
                                 "image": shown["backdrop"]["image"]}
    assert shown["backdrop"]["image"]["id"] == second_id


def test_restore_previous_and_choose_a_version(client, tmp_path, monkeypatch):
    adv, scene = _ready_scene(client, tmp_path, monkeypatch)
    first_id = scene["backdrop"]["image"]["id"]
    base = f"/api/adventures/{adv['id']}/scene-art/{scene['signature']}"
    assert client.post(f"{base}/restore").status_code == 409

    client.post(f"{base}/generate")
    jobs.process_pending(pipeline_transport())
    second_id = client.get(base).json()["current_id"]

    restored = client.post(f"{base}/restore")
    assert restored.status_code == 200, restored.text
    assert restored.json()["current_id"] == first_id
    assert restored.json()["previous_id"] == second_id
    shown = client.post(f"/api/adventures/{adv['id']}/scene", json={}).json()
    assert shown["backdrop"]["image"]["id"] == first_id
    # Sem job novo: escolher não repinta.
    with db.session() as conn:
        assert not [j for j in db.list_jobs(conn, adv["id"]) if j["status"] == "pending"]

    chosen = client.put(f"{base}/current", json={"image_id": second_id})
    assert chosen.json()["current_id"] == second_id
    assert chosen.json()["previous_id"] == first_id
    assert [v["current"] for v in chosen.json()["versions"]] == [True, False]

    # Imagem de outra cena não entra como versão desta.
    with db.session() as conn:
        other = db.insert_image(conn, adventure_id=adv["id"], action_seq=-1,
                                file_path="x.png", kind="backdrop", ref_id="outra")
    assert client.put(f"{base}/current", json={"image_id": other["id"]}).status_code == 404


def test_scene_art_is_hidden_from_other_players(client, tmp_path, monkeypatch):
    from app import auth
    from conftest import TEST_AUTH_SECRET
    adv, scene = _ready_scene(client, tmp_path, monkeypatch)
    with db.session() as conn:
        conn.execute("UPDATE adventures SET owner='tester' WHERE id=?", (adv["id"],))
        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role, created_at)"
                     " VALUES('intruso','x','user','now')")
    token = auth.make_token("intruso", TEST_AUTH_SECRET, ttl_h=1)
    resp = client.get(f"/api/adventures/{adv['id']}/scene-art/{scene['signature']}",
                      headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 404
    assert client.get(f"/api/adventures/{adv['id']}/scene-art/zz").status_code == 404
