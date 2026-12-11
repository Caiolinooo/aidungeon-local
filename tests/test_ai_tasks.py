"""Instruções do mundo por tarefa da IA: cada texto chega só ao prompt da sua tarefa."""

from __future__ import annotations

import base64
import json
import uuid

import httpx

from app import action_check, db, game_engine, item_meta, jobs, npc_life, npc_profile, scene, world_map
from app.deps import get_http_transport
from app.sim import ai_tasks, state as sim_state, travel, world
from memory import summarizer

from conftest import TEST_AUTH_USER, add_action, image_english_echo, make_adventure, make_llm_transport

_PNG = ("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9Q"
        "z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")


def _mark(task: str) -> str:
    return f"MARCA-{task.replace('.', '-')}"


_TASKS = {task: _mark(task) for task in ai_tasks.TASKS}
_TASKS["image"] = {kind: _mark(f"image.{kind}") for kind in ai_tasks.IMAGE_TASKS}


def _adventure(**extra) -> dict:
    """Aventura com todas as tarefas marcadas, um NPC, um local e o personagem do jogador."""
    adv = make_adventure(title="Porto", owner=TEST_AUTH_USER, plot_essentials="Vila de pescadores.",
                         image_style="ink sketch", **extra)
    add_action(adv["id"], 0, "start", "O navio atraca no cais.")
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        world.install(sim, {"ai_tasks": _TASKS, "encounters": [{"name": "Contrabandistas", "description": "Três barcos."}],
                            "location_settings": {"encounter_chance": 1},
                            "factions": [{"id": "guarda", "name": "Guarda do Cais"}]})
        db.set_sim_state(conn, adv["id"], sim)
        npc = db.insert_card(conn, adv["id"], title="Ilsa", type="character", entry="Capitã do porto.",
                             portrait_prompt="weathered harbor captain")
        place = db.insert_card(conn, adv["id"], title="Cais", type="location", entry="Madeira podre.",
                               triggers=["cais"])
        fresh = db.get_adventure(conn, adv["id"])
    return {"adv": fresh, "npc": npc, "place": place}


def _others(text: str, own: str) -> list[str]:
    """Marcas de outras tarefas que vazaram para este prompt."""
    return [mark for task in ai_tasks.all_tasks() if (mark := _mark(task)) != _mark(own) and mark in text]


def _recorder(monkeypatch, reply: str = "") -> list[list[dict]]:
    calls: list[list[dict]] = []

    def fake(cfg, messages, **kwargs):
        calls.append(messages)
        return reply

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    return calls


def test_world_key_is_validated_capped_and_read_per_task():
    clean, errors, _warnings = world.validate({"ai_tasks": {
        "story": "  Frases   curtas. ", "item": "", "summary": "x" * 5000,
        "image": {"npc": "aquarela", "area": "y" * 900}}})
    assert errors == []
    assert clean["ai_tasks"]["story"] == "Frases curtas." and "item" not in clean["ai_tasks"]
    assert len(clean["ai_tasks"]["summary"]) == ai_tasks.MAX_CHARS
    assert len(clean["ai_tasks"]["image"]["area"]) == ai_tasks.IMAGE_MAX_CHARS
    _clean, errors, _warnings = world.validate({"ai_tasks": {"poesia": "x", "story": 3, "image": {"mapa": "x"}}})
    assert [error.split(":")[0] for error in errors] == ["ai_tasks.poesia", "ai_tasks.story", "ai_tasks.image.mapa"]

    sim = sim_state.empty()
    world.install(sim, {"ai_tasks": clean["ai_tasks"]})
    assert world.task_instructions(sim, "story") == "Frases curtas."
    assert world.task_instructions(sim, "image.npc") == "aquarela"
    assert world.task_instructions(sim, "dialogue") == "" and world.task_instructions(sim, "dialogue", block=True) == ""
    assert world.task_instructions(sim, "story", block=True).endswith("Frases curtas.")
    # A linha da aventura serve no lugar do estado carregado; sem mundo, nada.
    assert world.task_instructions({"sim_state": sim}, "story") == "Frases curtas."
    assert world.task_instructions(None, "story") == "" and world.task_instructions({}, "story") == ""


def test_story_and_action_check_get_their_own_text(tmp_db, monkeypatch):
    w = _adventure()
    capture: list = []
    events = list(game_engine.handle_action(w["adv"]["id"], "do", "olho o cais",
                                            transport=make_llm_transport(capture=capture), user=TEST_AUTH_USER))
    assert not [event for event in events if event.get("event") == "error"], events
    narrator = json.dumps(capture[-1]["messages"], ensure_ascii=False)
    assert _mark("story") in narrator and _others(narrator, "story") == []

    calls = _recorder(monkeypatch, '{"possible": true, "blockers": [], "risks": [], "notes": ""}')
    with db.session() as conn:
        adventure = db.get_adventure(conn, w["adv"]["id"])
        state = action_check.collect_state(conn, adventure, db.list_actions(conn, adventure["id"]),
                                           db.list_cards(conn, adventure["id"]), TEST_AUTH_USER)
    verdict = action_check.check_action("abro a porta com muito cuidado", "do", state,
                                        llm_cfg={}, transport=None, cfg={})
    assert verdict is not None and verdict.possible is True
    system, user = calls[0][0]["content"], calls[0][1]["content"]
    assert _mark("action_info") in system and _others(system, "action_info") == []
    assert "MARCA-" not in user and "task_instructions" not in user


def test_npc_mind_day_and_new_npc_prompts(tmp_db, monkeypatch):
    w = _adventure()
    messages = npc_life.mind_prompt([w["npc"]], [], reason="turn", adventure=w["adv"])
    assert _mark("npc_updates") in messages[0]["content"] and _others(messages[0]["content"], "npc_updates") == []
    assert "MARCA-" not in npc_life.mind_prompt([w["npc"]], [], reason="turn", adventure=None)[0]["content"]

    calls = _recorder(monkeypatch, '{"event": "Consertou a rede.", "mood": "calma", "reflection": ""}')
    npc_life._tick_one(w["adv"]["id"], w["npc"], {}, day=2, reflection_after=99, transport=None)
    assert _mark("npc_intents") in calls[0][0]["content"] and _others(calls[0][0]["content"], "npc_intents") == []

    calls.clear()
    npc_profile.run(w["adv"]["id"])
    assert calls, "o perfil do NPC não chamou o modelo"
    assert _mark("new_npc") in calls[0][0]["content"] and _others(json.dumps(calls[0]), "new_npc") == []


def test_dialogue_prompt_gets_the_dialogue_text(client, monkeypatch):
    w = _adventure()
    calls = _recorder(monkeypatch, "Bom dia, forasteiro.")
    from app.main import app
    app.dependency_overrides[get_http_transport] = lambda: None
    res = client.post(f"/api/adventures/{w['adv']['id']}/cards/{w['npc']['id']}/chat",
                      json={"text": "Bom dia!", "request_id": str(uuid.uuid4())})
    assert res.status_code == 200, res.text
    system = calls[0][0]["content"]
    assert _mark("dialogue") in system and _others(system, "dialogue") == []


def test_summary_prompt_gets_the_summary_text(tmp_db):
    w = _adventure()
    for seq in range(1, 4):
        add_action(w["adv"]["id"], seq, "continue", f"Action {seq}. " + "x" * 580)
    calls: list[dict] = []

    class Fake:
        def chat_completion(self, cfg, messages, **kwargs):
            calls.append({"messages": messages})
            return "Resumo."

    from app import settings_store
    with db.session() as conn:
        cfg = settings_store.runtime_config(conn)
        cfg["context_size"] = 3800 + 512 + 100
        summarizer.maybe_update(w["adv"]["id"], conn=conn, llm_client=Fake(), settings=cfg)
    prompt = next(call["messages"][0]["content"] for call in calls
                  if "running summary" in call["messages"][0]["content"])
    assert _mark("summary") in prompt and _others(prompt, "summary") == []


def test_location_item_and_encounter_get_their_text(tmp_db, monkeypatch):
    w = _adventure()
    seen: dict = {}

    def single_card(llm_cfg, **kwargs):
        seen.update(kwargs)
        return {"card": {"title": "Farol", "triggers": ["farol"], "entry": "Luz fraca."}}

    monkeypatch.setattr("app.assistant.generate_single_card", single_card)
    with db.session() as conn:
        world_map.generate_location(conn, w["adv"]["id"], name="Farol", llm_cfg={})
        visual = world_map.generate_location_prompt(conn, w["adv"]["id"], w["place"])
    assert _mark("location") in seen["instruction"] and _others(seen["instruction"], "location") == []
    assert _mark("image.location") in visual and _others(visual, "image.location") == []

    calls = _recorder(monkeypatch, '{"items": [{"name": "Pão", "tier": "comum"}]}')
    item_meta.classify({}, [{"name": "Pão"}],
                       instructions=world.task_instructions(w["adv"], "item", block=True))
    assert _mark("item") in calls[0][0]["content"] and _others(calls[0][0]["content"], "item") == []
    queued: list = []
    monkeypatch.setattr(jobs, "enqueue", lambda conn, type_, adv, ref, payload, **kw: queued.append(payload))
    with db.session() as conn:
        item_meta.queue_art(conn, db.get_adventure(conn, w["adv"]["id"]), [{"name": "Pão"}])
    assert _mark("image.item") in queued[0]["prompt"] and _others(queued[0]["prompt"], "image.item") == []

    # Encontro de viagem: a orientação vai junto da linha que o narrador recebe.
    with db.session() as conn:
        far = db.insert_card(conn, w["adv"]["id"], title="Vila Alta", type="location", entry="No morro.")
        info = travel.after_travel(conn, w["adv"]["id"], w["place"], far, user=TEST_AUTH_USER)
        sim = sim_state.load(db.get_adventure(conn, w["adv"]["id"]))
    assert info["encounter"] == {"name": "Contrabandistas", "hostile": False}
    line = next(row for row in sim["story_queue"] if "Contrabandistas" in row)
    assert line.endswith(_mark("encounter"))


def test_enrich_route_passes_the_item_text(client, admin_token, monkeypatch):
    client.headers["Authorization"] = f"Bearer {admin_token}"
    made = client.post("/api/adventures", json={"title": "Aventura", "plot_essentials": "Reino."}).json()
    path = f"/api/adventures/{made['id']}/sim"
    assert client.put(path + "/pack", json={"pack": "d20"}).is_success
    assert client.put(path + "/actor", json={"inventory": [{"name": "Pão", "qty": 2}]}).is_success
    assert client.post(path + "/world", json={"config": {"ai_tasks": {"item": _mark("item")}}}).is_success
    assert client.put("/api/settings/game", json={"item_tiers": True}).is_success
    got: dict = {}

    def classify(llm_cfg, items, **kwargs):
        got.update(kwargs)
        return {}

    monkeypatch.setattr(item_meta, "classify", classify)
    res = client.post(path + "/items/enrich")
    assert res.status_code == 200, res.text
    assert _mark("item") in got["instructions"]


def test_scene_and_portrait_prompts_get_the_art_direction(client, tmp_path, monkeypatch):
    w = _adventure()
    seen: dict = {}
    real = scene._prompt

    def spy(title, entry, style, *args, **kwargs):
        seen["style"] = style
        return real(title, entry, style, *args, **kwargs)

    monkeypatch.setattr(scene, "_prompt", spy)
    add_action(w["adv"]["id"], 1, "continue", "Você caminha pelo Cais sob a chuva.")
    with db.session() as conn:
        scene.sync_scene(conn, w["adv"]["id"])
    assert _mark("image.area") in seen["style"] and _others(seen["style"], "image.area") == []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/models"):
            return httpx.Response(200, json={"object": "list", "data": [{"id": "mock-model", "object": "model"}]})
        if path.endswith("/chat/completions"):
            payload = json.loads(request.content.decode("utf-8"))
            echo = image_english_echo(payload) if not payload.get("stream") else None
            return httpx.Response(200, json={"choices": [{"message": {"content": echo or "harbor captain portrait"}}]})
        if path.endswith("/sdapi/v1/txt2img"):
            return httpx.Response(200, json={"images": [_PNG], "parameters": {}})
        return httpx.Response(404, json={"error": path})

    with db.session() as conn:
        db.set_setting(conn, "image.storage_dir", json.dumps(str(tmp_path / "imgs")))
        conn.execute("DELETE FROM jobs")
    job = client.post(f"/api/adventures/{w['adv']['id']}/cards/{w['npc']['id']}/portrait").json()
    jobs.process_pending(httpx.MockTransport(handler))
    done = client.get(f"/api/adventures/{w['adv']['id']}/jobs/{job['id']}").json()
    assert done["status"] == "done", done
    with db.session() as conn:
        stored = db.get_image(conn, done["result"]["image"]["id"])
    assert base64.b64decode(_PNG)  # o PNG do dublê é válido
    assert stored["prompt"].startswith("ink sketch") and _mark("image.npc") in stored["prompt"]
    assert _others(stored["prompt"], "image.npc") == []


def test_region_image_task_is_gone_and_old_worlds_and_mods_still_validate():
    """Nenhuma geração ilustra região: a tarefa saiu da lista em vez de ficar sem efeito."""
    import pytest
    from app import mods, world_schema
    assert "region" not in ai_tasks.IMAGE_TASKS and "image.region" not in ai_tasks.all_tasks()
    assert set(ai_tasks.HELP) == set(ai_tasks.all_tasks())
    section = next(row for row in world_schema.schema()["sections"] if row["key"] == "ai_tasks")
    assert "image.region" not in [field["key"] for field in section["fields"]]

    # Mundo gravado antes: valida, instala e o texto da região não entra.
    old = {"story": "Frases curtas.", "image": {"region": "mapa em aquarela", "npc": "aquarela"}}
    clean, errors, _warnings = world.validate({"ai_tasks": old})
    assert errors == [] and clean["ai_tasks"] == {"story": "Frases curtas.", "image": {"npc": "aquarela"}}
    assert ai_tasks.clean({"image": {"region": "só isto"}}) == ({}, [])
    sim = sim_state.empty()
    world.install(sim, {"ai_tasks": old})
    assert world.task_instructions(sim, "image.region") == ""
    assert world.task_instructions(sim, "image.npc") == "aquarela"

    # Mod publicado antes: o pacote continua aceito, sem a tarefa.
    package = mods.normalize_package({"ai_tasks": {"dialogue": "Fale pouco.", "image": {"region": "x"}}})
    assert package["ai_tasks"] == {"dialogue": "Fale pouco."}
    with pytest.raises(ValueError):
        mods.normalize_package({"ai_tasks": {"image": {"region": "x"}}})  # só isso: pacote vazio

    # O que um mod antigo deixou no mundo ainda se tira (desligar devolve o de antes).
    tasks = {"image": {"region": "do mod", "npc": "aquarela"}}
    ai_tasks.put(tasks, "image.region", "")
    assert tasks == {"image": {"npc": "aquarela"}}
