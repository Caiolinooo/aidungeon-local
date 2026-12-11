"""Herói salvo ("passaporte"): sai de uma aventura, vive na conta e entra em outro mundo."""

from __future__ import annotations

import io
import json

from PIL import Image

from app import auth, db, saved_heroes, users
from app.sim import state
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER, make_adventure

WORLD = {"rules": "d20"}


def _png(color=(120, 40, 40)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (96, 96), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _storage(tmp_path) -> None:
    with db.session() as conn:
        db.set_setting(conn, "image.storage_dir", json.dumps(str(tmp_path / "imgs")))


def _played_adventure(client, tmp_path, *, level=4) -> dict:
    """Aventura com personagem, retrato enviado e algum progresso."""
    _storage(tmp_path)
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Rio Largo", opening_text="O rio corre.",
                                      owner=TEST_AUTH_USER)
        db.set_scenario_world(conn, scenario["id"], WORLD)
    made = client.post("/api/adventures", json={
        "scenario_id": scenario["id"], "character_name": "Iara",
        "character_background": "Barqueira do rio largo."})
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    saved = client.put(f"/api/adventures/{aid}/character", json={
        "title": "Iara", "sheet": {"appearance": "Cabelo trançado", "class": "Barqueira",
                                   "notes": "Deve um favor à balsa.", "status": "ferida"}})
    assert saved.status_code == 200, saved.text
    card = saved.json()["card"]
    up = client.put(f"/api/adventures/{aid}/cards/{card['id']}/portrait",
                    files={"file": ("iara.png", _png(), "image/png")})
    assert up.status_code == 200, up.text
    with db.session() as conn:
        adventure = db.get_adventure(conn, aid)
        sim = state.load(adventure)
        actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
        actor["level"] = level
        actor["inventory"] = [{"name": "Remo", "qty": 1}, {"name": "Moeda antiga", "qty": 3}]
        db.set_sim_state(conn, aid, sim)
    return {"id": aid, "scenario_id": scenario["id"], "card": card}


def _save(client, aid, **extra) -> dict:
    res = client.post("/api/heroes", json={"adventure_id": aid, **extra})
    assert res.status_code == 201, res.text
    return res.json()


def test_save_hero_keeps_name_background_sheet_and_portrait(client, tmp_path):
    adv = _played_adventure(client, tmp_path)
    hero = _save(client, adv["id"])
    assert hero["name"] == "Iara" and hero["background"] == "Barqueira do rio largo."
    assert hero["class"] == "Barqueira" and hero["appearance"] == "Cabelo trançado"
    # Estado do momento não viaja; nível e itens só quando pedido.
    assert "status" not in hero["sheet"] and "body_state" not in hero["sheet"]
    assert hero["level"] == 1 and hero["items"] == []
    assert hero["has_portrait"] is True
    picture = client.get(hero["portrait_url"])
    assert picture.status_code == 200 and picture.content == _png()
    assert [row["id"] for row in client.get("/api/heroes").json()["heroes"]] == [hero["id"]]


def test_save_hero_with_progress_records_level_and_items(client, tmp_path):
    adv = _played_adventure(client, tmp_path, level=4)
    hero = _save(client, adv["id"], with_progress=True)
    assert hero["level"] == 4
    assert hero["items"] == [{"name": "Remo", "qty": 1}, {"name": "Moeda antiga", "qty": 3}]
    # Salvar de novo por cima atualiza o mesmo herói.
    again = _save(client, adv["id"], hero_id=hero["id"])
    assert again["id"] == hero["id"] and again["level"] == 1 and again["items"] == []
    assert len(client.get("/api/heroes").json()["heroes"]) == 1


def test_saving_needs_a_character(client):
    adv = make_adventure(owner=TEST_AUTH_USER)
    res = client.post("/api/heroes", json={"adventure_id": adv["id"]})
    assert res.status_code == 409 and res.json()["error"]["code"] == "character_required"
    assert client.post("/api/heroes", json={"adventure_id": "nope"}).status_code == 404


def test_hero_survives_the_save_and_can_be_renamed_edited_and_deleted(client, tmp_path):
    adv = _played_adventure(client, tmp_path)
    hero = _save(client, adv["id"], with_progress=True)
    # O save vai para a lixeira e é apagado de vez: o herói e o retrato dele ficam.
    assert client.delete(f"/api/adventures/{adv['id']}").status_code == 200
    assert client.delete(f"/api/adventures/{adv['id']}?purge=1").status_code == 200
    assert client.get(hero["portrait_url"]).content == _png()

    renamed = client.patch(f"/api/heroes/{hero['id']}", json={"name": "Iara do Cais"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Iara do Cais"
    assert renamed.json()["background"] == "Barqueira do rio largo."
    edited = client.patch(f"/api/heroes/{hero['id']}", json={
        "background": "Agora capitã.", "class_role": "Capitã", "forget_progress": True})
    body = edited.json()
    assert body["background"] == "Agora capitã." and body["class"] == "Capitã"
    assert body["level"] == 1 and body["items"] == []
    assert client.patch(f"/api/heroes/{hero['id']}", json={"name": "  "}).status_code == 400
    assert client.patch(f"/api/heroes/{hero['id']}", json={"voice": "voz-que-nao-existe"}).status_code == 422

    with db.session() as conn:
        path = conn.execute("SELECT portrait_path FROM saved_heroes WHERE id=?", (hero["id"],)).fetchone()[0]
    assert client.delete(f"/api/heroes/{hero['id']}").json() == {"deleted": True, "id": hero["id"]}
    assert client.get("/api/heroes").json() == {"heroes": []}
    assert client.get(hero["portrait_url"]).status_code == 404
    assert saved_heroes._portrait_file(path) is None


def test_heroes_are_private_to_the_account(client, tmp_path):
    adv = _played_adventure(client, tmp_path)
    hero = _save(client, adv["id"])
    with db.session() as conn:
        users.create_user(conn, "Ana", "senha-da-ana-123")
    ana = {"Authorization": f"Bearer {auth.make_token('Ana', TEST_AUTH_SECRET, ttl_h=1)}"}
    assert client.get("/api/heroes", headers=ana).json() == {"heroes": []}
    assert client.get(hero["portrait_url"], headers=ana).status_code == 404
    assert client.patch(f"/api/heroes/{hero['id']}", json={"name": "X"}, headers=ana).status_code == 404
    assert client.delete(f"/api/heroes/{hero['id']}", headers=ana).status_code == 404
    refused = client.post("/api/adventures", json={"hero_id": hero["id"]}, headers=ana)
    assert refused.status_code == 404
    # Aventura de outra pessoa não vira herói meu.
    assert client.post("/api/heroes", json={"adventure_id": adv["id"]}, headers=ana).status_code == 404


def _actor(aid: str, user: str = TEST_AUTH_USER) -> dict:
    with db.session() as conn:
        return state.load(db.get_adventure(conn, aid))["actors"][state.actor_key(user)]


def test_saved_hero_starts_a_new_world_at_level_one_by_default(client, tmp_path):
    adv = _played_adventure(client, tmp_path, level=4)
    hero = _save(client, adv["id"], with_progress=True)
    made = client.post("/api/adventures", json={"scenario_id": adv["scenario_id"], "hero_id": hero["id"]})
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    actor = _actor(aid)
    assert actor["name"] == "Iara" and actor["level"] == 1
    assert actor["inventory"] == [] and actor["background"] == "Barqueira do rio largo."
    with db.session() as conn:
        card = db.attach_portrait(conn, db.player_character(conn, aid, TEST_AUTH_USER))
        image = db.get_image(conn, card["portrait_image_id"])
    assert card["title"] == "Iara" and card["entry"] == "Barqueira do rio largo."
    sheet = json.loads(card["sheet"])
    assert sheet["appearance"] == "Cabelo trançado" and sheet["class"] == "Barqueira"
    # O retrato é uma cópia desta aventura, não o arquivo do herói nem o do save antigo.
    assert image["adventure_id"] == aid and image["kind"] == "portrait"
    assert client.get(card["portrait"]["url"]).content == _png()


def test_host_can_let_the_hero_carry_level_and_items(client, tmp_path):
    adv = _played_adventure(client, tmp_path, level=4)
    hero = _save(client, adv["id"], with_progress=True)
    made = client.post("/api/adventures", json={
        "scenario_id": adv["scenario_id"], "hero_id": hero["id"], "hero_carry": True})
    assert made.status_code == 201, made.text
    actor = _actor(made.json()["id"])
    assert actor["level"] == 4
    assert {(item["name"], item["qty"]) for item in actor["inventory"]} == {("Remo", 1), ("Moeda antiga", 3)}


def test_guest_joins_a_table_with_a_hero_under_the_host_rule(client, tmp_path):
    """O convidado entra com o herói dele; nível e itens seguem a escolha do anfitrião."""
    adv = _played_adventure(client, tmp_path, level=3)
    hero = _save(client, adv["id"], with_progress=True)
    with db.session() as conn:
        users.create_user(conn, "Ana", "senha-da-ana-123")
    ana = {"Authorization": f"Bearer {auth.make_token('Ana', TEST_AUTH_SECRET, ttl_h=1)}"}
    for carry, level in ((False, 1), (True, 3)):
        table = client.post("/api/adventures", json={"scenario_id": adv["scenario_id"]}, headers=ana).json()
        with db.session() as conn:
            sim = state.load(db.get_adventure(conn, table["id"]))
            sim["hero_carry"] = carry
            db.set_sim_state(conn, table["id"], sim)
            db.share_adventure(conn, table["id"], TEST_AUTH_USER)
        joined = client.post(f"/api/adventures/{table['id']}/character/from-hero", json={"hero_id": hero["id"]})
        assert joined.status_code == 200, joined.text
        assert joined.json()["carried"] is carry and joined.json()["card"]["title"] == "Iara"
        assert _actor(table["id"])["level"] == level
        # Depois de entrar, trocar de herói no meio do jogo não é permitido se já houve progresso.
        if carry:
            again = client.post(f"/api/adventures/{table['id']}/character/from-hero", json={"hero_id": hero["id"]})
            assert again.status_code == 409 and again.json()["error"]["code"] == "character_locked"


def test_hero_cannot_replace_a_world_premade(client, tmp_path):
    adv = _played_adventure(client, tmp_path)
    hero = _save(client, adv["id"])
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Só prontos", opening_text="x", owner=TEST_AUTH_USER)
        db.set_scenario_world(conn, scenario["id"], {
            "rules": "d20", "character_creation": {"custom_allowed": False},
            "premade_characters": [{"name": "Dona Zefa", "description": "Parteira."}]})
    refused = client.post("/api/adventures", json={"scenario_id": scenario["id"], "hero_id": hero["id"]})
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "premade_required"
    both = client.post("/api/adventures", json={
        "scenario_id": adv["scenario_id"], "hero_id": hero["id"], "premade_name": "Dona Zefa"})
    assert both.status_code == 400 and both.json()["error"]["code"] == "invalid_character"
