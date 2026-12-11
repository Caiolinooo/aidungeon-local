"""Pacote de campanha: mods instalados, o que eles sobrescreveram, edições e trilha própria."""

from __future__ import annotations

import io
import json
import wave
import zipfile

import pytest

from app import auth as auth_core
from app import db, edit_log, mods, users
from app.sim import state as sim_state, world
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER, make_adventure

_WORLD = {
    "items": [{"name": "Amuleto da maré", "category": "accessory", "description": "Concha num cordão."}],
    "narrator": "Fale como um velho marinheiro.",
    "death": {"permadeath": False, "respawn": {"local": "Cais", "custo": 10}},
}
_PACKAGE = {
    "cards": [{"key": "taverna", "title": "Taverna", "type": "location", "entry": "Cheiro de peixe."}],
    "patch": [
        {"target": {"type": "location", "title": "Portão"}, "set": {"entry": "O portão foi arrombado."}},
        {"target": {"section": "items", "title": "Amuleto da maré"}, "set": {"description": "Rachado."}},
        {"target": {"section": "death"}, "set": {"respawn.local": "Templo"}},
        {"target": {"section": "narrator"}, "set": {"append": "Sem piadas."}},
    ],
    "remove": [{"target": {"type": "character", "title": "Ferreiro"}}],
    "triggers": [{"id": "t1", "when": [{"fact": "turn", "value": 2}], "apply": [{"type": "xp", "amount": 5}]}],
}


def _wav(seconds: float = 0.05, tone: int = 0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(bytes([tone, 0]) * int(8000 * seconds))
    return buf.getvalue()


def _storage(path) -> None:
    with db.session() as conn:
        db.set_setting(conn, "image.storage_dir", json.dumps(str(path)))


def _as(client, username: str) -> None:
    client.headers["Authorization"] = "Bearer " + auth_core.make_token(username, TEST_AUTH_SECRET, ttl_h=1)


def _view(aid: str) -> dict:
    """O que um mod ou uma edição mexe, sem ids: comparável entre instalações."""
    with db.session() as conn:
        adv = db.get_adventure(conn, aid)
        cards = db.list_cards(conn, aid)
        title = {card["id"]: card["title"] for card in cards}
        links = sorted((title.get(row["from_card_id"]), title.get(row["to_card_id"])) for row in conn.execute(
            "SELECT from_card_id, to_card_id FROM location_links WHERE adventure_id=?", (aid,)))
        memories = sorted((title.get(row["card_id"]), row["text"]) for row in db.list_npc_memories(conn, aid))
    sim = adv["sim_state"]
    actor = next(iter((sim.get("actors") or {}).values()), {})
    return {
        "cards": sorted((card["title"], card["type"], card["entry"]) for card in cards),
        "links": links, "memories": memories, "world": sim.get("world"),
        "triggers": sorted(str(row.get("id") or "").rsplit(":", 1)[-1] for row in sim.get("triggers") or []),
        "gold": (actor.get("resources") or {}).get("gold"),
    }


def _campaign(client, images, *, visibility: str = "private") -> dict:
    """Campanha com mundo, um mod que altera e remove, edições pelos painéis e uma faixa própria."""
    _storage(images)
    aid = make_adventure(title="Porto", owner=TEST_AUTH_USER)["id"]
    with db.session() as conn:
        tower = db.insert_card(conn, aid, title="Torre", type="location", entry="torre")
        gate = db.insert_card(conn, aid, title="Portão", type="location", entry="portão fechado")
        smith = db.insert_card(conn, aid, title="Ferreiro", type="character", entry="Forja espadas.")
        conn.execute(
            "INSERT INTO location_links(id, adventure_id, from_card_id, to_card_id, travel_text, travel_cost,"
            " bidirectional, discovered, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (db.new_id(), aid, tower["id"], gate["id"], "escada", "0", 1, 1, db.utcnow()))
        db.insert_npc_memory(conn, adventure_id=aid, card_id=smith["id"], text="Viu o roubo.", kind="event")
        sim = sim_state.load(db.get_adventure(conn, aid))
        world.install(sim, json.loads(json.dumps(_WORLD)))
        db.set_sim_state(conn, aid, sim)
    assert client.put(f"/api/adventures/{aid}/sim/actor", json={"gold": 40}).is_success
    plain = _view(aid)

    made = client.post("/api/mods", json={"title": "Maré baixa", "description": "Muda o porto.",
                                          "visibility": visibility, "package": _PACKAGE})
    assert made.status_code == 200, made.text
    version_id = made.json()["version"]["id"]
    applied = client.post(f"/api/adventures/{aid}/mods", json={"mod_version_id": version_id})
    assert applied.status_code == 200 and applied.json()["overrides"] == 5, applied.text

    # Edições pelos painéis: card alterado, ficha alterada, card criado e apagado.
    assert client.patch(f"/api/adventures/{aid}/cards/{tower['id']}", json={"entry": "torre alta"}).is_success
    assert client.put(f"/api/adventures/{aid}/sim/actor", json={"gold": 77}).is_success
    boat = client.post(f"/api/adventures/{aid}/cards", json={"title": "Barco", "type": "location", "entry": "casco"})
    assert boat.status_code == 201, boat.text
    assert client.delete(f"/api/adventures/{aid}/cards/{boat.json()['id']}").status_code == 204

    track = client.post(f"/api/adventures/{aid}/soundtrack/tracks", data={"name": "Tema de luta", "use": "combate"},
                        files={"file": ("tema.wav", _wav(), "audio/wav")})
    assert track.status_code == 201, track.text
    return {"id": aid, "version_id": version_id, "mod_id": made.json()["mod"]["id"], "plain": plain,
            "modded": _view(aid), "track_id": track.json()["id"], "smith_id": smith["id"]}


def _export(client, aid: str) -> tuple[bytes, dict, dict]:
    res = client.get(f"/api/adventures/{aid}/package")
    assert res.status_code == 200, res.text
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        return res.content, json.loads(zf.read("manifest.json")), json.loads(zf.read("state.json"))


def _rezip(blob: bytes, change) -> bytes:
    """O mesmo pacote com `change(manifest, state, arquivos)` aplicado."""
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        files = {name: zf.read(name) for name in zf.namelist()}
    manifest, state = json.loads(files.pop("manifest.json")), json.loads(files.pop("state.json"))
    change(manifest, state, files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("state.json", json.dumps(state))
        for name, data in files.items():
            zf.writestr(name, data)
    return out.getvalue()


def _restore(client, blob: bytes) -> dict:
    res = client.post("/api/import/package", files={"file": ("x.aidl.zip", blob, "application/zip")})
    assert res.status_code == 201, res.text
    return res.json()


def _undo(client, aid: str, label: str) -> None:
    edits = client.get(f"/api/adventures/{aid}/edits").json()["edits"]
    edit = next(row for row in edits if row["label"].startswith(label) and not row["undone_at"])
    assert edit["can_undo"], edit
    assert client.post(f"/api/adventures/{aid}/edits/{edit['id']}/undo").status_code == 200


def test_restored_campaign_on_a_clean_database_can_disable_the_mod_and_undo_edits(client, monkeypatch, tmp_path):
    story = _campaign(client, tmp_path / "images")
    blob, manifest, state = _export(client, story["id"])

    extras = state["extras"]
    assert [row["title"] for row in extras["mod_versions"]] == ["Maré baixa"]
    assert extras["mod_versions"][0]["package"]["remove"] == _PACKAGE["remove"]
    assert sorted(row["target_kind"] for row in extras["mod_overrides"]) == [
        "card", "card_removed", "world", "world_key", "world_text"]
    assert [row["target_kind"] for row in extras["edit_log"]] == [
        "actor", "card", "actor", "card_created", "card_deleted"]
    assert manifest["extras"]["counts"] == {"mod_versions": 1, "mod_overrides": 5, "edit_log": 5,
                                            "soundtrack_tracks": 1}
    assert [entry["media_type"] for entry in manifest["extras"]["audio"]] == ["audio/wav"]
    assert manifest["format_version"] == 1  # `extras` é opcional: leitor antigo só ignora
    # Contas não saem: quem editou vira o apelido do dono.
    assert TEST_AUTH_USER not in json.dumps(extras) and {row["actor"] for row in extras["edit_log"]} == {"_dono"}
    assert "Ficha alterada: jogador" in [row["label"] for row in extras["edit_log"]]

    # Instalação limpa: outro banco, outra pasta de mídia, outra conta.
    fresh = tmp_path / "fresh"
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(fresh / "fresh.db"))
    db.init_db()
    _storage(fresh / "images")
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM mods").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM adventures").fetchone()[0] == 0
    _as(client, "Rafa")

    report = _restore(client, blob)
    new = report["id"]
    assert report["counts"]["mod_versions"] == 1 and report["counts"]["adventure_mods"] == 1
    assert report["counts"]["mod_overrides"] == 5 and report["counts"]["edit_log"] == 5
    assert report["counts"]["soundtrack_tracks"] == 1
    assert _view(new) == story["modded"]

    # O mod veio junto, como mod privado de quem restaurou, e continua ligado.
    listed = client.get(f"/api/adventures/{new}/mods").json()["mods"]
    assert len(listed) == 1 and listed[0]["enabled"] is True
    version_id = listed[0]["mod_version_id"]
    assert version_id != story["version_id"]
    catalog = client.get("/api/mods").json()["mods"]
    assert [(row["title"], row["owner"], row["visibility"]) for row in catalog] == [("Maré baixa", "Rafa", "private")]

    # Desfazer edições, uma a uma, da mais nova para a mais antiga.
    _undo(client, new, "Card apagado: Barco")
    _undo(client, new, "Ficha alterada")
    _undo(client, new, "Card alterado: Torre")
    now = _view(new)
    assert ("Barco", "location", "casco") in now["cards"] and ("Torre", "location", "torre") in now["cards"]
    assert now["gold"] == 40

    # Desligar o mod devolve exatamente o que ele sobrescreveu e o card que ele tirou.
    off = client.post(f"/api/adventures/{new}/mods/{version_id}/disable")
    assert off.status_code == 200 and off.json()["overrides"] == 0
    plain, now = story["plain"], _view(new)
    assert now["world"] == plain["world"] and now["triggers"] == []
    assert now["memories"] == [("Ferreiro", "Viu o roubo.")] and now["links"] == plain["links"]
    assert sorted(now["cards"]) == sorted(plain["cards"] + [("Taverna", "location", "Cheiro de peixe."),
                                                            ("Barco", "location", "casco")])
    with db.session() as conn:
        smith = next(card for card in db.list_cards(conn, new) if card["title"] == "Ferreiro")
        assert smith["id"] != story["smith_id"] and smith["adventure_id"] == new
    on = client.post(f"/api/adventures/{new}/mods/{version_id}/enable")
    assert on.json()["overrides"] == 5 and _view(new)["world"] == story["modded"]["world"]
    assert client.delete(f"/api/adventures/{new}/mods/{version_id}").status_code == 200
    assert ("Taverna", "location", "Cheiro de peixe.") not in _view(new)["cards"]

    # A faixa da campanha veio com o uso escolhido e o arquivo.
    library = client.get(f"/api/adventures/{new}/soundtrack").json()
    assert [(row["name"], row["use"]) for row in library["tracks"]] == [("Tema de luta", "combate")]
    assert library["tracks"][0]["id"] != story["track_id"]
    audio = client.get(f"/api/soundtrack/tracks/{library['tracks'][0]['id']}/file")
    assert audio.status_code == 200 and audio.content == _wav()

    # Restaurar de novo: outra aventura, o mesmo mod (não duplica no catálogo).
    again = _restore(client, blob)
    assert again["id"] != new and again["counts"]["mod_versions"] == 0
    assert again["counts"]["adventure_mods"] == 1 and again["counts"]["mod_overrides"] == 5
    assert len(client.get("/api/mods").json()["mods"]) == 1
    assert client.get(f"/api/adventures/{again['id']}/mods").json()["mods"][0]["mod_version_id"] == version_id
    assert _view(again["id"]) == story["modded"]


def test_duplicate_keeps_mods_edits_and_track_without_sharing_rows_or_files(client, tmp_path):
    story = _campaign(client, tmp_path / "images")
    res = client.post(f"/api/adventures/{story['id']}/duplicate", json={"title": "Ramo"})
    assert res.status_code == 201, res.text
    copy = res.json()["id"]
    assert res.json()["counts"]["mod_versions"] == 0  # a versão já existe aqui: é a mesma
    assert _view(copy) == story["modded"]
    with db.session() as conn:
        def count(table: str, aid: str) -> int:
            return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE adventure_id=?", (aid,)).fetchone()[0]
        for table, n in (("adventure_mod_overrides", 5), ("edit_log", 5), ("soundtrack_tracks", 1)):
            assert count(table, copy) == n and count(table, story["id"]) == n
        files = [row["file_path"] for row in conn.execute("SELECT file_path FROM soundtrack_tracks")]
        assert len(set(files)) == 2
        edit_ids = [row["id"] for row in conn.execute("SELECT id FROM edit_log")]
        assert len(set(edit_ids)) == 10

    # Desligar no ramo não mexe na original, e o card que volta é outro registro.
    assert client.post(f"/api/adventures/{copy}/mods/{story['version_id']}/disable").json()["overrides"] == 0
    assert _view(copy)["world"] == story["plain"]["world"] and _view(story["id"]) == story["modded"]
    assert client.post(f"/api/adventures/{story['id']}/mods/{story['version_id']}/disable").status_code == 200
    with db.session() as conn:
        smiths = {row["adventure_id"]: row["id"] for row in conn.execute(
            "SELECT id, adventure_id FROM story_cards WHERE title='Ferreiro'")}
    assert set(smiths) == {copy, story["id"]} and smiths[story["id"]] == story["smith_id"]
    assert smiths[copy] != story["smith_id"]
    _undo(client, copy, "Ficha alterada")
    assert _view(copy)["gold"] == 40 and _view(story["id"])["gold"] == 77


def test_private_mod_of_someone_else_and_foreign_accounts_stay_out_of_the_file(client, tmp_path, monkeypatch):
    refs = tmp_path / "references"
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(refs))
    _storage(tmp_path / "images")
    aid = make_adventure(title="Porto", owner=TEST_AUTH_USER)["id"]
    with db.session() as conn:
        gate = db.insert_card(conn, aid, title="Portão", type="location", entry="fechado")
        guard = db.insert_card(conn, aid, title="Guarda", type="character", entry="vigia", voice="cv_abc12345",
                               sheet=json.dumps({"reference": {"image_path": str(refs / "guarda.png")}}))
        if users.get_user(conn, "bia") is None:
            users.create_user(conn, "bia", "senha-bem-longa-123")
        # Mod privado de outra conta, que o autor do mundo escolheu (aplicado como confiável).
        made = mods.publish_mod(conn, "bia", title="Segredo da Bia", visibility="private", package={
            "patch": [{"target": {"type": "location", "title": "Portão"}, "set": {"entry": "SEGREDO-DA-BIA"}}]})
        mods.apply_version(conn, aid, made["version"]["id"], TEST_AUTH_USER, trusted=True)
        # Edição feita por uma conta que não joga esta aventura.
        before = db.get_card(conn, aid, gate["id"])
        after = db.update_card(conn, aid, gate["id"], {"pinned": True})
        assert edit_log.record_card(conn, aid, "zeca", before, after)
    assert client.delete(f"/api/adventures/{aid}/cards/{guard['id']}").status_code == 204

    blob, manifest, state = _export(client, aid)
    text = json.dumps(state)
    assert state["extras"]["mod_versions"] == []
    assert {"kind": "mod", "title": "Segredo da Bia", "reason": "private_mod"} in manifest["omitted"]
    for secret in ("zeca", "bia", TEST_AUTH_USER, str(refs), "cv_abc12345"):
        assert secret not in text, secret
    assert [row["actor"] for row in state["extras"]["edit_log"]] == ["", "_dono"]
    deleted = state["extras"]["edit_log"][1]["before"]["card"]
    assert deleted["title"] == "Guarda" and deleted["voice"] == ""
    assert json.loads(deleted["sheet"])["reference"]["image_path"] == ""

    # Em outra instalação o mod não existe: não é recriado, e o que ele sobrescreveu não fica pendurado.
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(tmp_path / "fresh" / "fresh.db"))
    db.init_db()
    _storage(tmp_path / "fresh" / "images")
    _as(client, "Rafa")
    report = _restore(client, blob)
    assert report["counts"]["mod_versions"] == 0 and report["counts"]["adventure_mods"] == 0
    assert report["counts"]["mod_overrides"] == 0 and report["counts"]["edit_log"] == 2
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM mods").fetchone()[0] == 0


def test_stored_values_from_the_file_cannot_write_outside_the_restored_campaign(client, tmp_path):
    story = _campaign(client, tmp_path / "images")
    blob, _manifest, _state = _export(client, story["id"])
    with db.session() as conn:
        victim = db.insert_adventure(conn, title="Vítima", owner="outra")
        target = db.insert_card(conn, victim["id"], title="Alvo", type="character", entry="intacto")
        users_before = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]

    intruder = {"table": "users", "row": {"username": "intruso", "password_hash": "x", "role": "admin"}}
    share = {"table": "adventure_shares", "row": {"adventure_id": victim["id"], "username": TEST_AUTH_USER}}

    def tamper(manifest, state, files):
        extras = state["extras"]
        removed = next(row for row in extras["mod_overrides"] if row["target_kind"] == "card_removed")
        removed["before"]["card"]["adventure_id"] = victim["id"]
        removed["before"]["dependents"] += [intruder, share,
                                            {"table": "npc_memories", "row": {
                                                "id": "a" * 32, "adventure_id": victim["id"],
                                                "card_id": target["id"], "text": "plantada", "kind": "event"}}]
        removed["before"]["nulled"] = [{"table": "story_cards", "column": "portrait_image_id", "rowids": [1, 2, 3]}]
        deleted = next(row for row in extras["edit_log"] if row["target_kind"] == "card_deleted")
        deleted["before"]["card"]["adventure_id"] = victim["id"]
        deleted["before"]["dependents"] += [intruder, share]
        extras["edit_log"].append({"actor": "_dono", "target_kind": "users", "target_id": "intruso",
                                   "label": "x", "before": intruder["row"], "after": None, "created_at": "2026"})
        # Edição de card que não veio no pacote (o da outra campanha) e override de tipo desconhecido.
        extras["edit_log"].append({"actor": "_dono", "target_kind": "card", "target_id": target["id"],
                                   "label": "Card alterado: Alvo", "before": {"entry": "invadido"},
                                   "after": {"entry": "intacto"}, "created_at": "2026"})
        extras["mod_overrides"].append({"mod_version_id": story["version_id"], "target_kind": "users",
                                        "target_id": "intruso", "before": intruder["row"], "after": None})
        extras["mod_overrides"].append({"mod_version_id": story["version_id"], "target_kind": "card",
                                        "target_id": target["id"], "before": {"entry": "invadido"},
                                        "after": {"entry": "intacto"}})
        # Mod com script que o validador recusa: não entra.
        extras["mod_versions"].append({"id": "b" * 32, "mod_id": "c" * 32, "version": 1, "title": "Ruim",
                                       "package": {"scripts": {"input_modifier": "import os"}}})

    _as(client, "Rafa")
    report = _restore(client, _rezip(blob, tamper))
    new = report["id"]
    assert any("mod do pacote ignorado (Ruim)" in warning for warning in report["warnings"])
    assert report["counts"]["mod_overrides"] == 5 and report["counts"]["edit_log"] == 5
    version_id = client.get(f"/api/adventures/{new}/mods").json()["mods"][0]["mod_version_id"]
    assert client.post(f"/api/adventures/{new}/mods/{version_id}/disable").status_code == 200
    _undo(client, new, "Card apagado: Barco")
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == users_before
        assert users.get_user(conn, "intruso") is None
        assert conn.execute("SELECT COUNT(*) FROM adventure_shares").fetchone()[0] == 0
        assert [card["entry"] for card in db.list_cards(conn, victim["id"])] == ["intacto"]
        assert db.list_npc_memories(conn, victim["id"]) == []
        back = {card["title"]: card for card in db.list_cards(conn, new)}
        assert back["Ferreiro"]["adventure_id"] == new and back["Barco"]["adventure_id"] == new
        assert [row["text"] for row in db.list_npc_memories(conn, new)] == ["Viu o roubo."]


def test_tampered_track_file_refuses_the_package_and_leaves_nothing(client, tmp_path):
    story = _campaign(client, tmp_path / "images")
    blob, manifest, _state = _export(client, story["id"])
    name = manifest["extras"]["audio"][0]["path"]

    def count() -> tuple:
        with db.session() as conn:
            return tuple(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                         for table in ("adventures", "soundtrack_tracks", "edit_log", "mods"))
    before = count()
    files_before = sorted(str(path) for path in (tmp_path / "images").rglob("*") if path.is_file())

    def corrupt(_manifest, _state, files):
        files[name] = _wav(tone=9)
    res = client.post("/api/import/package",
                      files={"file": ("x.zip", _rezip(blob, corrupt), "application/zip")})
    assert res.status_code == 400 and res.json()["error"]["code"] == "invalid_package", res.text

    def unsafe(manifest, _state, _files):
        manifest["extras"]["audio"][0]["path"] = "assets/audio/../../fora.wav"
    res = client.post("/api/import/package",
                      files={"file": ("x.zip", _rezip(blob, unsafe), "application/zip")})
    assert res.status_code == 400, res.text
    assert count() == before
    assert sorted(str(path) for path in (tmp_path / "images").rglob("*") if path.is_file()) == files_before

    # Arquivo que não é áudio com o sha certo: a campanha entra, a faixa não.
    def not_audio(manifest, state, files):
        import hashlib
        data = b"MZ-nao-e-audio" * 10
        sha = hashlib.sha256(data).hexdigest()
        files.pop(name)
        files[f"assets/audio/{sha}.wav"] = data
        manifest["extras"]["audio"][0].update(path=f"assets/audio/{sha}.wav", sha256=sha, bytes=len(data))
        state["extras"]["track_assets"] = {key: f"assets/audio/{sha}.wav" for key in state["extras"]["track_assets"]}
    report = _restore(client, _rezip(blob, not_audio))
    assert report["counts"]["soundtrack_tracks"] == 0
    assert "faixa do pacote ignorada: o arquivo não é áudio" in report["warnings"]


@pytest.mark.parametrize("media", [False])
def test_package_without_media_leaves_the_track_out_and_says_so(client, tmp_path, media):
    story = _campaign(client, tmp_path / "images")
    res = client.get(f"/api/adventures/{story['id']}/package", params={"media": media})
    assert res.status_code == 200, res.text
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        manifest, state = json.loads(zf.read("manifest.json")), json.loads(zf.read("state.json"))
        assert not [name for name in zf.namelist() if name.startswith("assets/audio/")]
    assert state["extras"]["soundtrack_tracks"] == [] and manifest["extras"]["audio"] == []
    assert {"kind": "track", "name": "Tema de luta", "reason": "media_off"} in manifest["omitted"]
    assert manifest["extras"]["counts"]["edit_log"] == 5
