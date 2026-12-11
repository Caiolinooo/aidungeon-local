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


# ------------------------------------------------- entrar numa mesa com herói
def _user(name: str) -> dict:
    with db.session() as conn:
        users.create_user(conn, name, f"senha-de-{name}-123")
    return {"Authorization": f"Bearer {auth.make_token(name, TEST_AUTH_SECRET, ttl_h=1)}"}


def _table_of(client, host: dict, scenario_id: str) -> tuple[str, str]:
    """Mesa de outra pessoa no mesmo mundo, com um código de convite."""
    made = client.post("/api/adventures", json={"scenario_id": scenario_id}, headers=host)
    assert made.status_code == 201, made.text
    aid = made.json()["id"]
    code = client.post(f"/api/adventures/{aid}/coop/invites", headers=host).json()["code"]
    return aid, code


def _voiced_hero(client, tmp_path, **kwargs) -> tuple[dict, dict]:
    """Herói com retrato e uma voz do servidor."""
    from app import settings_store
    adv = _played_adventure(client, tmp_path, **kwargs)
    hero = _save(client, adv["id"], with_progress=True)
    with db.session() as conn:
        voice = settings_store.effective_voice_settings(conn)["voices"][0]
    voiced = client.patch(f"/api/heroes/{hero['id']}", json={"voice": voice})
    assert voiced.status_code == 200 and voiced.json()["voice"] == voice
    return adv, voiced.json()


def test_joining_by_invite_code_with_a_hero_creates_the_character(client, tmp_path):
    adv, hero = _voiced_hero(client, tmp_path, level=4)
    ana = _user("Ana")
    table, code = _table_of(client, ana, adv["scenario_id"])

    preview = client.get(f"/api/coop/join/{code}")
    assert preview.status_code == 200, preview.text
    assert preview.json() == {
        "title": "Rio Largo", "owner": "Ana", "players": 1, "max_seats": 5, "full": False,
        "joined": False, "needs_character": True, "heroes_allowed": True, "hero_carry": False}
    assert client.get(f"/api/adventures/{table}").status_code == 404      # ver não é entrar

    joined = client.post("/api/coop/join", json={"code": code, "hero_id": hero["id"]})
    assert joined.status_code == 200, joined.text
    assert joined.json() == {
        "adventure_id": table, "joined": True, "needs_character": False,
        "hero": {"applied": True, "name": "Iara", "carried": False, "message": ""}}

    # O personagem do jogador nasce com a ficha, a história, o retrato e a voz do herói.
    with db.session() as conn:
        card = db.attach_portrait(conn, db.player_character(conn, table, TEST_AUTH_USER))
        image = db.get_image(conn, card["portrait_image_id"])
    sheet = json.loads(card["sheet"])
    assert card["title"] == "Iara" and card["entry"] == "Barqueira do rio largo."
    assert sheet["appearance"] == "Cabelo trançado" and sheet["class"] == "Barqueira"
    assert sheet["notes"] == "Deve um favor à balsa." and sheet["stats"]
    assert card["voice"] == hero["voice"]
    assert image["adventure_id"] == table and client.get(card["portrait"]["url"]).content == _png()
    # Sem a permissão do anfitrião, o herói começa no nível 1 e sem os itens.
    actor = _actor(table)
    assert actor["name"] == "Iara" and actor["level"] == 1 and actor["inventory"] == []
    assert actor["hero_id"] == hero["id"]
    view = client.get(f"/api/adventures/{table}/coop", headers=ana).json()
    assert view["participants"] == ["Ana", TEST_AUTH_USER]
    assert view["characters"][TEST_AUTH_USER] == "Iara"

    after = client.get(f"/api/coop/join/{code}").json()
    assert after["joined"] is True and after["needs_character"] is False and after["players"] == 2
    # Entrar de novo com o herói não troca o personagem que já está na mesa.
    client.put(f"/api/adventures/{table}/character", json={
        "title": "Iara", "sheet": {"appearance": "Cabelo curto agora"}})
    again = client.post("/api/coop/join", json={"code": code, "hero_id": hero["id"]}).json()
    assert again["joined"] is False and again["hero"]["applied"] is False
    assert "já tem personagem" in again["hero"]["message"]
    with db.session() as conn:
        kept = json.loads(db.player_character(conn, table, TEST_AUTH_USER)["sheet"])
    assert kept["appearance"] == "Cabelo curto agora"


def test_joining_with_someone_elses_hero_is_refused_and_does_not_join(client, tmp_path):
    adv, hero = _voiced_hero(client, tmp_path)
    ana, bia = _user("Ana"), _user("Bia")
    table, code = _table_of(client, ana, adv["scenario_id"])
    for body in ({"code": code, "hero_id": hero["id"]}, {"code": code, "hero_id": "nao-existe"}):
        refused = client.post("/api/coop/join", json=body, headers=bia)
        assert refused.status_code == 404 and "Herói" in refused.json()["error"]["message"]
    # Nada mudou: Bia não entrou, não ganhou personagem e a mesa não registrou a entrada.
    assert client.get(f"/api/adventures/{table}", headers=bia).status_code == 404
    with db.session() as conn:
        assert db.adventure_participants(conn, db.get_adventure(conn, table)) == ["Ana"]
        assert db.player_character(conn, table, "Bia") is None
        assert conn.execute(
            "SELECT COUNT(*) FROM world_events WHERE adventure_id=? AND type='sharing_changed'",
            (table,)).fetchone()[0] == 0
    # Sem herói ela entra normalmente e cria o personagem depois.
    plain = client.post("/api/coop/join", json={"code": code}, headers=bia)
    assert plain.json() == {"adventure_id": table, "joined": True, "needs_character": True}
    # A mesma recusa vale na mesa aberta.
    client.put(f"/api/coop/open/{table}", json={"open": True}, headers=ana)
    cai = _user("Cai")
    assert client.post(f"/api/coop/open/{table}/join", json={"hero_id": hero["id"]},
                       headers=cai).status_code == 404
    assert client.get(f"/api/adventures/{table}", headers=cai).status_code == 404


def test_hero_follows_the_seat_limit_and_the_level_rules_of_the_table(client, tmp_path):
    adv, hero = _voiced_hero(client, tmp_path, level=4)
    ana = _user("Ana")
    # Mundo que para no nível 2, com o anfitrião deixando trazer nível e itens.
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Vila Baixa", opening_text="x", owner="Ana")
        db.set_scenario_world(conn, scenario["id"], {
            "rules": "d20", "level_progression": {"max_level": 2}})
    capped, code = _table_of(client, ana, scenario["id"])
    _user("Bia")
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, capped))
        sim["hero_carry"] = True
        db.set_sim_state(conn, capped, sim)
        db.share_adventure(conn, capped, "Bia")
    assert client.get(f"/api/coop/join/{code}").json()["hero_carry"] is True
    # Mesa cheia: nem com herói.
    client.patch(f"/api/adventures/{capped}/coop", json={"max_seats": 2}, headers=ana)
    preview = client.get(f"/api/coop/join/{code}").json()
    assert preview["full"] is True and preview["players"] == 2 and preview["max_seats"] == 2
    full = client.post("/api/coop/join", json={"code": code, "hero_id": hero["id"]})
    assert full.status_code == 409 and full.json()["error"]["code"] == "table_full"
    with db.session() as conn:
        assert db.player_character(conn, capped, TEST_AUTH_USER) is None
    client.patch(f"/api/adventures/{capped}/coop", json={"max_seats": 3}, headers=ana)
    joined = client.post("/api/coop/join", json={"code": code, "hero_id": hero["id"]})
    assert joined.status_code == 200, joined.text
    assert joined.json()["hero"] == {"applied": True, "name": "Iara", "carried": True, "message": ""}
    actor = _actor(capped)
    assert actor["level"] == 2                                   # o teto do mundo vale
    assert {(item["name"], item["qty"]) for item in actor["inventory"]} == {("Remo", 1), ("Moeda antiga", 3)}

    # Mundo que só aceita os personagens prontos dele: o herói é recusado e a entrada não acontece.
    with db.session() as conn:
        closed = db.insert_scenario(conn, title="Só prontos", opening_text="x", owner="Ana")
        db.set_scenario_world(conn, closed["id"], {
            "rules": "d20", "character_creation": {"custom_allowed": False},
            "premade_characters": [{"name": "Dona Zefa", "description": "Parteira."}]})
    strict, strict_code = _table_of(client, ana, closed["id"])
    assert client.get(f"/api/coop/join/{strict_code}").json()["heroes_allowed"] is False
    refused = client.post("/api/coop/join", json={"code": strict_code, "hero_id": hero["id"]})
    assert refused.status_code == 400 and refused.json()["error"]["code"] == "premade_required"
    assert client.get(f"/api/adventures/{strict}").status_code == 404
    assert client.get("/api/coop/join/ZZZZ9999").status_code == 404


def test_open_table_takes_a_hero_and_respects_the_seat_limit(client, tmp_path):
    adv, hero = _voiced_hero(client, tmp_path)
    ana = _user("Ana")
    table, _code = _table_of(client, ana, adv["scenario_id"])
    assert client.put(f"/api/coop/open/{table}", json={"open": True}, headers=ana).status_code == 200
    joined = client.post(f"/api/coop/open/{table}/join", json={"hero_id": hero["id"]})
    assert joined.status_code == 200, joined.text
    assert joined.json() == {
        "adventure_id": table, "joined": True, "needs_character": False,
        "hero": {"applied": True, "name": "Iara", "carried": False, "message": ""}}
    with db.session() as conn:
        card = db.player_character(conn, table, TEST_AUTH_USER)
    assert card["title"] == "Iara" and card["voice"] == hero["voice"]
    assert json.loads(card["sheet"])["class"] == "Barqueira"
    # A mesa aberta passa a respeitar o limite de lugares, como o convite.
    client.patch(f"/api/adventures/{table}/coop", json={"max_seats": 2}, headers=ana)
    bia = _user("Bia")
    full = client.post(f"/api/coop/open/{table}/join", headers=bia)
    assert full.status_code == 409 and full.json()["error"]["code"] == "table_full"
    assert client.get(f"/api/adventures/{table}", headers=bia).status_code == 404
    # Quem já está dentro reentra sem esbarrar no limite.
    assert client.post(f"/api/coop/open/{table}/join").json()["joined"] is False


# --------------------------------------------------------------- voz do herói
def test_hero_voice_is_edited_in_my_heroes_and_travels_to_the_next_adventure(client, tmp_path):
    from app import settings_store
    adv = _played_adventure(client, tmp_path)
    hero = _save(client, adv["id"])
    assert hero["voice"] == ""
    with db.session() as conn:
        first, second = settings_store.effective_voice_settings(conn)["voices"][:2]
        db.insert_cloned_voice(conn, voice_id="cv_minha", name="Minha", ref_text="a", rvq=b"a",
                               sample_seconds=1, owner=TEST_AUTH_USER)
        db.insert_cloned_voice(conn, voice_id="cv_da_ana", name="Da Ana", ref_text="a", rvq=b"a",
                               sample_seconds=1, owner="Ana")
    url = f"/api/heroes/{hero['id']}"
    assert client.patch(url, json={"voice": first}).json()["voice"] == first
    # Editar outro campo não mexe na voz; trocar e tirar funcionam.
    assert client.patch(url, json={"name": "Iara do Cais"}).json()["voice"] == first
    assert client.patch(url, json={"voice": second}).json()["voice"] == second
    assert client.patch(url, json={"voice": "cv_minha"}).json()["voice"] == "cv_minha"
    # Voz clonada de outra conta e voz que não existe são recusadas; a atual fica.
    for bad in ("cv_da_ana", "voz-que-nao-existe"):
        refused = client.patch(url, json={"voice": bad})
        assert refused.status_code == 422 and refused.json()["error"]["code"] == "invalid_voice"
    listed = client.get("/api/heroes").json()["heroes"][0]
    assert listed["voice"] == "cv_minha" and listed["name"] == "Iara do Cais"

    # A voz escolhida vai com o herói para a próxima aventura.
    made = client.post("/api/adventures", json={"scenario_id": adv["scenario_id"], "hero_id": hero["id"]})
    assert made.status_code == 201, made.text
    with db.session() as conn:
        assert db.player_character(conn, made.json()["id"], TEST_AUTH_USER)["voice"] == "cv_minha"
    # Sem voz: o personagem nasce sem voz própria.
    assert client.patch(url, json={"voice": ""}).json()["voice"] == ""
    again = client.post("/api/adventures", json={"scenario_id": adv["scenario_id"], "hero_id": hero["id"]})
    with db.session() as conn:
        assert not db.player_character(conn, again.json()["id"], TEST_AUTH_USER)["voice"]
    # Ninguém edita a voz do herói de outra conta.
    ana = _user("Ana")
    assert client.patch(url, json={"voice": first}, headers=ana).status_code == 404

