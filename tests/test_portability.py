"""Pacote nativo: salvar, restaurar numa instalação vazia e duplicar em ramo isolado."""

from __future__ import annotations

import hashlib
import io
import json
import zipfile

import pytest

from app import auth as auth_core
from app import db, portability, users, voyage_creator
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER

PNG = b"\x89PNG\r\n\x1a\n" + b"pixels-" * 50


def _entities():
    def entity(kind, **fields):
        return {"components": {kind: fields}}
    return {
        "hero": entity("PremadeCharacter", name="Brisa", description="Barqueira"),
        "start": entity("StoryStart", name="Cais", storyStart="Duas Luz esperam no porto."),
        "luz-pilota": entity("NPC", name="Luz", description="pilota"),
        "luz-guarda": entity("NPC", name="Luz", description="guarda"),
        "tome": entity("NPC", name="Tomé", description="mestre do cais"),
        "ring": entity("ItemDefinition", name="Sinete", value=12, slot="anel"),
        "quest": entity("Quest", name="O selo do cais", status="available", xp=40),
    }


@pytest.fixture()
def storage(tmp_path, monkeypatch):
    images = tmp_path / "images"
    refs = tmp_path / "references"
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(refs))
    return images, refs


def _set_storage(images):
    with db.session() as conn:
        db.set_setting(conn, "image.storage_dir", json.dumps(str(images)))


def _story(client, monkeypatch, images, refs, *, title, gold):
    """Aventura jogada: mundo Voyage com dois homônimos, missão, compra, memórias,
    retrato, foto de referência, voz clonada, embedding e um segundo jogador."""
    monkeypatch.setattr(voyage_creator, "fetch",
                        lambda *a: {"world": {"title": title, "initialGameState": {"entities": _entities()}}})
    res = client.post(f"/api/scenarios/creator/voyage/worlds/{title}/import", headers={"X-Voyage-Key": "t"})
    assert res.status_code == 201, res.text
    sid = res.json()["id"]
    cfg = client.get(f"/api/scenarios/{sid}/world").json()["config"]
    cfg["quests"][0]["delivery"] = {"item": "Sinete", "npc": "Tomé", "gold": 16}
    cfg["shops"] = [{"name": "Noa", "gold": 20, "stock": [{"name": "Sinete", "qty": 1, "price": 12}]}]
    assert client.put(f"/api/scenarios/{sid}/world", json={"config": cfg}).status_code == 200
    res = client.post("/api/adventures", json={"scenario_id": sid, "premade_name": "Brisa", "start_id": "start"})
    assert res.status_code == 201, res.text
    aid = res.json()["id"]
    sim = f"/api/adventures/{aid}/sim"
    quest_id = cfg["quests"][0]["id"]
    accepted = client.post(sim + "/action", json={"kind": "accept_quest", "target": "Tomé",
                                                  "quest_id": quest_id})
    assert accepted.is_success, accepted.text
    assert client.put(sim + "/actor", json={"gold": gold}).is_success
    assert client.post(sim + "/action", json={"kind": "buy", "target": "Noa", "item": "Sinete",
                                              "gold": 12}).is_success

    with db.session() as conn:
        cards = [c for c in db.list_cards(conn, aid) if c["title"] == "Luz"]
        assert len(cards) == 2
        by_role = {c["entry"]: c for c in cards}
        pilota, guarda = by_role["pilota"], by_role["guarda"]
        assert json.loads(pilota["sheet"])["voyage_id"] == "luz-pilota"
        db.insert_action(conn, aid, 1, "do", "Você cumprimenta as duas Luz.", actor=TEST_AUTH_USER)
        db.insert_action(conn, aid, 2, "say", "Bia acena.", actor="bia")
        db.insert_action(conn, aid, 3, "continue", f"{title}: a pilota sorri, a guarda vigia.")
        db.insert_npc_memory(conn, adventure_id=aid, card_id=pilota["id"], kind="event",
                             text="A pilota lembra do sinete.", mood="alegre")
        db.insert_npc_memory(conn, adventure_id=aid, card_id=guarda["id"], kind="event",
                             text="A guarda desconfia de Brisa.", mood="tensa")
        db.insert_memory(conn, aid, "Resumo: o cais", 1, 3, embedding=b"\x01\x02\x03\x04",
                         embedding_model="mini", embedding_dim=1)
        # Retrato da pilota em disco.
        image_id = db.new_id()
        folder = images / aid
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{image_id}.png").write_bytes(PNG + title.encode())
        db.insert_image(conn, adventure_id=aid, action_seq=-1, file_path=str(folder / f"{image_id}.png"),
                        image_id=image_id, kind="portrait", ref_id=pilota["id"])
        # Foto de referência da guarda (NPC fictício) e voz clonada do dono.
        refs.mkdir(parents=True, exist_ok=True)
        ref_bytes = PNG + b"ref" + title.encode()
        ref_path = refs / f"{guarda['id']}-{hashlib.sha256(ref_bytes).hexdigest()[:12]}.png"
        ref_path.write_bytes(ref_bytes)
        sheet = json.loads(guarda["sheet"])
        sheet["reference"] = {"image_path": str(ref_path), "images": [{"image_path": str(ref_path)}]}
        voice_id = "cv_" + hashlib.sha256(title.encode()).hexdigest()[:8]
        db.insert_cloned_voice(conn, voice_id=voice_id, name=f"Voz {title}", ref_text="olá",
                               rvq=b"rvq-" + title.encode(), sample_seconds=3.0, owner=TEST_AUTH_USER)
        db.update_card(conn, aid, guarda["id"], {"sheet": json.dumps(sheet), "voice": voice_id})
        conn.execute("UPDATE story_cards SET portrait_image_id=?, portrait_anchor_id=? WHERE id=?",
                     (image_id, image_id, pilota["id"]))
        if users.get_user(conn, "bia") is None:
            users.create_user(conn, "bia", "senha-bem-longa-123")
        db.share_adventure(conn, aid, "bia")
    return aid


def _snapshot(aid):
    """Estado comparável entre instalações (sem ids, com vínculos resolvidos por papel)."""
    with db.session() as conn:
        adv = db.get_adventure(conn, aid)
        cards = db.list_cards(conn, aid)
        role = {c["id"]: (c["title"], c["entry"]) for c in cards}
        npc = sorted((role[m["card_id"]], m["text"], m["mood"]) for m in db.list_npc_memories(conn, aid))
        actions = [(a["seq"], a["type"], a["text"]) for a in db.list_actions(conn, aid)]
        portraits = {role[c["id"]]: bool(c.get("portrait_image_id")) for c in cards}
        mem = [dict(r) for r in conn.execute(
            "SELECT text, seq_start, seq_end, embedding, embedding_model FROM memories WHERE adventure_id=?",
            (aid,))]
        events = conn.execute("SELECT COUNT(*) FROM world_events WHERE adventure_id=?", (aid,)).fetchone()[0]
    sim = adv["sim_state"]
    return {"title": adv["title"], "npc": npc, "actions": actions, "portraits": portraits,
            "memories": mem, "events": events,
            "actor_keys": sorted((sim.get("actors") or {}).keys()),
            "quests": [(q["title"], q["status"]) for q in sim.get("quests") or []],
            "cards": sorted((c["title"], c["entry"], c["type"]) for c in cards)}


def test_round_trip_two_stories_into_empty_install(client, monkeypatch, tmp_path, storage):
    images, refs = storage
    _set_storage(images)
    a = _story(client, monkeypatch, images, refs, title="Cais", gold=40)
    b = _story(client, monkeypatch, images, refs, title="Farol", gold=25)
    before = {aid: _snapshot(aid) for aid in (a, b)}
    with db.session() as conn:
        gold = {aid: db.get_adventure(conn, aid)["sim_state"]["actors"][TEST_AUTH_USER]["resources"]["gold"]
                for aid in (a, b)}

    blobs = {}
    for aid in (a, b):
        res = client.get(f"/api/adventures/{aid}/package")
        assert res.status_code == 200, res.text
        assert ".aidl.zip" in res.headers["content-disposition"]
        blobs[aid] = res.content
        with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
            manifest = json.loads(zf.read("manifest.json"))
            state_text = zf.read("state.json").decode()
            assert manifest["format"] == portability.FORMAT and manifest["format_version"] == 1
            kinds = sorted(x["kind"] for x in manifest["assets"])
            assert kinds == ["image", "reference"]
            for entry in manifest["assets"]:
                assert hashlib.sha256(zf.read(entry["path"])).hexdigest() == entry["sha256"]
        # Sem contas: usernames viram apelidos; nada de hash de senha ou segredo.
        assert TEST_AUTH_USER not in state_text and "bia" not in state_text
        assert "password" not in state_text and TEST_AUTH_SECRET not in state_text
        assert portability.OWNER_ALIAS in state_text

    # Instalação vazia: outro banco, outra pasta de imagens e de referências, outro usuário.
    fresh = tmp_path / "fresh"
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(fresh / "fresh.db"))
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(fresh / "references"))
    db.init_db()
    _set_storage(fresh / "images")
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM adventures").fetchone()[0] == 0
    client.headers["Authorization"] = "Bearer " + auth_core.make_token("Rafa", TEST_AUTH_SECRET, ttl_h=1)

    restored = {}
    for aid in (a, b):
        res = client.post("/api/import/package",
                          files={"file": ("x.aidl.zip", blobs[aid], "application/zip")})
        assert res.status_code == 201, res.text
        report = res.json()
        assert report["native"] and report["counts"]["image_files"] == 1
        restored[aid] = report["id"]

    for aid, new in restored.items():
        after = _snapshot(new)
        old = before[aid]
        assert after["npc"] == old["npc"]
        assert after["actions"] == old["actions"]
        assert after["portraits"] == old["portraits"]
        assert after["memories"] == old["memories"]
        assert after["events"] == old["events"]
        assert after["quests"] == old["quests"]
        assert after["cards"] == old["cards"]
        # O corpo do jogador agora pertence a quem restaurou.
        assert "Rafa" in after["actor_keys"] and TEST_AUTH_USER not in after["actor_keys"]
        with db.session() as conn:
            adv = db.get_adventure(conn, new)
            assert adv["owner"] == "Rafa"
            assert adv["sim_state"]["actors"]["Rafa"]["resources"]["gold"] == gold[aid]
            assert adv["scenario_id"] is None  # o mundo de origem não existe aqui
            cards = {c["entry"]: c for c in db.list_cards(conn, new) if c["title"] == "Luz"}
            assert json.loads(cards["pilota"]["sheet"])["voyage_id"] == "luz-pilota"
            assert json.loads(cards["guarda"]["sheet"])["voyage_id"] == "luz-guarda"
            # Retrato servido pela rota, do arquivo novo.
            img = client.get(f"/api/images/{cards['pilota']['portrait_image_id']}")
            assert img.status_code == 200 and img.content.startswith(PNG)
            # Referência copiada para a pasta nova com o id novo da carta.
            ref = json.loads(cards["guarda"]["sheet"])["reference"]["image_path"]
            assert ref.startswith(str(fresh / "references")) and cards["guarda"]["id"] in ref
            # Voz clonada vem junto, agora de Rafa.
            voice = db.get_cloned_voice(conn, cards["guarda"]["voice"])
            assert voice and voice["owner"] == "Rafa"
            # O ator de outro jogador fica como apelido, sem virar conta local.
            actors = {r["text"]: r["actor"] for r in conn.execute(
                "SELECT text, actor FROM actions WHERE adventure_id=?", (new,))}
            assert actors["Você cumprimenta as duas Luz."] == "Rafa"
            assert actors["Bia acena."] == "_jogador2"
            assert not users.get_user(conn, "_jogador2")
    # As duas histórias não se misturam.
    assert _snapshot(restored[a])["actions"][-1][2].startswith("Cais")
    assert _snapshot(restored[b])["actions"][-1][2].startswith("Farol")
    # Restaurar de novo cria outra aventura, sem colisão de ids.
    again = client.post("/api/import/package", files={"file": ("x.zip", blobs[a], "application/zip")})
    assert again.status_code == 201 and again.json()["id"] not in restored.values()
    # O jogo continua: a ação de motor ainda roda na aventura restaurada.
    sim = f"/api/adventures/{restored[a]}/sim"
    assert client.get(sim).status_code == 200
    assert client.post(sim + "/action", json={"kind": "sell", "target": "Noa", "item": "Sinete"}).is_success


def test_duplicate_is_isolated_branch(client, monkeypatch, storage):
    images, refs = storage
    _set_storage(images)
    aid = _story(client, monkeypatch, images, refs, title="Cais", gold=40)
    before = _snapshot(aid)
    res = client.post(f"/api/adventures/{aid}/duplicate", json={})
    assert res.status_code == 201, res.text
    copy = res.json()["id"]
    assert res.json()["title"] == "Cais (cópia)"
    after = _snapshot(copy)
    for key in ("npc", "actions", "portraits", "memories", "events", "quests", "cards", "actor_keys"):
        assert after[key] == before[key], key

    with db.session() as conn:
        orig_cards = {c["entry"]: c for c in db.list_cards(conn, aid) if c["title"] == "Luz"}
        copy_cards = {c["entry"]: c for c in db.list_cards(conn, copy) if c["title"] == "Luz"}
        assert not set(c["id"] for c in orig_cards.values()) & set(c["id"] for c in copy_cards.values())
        orig_img = db.get_image(conn, orig_cards["pilota"]["portrait_image_id"])
        copy_img = db.get_image(conn, copy_cards["pilota"]["portrait_image_id"])
        assert orig_img["file_path"] != copy_img["file_path"]
        # Mesma instalação: reaproveita o clone de voz do mesmo dono.
        assert copy_cards["guarda"]["voice"] == orig_cards["guarda"]["voice"]
        # Mexer no ramo: renomear um homônimo, nova memória, gastar ouro.
        db.update_card(conn, copy, copy_cards["guarda"]["id"], {"title": "Luz Guarda"})
        db.insert_npc_memory(conn, adventure_id=copy, card_id=copy_cards["pilota"]["id"],
                             kind="event", text="Só no ramo.")
    sim = f"/api/adventures/{copy}/sim"
    assert client.post(sim + "/action", json={"kind": "sell", "target": "Noa", "item": "Sinete"}).is_success
    # Apagar a cópia não toca a original nem os arquivos dela.
    assert client.delete(f"/api/adventures/{copy}").status_code in (200, 204)
    assert _snapshot(aid) == before
    with db.session() as conn:
        path = db.get_image(conn, orig_cards["pilota"]["portrait_image_id"])["file_path"]
    assert client.get(f"/api/images/{orig_cards['pilota']['portrait_image_id']}").status_code == 200, path


def test_only_owner_can_package_or_duplicate(client, monkeypatch, storage):
    images, refs = storage
    _set_storage(images)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Alheia", owner="outra")
    for method, url in (("get", f"/api/adventures/{adv['id']}/package"),
                        ("post", f"/api/adventures/{adv['id']}/duplicate")):
        res = getattr(client, method)(url)
        assert res.status_code in (403, 404), res.text


def test_private_identity_photos_and_foreign_voice_stay_out(client, storage):
    images, refs = storage
    _set_storage(images)
    refs.mkdir(parents=True, exist_ok=True)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Real", owner=TEST_AUTH_USER)
        card = db.insert_card(conn, adv["id"], title="Pessoa", type="character")
        blob = PNG + b"rosto"
        path = refs / f"{card['id']}-{hashlib.sha256(blob).hexdigest()[:12]}.png"
        path.write_bytes(blob)
        db.insert_cloned_voice(conn, voice_id="cv_alheia1", name="Alheia", ref_text="oi",
                               rvq=b"x", sample_seconds=1, owner="outra")
        sheet = {"real_person": True, "reference": {"image_path": str(path)},
                 "likeness": {"reference_image_path": str(path)}}
        db.update_card(conn, adv["id"], card["id"], {"sheet": json.dumps(sheet), "voice": "cv_alheia1"})
    res = client.get(f"/api/adventures/{adv['id']}/package")
    assert res.status_code == 200
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        state = json.loads(zf.read("state.json"))
    assert manifest["assets"] == [] and state["voices"] == []
    reasons = sorted((o["kind"], o["reason"]) for o in manifest["omitted"])
    assert ("reference", "private_identity") in reasons and ("voice", "private_identity") in reasons
    card_row = state["tables"]["story_cards"][0]
    assert str(path) not in card_row["sheet"] and card_row["voice"] == ""


def test_legacy_ai_dungeon_zip_still_works_on_both_routes(client):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Clássica", owner=TEST_AUTH_USER)
        db.insert_action(conn, adv["id"], 0, "start", "Era uma vez.")
    legacy = client.get(f"/api/adventures/{adv['id']}/export").content
    with zipfile.ZipFile(io.BytesIO(legacy)) as zf:
        assert sorted(zf.namelist()) == ["actions-001.json", "metadata.json"]
    for url in ("/api/import/aidungeon", "/api/import/package"):
        res = client.post(url, files={"file": ("b.zip", legacy, "application/zip")})
        assert res.status_code == 201, res.text
        assert not res.json().get("native") and res.json()["actions_imported"] == 1


def _package(manifest_patch=None, state_patch=None, extra=None):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Mínima", owner=TEST_AUTH_USER)
        db.insert_action(conn, adv["id"], 0, "start", "Começo.")
    bundle = portability.build_bundle(adv["id"], recipient=TEST_AUTH_USER)
    if manifest_patch:
        manifest_patch(bundle["manifest"])
    if state_patch:
        state_patch(bundle["state"])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps(bundle["manifest"]))
        zf.writestr("state.json", json.dumps(bundle["state"]))
        for name, data in (extra or {}).items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_newer_format_is_refused_with_clear_code(client):
    blob = _package(manifest_patch=lambda m: m.update(format_version=99))
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 400 and res.json()["error"]["code"] == "package_too_new"


def test_schema_drift_unknown_columns_ignored_missing_columns_defaulted(client):
    def drift(state):
        state["adventure"]["coluna_do_futuro"] = "x"
        state["adventure"].pop("dm_mode", None)  # pacote antigo sem a coluna
        state["tables"]["actions"][0]["campo_novo"] = 1
        state["tables"]["tabela_nova"] = [{"a": 1}]
    blob = _package(manifest_patch=lambda m: m.update(app_schema=999), state_patch=drift)
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 201, res.text
    text = " ".join(res.json()["warnings"])
    assert "adventures.coluna_do_futuro" in text and "actions.campo_novo" in text
    assert "tabela_nova" in text and "instalação mais nova" in text
    with db.session() as conn:
        assert db.get_adventure(conn, res.json()["id"])["dm_mode"] in (0, False)


def test_tampered_or_unsafe_assets_are_refused(client):
    def fake_asset(m):
        m["assets"] = [{"path": "assets/images/" + "0" * 64 + ".png", "sha256": "0" * 64,
                        "bytes": 3, "media_type": "image/png", "kind": "image"}]

    def point(state):
        state["image_assets"] = {}
    blob = _package(manifest_patch=fake_asset, state_patch=point,
                    extra={"assets/images/" + "0" * 64 + ".png": b"abc"})
    # Asset declarado mas sem imagem que o use: ainda assim o sha é conferido ao usar.
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 201  # não usado → não copiado

    def bad_path(m):
        m["assets"] = [{"path": "../../etc/passwd", "sha256": "0" * 64}]
    blob = _package(manifest_patch=bad_path)
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 400 and res.json()["error"]["code"] == "invalid_package"


def test_corrupted_image_asset_rolls_back_everything(client, storage):
    images, _refs = storage
    _set_storage(images)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Imagem", owner=TEST_AUTH_USER)
        folder = images / adv["id"]
        folder.mkdir(parents=True)
        iid = db.new_id()
        (folder / f"{iid}.png").write_bytes(PNG)
        db.insert_image(conn, adventure_id=adv["id"], action_seq=0, file_path=str(folder / f"{iid}.png"),
                        image_id=iid)
    blob = client.get(f"/api/adventures/{adv['id']}/package").content
    src = zipfile.ZipFile(io.BytesIO(blob))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for info in src.infolist():
            data = src.read(info)
            zf.writestr(info.filename, data + b"!" if info.filename.startswith("assets/") else data)
    with db.session() as conn:
        count = conn.execute("SELECT COUNT(*) FROM adventures").fetchone()[0]
    res = client.post("/api/import/package", files={"file": ("p.zip", out.getvalue(), "application/zip")})
    assert res.status_code == 400 and "sha256" in res.json()["error"]["message"]
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM adventures").fetchone()[0] == count
    assert sorted(p.parent.name for p in images.rglob("*.png")) == [adv["id"]]


def test_size_limits(client, monkeypatch):
    monkeypatch.setitem(portability.LIMITS, "max_package_bytes", 100)
    blob = _package()
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 413 and res.json()["error"]["code"] == "package_limit"
    monkeypatch.setitem(portability.LIMITS, "max_package_bytes", 10 ** 9)
    monkeypatch.setitem(portability.LIMITS, "max_state_bytes", 10)
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 413


def test_undo_after_restore_does_not_use_foreign_rowids(client):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Desfazer", owner=TEST_AUTH_USER)
        db.insert_action(conn, adv["id"], 0, "start", "Começo.")
        db.insert_action(conn, adv["id"], 1, "do", "Ando.")
        cont = db.insert_action(conn, adv["id"], 2, "continue", "Você anda.")
        db.merge_action_rules(conn, cont["id"], {"world_undo": {"memory_rowid": 9999}, "quality_flags": []})
    res = client.post(f"/api/adventures/{adv['id']}/duplicate", json={"title": "Ramo"})
    assert res.status_code == 201
    with db.session() as conn:
        rules = [db.get_action_rules(conn, a["id"]) for a in db.list_actions(conn, res.json()["id"])]
    assert all("world_undo" not in (r or {}) for r in rules)
    assert any("quality_flags" in (r or {}) for r in rules)
    assert client.post(f"/api/adventures/{res.json()['id']}/undo").status_code < 500


# ------------------------------------------------- integridade e privacidade
def _private_card(conn, aid, refs, *, title="Pessoa", owner=TEST_AUTH_USER, tamper=False):
    """Carta de identidade privada com foto validada (nome = id + sha12) e voz do dono."""
    card = db.insert_card(conn, aid, title=title, type="character")
    blob = PNG + b"rosto-" + title.encode()
    refs.mkdir(parents=True, exist_ok=True)
    path = refs / f"{card['id']}-{hashlib.sha256(blob).hexdigest()[:12]}.png"
    path.write_bytes(blob + (b"trocado" if tamper else b""))
    voice = "cv_" + hashlib.sha256((owner + title).encode()).hexdigest()[:8]
    db.insert_cloned_voice(conn, voice_id=voice, name=f"Voz {title}", ref_text="oi",
                           rvq=b"rvq-" + title.encode(), sample_seconds=2, owner=owner)
    sheet = {"catalog_identity_kind": "private", "real_person": True,
             "reference": {"image_path": str(path), "images": [{"image_path": str(path)}]},
             "likeness": {"reference_image_path": str(path), "verified_by_user": True}}
    db.update_card(conn, aid, card["id"], {"sheet": json.dumps(sheet), "voice": voice})
    return card, path, voice


def _copy_card(aid, title="Pessoa"):
    with db.session() as conn:
        return next(c for c in db.list_cards(conn, aid) if c["title"] == title)


def test_owner_duplicate_keeps_private_photo_and_voice(client, storage):
    images, refs = storage
    _set_storage(images)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Minha", owner=TEST_AUTH_USER)
        card, path, voice = _private_card(conn, adv["id"], refs)
    res = client.post(f"/api/adventures/{adv['id']}/duplicate", json={})
    assert res.status_code == 201, res.text
    copy = _copy_card(res.json()["id"])
    sheet = json.loads(copy["sheet"])
    photo = sheet["reference"]["image_path"]
    assert photo and photo != str(path) and copy["id"] in photo
    assert sheet["likeness"]["reference_image_path"] == photo
    with open(photo, "rb") as fh:
        assert fh.read() == path.read_bytes()
    assert copy["voice"] == voice
    # O pacote portátil da mesma aventura continua sem a foto e sem a voz.
    with zipfile.ZipFile(io.BytesIO(client.get(f"/api/adventures/{adv['id']}/package").content)) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        state_text = zf.read("state.json").decode()
    assert manifest["assets"] == [] and str(path) not in state_text and voice not in state_text
    assert {("reference", "private_identity"), ("voice", "private_identity")} <= {
        (o["kind"], o["reason"]) for o in manifest["omitted"]}


def test_copy_for_other_admin_does_not_transfer_private_media_or_voice(client, storage):
    images, refs = storage
    _set_storage(images)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Do tester", owner=TEST_AUTH_USER)
        _card, path, voice = _private_card(conn, adv["id"], refs)
        # Carta fictícia com voz do dono: a voz também não vai para outra conta.
        ficticia = db.insert_card(conn, adv["id"], title="Barqueira", type="character")
        db.update_card(conn, adv["id"], ficticia["id"], {"voice": voice})
    token = auth_core.make_token("Caio", TEST_AUTH_SECRET, ttl_h=1)
    package = client.get(f"/api/adventures/{adv['id']}/package", headers={"Authorization": "Bearer " + token})
    assert package.status_code == 200
    with zipfile.ZipFile(io.BytesIO(package.content)) as zf:
        assert json.loads(zf.read("state.json"))["voices"] == []
    report = portability.duplicate(adv["id"], user="Caio")
    copy = _copy_card(report["id"])
    assert str(path) not in copy["sheet"] and copy["voice"] == ""
    assert _copy_card(report["id"], "Barqueira")["voice"] == ""
    with db.session() as conn:
        assert not [v for v in db.list_cloned_voices(conn, owner="Caio")]
    assert sorted(p.name for p in refs.iterdir()) == [path.name]


def test_tampered_reference_photo_is_not_kept_even_for_owner(client, storage):
    images, refs = storage
    _set_storage(images)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Trocada", owner=TEST_AUTH_USER)
        _card, path, _voice = _private_card(conn, adv["id"], refs, tamper=True)
    res = client.post(f"/api/adventures/{adv['id']}/duplicate", json={})
    assert res.status_code == 201, res.text
    sheet = json.loads(_copy_card(res.json()["id"])["sheet"])
    assert not sheet["reference"].get("image_path") and sheet["reference"]["images"] == []
    assert not sheet["likeness"]["reference_image_path"]


def test_export_omits_undo_history_and_disk_paths(client, storage):
    images, refs = storage
    _set_storage(images)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Sem desfazer", owner=TEST_AUTH_USER)
        db.insert_action(conn, adv["id"], 0, "start", "Começo.")
        cont = db.insert_action(conn, adv["id"], 1, "continue", "Segue.")
        db.merge_action_rules(conn, cont["id"], {"world_undo": {"memory_rowid": 9999}, "quality_flags": ["ok"]})
        folder = images / adv["id"]
        folder.mkdir(parents=True)
        iid = db.new_id()
        (folder / f"{iid}.png").write_bytes(PNG)
        db.insert_image(conn, adventure_id=adv["id"], action_seq=0, file_path=str(folder / f"{iid}.png"),
                        image_id=iid)
        card = db.insert_card(conn, adv["id"], title="Guarda", type="character")
        blob = PNG + b"guarda"
        refs.mkdir(parents=True, exist_ok=True)
        ref = refs / f"{card['id']}-{hashlib.sha256(blob).hexdigest()[:12]}.png"
        ref.write_bytes(blob)
        db.update_card(conn, adv["id"], card["id"], {"sheet": json.dumps({"reference": {"image_path": str(ref)}})})
    blob_zip = client.get(f"/api/adventures/{adv['id']}/package").content
    with zipfile.ZipFile(io.BytesIO(blob_zip)) as zf:
        state_text = zf.read("state.json").decode()
        manifest = json.loads(zf.read("manifest.json"))
    assert "world_undo" not in state_text and "9999" not in state_text and "quality_flags" in state_text
    assert str(images) not in state_text and str(refs) not in state_text
    assert sorted(a["kind"] for a in manifest["assets"]) == ["image", "reference"]
    # E o pacote ainda restaura a foto na carta nova.
    res = client.post("/api/import/package", files={"file": ("p.zip", blob_zip, "application/zip")})
    assert res.status_code == 201, res.text
    guarda = _copy_card(res.json()["id"], "Guarda")
    photo = json.loads(guarda["sheet"])["reference"]["image_path"]
    assert guarda["id"] in photo and open(photo, "rb").read() == blob


T = "2026-01-01T00:00:00Z"


def _foreign_world(refs, images):
    """Outra campanha de outro jogador: carta, imagem, foto, cenário privado e mod privado."""
    with db.session() as conn:
        other = db.insert_adventure(conn, title="Alheia", owner="outra")
        card = db.insert_card(conn, other["id"], title="Segredo", type="character")
        folder = images / other["id"]
        folder.mkdir(parents=True, exist_ok=True)
        iid = db.new_id()
        (folder / f"{iid}.png").write_bytes(PNG + b"alheia")
        db.insert_image(conn, adventure_id=other["id"], action_seq=0, file_path=str(folder / f"{iid}.png"),
                        image_id=iid, kind="portrait", ref_id=card["id"])
        refs.mkdir(parents=True, exist_ok=True)
        ref = refs / f"{card['id']}-{hashlib.sha256(b'x').hexdigest()[:12]}.png"
        ref.write_bytes(PNG + b"rosto-alheio")
        scenario = db.insert_scenario(conn, title="Privado", owner="outra")
        mod_id, version_id = db.new_id(), db.new_id()
        conn.execute("INSERT INTO mods(id, owner, title, visibility) VALUES(?,?,?,?)",
                     (mod_id, "outra", "Mod privado", "private"))
        conn.execute("INSERT INTO mod_versions(id, mod_id, version, content_hash, package_json, created_at)"
                     " VALUES(?,?,?,?,?,?)", (version_id, mod_id, 1, "h", "{}", db.utcnow()))
    return {"adv": other["id"], "card": card["id"], "image": iid, "ref": ref,
            "scenario": scenario["id"], "mod_version": version_id,
            "image_bytes": (folder / f"{iid}.png").read_bytes()}


def test_restore_does_not_link_rows_files_or_sources_of_other_campaigns(client, storage):
    images, refs = storage
    _set_storage(images)
    foreign = _foreign_world(refs, images)

    def hostile(state):
        adv = state["adventure"]
        adv["scenario_id"] = foreign["scenario"]
        adv["ui_state"] = json.dumps({"focus": foreign["card"], "bg": foreign["image"]})
        card_id, image_id = "a" * 32, "b" * 32
        state["tables"]["story_cards"] = [{"created_at": T, "updated_at": T,
            "id": card_id, "adventure_id": adv["id"], "title": "Isca", "type": "character",
            "portrait_image_id": foreign["image"], "portrait_anchor_id": image_id,
            "origin_mod_version_id": foreign["mod_version"],
            "sheet": json.dumps({"reference": {"image_path": str(foreign["ref"]),
                                               "turnaround": {"view_image_ids": [foreign["image"]]}},
                                 "likeness": {"reference_image_path": str(foreign["ref"])}})}]
        state["tables"]["images"] = [{"id": image_id, "adventure_id": adv["id"], "action_seq": 0,
                                      "file_path": str(images / foreign["adv"] / f"{foreign['image']}.png"),
                                      "kind": "portrait", "ref_id": foreign["card"], "created_at": T,
                                      "source_image_id": foreign["image"], "reused_from": foreign["image"]}]
        state["image_assets"] = {}
        state["reference_assets"] = {}
        state["tables"]["npc_memories"] = [
            {"id": "c" * 32, "card_id": foreign["card"], "kind": "event", "text": "alheia", "created_at": T},
            {"id": "d" * 32, "card_id": card_id, "kind": "event", "text": "minha", "created_at": T}]
        state["tables"]["location_links"] = [{"id": "e" * 32, "from_card_id": card_id,
                                              "to_card_id": foreign["card"], "created_at": T}]
        state["tables"]["map_state"] = [{"current_card_id": foreign["card"], "updated_at": T}]
        state["tables"]["location_images"] = [{"id": "f" * 32, "card_id": card_id,
                                               "image_id": foreign["image"], "state_key": "dia", "created_at": T}]
        state["tables"]["adventure_mods"] = [{"mod_version_id": foreign["mod_version"], "enabled": 1}]
        state["tables"]["character_catalog_instances"] = [{"catalog_id": foreign["card"], "card_id": card_id}]

    blob = _package(state_patch=hostile)
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 201, res.text
    new = res.json()["id"]
    with db.session() as conn:
        adv = db.get_adventure(conn, new)
        assert adv["scenario_id"] is None
        assert foreign["card"] not in json.dumps(adv["ui_state"]) and foreign["image"] not in json.dumps(adv["ui_state"])
        (card,) = db.list_cards(conn, new)
        assert foreign["image"] not in json.dumps(card) and str(foreign["ref"]) not in card["sheet"]
        assert card["portrait_anchor_id"] and card["portrait_image_id"] == ""
        assert card.get("origin_mod_version_id") in (None, "")
        image = db.get_image(conn, card["portrait_anchor_id"])
        assert image["file_path"] == "" and image["ref_id"] == "" and image["source_image_id"] == ""
        assert [m["text"] for m in db.list_npc_memories(conn, new)] == ["minha"]
        for table in ("location_links", "location_images", "adventure_mods", "character_catalog_instances"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE adventure_id=?", (new,)).fetchone()[0] == 0
        assert conn.execute("SELECT current_card_id FROM map_state WHERE adventure_id=?",
                            (new,)).fetchone()[0] is None
        # A campanha alheia e os arquivos dela ficam intactos.
        assert db.get_image(conn, foreign["image"])["adventure_id"] == foreign["adv"]
    assert (images / foreign["adv"] / f"{foreign['image']}.png").read_bytes() == foreign["image_bytes"]
    assert foreign["ref"].read_bytes() == PNG + b"rosto-alheio"


@pytest.mark.parametrize("bad", ["../../etc", "", "dup"])
def test_invalid_or_repeated_row_ids_are_refused(client, bad):
    def patch(state):
        adv_id = state["adventure"]["id"]
        cards = [{"id": "a" * 32 if bad == "dup" else bad, "adventure_id": adv_id, "title": "X"}]
        if bad == "dup":
            cards.append(dict(cards[0]))
        state["tables"]["story_cards"] = cards
    res = client.post("/api/import/package",
                      files={"file": ("p.zip", _package(state_patch=patch), "application/zip")})
    assert res.status_code == 400 and res.json()["error"]["code"] == "invalid_package"


def test_reference_asset_must_be_photo_of_the_same_card(client, storage):
    images, refs = storage
    _set_storage(images)
    data = PNG + b"pacote"
    sha = hashlib.sha256(data).hexdigest()
    image_asset = f"assets/images/{sha}.png"

    def patch_manifest(m):
        m["assets"] = [{"path": image_asset, "sha256": sha, "bytes": len(data),
                        "media_type": "image/png", "kind": "image"}]

    def patch_state(state):
        state["tables"]["story_cards"] = [{"id": "a" * 32, "adventure_id": state["adventure"]["id"],
                                           "title": "Foto", "type": "character",
                                           "sheet": json.dumps({"reference": {"image_path": image_asset}})}]
        # Asset de imagem usado como foto de referência: não vale.
        state["reference_assets"] = {"a" * 32: {image_asset: image_asset}}
    blob = _package(manifest_patch=patch_manifest, state_patch=patch_state, extra={image_asset: data})
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 201, res.text
    card = _copy_card(res.json()["id"], "Foto")
    assert not json.loads(card["sheet"])["reference"].get("image_path")
    assert not refs.exists() or not list(refs.iterdir())


def test_character_studio_package_is_refused(client):
    blob = _package(state_patch=lambda s: s["adventure"].update(source="character_studio"))
    res = client.post("/api/import/package", files={"file": ("p.zip", blob, "application/zip")})
    assert res.status_code == 400 and res.json()["error"]["code"] == "not_portable"
