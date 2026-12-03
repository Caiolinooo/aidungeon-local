"""LoRA de estilo escolhido pela IA: biblioteca local primeiro, CivitAI depois, dentro do orçamento."""

from __future__ import annotations

import json

import httpx
import pytest

from app import db, image_client, lora_scout, runtime_provisioning, settings_store
from app.sim import state as sim_state, world

from conftest import TEST_AUTH_USER

SHA = "a" * 64
KLEIN = {"provider": "comfyui", "comfyui_engine": "flux2_klein", "comfyui_base_url": "http://comfy.test"}


def model(model_id, name, *, base="Flux.2 Klein 4B", tags=("style",), mb=88, words=("ink style",),
          downloads=100, file_name=None, **extra):
    return {
        "id": model_id, "name": name, "type": "LORA", "tags": list(tags), "nsfw": False,
        "stats": {"downloadCount": downloads}, **extra,
        "modelVersions": [{
            "id": model_id * 10, "name": "v1", "baseModel": base, "trainedWords": list(words),
            "files": [{"name": file_name or f"lora{model_id}.safetensors", "sizeKB": mb * 1024, "type": "Model",
                       "hashes": {"SHA256": SHA.upper()},
                       "downloadUrl": f"https://civitai.com/api/download/models/{model_id * 10}"}],
        }],
    }


@pytest.fixture(autouse=True)
def clean():
    lora_scout.reset()
    yield
    lora_scout.reset()


def test_engine_decides_which_loras_fit():
    assert lora_scout.bases_for(KLEIN) == ("Flux.2 Klein 4B", "Flux.2 Klein 4B-base")
    nine = {**KLEIN, "comfyui_flux2": {"unet": "flux-2-klein-9B-fp8.safetensors"}}
    assert lora_scout.bases_for(nine) == ("Flux.2 Klein 9B", "Flux.2 Klein 9B-base")
    assert lora_scout.bases_for({**KLEIN, "comfyui_engine": "z_image_turbo"}) == ("ZImageTurbo",)
    assert lora_scout.bases_for({**KLEIN, "comfyui_engine": "checkpoint"}) == ()
    assert lora_scout.bases_for({**KLEIN, "provider": "openai_compatible"}) == ()


def test_budget_follows_the_card():
    assert lora_scout.budget_mb({"vram_total_mib": 23034}) == 700
    assert lora_scout.budget_mb({"vram_total_mib": 12288}) == 400
    assert lora_scout.budget_mb({"vram_total_mib": 8192}) == 250
    assert lora_scout.budget_mb({"vram_total_mib": None}) == 150


def test_people_minors_wrong_base_and_heavy_files_never_become_candidates():
    bases = lora_scout.ENGINE_BASES["flux2_klein"]
    items = [
        model(1, "Dark Fantasy Painting"),
        model(2, "Famous Actress", poi=True),
        model(3, "Some style", minor=True),
        model(4, "Hero of the Show", tags=("character", "anime")),
        model(5, "Sketch for SDXL", base="SDXL 1.0"),
        model(6, "Huge style", mb=900),
        model(7, "Pickle style", file_name="style.ckpt"),
        model(8, "Cute teen girl style"),
        model(9, "Adult pinup style", nsfw=True),
        model(10, "Schoolgirl look", words=("young girl",)),
    ]
    limit = 700 * 1024 * 1024
    sfw = lora_scout._candidates({"items": items}, "civitai", bases, False, limit)
    assert [row["name"] for row in sfw] == ["Dark Fantasy Painting (v1)"]
    assert sfw[0]["file"]["sha256"] == SHA and sfw[0]["words"] == ["ink style"]
    adult = lora_scout._candidates({"items": items}, "civitai", bases, True, limit)
    assert {row["name"] for row in adult} == {"Dark Fantasy Painting (v1)", "Adult pinup style (v1)"}


def test_world_lora_keeps_trigger_and_the_auto_mark():
    rows = world.clean_loras([{"name": "a.safetensors", "strength": 0.7, "trigger": " ink style ", "auto": True},
                              {"name": "b.safetensors"}])
    assert rows == [{"name": "a.safetensors", "strength": 0.7, "trigger": "ink style", "auto": True},
                    {"name": "b.safetensors", "strength": 0.8}]
    with pytest.raises(ValueError):
        world.clean_loras([{"name": "a.safetensors", "trigger": "x" * 161}])


@pytest.fixture()
def scout_world(tmp_db, tmp_path, monkeypatch):
    """Aventura, ComfyUI de mentira em disco e CivitAI de mentira na rede."""
    root = tmp_path / "ComfyUI"
    (root / "models" / "loras").mkdir(parents=True)
    monkeypatch.setattr(settings_store, "effective_image_settings", lambda conn: dict(KLEIN))
    monkeypatch.setattr(lora_scout, "budget_mb", lambda hardware=None: 700)
    searches, downloads, asked = [], [], []

    def civitai(request: httpx.Request) -> httpx.Response:
        searches.append((request.url.host, dict(request.url.params.multi_items())))
        query = request.url.params.get("query")
        items = [model(1, "Dark Fantasy Painting", downloads=900),
                 model(2, "Famous Actress", poi=True)] if query == "dark fantasy" else []
        return httpx.Response(200, json={"items": items})

    def fetch(url, dest, sha256, retries=3, expected_bytes=None, auth_header=None, **kwargs):
        downloads.append((url, sha256, auth_header))
        with open(dest, "wb") as handle:
            handle.truncate(expected_bytes)

    monkeypatch.setattr(runtime_provisioning, "fetch_pinned", fetch)
    replies = []

    def ask(llm_cfg, system, payload, transport):
        asked.append(payload)
        return replies.pop(0)

    monkeypatch.setattr(lora_scout, "_ask", ask)
    with db.session() as conn:
        adventure = db.insert_adventure(conn, title="Reino das Cinzas", owner=TEST_AUTH_USER,
                                        plot_essentials="Um reino sombrio de castelos e magia antiga.")
    return {"root": root, "adventure": adventure["id"], "transport": httpx.MockTransport(civitai),
            "searches": searches, "downloads": downloads, "asked": asked, "replies": replies}


def test_nothing_local_so_it_searches_downloads_and_attaches(scout_world):
    env = scout_world
    env["replies"] += [
        {"local": "", "queries": ["Dark Fantasy", "Famous Actress Name Here Too Long"], "strength": 0.6,
         "why": "Pintura sombria."},
        {"pick": "civitai:1:10", "strength": 0.75, "why": "Combina com o reino sombrio."},
    ]
    result = lora_scout.choose("adventure", env["adventure"], transport=env["transport"], root=env["root"])

    assert result["state"] == "done" and result["picked"]["source"] == "civitai"
    assert result["picked"]["name"] == "lora1.safetensors" and result["picked"]["strength"] == 0.75
    assert result["queries"] == ["dark fantasy"]
    assert (env["root"] / "models" / "loras" / "lora1.safetensors").stat().st_size == 88 * 1024 * 1024
    assert env["downloads"] == [("https://civitai.com/api/download/models/10", SHA, None)]
    # Os dois sites são consultados, só com a base do motor em uso, e sem conteúdo adulto.
    hosts = {host for host, _ in env["searches"]}
    assert hosts == {"civitai.com", "civitai.red"}
    assert all(params["nsfw"] == "false" and params["types"] == "LORA" for _, params in env["searches"])
    # A pessoa real nunca chega ao modelo como opção.
    assert [row["id"] for row in env["asked"][1]["candidates"]] == ["civitai:1:10"]

    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, env["adventure"]))
        assert world.loras(sim) == [{"name": "lora1.safetensors", "strength": 0.75,
                                     "trigger": "ink style", "auto": True}]
        assert lora_scout.library(conn)["lora1.safetensors"]["base"] == "Flux.2 Klein 4B"


def test_a_known_local_lora_is_reused_without_searching(scout_world):
    env = scout_world
    (env["root"] / "models" / "loras" / "ink.safetensors").write_bytes(b"x")
    with db.session() as conn:
        lora_scout._remember(conn, "ink.safetensors", {
            "title": "Ink Wash", "base": "Flux.2 Klein 4B", "tags": ["style"], "words": ["ink wash"],
            "page_url": "https://civitai.com/models/7", "source": "civitai", "bytes": 1})
        lora_scout._remember(conn, "other-engine.safetensors", {"title": "SDXL thing", "base": "SDXL 1.0"})
    env["replies"].append({"local": "ink.safetensors", "queries": ["ink"], "strength": 2, "why": "Já serve."})
    result = lora_scout.choose("adventure", env["adventure"], transport=env["transport"], root=env["root"])

    assert result["state"] == "done" and result["picked"]["source"] == "local"
    assert result["picked"]["strength"] == 1.0 and result["picked"]["trigger"] == "ink wash"
    assert [item["file"] for item in env["asked"][0]["installed"]] == ["ink.safetensors"]
    assert env["searches"] == [] and env["downloads"] == []


def test_no_fit_means_no_lora_and_manual_ones_stay(scout_world):
    env = scout_world
    with db.session() as conn:
        adventure = db.get_adventure(conn, env["adventure"])
        sim = sim_state.load(adventure)
        sim["world"] = {"image_loras": [{"name": "mine.safetensors", "strength": 0.5}]}
        db.set_sim_state(conn, env["adventure"], sim)
    env["replies"] += [{"local": "", "queries": ["dark fantasy"]}, {"pick": "", "why": "Nada combina."}]
    result = lora_scout.choose("adventure", env["adventure"], transport=env["transport"], root=env["root"])
    assert result["state"] == "none" and result["why"] == "Nada combina." and env["downloads"] == []
    with db.session() as conn:
        assert world.loras(sim_state.load(db.get_adventure(conn, env["adventure"]))) == [
            {"name": "mine.safetensors", "strength": 0.5}]


def test_unsupported_engine_does_not_call_anyone(scout_world, monkeypatch):
    env = scout_world
    monkeypatch.setattr(settings_store, "effective_image_settings",
                        lambda conn: {**KLEIN, "comfyui_engine": "checkpoint"})
    result = lora_scout.choose("adventure", env["adventure"], transport=env["transport"], root=env["root"])
    assert result["state"] == "unsupported" and env["asked"] == [] and env["searches"] == []


def test_automatic_choice_runs_once_and_only_when_switched_on(scout_world, monkeypatch):
    env = scout_world
    started = []
    monkeypatch.setattr(lora_scout, "start", lambda kind, target: started.append((kind, target)))
    with db.session() as conn:
        assert settings_store.game_settings(conn)["auto_lora"] is False
        assert image_client.world_loras(conn, dict(KLEIN), env["adventure"]) == []
        assert started == []
        lora_scout.reset()
        settings_store.apply_game_update(conn, {"auto_lora": True})
        assert settings_store.game_settings(conn)["preset"] == "efficient"
        image_client.world_loras(conn, dict(KLEIN), env["adventure"])
        image_client.world_loras(conn, dict(KLEIN), env["adventure"])
        assert started == [("adventure", env["adventure"])]
        # Resultado gravado para este motor: não procura de novo.
        lora_scout.reset()
    lora_scout._finish("adventure", env["adventure"], {"state": "none", "engine": "flux2_klein"})
    lora_scout.reset()
    with db.session() as conn:
        image_client.world_loras(conn, dict(KLEIN), env["adventure"])
        assert started == [("adventure", env["adventure"])]
        lora_scout.reset()
        image_client.world_loras(conn, {**KLEIN, "comfyui_engine": "z_image_turbo"}, env["adventure"])
        assert len(started) == 2


def test_trigger_words_reach_the_prompt_settings(scout_world, monkeypatch):
    env = scout_world
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, env["adventure"]))
        sim["world"] = {"image_loras": [{"name": "ink.safetensors", "strength": 0.7, "trigger": "ink wash"}]}
        db.set_sim_state(conn, env["adventure"], sim)
        monkeypatch.setattr(image_client, "installed_loras", lambda cfg, transport=None: ["ink.safetensors"])
        cfg = image_client.effective_settings(conn, env["adventure"])
    assert cfg["lora_trigger"] == "ink wash" and cfg["comfyui_loras"][0]["name"] == "ink.safetensors"


def test_routes_show_the_state_and_only_the_owner_starts(scout_world, client, admin_token, monkeypatch):
    env = scout_world
    monkeypatch.setattr(lora_scout.model_library, "comfy_root", lambda conn: env["root"])
    started = []
    monkeypatch.setattr(lora_scout, "start", lambda kind, target: started.append((kind, target)) or {
        "state": "queued", "step": "Na fila"})
    client.headers["Authorization"] = f"Bearer {admin_token}"
    idle = client.get("/api/loras/auto", params={"adventure_id": env["adventure"]})
    assert idle.status_code == 200, idle.text
    assert idle.json()["state"] == "idle" and idle.json()["supported"] is True and idle.json()["loras"] == []
    queued = client.post("/api/loras/auto", json={"adventure_id": env["adventure"]})
    assert queued.status_code == 202 and queued.json()["state"] == "queued"
    assert started == [("adventure", env["adventure"])]
    assert client.get("/api/loras/auto").status_code == 400
    assert client.post("/api/loras/auto", json={"adventure_id": "nope"}).status_code == 404
    library = client.get("/api/loras/library").json()
    assert library["loras"] == [] and library["budget_mb"] == 700
