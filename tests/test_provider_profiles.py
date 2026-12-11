"""Testes de perfis de provedores: CRUD, reaproveitamento de API entre modalidades,
troca instantânea, captura do setup atual, sincronização e segurança de credenciais."""

from __future__ import annotations

import json

import httpx
import pytest

from app import auth, db, deps, provider_profiles, settings_store


@pytest.fixture()
def auth_token(admin_token):
    return admin_token


def test_vision_llm_cfg_uses_gemini_when_the_narrator_cannot_see(client):
    with db.session() as conn:
        db.set_setting(conn, provider_profiles.PROFILES_KEY, json.dumps([{
            "id": "google-gemini",
            "provider_id": "gemini",
            "base_url": "https://example.test/v1",
            "api_key": "secret-key",
            "llm": {"model_alias": "models/gemini-3-flash-preview"},
        }]))
        cfg = provider_profiles.vision_llm_cfg(
            conn, current_model="upstage/solar-mini4:free")
        same = provider_profiles.vision_llm_cfg(
            conn, current_model="models/gemini-3-flash-preview")
    assert cfg == {
        "base_url": "https://example.test/v1",
        "api_key": "secret-key",
        "model_alias": "models/gemini-3-flash-preview",
    }
    assert same is None


def test_non_admin_cannot_modify_profiles(client):
    cfg = auth.auth_config()
    tok = auth.make_token("player1", cfg["secret"], 24)
    user_hdr = {"Authorization": f"Bearer {tok}"}
    r = client.post("/api/settings/profiles", json={"name": "Nope"}, headers=user_hdr)
    assert r.status_code == 403


def test_list_profiles_empty_and_multimodal_templates(client):
    resp = client.get("/api/settings/profiles")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["profiles"] == []
    assert body["active"] == {"llm": None, "image": None, "voice": None, "embeddings": None}

    templates = {t["id"]: t for t in body["templates"]}
    assert set(templates["openai"]["capabilities"]) == {"llm", "image", "voice", "embeddings"}
    assert set(templates["together"]["capabilities"]) == {"llm", "image", "embeddings"}
    assert set(templates["groq"]["capabilities"]) == {"llm", "voice"}
    assert set(templates["openrouter"]["capabilities"]) == {"llm", "image", "embeddings"}
    assert set(templates["gemini"]["capabilities"]) == {"llm", "image", "embeddings"}


def test_create_activate_reuse_single_api_key_across_all_four_modalities(client):
    secret = "sk-openai-shared-9999"
    resp = client.post("/api/settings/profiles", json={
        "name": "OpenAI Principal",
        "provider_id": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": secret,
        "capabilities": ["llm", "image", "voice", "embeddings"],
        "llm": {"model_alias": "gpt-4o-mini"},
        "image": {"provider": "openai_compatible", "model": "gpt-image-1", "size": "1024x1024"},
        "voice": {
            "tts_model": "gpt-4o-mini-tts",
            "stt_model": "whisper-1",
            "narrator_voice": "nova",
            "voices": ["alloy", "nova", "shimmer"],
        },
        "embeddings": {"model": "text-embedding-3-small"},
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()
    prof = data["profile"]
    prof_id = prof["id"]

    # Chave nunca sai em texto claro
    assert secret not in resp.text
    assert prof["api_key_set"] is True
    assert prof["api_key"] and "9999" in prof["api_key"]

    # Ativa em todas as 4 modalidades (body vazio usa todas as capabilities)
    act = client.post(f"/api/settings/profiles/{prof_id}/activate", json={})
    assert act.status_code == 200, act.text
    act_body = act.json()
    assert secret not in act.text
    assert set(act_body["activated"]) == {"llm", "image", "voice", "embeddings"}
    assert act_body["active"] == {
        "llm": prof_id,
        "image": prof_id,
        "voice": prof_id,
        "embeddings": prof_id,
    }

    # Confere no servidor que a MESMA api_key foi reaproveitada nas 4 modalidades
    with db.session() as conn:
        llm_cfg = settings_store.effective_llm_settings(conn)
        img_cfg = settings_store.effective_image_settings(conn)
        voice_cfg = settings_store.effective_voice_settings(conn)
        emb_cfg = settings_store.effective_embeddings_settings(conn)

    assert llm_cfg["base_url"] == "https://api.openai.com/v1"
    assert llm_cfg["api_key"] == secret
    assert llm_cfg["model_alias"] == "gpt-4o-mini"

    assert img_cfg["provider"] == "openai_compatible"
    assert img_cfg["openai_base_url"] == "https://api.openai.com/v1"
    assert img_cfg["openai_api_key"] == secret
    assert img_cfg["openai_model"] == "gpt-image-1"

    assert voice_cfg["base_url"] == "https://api.openai.com/v1"
    assert voice_cfg["api_key"] == secret
    assert voice_cfg["tts_model"] == "gpt-4o-mini-tts"
    assert voice_cfg["narrator_voice"] == "nova"
    assert "nova" in voice_cfg["voices"]

    assert emb_cfg["base_url"] == "https://api.openai.com/v1"
    assert emb_cfg["api_key"] == secret
    assert emb_cfg["model"] == "text-embedding-3-small"


def test_switch_profiles_without_losing_keys_and_rotate_key_propagates(client):
    openai_key = "sk-openai-keep-1111"
    or_key = "sk-openrouter-keep-2222"

    r1 = client.post("/api/settings/profiles", json={
        "name": "OpenAI",
        "provider_id": "openai",
        "base_url": "https://api.openai.com/v1",
        "api_key": openai_key,
        "capabilities": ["llm", "embeddings"],
        "llm": {"model_alias": "gpt-4o-mini"},
        "embeddings": {"model": "text-embedding-3-small"},
    })
    openai_id = r1.json()["profile"]["id"]

    r2 = client.post("/api/settings/profiles", json={
        "name": "OpenRouter",
        "provider_id": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": or_key,
        "capabilities": ["llm"],
        "llm": {"model_alias": "anthropic/claude-3.7-sonnet"},
    })
    or_id = r2.json()["profile"]["id"]

    # Ativa OpenAI em LLM + Embeddings
    assert client.post(f"/api/settings/profiles/{openai_id}/activate", json={}).status_code == 200

    # Troca SÓ LLM para OpenRouter
    sw = client.post(f"/api/settings/profiles/{or_id}/activate", json={"kinds": ["llm"]})
    assert sw.status_code == 200
    assert sw.json()["active"]["llm"] == or_id
    assert sw.json()["active"]["embeddings"] == openai_id

    with db.session() as conn:
        assert settings_store.effective_llm_settings(conn)["api_key"] == or_key
        assert settings_store.effective_llm_settings(conn)["model_alias"] == "anthropic/claude-3.7-sonnet"
        assert settings_store.effective_embeddings_settings(conn)["api_key"] == openai_key

    # Volta LLM para OpenAI em 1 clique — chave e modelo originais intactos
    back = client.post(f"/api/settings/profiles/{openai_id}/activate", json={"kinds": ["llm"]})
    assert back.status_code == 200
    with db.session() as conn:
        assert settings_store.effective_llm_settings(conn)["api_key"] == openai_key
        assert settings_store.effective_llm_settings(conn)["model_alias"] == "gpt-4o-mini"

    # Rotaciona a chave no perfil OpenAI -> propaga automaticamente para LLM e Embeddings ativos
    rotated = "sk-openai-rotated-7777"
    upd = client.put(f"/api/settings/profiles/{openai_id}", json={"api_key": rotated})
    assert upd.status_code == 200, upd.text
    assert rotated not in upd.text
    assert set(upd.json()["synced"]) == {"llm", "embeddings"}
    with db.session() as conn:
        assert settings_store.effective_llm_settings(conn)["api_key"] == rotated
        assert settings_store.effective_embeddings_settings(conn)["api_key"] == rotated


def test_tab_save_syncs_model_to_active_profile_and_unlinks_on_host_change(client):
    r1 = client.post("/api/settings/profiles", json={
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "api_key": "sk-openai-sync-3333",
        "capabilities": ["llm"],
        "llm": {"model_alias": "gpt-4o-mini"},
    })
    openai_id = r1.json()["profile"]["id"]
    client.post(f"/api/settings/profiles/{openai_id}/activate", json={"kinds": ["llm"]})

    # Troca o modelo na aba LLM e salva -> perfil lembra o modelo novo
    put = client.put("/api/settings/llm", json={"model_alias": "gpt-4.1-mini"})
    assert put.status_code == 200

    profs = client.get("/api/settings/profiles").json()
    assert profs["active"]["llm"] == openai_id
    assert profs["profiles"][0]["llm"]["model_alias"] == "gpt-4.1-mini"

    # Se trocar URL para outro host na aba, desvincula o perfil ativo sem corromper o perfil salvo
    put2 = client.put("/api/settings/llm", json={"base_url": "https://api.deepseek.com/v1", "model_alias": "deepseek-chat"})
    assert put2.status_code == 200
    profs2 = client.get("/api/settings/profiles").json()
    assert profs2["active"]["llm"] is None
    assert profs2["profiles"][0]["base_url"] == "https://api.openai.com/v1"
    assert profs2["profiles"][0]["llm"]["model_alias"] == "gpt-4.1-mini"


def test_a_new_address_never_keeps_the_key_of_the_old_server(client):
    """Produção, 2026-12-03: a aba trocou a OpenAI pela Nous, a chave da OpenAI
    ficou e passou a ir para a Nous (401 em todo turno)."""
    ids = {}
    for name, url, key in (("OpenAI", "https://api.openai.com/v1", "sk-openai-old-1111"),
                           ("Nous", "https://inference-api.nousresearch.com/v1", "sk-nous-own-2222")):
        ids[name] = client.post("/api/settings/profiles", json={
            "name": name, "base_url": url, "api_key": key, "capabilities": ["llm"],
            "llm": {"model_alias": "m"}}).json()["profile"]["id"]
    client.post(f"/api/settings/profiles/{ids['OpenAI']}/activate", json={"kinds": ["llm"]})

    def key_and_active():
        with db.session() as conn:
            return (settings_store.effective_llm_settings(conn)["api_key"],
                    provider_profiles.list_profiles(conn)["active"]["llm"])

    # Endereço de um perfil salvo, com a chave mascarada que a tela reenvia.
    put = client.put("/api/settings/llm", json={
        "base_url": "https://inference-api.nousresearch.com/v1", "api_key": "sk-…1111",
        "model_alias": "deepseek"})
    assert put.status_code == 200, put.text
    assert key_and_active() == ("sk-nous-own-2222", ids["Nous"])

    # Endereço que nenhum perfil conhece: a chave antiga sai, não vai para lá.
    client.put("/api/settings/llm", json={"base_url": "https://api.deepseek.com/v1"})
    key, active = key_and_active()
    assert key not in ("sk-nous-own-2222", "sk-openai-old-1111") and active is None

    # Chave digitada junto com o endereço vale; mesmo servidor mantém a chave.
    client.put("/api/settings/llm", json={"base_url": "https://api.x.test/v1", "api_key": "sk-typed-3333"})
    assert key_and_active()[0] == "sk-typed-3333"
    client.put("/api/settings/llm", json={"base_url": "https://api.x.test/v2", "model_alias": "other"})
    assert key_and_active()[0] == "sk-typed-3333"


def test_embeddings_voice_and_image_forms_follow_the_same_key_rule(client):
    forms = {
        "embeddings": ("/api/settings/embeddings", "base_url", "api_key", {},
                       lambda conn: settings_store.effective_embeddings_settings(conn)["api_key"]),
        "voice": ("/api/settings/voice", "base_url", "api_key", {},
                  lambda conn: settings_store.configured_voice_settings(conn)["api_key"]),
        "image": ("/api/settings/image", "openai_base_url", "openai_api_key", {"provider": "openai_compatible"},
                  lambda conn: settings_store.effective_image_settings(conn)["openai_api_key"]),
    }
    saved = client.post("/api/settings/profiles", json={
        "name": "Nous", "base_url": "https://inference-api.nousresearch.com/v1", "api_key": "sk-nous-own-2222",
        "capabilities": ["llm", "image", "embeddings"]}).json()["profile"]["id"]
    for kind, (path, url_field, key_field, extra, read_key) in forms.items():
        first = client.put(path, json={**extra, url_field: "https://api.openai.com/v1", key_field: "sk-openai-old-1111"})
        assert first.status_code == 200, first.text
        # Mesmo servidor: a chave fica.
        client.put(path, json={**extra, url_field: "https://api.openai.com/v1/"})
        with db.session() as conn:
            assert read_key(conn) == "sk-openai-old-1111", kind
        # Endereço de um perfil salvo, com a chave mascarada que a tela reenvia.
        client.put(path, json={**extra, url_field: "https://inference-api.nousresearch.com/v1", key_field: "sk-…1111"})
        with db.session() as conn:
            assert read_key(conn) == "sk-nous-own-2222", kind
            active = provider_profiles.list_profiles(conn)["active"][kind]
        # A voz não é uma modalidade desse perfil: ele empresta a chave, não vira o ativo.
        assert active == (None if kind == "voice" else saved), kind
        # Endereço que ninguém conhece: nenhuma das chaves salvas vai para lá.
        client.put(path, json={**extra, url_field: "https://api.unknown.test/v1"})
        with db.session() as conn:
            assert read_key(conn) not in ("sk-openai-old-1111", "sk-nous-own-2222"), kind


def test_discover_reuses_saved_profile_key_without_leaking_to_other_hosts(client):
    or_key = "sk-or-discover-5555"
    r = client.post("/api/settings/profiles", json={
        "name": "OpenRouter",
        "provider_id": "openrouter",
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": or_key,
        "capabilities": ["llm"],
    })
    or_id = r.json()["profile"]["id"]

    seen_auth: list[tuple[str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json={"data": [{"id": "openai/gpt-4o-mini"}]})

    client.app.dependency_overrides[deps.get_http_transport] = lambda: httpx.MockTransport(handler)
    try:
        # 1. Por profile_id explícito
        d1 = client.post("/api/settings/models/discover", json={"kind": "llm", "profile_id": or_id})
        assert d1.status_code == 200 and d1.json()["status"] == "ok"
        assert seen_auth[-1] == ("https://openrouter.ai/api/v1/models", f"Bearer {or_key}")

        # 2. Por base_url idêntica a um perfil salvo (mesmo sem profile_id)
        d2 = client.post("/api/settings/models/discover", json={
            "kind": "llm",
            "base_url": "https://openrouter.ai/api/v1",
        })
        assert d2.status_code == 200 and d2.json()["status"] == "ok"
        assert seen_auth[-1] == ("https://openrouter.ai/api/v1/models", f"Bearer {or_key}")

        # 3. Host diferente com profile_id -> NUNCA envia a chave do perfil para outro host
        d3 = client.post("/api/settings/models/discover", json={
            "kind": "llm",
            "profile_id": or_id,
            "base_url": "https://evil.example/v1",
        })
        assert d3.status_code == 200
        assert seen_auth[-1] == ("https://evil.example/v1/models", None)
    finally:
        client.app.dependency_overrides.pop(deps.get_http_transport, None)


def test_capture_current_preserves_distinct_local_keys_and_restores(client):
    # Configura chaves distintas em LLM e Voz (como na VM local)
    assert client.put("/api/settings/llm", json={
        "base_url": "http://vm.local:1234/v1",
        "api_key": "local-llm-secret-aaa",
        "model_alias": "qwen-local",
    }).status_code == 200
    assert client.put("/api/settings/voice", json={
        "base_url": "http://127.0.0.1:8001/v1",
        "api_key": "local-voice-secret-bbb",
        "tts_model": "omnivoice",
        "stt_model": "whisper-1",
    }).status_code == 200
    assert client.put("/api/settings/embeddings", json={
        "base_url": "http://127.0.0.1:8091/v1",
        "model": "Qwen3-Embedding-0.6B",
    }).status_code == 200

    cap = client.post("/api/settings/profiles/capture-current", json={"name": "Local VM"})
    assert cap.status_code == 200, cap.text
    assert "local-llm-secret-aaa" not in cap.text
    assert "local-voice-secret-bbb" not in cap.text
    local_id = cap.json()["profile"]["id"]

    # Troca para outro provedor (sobrescreve tudo)
    ext = client.post("/api/settings/profiles", json={
        "name": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "api_key": "gsk-external-9999",
        "capabilities": ["llm", "voice"],
        "llm": {"model_alias": "llama-3.3-70b-versatile"},
        "voice": {"tts_model": "playai-tts", "narrator_voice": "Fritz-PlayAI", "voices": ["Fritz-PlayAI"]},
    }).json()["profile"]["id"]
    client.post(f"/api/settings/profiles/{ext}/activate", json={})

    # Restaura o perfil capturado "Local VM" -> ambas as chaves locais distintas voltam certinhas!
    restored = client.post(f"/api/settings/profiles/{local_id}/activate", json={})
    assert restored.status_code == 200, restored.text
    with db.session() as conn:
        assert settings_store.effective_llm_settings(conn)["base_url"] == "http://vm.local:1234/v1"
        assert settings_store.effective_llm_settings(conn)["api_key"] == "local-llm-secret-aaa"
        assert settings_store.effective_voice_settings(conn)["base_url"] == "http://127.0.0.1:8001/v1"
        assert settings_store.effective_voice_settings(conn)["api_key"] == "local-voice-secret-bbb"


def test_delete_profile_clears_active_reference(client):
    r = client.post("/api/settings/profiles", json={
        "name": "Temp",
        "base_url": "https://api.openai.com/v1",
        "api_key": "sk-temp-1234",
        "capabilities": ["llm"],
    })
    pid = r.json()["profile"]["id"]
    client.post(f"/api/settings/profiles/{pid}/activate", json={"kinds": ["llm"]})

    deleted = client.delete(f"/api/settings/profiles/{pid}")
    assert deleted.status_code == 200
    body = deleted.json()
    assert body["profiles"] == []
    assert body["active"]["llm"] is None


def test_unknown_profile_answers_404_in_portuguese(client):
    """Perfil que não existe: 404 com código estável, não um erro interno."""
    for call in (
        lambda: client.post("/api/settings/profiles/nao-existe/activate", json={}),
        lambda: client.put("/api/settings/profiles/nao-existe", json={"name": "Outro"}),
        lambda: client.delete("/api/settings/profiles/nao-existe"),
    ):
        res = call()
        assert res.status_code == 404, res.text
        error = res.json()["error"]
        assert error["code"] == "profile_not_found"
        assert "não encontrado" in error["message"]
