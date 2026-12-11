"""Trecho compartilhado por link: só os turnos escolhidos, nada além."""

from __future__ import annotations

import json

import pytest

from app import auth as auth_core
from app import db, users

from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER


@pytest.fixture
def story(client, tmp_path):
    """Aventura com sete turnos, fichas, memória, chat da mesa e imagens."""
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass-1")
        adv = db.insert_adventure(conn, title="Farol", owner=TEST_AUTH_USER,
                                  story_summary="RESUMO-SECRETO",
                                  plot_essentials="ENREDO-SECRETO")
        aid = adv["id"]
        db.insert_action(conn, aid, 0, "start", "A noite cai sobre o farol.")
        db.insert_action(conn, aid, 1, "do", "> You sobe a escada")
        db.insert_action(conn, aid, 2, "continue", "A escada range. Lá em cima, uma luz.")
        db.insert_action(conn, aid, 3, "say", '> You say "Quem está aí?"')
        db.insert_action(conn, aid, 4, "continue", "Ninguém responde.")
        db.insert_action(conn, aid, 5, "do", "> You abre o baú TURNO-POSTERIOR")
        db.insert_action(conn, aid, 6, "continue", "FINAL-SECRETO do baú.")
        conn.execute("UPDATE actions SET actor=? WHERE adventure_id=? AND seq IN (1,3,5)",
                     (TEST_AUTH_USER, aid))
        db.insert_card(conn, aid, title="Ilda", type="character", entry="a faroleira",
                       player_username=TEST_AUTH_USER)
        db.insert_card(conn, aid, title="Fantasma", type="character", entry="FICHA-SECRETA")
        conn.execute("INSERT INTO memories(adventure_id, text, seq_start, seq_end, created_at)"
                     " VALUES(?,?,?,?,?)", (aid, "MEMORIA-SECRETA", 0, 4, db.utcnow()))
        conn.execute("INSERT INTO coop_chat(adventure_id, username, client_id, text, created_at)"
                     " VALUES(?,?,?,?,?)", (aid, "Mira", "c1", "CHAT-PRIVADO", db.utcnow()))
        files = {}
        for name, seq, kind in (("cena", 2, "scene"), ("fundo", 2, "backdrop"),
                                ("retrato", 2, "portrait"), ("depois", 6, "scene")):
            path = tmp_path / f"{name}.png"
            path.write_bytes(b"\x89PNG" + name.encode())
            files[name] = db.insert_image(conn, adventure_id=aid, action_seq=seq,
                                          file_path=str(path), kind=kind)["id"]
    return {"id": aid, "images": files}


def _as(client, name: str | None):
    if name is None:
        client.headers.pop("Authorization", None)
    else:
        token = auth_core.make_token(name, TEST_AUTH_SECRET, ttl_h=1)
        client.headers["Authorization"] = f"Bearer {token}"
    return client


def test_preview_then_share_shows_only_the_excerpt(client, story):
    aid = story["id"]
    preview = client.post(f"/api/adventures/{aid}/scene-shares/preview",
                          json={"from_seq": 1, "to_seq": 4})
    assert preview.status_code == 200, preview.text
    assert [beat["seq"] for beat in preview.json()["beats"]] == [1, 2, 3, 4]
    # Prévia não cria link.
    assert client.get(f"/api/adventures/{aid}/scene-shares").json()["shares"] == []

    created = client.post(f"/api/adventures/{aid}/scene-shares",
                          json={"from_seq": 1, "to_seq": 4, "title": "  A  escada "})
    assert created.status_code == 201, created.text
    share = created.json()
    assert share["title"] == "A escada" and share["public"] is False
    assert share["path"] == f"/c/{share['token']}"
    assert len(share["token"]) >= 20

    _as(client, "Mira")  # outra conta do servidor abre o link
    res = client.get(f"/api/shared-scenes/{share['token']}")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["title"] == "A escada"
    assert body["shared_by"] == TEST_AUTH_USER
    assert body["beats"] == [
        {"seq": 1, "kind": "player", "type": "do", "speaker": "Ilda",
         "text": "sobe a escada", "image_id": None},
        {"seq": 2, "kind": "narration", "type": "continue", "speaker": "Narrador",
         "text": "A escada range. Lá em cima, uma luz.", "image_id": story["images"]["cena"]},
        {"seq": 3, "kind": "player", "type": "say", "speaker": "Ilda",
         "text": "Quem está aí?", "image_id": None},
        {"seq": 4, "kind": "narration", "type": "continue", "speaker": "Narrador",
         "text": "Ninguém responde.", "image_id": None},
    ]
    raw = json.dumps(body, ensure_ascii=False)
    for secret in ("SECRET", "SECRETO", "SECRETA", "TURNO-POSTERIOR", "CHAT-PRIVADO",
                   "A noite cai", "Fantasma", aid):
        assert secret not in raw, secret

    # A aventura em si continua fechada para quem só tem o link.
    assert client.get(f"/api/adventures/{aid}").status_code == 404
    assert client.get(f"/api/adventures/{aid}/scene-shares").status_code == 404


def test_images_only_from_the_excerpt_turns(client, story):
    aid = story["id"]
    token = client.post(f"/api/adventures/{aid}/scene-shares",
                        json={"from_seq": 1, "to_seq": 4}).json()["token"]
    _as(client, "Mira")
    ok = client.get(f"/api/shared-scenes/{token}/images/{story['images']['cena']}")
    assert ok.status_code == 200
    assert ok.content == b"\x89PNGcena"
    assert client.get(
        f"/api/shared-scenes/{token}/images/{story['images']['fundo']}").status_code == 200
    # Retrato do mesmo turno e a cena de um turno posterior não saem.
    for name in ("retrato", "depois"):
        assert client.get(
            f"/api/shared-scenes/{token}/images/{story['images'][name]}").status_code == 404
    assert client.get(f"/api/images/{story['images']['cena']}").status_code == 404


def test_link_needs_login_unless_marked_public(client, story):
    aid = story["id"]
    share = client.post(f"/api/adventures/{aid}/scene-shares",
                        json={"from_seq": 2, "to_seq": 2}).json()
    token = share["token"]
    _as(client, None)
    assert client.get(f"/api/shared-scenes/{token}").status_code == 401
    assert client.get(
        f"/api/shared-scenes/{token}/images/{story['images']['cena']}").status_code == 401

    _as(client, TEST_AUTH_USER)
    opened = client.patch(f"/api/adventures/{aid}/scene-shares/{token}", json={"public": True})
    assert opened.status_code == 200 and opened.json()["public"] is True
    _as(client, None)
    anonymous = client.get(f"/api/shared-scenes/{token}")
    assert anonymous.status_code == 200, anonymous.text
    assert "shared_by" not in anonymous.json()  # nome da conta só para quem tem conta
    assert TEST_AUTH_USER not in anonymous.text
    assert client.get(
        f"/api/shared-scenes/{token}/images/{story['images']['cena']}").status_code == 200


def test_revoke_and_ownership(client, story):
    aid = story["id"]
    with db.session() as conn:
        db.share_adventure(conn, aid, "Mira")  # jogadora da mesa, não dona
    _as(client, "Mira")
    assert client.post(f"/api/adventures/{aid}/scene-shares",
                       json={"from_seq": 1, "to_seq": 2}).status_code == 403
    assert client.post(f"/api/adventures/{aid}/scene-shares/preview",
                       json={"from_seq": 1, "to_seq": 2}).status_code == 403

    _as(client, TEST_AUTH_USER)
    token = client.post(f"/api/adventures/{aid}/scene-shares",
                        json={"from_seq": 1, "to_seq": 2, "public": True}).json()["token"]
    listed = client.get(f"/api/adventures/{aid}/scene-shares").json()
    assert [item["token"] for item in listed["shares"]] == [token]
    assert (listed["first_seq"], listed["last_seq"]) == (0, 6)

    _as(client, "Mira")
    assert client.delete(f"/api/adventures/{aid}/scene-shares/{token}").status_code == 403
    _as(client, TEST_AUTH_USER)
    assert client.delete(f"/api/adventures/{aid}/scene-shares/{token}").json() == {
        "revoked": True, "token": token}
    assert client.delete(f"/api/adventures/{aid}/scene-shares/{token}").status_code == 404
    assert client.get(f"/api/adventures/{aid}/scene-shares").json()["shares"] == []
    for who in (None, "Mira", TEST_AUTH_USER):
        _as(client, who)
        assert client.get(f"/api/shared-scenes/{token}").status_code == 404
        assert client.get(
            f"/api/shared-scenes/{token}/images/{story['images']['cena']}").status_code == 404
    assert client.get("/api/shared-scenes/nao-existe").status_code == 404


def test_range_is_validated(client, story):
    aid = story["id"]
    url = f"/api/adventures/{aid}/scene-shares"
    assert client.post(url, json={"from_seq": 4, "to_seq": 1}).json()["error"]["code"] == "invalid_range"
    assert client.post(url, json={"from_seq": 40, "to_seq": 50}).json()["error"]["code"] == "invalid_range"
    with db.session() as conn:
        for seq in range(7, 80):
            db.insert_action(conn, aid, seq, "continue", f"turno {seq}")
    too_long = client.post(url, json={"from_seq": 0, "to_seq": 79})
    assert too_long.status_code == 400 and too_long.json()["error"]["code"] == "invalid_range"
