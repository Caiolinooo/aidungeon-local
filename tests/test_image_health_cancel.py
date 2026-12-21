"""Health não gerativo, seed/cache e cancelamento cooperativo de imagens."""

from __future__ import annotations

import json
import threading

import httpx

from app import auth as auth_core
from app import db, deps, events, image_client, jobs
from conftest import TEST_AUTH_SECRET, image_english_echo, make_adventure
from test_v3 import PNG_B64, use_tmp_storage


def _cfg(**extra):
    cfg = {
        "enabled": True,
        "provider": "sdwebui",
        "sdwebui_base_url": "http://sd.local",
        "sdwebui_steps": 20,
        "sdwebui_width": 512,
        "sdwebui_height": 512,
        "negative_prompt": "",
        "txt2img_path": "/sdapi/v1/txt2img",
        "storage_dir": "data/images-test",
        "timeout_seconds": 5,
    }
    cfg.update(extra)
    return cfg


def test_sd_health_uses_only_options(client):
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append((request.method, request.url.path))
        if request.url.path == "/sdapi/v1/options":
            return httpx.Response(200, json={"sd_model_checkpoint": "model.safetensors"})
        return httpx.Response(500, text="generation endpoint must not be called")

    client.app.dependency_overrides[deps.get_http_transport] = (
        lambda: httpx.MockTransport(handler))
    resp = client.get("/api/health/image")
    assert resp.status_code == 200
    assert resp.json() == {
        "enabled": True,
        "provider": "sdwebui",
        "status": "ok",
        "checkpoint": "model.safetensors",
    }
    assert paths == [("GET", "/sdapi/v1/options")]


def test_openai_health_uses_models_and_provider_failure_is_200(client):
    with db.session() as conn:
        db.set_setting(conn, "image.provider", json.dumps("openai_compatible"))
        db.set_setting(conn, "image.openai_base_url", json.dumps("http://images.local/v1"))
        db.set_setting(conn, "image.openai_model", json.dumps("image-model"))

    def healthy(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": "image-model"}]})

    client.app.dependency_overrides[deps.get_http_transport] = (
        lambda: httpx.MockTransport(healthy))
    resp = client.get("/api/health/image")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["model_available"] is True

    def unavailable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    client.app.dependency_overrides[deps.get_http_transport] = (
        lambda: httpx.MockTransport(unavailable))
    resp = client.get("/api/health/image")
    assert resp.status_code == 200
    assert resp.json()["status"] == "unreachable"

def test_openai_url_download_strips_authorization_on_external_origin():
    external_auth = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/images/generations":
            assert request.headers["Authorization"] == "Bearer provider-secret"
            return httpx.Response(200, json={
                "data": [{"url": "https://cdn.example/result.png"}]})
        external_auth.append(request.headers.get("Authorization"))
        return httpx.Response(200, content=b"png")

    cfg = _cfg(provider="openai_compatible", openai_base_url="http://images.local/v1",
               openai_api_key="provider-secret", openai_model="image-model",
               openai_size="1024x1024")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, _, _ = image_client._generate_openai(cfg, client, "a lantern")

    assert content == b"png"
    assert external_auth == [None]


def test_openai_download_redirect_does_not_forward_authorization():
    external_auth = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/images/generations":
            return httpx.Response(200, json={
                "data": [{"url": "http://images.local/v1/result"}]})
        if request.url.host == "images.local":
            assert request.headers["Authorization"] == "Bearer provider-secret"
            return httpx.Response(302, headers={
                "Location": "https://cdn.example/result.png"})
        external_auth.append(request.headers.get("Authorization"))
        return httpx.Response(200, content=b"png")

    cfg = _cfg(provider="openai_compatible", openai_base_url="http://images.local/v1",
               openai_api_key="provider-secret", openai_model="image-model",
               openai_size="1024x1024")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, _, _ = image_client._generate_openai(cfg, client, "a lantern")

    assert content == b"png"
    assert external_auth == [None]


def test_openai_health_degrades_without_models_or_configured_alias():
    for models in ([], [{"id": "other-model"}]):
        cfg = _cfg(provider="openai_compatible",
                   openai_base_url="http://images.local/v1",
                   openai_model="image-model")
        transport = httpx.MockTransport(
            lambda request: httpx.Response(200, json={"data": models}))
        result = image_client.health(cfg, transport=transport)
        assert result["status"] == "degraded"
        assert result["model_available"] is False
        assert result["detail"]


def test_seed_and_variation_change_cache_without_changing_default():
    baseline = image_client.request_key(_cfg(), "a lantern")
    assert image_client.request_key(_cfg(), "a lantern", variation=0) == baseline
    assert image_client.request_key(_cfg(seed=41), "a lantern") != baseline
    assert image_client.request_key(_cfg(seed=42), "a lantern") != baseline
    assert image_client.request_key(_cfg(), "a lantern", variation=1) != baseline
    assert image_client.request_key(_cfg(), "a lantern", variation=1) == (
        image_client.request_key(_cfg(), "a lantern", variation=1))


def test_seed_is_sent_to_sdwebui(tmp_path):
    captured = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"images": [PNG_B64]})

    image_client.generate_image(
        _cfg(seed=123, storage_dir=str(tmp_path)), "a lantern",
        adventure_id="adv", image_id="img", transport=httpx.MockTransport(handler),
    )
    assert captured[0]["seed"] == 123


def test_cancel_running_interrupts_and_never_publishes(client, tmp_path):
    use_tmp_storage(tmp_path)
    adv = make_adventure()
    with db.session() as conn:
        job = db.insert_job(
            conn, adventure_id=adv["id"], type="see_image",
            payload={"prompt": "a lantern", "caption": "A lantern."},
        )
    entered = threading.Event()
    release = threading.Event()
    interrupts = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={
                "object": "list",
                "data": [{"id": "mock-model", "object": "model"}],
            })
        if request.url.path.endswith("/chat/completions"):
            payload = json.loads(request.content.decode("utf-8"))
            if not payload.get("stream"):
                echo = image_english_echo(payload)
                if echo is not None:
                    return httpx.Response(200, json={
                        "choices": [{"message": {"content": echo}}]})
        if request.url.path == "/sdapi/v1/txt2img":
            entered.set()
            release.wait(5)
            return httpx.Response(200, json={"images": [PNG_B64]})
        if request.url.path == "/sdapi/v1/interrupt":
            interrupts.append(request)
            release.set()
            return httpx.Response(200)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)
    client.app.dependency_overrides[deps.get_http_transport] = lambda: transport
    with events.subscribe(adv["id"]) as sub:
        worker = threading.Thread(target=jobs.process_pending, args=(transport,))
        worker.start()
        assert entered.wait(5)
        resp = client.post(f"/api/jobs/{job['id']}/cancel")
        assert resp.status_code == 200, resp.text
        assert resp.json()["status"] == "canceled"
        worker.join(5)
        assert not worker.is_alive()
        event_types = []
        while (event := sub.get(0.05)) is not None:
            event_types.append(event.type)

    assert len(interrupts) == 1
    with db.session() as conn:
        assert db.get_job(conn, job["id"])["status"] == "canceled"
        assert db.latest_image(conn, adv["id"], "scene") is None
        assert [a["type"] for a in db.list_actions(conn, adv["id"])] == []
    assert "see_ready" not in event_types
    assert "see_failed" not in event_types


def test_cancel_requires_ownership_and_pending_does_not_interrupt(client):
    adv = make_adventure(owner="alice")
    with db.session() as conn:
        job = db.insert_job(conn, adventure_id=adv["id"], type="see_image",
                            payload={"prompt": "a lantern"})
    bob = auth_core.make_token("bob", TEST_AUTH_SECRET, ttl_h=1)
    alice = auth_core.make_token("alice", TEST_AUTH_SECRET, ttl_h=1)
    url = f"/api/jobs/{job['id']}/cancel"
    assert client.post(url, headers={"Authorization": f"Bearer {bob}"}).status_code == 404
    with db.session() as conn:
        assert db.get_job(conn, job["id"])["status"] == "pending"
    resp = client.post(url, headers={"Authorization": f"Bearer {alice}"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "canceled"


def _gemini_cfg(**extra):
    return _cfg(provider="openai_compatible",
                openai_base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                openai_api_key="google-key", openai_model="models/gemini-3-pro-image-preview",
                openai_size="1344x768", **extra)


def test_gemini_image_model_uses_native_generate_content():
    """A rota /openai/images/generations do Google devolve 404 para o id com
    `models/` (o formato que a própria lista de modelos entrega) e para os
    modelos mais novos. A rota nativa aceita todos."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.headers), json.loads(request.content)))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "here it is"},
            {"inlineData": {"mimeType": "image/png", "data": PNG_B64}},
        ]}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, width, height = image_client._generate_openai(_gemini_cfg(), client, "a lantern")

    assert content.startswith(b"\x89PNG")
    assert (width, height) == (1, 1)  # tamanho lido da própria imagem
    [(path, headers, body)] = seen
    assert path == "/v1beta/models/gemini-3-pro-image-preview:generateContent"
    assert headers["x-goog-api-key"] == "google-key"
    assert "authorization" not in headers
    assert body["contents"] == [{"parts": [{"text": "a lantern"}]}]
    assert body["generationConfig"]["imageConfig"] == {"aspectRatio": "16:9"}


def test_gemini_image_retries_plain_when_options_are_rejected():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "generationConfig" in body:
            return httpx.Response(400, json={"error": {"message": "Unknown field imageConfig"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"inline_data": {"mime_type": "image/png", "data": PNG_B64}}]}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, _, _ = image_client._generate_openai(_gemini_cfg(), client, "a lantern")

    assert content.startswith(b"\x89PNG")
    assert [("generationConfig" in body) for body in bodies] == [True, False]


def test_gemini_image_explains_quota_and_refusal():
    def quota(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "You exceeded your current quota"}})

    def refused(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"candidates": [{"finishReason": "IMAGE_SAFETY",
                                                         "content": {"parts": []}}]})

    for handler, expected in ((quota, "cota"), (refused, "IMAGE_SAFETY")):
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            try:
                image_client._generate_openai(_gemini_cfg(), client, "a lantern")
            except image_client.ImageError as exc:
                assert expected in exc.message
            else:
                raise AssertionError("expected ImageError")


def _chat_image_response(data_url: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {
        "role": "assistant", "content": None,
        "images": [{"type": "image_url", "image_url": {"url": data_url}}]}}]})


def _remote_cfg(base: str, **extra):
    values = {"provider": "openai_compatible", "openai_base_url": base,
              "openai_api_key": "provider-secret", "openai_model": "google/gemini-nano-banana-3",
              "openai_size": "1344x768"}
    values.update(extra)
    return _cfg(**values)


def test_nous_generates_images_through_chat_route():
    """A Nous não tem /images/generations (404): os modelos de imagem dela
    respondem por /chat/completions, como no OpenRouter."""
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, json.loads(request.content)))
        return _chat_image_response(f"data:image/png;base64,{PNG_B64}")

    cfg = _remote_cfg("https://inference-api.nousresearch.com/v1")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, _, _ = image_client._generate_openai(cfg, client, "a lantern")

    assert content.startswith(b"\x89PNG")
    [(path, body)] = seen
    assert path == "/v1/chat/completions"
    assert body["modalities"] == ["image", "text"]
    assert body["tags"] == ["user=aidungeon"]
    assert body["image_config"] == {"aspect_ratio": "16:9"}
    assert body["messages"] == [{"role": "user", "content": "a lantern"}]


def test_unknown_server_without_images_route_falls_back_to_chat_and_remembers():
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        if request.url.path == "/v1/images/generations":
            return httpx.Response(404, text="404 Not Found")
        return _chat_image_response(f"data:image/png;base64,{PNG_B64}")

    cfg = _remote_cfg("https://gateway-a.example/v1")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        first, _, _ = image_client._generate_openai(cfg, client, "a lantern")
        second, _, _ = image_client._generate_openai(cfg, client, "a lantern")

    assert first.startswith(b"\x89PNG") and second.startswith(b"\x89PNG")
    assert paths == ["/v1/images/generations", "/v1/chat/completions", "/v1/chat/completions"]


def test_error_names_both_routes_when_neither_generates():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/images/generations":
            return httpx.Response(404, text="404 Not Found")
        return httpx.Response(400, json={"error": {"message": "model has no image output"}})

    cfg = _remote_cfg("https://gateway-b.example/v1")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        try:
            image_client._generate_openai(cfg, client, "a lantern")
        except image_client.ImageError as exc:
            assert "images/generations" in exc.message
            assert "model has no image output" in exc.message
        else:
            raise AssertionError("expected ImageError")


def test_chat_route_retries_without_image_config_when_rejected():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        if "image_config" in body:
            return httpx.Response(400, json={"error": {"message": "unknown field image_config"}})
        return _chat_image_response(f"data:image/png;base64,{PNG_B64}")

    cfg = _remote_cfg("https://openrouter.ai/api/v1")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, _, _ = image_client._generate_openai(cfg, client, "a lantern")

    assert content.startswith(b"\x89PNG")
    assert [("image_config" in body) for body in bodies] == [True, False]
    assert "tags" not in bodies[0]


def test_remote_jpeg_is_stored_as_png_with_real_dimensions():
    import base64
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (48, 32), (200, 40, 40)).save(buffer, format="JPEG")
    jpeg_b64 = base64.b64encode(buffer.getvalue()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        return _chat_image_response(f"data:image/jpeg;base64,{jpeg_b64}")

    cfg = _remote_cfg("https://inference-api.nousresearch.com/v1")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, width, height = image_client._generate_openai(cfg, client, "a lantern")

    assert content.startswith(b"\x89PNG")
    assert (width, height) == (48, 32)


def _photo(color=(40, 120, 200), size=(1600, 1200)) -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def _sent_photo_size(data_url_or_b64: str) -> tuple[str, tuple[int, int]]:
    import base64
    import io

    from PIL import Image

    raw = base64.b64decode(data_url_or_b64.split(",", 1)[-1])
    with Image.open(io.BytesIO(raw)) as img:
        return img.format, img.size


def test_chat_route_sends_cast_photos_with_names():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _chat_image_response(f"data:image/png;base64,{PNG_B64}")

    cfg = _remote_cfg("https://inference-api.nousresearch.com/v1")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        image_client._generate_openai(
            cfg, client, "Ana and Bruno by the fire",
            references=[_photo(), _photo((200, 40, 40))], labels=["Ana", "Bruno"])

    [body] = bodies
    text, first, second = body["messages"][0]["content"]
    assert text["type"] == "text"
    assert "image 1 is Ana, image 2 is Bruno" in text["text"]
    assert text["text"].endswith("Ana and Bruno by the fire")
    assert first["type"] == second["type"] == "image_url"
    # Reduzida a 1024 no lado maior e em JPEG: o pedido remoto paga por pixel.
    assert _sent_photo_size(first["image_url"]["url"]) == ("JPEG", (1024, 768))
    assert first["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_chat_route_paints_from_text_when_model_refuses_photos():
    kinds = []

    def handler(request: httpx.Request) -> httpx.Response:
        content = json.loads(request.content)["messages"][0]["content"]
        kinds.append("photos" if isinstance(content, list) else "text")
        if isinstance(content, list):
            return httpx.Response(404, json={"error": {
                "message": "No endpoints found that support image input"}})
        return _chat_image_response(f"data:image/png;base64,{PNG_B64}")

    cfg = _remote_cfg("https://openrouter.ai/api/v1", openai_size="")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, _, _ = image_client._generate_openai(
            cfg, client, "Ana by the fire", references=[_photo()], labels=["Ana"])

    assert content.startswith(b"\x89PNG")
    assert kinds == ["photos", "text"]


def test_gemini_native_route_sends_cast_photos():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"inlineData": {"mimeType": "image/png", "data": PNG_B64}}]}}]})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        image_client._generate_openai(
            _gemini_cfg(), client, "Ana by the fire", references=[_photo()], labels=["Ana"])

    [body] = bodies
    text, photo = body["contents"][0]["parts"]
    assert "image 1 is Ana" in text["text"]
    assert photo["inlineData"]["mimeType"] == "image/jpeg"
    assert _sent_photo_size(photo["inlineData"]["data"]) == ("JPEG", (1024, 768))


def test_images_route_server_paints_without_photos():
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"data": [{"b64_json": PNG_B64}]})

    cfg = _remote_cfg("https://images-only.example/v1", openai_model="flux")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        content, _, _ = image_client._generate_openai(
            cfg, client, "Ana by the fire", references=[_photo()], labels=["Ana"])

    assert content.startswith(b"\x89PNG")
    [(path, body)] = bodies
    assert path == "/v1/images/generations"
    assert body["prompt"] == "Ana by the fire"


def test_mandatory_face_photo_never_falls_back_to_text():
    """Retrato que tem de manter o rosto: sem rota que receba a foto, falha
    em vez de pintar (e cobrar) outra pessoa."""
    paths = []

    def handler(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(404, text="404 Not Found")

    cfg = _remote_cfg("https://images-only-b.example/v1", openai_model="flux")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        try:
            image_client._generate_openai(
                cfg, client, "same person", references=[_photo()], required=True)
        except image_client.ImageError as exc:
            assert "mesmo rosto" in exc.message
        else:
            raise AssertionError("expected ImageError")

    assert set(paths) == {"/v1/chat/completions"}


def test_generate_image_remote_rules_for_photos(tmp_path):
    """init_image vira foto obrigatória; cena explícita não manda foto para fora."""
    bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return _chat_image_response(f"data:image/png;base64,{PNG_B64}")

    cfg = _remote_cfg("https://inference-api.nousresearch.com/v1",
                      storage_dir=str(tmp_path), openai_size="")
    transport = httpx.MockTransport(handler)
    common = {"adventure_id": "adv-1", "transport": transport}

    image_client.generate_image(cfg, "same person", image_id="a", init_image=_photo(), **common)
    assert isinstance(bodies[-1]["messages"][0]["content"], list)

    image_client.generate_image(
        cfg, "Ana undressed", image_id="b", reference_images=[_photo()],
        reference_labels=["Ana"], explicit=True, **common)
    assert bodies[-1]["messages"][0]["content"] == "Ana undressed"

    sent = len(bodies)
    try:
        image_client.generate_image(
            cfg, "same person", image_id="c", init_image=_photo(), explicit=True, **common)
    except image_client.ImageError as exc:
        assert "mesmo rosto" in exc.message
    else:
        raise AssertionError("expected ImageError")
    assert len(bodies) == sent

    assert image_client.takes_references(cfg) is True
    assert image_client.takes_references(cfg, explicit=True) is False
    assert image_client.takes_references({"provider": "comfyui"}, explicit=True) is True
