"""Refazer: o último turno desfeito volta uma vez, enquanto nada mudou depois."""

from __future__ import annotations

from app import auth, canon, db, game_engine, redo, users
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER, add_action, make_adventure, make_llm_transport


def _play(adventure_id: str, text: str, reply: str, user: str = "") -> None:
    events = list(game_engine.handle_action(
        adventure_id, "do", text, transport=make_llm_transport(tokens=(reply,)), user=user))
    assert any(event["event"] == "done" for event in events)


def _adventure(owner: str = TEST_AUTH_USER) -> dict:
    adventure = make_adventure(title="Portão", owner=owner, plot_essentials="Começo.")
    add_action(adventure["id"], 0, "start", "Você está diante do portão.")
    return adventure


def _snapshot(adventure_id: str) -> tuple[str, list[tuple]]:
    with db.session() as conn:
        actions = [(a["id"], a["seq"], a["type"], a["text"]) for a in db.list_actions(conn, adventure_id)]
        return canon.fingerprint(conn, adventure_id), actions


def test_redo_restores_the_undone_turn_exactly(client):
    adv = _adventure()
    _play(adv["id"], "bater no portão", "O portão responde.")
    with db.session() as conn:
        db.update_adventure(conn, adv["id"], plot_essentials="O portão fala.")
        db.insert_card(conn, adv["id"], type="character", title="Porteiro", entry="Abre o portão.")
        db.insert_memory(conn, adv["id"], "O portão respondeu.", 1, 2)
    _play(adv["id"], "entrar", "Lá dentro está escuro.")
    before = _snapshot(adv["id"])
    assert client.get(f"/api/adventures/{adv['id']}/redo").json() == {"available": False, "allowed": True}

    undone = client.post(f"/api/adventures/{adv['id']}/undo")
    assert undone.status_code == 200 and undone.json()["redo_available"] is True
    assert len(undone.json()["removed"]) == 2
    assert _snapshot(adv["id"]) != before
    assert client.get(f"/api/adventures/{adv['id']}/redo").json() == {"available": True, "allowed": True}

    redone = client.post(f"/api/adventures/{adv['id']}/redo")
    assert redone.status_code == 200, redone.text
    body = redone.json()
    assert [a["type"] for a in body["restored"]] == ["do", "continue"]
    assert body["action_count"] == 5 and body["last_action"]["text"] == "Lá dentro está escuro."
    # Mesmas ações (ids e ordem) e o mesmo estado lógico de antes do desfazer.
    assert _snapshot(adv["id"]) == before
    # Vale uma vez só.
    assert client.get(f"/api/adventures/{adv['id']}/redo").json()["available"] is False
    again = client.post(f"/api/adventures/{adv['id']}/redo")
    assert again.status_code == 409 and again.json()["error"]["code"] == "nothing_to_redo"


def test_turn_can_be_undone_again_after_a_redo(client):
    adv = _adventure()
    _play(adv["id"], "bater no portão", "O portão responde.")
    start = _snapshot(adv["id"])
    _play(adv["id"], "entrar", "Lá dentro está escuro.")
    client.post(f"/api/adventures/{adv['id']}/undo")
    after_undo = _snapshot(adv["id"])
    assert after_undo == start
    client.post(f"/api/adventures/{adv['id']}/redo")
    # O turno refeito continua com a foto dele: desfazer de novo volta ao mesmo ponto.
    client.post(f"/api/adventures/{adv['id']}/undo")
    assert _snapshot(adv["id"]) == after_undo


def test_a_new_action_clears_the_redo(client):
    adv = _adventure()
    _play(adv["id"], "bater no portão", "O portão responde.")
    client.post(f"/api/adventures/{adv['id']}/undo")
    _play(adv["id"], "dar a volta", "Há uma porta lateral.")
    assert client.get(f"/api/adventures/{adv['id']}/redo").json()["available"] is False
    res = client.post(f"/api/adventures/{adv['id']}/redo")
    assert res.status_code == 409 and res.json()["error"]["code"] == "nothing_to_redo"
    with db.session() as conn:
        assert [a["text"] for a in db.list_actions(conn, adv["id"])][-1] == "Há uma porta lateral."
        assert conn.execute("SELECT COUNT(*) AS c FROM redo_stash").fetchone()["c"] == 0


def test_changing_the_story_after_undo_clears_the_redo(client):
    """Editar ficha, regra ou memória depois do desfazer: refazer apagaria essa mudança."""
    adv = _adventure()
    _play(adv["id"], "bater no portão", "O portão responde.")
    client.post(f"/api/adventures/{adv['id']}/undo")
    assert client.patch(f"/api/adventures/{adv['id']}", json={"plot_essentials": "Mudou."}).status_code == 200
    assert client.get(f"/api/adventures/{adv['id']}/redo").json()["available"] is False
    assert client.post(f"/api/adventures/{adv['id']}/redo").status_code == 409
    with db.session() as conn:
        assert db.get_adventure(conn, adv["id"])["plot_essentials"] == "Mudou."


def test_screen_state_does_not_invalidate_the_redo(client):
    adv = _adventure()
    _play(adv["id"], "bater no portão", "O portão responde.")
    client.post(f"/api/adventures/{adv['id']}/undo")
    with db.session() as conn:
        db.update_adventure_ui_state(conn, adv["id"], {"reading": {"seq": 0}})
    assert client.get(f"/api/adventures/{adv['id']}/redo").json()["available"] is True
    assert client.post(f"/api/adventures/{adv['id']}/redo").status_code == 200


def test_only_the_newest_undo_is_kept(client):
    adv = _adventure()
    _play(adv["id"], "bater no portão", "O portão responde.")
    _play(adv["id"], "entrar", "Lá dentro está escuro.")
    client.post(f"/api/adventures/{adv['id']}/undo")
    client.post(f"/api/adventures/{adv['id']}/undo")
    redone = client.post(f"/api/adventures/{adv['id']}/redo").json()
    assert [a["type"] for a in redone["restored"]] == ["do", "continue"]
    assert "bater no portão" in redone["restored"][0]["text"]
    assert redone["restored"][1]["text"] == "O portão responde."
    assert client.post(f"/api/adventures/{adv['id']}/redo").status_code == 409


def test_in_a_shared_table_only_the_owner_redoes(client):
    with db.session() as conn:
        users.create_user(conn, "Ana", "senha-da-ana-123")
    ana = {"Authorization": f"Bearer {auth.make_token('Ana', TEST_AUTH_SECRET, ttl_h=1)}"}
    adv = _adventure(owner="Ana")
    with db.session() as conn:
        db.share_adventure(conn, adv["id"], TEST_AUTH_USER)
        for name in ("Ana", TEST_AUTH_USER):
            db.upsert_player_character(conn, adv["id"], name, title=f"Herói de {name}", sheet="{}")
    _play(adv["id"], "bater no portão", "O portão responde.", user="Ana")
    assert client.post(f"/api/adventures/{adv['id']}/undo", headers=ana).status_code == 200

    assert client.get(f"/api/adventures/{adv['id']}/redo").json() == {"available": False, "allowed": False}
    guest = client.post(f"/api/adventures/{adv['id']}/redo")
    assert guest.status_code == 403
    assert client.get(f"/api/adventures/{adv['id']}/redo", headers=ana).json() == {
        "available": True, "allowed": True}
    assert client.post(f"/api/adventures/{adv['id']}/redo", headers=ana).status_code == 200
    # Quem não está na mesa não descobre nada.
    with db.session() as conn:
        users.create_user(conn, "Beto", "senha-do-beto-123")
    beto = {"Authorization": f"Bearer {auth.make_token('Beto', TEST_AUTH_SECRET, ttl_h=1)}"}
    assert client.get(f"/api/adventures/{adv['id']}/redo", headers=beto).status_code == 404
    assert client.post(f"/api/adventures/{adv['id']}/redo", headers=beto).status_code == 404


def test_redo_waits_for_a_running_generation(client):
    adv = _adventure()
    _play(adv["id"], "bater no portão", "O portão responde.")
    client.post(f"/api/adventures/{adv['id']}/undo")
    assert game_engine.acquire_generation_lock(adv["id"])
    try:
        busy = client.post(f"/api/adventures/{adv['id']}/redo")
        assert busy.status_code == 409 and busy.json()["error"]["code"] == "generation_in_progress"
    finally:
        game_engine.release_generation_lock(adv["id"])
    assert client.post(f"/api/adventures/{adv['id']}/redo").status_code == 200
    assert redo.status(adv["id"], TEST_AUTH_USER)["available"] is False
