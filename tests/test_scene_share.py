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


# ------------------------------------------------ trecho de quem joga na mesa
@pytest.fixture
def table(client, story):
    """Mira entra na mesa depois do turno 2 e joga os turnos 7 e 9."""
    aid = story["id"]
    with db.session() as conn:
        users.create_user(conn, "Davi", "davi-pass-1")
        conn.execute("UPDATE actions SET created_at=? WHERE adventure_id=? AND seq<=2",
                     ("2026-01-01T00:00:00.000Z", aid))
        conn.execute("UPDATE actions SET created_at=? WHERE adventure_id=? AND seq>2",
                     ("2026-01-03T00:00:00.000Z", aid))
        db.share_adventure(conn, aid, "Mira")
        db.share_adventure(conn, aid, "Davi")
        conn.execute("UPDATE adventure_shares SET created_at=? WHERE adventure_id=?",
                     ("2026-01-02T00:00:00.000Z", aid))
        db.insert_action(conn, aid, 7, "do", "> You acende a lanterna", actor="Mira")
        db.insert_action(conn, aid, 8, "continue", "A luz corta a neblina.")
        db.insert_action(conn, aid, 9, "say", '> You say "Vamos descer."', actor="Mira")
        db.insert_action(conn, aid, 10, "continue", "A escada desce para o mar.")
        db.insert_action(conn, aid, 11, "do", "> You fica para trás", actor="Davi")
        db.insert_action(conn, aid, 12, "continue", "Davi espera sozinho.")
        db.insert_card(conn, aid, title="Nara", type="character", entry="a visitante",
                       player_username="Mira")
    return story


def _share(client, aid, **body):
    return client.post(f"/api/adventures/{aid}/scene-shares", json=body)


def test_participant_shares_a_scene_they_took_part_in(client, table):
    aid = table["id"]
    _as(client, "Mira")
    listed = client.get(f"/api/adventures/{aid}/scene-shares").json()
    # A faixa de quem joga começa no primeiro turno depois de entrar na mesa.
    assert (listed["first_seq"], listed["last_seq"]) == (3, 12)
    assert listed["is_owner"] is False and listed["can_share"] is True
    assert listed["players"] == "accounts" and listed["can_public"] is False

    preview = client.post(f"/api/adventures/{aid}/scene-shares/preview",
                          json={"from_seq": 7, "to_seq": 10})
    assert preview.status_code == 200, preview.text
    created = _share(client, aid, from_seq=7, to_seq=10, title="A lanterna")
    assert created.status_code == 201, created.text
    share = created.json()
    assert share["created_by"] == "Mira" and share["mine"] is True and share["can_revoke"] is True

    _as(client, "Davi")
    body = client.get(f"/api/shared-scenes/{share['token']}").json()
    assert body["shared_by"] == "Mira"
    assert [(beat["seq"], beat["speaker"]) for beat in body["beats"]] == [
        (7, "Nara"), (8, "Narrador"), (9, "Nara"), (10, "Narrador")]

    # O dono é avisado e vê o link de quem joga na lista dele.
    _as(client, TEST_AUTH_USER)
    notes = client.get("/api/notifications").json()["items"]
    assert [(note["kind"], note["payload"]["by"], note["payload"]["adventure_id"])
            for note in notes] == [("scene_share", "Mira", aid)]
    owner_list = client.get(f"/api/adventures/{aid}/scene-shares").json()
    assert owner_list["is_owner"] is True
    assert [(item["token"], item["created_by"], item["can_revoke"], item["can_public"])
            for item in owner_list["shares"]] == [(share["token"], "Mira", True, False)]


def test_participant_cannot_share_scenes_of_others_or_before_joining(client, table):
    aid = table["id"]
    _as(client, "Mira")
    # Antes de ela entrar na mesa (turnos 0 a 2).
    early = _share(client, aid, from_seq=1, to_seq=8)
    assert early.status_code == 403 and early.json()["error"]["code"] == "not_your_scene"
    # Depois de entrar, mas sem nenhuma ação dela (3 a 6 são do dono; 11 e 12, do Davi).
    for lo, hi in ((3, 6), (11, 12)):
        res = _share(client, aid, from_seq=lo, to_seq=hi)
        assert res.status_code == 403 and res.json()["error"]["code"] == "not_your_scene", (lo, hi)
        assert client.post(f"/api/adventures/{aid}/scene-shares/preview",
                           json={"from_seq": lo, "to_seq": hi}).status_code == 403
    assert client.get(f"/api/adventures/{aid}/scene-shares").json()["shares"] == []
    # Quem não está na mesa não chega nem a saber que a aventura existe.
    with db.session() as conn:
        users.create_user(conn, "Zeca", "zeca-pass-1")
    _as(client, "Zeca")
    assert _share(client, aid, from_seq=7, to_seq=8).status_code == 404
    assert client.get(f"/api/adventures/{aid}/scene-shares").status_code == 404


def test_simultaneous_round_counts_as_taking_part(client, table):
    aid = table["id"]
    with db.session() as conn:
        action = db.insert_action(conn, aid, 13, "story", "Todos agem juntos.",
                                  actor=TEST_AUTH_USER)
        db.insert_action(conn, aid, 14, "continue", "A rodada se resolve.")
        conn.execute(
            "INSERT INTO coop_rounds(id, adventure_id, number, status, action_id, created_at)"
            " VALUES('r1', ?, 1, 'resolved', ?, ?)", (aid, action["id"], db.utcnow()))
        conn.execute(
            "INSERT INTO coop_intents(round_id, adventure_id, username, type, text, created_at,"
            " updated_at) VALUES('r1', ?, 'Davi', 'do', 'corre', ?, ?)",
            (aid, db.utcnow(), db.utcnow()))
    _as(client, "Davi")
    assert _share(client, aid, from_seq=13, to_seq=14).status_code == 201
    _as(client, "Mira")  # não mandou nada nessa rodada
    assert _share(client, aid, from_seq=13, to_seq=14).status_code == 403


def test_participant_excerpt_never_carries_what_is_private(client, table, tmp_path):
    aid = table["id"]
    with db.session() as conn:
        ghost = conn.execute("SELECT id FROM story_cards WHERE adventure_id=? AND title='Fantasma'",
                             (aid,)).fetchone()["id"]
        # Conversa particular do Davi com um NPC, sussurro, intenção, nota do mestre e fato privado.
        conn.execute(
            "INSERT INTO npc_memories(id, adventure_id, card_id, kind, text, mood, created_at, username)"
            " VALUES('m1', ?, ?, 'dialogue', 'Davi: SEGREDO-NPC', '', ?, 'Davi')",
            (aid, ghost, db.utcnow()))
        conn.execute("INSERT INTO coop_chat(adventure_id, username, client_id, text, created_at, to_user)"
                     " VALUES(?,?,?,?,?,?)", (aid, "Davi", "w1", "SUSSURRO", db.utcnow(), TEST_AUTH_USER))
        db.insert_intent(conn, aid, "Davi", "do", "INTENCAO-ALHEIA")
        conn.execute("INSERT INTO coop_rounds(id, adventure_id, number, status, gm_note, created_at)"
                     " VALUES('r9', ?, 9, 'open', 'NOTA-DO-MESTRE', ?)", (aid, db.utcnow()))
        conn.execute("UPDATE adventures SET ui_state=? WHERE id=?",
                     (json.dumps({"private_facts": [{"npc": "Fantasma", "fact": "FATO-PRIVADO"}]}), aid))
        # Imagens enviadas: a do Davi não entra no trecho da Mira; a dela, sim.
        ids = {}
        for name, seq, who in (("davi", 8, "Davi"), ("mira", 10, "Mira")):
            path = tmp_path / f"up-{name}.png"
            path.write_bytes(b"\x89PNG" + name.encode())
            ids[name] = db.insert_image(conn, adventure_id=aid, action_seq=seq,
                                        file_path=str(path), kind="scene")["id"]
            conn.execute("UPDATE images SET uploaded_by=? WHERE id=?", (who, ids[name]))
    _as(client, "Mira")
    token = _share(client, aid, from_seq=7, to_seq=10).json()["token"]
    preview = client.post(f"/api/adventures/{aid}/scene-shares/preview",
                          json={"from_seq": 7, "to_seq": 10}).json()
    _as(client, "Davi")
    res = client.get(f"/api/shared-scenes/{token}")
    assert res.status_code == 200, res.text
    for raw in (res.text, json.dumps(preview, ensure_ascii=False)):
        for secret in ("SEGREDO-NPC", "SUSSURRO", "INTENCAO-ALHEIA", "NOTA-DO-MESTRE",
                       "FATO-PRIVADO", "CHAT-PRIVADO", "SECRET", "Fantasma", "TURNO-POSTERIOR"):
            assert secret not in raw, secret
    images = {beat["seq"]: beat["image_id"] for beat in res.json()["beats"]}
    assert images[8] is None and images[10] == ids["mira"]
    assert client.get(f"/api/shared-scenes/{token}/images/{ids['mira']}").status_code == 200
    assert client.get(f"/api/shared-scenes/{token}/images/{ids['davi']}").status_code == 404

    # O mesmo trecho criado pelo dono mostra a imagem enviada pelo Davi.
    _as(client, TEST_AUTH_USER)
    owner_token = _share(client, aid, from_seq=7, to_seq=10).json()["token"]
    assert client.get(f"/api/shared-scenes/{owner_token}").json()["beats"][1]["image_id"] == ids["davi"]


def test_owner_turns_participant_sharing_off_and_on(client, table):
    aid = table["id"]
    rule = f"/api/adventures/{aid}/scene-shares/players"
    _as(client, "Mira")
    assert client.put(rule, json={"players": "off"}).status_code == 403  # só o dono muda
    token = _share(client, aid, from_seq=7, to_seq=8).json()["token"]

    _as(client, TEST_AUTH_USER)
    assert client.put(rule, json={"players": "nope"}).status_code == 422
    assert client.put(rule, json={"players": "off"}).json() == {"players": "off"}
    owner_token = _share(client, aid, from_seq=1, to_seq=2).json()["token"]

    _as(client, "Mira")
    blocked = _share(client, aid, from_seq=7, to_seq=8)
    assert blocked.status_code == 403 and blocked.json()["error"]["code"] == "scene_share_off"
    assert client.post(f"/api/adventures/{aid}/scene-shares/preview",
                       json={"from_seq": 7, "to_seq": 8}).status_code == 403
    # O link que ela já tinha para de abrir; o do dono segue valendo.
    assert client.get(f"/api/shared-scenes/{token}").status_code == 404
    assert client.get(f"/api/shared-scenes/{owner_token}").status_code == 200
    mine = client.get(f"/api/adventures/{aid}/scene-shares").json()
    assert mine["can_share"] is False
    assert [(item["token"], item["paused"]) for item in mine["shares"]] == [(token, True)]

    _as(client, TEST_AUTH_USER)
    assert client.put(rule, json={"players": "accounts"}).json() == {"players": "accounts"}
    _as(client, "Davi")
    assert client.get(f"/api/shared-scenes/{token}").status_code == 200

    # Quem sai da mesa leva os links junto.
    with db.session() as conn:
        db.unshare_adventure(conn, aid, "Mira")
    assert client.get(f"/api/shared-scenes/{token}").status_code == 404


def test_participant_link_is_public_only_when_the_table_allows(client, table):
    aid = table["id"]
    rule = f"/api/adventures/{aid}/scene-shares/players"
    _as(client, "Mira")
    denied = _share(client, aid, from_seq=7, to_seq=8, public=True)
    assert denied.status_code == 403 and denied.json()["error"]["code"] == "public_not_allowed"
    token = _share(client, aid, from_seq=7, to_seq=8).json()["token"]
    assert client.patch(f"/api/adventures/{aid}/scene-shares/{token}",
                        json={"public": True}).status_code == 403

    _as(client, TEST_AUTH_USER)
    assert client.put(rule, json={"players": "public"}).status_code == 200
    _as(client, "Mira")
    assert client.get(f"/api/adventures/{aid}/scene-shares").json()["can_public"] is True
    opened = client.patch(f"/api/adventures/{aid}/scene-shares/{token}", json={"public": True})
    assert opened.status_code == 200 and opened.json()["public"] is True
    _as(client, None)
    assert client.get(f"/api/shared-scenes/{token}").status_code == 200

    # O dono volta a regra: o link continua, mas pede login de novo.
    _as(client, TEST_AUTH_USER)
    assert client.put(rule, json={"players": "accounts"}).status_code == 200
    _as(client, None)
    assert client.get(f"/api/shared-scenes/{token}").status_code == 401
    _as(client, "Davi")
    assert client.get(f"/api/shared-scenes/{token}").json()["public"] is False


def test_creator_and_owner_revoke_a_participant_link(client, table):
    aid = table["id"]
    _as(client, "Mira")
    first = _share(client, aid, from_seq=7, to_seq=8).json()["token"]
    second = _share(client, aid, from_seq=9, to_seq=10).json()["token"]
    _as(client, TEST_AUTH_USER)
    owner_token = _share(client, aid, from_seq=1, to_seq=2).json()["token"]

    _as(client, "Davi")  # outro jogador não revoga nem enxerga os links alheios
    assert client.delete(f"/api/adventures/{aid}/scene-shares/{first}").status_code == 403
    assert client.patch(f"/api/adventures/{aid}/scene-shares/{first}",
                        json={"title": "x"}).status_code == 403
    assert client.get(f"/api/adventures/{aid}/scene-shares").json()["shares"] == []

    _as(client, "Mira")
    assert client.delete(f"/api/adventures/{aid}/scene-shares/{owner_token}").status_code == 403
    assert client.delete(f"/api/adventures/{aid}/scene-shares/{first}").json() == {
        "revoked": True, "token": first}
    assert client.get(f"/api/shared-scenes/{first}").status_code == 404

    _as(client, TEST_AUTH_USER)  # o dono revoga o link de quem joga
    assert client.delete(f"/api/adventures/{aid}/scene-shares/{second}").status_code == 200
    _as(client, "Mira")
    assert client.get(f"/api/shared-scenes/{second}").status_code == 404
    assert client.get(f"/api/adventures/{aid}/scene-shares").json()["shares"] == []
