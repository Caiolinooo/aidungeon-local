"""Cliente de geração de imagens (v2) — espelha a estrutura de app/llm_client.py.

Providers (settings.image.provider, config efetiva de settings_store):
- `sdwebui`: POST {sdwebui_base_url}{txt2img_path} (A1111/SD.Next/Forge com
  --api) com JSON {prompt, negative_prompt, steps, width, height}; a resposta
  traz `images[0]` em base64 (png).
- `openai_compatible`: POST {openai_base_url}/images/generations com Bearer
  (openai_api_key, pode ser vazia), JSON {model, prompt, size, response_format:
  "b64_json"}; aceita `data[0].b64_json` ou `data[0].url` (neste caso baixa o
  arquivo da URL). Fogem desse contrato: OpenRouter e Nous geram por
  /chat/completions (também o servidor sem /images/generations) e o Google pela rota
  nativa `models/<id>:generateContent`.
- `comfyui`: POST {comfyui_base_url}/prompt e depois GET /history/{prompt_id}
  e GET /view. `engine` omisso ou `qwen` (default) monta UNETLoader,
  CLIPLoader qwen_image, TextEncodeQwenImage21, ModelSamplingAuraFlow,
  ManualSigmas e SamplerCustom. Referências entram no encoder visual;
  retratos com âncora usam seu latent zero e cenas usam EmptyLatentImage.
  `engine=flux2_klein` é opt-in e lê `comfyui_flux2` (UNET FP8, CLIP
  qwen_3_4b type=flux2, flux2-vae): EmptyFlux2LatentImage e Flux2Scheduler
  no mesmo canvas já múltiplo de 16 (860x820 vira 848x816; Qwen não alinha),
  4 passos, CFG 1, euler. Referências passam por LoadImage,
  ImageScaleToTotalPixels, VAEEncode e ReferenceLatent (teto 4).
  `engine=z_image_turbo` é opt-in: UnetLoaderGGUF Q4_K_M, CLIP lumina2 na
  CPU, EmptySD3LatentImage. Não liga referência. Não altera `comfyui_unet`
  nem os grafos LTXV/Wan.

O PNG decodificado é salvo em {storage_dir}/{adventure_id}/{image_id}.png
(storage_dir relativo à raiz do repo) e o caminho RELATIVO é devolvido para
ser gravado em images.file_path.

`generate_clip` é image-to-video no mesmo ComfyUI. O default é `ltxv`
(CheckpointLoaderSimple + CLIPLoader `ltxv` + LTXVImgToVideo + SamplerCustom).
`engine=wan` é opt-in e usa o TI2V 5B (template video_wan2_2_5B_ti2v; GGUF
usa UnetLoaderGGUF). `engine=h3` é opt-in: UnetLoaderGGUF Q4_0, CLIP minimax
na CPU, MiniMaxH3ImageToVideo. Não carrega o VAE de áudio. Lê `comfyui_video`
e não apaga `unet`/`vae` do Wan nem altera `provider` ou `comfyui_unet`.
Não chama narrador nem voz. O arquivo gravado é um MP4 (ftyp), nunca um PNG
renomeado.

Erros: falha de conexão/timeout → ImageUnreachable ("unreachable");
401/403 → ImageAuthError ("auth_error"); demais → ImageError. A api_key
NUNCA é escrita em logs/mensagens de erro.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import re
import logging
import random
import time
import uuid
from typing import Any, Callable

import httpx

from app import db, face_regions, image_budget

log = logging.getLogger("aidungeon.image")


class ImageError(Exception):
    code = "error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class ImageUnreachable(ImageError):
    code = "unreachable"


class ImageAuthError(ImageError):
    code = "auth_error"


# ---------------------------------------------------------------- helpers
def _make_client(transport: httpx.BaseTransport | None, timeout: float) -> httpx.Client:
    t = httpx.Timeout(timeout, connect=min(10.0, timeout))
    kwargs: dict[str, Any] = {"timeout": t, "trust_env": False}
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.Client(**kwargs)


def _post_json(client: httpx.Client, url: str, payload: dict,
               headers: dict[str, str], what: str) -> dict:
    """POST JSON com mapeamento de erros do contrato; devolve o corpo JSON."""
    try:
        resp = client.post(url, json=payload, headers=headers)
    except httpx.TransportError as exc:
        raise ImageUnreachable(f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
    if resp.status_code in (401, 403):
        raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em {what}")
    if resp.status_code != 200:
        detail = _comfy_rejection(resp) or resp.text[:200]
        raise ImageError(f"HTTP {resp.status_code} em {what}: {detail}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise ImageError(f"resposta de {what} não é JSON") from exc
    if not isinstance(data, dict):
        raise ImageError(f"resposta de {what} inválida (não é objeto JSON)")
    return data


def _comfy_node_errors(node_errors: Any) -> str:
    """`node_errors` do ComfyUI em uma linha por nó: qual entrada, qual valor.

    O `details` do ComfyUI já vem como `unet_name: 'x.safetensors' not in [...]`.
    """
    lines = []
    for node_id, node in (node_errors if isinstance(node_errors, dict) else {}).items():
        node = node if isinstance(node, dict) else {}
        reasons = [
            ": ".join(str(item[key]) for key in ("message", "details") if item.get(key))[:300]
            for item in node.get("errors") or [] if isinstance(item, dict)
        ]
        lines.append(f"nó {node_id} ({node.get('class_type') or '?'}): "
                     + ("; ".join(reasons[:3]) or "sem detalhe"))
    return " | ".join(lines[:4])


def _comfy_rejection(resp: httpx.Response) -> str:
    """Motivo legível de um /prompt recusado. '' quando o corpo não é do ComfyUI."""
    try:
        data = resp.json()
    except ValueError:
        return ""
    if not isinstance(data, dict) or "node_errors" not in data:
        return ""
    error = data.get("error") if isinstance(data.get("error"), dict) else {}
    return _comfy_node_errors(data["node_errors"]) or ": ".join(
        str(error[key]) for key in ("message", "details") if error.get(key))[:300]


def _get_json(client: httpx.Client, url: str,
              headers: dict[str, str], what: str) -> dict:
    """GET JSON para health checks; nunca inicia uma geração."""
    try:
        resp = client.get(url, headers=headers)
    except httpx.TransportError as exc:
        raise ImageUnreachable(f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
    if resp.status_code in (401, 403):
        raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em {what}")
    if resp.status_code != 200:
        raise ImageError(f"HTTP {resp.status_code} em {what}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise ImageError(f"resposta de {what} não é JSON") from exc
    if not isinstance(data, dict):
        raise ImageError(f"resposta de {what} inválida (não é objeto JSON)")
    return data


def _download(client: httpx.Client, url: str, headers: dict[str, str],
              configured_url: str) -> bytes:
    """Baixa uma imagem sem levar a credencial do provider a outra origem."""
    configured = httpx.URL(configured_url)
    configured_origin = (configured.scheme, configured.host, configured.port)
    current_url = url
    for redirect_count in range(6):
        request = client.build_request("GET", current_url, headers=headers)
        origin = (request.url.scheme, request.url.host, request.url.port)
        if origin != configured_origin and "Authorization" in request.headers:
            del request.headers["Authorization"]
        try:
            resp = client.send(request, follow_redirects=False)
        except httpx.TransportError as exc:
            raise ImageUnreachable(
                f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
        location = resp.headers.get("location")
        if not resp.is_redirect or not location:
            break
        if redirect_count == 5:
            raise ImageError("excesso de redirects ao baixar imagem")
        current_url = str(resp.url.join(location))
    if resp.status_code in (401, 403):
        raise ImageAuthError(f"auth_error: HTTP {resp.status_code} ao baixar imagem")
    if resp.status_code != 200:
        raise ImageError(f"HTTP {resp.status_code} ao baixar imagem: {resp.text[:200]}")
    return resp.content


def _decode_b64(raw: str, what: str) -> bytes:
    """Base64 → bytes, tolerando prefixo data-url ('data:image/png;base64,')."""
    if "," in raw and raw.lstrip().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ImageError(f"{what}: base64 inválido na resposta do provider") from exc


def _save_png(cfg: dict, adventure_id: str, image_id: str, content: bytes) -> str:
    """Grava o PNG em {storage_dir}/{adventure_id}/{image_id}.png (relativo ao
    repo) e devolve o caminho relativo (posix) para images.file_path."""
    directory = db.REPO_ROOT / cfg["storage_dir"] / adventure_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{image_id}.png"
    path.write_bytes(content)
    try:
        return path.relative_to(db.REPO_ROOT).as_posix()
    except ValueError:
        # storage_dir fora do repo (ex.: override em testes) — caminho absoluto
        return str(path)


# ---------------------------------------------------------------- providers
# Anatomia e enquadramento, em todo txt2img e img2img. O negative do
# settings cobre estilo; isto cobre a mão a mais e a segunda cabeça.
_STANDARD_NEGATIVE = (
    "bad anatomy, bad hands, extra fingers, missing fingers, fused fingers, "
    "extra limbs, extra arms, extra legs, malformed hands, deformed face, "
    "duplicate person, two heads, extra head, cropped, out of frame, "
    "jpeg artifacts, blurry, lowres, plastic skin, doll, "
    # Estampa com letras saía como texto ilegível na roupa (só vale com CFG > 1
    # no Flux2; com CFG 1 quem resolve é a estampa descrita sem letras).
    "text, letters, words, writing, lettering"
)


def _merged_negative(cfg: dict) -> str:
    seen: list[str] = []
    folded = set()
    for part in ((cfg.get("negative_prompt") or ""), _STANDARD_NEGATIVE):
        for bit in part.split(","):
            bit = " ".join(bit.split())
            key = bit.casefold()
            if bit and key not in folded:
                folded.add(key)
                seen.append(bit)
    return ", ".join(seen)


def _sd_payload(cfg: dict, prompt: str, width: int, height: int) -> dict:
    # DPM++ 2M Karras e CFG 5 servem o epiCRealism XL (pede CFG 3-6).
    # O checkpoint é travado por _apply_checkpoint em volta deste payload.
    payload = {
        "prompt": prompt,
        "negative_prompt": _merged_negative(cfg),
        "steps": cfg["sdwebui_steps"],
        "width": width,
        "height": height,
        "sampler_name": cfg.get("sampler_name", "DPM++ 2M"),
        "scheduler": cfg.get("scheduler", "Karras"),
        "cfg_scale": float(cfg.get("cfg_scale", 5)),
    }
    if cfg.get("seed") is not None:
        payload["seed"] = int(cfg["seed"])
    return payload


def _apply_checkpoint(cfg: dict, payload: dict) -> dict:
    """Trava o checkpoint sem safety checker. Sem nome, usa o que o WebUI já carregou."""
    checkpoint = " ".join(str(cfg.get("sd_model_checkpoint") or "").split())
    if not checkpoint:
        return payload
    payload["override_settings"] = {"sd_model_checkpoint": checkpoint}
    payload["override_settings_restore_afterwards"] = False
    return payload


def _sd_base(cfg: dict) -> str:
    base = cfg["sdwebui_base_url"].rstrip("/")
    if not base:
        raise ImageError("config_error: image.providers.sdwebui.base_url vazio")
    return base


def _first_image(data: dict, what: str) -> bytes:
    images = data.get("images")
    if not isinstance(images, list) or not images:
        raise ImageError(f"resposta de {what} sem lista 'images'")
    return _decode_b64(str(images[0]), what)
# InstantID preserva uma identidade por condicionamento. Com vários NPCs,
# unidades paralelas misturam os rostos; cada referência entra num passe
# img2img mascarado separado, mantendo as demais regiões intactas.
_REFERENCE_MODULE = "InsightFace (InstantID)"
_REFERENCE_MODEL = "ip-adapter-instantid"
_REFERENCE_WEIGHT = 1.0
_REGION_DENOISE = 0.45
_MAX_REFERENCES = 6


def _reference_unit(image: bytes) -> dict:
    return {
        "enabled": True,
        "module": _REFERENCE_MODULE,
        "model": _REFERENCE_MODEL,
        "weight": _REFERENCE_WEIGHT,
        "image": base64.b64encode(image).decode("ascii"),
        "resize_mode": "Crop and Resize",
        "processor_res": -1,
        "threshold_a": -1,
        "threshold_b": -1,
        "guidance_start": 0.0,
        "guidance_end": 1.0,
        "pixel_perfect": False,
        "control_mode": "ControlNet is more important",
    }


def _face_mask(width: int, height: int,
               box: tuple[float, float, float, float]) -> bytes:
    """Máscara elíptica da cabeça; corpo, outras pessoas e cenário ficam fora."""
    import io
    from PIL import Image, ImageDraw, ImageFilter
    x, y, face_width, face_height = box
    x0 = max(0, round(x - face_width * 0.35))
    y0 = max(0, round(y - face_height * 0.45))
    x1 = min(width, round(x + face_width * 1.35))
    y1 = min(height, round(y + face_height * 1.35))
    image = Image.new("L", (width, height), 0)
    ImageDraw.Draw(image).ellipse((x0, y0, x1, y1), fill=255)
    image = image.filter(ImageFilter.GaussianBlur(
        radius=max(4, round(face_width * 0.12))))
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()

def _mask_without_previous(mask: bytes, previous_masks: list[bytes]) -> bytes:
    """Bloqueia rostos já refinados, inclusive onde elipses se sobrepõem."""
    import io
    from PIL import Image
    current = Image.open(io.BytesIO(mask)).convert("L")
    for previous in previous_masks:
        protected = Image.open(io.BytesIO(previous)).convert("L").point(
            lambda value: 255 if value else 0)
        current = Image.composite(Image.new("L", current.size, 0), current, protected)
    output = io.BytesIO()
    current.save(output, format="PNG")
    return output.getvalue()


def _attach_reference(payload: dict, image: bytes | None) -> dict:
    if image:
        payload["alwayson_scripts"] = {
            "controlnet": {"args": [_reference_unit(image)]},
        }
    return payload


def _refine_region(cfg: dict, client: httpx.Client, prompt: str,
                   init_image: bytes, reference: bytes, mask: bytes,
                   *, width: int, height: int) -> bytes:
    payload = _apply_checkpoint(cfg, _sd_payload(cfg, prompt, width, height))
    payload.update({
        "init_images": [base64.b64encode(init_image).decode("ascii")],
        "mask": base64.b64encode(mask).decode("ascii"),
        "denoising_strength": _REGION_DENOISE,
        "inpainting_fill": 1,
        "inpaint_full_res": True,
        "inpaint_full_res_padding": 32,
        "inpainting_mask_invert": 0,
    })
    _attach_reference(payload, reference)
    path = cfg.get("img2img_path") or "/sdapi/v1/img2img"
    data = _post_json(client, f"{_sd_base(cfg)}{path}", payload,
                      {"Accept": "application/json"}, "img2img")
    return _first_image(data, "img2img")


def _generate_sdwebui(cfg: dict, client: httpx.Client, prompt: str,
                      width: int | None = None, height: int | None = None,
                      references: list[bytes] | None = None,
                      expected_people: int | None = None,
                      ) -> tuple[bytes, int, int]:
    width = int(width or cfg["sdwebui_width"])
    height = int(height or cfg["sdwebui_height"])
    images = [raw for raw in (references or []) if raw][:_MAX_REFERENCES]
    payload = _apply_checkpoint(cfg, _sd_payload(cfg, prompt, width, height))
    if len(images) == 1:
        _attach_reference(payload, images[0])
    data = _post_json(client, f"{_sd_base(cfg)}{cfg['txt2img_path']}",
                      payload, {"Accept": "application/json"}, "txt2img")
    content = _first_image(data, "txt2img")
    if len(images) > 1:
        try:
            boxes = face_regions.match_faces(
                content, width=width, height=height, count=len(images),
                expected_people=expected_people)
        except face_regions.FaceDetectionError as exc:
            raise ImageError(f"multi_reference_face_detection: {exc}") from exc
        masks = [_face_mask(width, height, box) for box in boxes]
        for index, (reference, mask) in enumerate(zip(images, masks)):
            if index:
                mask = _mask_without_previous(mask, masks[:index])
            content = _refine_region(
                cfg, client, prompt, content, reference, mask,
                width=width, height=height,
            )
    return content, width, height


def _generate_sdwebui_img2img(cfg: dict, client: httpx.Client, prompt: str,
                              init_image: bytes, width: int | None,
                              height: int | None,
                              denoising_strength: float,
                              references: list[bytes] | None = None,
                              ) -> tuple[bytes, int, int]:
    """Pinta a partir de um PNG já salvo. denoise baixo mantém o mesmo rosto."""
    width = int(width or cfg["sdwebui_width"])
    height = int(height or cfg["sdwebui_height"])
    images = [raw for raw in (references or []) if raw][:_MAX_REFERENCES]
    if len(images) > 1:
        raise ImageError("img2img aceita uma referência por passe")
    payload = _apply_checkpoint(cfg, _sd_payload(cfg, prompt, width, height))
    payload["init_images"] = [base64.b64encode(init_image).decode("ascii")]
    payload["denoising_strength"] = denoising_strength
    _attach_reference(payload, images[0] if images else None)
    path = cfg.get("img2img_path") or "/sdapi/v1/img2img"
    data = _post_json(client, f"{_sd_base(cfg)}{path}", payload,
                      {"Accept": "application/json"}, "img2img")
    return _first_image(data, "img2img"), width, height


def _extract_chat_image_url(data: dict) -> str | None:
    """Extrai data-URL ou URL HTTP de imagem de respostas OpenRouter/chat multimodal."""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    msg = (choices[0] or {}).get("message")
    if not isinstance(msg, dict):
        return None
    images = msg.get("images")
    if isinstance(images, list):
        for item in images:
            if isinstance(item, str) and item.strip():
                return item.strip()
            if isinstance(item, dict):
                img_url = item.get("image_url")
                if isinstance(img_url, dict) and img_url.get("url"):
                    return str(img_url["url"]).strip()
                if isinstance(img_url, str) and img_url.strip():
                    return img_url.strip()
                if item.get("url"):
                    return str(item["url"]).strip()
                if item.get("b64_json"):
                    return f"data:image/png;base64,{item['b64_json']}"
    content = msg.get("content")
    if isinstance(content, list):
        for part in content:
            if not isinstance(part, dict):
                continue
            img_url = part.get("image_url")
            if isinstance(img_url, dict) and img_url.get("url"):
                return str(img_url["url"]).strip()
            if part.get("b64_json"):
                return f"data:image/png;base64,{part['b64_json']}"
    elif isinstance(content, str) and "data:image/" in content:
        start = content.find("data:image/")
        end = len(content)
        for delim in (")", '"', "'", " ", "\n"):
            pos = content.find(delim, start)
            if pos != -1 and pos < end:
                end = pos
        return content[start:end].strip()
    return None


# Fotos de referência em servidor remoto: quantas vão e com que lado maior.
_REMOTE_MAX_REFERENCES = 4
_REMOTE_REFERENCE_SIDE = 1024
_NO_IMG2IMG = "Não dá para manter o mesmo rosto: este provedor de imagem não tem img2img."


def takes_references(cfg: dict, *, explicit: bool = False) -> bool:
    """Se o provedor configurado recebe fotos de referência neste pedido.

    Servidor remoto recebe só em cena não explícita: retrato de ficha pode ser
    foto de pessoa real, e essa foto não sai da máquina para pintar nudez.
    """
    provider = cfg.get("provider") or "sdwebui"
    if provider in ("comfyui", "sdwebui"):
        return True
    return provider == "openai_compatible" and not explicit


def _remote_references(references: list[bytes] | None) -> list[str]:
    """Referências em JPEG base64, reduzidas: o pedido remoto paga por pixel.

    Bytes que não abrem como imagem ficam de fora.
    """
    import io

    from PIL import Image
    out: list[str] = []
    for raw in (references or [])[:_REMOTE_MAX_REFERENCES]:
        try:
            with Image.open(io.BytesIO(raw)) as img:
                img = img.convert("RGB")
                img.thumbnail((_REMOTE_REFERENCE_SIDE, _REMOTE_REFERENCE_SIDE))
                buffer = io.BytesIO()
                img.save(buffer, format="JPEG", quality=90)
        except Exception:  # noqa: BLE001 - referência ilegível só não entra
            continue
        out.append(base64.b64encode(buffer.getvalue()).decode("ascii"))
    return out


def _reference_brief(count: int, labels: list[str] | None) -> str:
    """Frase que liga cada foto anexada a um personagem do prompt."""
    names = [" ".join(str(label).split()) for label in (labels or [])]
    if count == 1 and not any(names):
        who = "A reference photo of the character is attached."
    elif len(names) == count and all(names):
        who = "Reference photos are attached, one per character: " + ", ".join(
            f"image {index} is {name}" for index, name in enumerate(names, start=1)) + "."
    else:
        who = ("Reference photos are attached, one per character, in the order the "
               "characters are described below.")
    return (f"{who} Keep each character's face, hair, skin tone and build exactly as in "
            "their photo. Use the photos only for identity: do not copy their background, "
            "pose, framing or lighting. Scene to paint: ")


def _post_first_accepted(client: httpx.Client, url: str, payloads: list[dict],
                         headers: dict[str, str], what: str) -> dict:
    """Tenta os corpos em ordem, do mais completo ao mais simples.

    Só passa ao próximo quando o servidor recusa o pedido em si (400/404/422):
    modelo que não aceita foto de entrada ou não conhece a opção de proporção.
    """
    last: ImageError | None = None
    for payload in payloads:
        try:
            return _post_json(client, url, payload, headers, what)
        except ImageError as exc:
            if not any(f"HTTP {status}" in exc.message for status in (400, 404, 422)):
                raise
            last = exc
    assert last is not None
    raise last


def _generate_chat_image(
    cfg: dict, client: httpx.Client, base: str, headers: dict[str, str], prompt: str,
    references: list[str] | None = None, labels: list[str] | None = None,
    required: bool = False,
) -> tuple[bytes, int | None, int | None]:
    """Imagem por `/chat/completions` com `modalities`, o contrato do OpenRouter.

    É como OpenRouter e Nous entregam os modelos que devolvem imagem: a Nous
    responde 404 em `/images/generations` (medido em 2026-12-21). As fotos de
    referência vão como `image_url` na mesma mensagem. Modelo que recusa a foto
    pinta só com o texto, a não ser que a foto seja obrigatória (`required`).
    """
    plain: dict[str, Any] = {
        "model": cfg["openai_model"],
        "messages": [{"role": "user", "content": prompt}],
        "modalities": ["image", "text"],
    }
    if "nousresearch.com" in base.lower():
        plain["tags"] = ["user=aidungeon"]  # a Nous exige em parte do catálogo
    bodies = [plain]
    if references:
        content: list[dict] = [
            {"type": "text", "text": _reference_brief(len(references), labels) + prompt}]
        content += [{"type": "image_url",
                     "image_url": {"url": f"data:image/jpeg;base64,{item}"}}
                    for item in references]
        with_photos = {**plain, "messages": [{"role": "user", "content": content}]}
        bodies = [with_photos] if required else [with_photos, plain]
    aspect = _gemini_aspect(cfg.get("openai_size"))
    if aspect:
        # Cada corpo primeiro com a proporção e depois sem, para o modelo que a recusa.
        bodies = [variant for body in bodies
                  for variant in ({**body, "image_config": {"aspect_ratio": aspect}}, body)]
    try:
        data = _post_first_accepted(client, f"{base}/chat/completions", bodies, headers,
                                    "chat/completions (image)")
    except ImageError as exc:
        if required and references:
            raise type(exc)(f"{_NO_IMG2IMG} ({exc.message})") from exc
        raise
    target = _extract_chat_image_url(data)
    if not target:
        raise ImageError("o modelo respondeu pela rota de chat sem nenhuma imagem")
    if target.lstrip().startswith("data:"):
        content_bytes = _decode_b64(target, "chat/completions (image)")
    else:
        content_bytes = _download(client, target, headers, base)
    return content_bytes, None, None


# Proporções que os modelos de imagem do Gemini aceitam em imageConfig.aspectRatio.
_GEMINI_ASPECTS = ("1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9")


def _gemini_aspect(size: Any) -> str | None:
    """Proporção do Gemini mais próxima de um tamanho "LxA"; None se ilegível."""
    try:
        width, height = (int(v) for v in str(size).lower().replace("×", "x").split("x", 1))
        ratio = width / height
    except (ValueError, ZeroDivisionError):
        return None
    if ratio <= 0:
        return None

    def distance(aspect: str) -> float:
        w, h = aspect.split(":")
        return abs(math.log(ratio * int(h) / int(w)))

    return min(_GEMINI_ASPECTS, key=distance)


def _generate_gemini_image(
    cfg: dict, client: httpx.Client, base: str, prompt: str,
    references: list[str] | None = None, labels: list[str] | None = None,
    required: bool = False,
) -> tuple[bytes, int | None, int | None]:
    """Imagem pela rota nativa do Google (`models/<id>:generateContent`).

    A rota compatível `/openai/images/generations` só conhece dois modelos e
    devolve 404 para os demais e para o id com `models/`, que é o formato que a
    lista de modelos do próprio Google entrega (medido em 2026-12-21). A nativa
    atende todos os modelos de imagem da lista, aceita proporção e recebe as
    fotos de referência como `inlineData`.
    """
    root = base[: -len("/openai")] if base.lower().endswith("/openai") else base
    model = str(cfg.get("openai_model") or "").strip()
    if model.lower().startswith("models/"):
        model = model[len("models/"):]
    if not model:
        raise ImageError("config_error: modelo de imagem do Google vazio")
    headers = {"Accept": "application/json"}
    if cfg.get("openai_api_key"):
        headers["x-goog-api-key"] = str(cfg["openai_api_key"])
    plain: dict[str, Any] = {"contents": [{"parts": [{"text": prompt}]}]}
    bodies = [plain]
    if references:
        parts: list[dict] = [{"text": _reference_brief(len(references), labels) + prompt}]
        parts += [{"inlineData": {"mimeType": "image/jpeg", "data": item}}
                  for item in references]
        with_photos = {"contents": [{"parts": parts}]}
        bodies = [with_photos] if required else [with_photos, plain]
    generation: dict[str, Any] = {"responseModalities": ["IMAGE"]}
    aspect = _gemini_aspect(cfg.get("openai_size"))
    if aspect:
        generation["imageConfig"] = {"aspectRatio": aspect}
    # Cada corpo primeiro com as opções e depois sem, para o modelo que as recusa.
    bodies = [variant for body in bodies
              for variant in ({**body, "generationConfig": generation}, body)]
    url = f"{root}/models/{model}:generateContent"
    try:
        data = _post_first_accepted(client, url, bodies, headers, "generateContent")
    except ImageError as exc:
        if "HTTP 429" in exc.message:
            raise ImageError(
                "O Google recusou o pedido por cota (HTTP 429). A chave gratuita do Google "
                "tem cota zero para gerar imagens: ative o faturamento do projeto em "
                "aistudio.google.com. Se a conta já é paga, o limite por minuto estourou; "
                "tente de novo em instantes.") from exc
        if required and references:
            raise type(exc)(f"{_NO_IMG2IMG} ({exc.message})") from exc
        raise
    candidates = data.get("candidates")
    first = candidates[0] if isinstance(candidates, list) and candidates else {}
    first = first if isinstance(first, dict) else {}
    content = first.get("content") if isinstance(first.get("content"), dict) else {}
    for part in content.get("parts") or []:
        if not isinstance(part, dict):
            continue
        inline = part.get("inlineData") or part.get("inline_data")
        if isinstance(inline, dict) and inline.get("data"):
            return _decode_b64(str(inline["data"]), "generateContent"), None, None
    feedback = data.get("promptFeedback") if isinstance(data.get("promptFeedback"), dict) else {}
    reason = feedback.get("blockReason") or first.get("finishReason") or "sem motivo informado"
    raise ImageError(f"o Google não devolveu imagem (motivo: {reason})")


# Endereços que entregam imagem só pela rota de chat.
_CHAT_IMAGE_HOSTS = ("openrouter.ai", "nousresearch.com")
# Rota que já gerou imagem, por (endereço, modelo): poupa o pedido que dá 404.
_IMAGE_ROUTE: dict[tuple[str, str], str] = {}


def _as_png(content: bytes, width: int | None, height: int | None,
            ) -> tuple[bytes, int | None, int | None]:
    """Garante PNG no disco (há provedor que devolve JPEG) e lê o tamanho real.

    Bytes que não abrem como imagem seguem como vieram.
    """
    import io

    from PIL import Image
    try:
        with Image.open(io.BytesIO(content)) as img:
            size = img.size
            if img.format != "PNG":
                out = io.BytesIO()
                img.convert("RGBA" if "A" in img.getbands() else "RGB").save(out, format="PNG")
                content = out.getvalue()
    except Exception:  # noqa: BLE001 - imagem ilegível não é erro deste passo
        return content, width, height
    return content, size[0], size[1]


def _generate_openai(
    cfg: dict, client: httpx.Client, prompt: str, *,
    references: list[bytes] | None = None, labels: list[str] | None = None,
    required: bool = False,
) -> tuple[bytes, int | None, int | None]:
    """Imagem em servidor remoto, pela rota que o endereço e o modelo atendem.

    Google: rota nativa. OpenRouter e Nous: chat. Os demais: `/images/generations`
    e, se o servidor não tiver essa rota (404/405/501), chat; a rota que
    funcionou fica lembrada para os pedidos seguintes.

    `references` são fotos dos personagens (`labels`, os nomes, na mesma ordem).
    Vão nas rotas que recebem imagem de entrada: a nativa do Google e a de chat.
    `/images/generations` só recebe texto: ali a cena sai sem as fotos e, com
    `required` (retrato que tem de manter o rosto), o pedido falha.
    """
    base = cfg["openai_base_url"].rstrip("/")
    if not base:
        raise ImageError("config_error: image.providers.openai_compatible.base_url vazio")
    low_base = base.lower()
    headers = {"Accept": "application/json"}
    if cfg.get("openai_api_key"):
        headers["Authorization"] = f"Bearer {cfg['openai_api_key']}"
    if "openrouter.ai" in low_base:
        headers["X-Title"] = "AI Dungeon Local"
    photos = _remote_references(references)
    if required and not photos:
        raise ImageError(_NO_IMG2IMG)
    if "generativelanguage.googleapis.com" in low_base:
        return _as_png(*_generate_gemini_image(
            cfg, client, base, prompt, photos, labels, required))
    key = (low_base, str(cfg.get("openai_model") or ""))
    route = _IMAGE_ROUTE.get(key) or (
        "chat" if any(host in low_base for host in _CHAT_IMAGE_HOSTS) else "images")
    if route == "chat" or required:
        # Foto obrigatória só cabe na rota de chat: `/images/generations` pintaria
        # (e cobraria) uma imagem com outro rosto, para ser jogada fora.
        return _as_png(*_generate_chat_image(
            cfg, client, base, headers, prompt, photos, labels, required))
    try:
        result = _generate_images_route(cfg, client, base, headers, prompt)
    except ImageError as exc:
        if not any(f"HTTP {status} em images/generations" in exc.message
                   for status in (404, 405, 501)):
            raise
        try:
            result = _generate_chat_image(
                cfg, client, base, headers, prompt, photos, labels, required)
        except ImageError as chat_exc:
            raise type(chat_exc)(
                f"{exc.message.strip()} | pela rota de chat: {chat_exc.message}") from chat_exc
        _IMAGE_ROUTE[key] = "chat"
        return _as_png(*result)
    if photos:
        log.info("imagem remota: %s só recebe texto; cena pintada sem as fotos", base)
    return _as_png(*result)


def _generate_images_route(
    cfg: dict, client: httpx.Client, base: str, headers: dict[str, str], prompt: str,
) -> tuple[bytes, int | None, int | None]:
    """POST {base}/images/generations (OpenAI, Together, xAI, Fireworks, locais)."""
    low_base = base.lower()

    payload: dict[str, Any] = {
        "model": cfg["openai_model"],
        "prompt": prompt,
        "response_format": "b64_json",
    }
    # xAI (grok-2-image) rejeita o campo `size` no /images/generations
    omit_size_host = "api.x.ai" in low_base
    if cfg.get("openai_size") and not omit_size_host:
        payload["size"] = cfg["openai_size"]

    data: dict | None = None
    for _ in range(3):
        try:
            data = _post_json(client, f"{base}/images/generations", payload, headers,
                              "images/generations")
            break
        except ImageError as exc:
            if "HTTP 400" not in exc.message and "HTTP 422" not in exc.message:
                raise
            low_err = exc.message.lower()
            if "size" in low_err and "size" in payload:
                payload = {k: v for k, v in payload.items() if k != "size"}
                continue
            if "response_format" in payload:
                payload = {k: v for k, v in payload.items() if k != "response_format"}
                continue
            if "size" in payload:
                payload = {k: v for k, v in payload.items() if k != "size"}
                continue
            raise
    assert data is not None
    items = data.get("data")
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        raise ImageError("resposta de images/generations sem lista 'data'")
    first = items[0]
    if first.get("b64_json"):
        content = _decode_b64(str(first["b64_json"]), "images/generations")
    elif first.get("url"):
        content = _download(client, str(first["url"]), headers, base)
    else:
        raise ImageError("resposta de images/generations sem b64_json nem url")
    width = height = None
    if "size" in payload:
        try:  # size "WxH" → dimensões (best-effort; None se formato inesperado)
            w, h = str(payload["size"]).lower().split("x", 1)
            width, height = int(w), int(h)
        except (ValueError, AttributeError):
            pass
    return content, width, height


# ---------------------------------------------------------------- comfyui
def _comfy_base(cfg: dict) -> str:
    base = str(cfg.get("comfyui_base_url") or "").rstrip("/")
    if not base:
        raise ImageError("config_error: image.providers.comfyui.base_url vazio")
    return base


_COMFY_SIGMAS = (
    1.0, 0.978453, 0.95418, 0.926626, 0.89508,
    0.845148, 0.704534, 0.414568, 0.0,
)
_FLUX2_MAX_REFERENCES = 4
_FLUX2_DEFAULTS = {
    "unet": "flux-2-klein-4b-fp8.safetensors",
    "clip": "qwen_3_4b.safetensors",
    "clip_type": "flux2",
    "clip_device": "default",
    "vae": "flux2-vae.safetensors",
    "weight_dtype": "default",
    "steps": 4,
    "cfg": 1.0,
    "sampler": "euler",
    "megapixels": 0.25,
    "upscale_method": "nearest-exact",
    "resolution_steps": 1,
    "max_references": _FLUX2_MAX_REFERENCES,
}


_IMAGE_ENGINES = ("qwen", "flux2_klein", "z_image_turbo", "checkpoint", "custom")


def _comfy_image_engine(cfg: dict) -> str:
    """`engine` omisso ou vazio é `qwen`. Os outros são opt-in.

    `checkpoint` abre um arquivo completo (SDXL, Pony, Illustrious, SD 1.5).
    `custom` roda o fluxo que o usuário colou.
    """
    engine = str(cfg.get("comfyui_engine") or "qwen").strip().lower() or "qwen"
    if engine not in _IMAGE_ENGINES:
        raise ImageError(f"config_error: image.engine desconhecido: {engine!r}")
    return engine


def _unet_loader(name: str, weight_dtype: str = "default") -> dict:
    """GGUF pede o loader do node; safetensors usa o nativo."""
    if str(name).lower().endswith(".gguf"):
        return {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": name}}
    return {"class_type": "UNETLoader", "inputs": {
        "unet_name": name, "weight_dtype": weight_dtype or "default"}}


def _loras(cfg: dict) -> list[dict]:
    return [
        {"name": str(item["name"]).strip(), "strength": float(item.get("strength", 1.0))}
        for item in cfg.get("comfyui_loras") or []
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ]


def _with_loras(graph: dict, cfg: dict, *, model: list, clip: list | None = None) -> dict:
    """Encadeia os LoRAs depois do loader e religa quem lia o modelo (e o CLIP)."""
    loras = _loras(cfg)
    if not loras:
        return graph
    last_model, last_clip = list(model), list(clip) if clip else None
    added: dict = {}
    for index, lora in enumerate(loras):
        node_id = f"lora{index + 1}"
        inputs = {"model": last_model, "lora_name": lora["name"],
                  "strength_model": lora["strength"]}
        if last_clip:
            inputs.update({"clip": last_clip, "strength_clip": lora["strength"]})
            last_clip = [node_id, 1]
        added[node_id] = {
            "class_type": "LoraLoader" if clip else "LoraLoaderModelOnly", "inputs": inputs}
        last_model = [node_id, 0]
    for node in graph.values():
        for key, value in node["inputs"].items():
            if value == model:
                node["inputs"][key] = last_model
            elif clip and value == clip:
                node["inputs"][key] = last_clip
    graph.update(added)
    return graph


_CHECKPOINT_DEFAULTS = {
    "checkpoint": "", "steps": 28, "cfg": 6.0, "sampler": "euler_ancestral",
    "scheduler": "normal", "megapixels": 1.0,
}


def checkpoint_settings(cfg: dict) -> dict:
    raw = cfg.get("comfyui_checkpoint")
    merged = dict(_CHECKPOINT_DEFAULTS)
    for key, default in _CHECKPOINT_DEFAULTS.items():
        value = raw.get(key) if isinstance(raw, dict) else None
        if value is None or value == "":
            continue
        merged[key] = type(default)(value)
    return merged


def _checkpoint_canvas(width: int, height: int, megapixels: float) -> tuple[int, int]:
    """Múltiplos de 8, dentro da área em que o modelo foi treinado.

    O canvas de cena do jogo é 1920×1080; um SDXL nesse tamanho repete gente
    e membros. `megapixels` 0 desliga o teto.
    """
    limit = float(megapixels) * 1024 * 1024
    if limit > 0 and width * height > limit:
        scale = (limit / (width * height)) ** 0.5
        width, height = int(width * scale), int(height * scale)
    return max(64, width // 8 * 8), max(64, height // 8 * 8)


def _seed(cfg: dict) -> int:
    value = cfg.get("seed")
    return random.randint(0, 2**31 - 1) if value is None or int(value) < 0 else int(value)


def _comfy_checkpoint_graph(cfg: dict, prompt: str, *, width: int, height: int) -> dict:
    """Arquivo completo: modelo, CLIP e VAE saem do mesmo loader. Só texto."""
    ck = checkpoint_settings(cfg)
    graph = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {
            "ckpt_name": ck["checkpoint"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["1", 1], "text": prompt}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["1", 1], "text": str(cfg.get("negative_prompt") or "")}},
        "6": {"class_type": "EmptyLatentImage", "inputs": {
            "width": width, "height": height, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["1", 0], "positive": ["4", 0], "negative": ["5", 0],
            "latent_image": ["6", 0], "seed": _seed(cfg),
            "steps": int(ck["steps"]), "cfg": float(ck["cfg"]),
            "sampler_name": ck["sampler"], "scheduler": ck["scheduler"], "denoise": 1}},
        "9": {"class_type": "VAEDecode", "inputs": {
            "samples": ["8", 0], "vae": ["1", 2]}},
        "10": {"class_type": "SaveImage", "inputs": {
            "images": ["9", 0], "filename_prefix": "aidungeon"}},
    }
    return _with_loras(graph, cfg, model=["1", 0], clip=["1", 1])


def _neutral_png() -> bytes:
    import io

    from PIL import Image
    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), (128, 128, 128)).save(buffer, format="PNG")
    return buffer.getvalue()


def _custom_reference_slots(cfg: dict) -> int:
    """Maior `{{reference_N}}` do fluxo próprio. Zero: o fluxo não lê foto."""
    raw = cfg.get("comfyui_custom")
    graph = raw.get("graph") if isinstance(raw, dict) else None
    found = re.findall(r"\{\{reference_(\d+)\}\}", json.dumps(graph or {}))
    return max((int(number) for number in found), default=0)


def _comfy_custom_graph(cfg: dict, prompt: str, image_names: list[str],
                        *, width: int, height: int, video: dict | None = None) -> dict:
    """Fluxo do usuário com os marcadores trocados pelo pedido desta imagem ou clipe.

    Marcador sozinho no campo (`"{{width}}"`) mantém o tipo do valor; dentro de
    um texto maior vira texto. `{{reference_N}}` é o nome do PNG já enviado.
    Clipes também recebem `{{frames}}`, `{{fps}}`, `{{steps}}` e `{{cfg}}`.
    """
    raw = video if video is not None else cfg.get("comfyui_custom")
    template = raw.get("graph") if isinstance(raw, dict) else None
    if not isinstance(template, dict) or not template:
        raise ImageError("config_error: fluxo próprio vazio")
    values: dict = {
        "{{prompt}}": prompt,
        "{{negative}}": str(cfg.get("negative_prompt") or ""),
        "{{width}}": width, "{{height}}": height, "{{seed}}": _seed(cfg),
    }
    if video is not None:
        for key in ("frames", "fps", "steps", "cfg"):
            values["{{" + key + "}}"] = video[key]
    for index, name in enumerate(image_names):
        values[f"{{{{reference_{index + 1}}}}}"] = name
    if image_names and video is None:
        # Fluxo com mais marcadores que fotos: os que sobram repetem a última.
        for index in range(len(image_names), _custom_reference_slots(cfg)):
            values[f"{{{{reference_{index + 1}}}}}"] = image_names[-1]

    def fill(value):
        if isinstance(value, str):
            if value in values:
                return values[value]
            for marker, real in values.items():
                value = value.replace(marker, str(real))
            return value
        if isinstance(value, list):
            return [fill(item) for item in value]
        if isinstance(value, dict):
            return {key: fill(item) for key, item in value.items()}
        return value

    return fill(template)


def reference_capable_cfg(cfg: dict, init_image: bytes | None = None,
                          reference_images: list[bytes] | None = None) -> dict:
    """Cfg do engine que vai de fato pintar este pedido.

    O `z_image_turbo` é só texto→imagem: o grafo dele não tem entrada para a
    âncora nem para as referências, e elas eram descartadas em silêncio. O
    mestre e a ficha do turnaround saíam com uma pessoa genérica, e nas cenas
    ninguém seguia o próprio retrato. Com imagem no pedido, pinta o
    `flux2_klein` (ReferenceLatent) quando o bloco dele está preenchido. O hash
    de cache usa o mesmo cfg, então o que foi pintado sem referência não é
    reaproveitado.
    """
    if (cfg.get("provider") or "sdwebui") != "comfyui":
        return cfg
    if init_image is None and not any(reference_images or []):
        return cfg
    engine = _comfy_image_engine(cfg)
    # Arquivo completo e fluxo próprio sem marcador de referência também só
    # leem texto: a foto do personagem entra pelo Flux.2 Klein.
    if engine not in ("z_image_turbo", "checkpoint", "custom"):
        return cfg
    if engine == "custom" and _custom_reference_slots(cfg):
        return cfg
    flux = flux2_settings(cfg)
    if not all(str(flux.get(label) or "").strip() for label in ("unet", "clip", "vae")):
        return cfg
    return {**cfg, "comfyui_engine": "flux2_klein"}


def with_flux2_cfg(cfg: dict, value: float | None) -> dict:
    """Cópia do cfg com `comfyui_flux2.cfg` trocado para esta geração.

    Cena explícita precisa de CFG > 1 para o negativo valer. O valor não é
    persistido: o próximo See vestido volta ao cfg configurado.
    """
    if value is None:
        return cfg
    out = dict(cfg)
    raw = out.get("comfyui_flux2")
    flux = dict(raw) if isinstance(raw, dict) else {}
    flux["cfg"] = float(value)
    out["comfyui_flux2"] = flux
    return out


def flux2_settings(cfg: dict) -> dict:
    """Bloco `image.providers.comfyui.flux2`. Não lê o UNET do FineView."""
    raw = cfg.get("comfyui_flux2")
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(_FLUX2_DEFAULTS)
    for key, default in _FLUX2_DEFAULTS.items():
        if key not in raw or raw[key] is None:
            continue
        if isinstance(default, float):
            merged[key] = float(raw[key])
        elif isinstance(default, int):
            merged[key] = int(raw[key])
        else:
            text = str(raw[key]).strip()
            if not text and key not in ("unet", "clip", "vae"):
                continue
            merged[key] = text
    cap = int(merged["max_references"])
    merged["max_references"] = (
        _FLUX2_MAX_REFERENCES if cap < 1 else min(_FLUX2_MAX_REFERENCES, cap))
    return merged


def _flux2_used_references(init_image: bytes | None,
                           reference_images: list[bytes] | None,
                           limit: int) -> list[bytes]:
    """Âncora primeiro, depois as refs. O teto vale para o grafo e para o hash."""
    sequence = ([init_image] if init_image is not None else []) + [
        raw for raw in (reference_images or []) if raw]
    return sequence[:limit]


def _flux2_canvas(width: int | None, height: int | None,
                  cfg: dict) -> tuple[int, int]:
    """Resolve None e 0 pelos defaults do ComfyUI (omissão → 1024).

    Só `flux2_klein` alinha cada lado para baixo ao múltiplo de 16, com piso
    16: 860x820 vira 848x816. Dimensão já válida é identidade. Qwen e o clipe
    não passam por este snap — o clipe nem chama este helper.
    """
    resolved_w = int(width or cfg.get("comfyui_width") or 1024)
    resolved_h = int(height or cfg.get("comfyui_height") or 1024)
    if _comfy_image_engine(cfg) != "flux2_klein":
        return resolved_w, resolved_h
    return (
        max(16, (int(resolved_w) // 16) * 16),
        max(16, (int(resolved_h) // 16) * 16),
    )


def _validate_flux2_canvas(width: int, height: int) -> None:
    if width % 16 or height % 16:
        raise ImageError(
            f"config_error: flux2 exige width e height múltiplos de 16 "
            f"(recebido {width}x{height})")


def _comfy_qwen_graph(cfg: dict, prompt: str, image_names: list[str],
                      *, width: int, height: int, edit: bool = False) -> dict:
    """FineView/Qwen 2.1 com referências no condicionamento nativo."""
    seed_value = cfg.get("seed")
    noise_seed = (random.randint(0, 2**31 - 1)
                  if seed_value is None or int(seed_value) < 0 else int(seed_value))
    graph = {
        "1": _unet_loader(cfg.get("comfyui_unet") or ""),
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": cfg.get("comfyui_clip") or "",
            "type": cfg.get("comfyui_clip_type") or "qwen_image",
            "device": cfg.get("comfyui_clip_device") or "default"}},
        "3": {"class_type": "VAELoader", "inputs": {
            "vae_name": cfg.get("comfyui_vae") or ""}},
        "4": {"class_type": "TextEncodeQwenImage21", "inputs": {
            "clip": ["2", 0], "prompt": prompt,
            "negative_prompt": cfg.get("negative_prompt") or "",
            "vae": ["3", 0], "resolution": max(width, height)}},
        "7": {"class_type": "ModelSamplingAuraFlow", "inputs": {
            "model": ["1", 0], "shift": float(cfg.get("comfyui_shift") or 1.31)}},
        "10": {"class_type": "ManualSigmas", "inputs": {
            "sigmas": ", ".join(str(value) for value in (
                cfg.get("comfyui_sigmas") or _COMFY_SIGMAS))}},
        "12": {"class_type": "KSamplerSelect", "inputs": {
            "sampler_name": cfg.get("comfyui_sampler") or "euler"}},
        "14": {"class_type": "SamplerCustom", "inputs": {
            "model": ["7", 0], "cfg": float(cfg.get("comfyui_cfg") or 1.0),
            "positive": ["4", 0], "negative": ["4", 1],
            "latent_image": ["4", 2] if edit else ["6", 0],
            "add_noise": True, "noise_seed": noise_seed,
            "sampler": ["12", 0], "sigmas": ["10", 0]}},
        "15": {"class_type": "VAEDecode", "inputs": {
            "samples": ["14", 0], "vae": ["3", 0]}},
        "16": {"class_type": "SaveImage", "inputs": {
            "images": ["15", 0], "filename_prefix": "aidungeon"}},
    }
    if not edit:
        graph["6"] = {"class_type": "EmptyLatentImage", "inputs": {
            "width": width, "height": height, "batch_size": 1}}
    for index, image_name in enumerate(image_names):
        node_id = str(20 + index)
        graph[node_id] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
        graph["4"]["inputs"].setdefault("images", {})[
            f"image_{index + 1}"] = [node_id, 0]
    return _with_loras(graph, cfg, model=["1", 0])


def _comfy_flux2_klein_graph(cfg: dict, prompt: str, image_names: list[str],
                             *, width: int, height: int) -> dict:
    """FLUX.2 Klein 4B distilled. O sampler sempre parte de latent vazio.

    Cada referência é LoadImage → ImageScaleToTotalPixels → VAEEncode →
    ReferenceLatent, em série, no positivo e no negativo. EmptyFlux2LatentImage
    e Flux2Scheduler recebem o mesmo canvas já normalizado.
    """
    width, height = _flux2_canvas(width, height, cfg)
    _validate_flux2_canvas(width, height)
    flux = flux2_settings(cfg)
    seed_value = cfg.get("seed")
    noise_seed = (random.randint(0, 2**31 - 1)
                  if seed_value is None or int(seed_value) < 0 else int(seed_value))
    positive: list = ["4", 0]
    negative: list = ["5", 0]
    # CFG 1.0 ignora o negativo de qualquer forma; zero-out é o caminho leve.
    # Acima de 1.0 o negativo é condicionamento real e precisa de texto:
    # sem isso a roupa que o positivo manda tirar volta pelo caminho negativo.
    negative_prompt = str(cfg.get("negative_prompt") or "").strip()
    if float(flux["cfg"]) > 1.0 and negative_prompt:
        negative_node = {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0], "text": negative_prompt}}
    else:
        negative_node = {"class_type": "ConditioningZeroOut", "inputs": {
            "conditioning": ["4", 0]}}
    graph: dict = {
        "1": _unet_loader(flux["unet"], flux["weight_dtype"]),
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": flux["clip"],
            "type": flux["clip_type"] or "flux2",
            "device": flux["clip_device"] or "default"}},
        "3": {"class_type": "VAELoader", "inputs": {
            "vae_name": flux["vae"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0], "text": prompt}},
        "5": negative_node,
        "6": {"class_type": "EmptyFlux2LatentImage", "inputs": {
            "width": width, "height": height, "batch_size": 1}},
        "7": {"class_type": "Flux2Scheduler", "inputs": {
            "steps": int(flux["steps"]), "width": width, "height": height}},
        "8": {"class_type": "KSamplerSelect", "inputs": {
            "sampler_name": flux["sampler"] or "euler"}},
        "9": {"class_type": "RandomNoise", "inputs": {
            "noise_seed": noise_seed}},
        "10": {"class_type": "CFGGuider", "inputs": {
            "model": ["1", 0], "positive": positive, "negative": negative,
            "cfg": float(flux["cfg"])}},
        "11": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["9", 0], "guider": ["10", 0], "sampler": ["8", 0],
            "sigmas": ["7", 0], "latent_image": ["6", 0]}},
        "12": {"class_type": "VAEDecode", "inputs": {
            "samples": ["11", 0], "vae": ["3", 0]}},
        "13": {"class_type": "SaveImage", "inputs": {
            "images": ["12", 0], "filename_prefix": "aidungeon"}},
    }
    for index, image_name in enumerate(image_names):
        base = 20 + index * 5
        load, scale, encode, ref_pos, ref_neg = (
            str(base + offset) for offset in range(5))
        graph[load] = {"class_type": "LoadImage", "inputs": {"image": image_name}}
        graph[scale] = {"class_type": "ImageScaleToTotalPixels", "inputs": {
            "image": [load, 0],
            "upscale_method": flux["upscale_method"] or "nearest-exact",
            "megapixels": float(flux["megapixels"]),
            "resolution_steps": int(flux["resolution_steps"])}}
        graph[encode] = {"class_type": "VAEEncode", "inputs": {
            "pixels": [scale, 0], "vae": ["3", 0]}}
        graph[ref_pos] = {"class_type": "ReferenceLatent", "inputs": {
            "conditioning": positive, "latent": [encode, 0]}}
        graph[ref_neg] = {"class_type": "ReferenceLatent", "inputs": {
            "conditioning": negative, "latent": [encode, 0]}}
        positive = [ref_pos, 0]
        negative = [ref_neg, 0]
    graph["10"]["inputs"]["positive"] = positive
    graph["10"]["inputs"]["negative"] = negative
    return _with_loras(graph, cfg, model=["1", 0])


_ZIMAGE_DEFAULTS = {
    "unet": "z-image-turbo-Q4_K_M.gguf",
    "clip": "qwen_3_4b_fp8_mixed.safetensors",
    "clip_type": "lumina2",
    "clip_device": "cpu",
    "vae": "ae.safetensors",
    "steps": 8,
    "cfg": 1.0,
    "shift": 3.0,
    "sampler": "res_multistep",
    "scheduler": "simple",
}


def zimage_settings(cfg: dict) -> dict:
    """Bloco `image.providers.comfyui.zimage`. Não lê o UNET do FineView."""
    raw = cfg.get("comfyui_zimage")
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(_ZIMAGE_DEFAULTS)
    for key, default in _ZIMAGE_DEFAULTS.items():
        if key not in raw or raw[key] is None:
            continue
        if isinstance(default, float):
            merged[key] = float(raw[key])
        elif isinstance(default, int):
            merged[key] = int(raw[key])
        else:
            text = str(raw[key]).strip()
            if not text and key not in ("unet", "clip", "vae"):
                continue
            merged[key] = text
    return merged


def _zimage_side(value: int) -> int:
    """Múltiplo de 16 para baixo, com piso 64."""
    return max(64, (int(value) // 16) * 16)


def _zimage_canvas(width: int, height: int) -> tuple[int, int]:
    return _zimage_side(width), _zimage_side(height)


def _comfy_zimage_graph(cfg: dict, prompt: str, *, width: int, height: int) -> dict:
    """Z-Image-Turbo Q4_K_M. O sampler segue o template INT8; o DiT é o GGUF.

    O CLIP fica na CPU. CFG <= 1 zera o negativo. Referência não entra:
    TextEncodeZImageOmni fica de fora.
    """
    width, height = _zimage_canvas(width, height)
    zimage = zimage_settings(cfg)
    seed_value = cfg.get("seed")
    noise_seed = (random.randint(0, 2**31 - 1)
                  if seed_value is None or int(seed_value) < 0 else int(seed_value))
    if float(zimage["cfg"]) <= 1:
        negative = {"class_type": "ConditioningZeroOut", "inputs": {
            "conditioning": ["4", 0]}}
    else:
        negative = {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0],
            "text": str(cfg.get("negative_prompt") or "")}}
    return _with_loras({
        "1": _unet_loader(zimage["unet"]),
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": zimage["clip"],
            "type": zimage["clip_type"] or "lumina2",
            "device": zimage["clip_device"] or "cpu"}},
        "3": {"class_type": "VAELoader", "inputs": {
            "vae_name": zimage["vae"]}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0], "text": prompt}},
        "5": negative,
        "6": {"class_type": "EmptySD3LatentImage", "inputs": {
            "width": width, "height": height, "batch_size": 1}},
        "7": {"class_type": "ModelSamplingAuraFlow", "inputs": {
            "model": ["1", 0], "shift": float(zimage["shift"])}},
        "8": {"class_type": "KSampler", "inputs": {
            "model": ["7", 0], "positive": ["4", 0], "negative": ["5", 0],
            "latent_image": ["6", 0], "seed": noise_seed,
            "steps": int(zimage["steps"]), "cfg": float(zimage["cfg"]),
            "sampler_name": zimage["sampler"] or "res_multistep",
            "scheduler": zimage["scheduler"] or "simple", "denoise": 1}},
        "9": {"class_type": "VAEDecode", "inputs": {
            "samples": ["8", 0], "vae": ["3", 0]}},
        "10": {"class_type": "SaveImage", "inputs": {
            "images": ["9", 0], "filename_prefix": "aidungeon"}},
    }, cfg, model=["1", 0])


def _comfy_upload(client: httpx.Client, base: str, content: bytes,
                  filename: str) -> str:
    """Sobe o PNG de referência para /upload/image; devolve o nome no input."""
    try:
        resp = client.post(
            f"{base}/upload/image",
            files={"image": (filename, content, "image/png")},
            data={"overwrite": "true", "type": "input"},
            headers={"Accept": "application/json"},
        )
    except httpx.TransportError as exc:
        raise ImageUnreachable(
            f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
    if resp.status_code in (401, 403):
        raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em upload/image")
    if resp.status_code != 200:
        raise ImageError(
            f"HTTP {resp.status_code} em upload/image (ComfyUI): {resp.text[:200]}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise ImageError("resposta de upload/image não é JSON") from exc
    if not isinstance(data, dict):
        raise ImageError("resposta de upload/image inválida (não é objeto JSON)")
    name = str(data.get("name") or filename)
    subfolder = str(data.get("subfolder") or "").strip("/")
    return f"{subfolder}/{name}" if subfolder else name


def _comfy_status_message(status: dict) -> str:
    for item in reversed(status.get("messages") or []):
        if isinstance(item, list) and len(item) > 1 and isinstance(item[1], dict):
            detail = item[1].get("exception_message") or item[1].get("message")
            if detail:
                return str(detail)[:200]
    return "erro sem detalhe"


def _comfy_view(client: httpx.Client, base: str, item: dict) -> bytes:
    params = {"filename": str(item["filename"]),
              "type": str(item.get("type") or "output")}
    if item.get("subfolder"):
        params["subfolder"] = str(item["subfolder"])
    try:
        resp = client.get(f"{base}/view", params=params)
    except httpx.TransportError as exc:
        raise ImageUnreachable(
            f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
    if resp.status_code in (401, 403):
        raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em view")
    if resp.status_code != 200:
        raise ImageError(f"HTTP {resp.status_code} em view (ComfyUI): {resp.text[:200]}")
    return resp.content


def _comfy_fetch_image(client: httpx.Client, base: str, outputs: dict) -> bytes:
    images: list[dict] = []
    for output in outputs.values():
        if not isinstance(output, dict):
            continue
        for item in output.get("images") or []:
            if isinstance(item, dict) and item.get("filename"):
                images.append(item)
    if not images:
        raise ImageError("histórico do ComfyUI sem imagens de saída")
    chosen = next((item for item in images if item.get("type") == "output"),
                  images[0])
    return _comfy_view(client, base, chosen)


def comfy_poll_interval_s(cfg: dict) -> float:
    """Espera entre leituras do history. Piso 0,2 s; omissão usa 0,25 s."""
    return max(0.2, float(cfg.get("comfyui_poll_interval_s") or 0.25))


def _emit_progress(progress: Callable[[], None] | None) -> None:
    if progress is not None:
        progress()


def _comfy_run(cfg: dict, client: httpx.Client, graph: dict, *,
               timeout: float | None = None,
               fetch=None,
               progress: Callable[[], None] | None = None) -> bytes:
    """Enfileira o grafo, espera a execução e devolve o arquivo de saída.

    `progress`, quando não é None, roda depois do /prompt aceito e depois de
    cada leitura de /history. Exceção do callback propaga e aborta a espera.
    """
    base = _comfy_base(cfg)
    submitted = _post_json(
        client, f"{base}/prompt",
        {"prompt": graph, "client_id": uuid.uuid4().hex},
        {"Accept": "application/json"}, "prompt (ComfyUI)")
    prompt_id = str(submitted.get("prompt_id") or "")
    if not prompt_id:
        raise ImageError("resposta de /prompt sem prompt_id")
    if submitted.get("node_errors"):
        raise ImageError("workflow recusado pelo ComfyUI: " + (
            _comfy_node_errors(submitted["node_errors"])
            or str(submitted["node_errors"])[:200]))
    _emit_progress(progress)

    if timeout is None:
        timeout = float(cfg.get("timeout_seconds", 300))
    else:
        timeout = float(timeout)
    interval = comfy_poll_interval_s(cfg)
    deadline = time.monotonic() + timeout
    reader = fetch or _comfy_fetch_image
    while True:
        try:
            resp = client.get(f"{base}/history/{prompt_id}")
        except httpx.TransportError as exc:
            raise ImageUnreachable(
                f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
        if resp.status_code in (401, 403):
            raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em history")
        if resp.status_code != 200:
            raise ImageError(
                f"HTTP {resp.status_code} em history (ComfyUI): {resp.text[:200]}")
        try:
            history = resp.json()
        except ValueError as exc:
            raise ImageError("resposta de history não é JSON") from exc
        _emit_progress(progress)
        entry = history.get(prompt_id) if isinstance(history, dict) else None
        if entry:
            status = entry.get("status") or {}
            if status.get("status_str") == "error":
                raise ImageError(
                    f"execução falhou no ComfyUI: {_comfy_status_message(status)}")
            outputs = entry.get("outputs") or {}
            if outputs:
                return reader(client, base, outputs)
        if time.monotonic() >= deadline:
            raise ImageError(f"timeout ({timeout:g}s) aguardando o ComfyUI")
        time.sleep(interval)


def _generate_comfyui(cfg: dict, client: httpx.Client, prompt: str,
                      width: int | None = None, height: int | None = None,
                      *, init_image: bytes | None = None,
                      reference_images: list[bytes] | None = None,
                      progress: Callable[[], None] | None = None,
                      ) -> tuple[bytes, int, int]:
    cfg = reference_capable_cfg(cfg, init_image, reference_images)
    width, height = _flux2_canvas(width, height, cfg)
    engine = _comfy_image_engine(cfg)
    if engine == "checkpoint":
        ck = checkpoint_settings(cfg)
        if not ck["checkpoint"]:
            raise ImageError("config_error: nenhum checkpoint escolhido")
        width, height = _checkpoint_canvas(width, height, ck["megapixels"])
        graph = _comfy_checkpoint_graph(cfg, prompt, width=width, height=height)
        content = _comfy_run(cfg, client, graph, progress=progress)
        return content, width, height
    if engine == "z_image_turbo":
        width, height = _zimage_canvas(width, height)
        zimage = zimage_settings(cfg)
        for label in ("unet", "clip", "vae"):
            if not str(zimage.get(label) or "").strip():
                raise ImageError(
                    f"config_error: image.providers.comfyui.zimage.{label} vazio")
        graph = _comfy_zimage_graph(cfg, prompt, width=width, height=height)
        content = _comfy_run(cfg, client, graph, progress=progress)
        return content, width, height
    if engine == "flux2_klein":
        _validate_flux2_canvas(width, height)
        flux = flux2_settings(cfg)
        for label in ("unet", "clip", "vae"):
            if not str(flux.get(label) or "").strip():
                raise ImageError(
                    f"config_error: image.providers.comfyui.flux2.{label} vazio")
        references = _flux2_used_references(
            init_image, reference_images, int(flux["max_references"]))
    else:
        references = (
            ([init_image] if init_image is not None else [])
            + list(reference_images or [])
        )[:_MAX_REFERENCES]
        if engine == "custom" and not references and _custom_reference_slots(cfg):
            # O fluxo lê foto e este pedido não tem: um cinza neutro fecha o grafo.
            references = [_neutral_png()]
    base = _comfy_base(cfg)
    names = [
        _comfy_upload(
            client, base, raw,
            f"aidungeon-{index}-{hashlib.sha256(raw).hexdigest()[:16]}.png",
        )
        for index, raw in enumerate(references)
    ]
    if engine == "flux2_klein":
        graph = _comfy_flux2_klein_graph(
            cfg, prompt, names, width=width, height=height)
    elif engine == "custom":
        graph = _comfy_custom_graph(cfg, prompt, names, width=width, height=height)
    else:
        graph = _comfy_qwen_graph(
            cfg, prompt, names, width=width, height=height,
            edit=init_image is not None)
    content = _comfy_run(cfg, client, graph, progress=progress)
    return content, width, height


_HEADCOUNT_RETRIES = 2


def _without_extra_people(cfg: dict, client: httpx.Client, prompt: str, width: int,
                          height: int, content: bytes, expected: int,
                          references: list[bytes],
                          progress: Callable[[], None] | None) -> bytes:
    """Pinta de novo, com outra semente, a cena que saiu com gente a mais ou
    com a mesma pessoa duas vezes.

    No Flux2 o negativo não vale (CFG 1) e "Exactly 3 people" às vezes vira
    quatro: um See de produção duplicou uma personagem ao lado do elenco. O
    detector conta os rostos do tamanho do elenco. Com quatro referências a
    contagem pode fechar com o elenco errado (um personagem repetido no lugar
    de outro: 1 em 6 fundos de teste); o reconhecedor compara os rostos com as
    referências. Em qualquer dos dois casos, até `_HEADCOUNT_RETRIES` novas
    sementes, e fica a pintura com menos erro (a primeira, no empate). Sem
    detector a primeira pintura vale.
    """
    from app import face_regions

    best, best_score = content, None
    doubled = False
    for attempt in range(_HEADCOUNT_RETRIES + 1):
        if attempt:
            retry_cfg = dict(cfg)
            if cfg.get("seed") is not None:
                retry_cfg["seed"] = (int(cfg["seed"]) + 7919 * attempt) % (2 ** 31)
            content, _w, _h = _generate_comfyui(
                retry_cfg, client, prompt, width, height,
                reference_images=references, progress=progress)
        found = face_regions.count_main_faces(content, expected)
        if found is None:
            return best
        extra = max(0, found - expected)
        repeated = bool(face_regions.repeated_person(content, references)) if expected > 1 else False
        doubled = doubled or repeated
        # Depois de um personagem repetido, a pintura seguinte só serve com o
        # elenco inteiro: três rostos distintos no lugar de quatro trocava um
        # erro por outro. Sem repetição, rosto a menos não conta (pode ser só
        # alguém de costas).
        missing = max(0, expected - found) if doubled else 0
        score = extra + missing + (1 if repeated else 0)
        if best_score is None or score < best_score:
            best, best_score = content, score
        if not score:
            return content
        log.info("imagem com %d pessoas (esperava %d)%s, tentativa %d", found, expected,
                 " e um personagem repetido" if repeated else "", attempt + 1)
    return best


def _bystander_edit_prompt(expected: int) -> str:
    who = "the one person" if expected == 1 else f"the {expected} people"
    # O lugar não é nomeado: com "stalls, streets, doorways and buildings" a
    # edição trocou uma floresta por uma rua de lojas. Fica só "o que já está lá".
    return (
        "Edit this photograph: remove every other person in the background and in the "
        "distance. Everything else behind them stays exactly as it is in this photograph: "
        "the same place, the same objects, trees, walls and ground, only without those "
        f"people. Keep {who} in the foreground completely unchanged: same faces, "
        "hair, clothes, pose and the objects they hold. Add nothing to anyone and add no "
        "new buildings or objects. Keep the same framing, lighting and colours. "
        "The first image is the photograph to "
        "edit; the other images are only references for the faces, hair colour and "
        "clothes of the people in the foreground, which must stay exactly like that.")


_BYSTANDER_PASSES = 3
_EDIT_MAX_SHIFT = 0.12


def _without_bystanders(cfg: dict, client: httpx.Client, width: int, height: int,
                        content: bytes, expected: int, references: list[bytes],
                        progress: Callable[[], None] | None) -> bytes:
    """Segunda passada que tira os figurantes do fundo.

    Numa feira o Flux pinta feirantes mesmo com o prompt dizendo que só o
    elenco está ali. Quando o detector acha mais rostos que o elenco, a
    própria imagem volta como referência com o pedido de remover quem está
    ao fundo (uns 6 s). O resultado só vale se o elenco continua inteiro e os
    rostos a mais diminuíram; senão fica a pintura original.
    """
    from app import face_regions

    before = face_regions.count_faces(content, expected)
    for attempt in range(_BYSTANDER_PASSES):
        if before is None or before[1] <= expected or before[0] < expected:
            return content
        edit_cfg = dict(cfg)
        if cfg.get("seed") is not None:      # semente fixa repetiria a mesma edição
            edit_cfg["seed"] = (int(cfg["seed"]) + 104729 * (attempt + 1)) % (2 ** 31)
        try:
            edited, _w, _h = _generate_comfyui(
                edit_cfg, client, _bystander_edit_prompt(expected), width, height,
                init_image=content, reference_images=references, progress=progress)
        except ImageError as exc:
            log.warning("limpeza dos figurantes falhou: %s", exc)
            return content
        after = face_regions.count_faces(edited, expected)
        # Edição que perde alguém do elenco ou não tira ninguém é descartada;
        # a próxima tentativa parte da melhor imagem até aqui.
        if after is None or after[0] != before[0] or after[1] >= before[1]:
            continue
        # A edição só pode tirar gente. Uma delas trocou a floresta por uma
        # rua de lojas: imagem que mudou mais que `_EDIT_MAX_SHIFT` é descartada.
        shift = face_regions.scene_shift(content, edited)
        if shift is not None and shift > _EDIT_MAX_SHIFT:
            log.info("limpeza dos figurantes mudou o lugar (%.0f%%); descartada", shift * 100)
            continue
        log.info("figurantes removidos do fundo: %d -> %d rostos", before[1], after[1])
        content, before = edited, after
    return content


def request_key(cfg: dict, prompt: str, *, width: int | None = None,
                height: int | None = None, init_image: bytes | None = None,
                denoising_strength: float | None = None,
                negative_extra: str = "",
                variation: str | int | None = None,
                reference_images: list[bytes] | None = None) -> str:
    """Hash estável do pedido final. Não inclui api_key e nunca vai para prompt.

    Seed e variation só entram quando configurados; assim chaves antigas e o
    comportamento de cache da instalação padrão continuam válidos. `engine`
    omisso ou `qwen` não entra no hash. `flux2_klein` entra, e as referências
    desse engine param no teto de 4, âncora inclusa.
    """
    provider = cfg.get("provider") or "sdwebui"
    negative = _merged_negative({
        **cfg,
        "negative_prompt": ", ".join(
            part for part in ((cfg.get("negative_prompt") or ""), negative_extra) if part
        ),
    })
    if provider == "sdwebui":
        model = cfg.get("sd_model_checkpoint") or ""
        size = [int(width or cfg.get("sdwebui_width") or 0),
                int(height or cfg.get("sdwebui_height") or 0)]
        extra = {
            "steps": cfg.get("sdwebui_steps"),
            "sampler": cfg.get("sampler_name", "DPM++ 2M"),
            "scheduler": cfg.get("scheduler", "Karras"),
            "cfg_scale": float(cfg.get("cfg_scale", 5)),
            "denoise": (
                round(float(denoising_strength if denoising_strength is not None
                            else cfg.get("denoising_strength", 0.35)), 4)
                if init_image is not None or denoising_strength is not None else None
            ),
        }
        if cfg.get("seed") is not None:
            extra["seed"] = int(cfg["seed"])
    elif provider == "comfyui":
        cfg = reference_capable_cfg(cfg, init_image, reference_images)
        image_engine = _comfy_image_engine(cfg)
        if image_engine == "checkpoint":
            ck = checkpoint_settings(cfg)
            model = ck["checkpoint"]
            size = list(_checkpoint_canvas(
                *_flux2_canvas(width, height, cfg), ck["megapixels"]))
            extra = {"engine": "checkpoint", **ck}
        elif image_engine == "custom":
            graph = (cfg.get("comfyui_custom") or {}).get("graph") or {}
            model = "custom:" + hashlib.sha256(
                json.dumps(graph, sort_keys=True).encode("utf-8")).hexdigest()[:16]
            size = list(_flux2_canvas(width, height, cfg))
            extra = {"engine": "custom"}
        elif image_engine == "z_image_turbo":
            zimage = zimage_settings(cfg)
            model = zimage["unet"]
            size = list(_zimage_canvas(*_flux2_canvas(width, height, cfg)))
            extra = {
                "engine": "z_image_turbo",
                "steps": int(zimage["steps"]),
                "cfg": float(zimage["cfg"]),
                "shift": float(zimage["shift"]),
                "sampler": zimage["sampler"],
                "scheduler": zimage["scheduler"],
                "unet": zimage["unet"],
                "clip": zimage["clip"],
                "clip_type": zimage["clip_type"],
                "clip_device": zimage["clip_device"],
                "vae": zimage["vae"],
            }
        else:
            model = cfg.get("comfyui_unet") or ""
            size = list(_flux2_canvas(width, height, cfg))
            extra = {
                "steps": cfg.get("comfyui_steps"),
                "sampler": cfg.get("comfyui_sampler") or "euler",
                "cfg": float(cfg.get("comfyui_cfg") or 1.0),
                "clip": cfg.get("comfyui_clip") or "",
                "clip_type": cfg.get("comfyui_clip_type") or "qwen_image",
                "clip_device": cfg.get("comfyui_clip_device") or "default",
                "vae": cfg.get("comfyui_vae") or "",
                "shift": float(cfg.get("comfyui_shift") or 1.31),
                "sigmas": list(cfg.get("comfyui_sigmas") or _COMFY_SIGMAS),
            }
            if image_engine == "flux2_klein":
                flux = flux2_settings(cfg)
                extra["engine"] = "flux2_klein"
                extra["flux2"] = {
                    "unet": flux["unet"],
                    "clip": flux["clip"],
                    "clip_type": flux["clip_type"],
                    "clip_device": flux["clip_device"],
                    "vae": flux["vae"],
                    "weight_dtype": flux["weight_dtype"],
                    "steps": int(flux["steps"]),
                    "cfg": float(flux["cfg"]),
                    "sampler": flux["sampler"],
                    "megapixels": float(flux["megapixels"]),
                    "upscale_method": flux["upscale_method"],
                    "resolution_steps": int(flux["resolution_steps"]),
                }
        if cfg.get("seed") is not None:
            extra["seed"] = int(cfg["seed"])
        if _loras(cfg):
            # Só entra quando há LoRA: as chaves já gravadas continuam valendo.
            extra["loras"] = _loras(cfg)
    else:
        model = cfg.get("openai_model") or ""
        size = cfg.get("openai_size") or ""
        extra = {}
    payload = {
        "v": 1,
        "provider": provider,
        "model": model,
        "prompt": prompt,
        "negative": negative,
        "size": size,
        "extra": extra,
        "init": hashlib.sha256(init_image).hexdigest() if init_image is not None else "",
    }
    image_engine = (
        _comfy_image_engine(cfg) if provider == "comfyui" else "")
    if image_engine in ("z_image_turbo", "checkpoint"):
        payload["init"] = ""
    elif image_engine == "flux2_klein":
        used = _flux2_used_references(
            init_image, reference_images,
            int(flux2_settings(cfg)["max_references"]))
        payload["init"] = hashlib.sha256(used[0]).hexdigest() if used else ""
        if len(used) > 1:
            payload["refs"] = [hashlib.sha256(raw).hexdigest() for raw in used[1:]]
    else:
        refs = [raw for raw in (reference_images or []) if raw][:_MAX_REFERENCES]
        if refs:
            payload["refs"] = [hashlib.sha256(raw).hexdigest() for raw in refs]
            if len(refs) > 1 and provider == "sdwebui":
                # Não reutilizar cenas dos algoritmos paralelo ou de meia região.
                payload["reference_pipeline"] = "instantid-detected-faces-v1"
    variation_value = cfg.get("variation", 0) if variation is None else variation
    if variation_value not in (None, "", 0, "0"):
        payload["variation"] = str(variation_value)
    payload["prompt_locale"] = "en"
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


# --------------------------------------------------------- i2v (wan / ltxv)
# Wan: template oficial video_wan2_2_5B_ti2v. GGUF troca só o loader
# (UnetLoaderGGUF). O UNET de imagem não entra no grafo.
# LTXV 0.9.x: grafo nativo Comfy (CheckpointLoaderSimple + CLIPLoader ltxv
# + LTXVImgToVideo + SamplerCustom). Frames 8n+1.
_WAN_NEGATIVE = (
    "色调艳丽，过曝，静态，细节模糊不清，字幕，风格，作品，画作，画面，静止，整体发灰，"
    "最差质量，低质量，JPEG压缩残留，丑陋的，残缺的，多余的手指，画得不好的手部，"
    "画得不好的脸部，畸形的，毁容的，形态畸形的肢体，手指融合，静止不动的画面，"
    "杂乱的背景，三条腿，背景人很多，倒着走"
)
# Negativo do exemplo oficial LTXV 0.9 (ComfyUI_examples/ltxv). CFG 1 no
# distilled quase não usa, mas o CLIPTextEncode negativo continua no grafo.
_LTXV_NEGATIVE = (
    "low quality, worst quality, deformed, distorted, disfigured, "
    "motion smear, motion artifacts, fused fingers, bad anatomy, "
    "weird hand, ugly"
)
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_CLIP_CACHE_SKIP = ("timeout_seconds", "note", "auto_scene", "auto_portraits", "auto_turnaround")
_VIDEO_DEFAULTS = {
    # LTXV 2B 0.9.6 distilled é o default (768x448, 8 passos, CFG 1).
    # `engine=wan` é opt-in: unet/vae/shift continuam no bloco.
    "engine": "ltxv",
    "checkpoint": "ltxv-2b-0.9.6-distilled-04-25.safetensors",
    "unet": "Wan2.2-TI2V-5B-Q8_0.gguf",
    "clip": "t5xxl_fp8_e4m3fn_scaled.safetensors",
    "vae": "wan2.2_vae.safetensors",
    "clip_projection": "",
    "frames": 121,
    "fps": 24.0,
    "steps": 8,
    "cfg": 1.0,
    "shift": 8.0,
    "timeout_seconds": 1800.0,
    "width": 768,
    "height": 448,
    "vertical_width": 448,
    "vertical_height": 768,
    # Só agendam o follow-up. Fora do grafo e da chave de cache.
    "auto_scene": False,
    "auto_portraits": False,
    "auto_turnaround": False,
}


def video_settings(cfg: dict) -> dict:
    """Bloco `image.providers.comfyui.video`. Não lê o UNET de imagem.

    `engine` falta ou vem vazio → `ltxv`. `engine=wan` é opt-in e não apaga
    `unet`/`vae`. `auto_scene` e `auto_portraits` só ligam o clipe depois
    do PNG. `auto_turnaround` agenda mestre+ficha+split+360 depois do retrato.
    Defaults false. Não entram no grafo nem na chave de cache.
    """
    raw = cfg.get("comfyui_video")
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(_VIDEO_DEFAULTS)
    for key, default in _VIDEO_DEFAULTS.items():
        if key not in raw or raw[key] is None:
            continue
        if isinstance(default, bool):
            merged[key] = bool(raw[key])
        elif isinstance(default, float):
            merged[key] = float(raw[key])
        elif isinstance(default, int):
            merged[key] = int(raw[key])
        else:
            text = str(raw[key])
            if key == "engine":
                text = text.strip().lower() or "ltxv"
            elif key == "checkpoint":
                text = text.strip()
            merged[key] = text
    if merged["engine"] == "custom":
        merged["graph"] = raw.get("graph")
    return merged


# Giro 360° do turnaround. O LTXV 2B só virava até o perfil e derretia pés e
# pernas; o Wan 2.2 TI2V 5B (já instalado para `engine=wan`) dá a volta inteira
# com tênis e pernas legíveis em 448x768. 12 passos ou 81 frames saíram com
# manchas e texto, por isso 121 frames, 20 passos e CFG 5. O bloco opcional
# `video.turnaround` sobrescreve qualquer chave; `engine: "none"` desliga.
_TURNAROUND_VIDEO_DEFAULTS = {
    "engine": "wan",
    # Mesmo quadro no começo e no fim: o giro tem de voltar à frente.
    "loop": True,
    "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "frames": 121,
    "fps": 24.0,
    "steps": 20,
    "cfg": 5.0,
    "shift": 8.0,
    "width": 768,
    "height": 448,
    "vertical_width": 448,
    "vertical_height": 768,
}


def turnaround_video_settings(cfg: dict) -> dict:
    """Overrides do clipe 360° sobre `video_settings`; `engine` "none" desliga."""
    raw = cfg.get("comfyui_video")
    custom = raw.get("turnaround") if isinstance(raw, dict) else None
    overrides = dict(_TURNAROUND_VIDEO_DEFAULTS)
    if isinstance(custom, dict):
        for key, value in custom.items():
            if value is None:
                continue
            default = overrides.get(key, _VIDEO_DEFAULTS.get(key))
            if isinstance(default, bool):
                overrides[key] = bool(value)
            elif isinstance(default, float):
                overrides[key] = float(value)
            elif isinstance(default, int):
                overrides[key] = int(value)
            else:
                overrides[key] = str(value).strip()
    overrides["engine"] = str(overrides.get("engine") or "none").strip().lower() or "none"
    return overrides


def _video_engine(video: dict) -> str:
    """`ltxv` é o default. `wan`, `h3` e o fluxo `custom` são opt-in."""
    engine = str(video.get("engine") or "ltxv").strip().lower() or "ltxv"
    if engine not in ("ltxv", "wan", "h3", "custom"):
        raise ImageError(f"config_error: video.engine desconhecido: {engine!r}")
    return engine


def _h3_gguf_rejected(message: str) -> bool:
    """Comfy recusou o GGUF ou o node nativo não aceita esse DiT."""
    text = str(message or "").lower()
    if "unexpected architecture type" in text:
        return True
    return "minimaxh3imagetovideo" in text and "cannot" in text


_H3_GGUF_ERROR = (
    "config_error: o h3 gguf foi recusado; é preciso o ComfyUI-H3-Multishot v2.7.2"
)


def _png_size(content: bytes) -> tuple[int, int]:
    if len(content) < 24 or not content.startswith(_PNG_MAGIC) or content[12:16] != b"IHDR":
        raise ImageError("A imagem de origem precisa ser PNG.")
    width = int.from_bytes(content[16:20], "big")
    height = int.from_bytes(content[20:24], "big")
    if width <= 0 or height <= 0:
        raise ImageError("A imagem de origem precisa ser PNG.")
    return width, height


def _clip_frame(video: dict, source: bytes) -> tuple[int, int]:
    width, height = _png_size(source)
    if width >= height:
        return int(video["width"]), int(video["height"])
    return int(video["vertical_width"]), int(video["vertical_height"])


def _is_local_url(url: str) -> bool:
    try:
        host = (httpx.URL(url).host or "").lower().strip("[]")
    except Exception:
        return False
    return host in {"127.0.0.1", "localhost", "::1"}


def _is_mp4(content: bytes) -> bool:
    if len(content) < 12:
        return False
    if content.startswith((_PNG_MAGIC, b"GIF8", b"\xff\xd8\xff", b"RIFF")):
        return False
    return b"ftyp" in content[:32]


def _comfy_free(client: httpx.Client, base: str) -> None:
    """POST /free descarrega modelos do Comfy e devolve a VRAM."""
    try:
        resp = client.post(
            f"{base}/free",
            json={"unload_models": True, "free_memory": True},
            headers={"Accept": "application/json"},
        )
    except httpx.TransportError as exc:
        raise ImageUnreachable(
            f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
    if resp.status_code in (401, 403):
        raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em free")
    if resp.status_code != 200:
        raise ImageError(
            f"HTTP {resp.status_code} em free (ComfyUI): {resp.text[:200]}")


def _free_comfy(base: str, transport: httpx.BaseTransport | None) -> None:
    with _make_client(transport, 10) as client:
        _comfy_free(client, base)


def _free_comfy_quiet(base: str, transport: httpx.BaseTransport | None) -> None:
    try:
        _free_comfy(base, transport)
    except ImageError as exc:
        log.warning("comfy free: %s", exc.message)
    except Exception as exc:
        log.warning("comfy free: %s", type(exc).__name__)


def _unload_local_forge(cfg: dict, transport: httpx.BaseTransport | None) -> None:
    """Forge local solta o SDXL antes do clipe. Conexão recusada: Forge parado.
    HTTP de erro aborta antes do /prompt. Provider que não é sdwebui, ou URL
    que não é localhost, não é chamado."""
    if (cfg.get("provider") or "sdwebui") != "sdwebui":
        return
    base_url = str(cfg.get("sdwebui_base_url") or "")
    if not base_url or not _is_local_url(base_url):
        return
    url = f"{base_url.rstrip('/')}/sdapi/v1/unload-checkpoint"
    with _make_client(transport, 10) as client:
        try:
            resp = client.post(url, json={}, headers={"Accept": "application/json"})
        except httpx.ConnectError:
            return
        except httpx.TransportError as exc:
            if "refused" in str(exc).lower():
                return
            raise ImageUnreachable(
                f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
        if resp.status_code in (401, 403):
            raise ImageAuthError(
                f"auth_error: HTTP {resp.status_code} em unload-checkpoint")
        if resp.status_code != 200:
            raise ImageError(
                f"HTTP {resp.status_code} em unload-checkpoint: {resp.text[:200]}")


def _wan_ti2v_graph(video: dict, prompt: str, image_name: str, *,
                    width: int, height: int, seed: int) -> dict:
    """API prompt do Wan2.2 TI2V 5B. O loader segue a extensão do arquivo.

    `video.loop` fixa o mesmo quadro no começo e no fim: o último latente
    recebe a imagem codificada e a máscara de ruído zera o primeiro e o
    último latente (o modelo trata os dois como contexto limpo). Só com
    nodes do core: ReplaceVideoLatentFrames e uma máscara feita de imagens
    pretas e brancas em lote.
    """
    unet_name = str(video.get("unet") or "")
    if unet_name.lower().endswith(".gguf"):
        loader = "UnetLoaderGGUF"
        unet_inputs: dict[str, Any] = {"unet_name": unet_name}
    else:
        loader = "UNETLoader"
        unet_inputs = {"unet_name": unet_name, "weight_dtype": "default"}
    return {
        "1": {"class_type": loader, "inputs": unet_inputs},
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": str(video.get("clip") or ""),
            "type": "wan",
            "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {
            "vae_name": str(video.get("vae") or "")}},
        "4": {"class_type": "ModelSamplingSD3", "inputs": {
            "model": ["1", 0], "shift": float(video["shift"])}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0], "text": prompt}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0], "text": _WAN_NEGATIVE}},
        "7": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "8": {"class_type": "Wan22ImageToVideoLatent", "inputs": {
            "vae": ["3", 0], "start_image": ["7", 0],
            "width": int(width), "height": int(height),
            "length": int(video["frames"]), "batch_size": 1}},
        **(_wan_loop_nodes(video, width, height) if video.get("loop") else {}),
        "9": {"class_type": "KSampler", "inputs": {
            "model": ["4", 0], "positive": ["5", 0], "negative": ["6", 0],
            "latent_image": ["8", 0], "seed": int(seed),
            "steps": int(video["steps"]), "cfg": float(video["cfg"]),
            "sampler_name": "uni_pc", "scheduler": "simple", "denoise": 1.0}},
        "10": {"class_type": "VAEDecode", "inputs": {
            "samples": ["9", 0], "vae": ["3", 0]}},
        "11": {"class_type": "CreateVideo", "inputs": {
            "images": ["10", 0], "fps": float(video["fps"])}},
        "12": {"class_type": "SaveVideo", "inputs": {
            "video": ["11", 0], "filename_prefix": "video/aidungeon",
            "format": "mp4", "codec": "auto"}},
    }


def _wan_loop_nodes(video: dict, width: int, height: int) -> dict:
    """Nodes que trocam o latente "8" por um com o último quadro fixo.

    O KSampler lê `["8", 0]`; aqui "8" vira o SetLatentNoiseMask e o latente
    original passa a "30".
    """
    latents = (int(video["frames"]) - 1) // 4 + 1
    if latents < 3:
        raise ImageError("config_error: video.loop precisa de ao menos 9 frames")
    return {
        "30": {"class_type": "Wan22ImageToVideoLatent", "inputs": {
            "vae": ["3", 0], "start_image": ["7", 0],
            "width": int(width), "height": int(height),
            "length": int(video["frames"]), "batch_size": 1}},
        "31": {"class_type": "Wan22ImageToVideoLatent", "inputs": {
            "vae": ["3", 0], "start_image": ["7", 0],
            "width": int(width), "height": int(height), "length": 1, "batch_size": 1}},
        "32": {"class_type": "ReplaceVideoLatentFrames", "inputs": {
            "destination": ["30", 0], "source": ["31", 0], "index": -1}},
        "33": {"class_type": "EmptyImage", "inputs": {
            "width": 64, "height": 64, "batch_size": 1, "color": 0}},
        "34": {"class_type": "EmptyImage", "inputs": {
            "width": 64, "height": 64, "batch_size": latents - 2, "color": 0xFFFFFF}},
        "35": {"class_type": "ImageBatch", "inputs": {"image1": ["33", 0], "image2": ["34", 0]}},
        "36": {"class_type": "ImageBatch", "inputs": {"image1": ["35", 0], "image2": ["33", 0]}},
        "37": {"class_type": "ImageToMask", "inputs": {"image": ["36", 0], "channel": "red"}},
        "8": {"class_type": "SetLatentNoiseMask", "inputs": {
            "samples": ["32", 0], "mask": ["37", 0]}},
    }


_H3_UNET = "minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf"
_H3_CLIP = "qwen3vl_4b_int8_convrot.safetensors"
_H3_PROJECTION = "mmh3-4b-ClipProj-v3.1-mlp.safetensors"
_H3_VAE = "minimax_h3_video_vae_int8_convrot.safetensors"


def _h3_i2v_graph(video: dict, prompt: str, image_name: str, *,
                  width: int, height: int, seed: int) -> dict:
    """Cadeia i2v oficial do H3 com o DiT trocado pelo GGUF Q4_0.

    O CLIP fica na CPU. Não há VAE de áudio, LoRA, ref2va nem ControlNet.
    BasicGuider do Comfy atual não tem soquete de CFG; CFG 1 é o default e
    usa esse node. CFG acima de 1 passa pelo CFGGuider, que aplica o valor.
    """
    length = image_budget.h3_length(int(video["frames"]))
    cfg = float(video["cfg"])
    unet_name = str(video.get("unet") or _H3_UNET)
    clip_name = str(video.get("clip") or _H3_CLIP)
    projection = str(video.get("clip_projection") or "")
    vae_name = str(video.get("vae") or _H3_VAE)
    if projection:
        clip_node = {"class_type": "CCTechClipProjLoader", "inputs": {
            "clip_name": clip_name, "type": "auto", "projection": projection}}
    elif clip_name.lower().endswith(".gguf"):
        clip_node = {"class_type": "CLIPLoaderGGUF", "inputs": {
            "clip_name": clip_name, "type": "minimax"}}
    else:
        clip_node = {"class_type": "CLIPLoader", "inputs": {
            "clip_name": clip_name, "type": "minimax", "device": "cpu"}}
    if cfg > 1:
        guider = {"class_type": "CFGGuider", "inputs": {
            "model": ["1", 0], "positive": ["5", 0], "negative": ["5", 0],
            "cfg": cfg}}
    else:
        guider = {"class_type": "BasicGuider", "inputs": {
            "model": ["1", 0], "conditioning": ["5", 0]}}
    return {
        "1": {"class_type": "UnetLoaderGGUFAdvanced", "inputs": {
            "unet_name": unet_name, "dequant_dtype": "default",
            "patch_dtype": "default", "patch_on_device": False}},
        "2": clip_node,
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_name}},
        "4": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "5": {"class_type": "MiniMaxH3ImageToVideo", "inputs": {
            "clip": ["2", 0], "vae": ["3", 0], "prompt": prompt,
            "width": int(width), "height": int(height), "length": length,
            "first_frame": ["4", 0]}},
        "6": {"class_type": "KSamplerSelect", "inputs": {
            "sampler_name": "res_multistep"}},
        "7": {"class_type": "BasicScheduler", "inputs": {
            "model": ["1", 0], "scheduler": "simple",
            "steps": int(video["steps"]), "denoise": 1}},
        "8": {"class_type": "RandomNoise", "inputs": {"noise_seed": int(seed)}},
        "9": guider,
        "10": {"class_type": "SamplerCustomAdvanced", "inputs": {
            "noise": ["8", 0], "guider": ["9", 0], "sampler": ["6", 0],
            "sigmas": ["7", 0], "latent_image": ["5", 1]}},
        "11": {"class_type": "VAEDecode", "inputs": {
            "samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "CreateVideo", "inputs": {
            "images": ["11", 0], "fps": float(video["fps"])}},
        "13": {"class_type": "SaveVideo", "inputs": {
            "video": ["12", 0], "filename_prefix": "video/aidungeon",
            "format": "mp4", "codec": "h264"}},
    }


def _ltxv_i2v_graph(video: dict, prompt: str, image_name: str, *,
                    width: int, height: int, seed: int) -> dict:
    """API prompt nativo do LTXV 0.9.x. Checkpoint traz MODEL+VAE; o CLIP
    é o loader `ltxv`. O UNET/VAE do Wan não entra no grafo."""
    return {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {
            "ckpt_name": str(video.get("checkpoint") or "")}},
        "2": {"class_type": "CLIPLoader", "inputs": {
            "clip_name": str(video.get("clip") or ""),
            "type": "ltxv",
            "device": "default"}},
        "3": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0], "text": prompt}},
        "4": {"class_type": "CLIPTextEncode", "inputs": {
            "clip": ["2", 0], "text": _LTXV_NEGATIVE}},
        "5": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "6": {"class_type": "LTXVPreprocess", "inputs": {
            "image": ["5", 0], "img_compression": 40}},
        "7": {"class_type": "LTXVImgToVideo", "inputs": {
            "positive": ["3", 0], "negative": ["4", 0],
            "vae": ["1", 2], "image": ["6", 0],
            "width": int(width), "height": int(height),
            "length": int(video["frames"]), "batch_size": 1,
            "strength": 1.0}},
        "8": {"class_type": "LTXVConditioning", "inputs": {
            "positive": ["7", 0], "negative": ["7", 1],
            "frame_rate": float(video["fps"])}},
        "9": {"class_type": "LTXVScheduler", "inputs": {
            "steps": int(video["steps"]),
            "max_shift": 2.05, "base_shift": 0.95,
            "stretch": True, "terminal": 0.1,
            "latent": ["7", 2]}},
        "10": {"class_type": "KSamplerSelect", "inputs": {
            "sampler_name": "euler"}},
        "11": {"class_type": "SamplerCustom", "inputs": {
            "model": ["1", 0], "add_noise": True, "noise_seed": int(seed),
            "cfg": float(video["cfg"]),
            "positive": ["8", 0], "negative": ["8", 1],
            "sampler": ["10", 0], "sigmas": ["9", 0],
            "latent_image": ["7", 2]}},
        "12": {"class_type": "VAEDecode", "inputs": {
            "samples": ["11", 0], "vae": ["1", 2]}},
        "13": {"class_type": "CreateVideo", "inputs": {
            "images": ["12", 0], "fps": float(video["fps"])}},
        "14": {"class_type": "SaveVideo", "inputs": {
            "video": ["13", 0], "filename_prefix": "video/aidungeon",
            "format": "mp4", "codec": "h264"}},
    }


def _history_motion(outputs: dict) -> dict:
    """SaveVideo publica em `images`; versões antigas usam `videos`/`gifs`."""
    videos: list[dict] = []
    gifs: list[dict] = []
    native: list[dict] = []
    for output in outputs.values():
        if not isinstance(output, dict):
            continue
        for item in output.get("videos") or []:
            if isinstance(item, dict) and item.get("filename"):
                videos.append(item)
        for item in output.get("gifs") or []:
            if isinstance(item, dict) and item.get("filename"):
                gifs.append(item)
        for item in output.get("images") or []:
            if (isinstance(item, dict)
                    and str(item.get("filename") or "").lower().endswith(".mp4")):
                native.append(item)
    pool = videos or gifs or native
    if not pool:
        raise ImageError("histórico do ComfyUI sem vídeo (videos/gifs/images MP4)")
    return next((item for item in pool if item.get("type") == "output"), pool[0])


def _comfy_fetch_video(client: httpx.Client, base: str, outputs: dict) -> bytes:
    return _comfy_view(client, base, _history_motion(outputs))


def _save_mp4(cfg: dict, adventure_id: str, image_id: str, content: bytes) -> str:
    """Grava um MP4 real. PNG, GIF ou arquivo pela metade não ficam no disco."""
    directory = db.REPO_ROOT / cfg["storage_dir"] / adventure_id
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{image_id}.mp4"
    partial = path.with_name(path.name + ".partial")
    try:
        partial.write_bytes(content)
        if not _is_mp4(content):
            raise ImageError("saída do ComfyUI não é um MP4")
        partial.replace(path)
    except Exception:
        partial.unlink(missing_ok=True)
        path.unlink(missing_ok=True)
        raise
    try:
        return path.relative_to(db.REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def clip_request_key(cfg: dict, prompt: str, source: bytes) -> str:
    """Engine, checkpoint e os parâmetros visuais entram na chave.

    Timeout, nota e flags de agendamento ficam de fora. Engine omitido é
    `ltxv`. `engine=wan` e outro checkpoint não compartilham essa chave.
    """
    video = video_settings(cfg)
    payload = {
        "v": 2,
        "kind": "scene_clip",
        "video": {
            key: value for key, value in video.items()
            if key not in _CLIP_CACHE_SKIP
        },
        "prompt": " ".join(str(prompt or "").split()),
        "source": hashlib.sha256(source).hexdigest() if source else "",
    }
    payload["prompt_locale"] = "en"
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _clip_seed(cfg: dict) -> int:
    seed_value = cfg.get("seed")
    if seed_value is None or int(seed_value) < 0:
        return random.randint(0, 2**31 - 1)
    return int(seed_value)


def generate_clip(cfg: dict, prompt: str, *, adventure_id: str, image_id: str,
                  source_png: bytes,
                  transport: httpx.BaseTransport | None = None,
                  progress: Callable[[], None] | None = None,
                  video_overrides: dict | None = None,
                  seed: int | None = None) -> dict:
    """Image-to-video no ComfyUI. Exige o PNG de origem, grava `.mp4` e
    devolve file_path, width, height, provider, media_type e duration_ms.

    Sem `engine`, ou com `ltxv`, monta o grafo nativo e exige checkpoint.
    `engine=wan`/`h3` usam seus grafos nativos; `custom` usa `video.graph`.
    Não muda `cfg`.

    Provider de imagem `sdwebui`: /free, unload do Forge local, upload,
    /prompt, /history, /view, /free — o SDXL precisa da VRAM. Provider
    `comfyui`: sem /free. O Comfy troca o modelo e o clipe seguinte reusa
    o que ficou carregado.

    `video_overrides` troca chaves do bloco só neste pedido (o giro 360° usa
    o Wan). `seed` fixa a semente mesmo com `cfg.seed` negativo.
    """
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        raise ImageError("O clipe precisa de um prompt.")
    if not source_png:
        raise ImageError("O clipe precisa de uma imagem de origem.")
    if not source_png.startswith(_PNG_MAGIC):
        raise ImageError("A imagem de origem precisa ser PNG.")
    video = {**video_settings(cfg), **(video_overrides or {})}
    frames = int(video["frames"])
    fps = float(video["fps"])
    if frames <= 0 or fps <= 0:
        raise ImageError("config_error: video frames/fps inválidos")
    engine = _video_engine(video)
    if engine == "wan":
        if not str(video.get("unet") or "").strip():
            raise ImageError("config_error: image.providers.comfyui.video.unet vazio")
    elif engine == "ltxv":
        if not str(video.get("checkpoint") or "").strip():
            raise ImageError(
                "config_error: image.providers.comfyui.video.checkpoint vazio")
        if not str(video.get("clip") or "").strip():
            raise ImageError("config_error: image.providers.comfyui.video.clip vazio")
        if frames < 9 or (frames - 1) % 8 != 0:
            raise ImageError(
                "config_error: video.frames do LTXV deve ser 8n+1 (mínimo 9)")
    elif engine in ("h3", "custom"):
        pass
    else:
        raise ImageError(f"config_error: video.engine desconhecido: {engine!r}")
    base = _comfy_base(cfg)
    frame_w, frame_h = _clip_frame(video, source_png)
    timeout = float(video["timeout_seconds"])
    client_timeout = timeout if timeout >= 1 else 30.0
    # Só o Forge (sdwebui) divide a placa com o Comfy. Imagem no próprio
    # ComfyUI troca de modelo sem unload forçado entre clipes.
    release_for_forge = (cfg.get("provider") or "sdwebui") != "comfyui"
    try:
        if release_for_forge:
            _free_comfy(base, transport)
        _unload_local_forge(cfg, transport)
        with _make_client(transport, client_timeout) as client:
            name = _comfy_upload(
                client, base, source_png,
                f"aidungeon-clip-{hashlib.sha256(source_png).hexdigest()[:16]}.png",
            )
            seed = _clip_seed(cfg) if seed is None else int(seed)
            if engine == "custom":
                graph = _comfy_custom_graph(
                    {**cfg, "seed": seed}, prompt, [name], width=frame_w, height=frame_h, video=video)
            elif engine == "ltxv":
                graph = _ltxv_i2v_graph(
                    video, prompt, name, width=frame_w, height=frame_h, seed=seed)
            elif engine == "h3":
                graph = _h3_i2v_graph(
                    video, prompt, name, width=frame_w, height=frame_h, seed=seed)
            else:
                graph = _wan_ti2v_graph(
                    video, prompt, name, width=frame_w, height=frame_h, seed=seed)
            try:
                content = _comfy_run(
                    cfg, client, graph, timeout=timeout, fetch=_comfy_fetch_video,
                    progress=progress)
            except ImageError as exc:
                if engine == "h3" and _h3_gguf_rejected(exc.message):
                    raise ImageError(_H3_GGUF_ERROR) from exc
                raise
        file_path = _save_mp4(cfg, adventure_id, image_id, content)
    finally:
        if release_for_forge:
            _free_comfy_quiet(base, transport)
    return {
        "file_path": file_path,
        "width": frame_w,
        "height": frame_h,
        "provider": "comfyui",
        "media_type": "video/mp4",
        "duration_ms": int(round(
            (image_budget.h3_length(frames) if engine == "h3" else frames)
            * 1000 / fps)),
    }


def interrupt_comfy(cfg: dict, transport: httpx.BaseTransport | None = None) -> None:
    """Cancela o prompt de vídeo e solta a VRAM (/interrupt e /free)."""
    base = _comfy_base(cfg)
    interrupt_error: ImageError | None = None
    with _make_client(transport, 10) as client:
        try:
            resp = client.post(
                f"{base}/interrupt", json={},
                headers={"Accept": "application/json"})
        except httpx.TransportError as exc:
            interrupt_error = ImageUnreachable(
                f"Servidor de imagens fora do ar: {type(exc).__name__}")
            resp = None
        if interrupt_error is None and resp is not None:
            if resp.status_code in (401, 403):
                interrupt_error = ImageAuthError(
                    f"auth_error: HTTP {resp.status_code} em interrupt")
            elif resp.status_code != 200:
                interrupt_error = ImageError(
                    f"HTTP {resp.status_code} em interrupt: {resp.text[:200]}")
        try:
            _comfy_free(client, base)
        except ImageError:
            if interrupt_error is None:
                raise
    if interrupt_error is not None:
        raise interrupt_error


# ------------------------------------------------------------------ público
def generate_image(cfg: dict, prompt: str, *, adventure_id: str, image_id: str,
                   transport: httpx.BaseTransport | None = None,
                   width: int | None = None, height: int | None = None,
                   init_image: bytes | None = None,
                   denoising_strength: float | None = None,
                   negative_extra: str = "",
                   reference_images: list[bytes] | None = None,
                   expected_people: int | None = None,
                   progress: Callable[[], None] | None = None,
                   reference_labels: list[str] | None = None,
                   explicit: bool = False) -> dict:
    """Gera a imagem no provider efetivo, salva o PNG e devolve metadados
    {file_path (relativo), width, height, provider}. Levanta ImageError subclasses.

    init_image pede img2img (mesmo rosto). Sem endpoint img2img o pedido falha
    em vez de inventar outro personagem em txt2img.
    reference_images entram no condicionamento visual nativo do Qwen.
    Com engine flux2_klein viram ReferenceLatent, no máximo 4, âncora inclusa.
    Nesse engine, width/height do retorno são o canvas efetivo (múltiplo de 16).
    `progress`, se não for None, roda no provider comfyui após o submit e a
    cada poll. Nos outros providers o argumento é aceito e ignorado.
    No provider openai_compatible as fotos vão ao servidor remoto como imagem
    de entrada (`reference_labels`: o nome de cada personagem, na ordem), e
    `init_image` vai como foto obrigatória. Com `explicit` nenhuma foto sai da
    máquina: a cena é pintada só com o texto e o pedido com `init_image` falha.
    """
    provider = cfg.get("provider") or "sdwebui"
    timeout = float(cfg.get("timeout_seconds", 300))
    trigger = str(cfg.get("lora_trigger") or "").strip()
    if trigger and provider == "comfyui" and trigger.lower() not in prompt.lower():
        # Palavras que o LoRA do mundo pede para o estilo aparecer.
        prompt = f"{prompt.rstrip().rstrip(',')}, {trigger}"
    if negative_extra:
        # Cópia rasa: o cfg efetivo é reusado no pedido seguinte.
        cfg = dict(cfg)
        cfg["negative_prompt"] = ", ".join(
            part for part in (cfg.get("negative_prompt") or "", negative_extra) if part
        )
    with _make_client(transport, timeout) as client:
        refs = [raw for raw in (reference_images or []) if raw][:_MAX_REFERENCES]
        if refs and provider not in ("comfyui", "sdwebui", "openai_compatible"):
            raise ImageError("config_error: este provedor de imagem não recebe referências visuais")
        denoise = float(denoising_strength if denoising_strength is not None else 0.35)
        if provider == "comfyui":
            content, width, height = _generate_comfyui(
                cfg, client, prompt, width, height,
                init_image=init_image, reference_images=refs,
                progress=progress)
            # Zero é um número: elenco só de animais não espera rosto humano
            # nenhum, e um humano pintado ao lado do lobo é gente a mais.
            if (expected_people is not None and refs and init_image is None
                    and bool(cfg.get("verify_headcount", False))):
                content = _without_extra_people(
                    cfg, client, prompt, width, height, content, int(expected_people),
                    refs, progress)
                if int(expected_people) > 0 and bool(cfg.get("remove_bystanders", False)):
                    content = _without_bystanders(
                        cfg, client, width, height, content, int(expected_people), refs,
                        progress)
        elif provider == "openai_compatible":
            if init_image is not None and explicit:
                raise ImageError(_NO_IMG2IMG)
            if init_image is not None:
                # A foto do rosto vai na frente e é obrigatória: sem ela seria outra pessoa.
                content, width, height = _generate_openai(
                    cfg, client, prompt, references=[init_image, *refs], required=True)
            else:
                content, width, height = _generate_openai(
                    cfg, client, prompt, references=[] if explicit else refs,
                    labels=reference_labels)
        elif init_image is not None:
            if provider == "sdwebui":
                content, width, height = _generate_sdwebui_img2img(
                    cfg, client, prompt, init_image, width, height, denoise, refs)
            else:
                raise ImageError(_NO_IMG2IMG)
        elif provider == "sdwebui":
            content, width, height = _generate_sdwebui(
                cfg, client, prompt, width, height, references=refs,
                expected_people=expected_people)
        else:
            raise ImageError(f"config_error: provider de imagem desconhecido: {provider!r}")
    file_path = _save_png(cfg, adventure_id, image_id, content)
    return {"file_path": file_path, "width": width, "height": height,
            "provider": provider}


def effective_settings(conn, adventure_id: str | None = None) -> dict:
    """Config efetiva: defaults do arquivo seguidos dos overrides persistidos.

    Com `adventure_id`, os LoRAs de estilo do mundo daquela aventura entram
    na frente dos LoRAs do modelo."""
    from app import settings_store

    cfg = settings_store.effective_image_settings(conn)
    if adventure_id:
        extra = world_loras(conn, cfg, adventure_id)
        if extra:
            names = {item["name"] for item in extra}
            cfg["comfyui_loras"] = extra + [
                item for item in cfg.get("comfyui_loras") or [] if item.get("name") not in names]
            triggers = [item["trigger"] for item in extra if item.get("trigger")]
            if triggers:
                cfg["lora_trigger"] = ", ".join(triggers)
    return cfg


_LORA_LIST_TTL_S = 300.0
_lora_lists: dict[str, tuple[float, list[str] | None]] = {}


def installed_loras(cfg: dict, transport: httpx.BaseTransport | None = None) -> list[str] | None:
    """Arquivos em models/loras do ComfyUI em uso, ou None se não deu para saber."""
    base = str(cfg.get("comfyui_base_url") or "").rstrip("/")
    if not base:
        return None
    cached = _lora_lists.get(base)
    if cached and time.monotonic() - cached[0] < _LORA_LIST_TTL_S:
        return cached[1]
    names: list[str] | None = None
    try:
        with httpx.Client(transport=transport, timeout=4.0) as client:
            response = client.get(base + "/models/loras")
            response.raise_for_status()
            data = response.json()
        if isinstance(data, list):
            names = [str(item) for item in data if isinstance(item, str)]
    except (httpx.HTTPError, ValueError):
        names = None
    _lora_lists[base] = (time.monotonic(), names)
    return names


def forget_lora_lists() -> None:
    """Um LoRA acabou de ser baixado: a próxima consulta relê a pasta."""
    _lora_lists.clear()


def world_loras(conn, cfg: dict, adventure_id: str) -> list[dict]:
    """LoRAs do mundo que este ComfyUI tem. Um arquivo ausente derrubaria toda
    imagem da aventura, então ele fica de fora (acontece ao trocar de máquina).

    Mundo sem LoRA: com a escolha automática ligada, a IA procura um em
    segundo plano (lora_scout) e as próximas imagens já saem com ele."""
    from app import db
    from app.sim import state as sim_state, world
    if (cfg.get("provider") or "") != "comfyui":
        return []
    adventure = db.get_adventure(conn, adventure_id)
    if adventure and adventure.get("source") == "character_studio":
        return []
    wanted = world.loras(sim_state.load(adventure)) if adventure else []
    if not wanted:
        if adventure:
            from app import lora_scout
            lora_scout.kick(conn, cfg, adventure_id)
        return []
    have = installed_loras(cfg)
    if have is None:
        return wanted
    return [item for item in wanted if item["name"] in have]


def health(cfg: dict, transport: httpx.BaseTransport | None = None) -> dict:
    """Sonda não gerativa do provider. O resultado é sempre serializável."""
    provider = cfg.get("provider") or "sdwebui"
    result = {"enabled": bool(cfg.get("enabled", True)),
              "provider": provider, "status": "ok"}
    if not result["enabled"]:
        result["status"] = "disabled"
        result["detail"] = "A geração de imagens está desligada nas configurações."
        return result
    try:
        timeout = min(float(cfg.get("timeout_seconds", 300)), 10.0)
        with _make_client(transport, timeout) as client:
            if provider == "sdwebui":
                data = _get_json(client, f"{_sd_base(cfg)}/sdapi/v1/options",
                                 {"Accept": "application/json"}, "options")
                result["checkpoint"] = str(data.get("sd_model_checkpoint") or "") or None
            elif provider == "comfyui":
                base = str(cfg.get("comfyui_base_url") or "").rstrip("/")
                if not base:
                    raise ImageError(
                        "config_error: image.providers.comfyui.base_url vazio")
                engine = _comfy_image_engine(cfg)
                _get_json(client, f"{base}/system_stats",
                          {"Accept": "application/json"}, "system_stats")
                if engine == "checkpoint":
                    result["unet"] = checkpoint_settings(cfg)["checkpoint"] or None
                elif engine == "custom":
                    result["unet"] = "fluxo próprio"
                elif engine == "flux2_klein":
                    result["unet"] = flux2_settings(cfg)["unet"] or None
                elif engine == "z_image_turbo":
                    result["unet"] = zimage_settings(cfg)["unet"] or None
                else:
                    result["unet"] = cfg.get("comfyui_unet") or None
                result["engine"] = engine
            elif provider == "openai_compatible":
                base = str(cfg.get("openai_base_url") or "").rstrip("/")
                if not base:
                    raise ImageError(
                        "config_error: image.providers.openai_compatible.base_url vazio")
                headers = {"Accept": "application/json"}
                if cfg.get("openai_api_key"):
                    headers["Authorization"] = f"Bearer {cfg['openai_api_key']}"
                if "openrouter.ai" in base.lower():
                    headers["X-Title"] = "AI Dungeon Local"
                try:
                    resp = client.get(f"{base}/models", headers=headers)
                except httpx.TransportError as exc:
                    raise ImageUnreachable(
                        f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
                if resp.status_code in (401, 403):
                    raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em models")
                if resp.status_code != 200:
                    raise ImageError(f"HTTP {resp.status_code} em models")
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise ImageError("resposta de models não é JSON") from exc
                if isinstance(data, list):
                    models = data
                elif isinstance(data, dict) and isinstance(data.get("data"), list):
                    models = data["data"]
                elif isinstance(data, dict) and isinstance(data.get("models"), list):
                    models = data["models"]
                else:
                    raise ImageError("resposta de models sem lista 'data'")
                ids = {str(item.get("id") or item.get("name") or "") for item in models if isinstance(item, dict)}
                ids.discard("")
                basenames = {mid.rsplit("/", 1)[-1] for mid in ids}
                result["model_count"] = len(ids)
                if cfg.get("openai_model"):
                    wanted = str(cfg["openai_model"]).strip()
                    result["model_available"] = (
                        wanted in ids or wanted.rsplit("/", 1)[-1] in basenames
                    )
                if not models:
                    result["status"] = "degraded"
                    result["detail"] = "servidor respondeu, mas nenhum modelo está disponível"
                elif not result.get("model_available", True):
                    result["status"] = "degraded"
                    result["detail"] = (
                        f"modelo '{cfg['openai_model']}' não consta em /models")
            else:
                raise ImageError(f"config_error: provider de imagem desconhecido: {provider!r}")
    except ImageError as exc:
        result["status"] = exc.code
        result["detail"] = exc.message
    except Exception as exc:
        log.warning("image health: falha inesperada (%s)", type(exc).__name__)
        result["status"] = "error"
        result["detail"] = "A checagem do servidor de imagens falhou."
    return result


def interrupt_sdwebui(cfg: dict, transport: httpx.BaseTransport | None = None) -> None:
    """Pede interrupção cooperativa ao provider; não gera nem exige corpo JSON."""
    timeout = min(float(cfg.get("timeout_seconds", 300)), 10.0)
    if cfg.get("provider") == "comfyui":
        url = f"{str(cfg.get('comfyui_base_url') or '').rstrip('/')}/interrupt"
    else:
        url = f"{_sd_base(cfg)}/sdapi/v1/interrupt"
    with _make_client(transport, timeout) as client:
        try:
            resp = client.post(url, json={}, headers={"Accept": "application/json"})
        except httpx.TransportError as exc:
            raise ImageUnreachable(
                f"Servidor de imagens fora do ar: {type(exc).__name__}") from exc
        if resp.status_code in (401, 403):
            raise ImageAuthError(f"auth_error: HTTP {resp.status_code} em interrupt")
        if resp.status_code != 200:
            raise ImageError(f"HTTP {resp.status_code} em interrupt: {resp.text[:200]}")
