"""Arte de item, reuso de imagem da galeria, capas e mídia de mundo antes do jogo."""

from __future__ import annotations

import io
import json
from pathlib import Path

from PIL import Image

from app import auth, db, item_meta, jobs, media_jobs, world_map
from conftest import TEST_AUTH_SECRET
from test_scene import _stub_painter, pipeline_transport
from test_v2 import PNG_BYTES
from test_v3 import use_tmp_storage


def _user(name: str) -> dict:
    with db.session() as conn:
        conn.execute("INSERT OR IGNORE INTO users(username, password_hash, role, created_at)"
                     " VALUES(?,?,?,?)", (name, "x", "user", "now"))
    return {"Authorization": f"Bearer {auth.make_token(name, TEST_AUTH_SECRET, ttl_h=1)}"}


def _jpeg(size=(40, 30)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (120, 40, 200)).save(out, format="JPEG")
    return out.getvalue()


def _enable_images(on: bool = True) -> None:
    with db.session() as conn:
        db.set_setting(conn, "image.enabled", json.dumps(on))


def _inventory(client, rows: list[dict]) -> str:
    made = client.post("/api/adventures", json={"title": "Aventura", "plot_essentials": "Reino."}).json()
    adventure_id = made.get("id") or made["adventure"]["id"]
    path = f"/api/adventures/{adventure_id}/sim"
    assert client.put(path + "/pack", json={"pack": "d20"}).is_success
    assert client.put(path + "/actor", json={"inventory": rows}).is_success
    return adventure_id


def _gallery_image(tmp_path: Path, owner: str, title: str = "Outra", **fields) -> dict:
    with db.session() as conn:
        adv = db.insert_adventure(conn, title=title, owner=owner)
        path = tmp_path / f"{db.new_id()}.png"
        path.write_bytes(PNG_BYTES)
        return db.insert_image(conn, adventure_id=adv["id"], action_seq=-1, file_path=str(path),
                               kind=fields.pop("kind", "backdrop"), ref_id="r",
                               prompt=fields.pop("prompt", "a grey harbour"), width=8, height=8)


# ------------------------------------------------------------- arte de item
def test_item_image_generate_upload_and_pick(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    _stub_painter(monkeypatch, tmp_path)
    adventure_id = _inventory(client, [{"name": "Lâmina do Eclipse", "qty": 1}, {"name": "Pão", "qty": 2}])
    url = f"/api/adventures/{adventure_id}/sim/items/L%C3%A2mina%20do%20Eclipse/image"

    # Imagens desligadas: gerar recusa, sem deixar job.
    _enable_images(False)
    assert client.post(url, data={"mode": "generate"}).status_code == 503
    _enable_images()
    queued = client.post(url, data={"mode": "generate"})
    assert queued.status_code == 200, queued.text
    assert queued.json()["status"] == "pending"
    assert jobs.process_pending(pipeline_transport()) == 1
    items = client.get(f"/api/adventures/{adventure_id}/sim").json()["items"]
    generated = items[0]["image"]["id"]
    assert generated and items[1]["image"] is None

    # Upload: JPEG vira PNG, fica marcado como meu e passa a ser a arte do item.
    sent = client.post(url, data={"mode": "upload"}, files={"file": ("foto.jpg", _jpeg(), "image/jpeg")})
    assert sent.status_code == 200, sent.text
    uploaded = sent.json()["image"]["id"]
    assert uploaded != generated
    with db.session() as conn:
        row = conn.execute("SELECT * FROM images WHERE id=?", (uploaded,)).fetchone()
        assert row["uploaded_by"] == "tester" and row["kind"] == "item"
        assert Path(row["file_path"]).read_bytes().startswith(b"\x89PNG")
        # A arte gerada antes continua guardada.
        assert db.get_image(conn, generated) is not None
    assert client.get(f"/api/adventures/{adventure_id}/sim").json()["items"][0]["image"]["id"] == uploaded

    # Da galeria: cópia independente de uma imagem de outra aventura minha.
    mine = _gallery_image(tmp_path, "tester")
    picked = client.post(url, data={"mode": "image_id", "image_id": mine["id"]})
    assert picked.status_code == 200, picked.text
    copy_id = picked.json()["image"]["id"]
    with db.session() as conn:
        copy = db.get_image(conn, copy_id)
        assert copy["adventure_id"] == adventure_id and copy["file_path"] != mine["file_path"]

    # Imagem de outra pessoa, item fora do inventário e arquivo inválido.
    theirs = _gallery_image(tmp_path, "beto")
    assert client.post(url, data={"mode": "image_id", "image_id": theirs["id"]}).status_code == 404
    missing = f"/api/adventures/{adventure_id}/sim/items/Coroa/image"
    assert client.post(missing, data={"mode": "generate"}).status_code == 404
    bad = client.post(url, data={"mode": "upload"}, files={"file": ("x.png", b"not an image", "image/png")})
    assert bad.status_code == 422
    assert client.post(url, data={"mode": "zip"}).status_code == 400
    assert client.post(url, data={"mode": "generate"}, headers=_user("beto")).status_code == 404


# -------------------------------------------------- reuso: capa e card
def test_gallery_image_becomes_a_public_cover(client, tmp_path):
    use_tmp_storage(tmp_path)
    mine = _gallery_image(tmp_path, "tester")
    made = client.post("/api/media/covers", json={"image_id": mine["id"]})
    assert made.status_code == 201, made.text
    cover = made.json()["cover_image"]
    assert cover.startswith("/api/media/covers/")
    # <img> não manda Bearer: a capa abre sem cabeçalho; a original continua fechada.
    plain = client.get(cover, headers={"Authorization": ""})
    assert plain.status_code == 200 and plain.content.startswith(b"\x89PNG")
    assert client.get(f"/api/images/{mine['id']}", headers={"Authorization": ""}).status_code == 401
    assert client.get("/api/media/covers/" + "0" * 32, headers={"Authorization": ""}).status_code == 404
    theirs = _gallery_image(tmp_path, "beto")
    assert client.post("/api/media/covers", json={"image_id": theirs["id"]}).status_code == 404
    # A capa entra numa publicação como qualquer URL do próprio servidor.
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Mundo", owner="tester")
    published = client.post("/api/publications", json={
        "kind": "scenario", "source_id": scenario["id"], "cover_image": cover})
    assert published.status_code in (200, 201), published.text


def test_gallery_image_becomes_card_portrait_or_location_art(client, tmp_path):
    use_tmp_storage(tmp_path)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Destino", owner="tester")
        ada = db.insert_card(conn, adv["id"], type="character", title="Ada")
        porto = db.insert_card(conn, adv["id"], type="location", title="Porto")
    mine = _gallery_image(tmp_path, "tester")
    done = client.put(f"/api/adventures/{adv['id']}/cards/{ada['id']}/art", json={"image_id": mine["id"]})
    assert done.status_code == 200, done.text
    assert done.json()["kind"] == "portrait"
    with db.session() as conn:
        card = db.get_card(conn, adv["id"], ada["id"])
        assert card["portrait_image_id"] == done.json()["image"]["id"]
        assert card["portrait_anchor_id"] == card["portrait_image_id"]
    place = client.put(f"/api/adventures/{adv['id']}/cards/{porto['id']}/art", json={"image_id": mine["id"]})
    assert place.json()["kind"] == "location"
    with db.session() as conn:
        assert world_map.latest_location_image(conn, adv["id"], porto["id"])["id"] == place.json()["image"]["id"]
    theirs = _gallery_image(tmp_path, "beto")
    assert client.put(f"/api/adventures/{adv['id']}/cards/{ada['id']}/art",
                      json={"image_id": theirs["id"]}).status_code == 404


# ------------------------------------------------ mídia de mundo antes do jogo
def _scenario(client) -> dict:
    made = client.post("/api/scenarios", json={
        "title": "Costa Cinzenta", "opening_text": "A maré sobe no porto.",
        "image_style": "aquarela fria",
        "story_cards": [
            {"title": "Ada Vane", "type": "character", "entry": "Capitã do porto."},
            {"title": "Porto Cinzento", "type": "location", "entry": "Cais de pedra e neblina.",
             "triggers": ["porto"]},
            {"title": "Guilda", "type": "faction", "entry": "Mercadores."},
        ],
    })
    assert made.status_code == 201, made.text
    return made.json()


def test_world_card_art_is_queued_and_shown_while_editing(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    _stub_painter(monkeypatch, tmp_path)
    scenario = _scenario(client)
    base = f"/api/scenarios/{scenario['id']}/media"
    form = {"mode": "generate", "title": "Ada Vane", "card_type": "character", "entry": "Capitã do porto."}

    _enable_images(False)
    assert client.post(f"{base}/cards", data=form).status_code == 503
    _enable_images()
    first = client.post(f"{base}/cards", data=form)
    assert first.status_code == 200, first.text
    assert first.json()["status"] == "pending"
    assert "Ada Vane" in first.json()["job"]["payload"]["prompt"]
    assert "aquarela fria" in first.json()["job"]["payload"]["prompt"]
    client.post(f"{base}/cards", data={**form, "title": "Porto Cinzento", "card_type": "location",
                                       "entry": "Cais de pedra."})
    # Pedir de novo a mesma ficha troca o pedido pendente, não empilha.
    again = client.post(f"{base}/cards", data=form).json()["job"]
    queue = client.get(f"{base}/jobs").json()["jobs"]
    assert [(job["ref"], job["status"]) for job in queue[:2]] == [
        ("porto cinzento", "pending"), ("ada vane", "pending")]
    assert {job["status"] for job in queue} == {"pending", "canceled"}
    assert queue[1]["id"] == again["id"]

    # Ficha de facção não tem arte; outro usuário não mexe na mídia do meu mundo.
    assert client.post(f"{base}/cards", data={**form, "title": "Guilda", "card_type": "faction"}).status_code == 422
    assert client.post(f"{base}/cards", data=form, headers=_user("beto")).status_code == 403
    assert client.get(f"{base}/jobs", headers=_user("beto")).status_code == 403

    # O worker principal drena a fila de mídia quando não tem mais nada, um por ciclo.
    assert jobs.process_pending(pipeline_transport()) == 1
    assert jobs.process_pending(pipeline_transport()) == 1
    assert jobs.process_pending(pipeline_transport()) == 0
    done = [job for job in client.get(f"{base}/jobs").json()["jobs"] if job["status"] == "done"]
    assert len(done) == 2
    saved = {card["title"]: card.get("image_id") for card in
             client.get(f"/api/scenarios/{scenario['id']}").json()["story_cards"]}
    assert saved["Ada Vane"] and saved["Porto Cinzento"] and not saved["Guilda"]
    art = client.get(f"/api/media/images/{saved['Ada Vane']}")
    assert art.status_code == 200 and art.content.startswith(b"\x89PNG")
    with db.session() as conn:
        rows = {row["id"]: dict(row) for row in conn.execute("SELECT * FROM media_images")}
    assert rows[saved["Porto Cinzento"]]["kind"] == "location"
    assert (rows[saved["Porto Cinzento"]]["width"], rows[saved["Porto Cinzento"]]["height"]) == (1344, 768)

    # Salvar o editor com o image_id na ficha mantém o vínculo.
    cards = client.get(f"/api/scenarios/{scenario['id']}").json()["story_cards"]
    kept = client.patch(f"/api/scenarios/{scenario['id']}", json={"story_cards": cards}).json()
    assert {card["title"]: card.get("image_id") for card in kept["story_cards"]} == saved


def test_adventure_created_from_the_world_opens_with_the_art(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    _stub_painter(monkeypatch, tmp_path)
    scenario = _scenario(client)
    base = f"/api/scenarios/{scenario['id']}/media"
    # Upload para o retrato; imagem da galeria para o local.
    up = client.post(f"{base}/cards", data={"mode": "upload", "title": "Ada Vane", "card_type": "character"},
                     files={"file": ("ada.jpg", _jpeg(), "image/jpeg")})
    assert up.status_code == 200, up.text
    assert up.json()["status"] == "ready"
    mine = _gallery_image(tmp_path, "tester")
    picked = client.post(f"{base}/cards", data={"mode": "image_id", "title": "Porto Cinzento",
                                                "card_type": "location", "image_id": mine["id"]})
    assert picked.status_code == 200, picked.text
    theirs = _gallery_image(tmp_path, "beto")
    assert client.post(f"{base}/cards", data={"mode": "image_id", "title": "Porto Cinzento",
                                              "card_type": "location", "image_id": theirs["id"]}).status_code == 404

    made = client.post("/api/adventures", json={"scenario_id": scenario["id"]})
    assert made.status_code == 201, made.text
    adventure_id = made.json().get("id") or made.json()["adventure"]["id"]
    with db.session() as conn:
        cards = {card["title"]: card for card in db.list_cards(conn, adventure_id)}
        ada = cards["Ada Vane"]
        portrait = db.get_image(conn, ada["portrait_image_id"])
        assert portrait["adventure_id"] == adventure_id and portrait["kind"] == "portrait"
        assert ada["portrait_anchor_id"] == portrait["id"]
        assert Path(portrait["file_path"]).is_file()
        place = world_map.latest_location_image(conn, adventure_id, cards["Porto Cinzento"]["id"])
        assert place is not None
        # Ninguém repinta o retrato que já veio pronto do mundo.
        assert not [job for job in db.list_jobs(conn, adventure_id)
                    if job["type"] == "character_portrait" and job["ref_id"] == ada["id"]]
    # A cópia é independente: apagar a arte do mundo não derruba a da aventura.
    world_image = up.json()["image"]["id"]
    assert client.delete(f"/api/media/images/{world_image}", headers=_user("beto")).status_code == 403
    assert client.delete(f"/api/media/images/{world_image}").status_code == 204
    assert client.get(f"/api/images/{portrait['id']}").status_code == 200


def test_cancelled_world_art_job_publishes_nothing(client, tmp_path, monkeypatch):
    use_tmp_storage(tmp_path)
    _stub_painter(monkeypatch, tmp_path)
    _enable_images()
    scenario = _scenario(client)
    base = f"/api/scenarios/{scenario['id']}/media"
    job = client.post(f"{base}/cards", data={"mode": "generate", "title": "Ada Vane",
                                             "card_type": "character"}).json()["job"]
    assert client.delete(f"{base}/jobs/{job['id']}").json()["status"] == "canceled"
    assert media_jobs.process_pending(pipeline_transport()) == 0
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM media_images").fetchone()[0] == 0
    assert client.delete(f"{base}/jobs/nope").status_code == 404
