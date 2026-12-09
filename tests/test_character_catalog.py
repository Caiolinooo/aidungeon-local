"""O catálogo preserva a identidade e separa memórias e arquivos por conta."""

from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from app import auth, catalog_identity, catalog_preparation, context_builder, db, jobs, likeness, npc_chronicle
from tests.conftest import TEST_AUTH_SECRET, TEST_AUTH_USER, make_adventure

API = "/api/character-catalog"


@pytest.fixture(autouse=True)
def fictional_cast(monkeypatch):
    # Estes testes exercitam a API e a persistência com uma identidade conhecida.
    monkeypatch.setattr(catalog_identity, "resolve", lambda name, brief, **_: {
        "kind": "fictional", "name": name, "wiki_title": "", "evidence_url": "", "description_supplied": False})


def create(client, **fields):
    response = client.post(API, json={"name": "Lia", "prepare": False, **fields})
    assert response.status_code == 201, response.text
    return response.json()


def cast_url(adv, entry):
    return f"/api/adventures/{adv['id']}/character-catalog/{entry['id']}/cast"


def headers(username):
    return {"Authorization": "Bearer " + auth.make_token(username, TEST_AUTH_SECRET, ttl_h=1)}


def owned(title):
    return make_adventure(title=title, owner=TEST_AUTH_USER)


def character(conn, adv, **kwargs):
    return db.insert_card(conn, adv["id"], title="Lia", type="character", **kwargs)


def test_history_opt_in_is_a_snapshot_of_only_the_selected_instance(client):
    original, blank, sequel, unrelated = [owned(s) for s in ("Origem", "Outros tempos", "Retorno", "Longe")]
    with db.session() as conn:
        card = character(conn, original, entry="Traiu a rainha.", portrait_prompt="funeral da rainha", sheet=json.dumps({
            "appearance": "olhos verdes", "status": "dead", "notes": "envenenou o cálice",
            "bonds": {"player": -10}, "relations": {"player": "inimiga"},
            "life": {"activity": "fugindo"}, "sentiments": "odeia a rainha",
            "body_state": {"pain": 10}, "background": "tomou o trono", "goals": "sumir do palácio",
        }), voice="F2")
        other = character(conn, original)
        for npc, text in [(card, "Perdi a chave."), (other, "Segredo do outro NPC.")]:
            db.insert_npc_memory(conn, adventure_id=original["id"], card_id=npc["id"], kind="event", text=text)
        db.insert_npc_memory(conn, adventure_id=original["id"], card_id=card["id"],
                             kind="dialogue", text="Ana: Lembra?\nLia: Sim.")
    entry = create(client, brief="Relojoeira.", source_adventure_id=original["id"], source_card_id=card["id"])
    assert entry["instances"] == [{"adventure_id": original["id"], "card_id": card["id"], "title": original["title"]}]
    assert entry["voice"] == "F2"
    fresh = client.post(cast_url(blank, entry), json={}).json()
    assert fresh["entry"] == "Relojoeira."
    assert fresh["portrait_prompt"] == ""
    assert json.loads(fresh["sheet"]) == {"appearance": "olhos verdes", "catalog_sources": [], "catalog_references": []}
    def memories(adv, npc):
        return client.get(f"/api/adventures/{adv['id']}/cards/{npc['id']}/memories").json()["memories"]
    assert memories(blank, fresh) == []
    resumed = client.post(cast_url(sequel, entry), json={"memory_from_card_id": card["id"]}).json()
    assert {m["text"] for m in memories(sequel, resumed)} == {"Perdi a chave.", "Ana: Lembra?\nLia: Sim."}
    with db.session() as conn:
        assert "Perdi a chave" in context_builder._minds_block(conn, sequel["id"], [resumed], 300)
        assert "Perdi a chave" not in context_builder._minds_block(conn, blank["id"], [fresh], 300)
        db.insert_npc_memory(conn, adventure_id=original["id"], card_id=card["id"], kind="event", text="Bem depois.")
        db.insert_npc_memory(conn, adventure_id=blank["id"], card_id=fresh["id"], kind="event", text="Vi o mar.")
    duplicate = client.post(cast_url(sequel, entry), json={"memory_from_card_id": card["id"]}).json()
    assert duplicate["id"] == resumed["id"] and len(memories(sequel, resumed)) == 2
    assert client.post(cast_url(unrelated, entry), json={"memory_from_card_id": other["id"]}).status_code == 404
    with db.session() as conn:
        assert not db.list_cards(conn, unrelated["id"])
    other_resumed = client.post(cast_url(unrelated, entry), json={"memory_from_card_id": fresh["id"]}).json()
    assert [m["text"] for m in memories(unrelated, other_resumed)] == ["Vi o mar."]


def test_assets_and_upload_references_survive_original_deletion(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(tmp_path / "references"))
    original, new = owned("Original"), owned("Elenco")
    avatar = b"\x89PNG\r\n\x1a\n" + b"photo"
    with db.session() as conn:
        card = character(conn, original)
        card = likeness.save_upload(conn, card, avatar, mode="real_person")
        sheet = likeness.sheet_of(card)
        ref_name = sheet["reference"]["image_path"]
        def img(kind, suffix, parent=""):
            file = tmp_path / (kind + suffix)
            file.write_bytes(kind.encode())
            return db.insert_image(conn, adventure_id=original["id"], action_seq=-1, file_path=str(file),
                                   kind=kind, ref_id=card["id"], source_image_id=parent,
                                   media_type="video/mp4" if suffix == ".mp4" else "image/png",
                                   prompt="private plot details in original generation prompt")["id"]
        portrait = img("portrait", ".png")
        master = img("character_master", ".png", portrait)
        view = img("reference_view", ".png", master)
        clip = img("turnaround_clip", ".mp4", master)
        sheet["reference"]["turnaround"] = {"source_image_id": portrait, "master_image_id": master,
                                            "view_image_ids": [view], "clip_image_id": clip}
        db.update_card(conn, original["id"], card["id"], {"sheet": json.dumps(sheet)})
        db.set_card_portrait(conn, card["id"], portrait, anchor_id=portrait)
    entry = create(client, brief="Relojoeira.", source_adventure_id=original["id"], source_card_id=card["id"])
    assert not entry["public_figure"] and entry["portrait"]["id"] != portrait
    with db.session() as conn:
        likeness.clear_reference(conn, db.get_card(conn, original["id"], card["id"]))
        assert not Path(ref_name).exists()
        assert db.delete_adventure(conn, original["id"])
    fresh = client.post(cast_url(new, entry), json={}).json()
    assert fresh["portrait"]["prompt"] == ""
    sheet = likeness.sheet_of(fresh)
    assert sheet["real_person"] and likeness.visual_reference_bytes(fresh) == avatar
    assert Path(sheet["reference"]["image_path"]).name.startswith(fresh["id"])
    assert likeness.reference_bytes(fresh) == avatar
    ids = sheet["reference"]["turnaround"]
    assert fresh["portrait_anchor_id"] == fresh["portrait_image_id"] == ids["source_image_id"]
    remapped = [fresh["portrait_image_id"], ids["master_image_id"], ids["view_image_ids"][0], ids["clip_image_id"]]
    assert not set(remapped) & {portrait, master, view, clip, entry["portrait"]["id"]}
    with db.session() as conn:
        for iid in remapped:
            image = db.get_image(conn, iid)
            assert image["adventure_id"] == new["id"] and image["ref_id"] == fresh["id"]
            assert image["source_image_id"] in [*remapped, ""]
    assert client.get("/api/images/" + ids["clip_image_id"]).content == b"turnaround_clip"
    instances = client.get(API).json()[0]["instances"]
    assert [instance["adventure_id"] for instance in instances] == [new["id"]]


def test_foreign_media_paths_ids_voices_and_shared_adventure_are_rejected(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(tmp_path / "references"))
    original, dest = owned("Origem"), owned("Destino")
    stranger = make_adventure(owner="outra")
    with db.session() as conn:
        other = character(conn, stranger)
        other = likeness.save_upload(conn, other, b"\x89PNG\r\n\x1a\nprivate", mode="real_person")
        private_file = tmp_path / "foreign.png"
        private_file.write_bytes(b"private")
        portrait = db.insert_image(conn, adventure_id=stranger["id"], action_seq=-1, ref_id=other["id"],
                                   kind="portrait", file_path=str(private_file))
        db.insert_cloned_voice(conn, voice_id="cv_foreign", name="Privada", ref_text="a", rvq=b"a",
                               sample_seconds=1, owner="outra")
        forged = likeness.sheet_of(other)
        forged["reference"]["turnaround"] = {"source_image_id": portrait["id"]}
        card = character(conn, original, sheet=json.dumps(forged), voice="cv_foreign")
        db.set_card_portrait(conn, card["id"], portrait["id"], anchor_id=portrait["id"])
        db.share_adventure(conn, stranger["id"], TEST_AUTH_USER)
    entry = create(client, brief="Perfil escolhido.", source_adventure_id=original["id"], source_card_id=card["id"])
    assert not entry["portrait"] and not entry["turnaround"] and not entry["voice"]
    assert client.post(cast_url(dest, entry)).status_code == 409
    assert client.patch(API + "/" + entry["id"], json={"reference_description": "É observadora."}).is_success
    cast = client.post(cast_url(dest, entry)).json()
    assert likeness.visual_reference_bytes(cast) is None and likeness.reference_bytes(cast) is None
    assert not cast["portrait"] and cast["voice"] == ""
    assert client.post(API, json={"name": "Lia", "voice": "cv_foreign"}).status_code == 422
    assert client.post(cast_url(stranger, entry)).status_code == 404
    save_other = {"name": "Lia", "brief": "Perfil.", "source_adventure_id": stranger["id"],
                  "source_card_id": other["id"], "prepare": False}
    assert client.post(API, json=save_other).status_code == 404
    assert client.get(API, headers=headers("Caio")).json() == []
    assert client.post(f"{API}/{entry['id']}/prepare", headers=headers("Caio")).status_code == 404
    assert client.post(cast_url(dest, entry), headers=headers("outra")).status_code == 404


def test_old_database_and_concurrent_casts(client):
    # Simula a versão anterior, mantendo todos os dados e migrations existentes.
    adventure = owned("Antes da atualização")
    with db.session() as conn:
        character(conn, adventure)
        conn.execute("DROP TABLE character_catalog_instances")
        conn.execute("DROP TABLE character_catalog")
        conn.execute("DROP INDEX idx_character_studio_owner")
        conn.execute("DROP INDEX idx_jobs_catalog_prepare")
        conn.execute("DELETE FROM schema_migrations WHERE number=44")
        conn.execute("PRAGMA user_version=43")
    db.init_db()
    entry = create(client)
    assert create(client, name="Bia")["studio_adventure_id"] == entry["studio_adventure_id"]
    assert [a["id"] for a in client.get("/api/adventures").json()] == [adventure["id"]]
    def cast(_):
        response = client.post(cast_url(adventure, entry), json={})
        assert response.status_code == 200, response.text
        return response.json()["id"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        ids = list(pool.map(cast, range(3)))
    assert len(set(ids)) == 1
    with db.session() as conn:
        assert len(db.list_cards(conn, adventure["id"])) == 2
    assert len(next(e for e in client.get(API).json() if e["id"] == entry["id"])["instances"]) == 1


def test_legacy_private_person_needs_references_and_keeps_existing_participation(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(tmp_path))
    entry = create(client)
    story, sequel = owned("Origem"), owned("Nova")
    cast = client.post(cast_url(story, entry)).json()
    with db.session() as conn:
        conn.execute("UPDATE story_cards SET sheet=? WHERE id=?",
                     (json.dumps({"real_person": True, "catalog_public_figure": False}), entry["id"]))
        conn.execute("UPDATE story_cards SET sheet=? WHERE id=?", ('{"real_person":true}', cast["id"]))
        conn.execute("DELETE FROM schema_migrations WHERE number=45")
    db.init_db()
    after = next(e for e in client.get(API).json() if e["id"] == entry["id"])
    assert (after["identity_kind"], after["identity_status"]) == ("private", "needs_references")
    assert client.post(API + "/" + entry["id"] + "/prepare").status_code == 409
    assert client.post(cast_url(sequel, entry)).status_code == 409
    existing = client.post(cast_url(story, entry)).json()
    assert existing["id"] == cast["id"] and likeness.uses_personal_references(existing)
    photo = io.BytesIO()
    Image.new("RGB", (8, 8), "green").save(photo, format="PNG")
    path = f"/api/adventures/{entry['studio_adventure_id']}/cards/{entry['id']}/reference"
    uploaded = client.put(path, files={"file": ("foto.png", photo.getvalue(), "image/png")}).json()
    assert likeness.likeness_of(uploaded)["verified_by_user"] is True
    assert likeness.reference_bytes(uploaded) == photo.getvalue()
    new = client.post(cast_url(sequel, entry)).json()
    assert likeness.uses_personal_references(new) and likeness.reference_bytes(new) == photo.getvalue()


@pytest.mark.parametrize("fields", [
    {"name": "  "}, {"references": ["javascript:noise"]}, {"references": ["https://127.0.0.1/"]},
    {"references": ["https://me:password@example.org/"]}, {"source_card_id": "missing"},
    {"source_adventure_id": "story", "source_card_id": "card", "brief": "   "},
])
def test_bad_input_does_not_create_catalog_entry(client, fields):
    response = client.post(API, json={"name": "Lia", "prepare": False, **fields})
    assert response.status_code == 422 and client.get(API).json() == []


def test_minor_flag_persists_and_voice_is_scoped(client):
    orig, dest = owned("Origem"), owned("Destino")
    with db.session() as conn:
        db.insert_cloned_voice(conn, voice_id="cv_mine", name="Lia", ref_text="a", rvq=b"a",
                               sample_seconds=1, owner=TEST_AUTH_USER)
        card = character(conn, orig, sheet=json.dumps({"age": 15}), voice="cv_mine")
    entry = create(client, brief="Aprendiz.", source_adventure_id=orig["id"], source_card_id=card["id"])
    fresh = client.post(cast_url(dest, entry), json={}).json()
    assert likeness.is_minor(fresh) and fresh["voice"] == entry["voice"] == "cv_mine"


def test_patch_edits_private_profile_and_restarts_only_the_requested_preparation(client):
    entry = create(client, brief="Construtora.", references=["https://example.org/antiga"], voice="F1")
    path = f"{API}/{entry['id']}"
    old_story, new_story = owned("Primeira"), owned("Segunda")
    first = client.post(cast_url(old_story, entry)).json()
    assert first["entry"] == "Construtora."
    assert not entry["auto_prepare"]
    assert client.patch(path, json={"brief": "Roubo."}, headers=headers("outra")).status_code == 404
    assert client.patch(path, json={"references": ["file:///tmp/foo"]}).status_code == 422
    started = client.post(path + "/prepare").json()
    assert started["auto_prepare"] and started["preparation"]["status"] == "pending"
    with db.session() as conn:
        old_job = db.latest_job(conn, "catalog_prepare", entry["id"])["id"]
        card = db.get_card(conn, entry["studio_adventure_id"], entry["id"])
        sheet = likeness.sheet_of(card)
        sheet.update(catalog_sources=[{"title": "Antiga", "url": "https://example.org/antiga"}],
                     catalog_career=[{"fact": "Fato antigo.", "url": "https://example.org/antiga"}])
        db.update_card(conn, card["adventure_id"], card["id"], {"sheet": json.dumps(sheet)})
    changed = client.patch(path, json={"references": ["https://example.org/nova"], "brief": "Arquiteta.",
                                       "voice": "M2", "auto_prepare": True})
    assert changed.status_code == 200, changed.text
    assert changed.json()["auto_prepare"] and changed.json()["voice"] == "M2"
    assert not changed.json()["sources"] and not changed.json()["career"]
    with db.session() as conn:
        assert db.get_job(conn, old_job)["status"] == "canceled"
        assert db.find_active_job(conn, "catalog_prepare", entry["id"])["id"] != old_job
    stopped = client.patch(path, json={"auto_prepare": False}).json()
    assert stopped["auto_prepare"] is False
    assert client.patch(path, json={"voice": "", "auto_prepare": False}).json()["voice"] == ""
    with db.session() as conn:
        assert db.find_active_job(conn, "catalog_prepare", entry["id"]) is None
    assert client.get(f"/api/adventures/{old_story['id']}/cards/{first['id']}").json()["voice"] == "F1"
    second = client.post(cast_url(new_story, entry)).json()
    assert second["entry"] == "Arquiteta." and second["voice"] == ""
    assert json.loads(second["sheet"])["catalog_references"] == ["https://example.org/nova"]


def test_prompt_only_persists_verified_identity_and_source(client, monkeypatch):
    url = "https://pt.wikipedia.org/wiki/Anitta"
    def recognize(name, brief, *, hint, transport):
        assert not name and brief == "Crie a cantora Anita do Brasil" and hint == "auto"
        return {"kind": "public", "name": "Anitta", "wiki_title": "Anitta", "evidence_url": url,
                "evidence_excerpt": "Cantora brasileira.", "description_supplied": False}
    monkeypatch.setattr(catalog_identity, "resolve", recognize)
    entry = client.post(API, json={"brief": "Crie a cantora Anita do Brasil"}).json()
    assert (entry["name"], entry["identity_kind"], entry["identity_url"]) == ("Anitta", "public", url)
    assert entry["identity_status"] == "ready" and entry["preparation"]["status"] == "pending"


def test_private_draft_waits_for_accessible_material_then_resumes(client, monkeypatch):
    def personal(name, brief, **kwargs):
        return {"kind": "private", "name": "Anitta", "wiki_title": "", "evidence_url": "",
                "description_supplied": "sardas" in brief}
    monkeypatch.setattr(catalog_identity, "resolve", personal)
    room = owned("Teste")
    draft = create(client, name="Minha amiga Anitta", prepare=True)
    path = API + "/" + draft["id"]
    assert draft["identity_kind"] == "private" and draft["identity_status"] == "needs_references"
    assert draft["preparation"]["status"] == "idle" and draft["auto_prepare"]
    assert client.post(cast_url(room, draft)).status_code == client.post(path + "/prepare").status_code == 409
    link = "https://www.instagram.com/perfil/"
    waiting = client.patch(path, json={"references": [link]}).json()
    assert waiting["preparation"]["status"] == "pending" and waiting["identity_status"] == "needs_references"
    def closed(name, refs, *, public_figure, transport):
        assert not public_figure and refs == [link]
        return [{"url": link, "source": "user", "status": "link_only", "snippet": ""}]
    monkeypatch.setattr(catalog_preparation.catalog_sources, "collect", closed)
    monkeypatch.setattr(catalog_preparation, "_profile", lambda *_: pytest.fail("Ficha sem referência"))
    with db.session() as conn:
        job = db.claim_next_job(conn)
    jobs._run_job(job, None)
    entry = client.get(API).json()[0]
    assert entry["identity_status"] == "needs_references" and entry["portrait"] is None
    assert client.post(cast_url(room, entry)).status_code == 409
    with db.session() as conn:
        assert db.latest_job(conn, "character_portrait", draft["id"]) is None
    updated = client.patch(path, json={"brief": "Tem sardas e fala devagar."}).json()
    assert updated["identity_status"] == "ready" and updated["preparation"]["status"] == "pending"
    card = client.post(cast_url(room, draft)).json()
    assert likeness.uses_personal_references(card) and not card["portrait"]
    monkeypatch.setattr(likeness, "lookup_person", lambda *a, **kw: pytest.fail("Pesquisou um homônimo"))
    npc_chronicle._confirm_real_people({"characters": [{"name": "Anitta", "real": True}]}, None, [card])


def test_reference_upload_respects_draft_preparation_preference(client, monkeypatch, tmp_path):
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(tmp_path / "refs"))
    monkeypatch.setattr(catalog_identity, "resolve", lambda name, brief, **_: {
        "kind": "private", "name": name, "evidence_url": "", "wiki_title": "", "description_supplied": False})
    for requested in (False, True):
        draft = create(client, name="Ana", prepare=requested)
        assert draft["identity_status"] == "needs_references"
        path = f"/api/adventures/{draft['studio_adventure_id']}/cards/{draft['id']}/reference"
        assert client.put(path, files={"file": ("foto.png", b"ilegivel", "image/png")}).status_code == 422
        photo = io.BytesIO()
        Image.new("RGB", (16, 16), "green").save(photo, format="PNG")
        response = client.put(path, files={"file": ("foto.png", photo.getvalue(), "image/png")})
        assert response.status_code == 200
        result = next(e for e in client.get(API).json() if e["id"] == draft["id"])
        assert result["identity_status"] == "ready" and result["photo_status"] == "upload"
        assert result["preparation"]["status"] == ("pending" if requested else "idle")


def test_user_can_supply_an_explicit_personality_reference_without_model_or_internet(client, monkeypatch):
    monkeypatch.setattr(catalog_identity, "resolve", lambda name, brief, **_: {
        "kind": "private", "name": "Rui", "evidence_url": "", "wiki_title": "", "description_supplied": False})
    draft = create(client, name="Meu amigo Rui")
    path = API + "/" + draft["id"]
    assert draft["identity_status"] == "needs_references"
    monkeypatch.setattr(catalog_identity, "resolve", lambda *a, **kw: pytest.fail("Referência já fornecida"))
    observation = "Responde às perguntas dos amigos com adivinhas."
    e = client.patch(path, json={"reference_description": observation}).json()
    assert e["identity_status"] == "ready" and observation in e["profile"]
    card = client.post(cast_url(owned("Teste"), e)).json()
    assert observation in card["entry"]
    e = client.patch(path, json={"reference_description": ""}).json()
    assert e["identity_status"] == "needs_references"
