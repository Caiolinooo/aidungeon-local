"""Rostos ilustrados prontos para os NPCs dos mundos originais."""

from __future__ import annotations

import json

import pytest
from PIL import Image

from app import db, jobs, likeness, starter_portraits as sp, starter_worlds


@pytest.fixture()
def storage(client, tmp_path):
    with db.session() as conn:
        db.set_setting(conn, "image.storage_dir", json.dumps(str(tmp_path / "imgs")))
    return tmp_path / "imgs"


def _play(client, world: str) -> str:
    with db.session() as conn:
        rows = starter_worlds.seed(conn, "autora")
    target = next(row for row in rows if row["title"] == world)
    adv = client.post("/api/adventures", json={"publication_id": target["publication_id"]}).json()
    return adv.get("id") or adv["adventure"]["id"]


def _npcs(adventure_id: str) -> dict[str, dict]:
    with db.session() as conn:
        return {c["title"]: c for c in db.list_cards(conn, adventure_id) if c["type"] == "character"}


def test_every_main_npc_has_a_bundled_face():
    originals = {(w["scenario"]["title"], c["title"])
                 for w in starter_worlds.load_all()
                 for c in w["scenario"]["story_cards"] if c["type"] == "character"}
    assert set(sp.PORTRAITS) == originals
    for world, title in sp.PORTRAITS:
        with Image.open(sp.file_for(world, title)) as im:
            assert im.format == "WEBP" and im.size[1] > im.size[0] >= 512


def test_new_adventure_shows_faces_without_gpu(client, storage):
    adventure_id = _play(client, "Cinzas de Varra")
    npcs = _npcs(adventure_id)
    assert set(npcs) == {"Capitã Morwen", "Irmã Odete", "Tibério Fole"}
    with db.session() as conn:
        for card in npcs.values():
            image = db.get_image(conn, card["portrait_image_id"])
            assert image["provider"] == "starter" and image["kind"] == "portrait"
            assert image["adventure_id"] == adventure_id and card["portrait_anchor_id"] == image["id"]
            assert likeness.read_stored_image_bytes(image)[:8] == b"\x89PNG\r\n\x1a\n"
            assert not db.find_active_job(conn, "character_portrait", card["id"])
    # O que o elenco e o replay leem: card.portrait embutido e o arquivo servido.
    cards = client.get(f"/api/adventures/{adventure_id}/cards").json()
    morwen = next(c for c in cards if c["title"] == "Capitã Morwen")
    assert morwen["portrait"]["id"] == npcs["Capitã Morwen"]["portrait_image_id"]
    served = client.get(f"/api/images/{morwen['portrait']['id']}")
    assert served.status_code == 200 and served.headers["content-type"] == "image/png"


def test_edited_customized_and_homonym_cards_keep_their_state(client, storage):
    adventure_id = _play(client, "Estação Hélio-9")
    with db.session() as conn:
        cards = _npcs(adventure_id)
        # Volta ao estado "sem rosto" para simular aventuras antigas.
        for card in cards.values():
            conn.execute("UPDATE story_cards SET portrait_image_id=NULL, portrait_anchor_id=NULL"
                         " WHERE id=?", (card["id"],))
        db.update_card(conn, adventure_id, cards["Cabo Dinis"]["id"],
                       {"entry": "Meu Dinis: ex-militar aposentado."})
        mine = db.insert_image(conn, adventure_id=adventure_id, action_seq=-1,
                               file_path="x.png", kind="portrait", ref_id=cards["MÃE"]["id"])
        db.set_card_portrait(conn, cards["MÃE"]["id"], mine["id"], anchor_id=mine["id"])
        # Homônimo, mesmo texto, em mundo autoral: não é o NPC original.
        original = next(c for w in starter_worlds.load_all() for c in w["scenario"]["story_cards"]
                        if c["title"] == "Dra. Yuna Ferraz")
        other = db.insert_adventure(conn, owner="tester", title="Estação Hélio-9")
        twin = db.insert_card(conn, other["id"], title=original["title"], type="character",
                              entry=original["entry"])
        assert not sp.attach_card(conn, other["id"], twin)
        assert not db.get_card(conn, other["id"], twin["id"])["portrait_image_id"]

        assert sp.backfill(conn) == 1  # só a Dra. Yuna da aventura do mundo original
    after = _npcs(adventure_id)
    assert after["Dra. Yuna Ferraz"]["portrait_image_id"]
    assert not after["Cabo Dinis"]["portrait_image_id"]
    assert after["MÃE"]["portrait_image_id"] == mine["id"]


def test_portrait_queue_gives_the_face_to_old_adventures(client, storage):
    adventure_id = _play(client, "O Sertão das Sete Luas")
    with db.session() as conn:
        card = _npcs(adventure_id)["Maria Faca"]
        conn.execute("UPDATE story_cards SET portrait_image_id=NULL, portrait_anchor_id=NULL"
                     " WHERE id=?", (card["id"],))
        assert jobs.enqueue_portrait(conn, adventure_id, card["id"]) is None
        face = db.get_card(conn, adventure_id, card["id"])["portrait_image_id"]
        assert db.get_image(conn, face)["provider"] == "starter"
        # Regenerar (personalizar) continua indo para a GPU, com o rosto como âncora.
        job = jobs.enqueue_portrait(conn, adventure_id, card["id"], replace=True)
    assert job and job["payload"]["init_image_id"] == face
