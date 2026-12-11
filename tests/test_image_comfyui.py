"""FineView/Qwen 2.1 no ComfyUI: grafos, referências e erros reais da API."""

from __future__ import annotations

import json

import httpx
import pytest

from app import db, image_budget, image_client, jobs


def _cfg(tmp_path, **extra):
    cfg = {
        "provider": "comfyui",
        "comfyui_base_url": "http://comfy.test:8188",
        "comfyui_unet": "fineviewQWEN_qw21TurboFixed_3299367.safetensors",
        "comfyui_clip": "qwen3vl_8b_int8_convrot.safetensors",
        "comfyui_clip_type": "qwen_image",
        "comfyui_clip_device": "cpu",
        "comfyui_vae": "texture_fix_vae_for_qwen_image_2.1_bf16.safetensors",
        "comfyui_steps": 8,
        "comfyui_width": 1024,
        "comfyui_height": 1024,
        "comfyui_sampler": "euler",
        "comfyui_sigmas": [
            1.0, 0.978453, 0.95418, 0.926626, 0.89508,
            0.845148, 0.704534, 0.414568, 0.0,
        ],
        "comfyui_shift": 1.31,
        "comfyui_cfg": 1.0,
        "comfyui_poll_interval_s": 0.2,
        "negative_prompt": "bad anatomy",
        "storage_dir": str(tmp_path),
        "timeout_seconds": 5,
    }
    cfg.update(extra)
    return cfg


def _transport(capture: dict, *, fail: bool = False) -> httpx.MockTransport:
    capture.setdefault("uploads", [])

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/prompt":
            capture["graph"] = json.loads(request.content)["prompt"]
            return httpx.Response(200, json={
                "prompt_id": "pid-1", "number": 1, "node_errors": {}})
        if path == "/history/pid-1":
            status = "error" if fail else "success"
            entry = {"status": {"status_str": status, "completed": True},
                     "outputs": {} if fail else {
                         "16": {"images": [{"filename": "aidungeon_0001.png",
                                            "subfolder": "", "type": "output"}]}}}
            if fail:
                entry["status"]["messages"] = [
                    ["execution_error", {"exception_message": "CUDA out of memory"}]]
            return httpx.Response(200, json={"pid-1": entry})
        if path == "/view":
            capture["view_params"] = dict(request.url.params)
            return httpx.Response(200, content=b"\x89PNG-comfy")
        if path == "/upload/image":
            capture["uploads"].append(request)
            return httpx.Response(200, json={
                "name": f"aidungeon-ref-{len(capture['uploads'])}.png",
                "subfolder": "", "type": "input"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_comfy_poll_defaults_to_a_quarter_second_and_keeps_the_floor(tmp_db):
    assert image_client.comfy_poll_interval_s({}) == 0.25
    assert image_client.comfy_poll_interval_s({"comfyui_poll_interval_s": None}) == 0.25
    assert image_client.comfy_poll_interval_s({"comfyui_poll_interval_s": 0}) == 0.25
    assert image_client.comfy_poll_interval_s({"comfyui_poll_interval_s": 0.05}) == 0.2
    assert image_client.comfy_poll_interval_s({"comfyui_poll_interval_s": 0.25}) == 0.25
    assert image_client.comfy_poll_interval_s({"comfyui_poll_interval_s": 1.5}) == 1.5
    with db.session() as conn:
        assert image_client.effective_settings(conn)["comfyui_poll_interval_s"] == 0.25


def _nodes(graph: dict) -> dict[str, dict]:
    return {node["class_type"]: node for node in graph.values()}


def _of_type(graph: dict, class_type: str) -> list[dict]:
    return [node for node in graph.values() if node["class_type"] == class_type]


def test_comfyui_builds_fineview_graph_and_saves_png(tmp_path):
    capture: dict = {}
    result = image_client.generate_image(
        _cfg(tmp_path), "a knight in the rain", adventure_id="adv-1",
        image_id="img-1", negative_extra="extra limbs",
        transport=_transport(capture))

    assert result["provider"] == "comfyui"
    assert (result["width"], result["height"]) == (1024, 1024)
    assert (tmp_path / "adv-1" / "img-1.png").read_bytes() == b"\x89PNG-comfy"
    graph = capture["graph"]
    nodes = _nodes(graph)
    encoder = nodes["TextEncodeQwenImage21"]["inputs"]
    assert encoder["prompt"] == "a knight in the rain"
    assert encoder["negative_prompt"] == "bad anatomy, extra limbs"
    assert nodes["UNETLoader"]["inputs"]["unet_name"] == (
        "fineviewQWEN_qw21TurboFixed_3299367.safetensors")
    assert nodes["CLIPLoader"]["inputs"] == {
        "clip_name": "qwen3vl_8b_int8_convrot.safetensors",
        "type": "qwen_image", "device": "cpu"}
    assert nodes["VAELoader"]["inputs"]["vae_name"] == (
        "texture_fix_vae_for_qwen_image_2.1_bf16.safetensors")
    assert nodes["EmptyLatentImage"]["inputs"]["width"] == 1024
    assert nodes["ModelSamplingAuraFlow"]["inputs"]["shift"] == 1.31
    assert nodes["ManualSigmas"]["inputs"]["sigmas"] == (
        "1.0, 0.978453, 0.95418, 0.926626, 0.89508, "
        "0.845148, 0.704534, 0.414568, 0.0")
    assert nodes["KSamplerSelect"]["inputs"]["sampler_name"] == "euler"
    sampler = nodes["SamplerCustom"]["inputs"]
    assert sampler["positive"] == ["4", 0]
    assert sampler["negative"] == ["4", 1]
    assert sampler["cfg"] == 1.0
    assert sampler["add_noise"] is True
    assert capture["view_params"]["filename"] == "aidungeon_0001.png"


def test_comfyui_honors_fixed_seed_and_randomizes_negative_seed(tmp_path, monkeypatch):
    fixed = _cfg(tmp_path, seed=123)
    graph = image_client._comfy_qwen_graph(
        fixed, "same scene", [], width=1024, height=1024)
    assert _nodes(graph)["SamplerCustom"]["inputs"]["noise_seed"] == 123
    other = dict(fixed, seed=124)
    assert image_client.request_key(fixed, "same scene") != image_client.request_key(
        other, "same scene")

    monkeypatch.setattr(image_client.random, "randint", lambda low, high: 456)
    random_cfg = _cfg(tmp_path, seed=-1)
    graph = image_client._comfy_qwen_graph(
        random_cfg, "same scene", [], width=1024, height=1024)
    assert _nodes(graph)["SamplerCustom"]["inputs"]["noise_seed"] == 456


def test_comfyui_uploads_every_identity_reference_into_native_encoder(tmp_path):
    capture: dict = {}
    image_client.generate_image(
        _cfg(tmp_path), "same person", adventure_id="adv-1", image_id="img-2",
        reference_images=[b"\x89PNG-one", b"\x89PNG-two"],
        transport=_transport(capture))

    assert len(capture["uploads"]) == 2
    graph = capture["graph"]
    assert len(_of_type(graph, "LoadImage")) == 2
    encoder = _nodes(graph)["TextEncodeQwenImage21"]["inputs"]
    assert encoder["images"]["image_1"] == ["20", 0]
    assert encoder["images"]["image_2"] == ["21", 0]
    sampler = _nodes(graph)["SamplerCustom"]["inputs"]
    assert sampler["latent_image"] == ["6", 0]


def test_comfyui_portrait_edit_uses_encoder_latent(tmp_path):
    capture: dict = {}
    image_client.generate_image(
        _cfg(tmp_path), "same person", adventure_id="adv-1", image_id="img-3",
        init_image=b"\x89PNG-anchor", transport=_transport(capture))

    nodes = _nodes(capture["graph"])
    assert nodes["SamplerCustom"]["inputs"]["latent_image"] == ["4", 2]
    assert "EmptyLatentImage" not in nodes
    assert nodes["TextEncodeQwenImage21"]["inputs"]["images"]["image_1"] == ["20", 0]


def test_openai_provider_rejects_visual_references(tmp_path):
    with pytest.raises(image_client.ImageError, match="config_error: .*exigem ComfyUI ou SDWebUI"):
        image_client.generate_image(
            _cfg(tmp_path, provider="openai_compatible"), "same person",
            adventure_id="adv-1", image_id="img-4",
            reference_images=[b"\x89PNG-one"])


def test_comfyui_execution_error_is_reported(tmp_path):
    with pytest.raises(image_client.ImageError) as exc:
        image_client.generate_image(
            _cfg(tmp_path), "a tower", adventure_id="adv-1", image_id="img-1",
            transport=_transport({}, fail=True))
    assert "CUDA out of memory" in str(exc.value)


@pytest.mark.parametrize(("response", "expected"), [
    (httpx.Response(400, json={
        "error": {"type": "prompt_outputs_failed_validation",
                  "message": "Prompt outputs failed validation",
                  "details": "", "extra_info": {}},
        "node_errors": {"1": {
            "errors": [{
                "type": "value_not_in_list", "message": "Value not in list",
                "details": "unet_name: 'z_image_turbo_bf16.safetensors' not in "
                           "['flux-2-klein-4b-fp8.safetensors']",
                "extra_info": {"input_name": "unet_name", "input_config": None,
                               "received_value": "z_image_turbo_bf16.safetensors"}}],
            "dependent_outputs": ["16"], "class_type": "UNETLoader"}}}),
     "HTTP 400 em prompt (ComfyUI): nó 1 (UNETLoader): Value not in list: "
     "unet_name: 'z_image_turbo_bf16.safetensors' not in "
     "['flux-2-klein-4b-fp8.safetensors']"),
    (httpx.Response(400, json={
        "error": {"type": "missing_node_type",
                  "message": "Node 'UnetLoaderGGUF' not found. The custom node "
                             "may not be installed.",
                  "details": "Node ID '#1'", "extra_info": {}},
        "node_errors": {}}),
     "HTTP 400 em prompt (ComfyUI): Node 'UnetLoaderGGUF' not found. The custom "
     "node may not be installed.: Node ID '#1'"),
    (httpx.Response(200, json={
        "prompt_id": "pid-1", "number": 1, "node_errors": {"3": {
            "errors": [{"type": "value_not_in_list", "message": "Value not in list",
                        "details": "vae_name: 'x.safetensors' not in []"}],
            "dependent_outputs": ["16"], "class_type": "VAELoader"}}}),
     "workflow recusado pelo ComfyUI: nó 3 (VAELoader): Value not in list: "
     "vae_name: 'x.safetensors' not in []"),
    (httpx.Response(500, text="boom"), "HTTP 500 em prompt (ComfyUI): boom"),
])
def test_comfyui_rejected_prompt_names_the_input_and_the_value(tmp_path, response, expected):
    """O erro do job guardava os 200 primeiros caracteres do JSON do ComfyUI,
    cortado antes do nome do campo e do arquivo recusado."""
    with pytest.raises(image_client.ImageError) as exc:
        image_client.generate_image(
            _cfg(tmp_path), "a tower", adventure_id="adv-1", image_id="img-1",
            transport=httpx.MockTransport(lambda request: response))
    assert exc.value.message == expected


def test_request_key_comfyui_tracks_identity_and_sampler_configuration(tmp_path):
    base = _cfg(tmp_path)
    first = image_client.request_key(base, "a knight", reference_images=[b"one"])
    assert first == image_client.request_key(base, "a knight", reference_images=[b"one"])
    assert first != image_client.request_key(base, "a knight", reference_images=[b"two"])
    assert first != image_client.request_key(
        _cfg(tmp_path, comfyui_unet="outro.safetensors"), "a knight",
        reference_images=[b"one"])
    assert first != image_client.request_key(
        _cfg(tmp_path, comfyui_shift=1.5), "a knight", reference_images=[b"one"])
    assert first != image_client.request_key(
        _cfg(tmp_path, comfyui_sigmas=[1.0, 0.0]), "a knight",
        reference_images=[b"one"])


def test_comfyui_health_and_interrupt_use_native_endpoints(tmp_path):
    paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/system_stats":
            return httpx.Response(200, json={"system": {"comfyui_version": "0.3"}})
        if request.url.path == "/interrupt":
            return httpx.Response(200, json={})
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    health = image_client.health(_cfg(tmp_path), transport)
    assert health["status"] == "ok"
    assert health["unet"] == "fineviewQWEN_qw21TurboFixed_3299367.safetensors"
    image_client.interrupt_sdwebui(_cfg(tmp_path), transport)
    assert paths == ["/system_stats", "/interrupt"]

def test_jobs_interrupt_running_comfyui_render(client, tmp_path, monkeypatch):
    called: list[str] = []
    monkeypatch.setattr(
        jobs.image_client, "effective_settings", lambda conn: _cfg(tmp_path))
    monkeypatch.setattr(
        jobs.image_client, "interrupt_sdwebui",
        lambda cfg, transport: called.append(cfg["provider"]))

    assert jobs.interrupt_image({"id": "job-1", "type": "see_image"}) is True
    assert called == ["comfyui"]


def _klein(tmp_path, **extra):
    cfg = _cfg(
        tmp_path,
        comfyui_engine="flux2_klein",
        comfyui_flux2={
            "unet": "flux-2-klein-4b-fp8.safetensors",
            "clip": "qwen_3_4b.safetensors",
            "clip_type": "flux2",
            "clip_device": "default",
            "vae": "flux2-vae.safetensors",
            "weight_dtype": "default",
            "steps": 4,
            "cfg": 1.0,
            "sampler": "euler",
            "megapixels": 1.0,
            "upscale_method": "nearest-exact",
            "resolution_steps": 1,
            "max_references": 4,
        },
    )
    cfg.update(extra)
    return cfg


def _refuse_transport(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"comfy should not be called for {request.url.path}")


def test_qwen_request_key_ignores_flux2_block(tmp_path):
    base = _cfg(tmp_path)
    tagged = _cfg(
        tmp_path,
        comfyui_engine="qwen",
        comfyui_flux2={"unet": "flux-2-klein-4b-fp8.safetensors"},
    )
    prompt = "a knight"
    refs = [b"one"]
    assert image_client.request_key(base, prompt, reference_images=refs) == (
        image_client.request_key(tagged, prompt, reference_images=refs))


def test_flux2_klein_graph_uses_official_canvas_and_scheduler(tmp_path):
    capture: dict = {}
    result = image_client.generate_image(
        _klein(tmp_path), "a knight in the rain", adventure_id="adv-1",
        image_id="klein-1", width=832, height=1216,
        transport=_transport(capture))

    assert (result["width"], result["height"]) == (832, 1216)
    graph = capture["graph"]
    nodes = _nodes(graph)
    assert "TextEncodeQwenImage21" not in nodes
    assert "EmptyLatentImage" not in nodes
    assert "ManualSigmas" not in nodes
    assert "ModelSamplingAuraFlow" not in nodes
    assert "SamplerCustom" not in nodes
    assert "LTXVImgToVideo" not in nodes
    assert "Wan22ImageToVideoLatent" not in nodes
    assert "CheckpointLoaderSimple" not in nodes
    assert "fineviewQWEN_qw21TurboFixed_3299367.safetensors" not in json.dumps(graph)
    assert nodes["UNETLoader"]["inputs"] == {
        "unet_name": "flux-2-klein-4b-fp8.safetensors",
        "weight_dtype": "default",
    }
    assert nodes["CLIPLoader"]["inputs"] == {
        "clip_name": "qwen_3_4b.safetensors",
        "type": "flux2",
        "device": "default",
    }
    assert nodes["VAELoader"]["inputs"]["vae_name"] == "flux2-vae.safetensors"
    assert nodes["CLIPTextEncode"]["inputs"]["text"] == "a knight in the rain"
    assert nodes["ConditioningZeroOut"]["inputs"]["conditioning"] == ["4", 0]
    latent = nodes["EmptyFlux2LatentImage"]["inputs"]
    schedule = nodes["Flux2Scheduler"]["inputs"]
    assert (latent["width"], latent["height"], latent["batch_size"]) == (832, 1216, 1)
    assert (schedule["width"], schedule["height"], schedule["steps"]) == (832, 1216, 4)
    assert nodes["KSamplerSelect"]["inputs"]["sampler_name"] == "euler"
    assert nodes["CFGGuider"]["inputs"]["cfg"] == 1.0
    assert nodes["CFGGuider"]["inputs"]["positive"] == ["4", 0]
    assert nodes["CFGGuider"]["inputs"]["negative"] == ["5", 0]
    sampler = nodes["SamplerCustomAdvanced"]["inputs"]
    assert sampler["latent_image"] == ["6", 0]
    assert sampler["sigmas"] == ["7", 0]
    assert sampler["guider"] == ["10", 0]
    assert sampler["noise"] == ["9", 0]
    assert sampler["sampler"] == ["8", 0]


def test_flux2_klein_uses_real_negative_when_cfg_is_above_one(tmp_path):
    capture: dict = {}
    cfg = image_client.with_flux2_cfg(_klein(tmp_path), 2.0)
    cfg["negative_prompt"] = "underwear, pants, text"
    image_client.generate_image(
        cfg, "a woman, completely naked", adventure_id="adv-1",
        image_id="klein-neg", width=832, height=1216,
        transport=_transport(capture))

    graph = capture["graph"]
    assert "ConditioningZeroOut" not in _nodes(graph)
    guider = _nodes(graph)["CFGGuider"]["inputs"]
    assert guider["cfg"] == 2.0
    assert guider["negative"] == ["5", 0]
    negative = graph["5"]
    assert negative["class_type"] == "CLIPTextEncode"
    assert negative["inputs"]["text"] == "underwear, pants, text"
    assert negative["inputs"]["clip"] == ["2", 0]
    # O positivo continua sendo a cena; o negativo não a contamina.
    assert graph["4"]["inputs"]["text"] == "a woman, completely naked"


def test_flux2_klein_chains_references_on_both_conditionings(tmp_path):
    capture: dict = {}
    image_client.generate_image(
        _klein(tmp_path, seed=7), "same person", adventure_id="adv-1",
        image_id="klein-2", width=1024, height=1024,
        init_image=b"\x89PNG-anchor",
        reference_images=[b"\x89PNG-one", b"\x89PNG-two"],
        transport=_transport(capture))

    graph = capture["graph"]
    assert len(capture["uploads"]) == 3
    assert len(_of_type(graph, "LoadImage")) == 3
    assert len(_of_type(graph, "ImageScaleToTotalPixels")) == 3
    assert len(_of_type(graph, "VAEEncode")) == 3
    assert len(_of_type(graph, "ReferenceLatent")) == 6
    assert graph["20"]["inputs"]["image"] == "aidungeon-ref-1.png"
    assert graph["21"]["inputs"]["image"] == ["20", 0]
    assert graph["21"]["inputs"]["upscale_method"] == "nearest-exact"
    assert graph["21"]["inputs"]["megapixels"] == 1.0
    assert graph["21"]["inputs"]["resolution_steps"] == 1
    assert graph["22"]["inputs"] == {"pixels": ["21", 0], "vae": ["3", 0]}
    assert graph["23"]["inputs"] == {
        "conditioning": ["4", 0], "latent": ["22", 0]}
    assert graph["24"]["inputs"] == {
        "conditioning": ["5", 0], "latent": ["22", 0]}
    assert graph["28"]["inputs"]["conditioning"] == ["23", 0]
    assert graph["29"]["inputs"]["conditioning"] == ["24", 0]
    assert graph["33"]["inputs"]["conditioning"] == ["28", 0]
    assert graph["34"]["inputs"]["conditioning"] == ["29", 0]
    guider = graph["10"]["inputs"]
    assert guider["positive"] == ["33", 0]
    assert guider["negative"] == ["34", 0]
    assert graph["11"]["inputs"]["latent_image"] == ["6", 0]
    assert graph["9"]["inputs"]["noise_seed"] == 7
    assert "TextEncodeQwenImage21" not in _nodes(graph)


def test_flux2_reference_cap_is_four_and_matches_the_hash(tmp_path):
    capture: dict = {}
    refs = [b"r1", b"r2", b"r3", b"r4", b"r5"]
    image_client.generate_image(
        _klein(tmp_path), "group", adventure_id="adv-1", image_id="klein-3",
        init_image=b"anchor", reference_images=refs,
        transport=_transport(capture))
    assert len(capture["uploads"]) == 4
    assert len(_of_type(capture["graph"], "LoadImage")) == 4

    cfg = _klein(tmp_path)
    capped = image_client.request_key(
        cfg, "group", init_image=b"anchor", reference_images=refs)
    same_tail = image_client.request_key(
        cfg, "group", init_image=b"anchor",
        reference_images=[b"r1", b"r2", b"r3", b"other"])
    shorter = image_client.request_key(
        cfg, "group", init_image=b"anchor",
        reference_images=[b"r1", b"r2"])
    assert capped == same_tail
    assert capped != shorter
    qwen = image_client.request_key(
        _cfg(tmp_path), "group", init_image=b"anchor", reference_images=refs)
    assert qwen != capped

def test_flux2_request_key_covers_execution_parameters(tmp_path):
    base = _klein(tmp_path)
    changed = _klein(tmp_path)
    changed["comfyui_flux2"]["weight_dtype"] = "fp8_e4m3fn"
    assert image_client.request_key(base, "same") != image_client.request_key(changed, "same")



def test_flux2_canvas_invariant_still_rejects_unaligned_size():
    with pytest.raises(image_client.ImageError, match="múltiplos de 16"):
        image_client._validate_flux2_canvas(860, 820)


@pytest.mark.parametrize(("width", "height"), [
    (1024, 1024),
    (832, 1216),
    (1344, 768),
    (800, 720),
])
def test_flux2_keeps_canvases_already_aligned(tmp_path, width, height):
    capture: dict = {}
    cfg = _klein(tmp_path)
    result = image_client.generate_image(
        cfg, "a knight", adventure_id="adv-1", image_id=f"aligned-{width}",
        width=width, height=height, transport=_transport(capture))

    assert (result["width"], result["height"]) == (width, height)
    nodes = _nodes(capture["graph"])
    latent = nodes["EmptyFlux2LatentImage"]["inputs"]
    schedule = nodes["Flux2Scheduler"]["inputs"]
    assert (latent["width"], latent["height"]) == (width, height)
    assert (schedule["width"], schedule["height"]) == (width, height)
    assert image_client.request_key(cfg, "a knight", width=width, height=height) != (
        image_client.request_key(cfg, "a knight", width=860, height=820))


def test_flux2_snaps_legacy_portrait_anchor_to_848x816(tmp_path):
    capture: dict = {}
    anchor = b"\x89PNG-anchor"
    cfg = _klein(tmp_path)
    result = image_client.generate_image(
        cfg, "the same thief", adventure_id="adv-1", image_id="legacy-portrait",
        width=860, height=820, init_image=anchor, transport=_transport(capture))

    assert (result["width"], result["height"]) == (848, 816)
    assert len(capture["uploads"]) == 1
    nodes = _nodes(capture["graph"])
    latent = nodes["EmptyFlux2LatentImage"]["inputs"]
    schedule = nodes["Flux2Scheduler"]["inputs"]
    assert (latent["width"], latent["height"], latent["batch_size"]) == (848, 816, 1)
    assert (schedule["width"], schedule["height"], schedule["steps"]) == (848, 816, 4)
    assert nodes["SamplerCustomAdvanced"]["inputs"]["latent_image"] == ["6", 0]
    assert "EmptyLatentImage" not in nodes

    assert image_client.request_key(
        cfg, "the same thief", width=860, height=820, init_image=anchor) == (
        image_client.request_key(
            cfg, "the same thief", width=848, height=816, init_image=anchor))
    assert image_client.request_key(
        cfg, "the same thief", width=860, height=820) != (
        image_client.request_key(
            cfg, "the same thief", width=832, height=816))


def test_flux2_resolves_missing_canvas_then_snaps_and_qwen_does_not(tmp_path):
    capture: dict = {}
    flux = _klein(tmp_path, comfyui_width=860, comfyui_height=820)
    result = image_client.generate_image(
        flux, "defaults", adventure_id="adv-1", image_id="flux-defaults",
        width=None, height=0, transport=_transport(capture))
    assert (result["width"], result["height"]) == (848, 816)
    assert (
        _nodes(capture["graph"])["EmptyFlux2LatentImage"]["inputs"]["width"],
        _nodes(capture["graph"])["EmptyFlux2LatentImage"]["inputs"]["height"],
    ) == (848, 816)
    assert image_client.request_key(flux, "defaults", width=0, height=None) == (
        image_client.request_key(flux, "defaults", width=848, height=816))

    omitted = _klein(tmp_path, comfyui_width=0, comfyui_height=None)
    omitted_capture: dict = {}
    omitted_result = image_client.generate_image(
        omitted, "defaults", adventure_id="adv-1", image_id="flux-1024",
        transport=_transport(omitted_capture))
    assert (omitted_result["width"], omitted_result["height"]) == (1024, 1024)
    assert image_client.request_key(omitted, "defaults") == (
        image_client.request_key(omitted, "defaults", width=1024, height=1024))

    qwen_capture: dict = {}
    qwen = _cfg(tmp_path, comfyui_width=860, comfyui_height=820)
    qwen_result = image_client.generate_image(
        qwen, "defaults", adventure_id="adv-1", image_id="qwen-legacy",
        width=860, height=820, transport=_transport(qwen_capture))
    assert (qwen_result["width"], qwen_result["height"]) == (860, 820)
    qwen_nodes = _nodes(qwen_capture["graph"])
    empty = qwen_nodes["EmptyLatentImage"]["inputs"]
    assert (empty["width"], empty["height"]) == (860, 820)
    assert "EmptyFlux2LatentImage" not in qwen_nodes
    assert image_client.request_key(qwen, "defaults", width=860, height=820) != (
        image_client.request_key(qwen, "defaults", width=848, height=816))
    assert image_client.request_key(qwen, "defaults") == (
        image_client.request_key(qwen, "defaults", width=860, height=820))


_MP4 = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isomiso2"


def _png(width: int, height: int) -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
        + width.to_bytes(4, "big")
        + height.to_bytes(4, "big")
    )


def _polling_transport(capture: dict, *, ready_after: int,
                       motion: bool = False) -> httpx.MockTransport:
    capture.setdefault("polls", 0)

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/prompt":
            capture["graph"] = json.loads(request.content)["prompt"]
            return httpx.Response(200, json={"prompt_id": "pid-1", "number": 1})
        if path == "/history/pid-1":
            capture["polls"] += 1
            if capture["polls"] < ready_after:
                return httpx.Response(200, json={})
            if motion:
                outputs = {"14": {"videos": [{
                    "filename": "aidungeon_0001.mp4",
                    "subfolder": "", "type": "output"}]}}
            else:
                outputs = {"16": {"images": [{
                    "filename": "aidungeon_0001.png",
                    "subfolder": "", "type": "output"}]}}
            return httpx.Response(200, json={"pid-1": {
                "status": {"status_str": "success", "completed": True},
                "outputs": outputs}})
        if path == "/view":
            body = _MP4 if motion else b"\x89PNG-comfy"
            return httpx.Response(200, content=body)
        if path == "/upload/image":
            return httpx.Response(200, json={
                "name": "aidungeon-ref-1.png", "subfolder": "", "type": "input"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_comfy_progress_runs_after_submit_and_each_poll(tmp_path, monkeypatch):
    monkeypatch.setattr(image_client.time, "sleep", lambda _seconds: None)
    capture: dict = {}
    stamps: list[int] = []

    def progress() -> None:
        stamps.append(capture["polls"])

    image_client.generate_image(
        _cfg(tmp_path), "a knight", adventure_id="adv-1", image_id="progress",
        transport=_polling_transport(capture, ready_after=3),
        progress=progress)

    assert stamps == [0, 1, 2, 3]
    assert capture["polls"] == 3

    clip_capture: dict = {}
    clip_stamps: list[int] = []

    def clip_progress() -> None:
        clip_stamps.append(clip_capture["polls"])

    clip = image_client.generate_clip(
        _cfg(tmp_path, comfyui_video={"width": 860, "height": 820}),
        "camera pushes in", adventure_id="adv-1", image_id="clip-progress",
        source_png=_png(64, 32),
        transport=_polling_transport(clip_capture, ready_after=2, motion=True),
        progress=clip_progress)

    assert clip_stamps == [0, 1, 2]
    assert (clip["width"], clip["height"]) == (860, 820)
    latent = _nodes(clip_capture["graph"])["LTXVImgToVideo"]["inputs"]
    assert (latent["width"], latent["height"]) == (860, 820)


def test_comfy_progress_error_aborts_before_the_next_poll(tmp_path):
    capture: dict = {}

    def progress() -> None:
        raise RuntimeError("stop")

    with pytest.raises(RuntimeError, match="stop"):
        image_client.generate_image(
            _cfg(tmp_path), "a knight", adventure_id="adv-1", image_id="abort",
            transport=_polling_transport(capture, ready_after=1),
            progress=progress)
    assert capture["polls"] == 0


_ZIMAGE_BLOCK = {
    "unet": "z-image-turbo-Q4_K_M.gguf",
    "clip": "qwen_3_4b_fp8_mixed.safetensors",
    "clip_type": "lumina2",
    "clip_device": "cpu",
    "vae": "ae.safetensors",
    "steps": 8,
    "cfg": 1,
    "shift": 3,
    "sampler": "res_multistep",
    "scheduler": "simple",
}


def test_zimage_graph_uses_the_gguf_for_text_only_requests(tmp_path):
    capture: dict = {}
    image_client.generate_image(
        _cfg(tmp_path, comfyui_engine="z_image_turbo", comfyui_zimage=_ZIMAGE_BLOCK),
        "a knight",
        adventure_id="adv-1",
        image_id="z-1",
        transport=_transport(capture),
    )
    nodes = _nodes(capture["graph"])
    assert nodes["UnetLoaderGGUF"]["inputs"]["unet_name"] == (
        "z-image-turbo-Q4_K_M.gguf")
    assert nodes["CLIPLoader"]["inputs"]["device"] == "cpu"
    assert nodes["CLIPLoader"]["inputs"]["type"] == "lumina2"
    assert "ReferenceLatent" not in nodes
    assert "TextEncodeZImageOmni" not in nodes
    assert capture["uploads"] == []
    assert image_budget.preset_budget(
        "image", "z_image_turbo", width=1024, height=1024)["spill_mib"] == 0


def test_zimage_request_with_references_is_painted_by_flux2(tmp_path):
    """O Z-Image não tem entrada de imagem. Âncora e referências eram descartadas
    em silêncio: o mestre do turnaround e as cenas saíam com outra pessoa."""
    cfg = _cfg(tmp_path, comfyui_engine="z_image_turbo", comfyui_zimage=_ZIMAGE_BLOCK)
    capture: dict = {}
    image_client.generate_image(
        cfg, "the same knight", adventure_id="adv-1", image_id="z-2",
        width=768, height=1152,
        init_image=b"anchor-png", reference_images=[b"ref-a", b"ref-b"],
        transport=_transport(capture),
    )
    graph = capture["graph"]
    classes = [node["class_type"] for node in graph.values()]
    assert "UnetLoaderGGUF" not in classes
    assert classes.count("ReferenceLatent") == 6      # 3 imagens, positivo e negativo
    assert len(capture["uploads"]) == 3
    # o pedido sem imagem e o pedido com imagem não dividem o cache
    plain = image_client.request_key(cfg, "the same knight", width=768, height=1152)
    with_refs = image_client.request_key(
        cfg, "the same knight", width=768, height=1152,
        init_image=b"anchor-png", reference_images=[b"ref-a", b"ref-b"])
    as_flux = image_client.request_key(
        {**cfg, "comfyui_engine": "flux2_klein"}, "the same knight",
        width=768, height=1152,
        init_image=b"anchor-png", reference_images=[b"ref-a", b"ref-b"])
    assert plain != with_refs
    assert with_refs == as_flux


def _motion_transport(capture: dict, *, error: str | None = None) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/prompt":
            capture["graph"] = json.loads(request.content)["prompt"]
            return httpx.Response(200, json={"prompt_id": "pid-1", "node_errors": {}})
        if path == "/history/pid-1":
            if error:
                return httpx.Response(200, json={"pid-1": {
                    "status": {
                        "status_str": "error",
                        "messages": [["execution_error", {"exception_message": error}]],
                    },
                    "outputs": {},
                }})
            return httpx.Response(200, json={"pid-1": {
                "status": {"status_str": "success", "completed": True},
                "outputs": {"13": {"videos": [{
                    "filename": "aidungeon_0001.mp4",
                    "subfolder": "",
                    "type": "output",
                }]}},
            }})
        if path == "/view":
            return httpx.Response(200, content=_MP4)
        if path == "/upload/image":
            return httpx.Response(200, json={
                "name": "source.png", "subfolder": "", "type": "input"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_h3_graph_uses_the_reduced_gguf_and_spills(tmp_path):
    capture: dict = {}
    result = image_client.generate_clip(
        _cfg(tmp_path, comfyui_video={
            "engine": "h3",
            "unet": "minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf",
            "clip": "qwen3vl_4b_int8_convrot.safetensors",
            "clip_projection": "mmh3-4b-ClipProj-v3.1-mlp.safetensors",
            "vae": "minimax_h3_video_vae_int8_convrot.safetensors",
            "frames": 56,
            "steps": 8,
            "cfg": 1,
            "fps": 24,
            "width": 768,
            "height": 448,
        }),
        "the knight turns",
        adventure_id="adv-1",
        image_id="h3-1",
        source_png=_png(64, 32),
        transport=_motion_transport(capture),
    )
    assert result["media_type"] == "video/mp4"
    nodes = _nodes(capture["graph"])
    assert nodes["UnetLoaderGGUFAdvanced"]["inputs"]["unet_name"] == (
        "minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf")
    clip = nodes["CCTechClipProjLoader"]["inputs"]
    assert clip["clip_name"] == "qwen3vl_4b_int8_convrot.safetensors"
    assert clip["projection"] == "mmh3-4b-ClipProj-v3.1-mlp.safetensors"
    assert nodes["VAELoader"]["inputs"]["vae_name"] == (
        "minimax_h3_video_vae_int8_convrot.safetensors")
    latent = nodes["MiniMaxH3ImageToVideo"]["inputs"]
    assert latent["length"] == 56
    assert "last_frame" not in latent
    dumped = json.dumps(capture["graph"])
    assert "minimax_h3_audio" not in dumped
    assert "VAEDecodeAudio" not in dumped
    assert "minimax_h3_fl2v_turbo" not in dumped
    assert image_budget.preset_budget(
        "video", "h3", width=768, height=448, frames=56)["spill_mib"] == 6787


def test_h3_gguf_rejection_names_the_required_pack(tmp_path):
    with pytest.raises(image_client.ImageError) as caught:
        image_client.generate_clip(
            _cfg(tmp_path, comfyui_video={"engine": "h3", "frames": 56}),
            "the knight turns",
            adventure_id="adv-1",
            image_id="h3-bad",
            source_png=_png(64, 32),
            transport=_motion_transport(
                {}, error="Unexpected architecture type 'not-minimax'"),
        )
    assert caught.value.message == (
        "config_error: o h3 gguf foi recusado; "
        "é preciso o ComfyUI-H3-Multishot v2.7.2")


def test_custom_video_graph_receives_the_clip_and_sampling_markers(tmp_path):
    graph = {
        "1": {"class_type": "CLIPTextEncode", "inputs": {"text": "motion: {{prompt}}"}},
        "2": {"class_type": "LoadImage", "inputs": {"image": "{{reference_1}}"}},
        "3": {"class_type": "LTXVImgToVideo", "inputs": {
            "width": "{{width}}", "height": "{{height}}", "length": "{{frames}}"}},
        "4": {"class_type": "KSampler", "inputs": {
            "steps": "{{steps}}", "cfg": "{{cfg}}", "seed": "{{seed}}"}},
        "5": {"class_type": "SaveVideo", "inputs": {"fps": "{{fps}}"}},
    }
    capture: dict = {}
    result = image_client.generate_clip(
        _cfg(tmp_path, comfyui_video={
            "engine": "custom", "graph": graph, "frames": 25, "fps": 12,
            "steps": 6, "cfg": 2.5, "width": 640, "height": 360,
        }),
        "the knight turns", adventure_id="adv-1", image_id="custom-clip",
        source_png=_png(64, 32), transport=_motion_transport(capture), seed=123,
    )

    filled = capture["graph"]
    assert filled["1"]["inputs"]["text"] == "motion: the knight turns"
    assert filled["2"]["inputs"]["image"] == "source.png"
    assert filled["3"]["inputs"] == {"width": 640, "height": 360, "length": 25}
    assert filled["4"]["inputs"] == {"steps": 6, "cfg": 2.5, "seed": 123}
    assert filled["5"]["inputs"]["fps"] == 12
    assert graph["3"]["inputs"]["length"] == "{{frames}}"
    assert result["media_type"] == "video/mp4"
    assert result["duration_ms"] == 2083


def test_unknown_image_engine_fails(tmp_path):
    with pytest.raises(image_client.ImageError, match="image.engine desconhecido"):
        image_client.generate_image(
            _cfg(tmp_path, comfyui_engine="foo"), "a knight",
            adventure_id="adv-1", image_id="odd",
            transport=httpx.MockTransport(_refuse_transport))


def test_flux2_health_reports_the_klein_unet(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/system_stats":
            return httpx.Response(200, json={"system": {}})
        return httpx.Response(404)

    health = image_client.health(
        _klein(tmp_path), httpx.MockTransport(handler))
    assert health["status"] == "ok"
    assert health["engine"] == "flux2_klein"
    assert health["unet"] == "flux-2-klein-4b-fp8.safetensors"


def test_scene_with_an_extra_person_is_painted_again_and_the_best_one_stays(monkeypatch):
    """Um See de produção saiu com quatro pessoas para um elenco de três. No
    ComfyUI a pintura com gente a mais é refeita com outra semente (até duas
    vezes) e fica a que tem menos gente sobrando."""
    from app import face_regions, image_client

    painted: list[int | None] = []

    def fake_generate(cfg, client, prompt, width, height, **kwargs):
        painted.append(cfg.get("seed"))
        return f"img{len(painted) + 1}".encode(), width, height

    monkeypatch.setattr(image_client, "_generate_comfyui", fake_generate)
    counts = {b"img1": 4, b"img2": 5, b"img3": 3}
    monkeypatch.setattr(face_regions, "count_main_faces",
                        lambda content, expected: counts[content])
    kept = image_client._without_extra_people(
        {"seed": 10}, None, "p", 1344, 768, b"img1", 3, [b"ref"], None)
    assert kept == b"img3"                       # a terceira acertou a contagem
    assert painted == [10 + 7919, 10 + 2 * 7919]  # sementes novas, derivadas da fixa

    painted.clear()
    monkeypatch.setattr(face_regions, "count_main_faces",
                        lambda content, expected: {b"img1": 4, b"img2": 6}.get(content, 5))
    monkeypatch.setattr(image_client, "_generate_comfyui",
                        lambda cfg, client, prompt, width, height, **kw:
                        (painted.append(1) or f"img{len(painted) + 1}".encode(), width, height))
    kept = image_client._without_extra_people(
        {}, None, "p", 1344, 768, b"img1", 3, [b"ref"], None)
    assert kept == b"img1" and len(painted) == 2  # nenhuma acertou: fica a menos errada

    painted.clear()
    monkeypatch.setattr(face_regions, "count_main_faces", lambda content, expected: 3)
    assert image_client._without_extra_people(
        {}, None, "p", 1344, 768, b"ok", 3, [b"ref"], None) == b"ok"
    assert painted == []                          # contagem certa: nada é refeito
    monkeypatch.setattr(face_regions, "count_main_faces", lambda content, expected: None)
    assert image_client._without_extra_people(
        {}, None, "p", 1344, 768, b"ok", 3, [b"ref"], None) == b"ok"
    assert painted == []                          # sem detector vale a primeira


def test_main_face_count_ignores_tiny_background_faces(monkeypatch):
    from app import face_regions
    import cv2

    class Detector:
        def __init__(self, faces): self.faces = faces
        def detect(self, image): return None, self.faces

    def detector(faces):
        import numpy as np
        rows = np.array([[x, 100, h * 0.8, h, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.9]
                         for x, h in faces], dtype=np.float32)
        return lambda *args, **kwargs: Detector(rows)

    import io
    from PIL import Image
    out = io.BytesIO(); Image.new("RGB", (1344, 768), (200, 200, 200)).save(out, "PNG")
    png = out.getvalue()
    # três do elenco e dois pedestres minúsculos ao fundo: são três
    monkeypatch.setattr(cv2.FaceDetectorYN, "create",
                        detector([(100, 90), (500, 80), (900, 85), (300, 14), (1200, 12)]))
    assert face_regions.count_main_faces(png, 3) == 3
    # uma quarta pessoa do tamanho do elenco conta
    monkeypatch.setattr(cv2.FaceDetectorYN, "create",
                        detector([(100, 90), (500, 80), (900, 85), (1200, 70)]))
    assert face_regions.count_main_faces(png, 3) == 4


def test_bystanders_are_edited_out_and_the_edit_must_keep_the_cast(monkeypatch):
    """Feira com feirantes ao fundo: a imagem volta como referência com o
    pedido de tirar quem não é do elenco. Se a edição perde alguém do elenco
    ou não tira ninguém, fica a pintura original."""
    from app import face_regions, image_client

    calls: list[dict] = []

    def fake_generate(cfg, client, prompt, width, height, **kwargs):
        calls.append({"prompt": prompt, "seed": cfg.get("seed"), **kwargs})
        return b"edited", width, height

    monkeypatch.setattr(image_client, "_generate_comfyui", fake_generate)
    counts = {b"busy": (2, 6), b"edited": (2, 2)}
    monkeypatch.setattr(face_regions, "count_faces", lambda content, expected: counts[content])
    assert image_client._without_bystanders({}, None, 1344, 768, b"busy", 2, [b"ref"], None) == b"edited"
    assert calls[0]["init_image"] == b"busy"
    assert calls[0]["reference_images"] == [b"ref"]   # o elenco segura a identidade
    assert "remove every other person in the background" in calls[0]["prompt"]
    assert "the 2 people in the foreground completely unchanged" in calls[0]["prompt"]

    calls.clear()
    counts[b"edited"] = (1, 1)                      # a edição apagou alguém do elenco
    assert image_client._without_bystanders({"seed": 7}, None, 1344, 768, b"busy", 2, [b"ref"], None) == b"busy"
    assert len(calls) == 3                          # três tentativas, todas descartadas
    assert len({call["seed"] for call in calls}) == 3   # semente fixa muda a cada tentativa
    counts[b"edited"] = (2, 6)                      # não tirou ninguém
    assert image_client._without_bystanders({}, None, 1344, 768, b"busy", 2, [b"ref"], None) == b"busy"
    # tirou os figurantes mas trocou o lugar (floresta virou rua): descartada
    counts[b"edited"] = (2, 2)
    monkeypatch.setattr(face_regions, "scene_shift", lambda before, after: 0.30)
    assert image_client._without_bystanders({}, None, 1344, 768, b"busy", 2, [b"ref"], None) == b"busy"
    monkeypatch.setattr(face_regions, "scene_shift", lambda before, after: 0.06)
    assert image_client._without_bystanders({}, None, 1344, 768, b"busy", 2, [b"ref"], None) == b"edited"
    counts[b"edited"] = (2, 6)
    # sobrou um rosto depois da primeira passada: a segunda termina o serviço
    passes = iter([b"half", b"done"])
    monkeypatch.setattr(image_client, "_generate_comfyui",
                        lambda cfg, client, prompt, width, height, **kw: (next(passes), width, height))
    counts.update({b"half": (2, 3), b"done": (2, 2)})
    assert image_client._without_bystanders({}, None, 1344, 768, b"busy", 2, [b"ref"], None) == b"done"
    monkeypatch.setattr(image_client, "_generate_comfyui", fake_generate)

    calls.clear()
    counts[b"clean"] = (2, 2)
    assert image_client._without_bystanders({}, None, 1344, 768, b"clean", 2, [b"ref"], None) == b"clean"
    counts[b"short"] = (1, 4)                       # elenco incompleto: não mexe
    assert image_client._without_bystanders({}, None, 1344, 768, b"short", 2, [b"ref"], None) == b"short"
    assert calls == []
    monkeypatch.setattr(face_regions, "count_faces", lambda content, expected: None)
    assert image_client._without_bystanders({}, None, 1344, 768, b"busy", 2, [b"ref"], None) == b"busy"


def test_a_repeated_person_is_repainted(monkeypatch):
    """Quatro referências: a contagem de rostos fechava com a mesma pessoa
    duas vezes no lugar de outra (1 em 6 fundos de teste)."""
    from app import face_regions

    painted = []

    def fake_generate(cfg, client, prompt, width, height, *, reference_images, progress):
        painted.append(cfg.get("seed"))
        return f"paint-{len(painted)}".encode(), width, height

    monkeypatch.setattr(image_client, "_generate_comfyui", fake_generate)
    monkeypatch.setattr(face_regions, "count_main_faces", lambda content, expected: expected)
    monkeypatch.setattr(face_regions, "repeated_person",
                        lambda content, references: content == b"first")
    out = image_client._without_extra_people(
        {"seed": 44}, None, "prompt", 1344, 768, b"first", 4, [b"a", b"b", b"c", b"d"], None)
    assert out == b"paint-1"
    assert painted == [(44 + 7919) % (2 ** 31)]
    # sem repetição e com a contagem certa a primeira pintura vale
    painted.clear()
    assert image_client._without_extra_people(
        {"seed": 44}, None, "prompt", 1344, 768, b"good", 4, [b"a", b"b"], None) == b"good"
    assert painted == []


def test_identity_check_is_skipped_without_the_recognizer(monkeypatch, tmp_path):
    from app import face_regions

    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(tmp_path / "aidungeon.db"))
    monkeypatch.delenv("AIDUNGEON_FACE_MODEL", raising=False)
    if face_regions.recognizer_path() is None:
        assert face_regions.repeated_person(b"not an image", [b"a", b"b"]) is None
    # uma referência só não tem com quem repetir
    assert face_regions.repeated_person(b"x", [b"a"]) is None


def test_after_a_repeat_only_a_full_cast_is_accepted(monkeypatch):
    """Revisão: quatro rostos com um repetido perdiam para três rostos
    distintos — trocava um erro por outro."""
    from app import face_regions

    faces = {b"first": 4, b"paint-1": 3, b"paint-2": 4}
    painted = []

    def fake_generate(cfg, client, prompt, width, height, *, reference_images, progress):
        painted.append(cfg.get("seed"))
        return f"paint-{len(painted)}".encode(), width, height

    monkeypatch.setattr(image_client, "_generate_comfyui", fake_generate)
    monkeypatch.setattr(face_regions, "count_main_faces", lambda content, expected: faces[content])
    monkeypatch.setattr(face_regions, "repeated_person",
                        lambda content, references: content == b"first")
    out = image_client._without_extra_people(
        {"seed": 1}, None, "prompt", 1344, 768, b"first", 4, [b"a", b"b", b"c", b"d"], None)
    assert out == b"paint-2" and len(painted) == 2
    # sem repetição nenhuma, um rosto a menos não pede nova pintura
    painted.clear()
    monkeypatch.setattr(face_regions, "repeated_person", lambda content, references: False)
    assert image_client._without_extra_people(
        {"seed": 1}, None, "prompt", 1344, 768, b"paint-1", 4, [b"a", b"b"], None) == b"paint-1"
    assert painted == []
