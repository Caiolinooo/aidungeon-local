"""Galeria pessoal: só as minhas aventuras, favoritas, coleções, busca e apagar."""

from __future__ import annotations

from pathlib import Path

from app import auth, db, jobs
from conftest import TEST_AUTH_SECRET, add_action
from test_scene import _stub_painter, pipeline_transport
from test_v2 import PNG_BYTES
from test_v3 import use_tmp_storage


def _user(name: str) -> dict:
    with db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role, created_at)"
                     " VALUES(?,?,?,?)", (name, "x", "user", "now"))
    return {"Authorization": f"Bearer {auth.make_token(name, TEST_AUTH_SECRET, ttl_h=1)}"}


def _image(tmp_path: Path, adventure_id: str, name: str, **fields) -> dict:
    path = tmp_path / f"{name}.png"
    path.write_bytes(PNG_BYTES)
    with db.session() as conn:
        return db.insert_image(conn, adventure_id=adventure_id,
                               action_seq=fields.pop("action_seq", -1),
                               file_path=str(path), **fields)


def _world(tmp_path: Path) -> dict:
    with db.session() as conn:
        mine = db.insert_adventure(conn, title="Minha campanha", owner="tester")
        shared = db.insert_adventure(conn, title="Mesa da Ana", owner="ana")
        other = db.insert_adventure(conn, title="Segredo do Beto", owner="beto")
        studio = db.insert_adventure(conn, title="Estúdio", owner="tester",
                                     source="character_studio")
        db.share_adventure(conn, shared["id"], "tester")
        ada = db.insert_card(conn, mine["id"], type="character", title="Ada Vane")
        porto = db.insert_card(conn, mine["id"], type="location", title="Porto Cinzento")
    add_action(mine["id"], 0, "start", "Começo.")
    add_action(mine["id"], 1, "see", "Ada ergue a lanterna no cais")
    out = {
        "mine": mine, "shared": shared, "other": other, "studio": studio, "ada": ada,
        "scene": _image(tmp_path, mine["id"], "scene", action_seq=1, kind="scene",
                        prompt="a woman lifting a lantern on a pier"),
        "portrait": _image(tmp_path, mine["id"], "portrait", kind="portrait",
                           ref_id=ada["id"], prompt="silver-haired captain"),
        "location": _image(tmp_path, mine["id"], "location", kind="location",
                           ref_id=porto["id"], prompt="grey harbour at dawn"),
        "shared_img": _image(tmp_path, shared["id"], "shared", kind="backdrop",
                             ref_id="r", prompt="a round table"),
        "shared_upload": _image(tmp_path, shared["id"], "upload", kind="item",
                                ref_id="anel", prompt="foto da Ana"),
        "other_img": _image(tmp_path, other["id"], "other", kind="scene",
                            action_seq=3, prompt="hidden vault"),
        "studio_img": _image(tmp_path, studio["id"], "studio", kind="portrait",
                             prompt="studio face"),
        "clip": _image(tmp_path, mine["id"], "clip", kind="clip", media_type="video/mp4"),
    }
    with db.session() as conn:
        conn.execute("UPDATE images SET uploaded_by='ana' WHERE id=?",
                     (out["shared_upload"]["id"],))
    return out


def test_mine_lists_only_my_and_shared_adventures(client, tmp_path):
    world = _world(tmp_path)
    assert client.get("/api/images").status_code == 400
    data = client.get("/api/images?mine=1").json()
    ids = {item["id"] for item in data["items"]}
    assert ids == {world[k]["id"] for k in ("scene", "portrait", "location", "shared_img")}
    assert data["total"] == 4
    # Outra pessoa, o estúdio, o upload privado da Ana e o clipe ficam de fora.
    for hidden in ("other_img", "studio_img", "shared_upload", "clip"):
        assert world[hidden]["id"] not in ids
    titles = {row["title"]: row["count"] for row in data["adventures"]}
    assert titles == {"Minha campanha": 3, "Mesa da Ana": 1}
    by_id = {item["id"]: item for item in data["items"]}
    assert by_id[world["portrait"]["id"]]["label"] == "Ada Vane"
    assert by_id[world["location"]["id"]]["label"] == "Porto Cinzento"
    assert by_id[world["scene"]["id"]]["label"] == "Ada ergue a lanterna no cais"
    assert by_id[world["scene"]["id"]]["can_delete"] is True
    assert by_id[world["shared_img"]["id"]]["can_delete"] is False
    # A Ana enxerga o próprio upload; o Beto não enxerga nada da campanha alheia.
    ana = client.get("/api/images?mine=1", headers=_user("ana")).json()
    assert {item["id"] for item in ana["items"]} == {
        world["shared_img"]["id"], world["shared_upload"]["id"]}
    beto = client.get("/api/images?mine=1", headers=_user("beto")).json()
    assert [item["id"] for item in beto["items"]] == [world["other_img"]["id"]]


def test_search_by_character_place_prompt_and_filters(client, tmp_path):
    world = _world(tmp_path)

    def found(query: str) -> set[str]:
        return {item["id"] for item in client.get(f"/api/images?mine=1&{query}").json()["items"]}

    assert found("q=ada") == {world["scene"]["id"], world["portrait"]["id"]}
    assert found("q=porto") == {world["location"]["id"]}
    assert found("q=round table") == {world["shared_img"]["id"]}
    assert found("q=vault") == set()
    assert found("kind=portrait") == {world["portrait"]["id"]}
    assert found(f"adventure_id={world['shared']['id']}") == {world["shared_img"]["id"]}
    assert found(f"adventure_id={world['other']['id']}") == set()
    assert client.get("/api/images?mine=1&kind=clip").status_code == 400
    page = client.get("/api/images?mine=1&limit=2&offset=2").json()
    assert len(page["items"]) == 2 and page["total"] == 4


def test_favourites_and_named_collections_are_per_user(client, tmp_path):
    world = _world(tmp_path)
    scene_id, shared_id = world["scene"]["id"], world["shared_img"]["id"]
    fav = client.put(f"/api/gallery/images/{scene_id}/mark", json={"on": True})
    assert fav.status_code == 200 and fav.json()["favorite"] is True
    client.put(f"/api/gallery/images/{scene_id}/mark", json={"collection": "  Capas   boas ", "on": True})
    client.put(f"/api/gallery/images/{shared_id}/mark", json={"collection": "Capas boas", "on": True})
    data = client.get("/api/images?mine=1").json()
    assert data["collections"] == [{"name": "Capas boas", "count": 2}]
    by_id = {item["id"]: item for item in data["items"]}
    assert by_id[scene_id]["favorite"] is True and by_id[scene_id]["collections"] == ["Capas boas"]
    assert by_id[shared_id]["favorite"] is False
    assert [i["id"] for i in client.get("/api/images?mine=1&favorite=1").json()["items"]] == [scene_id]
    assert {i["id"] for i in client.get("/api/images?mine=1&collection=Capas boas").json()["items"]} == {
        scene_id, shared_id}
    # A Ana não herda as minhas marcas, e ninguém marca imagem que não vê.
    ana = _user("ana")
    assert client.get("/api/gallery/collections", headers=ana).json()["collections"] == []
    assert client.put(f"/api/gallery/images/{world['other_img']['id']}/mark",
                      json={"on": True}).status_code == 404
    assert client.put(f"/api/gallery/images/{world['shared_upload']['id']}/mark",
                      json={"on": True}).status_code == 404

    renamed = client.patch("/api/gallery/collections", json={"name": "Capas boas", "new_name": "Capas"})
    assert renamed.json()["collections"] == [{"name": "Capas", "count": 2}]
    off = client.put(f"/api/gallery/images/{scene_id}/mark", json={"on": False}).json()
    assert off["favorite"] is False and off["collections"] == ["Capas"]
    assert client.delete("/api/gallery/collections/Capas").json()["collections"] == []
    assert client.get("/api/images?mine=1").json()["total"] == 4


def test_delete_removes_file_and_releases_the_card(client, tmp_path, monkeypatch):
    # db.delete_image só remove arquivo dentro da raiz do projeto.
    monkeypatch.setattr(db, "REPO_ROOT", tmp_path)
    world = _world(tmp_path)
    portrait = world["portrait"]
    with db.session() as conn:
        db.set_card_portrait(conn, world["ada"]["id"], portrait["id"], anchor_id=portrait["id"])
    client.put(f"/api/gallery/images/{portrait['id']}/mark", json={"on": True})
    # Participante não apaga a arte da mesa de outra pessoa; estranho recebe 404.
    assert client.delete(f"/api/images/{world['shared_img']['id']}").status_code == 403
    assert client.delete(f"/api/images/{world['other_img']['id']}").status_code == 404
    assert client.delete(f"/api/images/{portrait['id']}", headers=_user("beto")).status_code == 404

    assert client.delete(f"/api/images/{portrait['id']}").status_code == 204
    assert not Path(portrait["file_path"]).exists()
    with db.session() as conn:
        card = db.get_card(conn, world["mine"]["id"], world["ada"]["id"])
        assert not card["portrait_image_id"] and not card.get("portrait_anchor_id")
        assert conn.execute("SELECT COUNT(*) FROM image_favorites").fetchone()[0] == 0
    assert client.get("/api/images?mine=1").json()["total"] == 3
    # Quem enviou apaga o próprio arquivo, mesmo sem ser dono da mesa.
    assert client.delete(f"/api/images/{world['shared_upload']['id']}",
                         headers=_user("ana")).status_code == 204


def test_missing_portraits_batch_reports_progress(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    _stub_painter(monkeypatch, tmp_path)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Lote", owner="tester")
        db.insert_card(conn, adv["id"], type="character", title="Ada",
                       portrait_prompt="silver-haired captain, bust portrait")
        db.insert_card(conn, adv["id"], type="character", title="Bram",
                       portrait_prompt="old smith, bust portrait")
        db.insert_card(conn, adv["id"], type="location", title="Forja")
    base = f"/api/gallery/adventures/{adv['id']}/portraits"
    before = client.get(base).json()
    assert (before["characters"], before["missing"], before["active"]) == (2, 2, 0)
    queued = client.post(base)
    assert queued.status_code == 202, queued.text
    assert queued.json()["queued"] == 2 and queued.json()["active"] == 2
    jobs.process_pending(pipeline_transport())
    after = client.get(base).json()
    assert (after["with_portrait"], after["missing"], after["active"]) == (2, 0, 0)
    assert client.get(base, headers=_user("beto")).status_code == 404
    assert client.get("/api/images?mine=1&kind=portrait").json()["total"] == 2
