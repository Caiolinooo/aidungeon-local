"""Apagar uma faixa ou uma arte: o arquivo só sai do disco quando ninguém mais usa."""

from __future__ import annotations

import io
import json
import wave
from pathlib import Path

from PIL import Image

from app import db, media_refs, media_store, publications, scenario_store, soundtrack, trash
from test_v2 import PNG_BYTES
from test_v3 import use_tmp_storage


def _wav(seconds: float = 0.2, rate: int = 8000) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"\x00\x01" * int(rate * seconds))
    return out.getvalue()


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (16, 12), (30, 90, 160)).save(out, format="PNG")
    return out.getvalue()


def _scenario(client, title: str = "Costa Cinzenta", cards: list | None = None) -> dict:
    made = client.post("/api/scenarios", json={
        "title": title, "opening_text": "A maré sobe.",
        "story_cards": cards if cards is not None else [
            {"title": "Ada Vane", "type": "character", "entry": "Capitã."}]})
    assert made.status_code == 201, made.text
    return made.json()


def _track(client, scenario_id: str, name: str = "Maré") -> tuple[dict, Path]:
    sent = client.post(f"/api/scenarios/{scenario_id}/soundtrack/tracks", data={"name": name, "use": ""},
                       files={"file": ("faixa.wav", _wav(), "audio/wav")})
    assert sent.status_code == 201, sent.text
    with db.session() as conn:
        path = soundtrack.track_path(soundtrack.get_track(conn, sent.json()["id"]))
    return sent.json(), path


def _card_art(client, scenario_id: str, title: str = "Ada Vane") -> tuple[str, Path]:
    sent = client.post(f"/api/scenarios/{scenario_id}/media/cards",
                       data={"mode": "upload", "title": title, "card_type": "character"},
                       files={"file": ("ada.png", _png(), "image/png")})
    assert sent.status_code == 200, sent.text
    image_id = sent.json()["image"]["id"]
    with db.session() as conn:
        path = media_store.media_image_path(media_store.get_media_image(conn, image_id))
    return image_id, path


def _track_row(track_id: str):
    with db.session() as conn:
        return conn.execute("SELECT * FROM soundtrack_tracks WHERE id=?", (track_id,)).fetchone()


def _media_row(image_id: str):
    with db.session() as conn:
        return conn.execute("SELECT * FROM media_images WHERE id=?", (image_id,)).fetchone()


# ------------------------------------------------------------------ faixas
def test_orphan_track_file_leaves_the_disk(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    track, path = _track(client, scenario["id"])
    assert path.is_file()
    assert client.delete(f"/api/soundtrack/tracks/{track['id']}").status_code == 204
    assert not path.exists() and _track_row(track["id"]) is None


def test_track_file_shared_by_another_row_stays_until_the_last_row_goes(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario, copy = _scenario(client), _scenario(client, "Costa Cinzenta (cópia)")
    track, path = _track(client, scenario["id"])
    # A cópia do cenário reaproveita o arquivo: outra linha, mesmo caminho.
    with db.session() as conn:
        row = dict(conn.execute("SELECT * FROM soundtrack_tracks WHERE id=?", (track["id"],)).fetchone())
        twin = db.new_id()
        conn.execute(
            "INSERT INTO soundtrack_tracks(id, scenario_id, adventure_id, owner, name, use, file_path,"
            " mime, duration, size, source, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (twin, copy["id"], None, row["owner"], row["name"], "", row["file_path"], row["mime"],
             row["duration"], row["size"], "copy", row["created_at"]))
    assert client.delete(f"/api/soundtrack/tracks/{track['id']}").status_code == 204
    assert _track_row(track["id"]) is None
    assert path.is_file()
    heard = client.get(f"/api/soundtrack/tracks/{twin}/file")
    assert heard.status_code == 200 and heard.content[:4] == b"RIFF"
    # A última linha leva o arquivo.
    assert client.delete(f"/api/soundtrack/tracks/{twin}").status_code == 204
    assert not path.exists()


def test_track_cited_by_a_publication_is_kept_until_the_publication_goes(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    track, path = _track(client, scenario["id"])
    other, other_path = _track(client, scenario["id"], "Vento")
    world = {"rules": "d20", "music": {"default": track["id"]}}
    assert client.put(f"/api/scenarios/{scenario['id']}/world", json={"config": world}).status_code == 200
    with db.session() as conn:
        published = publications.publish(conn, actor="tester", kind="scenario", source_id=scenario["id"])
    # O autor tira a faixa do mundo: a publicação ainda a cita pelo id.
    assert client.delete(f"/api/soundtrack/tracks/{track['id']}").status_code == 204
    assert path.is_file()
    row = _track_row(track["id"])
    assert row is not None and row["scenario_id"] is None and row["adventure_id"] is None
    listed = client.get(f"/api/scenarios/{scenario['id']}/soundtrack").json()["tracks"]
    assert [item["id"] for item in listed] == [other["id"]]
    # Sem a publicação (e com o mundo já sem a citação), a próxima remoção recolhe a faixa solta.
    assert client.put(f"/api/scenarios/{scenario['id']}/world",
                      json={"config": {"rules": "d20"}}).status_code == 200
    with db.session() as conn:
        conn.execute("DROP TRIGGER IF EXISTS publication_versions_no_delete")
        for trigger in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='publication_versions'"):
            conn.execute(f"DROP TRIGGER {trigger['name']}")
        conn.execute("DELETE FROM publication_versions WHERE publication_id=?", (published["id"],))
        conn.execute("DELETE FROM publications WHERE id=?", (published["id"],))
        conn.execute("DELETE FROM scenario_revisions")
    assert client.delete(f"/api/soundtrack/tracks/{other['id']}").status_code == 204
    assert not other_path.exists()
    assert not path.exists() and _track_row(track["id"]) is None


def test_track_cited_by_another_scenario_or_a_package_snapshot_is_kept(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario, neighbour = _scenario(client), _scenario(client, "Vizinho")
    by_world, world_path = _track(client, scenario["id"], "Do vizinho")
    by_package, package_path = _track(client, scenario["id"], "Do pacote")
    own, own_path = _track(client, scenario["id"], "Só minha")
    # Outro cenário cita a faixa no JSON de mundo; o próprio cenário cita a "Só minha".
    assert client.put(f"/api/scenarios/{neighbour['id']}/world", json={
        "config": {"rules": "d20", "music": {"default": by_world["id"]}}}).status_code == 200
    assert client.put(f"/api/scenarios/{scenario['id']}/world", json={
        "config": {"rules": "d20", "music": {"default": own["id"]}}}).status_code == 200
    # Retrato de pacote numa tabela que outra frente registra.
    with db.session() as conn:
        conn.execute("CREATE TABLE test_packages(id TEXT PRIMARY KEY, snapshot TEXT NOT NULL)")
        conn.execute("INSERT INTO test_packages VALUES('p1', ?)",
                     (json.dumps({"tracks": [{"id": by_package["id"]}]}),))
    media_refs.register_document("test_packages", "snapshot")
    try:
        for track in (by_world, by_package, own):
            assert client.delete(f"/api/soundtrack/tracks/{track['id']}").status_code == 204
        assert world_path.is_file() and _track_row(by_world["id"])["scenario_id"] is None
        assert package_path.is_file() and _track_row(by_package["id"])["scenario_id"] is None
        # O que só o próprio cenário citava (mundo e revisões dele) sai de vez.
        assert not own_path.exists() and _track_row(own["id"]) is None
    finally:
        media_refs.DOCUMENTS.remove(("test_packages", "snapshot", None))


# ------------------------------------------------------------ arte de mundo
def test_orphan_card_art_leaves_the_disk_and_the_card(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    image_id, path = _card_art(client, scenario["id"])
    saved = client.get(f"/api/scenarios/{scenario['id']}").json()
    assert saved["story_cards"][0]["image_id"] == image_id
    assert client.delete(f"/api/media/images/{image_id}").status_code == 204
    assert not path.exists() and _media_row(image_id) is None
    after = client.get(f"/api/scenarios/{scenario['id']}").json()
    assert "image_id" not in after["story_cards"][0]


def test_card_art_used_by_another_scenario_survives_and_still_opens_adventures(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    image_id, path = _card_art(client, scenario["id"])
    # Cópia do cenário: a ficha da cópia aponta para a mesma arte.
    copy = _scenario(client, "Cópia", cards=[
        {"title": "Ada Vane", "type": "character", "entry": "Capitã.", "image_id": image_id}])
    assert client.delete(f"/api/media/images/{image_id}").status_code == 204
    assert path.is_file()
    row = _media_row(image_id)
    assert row is not None and row["scenario_id"] is None and row["scope"] == "scenario"
    # O cenário de quem apagou perde a arte; o outro continua com ela.
    assert "image_id" not in client.get(f"/api/scenarios/{scenario['id']}").json()["story_cards"][0]
    assert client.get(f"/api/media/images/{image_id}").status_code == 200
    made = client.post("/api/adventures", json={"scenario_id": copy["id"]})
    assert made.status_code == 201, made.text
    adventure_id = made.json().get("id") or made.json()["adventure"]["id"]
    with db.session() as conn:
        ada = next(card for card in db.list_cards(conn, adventure_id) if card["title"] == "Ada Vane")
    assert ada["portrait_image_id"]
    # Apagar o cenário original de vez também não leva o arquivo que a cópia usa.
    with db.session() as conn:
        scenario_store.purge(conn, scenario["id"])
    assert path.is_file() and _media_row(image_id) is not None
    # Quando a cópia larga a arte, a próxima remoção recolhe a linha solta.
    with db.session() as conn:
        conn.execute("UPDATE scenarios SET story_cards='[]' WHERE id=?", (copy["id"],))
        conn.execute("DELETE FROM scenario_revisions")
        assert media_refs.sweep_detached(conn) == 1
    assert not path.exists() and _media_row(image_id) is None


def test_two_rows_on_one_image_file_keep_it_until_the_last(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario, copy = _scenario(client), _scenario(client, "Cópia")
    image_id, path = _card_art(client, scenario["id"])
    with db.session() as conn:
        row = dict(conn.execute("SELECT * FROM media_images WHERE id=?", (image_id,)).fetchone())
        twin = db.new_id()
        conn.execute(
            "INSERT INTO media_images(id, owner, scope, scenario_id, kind, title, prompt, file_path,"
            " provider, width, height, media_type, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (twin, row["owner"], "scenario", copy["id"], row["kind"], row["title"], "", row["file_path"],
             "copy", row["width"], row["height"], row["media_type"], row["created_at"]))
    assert client.delete(f"/api/media/images/{image_id}").status_code == 204
    assert _media_row(image_id) is None and path.is_file()
    assert client.get(f"/api/media/images/{twin}").status_code == 200
    assert client.delete(f"/api/media/images/{twin}").status_code == 204
    assert not path.exists()


def test_cover_of_a_publication_is_not_removed(client, tmp_path):
    use_tmp_storage(tmp_path)
    with db.session() as conn:
        adventure = db.insert_adventure(conn, title="Galeria", owner="tester")
        source = tmp_path / "fonte.png"
        source.write_bytes(PNG_BYTES)
        picture = db.insert_image(conn, adventure_id=adventure["id"], action_seq=-1,
                                  file_path=str(source), kind="backdrop", ref_id="r", width=8, height=8)
    used = client.post("/api/media/covers", json={"image_id": picture["id"]}).json()["cover_image"]
    spare = client.post("/api/media/covers", json={"image_id": picture["id"]}).json()["cover_image"]
    scenario = _scenario(client)
    published = client.post("/api/publications", json={
        "kind": "scenario", "source_id": scenario["id"], "cover_image": used})
    assert published.status_code in (200, 201), published.text
    used_id, spare_id = used.rsplit("/", 1)[1], spare.rsplit("/", 1)[1]
    with db.session() as conn:
        used_path = media_store.media_image_path(media_store.get_media_image(conn, used_id))
        spare_path = media_store.media_image_path(media_store.get_media_image(conn, spare_id))
    assert client.delete(f"/api/media/images/{used_id}").status_code == 204
    assert client.delete(f"/api/media/images/{spare_id}").status_code == 204
    # A capa em uso continua abrindo; a que ninguém usa saiu do disco.
    assert used_path.is_file() and client.get(used, headers={"Authorization": ""}).status_code == 200
    assert not spare_path.exists() and _media_row(spare_id) is None


# --------------------------------------------------------------- galeria
def test_gallery_image_shared_or_cited_is_not_lost(client, tmp_path, monkeypatch):
    monkeypatch.setattr(db, "REPO_ROOT", tmp_path)
    with db.session() as conn:
        adventure = db.insert_adventure(conn, title="Minha campanha", owner="tester")

        def image(name: str) -> dict:
            path = tmp_path / f"{name}.png"
            path.write_bytes(PNG_BYTES)
            return db.insert_image(conn, adventure_id=adventure["id"], action_seq=-1,
                                   file_path=str(path), kind="backdrop", ref_id="r")

        shared, cited, lone = image("shared"), image("cited"), image("lone")
        scenario = db.insert_scenario(conn, title="Mundo", owner="tester")
        # Uma arte de mundo guarda o mesmo arquivo da primeira imagem.
        conn.execute(
            "INSERT INTO media_images(id, owner, scope, scenario_id, kind, file_path, created_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (db.new_id(), "tester", "scenario", scenario["id"], "portrait", shared["file_path"], "now"))
    published = client.post("/api/publications", json={
        "kind": "scenario", "source_id": scenario["id"], "cover_image": f"/api/images/{cited['id']}"})
    assert published.status_code in (200, 201), published.text

    assert client.delete(f"/api/images/{shared['id']}").status_code == 204
    assert Path(shared["file_path"]).is_file()
    refused = client.delete(f"/api/images/{cited['id']}")
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "image_in_use"
    assert Path(cited["file_path"]).is_file()
    assert client.delete(f"/api/images/{lone['id']}").status_code == 204
    assert not Path(lone["file_path"]).exists()


# ------------------------------------------------------ apagar de vez
def test_purging_a_scenario_or_a_campaign_removes_the_files_nobody_else_uses(client, tmp_path):
    use_tmp_storage(tmp_path)
    scenario = _scenario(client)
    track, track_path = _track(client, scenario["id"])
    image_id, image_path = _card_art(client, scenario["id"])
    made = client.post("/api/adventures", json={"scenario_id": scenario["id"]})
    adventure_id = made.json().get("id") or made.json()["adventure"]["id"]
    own = client.post(f"/api/adventures/{adventure_id}/soundtrack/tracks", data={"name": "Briga", "use": ""},
                      files={"file": ("briga.wav", _wav(), "audio/wav")}).json()
    with db.session() as conn:
        own_path = soundtrack.track_path(soundtrack.get_track(conn, own["id"]))
        trash.purge(conn, adventure_id)
    assert not own_path.exists() and _track_row(own["id"]) is None
    assert track_path.is_file() and image_path.is_file()
    with db.session() as conn:
        scenario_store.purge(conn, scenario["id"])
    assert not track_path.exists() and not image_path.exists()
    assert _track_row(track["id"]) is None and _media_row(image_id) is None
