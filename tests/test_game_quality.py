"""Qualidade do jogo: preset, memória, relevância da imagem, modelo por função, itens e LoRA do mundo."""

from __future__ import annotations

import json

import httpx
import pytest

from app import db, image_client, item_meta, jobs, llm_client, settings_store
from app.routes import images as image_routes
from app.sim import world

from conftest import TEST_AUTH_USER


@pytest.fixture()
def admin(client, admin_token):
    client.headers["Authorization"] = f"Bearer {admin_token}"
    return client


def test_preset_sets_every_knob_and_one_change_makes_it_custom(admin):
    start = admin.get("/api/settings/game").json()
    assert start["preset"] == "efficient" and start["memory_depth"] == "standard"
    assert start["item_tiers"] is False and set(start["presets"]) == {"efficient", "balanced", "advanced"}

    balanced = admin.put("/api/settings/game", json={"preset": "balanced"}).json()
    assert (balanced["preset"], balanced["memory_depth"], balanced["image_relevance"]) == ("balanced", "enhanced", "high")
    assert balanced["item_tiers"] is True and balanced["item_artwork"] is False

    custom = admin.put("/api/settings/game", json={"item_artwork": True}).json()
    assert custom["preset"] == "custom" and custom["memory_depth"] == "enhanced"
    assert admin.put("/api/settings/game", json={"preset": "advanced"}).json()["preset"] == "advanced"
    assert admin.put("/api/settings/game", json={"memory_depth": "deep"}).status_code == 400
    assert admin.put("/api/settings/game", json={"preset": "turbo"}).status_code == 400


def test_only_the_admin_changes_the_game_settings(client):
    assert client.get("/api/settings/game").status_code == 200
    assert client.put("/api/settings/game", json={"preset": "advanced"}).status_code == 403
    assert client.put("/api/settings/llm/roles", json={"groups": {}}).status_code == 403


def test_memory_depth_moves_context_from_the_window_to_memory(tmp_db):
    with db.session() as conn:
        base = settings_store.runtime_config(conn)
        settings_store.apply_game_update(conn, {"memory_depth": "max"})
        deep = settings_store.runtime_config(conn)
    for key in ("memory_bank", "story_summary", "story_cards"):
        assert deep["budgets"][key] == int(base["budgets"][key] * 2.5)
    assert deep["memory_bank"]["top_k"] == int(base["memory_bank"]["top_k"] * 2.5)
    assert deep["budgets"]["ai_instructions"] == base["budgets"]["ai_instructions"]

    # A memória funda não passa de 40% do contexto: num contexto pequeno ela
    # cresce menos, e num muito pequeno fica como estava (nunca encolhe).
    budgets = {"memory_bank": 800, "story_summary": 800, "story_cards": 1600}
    bank = {"top_k": 12}
    settings_store._deepen(budgets, bank, "max", 12000)
    assert sum(budgets.values()) == 4800 and bank["top_k"] == 18
    small = {"memory_bank": 800, "story_summary": 800, "story_cards": 1600}
    settings_store._deepen(small, bank, "max", 4096)
    assert sum(small.values()) == 3200 and bank["top_k"] == 18


def test_image_relevance_adds_labelled_background_only():
    actions = [{"seq": n, "type": "continue", "text": f"Trecho {n}."} for n in range(1, 9)]
    actions.append({"seq": 9, "type": "see", "text": "foto"})
    adventure = {"story_summary": "O grupo fugiu da cidade em chamas."}
    assert image_routes.relevance_background("standard", adventure, actions, 9) == ""
    high = image_routes.relevance_background("high", adventure, actions, 9)
    assert high.startswith("Background for understanding only")
    assert "Trecho 4." in high and "Trecho 6." in high and "Trecho 3." not in high
    # Os dois últimos trechos já são o momento: não se repetem no fundo.
    assert "Trecho 7." not in high and "Story so far" not in high
    top = image_routes.relevance_background("max", adventure, actions, 9)
    assert "Story so far: O grupo fugiu da cidade em chamas." in top and "Trecho 1." in top
    assert image_routes.relevance_background("max", {}, actions[:2], 9) == ""


def test_each_function_can_have_its_own_model(admin):
    listed = admin.get("/api/settings/llm/roles").json()
    assert set(listed["groups"]) == {"story", "character", "state", "memory", "vision", "image_prompt",
                                     "world"}
    assert listed["groups"]["world"]["roles"] == ["life"]
    assert listed["groups"]["vision"]["roles"] == ["assets"]
    assert listed["groups"]["image_prompt"]["roles"] == ["image_prompt"]
    assert listed["groups"]["state"] == {
        "profile_id": "", "base_url": "", "model_alias": "", "api_key": None, "own": False,
        "effective": {"base_url": listed["main"]["base_url"], "model_alias": listed["main"]["model_alias"]},
        "roles": ["sim_intent", "turn_check"]}

    saved = admin.put("/api/settings/llm/roles", json={"groups": {
        "state": {"base_url": "http://127.0.0.1:1240/v1", "model_alias": "qwen-small", "api_key": "sk-state-9999"},
        "memory": {"model_alias": "resumidor"},
    }})
    assert saved.status_code == 200, saved.text
    state = saved.json()["groups"]["state"]
    assert state["own"] is True and state["api_key"] == "sk-…9999" and "sk-state-9999" not in saved.text

    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
    overrides = cfg["scheduler"]["role_overrides"]
    assert set(overrides) == {"sim_intent", "turn_check", "summary"}
    routed = llm_client.role_config(cfg, "turn_check")
    assert (routed["base_url"], routed["model_alias"], routed["api_key"]) == (
        "http://127.0.0.1:1240/v1", "qwen-small", "sk-state-9999")
    assert llm_client.role_config(cfg, "summary")["base_url"] == cfg["base_url"]
    assert llm_client.role_config(cfg, "summary")["model_alias"] == "resumidor"
    assert llm_client.role_config(cfg, "narrative")["model_alias"] == cfg["model_alias"]

    # Leitura de aparência e prompts de imagem também podem ir para outro modelo.
    admin.put("/api/settings/llm/roles", json={"groups": {
        "vision": {"base_url": "https://vision.test/v1", "model_alias": "olho", "api_key": "sk-vision-7777"},
        "image_prompt": {"model_alias": "tradutor"}}})
    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
    seen = llm_client.role_config(cfg, "assets")
    assert (seen["base_url"], seen["model_alias"], seen["api_key"]) == (
        "https://vision.test/v1", "olho", "sk-vision-7777")
    assert llm_client.role_config(cfg, "image_prompt")["model_alias"] == "tradutor"
    assert llm_client.role_config(cfg, "image_prompt")["base_url"] == cfg["base_url"]

    # A chave mascarada que a tela reenvia não apaga a salva; base_url vazia volta ao principal.
    admin.put("/api/settings/llm/roles", json={"groups": {"state": {"api_key": "sk-…9999"}}})
    with db.session() as conn:
        assert settings_store.role_groups(conn)["state"]["api_key"] == "sk-state-9999"
    back = admin.put("/api/settings/llm/roles", json={"groups": {"state": {"base_url": "", "model_alias": ""}}})
    assert back.json()["groups"]["state"]["own"] is False and back.json()["groups"]["state"]["api_key"] is None
    assert admin.put("/api/settings/llm/roles", json={"groups": {"state": {"base_url": "ftp://x"}}}).status_code == 400
    assert admin.put("/api/settings/llm/roles", json={"groups": {"villain": {}}}).status_code == 400


def test_a_function_can_use_a_saved_profile(admin):
    """O perfil dá endereço e chave; a função só guarda qual perfil e, se quiser, outro modelo."""
    profile = admin.post("/api/settings/profiles", json={
        "name": "Nous", "base_url": "https://inference.test/v1", "api_key": "sk-nous-secret-1234",
        "capabilities": ["llm"], "llm": {"model_alias": "hermes-4"},
    }).json()
    profile_id = (profile.get("profile") or profile)["id"]

    saved = admin.put("/api/settings/llm/roles", json={"groups": {
        "character": {"profile_id": profile_id},
        "state": {"profile_id": profile_id, "model_alias": "hermes-small"},
    }})
    assert saved.status_code == 200, saved.text
    assert "sk-nous-secret-1234" not in saved.text
    groups = saved.json()["groups"]
    assert groups["character"]["own"] is True and groups["character"]["profile_id"] == profile_id
    assert groups["character"]["effective"] == {"base_url": "https://inference.test/v1", "model_alias": "hermes-4"}
    assert groups["state"]["effective"]["model_alias"] == "hermes-small"

    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
    gate = llm_client.role_config(cfg, "turn_gate")
    assert (gate["base_url"], gate["model_alias"], gate["api_key"]) == (
        "https://inference.test/v1", "hermes-4", "sk-nous-secret-1234")
    assert llm_client.role_config(cfg, "sim_intent")["model_alias"] == "hermes-small"
    assert llm_client.role_config(cfg, "narrative")["base_url"] == cfg["base_url"]

    assert admin.put("/api/settings/llm/roles", json={"groups": {"memory": {"profile_id": "nope"}}}).status_code == 400
    # Perfil apagado depois: a função volta ao modelo principal, sem erro.
    assert admin.delete(f"/api/settings/profiles/{profile_id}").status_code == 200
    after = admin.get("/api/settings/llm/roles").json()["groups"]["character"]
    assert after["own"] is False
    with db.session() as conn:
        assert "turn_gate" not in settings_store.effective_llm_settings(conn)["scheduler"]["role_overrides"]


def test_model_list_uses_the_key_typed_for_that_function(admin):
    from app.routes import settings as settings_routes

    admin.put("/api/settings/llm/roles", json={"groups": {
        "memory": {"base_url": "http://memory.test/v1", "model_alias": "resumidor", "api_key": "sk-memory-0001"}}})
    with db.session() as conn:
        same = settings_routes._resolve_discover_credentials(conn, "llm", None, "http://memory.test/v1/", None)
        other = settings_routes._resolve_discover_credentials(conn, "llm", None, "http://evil.test/v1", None)
    assert same[1] == "sk-memory-0001" and other[1] is None


def test_jev_can_be_switched_off_on_the_screen(admin):
    from app import jev

    listed = admin.get("/api/settings/llm/roles").json()["jev"]
    assert listed == {"installed": False, "ready": False, "model": jev.MODEL, "enabled": True}
    with db.session() as conn:
        assert settings_store.effective_llm_settings(conn)["jev"] is True

    off = admin.put("/api/settings/llm/roles", json={"jev": False})
    assert off.status_code == 200 and off.json()["jev"]["enabled"] is False
    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
    assert cfg["jev"] is False


def test_a_call_goes_to_the_model_of_its_function(admin):
    admin.put("/api/settings/llm/roles", json={"groups": {
        "memory": {"base_url": "http://memory.test/v1", "model_alias": "resumidor"}}})
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, json.loads(request.content)["model"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
    cfg = {**cfg, "base_url": "http://main.test/v1", "model_alias": "narrador"}
    transport = httpx.MockTransport(handler)
    llm_client.chat_completion(cfg, [{"role": "user", "content": "x"}], role="summary", transport=transport)
    llm_client.chat_completion(cfg, [{"role": "user", "content": "x"}], role="assistant", transport=transport)
    assert seen == [("memory.test", "resumidor"), ("main.test", "narrador")]


def _inventory(client, rows: list[dict]) -> str:
    made = client.post("/api/adventures", json={"title": "Aventura", "plot_essentials": "Reino de fantasia."}).json()
    adventure_id = made.get("id") or made["adventure"]["id"]
    path = f"/api/adventures/{adventure_id}/sim"
    assert client.put(path + "/pack", json={"pack": "d20"}).is_success
    assert client.put(path + "/actor", json={"inventory": rows}).is_success
    return adventure_id


def test_new_items_get_a_tier_and_an_icon_job(admin, monkeypatch):
    adventure_id = _inventory(admin, [{"name": "Pão", "qty": 2}, {"name": "Lâmina do Eclipse", "qty": 1}])
    path = f"/api/adventures/{adventure_id}/sim"
    view = admin.get(path).json()
    assert [item["name"] for item in view["items"]] == ["Pão", "Lâmina do Eclipse"]
    assert view["item_options"] == {"tiers": False, "artwork": False}
    assert all(item["image"] is None and not item["tier"] for item in view["items"])

    calls = []

    def classify(llm_cfg, items, **kwargs):
        calls.append([item["name"] for item in items])
        return {"Pão": "comum", "Lâmina do Eclipse": "épico"}

    monkeypatch.setattr(item_meta, "classify", classify)
    # Desligado: nada é classificado nem enfileirado.
    assert admin.post(path + "/items/enrich").json()["pending"] == 0 and calls == []

    admin.put("/api/settings/game", json={"item_tiers": True, "item_artwork": True})
    with db.session() as conn:
        db.set_setting(conn, "image.enabled", json.dumps(True))
    monkeypatch.setattr(jobs, "enqueue", lambda conn, type_, adv, ref, payload, **kw: queued.append((type_, ref, payload)))
    queued: list = []
    done = admin.post(path + "/items/enrich").json()
    assert calls == [["Pão", "Lâmina do Eclipse"]]
    tiers = {item["name"]: (item["tier"], item.get("tier_generated")) for item in done["items"]}
    assert tiers == {"Pão": ("comum", True), "Lâmina do Eclipse": ("épico", True)}
    assert [(kind, ref) for kind, ref, _ in queued] == [("item_image", item_meta.key_of("Pão")),
                                                        ("item_image", item_meta.key_of("Lâmina do Eclipse"))]
    assert "Lâmina do Eclipse" in queued[1][2]["prompt"] and done["pending"] == 2

    # Segunda chamada: os níveis já estão salvos, o classificador não roda de novo.
    admin.post(path + "/items/enrich")
    assert len(calls) == 1
    assert admin.get(path).json()["items"][1]["tier"] == "épico"

    # O ícone pronto aparece no inventário.
    with db.session() as conn:
        image = db.insert_image(conn, adventure_id=adventure_id, action_seq=-1, file_path="x.png",
                                prompt="icon", kind="item", ref_id=item_meta.key_of("Pão"))
        item_meta.attach_image(conn, adventure_id, "Pão", image["id"])
    items = admin.get(path).json()["items"]
    assert items[0]["image"]["id"] == image["id"] and items[1]["image"] is None


def test_classifier_reads_the_reply_and_survives_a_bad_one(monkeypatch):
    replies = iter(['{"items": [{"name": "pão", "tier": "Common"}, {"name": "Anel", "tier": "mythic"},'
                    ' {"name": "Outro", "tier": "raro"}]}', "não sei"])
    monkeypatch.setattr(llm_client, "chat_completion", lambda *a, **k: next(replies))
    items = [{"name": "Pão"}, {"name": "Anel"}]
    assert item_meta.classify({}, items) == {"Pão": "comum"}
    assert item_meta.classify({}, items) == {}
    assert item_meta.classify({}, []) == {}
    assert "sem texto" in item_meta.art_prompt({"name": "Anel", "description": "De prata."}, "aquarela")


def test_world_style_loras_reach_the_image_settings(admin, monkeypatch):
    clean, errors, _ = world.validate({"image_loras": [
        {"name": "aquarela.safetensors", "strength": 0.7}, {"name": "aquarela.safetensors"}]})
    assert not errors and clean["image_loras"] == [{"name": "aquarela.safetensors", "strength": 0.7}]
    assert world.validate({"image_loras": [{"name": "../x"}]})[1]
    assert world.validate({"image_loras": [{"name": "a", "strength": 9}]})[1]

    made = admin.post("/api/adventures", json={"title": "Aventura"}).json()
    adventure_id = made.get("id") or made["adventure"]["id"]
    with db.session() as conn:
        db.set_setting(conn, "image.provider", json.dumps("comfyui"))
        db.set_setting(conn, "image.comfyui_loras", json.dumps([{"name": "detalhe.safetensors", "strength": 1.0}]))
        sim = db.get_adventure(conn, adventure_id).get("sim_state") or {}
        sim["world"] = {"image_loras": [{"name": "aquarela.safetensors", "strength": 0.7},
                                        {"name": "sumiu.safetensors", "strength": 0.5}]}
        db.set_sim_state(conn, adventure_id, sim)

    monkeypatch.setattr(image_client, "installed_loras", lambda cfg, transport=None: None)
    with db.session() as conn:
        assert [l["name"] for l in image_client.effective_settings(conn)["comfyui_loras"]] == ["detalhe.safetensors"]
        unknown = image_client.effective_settings(conn, adventure_id)["comfyui_loras"]
    assert [l["name"] for l in unknown] == ["aquarela.safetensors", "sumiu.safetensors", "detalhe.safetensors"]

    # Arquivo que este ComfyUI não tem fica de fora, em vez de derrubar a imagem.
    monkeypatch.setattr(image_client, "installed_loras",
                        lambda cfg, transport=None: ["aquarela.safetensors", "detalhe.safetensors"])
    with db.session() as conn:
        known = image_client.effective_settings(conn, adventure_id)["comfyui_loras"]
    assert [l["name"] for l in known] == ["aquarela.safetensors", "detalhe.safetensors"]
