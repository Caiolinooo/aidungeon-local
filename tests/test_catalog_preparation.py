"""Fila ociosa compartilhada, retomada e atribuição das fontes do estúdio."""

import json

import httpx
import pytest

from app import catalog_preparation as catalog, db, events, image_client, jobs, likeness, llm_client


def studio(*, public=False, voice="", references=()):
    with db.session() as conn:
        room = db.insert_adventure(conn, title="Estúdio", source="character_studio", owner="alice")
        sheet = {"catalog_brief": "Pilota de dirigível", "catalog_public_figure": public,
                 "catalog_references": list(references)}
        card = db.insert_card(conn, room["id"], title="Lia", type="character", voice=voice, sheet=json.dumps(sheet))
        first = catalog.enqueue(conn, room["id"], card["id"])
        assert catalog.enqueue(conn, room["id"], card["id"])["id"] == first["id"]
    return room["id"], card["id"], first["id"]


def claim():
    with db.session() as conn:
        return db.claim_next_job(conn)


def get(job_id):
    with db.session() as conn:
        return db.get_job(conn, job_id)


def identity(a, c):
    with db.session() as conn:
        return db.get_card(conn, a, c)


def no_external(request):
    pytest.fail(f"chamada externa inesperada para {request.url.host}")


OFFLINE = httpx.MockTransport(no_external)


def test_play_gets_priority_and_existing_jobs_keep_running(tmp_db, monkeypatch):
    room, card_id, prep = studio()
    with events.subscribe("a reader"):
        assert claim() is None
        with db.session() as conn:
            world = db.insert_adventure(conn, title="Uma história")
            game_job = jobs.enqueue(conn, "npc_day_tick", world["id"])
        assert claim()["id"] == game_job["id"]
    # O job do jogo ainda está em execução, mesmo depois de o leitor sair.
    assert claim() is None
    with db.session() as conn:
        db.finish_job(conn, game_job["id"], "done")
        db.insert_action(conn, world["id"], 1, "do", "entrar")
    monkeypatch.setenv("AIDUNGEON_TURNAROUND_IDLE_S", "60")
    assert claim() is None
    monkeypatch.setenv("AIDUNGEON_TURNAROUND_IDLE_S", "0")
    assert claim()["id"] == prep


def test_resume_at_checkpoint_and_ground_profile(tmp_db, monkeypatch):
    link = "https://example.com/entrevista"
    room, card_id, jid = studio(public=True, references=[link])
    requested = []
    source = {"title": "Entrevista", "url": link, "source": "user", "snippet": "Lia pilota dirigíveis.",
              "status": "read"}

    def collect(name, refs, **kwargs):
        requested.append((name, refs))
        events.interactive_request(True)
        return [source]

    monkeypatch.setattr(catalog.catalog_sources, "collect", collect)
    # A consulta acabou quando uma pessoa voltou. O perfil não começa.
    jobs._run_job(claim(), OFFLINE)
    assert get(jid)["status"] == "pending"
    assert get(jid)["payload"]["stage"] == "photo"
    assert claim() is None
    events.interactive_request(False)
    monkeypatch.setattr(catalog, "_wiki_photo", lambda *_: (None, None))
    prompts = []

    def model(_cfg, messages, **kwargs):
        shape = kwargs["response_format"]["json_schema"]["schema"]
        assert {"entry", "portrait_prompt", "career"} <= set(shape["required"])
        prompts.append(messages)
        return json.dumps({"entry": "Uma pilota enfrenta ventos cruzados.", "appearance": "cabelo curto",
                           "speech": "frases curtas", "portrait_prompt": "A pilot wearing a jacket",
                           "career": [{"fact": "Pilota dirigíveis.", "url": link},
                                      {"fact": "Boato", "url": "https://rumor.example"}],
                           "voice_preset": "F2"})

    monkeypatch.setattr(llm_client, "chat_completion", model)
    jobs._run_job(claim(), OFFLINE)
    assert get(jid)["status"] == "done"
    portrait = claim()
    assert portrait["type"] == "character_portrait" and portrait["payload"]["idle_only"]
    card = identity(room, card_id)
    sheet = likeness.sheet_of(card)
    assert sheet["catalog_career"] == [{"fact": "Pilota dirigíveis.", "url": link}]
    assert sheet["catalog_sources"] == [source] and sheet["catalog_photo_status"] == "unavailable"
    assert card["entry"].startswith("Interpretação ficcional") and card["voice"] == "F2"
    assert requested == [("Lia", [link])] and len(prompts) == 1
    assert source["snippet"] in prompts[0][1]["content"]
    assert "personalidade privada" in prompts[0][0]["content"]


def test_unchanged_research_refresh_skips_inference_and_preserves_voice(tmp_db, monkeypatch):
    room, cid, jid = studio(voice="cv_manual")
    attempts = []
    monkeypatch.setattr(llm_client, "chat_completion", lambda *_, **__: attempts.append(1) or '{"entry":"Perfil."}')
    jobs._run_job(claim(), OFFLINE)
    assert identity(room, cid)["voice"] == "cv_manual"
    with db.session() as conn:
        portrait = db.find_active_job(conn, "character_portrait", cid)
        assert portrait
        # Conclui a mídia separadamente antes da próxima revisão de fontes.
        db.cancel_job(conn, portrait["id"])
        assert not catalog.enqueue_due(conn)
        conn.execute("UPDATE story_cards SET sheet=json_set(sheet,'$.catalog_next_research','2000') WHERE id=?", (cid,))
        refresh = catalog.enqueue_due(conn)
        assert refresh and not catalog.enqueue_due(conn)
    jobs._run_job(claim(), OFFLINE)
    assert get(refresh["id"])["status"] == "done" and len(attempts) == 1
    assert identity(room, cid)["voice"] == "cv_manual"


def test_cloud_config_and_vision_fallback_never_reach_transport(tmp_db):
    room, cid, jid = studio()
    with db.session() as conn:
        db.set_setting(conn, "llm.base_url", json.dumps("https://api.openai.com/v1"))
        db.set_setting(conn, "runtime.endpoints.local_llm", '""')
    jobs._run_job(claim(), OFFLINE)
    assert get(jid)["result"]["code"] == "catalog_provider"
    assert not identity(room, cid)["voice"]
    # O mesmo limite cobre as chamadas secundárias do executor de imagem.
    with db.session() as conn:
        portrait = jobs.enqueue_portrait(conn, room, cid)
        assert portrait["status"] == "pending"
    job = claim()
    destinations = []
    def observe(req):
        destinations.append(req.url.host)
        return httpx.Response(200)
    with catalog.guarded_transport(job, httpx.MockTransport(observe)) as safe, httpx.Client(transport=safe) as client:
        for url in ("https://paid.example/v1/chat/completions", "https://api.openai.com/v1/images/generations"):
            with pytest.raises(catalog.GameError, match="provedor próprio"):
                client.post(url)
        client.post("http://127.0.0.1:8188/prompt")
    assert destinations == ["127.0.0.1"]


def test_turnaround_chain_waits_and_can_be_disabled(tmp_db, monkeypatch):
    room, cid, prep = studio()
    with db.session() as conn:
        db.cancel_job(conn, prep)
        turn = jobs.enqueue_turnaround(conn, room, cid, "anchor")
    def renderer(job, safe):
        # Alguém entra entre duas vistas. A próxima chamada não sai.
        events.interactive_request(True)
        with httpx.Client(transport=safe) as client:
            client.post("http://127.0.0.1:8188/prompt")
    monkeypatch.setitem(jobs._EXECUTORS, "character_turnaround", renderer)
    jobs._run_job(claim(), OFFLINE)
    assert get(turn["id"])["status"] == "pending"
    assert jobs.process_pending(OFFLINE) == 0
    with db.session() as conn:
        catalog.disable(conn, room, cid)
        assert not catalog.enqueue_due(conn)
    events.interactive_request(False)
    assert get(turn["id"])["status"] == "canceled"
    assert claim() is None
    assert "catalog_next_research" not in likeness.sheet_of(identity(room, cid))


def test_studio_does_not_preempt_playing_clip_or_scout_loras(tmp_db, monkeypatch):
    with db.session() as conn:
        world = db.insert_adventure(conn, title="Outra aventura")
        clip = jobs.enqueue(conn, "turnaround_clip", world["id"])
    assert claim()["id"] == clip["id"]
    room, cid, prep = studio()
    with db.session() as conn:
        portrait = jobs.enqueue_portrait(conn, room, cid)
        assert portrait["status"] == "pending" and portrait["payload"]["idle_only"]
        assert db.get_job(conn, clip["id"])["status"] == "running"
        from app import lora_scout
        monkeypatch.setattr(lora_scout, "kick", lambda *_: pytest.fail("scout não pertence ao estúdio"))
        assert image_client.world_loras(conn, {"provider": "comfyui"}, room) == []


def test_explicit_voice_change_during_generation_is_preserved(tmp_db, monkeypatch):
    room, cid, jid = studio()
    def choose(*_, **__):
        with db.session() as conn:
            db.update_card(conn, room, cid, {"voice": "M3"})
        return '{"entry":"Ficha gerada", "voice_preset":"F2"}'
    monkeypatch.setattr(llm_client, "chat_completion", choose)
    jobs._run_job(claim(), OFFLINE)
    assert get(jid)["status"] == "done" and identity(room, cid)["voice"] == "M3"


def test_disable_during_inference_cannot_publish_stale_profile(tmp_db, monkeypatch):
    room, cid, jid = studio()
    def cancel(*_, **__):
        with db.session() as conn:
            catalog.disable(conn, room, cid)
        return '{"entry":"Conteúdo cancelado"}'
    monkeypatch.setattr(llm_client, "chat_completion", cancel)
    jobs._run_job(claim(), OFFLINE)
    assert get(jid)["status"] == "canceled"
    assert identity(room, cid)["entry"] == ""
    assert claim() is None


def test_public_photo_prefers_explicit_link_then_manual_upload(tmp_db, tmp_path, monkeypatch):
    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(tmp_path / "refs"))
    url = "https://example.com/retrato.jpg"
    room, cid, jid = studio(public=True, references=[url])
    monkeypatch.setattr(catalog.catalog_sources, "collect", lambda *_, **__: [
        {"title": "Foto", "url": url, "status": "image_link", "source": "user", "snippet": ""}])
    downloads = []
    photo = b"\xff\xd8\xff" + b"public"
    monkeypatch.setattr(catalog.catalog_sources, "reference_photo",
                        lambda url, **_: downloads.append(url) or (photo, ".jpg"))
    monkeypatch.setattr(catalog, "_wiki_photo", lambda *_: pytest.fail("link fornecido tem prioridade"))
    monkeypatch.setattr(llm_client, "chat_completion", lambda *_, **__: '{"entry":"Ficha."}')
    jobs._run_job(claim(), OFFLINE)
    card = identity(room, cid)
    sheet = likeness.sheet_of(card)
    assert sheet["reference"]["source"] == "catalog_reference"
    assert sheet["catalog_photo_status"] == "image" and sheet["catalog_photo_url"] == url
    assert not (sheet.get("likeness") or {}).get("verified_by_user")
    assert likeness.visual_reference_bytes(card) == photo
    manual = b"\xff\xd8\xff" + b"manual"
    with db.session() as conn:
        likeness.save_upload(conn, card, manual, mode="real_person")
        catalog.disable(conn, room, cid)
        catalog.enqueue(conn, room, cid)
    jobs._run_job(claim(), OFFLINE)
    card = identity(room, cid)
    assert likeness.visual_reference_bytes(card) == manual
    assert likeness.reference_bytes(card) == manual
    assert downloads == [url] and likeness.sheet_of(card)["catalog_photo_status"] == "upload"


@pytest.mark.parametrize("other", ["Carlos Silva (ator)", "Carlos Silva", "Carlos Souza"])
def test_legacy_public_card_cannot_adopt_another_persons_photo(tmp_db, monkeypatch, other):
    room, cid, _ = studio(public=True)
    with db.session() as conn:
        card = db.get_card(conn, room, cid)
        sheet = likeness.sheet_of(card)
        sheet.update(wiki_title="Carlos Silva (cantor)", real_name="Carlos da Silva")
        db.update_card(conn, room, cid, {"sheet": json.dumps(sheet)})
    page = likeness.WikiPage(other, "Ator.", "", "https://upload.wikimedia.org/foto.jpg", "",
                             "https://pt.wikipedia.org/wiki/Carlos", False, False, False)
    monkeypatch.setattr(likeness, "lookup_person", lambda *a, **kw: page)
    job = claim()
    assert catalog._wiki_photo(job, identity(room, cid), OFFLINE) == (None, None)
    catalog._photo(job, OFFLINE)
    card = identity(room, cid)
    sheet = likeness.sheet_of(card)
    assert (sheet["wiki_title"], sheet["real_name"]) == ("Carlos Silva (cantor)", "Carlos da Silva")
    assert not likeness.portrait_pixels(card)


def test_photo_stage_serializes_manual_upload_at_commit(tmp_db, tmp_path, monkeypatch):
    import sqlite3
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    monkeypatch.setenv("AIDUNGEON_REFERENCES_DIR", str(tmp_path))
    room, cid, _ = studio()
    job = claim()
    read_card = catalog._card
    writer_blocked = Event()
    stage_read = Event()
    photo = b"\xff\xd8\xffmanual"

    def stage_card(conn, job):
        card = read_card(conn, job)
        if conn.in_transaction:
            stage_read.set()
            assert writer_blocked.wait(5)
        return card

    def upload():
        assert stage_read.wait(5)
        with db.session() as conn:
            conn.execute("PRAGMA busy_timeout=0")
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    conn.execute("BEGIN IMMEDIATE")
            finally:
                writer_blocked.set()
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("BEGIN IMMEDIATE")
            likeness.save_upload(conn, read_card(conn, job), photo, mode="real_person")
            catalog.disable(conn, room, cid)
            catalog.enqueue(conn, room, cid)

    monkeypatch.setattr(catalog, "_card", stage_card)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(upload)
        catalog._photo(job, OFFLINE)
        future.result(timeout=5)
    assert likeness.reference_bytes(identity(room, cid)) == photo
    assert get(job["id"])["status"] == "canceled"


def test_catalog_llm_guard_cancels_an_in_flight_request_when_reader_returns(tmp_db):
    room, cid, jid = studio()
    job = claim()
    with pytest.raises(catalog.PlayerActive):
        with catalog.guarded_transport(job, OFFLINE) as safe:
            with events.subscribe("jogo"):
                assert safe.llm_cancel.is_set()


def test_catalog_uses_owned_runtime_when_assets_and_image_use_cloud(tmp_db, monkeypatch):
    from app import settings_store

    file = settings_store.load_file_settings()["llm"]
    monkeypatch.setenv(file.get("api_key_env", "LLM_API_KEY"), "test-owned-key")
    with db.session() as conn:
        db.set_setting(conn, "llm.base_url", json.dumps("https://inference-api.nousresearch.com/v1"))
        db.set_setting(conn, "llm.api_key", '"test-cloud-key"')
        db.set_setting(conn, "llm.model_alias", '"cloud-model"')
        db.set_setting(conn, "image.provider", '"openai_compatible"')
        db.set_setting(conn, "image.openai_base_url", '"https://api.openai.com/v1"')
        llm = catalog.language_settings(conn)
        assert llm["base_url"] == file["base_url"] and llm["api_key"] == "test-owned-key"
        assert llm["model_alias"] == "auto" and llm["scheduler"]["role_overrides"] == {}
        cfg = catalog.media_settings(conn, None)
        assert cfg["provider"] == "comfyui" and cfg["openai_api_key"] is None


def test_cloud_asset_role_falls_back_to_current_local_narrator(tmp_db, monkeypatch):
    from app import settings_store

    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
        cfg.update(base_url="http://127.0.0.1:8080/v1", model_alias="local-qwen", api_key="test-local")
        cfg["scheduler"]["role_overrides"]["assets"] = {"base_url": "https://inference-api.nousresearch.com/v1",
                                                       "model_alias": "external", "api_key": "test-cloud"}
        monkeypatch.setattr(settings_store, "effective_llm_settings", lambda _: cfg)
        result = catalog.language_settings(conn)
        for role in ("image_prompt", "assets"):
            resolved = llm_client.role_config(result, role)
            assert resolved["base_url"] == cfg["base_url"] and resolved["api_key"] == "test-local"
            assert resolved["model_alias"] == "local-qwen"


def test_inherited_visual_identity_survives_profile_revisions(client, monkeypatch):
    from tests.conftest import TEST_AUTH_USER

    inherited = {"appearance": "cabelo ruivo", "body": "ombros estreitos"}
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Uma história", owner=TEST_AUTH_USER)
        source = db.insert_card(conn, adv["id"], type="character", title="Lia", sheet=json.dumps(inherited))
    response = client.post("/api/character-catalog", json={"name": "Lia", "brief": "Exploradora",
                           "source_adventure_id": adv["id"], "source_card_id": source["id"]})
    assert response.status_code == 201
    entry = response.json()
    def model(cfg, messages, **kwargs):
        assert json.loads(messages[-1]["content"])["identidade_visual_herdada"] == inherited
        return '{"entry":"Ficha", "appearance":"Cabelo cinza", "body":"Muito alta"}'
    monkeypatch.setattr(llm_client, "chat_completion", model)
    room, cid = entry["studio_adventure_id"], entry["id"]
    for attempt in range(2):
        job = claim()
        assert job["type"] == "catalog_prepare"
        jobs._run_job(job, OFFLINE)
        sheet = likeness.sheet_of(identity(room, cid))
        assert sheet["catalog_visual_identity"] == inherited
        assert {k: sheet[k] for k in inherited} == inherited
        if not attempt:
            response = client.patch("/api/character-catalog/" + cid, json={"brief": "Mecânica"})
            assert response.status_code == 200


def test_queued_studio_video_reuses_existing_view_cycle(tmp_db, tmp_path):
    room, card_id, prep = studio()
    path = tmp_path / "giro.mp4"
    path.write_bytes(b"preview")
    with db.session() as conn:
        db.cancel_job(conn, prep)
        clip = db.insert_image(conn, adventure_id=room, action_seq=-1, kind="turnaround_clip",
                               file_path=str(path), ref_id=card_id, media_type="video/mp4")
        card = db.get_card(conn, room, card_id)
        sheet = likeness.sheet_of(card)
        sheet["reference"] = {"turnaround": {"split_image_id": "frame", "clip_image_id": clip["id"]}}
        db.update_card(conn, room, card_id, {"sheet": json.dumps(sheet)})
        job = jobs.enqueue(conn, "turnaround_clip", room, card_id, {"source_image_id": "frame", "prompt": "rotating"})
    jobs._run_job(claim(), OFFLINE)
    result = get(job["id"])["result"]
    assert result["kept"] and result["clip"]["id"] == clip["id"]
