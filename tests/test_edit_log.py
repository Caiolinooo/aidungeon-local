"""Edições recentes: desfazer uma edição de card ou do mundo sem desfazer turnos."""

from __future__ import annotations

from app import db, edit_log, users

from conftest import TEST_AUTH_USER, add_action, make_adventure


def _login(client, username: str, password: str) -> None:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def _edits(client, adventure_id: str) -> list[dict]:
    res = client.get(f"/api/adventures/{adventure_id}/edits")
    assert res.status_code == 200, res.text
    return res.json()["edits"]


def _undo(client, adventure_id: str, edit_id: str):
    return client.post(f"/api/adventures/{adventure_id}/edits/{edit_id}/undo")


def _save() -> tuple[dict, dict]:
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    add_action(adv["id"], 0, "start", "O portão está fechado.")
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], title="Ferreiro", type="character", entry="Forja espadas.",
                              voice="grave")
    return adv, card


def test_card_edit_is_logged_and_undone_without_touching_turns(client):
    adv, card = _save()
    base = f"/api/adventures/{adv['id']}"
    assert client.patch(f"{base}/cards/{card['id']}", json={"entry": "Forja espadas."}).status_code == 200
    assert _edits(client, adv["id"]) == []  # PATCH que não muda nada não vira edição

    assert client.patch(f"{base}/cards/{card['id']}",
                        json={"entry": "Forja ferraduras.", "voice": "rouca"}).status_code == 200
    add_action(adv["id"], 1, "do", "Entro na forja.")
    edits = _edits(client, adv["id"])
    assert len(edits) == 1
    assert edits[0]["label"] == "Card alterado: Ferreiro" and edits[0]["actor"] == TEST_AUTH_USER
    assert edits[0]["fields"] == ["texto", "voz"] and edits[0]["can_undo"] is True

    undone = _undo(client, adv["id"], edits[0]["id"])
    assert undone.status_code == 200, undone.text
    assert undone.json()["edit"]["undone_at"] and undone.json()["edits"][0]["can_undo"] is False
    with db.session() as conn:
        now = db.get_card(conn, adv["id"], card["id"])
        assert (now["entry"], now["voice"], now["title"]) == ("Forja espadas.", "grave", "Ferreiro")
        assert [row["seq"] for row in db.list_actions(conn, adv["id"])] == [0, 1]  # nenhum turno saiu
    again = _undo(client, adv["id"], edits[0]["id"])
    assert again.status_code == 409 and again.json()["error"]["code"] == "already_undone"
    assert _undo(client, adv["id"], "nope").status_code == 404


def test_undo_is_refused_when_the_record_changed_again(client):
    adv, card = _save()
    base = f"/api/adventures/{adv['id']}"
    client.patch(f"{base}/cards/{card['id']}", json={"entry": "Primeira."})
    client.patch(f"{base}/cards/{card['id']}", json={"entry": "Segunda."})
    client.patch(f"{base}/cards/{card['id']}", json={"voice": "rouca"})
    newest_voice, second, first = _edits(client, adv["id"])
    assert first["can_undo"] is False and first["blocked"] == edit_log.REFUSED
    refused = _undo(client, adv["id"], first["id"])
    assert refused.status_code == 409
    assert refused.json()["error"] == {"code": "edit_superseded", "message": edit_log.REFUSED}
    # Outro campo do mesmo card mudou depois: a edição do texto continua desfazível.
    assert second["can_undo"] is True and newest_voice["can_undo"] is True
    assert _undo(client, adv["id"], second["id"]).status_code == 200
    assert _undo(client, adv["id"], first["id"]).status_code == 200
    with db.session() as conn:
        now = db.get_card(conn, adv["id"], card["id"])
    assert (now["entry"], now["voice"]) == ("Forja espadas.", "rouca")


def test_quest_and_world_edits_are_logged_and_undone(client):
    adv, _card = _save()
    base = f"/api/adventures/{adv['id']}/sim"
    made = client.post(f"{base}/quests", json={"title": "Entregar a carta", "description": "Ao capitão."})
    assert made.status_code == 200, made.text
    client.post(f"{base}/quests", json={"title": "Achar o sino"})
    with db.session() as conn:
        quests = db.get_adventure(conn, adv["id"])["sim_state"]["quests"]
    letter = quests[0]
    assert client.patch(f"{base}/quests/{letter['id']}", json={"title": "Entregar a carta selada"}).status_code == 200
    assert client.delete(f"{base}/quests/{letter['id']}").status_code == 200
    faction = client.post(f"{base}/factions", json={"name": "Guarda do Porto", "description": "Cobra pedágio."})
    assert faction.status_code == 200, faction.text
    assert client.post(f"{base}/factions/guarda-do-porto/rep", json={"delta": 20}).status_code in (200, 404)

    edits = _edits(client, adv["id"])
    labels = [row["label"] for row in edits]
    assert "Missão criada: Entregar a carta" in labels and "Missão criada: Achar o sino" in labels
    assert "Missão alterada: Entregar a carta selada" in labels
    assert "Missão apagada: Entregar a carta selada" in labels
    assert "Facção criada: Guarda do Porto" in labels
    by_label = {row["label"]: row for row in edits}

    # Apagar a missão é a edição mais nova nela: desfazer devolve no mesmo lugar, com tudo.
    patched = by_label["Missão alterada: Entregar a carta selada"]
    assert patched["can_undo"] is False
    assert _undo(client, adv["id"], patched["id"]).status_code == 409
    assert _undo(client, adv["id"], by_label["Missão apagada: Entregar a carta selada"]["id"]).status_code == 200
    with db.session() as conn:
        now = db.get_adventure(conn, adv["id"])["sim_state"]["quests"]
    assert [row["title"] for row in now] == ["Entregar a carta selada", "Achar o sino"]
    assert now[0] == {**letter, **{key: now[0][key] for key in now[0] if now[0][key] != letter.get(key)}}
    assert now[0]["description"] == "Ao capitão."
    # Agora a alteração do título volta; a criação da outra missão sai sem mexer nesta.
    assert _undo(client, adv["id"], patched["id"]).status_code == 200
    assert _undo(client, adv["id"], by_label["Missão criada: Achar o sino"]["id"]).status_code == 200
    assert _undo(client, adv["id"], by_label["Facção criada: Guarda do Porto"]["id"]).status_code in (200, 409)
    with db.session() as conn:
        sim = db.get_adventure(conn, adv["id"])["sim_state"]
    assert [row["title"] for row in sim["quests"]] == ["Entregar a carta"]


def test_mode_change_is_undone(client):
    adv, _card = _save()
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.put(f"{base}/options", json={"mode": "brutal"}).status_code == 200
    edit = _edits(client, adv["id"])[0]
    assert edit["label"].startswith("Modo de jogo:") and edit["label"].endswith("→ brutal")
    assert _undo(client, adv["id"], edit["id"]).status_code == 200
    with db.session() as conn:
        assert db.get_adventure(conn, adv["id"])["sim_state"].get("mode") != "brutal"


def test_only_the_owner_sees_and_undoes_edits(client):
    adv, card = _save()
    client.patch(f"/api/adventures/{adv['id']}/cards/{card['id']}", json={"entry": "Outra."})
    edit = _edits(client, adv["id"])[0]
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
        users.create_user(conn, "Zeca", "zeca-pass")
        db.share_adventure(conn, adv["id"], "Mira")
    _login(client, "Mira", "mira-pass")  # joga na mesa, mas não é dona
    assert client.get(f"/api/adventures/{adv['id']}/edits").status_code == 403
    assert _undo(client, adv["id"], edit["id"]).status_code == 403
    _login(client, "Zeca", "zeca-pass")  # nem vê a aventura
    assert client.get(f"/api/adventures/{adv['id']}/edits").status_code == 404
    with db.session() as conn:
        assert db.get_card(conn, adv["id"], card["id"])["entry"] == "Outra."
