"""Retrato próprio: enviar a imagem, comparar com os anteriores e voltar atrás."""

from __future__ import annotations

import io
import json

from PIL import Image

from app import auth, db, npc_assets, portrait_history, portrait_sync, users
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER, make_adventure


def _image(fmt="PNG", color=(30, 90, 160), size=(128, 160)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format=fmt)
    return buffer.getvalue()


def _setup(client, tmp_path) -> tuple[dict, dict]:
    with db.session() as conn:
        db.set_setting(conn, "image.storage_dir", json.dumps(str(tmp_path / "imgs")))
    adv = make_adventure(owner=TEST_AUTH_USER)
    card = client.put(f"/api/adventures/{adv['id']}/character", json={"title": "Iara"}).json()["card"]
    return adv, card


def _upload(client, adv, card, content, name="foto.png", **kw):
    return client.put(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait",
                      files={"file": (name, content, "application/octet-stream")}, **kw)


def test_uploaded_png_becomes_the_portrait_as_sent(client, tmp_path):
    adv, card = _setup(client, tmp_path)
    content = _image()
    res = _upload(client, adv, card, content)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["current"]["own"] is True and body["history"] == []
    assert body["card"]["portrait"]["id"] == body["current"]["id"]
    # Os bytes servidos são os enviados: nada de geração no meio.
    assert client.get(body["current"]["url"]).content == content
    with db.session() as conn:
        image = db.get_image(conn, body["current"]["id"])
        assert image["kind"] == "portrait" and image["ref_id"] == card["id"]
        assert image["provider"] == "upload" and (image["width"], image["height"]) == (128, 160)
        assert db.list_jobs(conn, adv["id"]) == []


def test_jpeg_and_webp_are_accepted_and_stored_as_png(client, tmp_path):
    adv, card = _setup(client, tmp_path)
    for fmt in ("JPEG", "WEBP"):
        res = _upload(client, adv, card, _image(fmt), name=f"foto.{fmt.lower()}")
        assert res.status_code == 200, res.text
        served = client.get(res.json()["current"]["url"]).content
        assert served.startswith(b"\x89PNG\r\n\x1a\n")
        with Image.open(io.BytesIO(served)) as picture:
            assert picture.size == (128, 160)


def test_upload_rejects_wrong_type_and_size(client, tmp_path, monkeypatch):
    adv, card = _setup(client, tmp_path)
    for bad in (b"", b"not an image at all", b"GIF89a" + b"\x00" * 64, _image(size=(32, 32))):
        res = _upload(client, adv, card, bad)
        assert res.status_code == 422 and res.json()["error"]["code"] == "invalid_portrait", res.text
    monkeypatch.setattr(portrait_history, "MAX_BYTES", 200)
    big = _upload(client, adv, card, _image(size=(512, 512), color=(1, 2, 3)) + b"\x00" * 400)
    assert big.status_code == 413 and big.json()["error"]["code"] == "portrait_too_large"
    with db.session() as conn:
        assert db.get_card(conn, adv["id"], card["id"])["portrait_image_id"] in (None, "")
        assert conn.execute("SELECT COUNT(*) AS c FROM images").fetchone()["c"] == 0


def test_history_keeps_the_last_five_and_reverts(client, tmp_path):
    adv, card = _setup(client, tmp_path)
    ids = []
    for shade in range(7):
        res = _upload(client, adv, card, _image(color=(shade * 30, 10, 10)))
        ids.append(res.json()["current"]["id"])
    view = client.get(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait/history").json()
    assert view["current"]["id"] == ids[6]
    # Os cinco anteriores, do mais recente para o mais antigo.
    assert [row["id"] for row in view["history"]] == [ids[5], ids[4], ids[3], ids[2], ids[1]]
    with db.session() as conn:
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], card["id"])["sheet"])
    assert sheet["portrait_history"] == [ids[5], ids[4], ids[3], ids[2], ids[1]]

    back = client.post(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait/revert")
    assert back.status_code == 200, back.text
    assert back.json()["current"]["id"] == ids[5]
    # O que estava atual passa a ser o "anterior": dá para ir e voltar.
    assert [row["id"] for row in back.json()["history"]][:2] == [ids[6], ids[4]]
    chosen = client.post(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait/revert",
                         json={"image_id": ids[3]})
    assert chosen.json()["current"]["id"] == ids[3]
    stranger = client.post(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait/revert",
                           json={"image_id": "nao-esta-no-historico"})
    assert stranger.status_code == 409 and stranger.json()["error"]["code"] == "no_previous_portrait"


def test_revert_without_history_is_refused(client, tmp_path):
    adv, card = _setup(client, tmp_path)
    res = client.post(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait/revert")
    assert res.status_code == 409 and res.json()["error"]["code"] == "no_previous_portrait"


def test_saving_the_sheet_keeps_the_portrait_history(client, tmp_path):
    adv, card = _setup(client, tmp_path)
    first = _upload(client, adv, card, _image()).json()["current"]["id"]
    _upload(client, adv, card, _image(color=(9, 9, 9)))
    saved = client.put(f"/api/adventures/{adv['id']}/character",
                       json={"title": "Iara", "sheet": {"appearance": "Cabelo trançado"}})
    assert saved.status_code == 200
    assert json.loads(saved.json()["card"]["sheet"])["portrait_history"] == [first]


def test_regenerated_portrait_also_enters_the_history(client, tmp_path):
    """A geração troca o retrato por db.set_card_portrait: o anterior fica guardado."""
    adv, card = _setup(client, tmp_path)
    own = _upload(client, adv, card, _image()).json()["current"]["id"]
    with db.session() as conn:
        generated = db.insert_image(conn, adventure_id=adv["id"], action_seq=-1,
                                    file_path=str(tmp_path / "gerado.png"), kind="portrait",
                                    ref_id=card["id"], provider="comfyui")
        db.set_card_portrait(conn, card["id"], generated["id"], anchor_id=generated["id"])
    view = client.get(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait/history").json()
    assert view["current"]["id"] == generated["id"] and view["current"]["own"] is False
    assert [row["id"] for row in view["history"]] == [own]
    back = client.post(f"/api/adventures/{adv['id']}/cards/{card['id']}/portrait/revert").json()
    assert back["current"]["id"] == own and [row["id"] for row in back["history"]] == [generated["id"]]


def test_own_portrait_is_not_replaced_by_automatic_variants(client, tmp_path):
    adv, card = _setup(client, tmp_path)
    own = _upload(client, adv, card, _image()).json()["current"]["id"]
    with db.session() as conn:
        current = db.get_card(conn, adv["id"], card["id"])
        sheet = npc_assets.parse_sheet(current["sheet"])
        sheet["current_outfit"] = "capa vermelha"
        db.update_card(conn, adv["id"], card["id"], {"sheet": json.dumps(sheet)})
        synced = portrait_sync.sync_card(conn, adv["id"], card["id"])
        assert synced["portrait_image_id"] == own
        assert db.list_jobs(conn, adv["id"]) == []


def test_upload_cancels_a_queued_portrait_job(client, tmp_path):
    adv, card = _setup(client, tmp_path)
    with db.session() as conn:
        job = db.insert_job(conn, adventure_id=adv["id"], type="character_portrait", ref_id=card["id"])
    assert _upload(client, adv, card, _image()).status_code == 200
    with db.session() as conn:
        assert db.get_job(conn, job["id"])["status"] == "canceled"


def test_only_the_player_or_the_host_changes_a_portrait(client, tmp_path):
    with db.session() as conn:
        db.set_setting(conn, "image.storage_dir", json.dumps(str(tmp_path / "imgs")))
        users.create_user(conn, "Ana", "senha-da-ana-123")
    ana = {"Authorization": f"Bearer {auth.make_token('Ana', TEST_AUTH_SECRET, ttl_h=1)}"}
    adv = make_adventure(owner="Ana")
    with db.session() as conn:
        db.share_adventure(conn, adv["id"], TEST_AUTH_USER)
        npc = db.insert_card(conn, adv["id"], title="Guarda", type="character")
    hers = client.put(f"/api/adventures/{adv['id']}/character", json={"title": "Dona"}, headers=ana).json()["card"]
    mine = client.put(f"/api/adventures/{adv['id']}/character", json={"title": "Iara"}).json()["card"]
    # O convidado troca o próprio retrato, mas não o da anfitriã nem o de um NPC.
    assert _upload(client, adv, mine, _image()).status_code == 200
    assert _upload(client, adv, hers, _image()).status_code == 403
    assert _upload(client, adv, npc, _image()).status_code == 403
    assert client.post(f"/api/adventures/{adv['id']}/cards/{hers['id']}/portrait/revert").status_code == 403
    # A anfitriã troca qualquer um; quem não está na mesa recebe 404.
    assert _upload(client, adv, npc, _image(), headers=ana).status_code == 200
    assert _upload(client, adv, mine, _image(), headers=ana).status_code == 200
    with db.session() as conn:
        users.create_user(conn, "Beto", "senha-do-beto-123")
    beto = {"Authorization": f"Bearer {auth.make_token('Beto', TEST_AUTH_SECRET, ttl_h=1)}"}
    assert _upload(client, adv, mine, _image(), headers=beto).status_code == 404
    assert client.get(f"/api/adventures/{adv['id']}/cards/{mine['id']}/portrait/history",
                      headers=beto).status_code == 404
