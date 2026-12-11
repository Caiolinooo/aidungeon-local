"""Resolução de configuração: config/settings.json (contrato) + overrides do banco.

Precedência para cada campo de `llm`:
    override da tabela `settings` (chaves `llm.*`)  >  config/settings.json

Para `api_key` especificamente:
    override do banco  >  env `LLM_API_KEY`  >  arquivo `.env` (raiz do repo)
    >  `llm.api_key` do settings.json

A `api_key` efetiva NUNCA é logada e só sai da API mascarada (`mask_api_key`).
"""

from __future__ import annotations

import copy
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from app.errors import GameError
from app import db

SETTINGS_PATH = db.REPO_ROOT / "config" / "settings.json"

_DEFAULT_COMFY_SIGMAS = (
    1.0, 0.978453, 0.95418, 0.926626, 0.89508,
    0.845148, 0.704534, 0.414568, 0.0,
)

OVERRIDE_KEYS = (
    "llm.base_url", "llm.api_key", "llm.model_alias", "llm.context_size",
    "llm.max_tokens", "llm.streaming", "llm.disable_thinking", "llm.timeout_seconds", "llm.allow_vision_fallback",
    # sampler (expostos em GET/PUT /api/settings/llm)
    "sampler.temperature", "sampler.top_p", "sampler.min_p",
    "sampler.repetition_penalty", "sampler.presence_penalty", "sampler.frequency_penalty",
    "sampler.dry_multiplier", "sampler.dry_base", "sampler.dry_allowed_length",
    "sampler.dry_penalty_last_n", "sampler.retry_temperature_step", "sampler.max_retry_temperature",
    # imagem (v2; storage_dir é interno — não sai no PUT)
    "image.enabled", "image.provider", "image.sdwebui_base_url",
    "image.sdwebui_steps", "image.sdwebui_width", "image.sdwebui_height",
    "image.comfyui_base_url", "image.comfyui_steps", "image.comfyui_width",
    "image.comfyui_height",
    "image.negative_prompt", "image.openai_base_url", "image.openai_api_key",
    "image.openai_model", "image.openai_size", "image.style_suffix",
    "image.storage_dir", "image.timeout_seconds", "image.seed", "image.variation",
    "image.cfg_scale", "image.sampler_name", "image.scheduler",
    "image.denoising_strength", "image.sd_model_checkpoint",
    # voz (v0.4.0; max_text_chars/stt_max_bytes são internos — não saem no PUT)
    "voice.enabled", "voice.base_url", "voice.api_key", "voice.tts_model",
    "voice.stt_model", "voice.narrator_voice", "voice.voices", "voice.timeout_seconds",
    "voice.max_text_chars", "voice.stt_max_bytes",
    "voice.drama3_model", "voice.drama3_enabled",
    # embeddings (v0.8.0 / M2)
    "embeddings.enabled", "embeddings.base_url", "embeddings.model",
    "embeddings.timeout_seconds", "embeddings.api_key",
    # runtime portátil (local / hybrid / colab). Segredos não entram aqui.
    "runtime.mode", "runtime.placements.llm", "runtime.placements.comfyui",
    "runtime.models.llm", "runtime.models.image", "runtime.models.video",
    "runtime.endpoints.local_llm", "runtime.endpoints.local_comfyui",
    "runtime.endpoints.colab_llm", "runtime.endpoints.colab_comfyui",
    "runtime.project_url",
    "runtime.registration.endpoints", "runtime.registration.hardware",
    "runtime.registration.last_seen", "runtime.registration.models",
    # identidade aplicada pelo runtime. O formulário grava steps/cfg dentro
    # de image.comfyui_flux2, image.comfyui_zimage e image.comfyui_video.
    "image.comfyui_engine", "image.comfyui_unet", "image.comfyui_clip",
    "image.comfyui_clip_type", "image.comfyui_clip_device", "image.comfyui_vae",
    "image.comfyui_flux2", "image.comfyui_zimage", "image.comfyui_video",
    "image.comfyui_checkpoint", "image.comfyui_custom", "image.comfyui_loras",
    # biblioteca de modelos escolhidos na busca e as chaves de download
    "runtime.user_models", "runtime.comfyui_root",
    "downloads.civitai_api_key", "downloads.huggingface_token",
    # conta Google que liga o Colab pela API
    "colab.client_id", "colab.client_secret", "colab.refresh_token", "colab.oauth_state", "colab.session", "colab.gpu_vram", "notify.ntfy_topic",
    # voz do jogo: onde roda, modelos e o servidor que o Colab registrou
    "voice_runtime.placement", "voice_runtime.fallback", "voice_runtime.tts",
    "voice_runtime.stt", "voice_runtime.key", "voice_runtime.colab_url",
    "voice_runtime.colab_models",
    "runtime.local_identity.comfyui",
    # qualidade do jogo: memória, relevância da imagem, itens
    "game.memory_depth", "game.image_relevance", "game.item_tiers", "game.item_artwork",
    "game.auto_lora",
    # modelo por função (Narrador / Personagens / Estado / Memória)
    "llm.role_groups", "npc.jev",
)

_RUNTIME_MODES = ("local", "hybrid", "colab")
_RUNTIME_PLACEMENTS = ("local", "colab")
_RUNTIME_MODEL_KINDS = ("llm", "image", "video")
_RUNTIME_ENDPOINT_KEYS = (
    "local_llm", "local_comfyui", "colab_llm", "colab_comfyui",
)
_FLUX2_IDENTITY = (
    "unet", "clip", "vae", "clip_type", "clip_device", "weight_dtype",
    "max_references", "upscale_method",
)
_FLUX2_SAMPLING = ("steps", "cfg", "sampler", "megapixels")
_FLUX2_MERGE = _FLUX2_IDENTITY + _FLUX2_SAMPLING
_ZIMAGE_IDENTITY = (
    "unet", "clip", "vae", "clip_type", "clip_device", "sampler", "scheduler",
)
_ZIMAGE_MERGE = _ZIMAGE_IDENTITY + ("steps", "cfg", "shift")
_ZIMAGE_FILE_DEFAULTS = {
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
_QWEN_IDENTITY = ("unet", "clip", "vae", "clip_type", "clip_device")
_VIDEO_FIELDS = (
    "graph",
    "engine", "checkpoint", "unet", "clip", "vae", "clip_projection",
    "clip_type", "clip_device", "weight_dtype",
    "frames", "fps", "steps", "cfg", "shift", "timeout_seconds",
    "width", "height", "vertical_width", "vertical_height",
)
_VIDEO_API_FIELDS = (
    ("video_steps", "steps"),
    ("video_cfg", "cfg"),
    ("video_width", "width"),
    ("video_height", "height"),
    ("video_frames", "frames"),
    ("video_fps", "fps"),
)
_WAN_ENGINE_PRESET = {
    "engine": "wan",
    "checkpoint": "ltxv-2b-0.9.6-distilled-04-25.safetensors",
    "unet": "Wan2.2-TI2V-5B-Q8_0.gguf",
    "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
    "vae": "wan2.2_vae.safetensors",
    "steps": 20,
    "cfg": 5,
    "width": 1280,
    "height": 704,
    "vertical_width": 704,
    "vertical_height": 1280,
}
_H3_ENGINE_PRESET = {
    "engine": "h3",
    "unet": "minimax_h3_fl2va_pruned-UD-Q2_K_XL.gguf",
    "clip": "qwen3vl_4b_int8_convrot.safetensors",
    "clip_projection": "mmh3-4b-ClipProj-v3.1-mlp.safetensors",
    "vae": "minimax_h3_video_vae_int8_convrot.safetensors",
    "width": 768,
    "height": 448,
    "vertical_width": 448,
    "vertical_height": 768,
    "frames": 121,
    "steps": 8,
    "cfg": 1,
    "fps": 24,
}
_QWEN_OVERRIDE_KEYS = {
    "unet": "image.comfyui_unet",
    "clip": "image.comfyui_clip",
    "vae": "image.comfyui_vae",
    "clip_type": "image.comfyui_clip_type",
    "clip_device": "image.comfyui_clip_device",
}
_SECRET_KEYS = frozenset({
    "api_key", "apikey", "openai_api_key", "token", "access_token",
    "refresh_token", "id_token", "authorization", "password", "secret",
    "auth_key", "auth_token", "aidungeon_token", "tailscale_auth_key",
    "password_hash",
})

_file_cache: dict | None = None


# ------------------------------------------------------------ arquivo base
def load_file_settings(force: bool = False) -> dict:
    global _file_cache
    if _file_cache is None or force:
        _file_cache = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    return _file_cache


def _dotenv_path() -> Path:
    return Path(os.environ.get("AIDUNGEON_ENV_PATH") or (db.REPO_ROOT / ".env"))


def _read_dotenv_key(name: str) -> str | None:
    """Parser mínimo de .env (KEY=VALUE), sem dependência externa."""
    path = _dotenv_path()
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip('"').strip("'") or None
    except OSError:
        pass
    return None


def resolve_env_value(name: str) -> str | None:
    """Valor de `name` no ambiente ou no .env da raiz (nunca logar o valor)."""
    value = os.environ.get(name)
    if value:
        return value
    return _read_dotenv_key(name)


def resolve_env_api_key() -> str | None:
    """LLM_API_KEY do ambiente ou do .env da raiz (nunca logar o valor)."""
    env_name = load_file_settings().get("llm", {}).get("api_key_env", "LLM_API_KEY")
    return resolve_env_value(env_name)


# -------------------------------------------------------------- overrides
def _get_override(conn: sqlite3.Connection, key: str) -> Any:
    raw = db.get_setting(conn, key)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def _set_override(conn: sqlite3.Connection, key: str, value: Any) -> None:
    db.set_setting(conn, key, json.dumps(value, ensure_ascii=False))


def _api_key_or_env(conn: sqlite3.Connection, key: str, env_name: str) -> str | None:
    """Override ASCII válido; legados mascarados/não ASCII caem para a env."""
    value = _get_override(conn, key)
    if isinstance(value, str) and value and value.isascii() and value.isprintable():
        return value
    return resolve_env_value(env_name) or None


def _usable_secret(value: Any) -> str | None:
    if isinstance(value, str) and value and value.isascii() and value.isprintable():
        return value
    return None


def _apply_key(conn: sqlite3.Connection, key: str, value: str | None) -> bool:
    """Grava a chave ("" apaga). A chave vira header HTTP: a mascarada que o
    front reenvia ("sk-…1234") e qualquer valor fora de ASCII imprimível são
    ignorados. Devolve se mudou algo."""
    if value is None:
        return False
    if value == "":
        db.delete_setting(conn, key)
        return True
    if _usable_secret(value) is None:
        return False
    _set_override(conn, key, value)
    return True


def apply_llm_update(conn: sqlite3.Connection, update: dict) -> set[str]:
    """Persiste overrides (campos omitidos permanecem). Devolve chaves mudadas.

    `api_key=""` remove a chave (apaga o override); omitir mantém.
    """
    changed: set[str] = set()
    for field, key in (("base_url", "llm.base_url"), ("model_alias", "llm.model_alias"),
                       ("context_size", "llm.context_size"), ("max_tokens", "llm.max_tokens"),
                       ("streaming", "llm.streaming"),
                       ("disable_thinking", "llm.disable_thinking"),
                       ("allow_vision_fallback", "llm.allow_vision_fallback"),
                       ("timeout_seconds", "llm.timeout_seconds"),
                       # sampler: overrides gravados como sampler.* (não llm.*)
                       ("temperature", "sampler.temperature"),
                       ("top_p", "sampler.top_p"),
                       ("min_p", "sampler.min_p"),
                       ("repetition_penalty", "sampler.repetition_penalty"),
                       ("presence_penalty", "sampler.presence_penalty"),
                       ("frequency_penalty", "sampler.frequency_penalty"),
                       ("dry_multiplier", "sampler.dry_multiplier"),
                       ("dry_base", "sampler.dry_base"),
                       ("dry_allowed_length", "sampler.dry_allowed_length"),
                       ("dry_penalty_last_n", "sampler.dry_penalty_last_n"),
                       ("retry_temperature_step", "sampler.retry_temperature_step"),
                       ("max_retry_temperature", "sampler.max_retry_temperature")):
        if field in update and update[field] is not None:
            _set_override(conn, key, update[field])
            changed.add(field)
    if _apply_key(conn, "llm.api_key", update.get("api_key")):
        changed.add("api_key")
    return changed


# ----------------------------------------------------------- config efetiva
def _override_slot_value(value: Any) -> int | None:
    """Slot inteiro >= 0. Ausente ou ilegível não vira 0."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        slot = value
    elif isinstance(value, float) and value.is_integer():
        slot = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text or not text.lstrip("-").isdigit():
            return None
        slot = int(text)
    else:
        return None
    if slot < 0:
        return None
    return slot


def _normalize_role_overrides(raw: Any) -> dict:
    """`scheduler.role_overrides` estável. Papel sem campo útil sai fora."""
    if not isinstance(raw, dict):
        return {}
    out: dict = {}
    for role, spec in raw.items():
        if not isinstance(role, str) or not role.strip() or not isinstance(spec, dict):
            continue
        item: dict = {}
        for key in ("base_url", "model_alias"):
            value = spec.get(key)
            if isinstance(value, str) and value.strip():
                item[key] = value.strip()
        secret_raw = spec.get("api_key")
        if isinstance(secret_raw, str):
            secret = _usable_secret(secret_raw.strip())
            if secret:
                item["api_key"] = secret
        if "slot" in spec:
            slot = _override_slot_value(spec.get("slot"))
            if slot is not None:
                item["slot"] = slot
        if item:
            out[role.strip()] = item
    return out


# Funções do jogo que podem ter modelo próprio, e os papéis internos de cada uma.
ROLE_GROUPS = {
    "story": ("narrative", "choices"),
    "character": ("chronicle", "turn_gate"),
    "state": ("sim_intent", "turn_check"),
    "memory": ("summary",),
    # Leitura das fotos e retratos (precisa de modelo que veja imagem) e fichas.
    "vision": ("assets",),
    # Texto que vai para o gerador de imagens (montagem e tradução).
    "image_prompt": ("image_prompt",),
    # Vida do mundo: perfis e crônica do dia, só em jobs. Sem modelo próprio,
    # o llm_client usa o da crônica (`llm_client.ROLE_FALLBACK`).
    "world": ("life",),
}


def role_groups(conn: sqlite3.Connection) -> dict:
    """{função: {profile_id, base_url, model_alias, api_key}} salvo na tela.

    Tudo vazio = modelo principal. `profile_id` aponta um perfil salvo em
    Provedores: o endereço e a chave vêm dele na hora de usar.
    """
    raw = _get_override(conn, "llm.role_groups")
    out: dict = {}
    for group in ROLE_GROUPS:
        spec = raw.get(group) if isinstance(raw, dict) and isinstance(raw.get(group), dict) else {}
        item = {key: str(spec.get(key) or "").strip()
                for key in ("profile_id", "base_url", "model_alias")}
        item["api_key"] = _usable_secret(spec.get("api_key")) or ""
        out[group] = item
    return out


def apply_role_groups(conn: sqlite3.Connection, update: dict) -> dict:
    """Grava as funções enviadas. `api_key` ausente ou mascarada mantém a salva; "" apaga."""
    from app import provider_profiles

    current = role_groups(conn)
    for group, spec in (update or {}).items():
        if group not in ROLE_GROUPS or not isinstance(spec, dict):
            raise ValueError(f"Grupo de papéis desconhecido: {group}")
        item = current[group]
        for key in ("base_url", "model_alias"):
            if spec.get(key) is not None:
                text = str(spec[key]).strip()
                if len(text) > 300 or not text.isascii() or not (text.isprintable() or not text):
                    raise ValueError(f"{key} deve ser texto simples de até 300 caracteres.")
                item[key] = text
        if spec.get("profile_id") is not None:
            profile_id = str(spec["profile_id"]).strip()
            if profile_id and provider_profiles.get_raw_profile(conn, profile_id) is None:
                raise ValueError("Perfil de provedor desconhecido.")
            item["profile_id"] = profile_id
        if item["profile_id"]:
            # O perfil dá o endereço e a chave; os da função ficam vazios.
            item["base_url"] = ""
            item["api_key"] = ""
            continue
        if item["base_url"] and not item["base_url"].startswith(("http://", "https://")):
            raise ValueError("base_url deve começar com http:// ou https://.")
        key = spec.get("api_key")
        if key == "":
            item["api_key"] = ""
        elif _usable_secret(key):
            item["api_key"] = key
        if not item["base_url"]:
            # Sem endereço próprio a função usa o servidor principal: a chave não se aplica.
            item["api_key"] = ""
    _set_override(conn, "llm.role_groups", current)
    return current


def role_group_target(conn: sqlite3.Connection, spec: dict) -> dict:
    """Endereço, chave e modelo que a função usa de fato ({} = modelo principal)."""
    from app import provider_profiles

    if spec.get("profile_id"):
        profile = provider_profiles.get_raw_profile(conn, spec["profile_id"])
        if profile is None:
            # Perfil apagado depois: a função volta ao modelo principal.
            return {}
        block = profile.get("llm") if isinstance(profile.get("llm"), dict) else {}
        target = {
            "base_url": provider_profiles.effective_profile_url(profile, "llm"),
            "api_key": provider_profiles.effective_profile_key(profile, "llm") or "",
            "model_alias": spec.get("model_alias") or str(block.get("model_alias") or "").strip(),
        }
        if not target["base_url"]:
            return {}
    else:
        target = {key: spec.get(key) or "" for key in ("base_url", "api_key", "model_alias")}
    item = {key: value for key, value in target.items() if value}
    if not (item.get("base_url") or item.get("model_alias")):
        return {}
    return item


def _group_overrides(conn: sqlite3.Connection) -> dict:
    """`role_overrides` que as funções salvas na tela geram."""
    out: dict = {}
    for group, spec in role_groups(conn).items():
        item = role_group_target(conn, spec)
        if not item:
            continue
        for role in ROLE_GROUPS[group]:
            out[role] = dict(item)
    return out


def jev_enabled(conn: sqlite3.Connection) -> bool:
    """O Jev decide a reação do NPC quando instalado, salvo se desligado na tela."""
    return _get_override(conn, "npc.jev") is not False


def set_jev_enabled(conn: sqlite3.Connection, enabled: bool) -> None:
    _set_override(conn, "npc.jev", bool(enabled))


def effective_llm_settings(conn: sqlite3.Connection) -> dict:
    """Config efetiva do servidor LLM (arquivo + overrides + env/.env).

    `scheduler.role_overrides` vem só do arquivo (padrão {}). Sem a chave,
    base_url, modelo e slot dos papéis permanecem os do servidor principal.
    """
    cfg = load_file_settings()
    llm = cfg.get("llm", {})
    sampler = cfg.get("sampler", {})

    def ov(key: str, default: Any) -> Any:
        value = _get_override(conn, key)
        return default if value is None else value

    api_key = _api_key_or_env(conn, "llm.api_key", llm.get("api_key_env", "LLM_API_KEY"))
    if not api_key:
        api_key = llm.get("api_key") or None

    stored_url = ov("llm.base_url", llm.get("base_url", ""))
    live_url = _live_url(conn, "llm", stored_url)
    effective = {
        "provider": llm.get("provider", "llamacpp"),
        "base_url": live_url,
        "api_key": api_key or None,
        # Quando a máquina local assume no lugar do Colab, quem responde é o
        # modelo que ela tem carregado, não o que foi escolhido para o Colab.
        "model_alias": "auto" if live_url != stored_url
        else ov("llm.model_alias", llm.get("model_alias", "auto")),
        "context_size": int(ov("llm.context_size", llm.get("context_size", 8192))),
        "max_tokens": int(ov("llm.max_tokens", sampler.get("max_tokens", 300))),
        "streaming": bool(ov("llm.streaming", llm.get("streaming", True))),
        "disable_thinking": bool(ov("llm.disable_thinking", llm.get("disable_thinking", True))),
        "allow_vision_fallback": bool(ov("llm.allow_vision_fallback", llm.get("allow_vision_fallback", True))),
        "timeout_seconds": int(ov("llm.timeout_seconds", llm.get("timeout_seconds", 180))),
        # sampler efetivo (override sampler.* > settings.json sampler)
        "temperature": float(ov("sampler.temperature", sampler.get("temperature", 0.85))),
        "top_p": float(ov("sampler.top_p", sampler.get("top_p", 1.0))),
        "min_p": float(ov("sampler.min_p", sampler.get("min_p", 0.08))),
        "repetition_penalty": float(ov("sampler.repetition_penalty",
                                       sampler.get("repetition_penalty", 1.02))),
        "presence_penalty": float(ov("sampler.presence_penalty", sampler.get("presence_penalty", 0.15))),
        "frequency_penalty": float(ov("sampler.frequency_penalty", sampler.get("frequency_penalty", 0.10))),
        "dry_multiplier": float(ov("sampler.dry_multiplier", sampler.get("dry_multiplier", 0.8))),
        "dry_base": float(ov("sampler.dry_base", sampler.get("dry_base", 1.75))),
        "dry_allowed_length": int(ov("sampler.dry_allowed_length", sampler.get("dry_allowed_length", 2))),
        "dry_penalty_last_n": int(ov("sampler.dry_penalty_last_n", sampler.get("dry_penalty_last_n", -1))),
        "retry_temperature_step": float(ov("sampler.retry_temperature_step", sampler.get("retry_temperature_step", 0.05))),
        "max_retry_temperature": float(ov("sampler.max_retry_temperature", sampler.get("max_retry_temperature", 1.15))),
    }
    # Clamp on read: VM DB may store 262144, which exceeds per-slot n_ctx.
    # Never write the stored override back down.
    cap = int(llm.get("context_size_limits", {}).get("max", 106496))
    effective["context_size"] = min(effective["context_size"], cap)
    scheduler = cfg.get("scheduler", {}) or {}
    effective["role_timeouts"] = dict(scheduler.get("timeouts", {}) or {})
    effective["aux_cache_prompt"] = bool(scheduler.get("aux_cache_prompt", False))
    effective["scheduler"] = _scheduler_settings(scheduler)
    effective["jev"] = jev_enabled(conn)
    # O que foi escolhido na tela vale mais que o arquivo; o slot fixado no
    # arquivo só continua valendo se o servidor for o mesmo.
    for role, spec in _group_overrides(conn).items():
        kept = effective["scheduler"]["role_overrides"].get(role) or {}
        if "slot" in kept and not spec.get("base_url"):
            spec["slot"] = kept["slot"]
        effective["scheduler"]["role_overrides"][role] = spec
    return effective


def _scheduler_settings(raw: dict) -> dict:
    """Bloco `scheduler` para o llm_client, com os caminhos absolutos
    (relativos à raiz do repo)."""
    out = {key: value for key, value in raw.items() if key not in ("timeouts", "note")}
    for key in ("stall_hint_path", "watchdog_status_path"):
        raw_path = str(raw.get(key) or "").strip()
        if raw_path:
            path = Path(raw_path)
            out[key] = str(path if path.is_absolute() else db.REPO_ROOT / path)
    out["role_overrides"] = _normalize_role_overrides(raw.get("role_overrides"))
    return out


def mask_api_key(key: str | None) -> str | None:
    """'sk-secret-1234' -> 'sk-…1234' (formato do exemplo do openapi.yaml)."""
    if not key:
        return None
    if len(key) <= 7:
        return "…" + key[-4:]
    return key[:3] + "…" + key[-4:]


# ------------------------------------------------------- config de imagem (v2)
def effective_image_settings(conn: sqlite3.Connection) -> dict:
    """Config efetiva de geração de imagens (arquivo + overrides + env/.env).

    As chaves públicas seguem o schema ImageSettings do openapi.yaml; as
    internas (storage_dir, timeout_seconds, txt2img_path, prompt_builder)
    são consumidas pelo image_client/rotas e não saem na API.

    Precedência da openai_api_key: override do banco > env/.env nomeada por
    image.providers.openai_compatible.api_key_env > None.
    """
    cfg = load_file_settings()
    image = cfg.get("image", {})
    sdwebui = image.get("providers", {}).get("sdwebui", {})
    comfyui = image.get("providers", {}).get("comfyui", {})
    openai = image.get("providers", {}).get("openai_compatible", {})
    prompt_builder = image.get("prompt_builder", {})

    local_identity = _covering_identity(conn)

    def identity(key: str) -> Any:
        return local_identity.get(key) if local_identity is not None else _get_override(conn, key)

    def ov(key: str, default: Any) -> Any:
        value = identity(key) if key in _IMAGE_IDENTITY_KEYS else _get_override(conn, key)
        return default if value is None else value

    api_key = _api_key_or_env(
        conn, "image.openai_api_key", openai.get("api_key_env", "IMAGE_API_KEY"))
    comfyui_steps = int(ov("image.comfyui_steps", comfyui.get("steps", 8)))
    comfyui_sigmas = [float(value) for value in comfyui.get(
        "sigmas", _DEFAULT_COMFY_SIGMAS)]
    if len(comfyui_sigmas) != comfyui_steps + 1:
        raise ValueError("comfyui.sigmas deve conter comfyui.steps + 1 valores")

    settings = {
        # ---- shape público (ImageSettings) ----
        "enabled": bool(ov("image.enabled", image.get("enabled", True))),
        "provider": ov("image.provider", image.get("provider", "sdwebui")),
        "sdwebui_base_url": ov("image.sdwebui_base_url", sdwebui.get("base_url", "")),
        "sdwebui_steps": int(ov("image.sdwebui_steps", sdwebui.get("steps", 20))),
        "sdwebui_width": int(ov("image.sdwebui_width", sdwebui.get("width", 512))),
        "sdwebui_height": int(ov("image.sdwebui_height", sdwebui.get("height", 512))),
        "comfyui_base_url": _live_url(
            conn, "comfyui", ov("image.comfyui_base_url", comfyui.get("base_url", ""))),
        "comfyui_steps": comfyui_steps,
        "comfyui_width": int(ov("image.comfyui_width", comfyui.get("width", 1024))),
        "comfyui_height": int(ov("image.comfyui_height", comfyui.get("height", 1024))),
        "negative_prompt": ov("image.negative_prompt", sdwebui.get("negative_prompt", "")),
        "openai_base_url": ov("image.openai_base_url", openai.get("base_url", "")),
        "openai_api_key": api_key,
        "openai_model": ov("image.openai_model", openai.get("model", "")),
        "openai_size": ov("image.openai_size", openai.get("size", "512x512")),
        "style_suffix": ov("image.style_suffix", prompt_builder.get("style_suffix", "")),
        "seed": ov("image.seed", image.get("seed", sdwebui.get("seed"))),
        "variation": int(ov("image.variation", image.get("variation", 0))),
        "cfg_scale": float(ov("image.cfg_scale", sdwebui.get("cfg_scale", 5))),
        "sampler_name": ov("image.sampler_name", sdwebui.get("sampler_name", "DPM++ 2M")),
        "scheduler": ov("image.scheduler", sdwebui.get("scheduler", "Karras")),
        "denoising_strength": float(ov(
            "image.denoising_strength", sdwebui.get("denoising_strength", 0.35))),
        # ---- internos ----
        "storage_dir": ov("image.storage_dir", image.get("storage_dir", "data/images")),
        "timeout_seconds": int(ov("image.timeout_seconds",
                                  image.get("timeout_seconds", 300))),
        "txt2img_path": sdwebui.get("txt2img_path", "/sdapi/v1/txt2img"),
        "img2img_path": sdwebui.get("img2img_path", "/sdapi/v1/img2img"),
        "sd_model_checkpoint": ov(
            "image.sd_model_checkpoint", sdwebui.get("sd_model_checkpoint", "")),
        # Sampler do arquivo. Pesos/engine aceitam override interno do runtime.
        "comfyui_sampler": comfyui.get("sampler", "euler"),
        "comfyui_cfg": float(comfyui.get("cfg", 1.0)),
        "comfyui_sigmas": comfyui_sigmas,
        "comfyui_shift": float(comfyui.get("shift", 1.31)),
        "comfyui_poll_interval_s": float(comfyui.get("poll_interval_s", 0.25)),
        # Still opt-in. engine omisso é qwen e não entra no request_key.
        # flux2 não participa da validação len(sigmas) == steps + 1.
        # Overrides de runtime só trocam a identidade (engine e pesos).
        "comfyui_unet": ov("image.comfyui_unet", comfyui.get("unet", "")),
        "comfyui_clip": ov("image.comfyui_clip", comfyui.get("clip", "")),
        "comfyui_clip_type": ov("image.comfyui_clip_type",
                                comfyui.get("clip_type", "qwen_image")),
        "comfyui_clip_device": ov("image.comfyui_clip_device",
                                  comfyui.get("clip_device", "default")),
        "comfyui_vae": ov("image.comfyui_vae", comfyui.get("vae", "")),
        "comfyui_engine": _effective_engine(
            ov("image.comfyui_engine", None), comfyui.get("engine")),
        "comfyui_flux2": _merge_identity(
            dict(comfyui.get("flux2") or {}),
            identity("image.comfyui_flux2"),
            _FLUX2_MERGE),
        "comfyui_zimage": _merge_identity(
            _zimage_file_block(comfyui),
            identity("image.comfyui_zimage"),
            _ZIMAGE_MERGE),
        # Clipe: LTXV no arquivo; Wan é video.engine=wan. Não entra no
        # ImageSettings público e não substitui provider/unet da imagem.
        # O override aplica o preset completo do engine de vídeo (ex.: Wan
        # 20 steps / CFG 5 / 1280×704); auto_scene/auto_portraits ficam no arquivo.
        "comfyui_video": _merge_identity(
            dict(comfyui.get("video") or {}),
            identity("image.comfyui_video"),
            _VIDEO_FIELDS),
        # Motores da biblioteca: arquivo completo com amostragem própria, fluxo
        # colado pelo usuário e os LoRAs presos ao modelo de imagem em uso.
        "comfyui_checkpoint": (
            value if isinstance(value := identity("image.comfyui_checkpoint"), dict) else {}),
        "comfyui_custom": (
            value if isinstance(value := identity("image.comfyui_custom"), dict) else {}),
        "comfyui_loras": [
            item for item in (identity("image.comfyui_loras") or [])
            if isinstance(item, dict)
        ],
        "prompt_builder": dict(prompt_builder),
        "relevance": game_settings(conn)["image_relevance"],
    }
    if local_identity is None and colab_serving(conn, "comfyui"):
        hardware = _get_override(conn, "runtime.registration.hardware")
        vram = int((hardware if isinstance(hardware, dict) else {}).get("vram_total_mib") or 0)
        if vram >= 14000:
            # Na VM o codificador de texto fica na CPU para caber ao lado do
            # narrador. No Colab a placa é só do ComfyUI e há 2 núcleos de CPU:
            # medido numa T4, a CPU levava a imagem de 28 s para 84 s.
            settings["comfyui_zimage"] = {**settings["comfyui_zimage"], "clip_device": "default"}
    return settings


def _covering_identity(conn: sqlite3.Connection) -> dict | None:
    """Modelos de imagem e vídeo desta máquina enquanto ela cobre o Colab;
    None quando quem vale é a escolha gravada em `image.comfyui_*`.

    O modelo escolhido para o Colab pode nem existir aqui.
    """
    stored_url = _get_override(conn, "image.comfyui_base_url")
    if stored_url is None:
        stored_url = (load_file_settings().get("image", {}).get("providers", {})
                      .get("comfyui", {}).get("base_url", ""))
    if not _colab_missing(conn, "comfyui", stored_url):
        return None
    snapshot = _get_override(conn, "runtime.local_identity.comfyui")
    return dict(snapshot) if isinstance(snapshot, dict) else {}


def apply_image_update(conn: sqlite3.Connection, update: dict) -> set[str]:
    """Persiste overrides de imagem (campos omitidos permanecem).

    `openai_api_key=""` remove o override (cai para a env); omitir mantém.
    """
    changed: set[str] = set()
    # O formulário devolve tudo o que leu. Com o Colab fora, o que ele leu é o
    # endereço e o engine desta máquina: gravados, viravam a escolha do Colab e
    # o modelo dele ia para o ComfyUI daqui. Campo igual ao exibido não grava.
    shown = effective_image_settings(conn)
    update = {key: value for key, value in update.items()
              if key not in ("comfyui_base_url", "comfyui_engine") or value != shown[key]}
    # Engine, amostragem e vídeo trocados enquanto esta máquina cobre o Colab
    # são dela: vão para a cópia que ela usa e a escolha do Colab não muda.
    local = _covering_identity(conn)

    def read(key: str) -> Any:
        return _get_override(conn, key) if local is None else local.get(key)

    def write(key: str, value: Any) -> None:
        if local is None:
            _set_override(conn, key, value)
        else:
            local[key] = value
            _set_override(conn, "runtime.local_identity.comfyui", local)
    if update.get("comfyui_steps") is not None:
        sigmas = load_file_settings().get("image", {}).get(
            "providers", {}).get("comfyui", {}).get("sigmas", _DEFAULT_COMFY_SIGMAS)
        if len(sigmas) != int(update["comfyui_steps"]) + 1:
            raise GameError.bad_request(
                "validation_error", "comfyui_steps deve ser igual a len(sigmas) - 1")
    for field, key in (("enabled", "image.enabled"), ("provider", "image.provider"),
                       ("sdwebui_base_url", "image.sdwebui_base_url"),
                       ("sdwebui_steps", "image.sdwebui_steps"),
                       ("sdwebui_width", "image.sdwebui_width"),
                       ("sdwebui_height", "image.sdwebui_height"),
                       ("comfyui_base_url", "image.comfyui_base_url"),
                       ("comfyui_steps", "image.comfyui_steps"),
                       ("comfyui_width", "image.comfyui_width"),
                       ("comfyui_height", "image.comfyui_height"),
                       ("negative_prompt", "image.negative_prompt"),
                       ("openai_base_url", "image.openai_base_url"),
                       ("openai_model", "image.openai_model"),
                       ("openai_size", "image.openai_size"),
                       ("style_suffix", "image.style_suffix"),
                       ("variation", "image.variation"),
                       ("cfg_scale", "image.cfg_scale"),
                       ("sampler_name", "image.sampler_name"),
                       ("scheduler", "image.scheduler"),
                       ("denoising_strength", "image.denoising_strength"),
                       ("timeout_seconds", "image.timeout_seconds"),
                       ("sd_model_checkpoint", "image.sd_model_checkpoint")):
        if field in update and update[field] is not None:
            _set_override(conn, key, update[field])
            changed.add(field)
    if "seed" in update:
        if update["seed"] is None:
            db.delete_setting(conn, "image.seed")
        else:
            _set_override(conn, "image.seed", update["seed"])
        changed.add("seed")
    if _apply_key(conn, "image.openai_api_key", update.get("openai_api_key")):
        changed.add("openai_api_key")
    if update.get("comfyui_engine"):
        engine_val = str(update["comfyui_engine"]).strip().lower()
        write("image.comfyui_engine", engine_val)
        runtime_img = {
            "flux2_klein": "flux2_klein",
            "qwen": "fineview_qwen",
            "z_image_turbo": "z_image_turbo",
        }.get(engine_val)
        if runtime_img and local is None:
            _set_override(conn, "runtime.models.image", runtime_img)
        changed.add("comfyui_engine")
    if _apply_sampling_block(read, write, "image.comfyui_flux2", update, (
            ("flux2_steps", "steps"), ("flux2_cfg", "cfg"),
            ("flux2_sampler", "sampler"), ("flux2_megapixels", "megapixels"))):
        changed.update(key for key in (
            "flux2_steps", "flux2_cfg", "flux2_sampler", "flux2_megapixels")
            if key in update and update[key] is not None)
    if _apply_sampling_block(read, write, "image.comfyui_zimage", update, (
            ("zimage_steps", "steps"), ("zimage_cfg", "cfg"),
            ("zimage_shift", "shift"))):
        changed.update(key for key in ("zimage_steps", "zimage_cfg", "zimage_shift")
                       if key in update and update[key] is not None)
    if _apply_video_choice(conn, update, shown["comfyui_video"], write,
                           runtime_choice=local is None):
        changed.update(key for key in (
            "video_engine", "video_steps", "video_cfg", "video_width",
            "video_height", "video_frames", "video_fps")
            if key in update and update[key] is not None)
    return changed


def _apply_sampling_block(read: Callable[[str], Any], write: Callable[[str, Any], None],
                          key: str, update: dict,
                          mapping: tuple[tuple[str, str], ...]) -> bool:
    """Grava steps/cfg no override do bloco sem apagar a identidade já salva."""
    if not any(src in update and update[src] is not None for src, _dest in mapping):
        return False
    current = read(key)
    merged = dict(current) if isinstance(current, dict) else {}
    for src, dest in mapping:
        if src in update and update[src] is not None:
            merged[dest] = update[src]
    write(key, merged)
    return True


def _file_video_block() -> dict:
    comfy = (load_file_settings().get("image", {}).get("providers", {})
             .get("comfyui", {}))
    raw = comfy.get("video") if isinstance(comfy, dict) else None
    return dict(raw) if isinstance(raw, dict) else {}


def _explicit_video_fields(update: dict) -> dict:
    picked: dict = {}
    for src, dest in _VIDEO_API_FIELDS:
        if src in update and update[src] is not None:
            picked[dest] = update[src]
    return picked


def _apply_video_choice(conn: sqlite3.Connection, update: dict, shown: dict,
                        write: Callable[[str, Any], None], *,
                        runtime_choice: bool) -> bool:
    """Troca o engine de vídeo e preenche o preset só nos campos omitidos.

    Leitura não regrava. Engine que já é `h3` não recebe de novo o quadro 56.
    `shown` é o bloco de vídeo em uso; `runtime_choice` diz se a troca também
    é a escolha da tela de Runtime (não é enquanto esta máquina cobre o Colab).
    """
    names = ("video_engine",) + tuple(src for src, _dest in _VIDEO_API_FIELDS)
    if not any(key in update and update[key] is not None for key in names):
        return False
    current = dict(shown)
    explicit = _explicit_video_fields(update)
    current_engine = str(current.get("engine") or "ltxv").strip().lower() or "ltxv"
    requested = str(update.get("video_engine") or "").strip().lower()
    if requested and requested != current_engine:
        if requested == "wan":
            base = dict(current)
            base.update(_WAN_ENGINE_PRESET)
        elif requested == "h3":
            base = dict(current)
            for key, value in _H3_ENGINE_PRESET.items():
                if key not in explicit:
                    base[key] = value
        elif requested == "ltxv":
            base = _file_video_block()
            base["engine"] = "ltxv"
        else:
            base = dict(current)
        base.update(explicit)
        base["engine"] = requested
    else:
        base = current
        base.update(explicit)
        if requested:
            base["engine"] = requested
    if runtime_choice and requested in ("ltxv", "wan", "h3"):
        _set_override(conn, "runtime.models.video", requested)
    write("image.comfyui_video", _identity_from(base, _VIDEO_FIELDS))
    return True


# --------------------------------------------------------- config de voz (v4)
def effective_voice_settings(conn: sqlite3.Connection) -> dict:
    """Voz com o endereço de quem atende agora: o servidor configurado, o do
    jogo nesta máquina ou o do Colab (`voice_runtime`)."""
    from app import voice_runtime
    return voice_runtime.route(conn, configured_voice_settings(conn))


def configured_voice_settings(conn: sqlite3.Connection) -> dict:
    """Config efetiva de voz TTS/STT (arquivo + overrides + env/.env).

    As chaves públicas seguem o schema VoiceSettings do openapi.yaml; as
    internas (max_text_chars, stt_max_bytes) são consumidas pelas rotas e
    não saem no PUT (mas saem no GET, para a UI validar antes de enviar).

    Precedência da api_key: override do banco > env/.env nomeada por
    voice.api_key_env (default VOICE_API_KEY) > None.
    """
    cfg = load_file_settings()
    voice = cfg.get("voice", {})

    def ov(key: str, default: Any) -> Any:
        value = _get_override(conn, key)
        return default if value is None else value

    api_key = _api_key_or_env(conn, "voice.api_key", voice.get("api_key_env", "VOICE_API_KEY"))

    raw_voices = ov("voice.voices", voice.get("voices", []))
    voices_list = (
        [str(v).strip() for v in raw_voices if isinstance(v, str) and str(v).strip()]
        if isinstance(raw_voices, list)
        else list(voice.get("voices", []))
    )
    if not voices_list:
        voices_list = list(voice.get("voices", []))

    return {
        "enabled": bool(ov("voice.enabled", voice.get("enabled", True))),
        "base_url": ov("voice.base_url", voice.get("base_url", "")),
        "api_key": api_key,
        "tts_model": ov("voice.tts_model", voice.get("tts_model", "")),
        "stt_model": ov("voice.stt_model", voice.get("stt_model", "")),
        "narrator_voice": ov("voice.narrator_voice", voice.get("narrator_voice", "M1")),
        "voices": voices_list,
        "timeout_seconds": int(ov("voice.timeout_seconds",
                                  voice.get("timeout_seconds", 60))),
        "max_text_chars": int(ov("voice.max_text_chars",
                                 voice.get("max_text_chars", 4096))),
        "stt_max_bytes": int(ov("voice.stt_max_bytes",
                                voice.get("stt_max_bytes", 10485760))),
        "drama3_model": ov("voice.drama3_model", voice.get("drama3_model", "drama-3")),
        "drama3_enabled": bool(ov("voice.drama3_enabled",
                                  voice.get("drama3_enabled", False))),
    }


def apply_voice_update(conn: sqlite3.Connection, update: dict) -> set[str]:
    """Persiste overrides de voz (campos omitidos permanecem).

    `api_key=""` remove o override (cai para a env); omitir mantém.
    """
    changed: set[str] = set()
    for field, key in (("enabled", "voice.enabled"), ("base_url", "voice.base_url"),
                       ("tts_model", "voice.tts_model"), ("stt_model", "voice.stt_model"),
                       ("narrator_voice", "voice.narrator_voice"),
                       ("timeout_seconds", "voice.timeout_seconds")):
        if field in update and update[field] is not None:
            _set_override(conn, key, update[field])
            changed.add(field)
    if "voices" in update and update["voices"] is not None:
        cleaned = list(dict.fromkeys(
            str(v).strip() for v in update["voices"]
            if isinstance(v, str) and str(v).strip()
        ))
        if cleaned:
            _set_override(conn, "voice.voices", cleaned)
        else:
            db.delete_setting(conn, "voice.voices")
        changed.add("voices")
    if _apply_key(conn, "voice.api_key", update.get("api_key")):
        changed.add("api_key")
    return changed


# ---------------------------------------------------------------- embeddings
def effective_embeddings_settings(conn: sqlite3.Connection | None = None) -> dict:
    """Config efetiva do cliente de embeddings (arquivo + overrides SQLite).

    Precedência da api_key: override do banco > env/.env nomeada por
    embeddings.api_key_env (default EMBEDDINGS_API_KEY) > None.
    """
    cfg = load_file_settings()
    emb = cfg.get("embeddings", {})

    def ov(key: str, default: Any) -> Any:
        if conn is None:
            return default
        value = _get_override(conn, key)
        return default if value is None else value

    env_name = emb.get("api_key_env", "EMBEDDINGS_API_KEY")
    if conn is not None:
        api_key = _api_key_or_env(conn, "embeddings.api_key", env_name)
    else:
        api_key = resolve_env_value(env_name) or None

    return {
        "enabled": bool(ov("embeddings.enabled", emb.get("enabled", True))),
        "base_url": str(ov("embeddings.base_url", emb.get("base_url", "http://127.0.0.1:8091/v1"))),
        "model": str(ov("embeddings.model", emb.get("model", "Qwen3-Embedding-0.6B"))),
        "timeout_seconds": int(ov("embeddings.timeout_seconds", emb.get("timeout_seconds", 30))),
        "api_key": api_key,
    }


def apply_embeddings_update(conn: sqlite3.Connection, update: dict) -> set[str]:
    """Persiste overrides de embeddings."""
    changed: set[str] = set()
    for field, key in (
        ("enabled", "embeddings.enabled"),
        ("base_url", "embeddings.base_url"),
        ("model", "embeddings.model"),
        ("timeout_seconds", "embeddings.timeout_seconds"),
    ):
        if field in update and update[field] is not None:
            _set_override(conn, key, update[field])
            changed.add(field)
    if _apply_key(conn, "embeddings.api_key", update.get("api_key")):
        changed.add("api_key")
    return changed


def _effective_engine(override: Any, file_value: Any) -> str:
    """Engine do arquivo, trocado só quando o runtime gravou um override."""
    raw = file_value if override is None else override
    return str(raw or "qwen").strip().lower() or "qwen"


def _zimage_file_block(comfyui: dict) -> dict:
    """Defaults do Z-Image mais o bloco do arquivo. O engine ativo não muda."""
    base = dict(_ZIMAGE_FILE_DEFAULTS)
    raw = comfyui.get("zimage") if isinstance(comfyui, dict) else None
    if isinstance(raw, dict):
        for key, value in raw.items():
            if key in _ZIMAGE_MERGE and value is not None:
                base[key] = value
    return base


def _dict_override(conn: sqlite3.Connection, key: str) -> dict:
    value = _get_override(conn, key)
    return value if isinstance(value, dict) else {}


def _merge_identity(base: dict, overlay: Any, allowed: tuple[str, ...]) -> dict:
    """Completa o bloco do arquivo com as chaves permitidas do override."""
    merged = dict(base)
    if not isinstance(overlay, dict):
        return merged
    for key in allowed:
        if key not in overlay or overlay[key] is None:
            continue
        merged[key] = overlay[key]
    return merged


def _identity_from(source: Any, allowed: tuple[str, ...]) -> dict:
    if not isinstance(source, dict):
        return {}
    picked: dict = {}
    for key in allowed:
        if key not in source or source[key] is None:
            continue
        value = source[key]
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
            if key == "engine":
                value = value.lower()
        picked[key] = value
    return picked


def _first_dict(entry: dict, keys: tuple[str, ...]) -> dict:
    """Pesos do catálogo: bloco nomeado ou o próprio registro."""
    for key in keys:
        nested = entry.get(key)
        if isinstance(nested, dict):
            return nested
    return entry


def _provisioning():
    from app import runtime_provisioning
    return runtime_provisioning


def _invalidate_llm_discovery() -> None:
    from app import llm_client
    llm_client.invalidate_discovery_cache()


def _runtime_file() -> dict:
    raw = load_file_settings().get("runtime")
    return raw if isinstance(raw, dict) else {}


def _runtime_defaults() -> dict:
    file_rt = _runtime_file()
    placements = file_rt.get("placements") if isinstance(file_rt.get("placements"), dict) else {}
    models = file_rt.get("models") if isinstance(file_rt.get("models"), dict) else {}
    endpoints = file_rt.get("endpoints") if isinstance(file_rt.get("endpoints"), dict) else {}
    mode = file_rt.get("mode") if file_rt.get("mode") in _RUNTIME_MODES else "local"

    def place(name: str) -> str:
        value = placements.get(name)
        return value if value in _RUNTIME_PLACEMENTS else "local"

    return {
        "mode": mode,
        "placements": {"llm": place("llm"), "comfyui": place("comfyui")},
        "models": {kind: str(models.get(kind) or "") for kind in _RUNTIME_MODEL_KINDS},
        "endpoints": {key: str(endpoints.get(key) or "") for key in _RUNTIME_ENDPOINT_KEYS},
        "project_url": str(file_rt.get("project_url") or ""),
    }


def _active_placements(config: dict) -> dict[str, str]:
    """local e colab mandam nos dois serviços. hybrid usa a escolha de cada um."""
    mode = config.get("mode")
    placements = config.get("placements") if isinstance(config.get("placements"), dict) else {}
    if mode == "local":
        return {"llm": "local", "comfyui": "local"}
    if mode == "colab":
        return {"llm": "colab", "comfyui": "colab"}
    llm = placements.get("llm")
    comfy = placements.get("comfyui")
    if (llm not in _RUNTIME_PLACEMENTS or comfy not in _RUNTIME_PLACEMENTS
            or llm == comfy):
        raise GameError.bad_request(
            "validation_error",
            "hybrid exige um placement local e um placement colab.")
    return {"llm": llm, "comfyui": comfy}


def _public_runtime(raw: dict, fallback: dict) -> dict:
    """Só o contrato público. Descarta nota, hash, URL de download e segredo."""
    mode = raw.get("mode", fallback["mode"])
    if mode not in _RUNTIME_MODES:
        raise GameError.bad_request("validation_error", "mode deve ser local, hybrid ou colab.")
    raw_placements = raw.get("placements") if isinstance(raw.get("placements"), dict) else {}
    raw_models = raw.get("models") if isinstance(raw.get("models"), dict) else {}
    raw_endpoints = raw.get("endpoints") if isinstance(raw.get("endpoints"), dict) else {}
    placements = {
        "llm": raw_placements.get("llm", fallback["placements"]["llm"]),
        "comfyui": raw_placements.get("comfyui", fallback["placements"]["comfyui"]),
    }
    models = {
        kind: str(raw_models.get(kind) or fallback["models"][kind] or "")
        for kind in _RUNTIME_MODEL_KINDS
    }
    endpoints = {}
    for key in _RUNTIME_ENDPOINT_KEYS:
        value = raw_endpoints.get(key, fallback["endpoints"][key])
        endpoints[key] = "" if value is None else str(value).strip()
    project_url = raw.get("project_url", fallback["project_url"])
    config = {
        "mode": mode,
        "placements": placements,
        "models": models,
        "endpoints": endpoints,
        "project_url": "" if project_url is None else str(project_url).strip(),
    }
    config["placements"] = _active_placements(config)
    return config


def effective_runtime_settings(conn: sqlite3.Connection) -> dict:
    """Runtime efetivo: `config/settings.json` + overrides `runtime.*`."""
    base = _runtime_defaults()

    def leaf(key: str, default: Any) -> Any:
        value = _get_override(conn, key)
        return default if value is None else value

    config = {
        "mode": leaf("runtime.mode", base["mode"]),
        "placements": {
            "llm": leaf("runtime.placements.llm", base["placements"]["llm"]),
            "comfyui": leaf("runtime.placements.comfyui", base["placements"]["comfyui"]),
        },
        "models": {
            kind: str(leaf(f"runtime.models.{kind}", base["models"][kind]) or "")
            for kind in _RUNTIME_MODEL_KINDS
        },
        "endpoints": {
            key: "" if (value := leaf(f"runtime.endpoints.{key}", base["endpoints"][key])) is None
            else str(value)
            for key in _RUNTIME_ENDPOINT_KEYS
        },
        "project_url": str(leaf("runtime.project_url", base["project_url"]) or ""),
    }
    if config["mode"] not in _RUNTIME_MODES:
        config["mode"] = base["mode"]
    for name in ("llm", "comfyui"):
        if config["placements"][name] not in _RUNTIME_PLACEMENTS:
            config["placements"][name] = base["placements"][name]
    return config


def runtime_registration(conn: sqlite3.Connection) -> dict:
    """Estado da última inscrição do Colab. Ausente vira null, sem segredo."""
    endpoints = _get_override(conn, "runtime.registration.endpoints")
    hardware = _get_override(conn, "runtime.registration.hardware")
    last_seen = _get_override(conn, "runtime.registration.last_seen")
    models = _get_override(conn, "runtime.registration.models")
    return {
        "endpoints": endpoints if isinstance(endpoints, dict) else None,
        "hardware": hardware if isinstance(hardware, dict) else None,
        "last_seen": last_seen if isinstance(last_seen, str) and last_seen else None,
        "models": models if isinstance(models, dict) else None,
        "online": colab_online(conn),
    }


# O notebook repete o registro a cada 60 s. Três batidas perdidas e o Colab
# é dado por desligado.
_COLAB_STALE_S = 180


def colab_online(conn: sqlite3.Connection) -> bool:
    last_seen = _get_override(conn, "runtime.registration.last_seen")
    try:
        seen = datetime.fromisoformat(str(last_seen).replace("Z", "+00:00"))
    except ValueError:
        return False
    return (datetime.now(timezone.utc) - seen).total_seconds() < _COLAB_STALE_S


def colab_serving(conn: sqlite3.Connection, service: str) -> bool:
    """O Colab registrado está atendendo este serviço agora."""
    if _get_override(conn, f"runtime.placements.{service}") != "colab":
        return False
    registered = _get_override(conn, "runtime.registration.endpoints")
    return (isinstance(registered, dict) and bool(registered.get(service))
            and colab_online(conn))


# Tudo que `_apply_selected_models` grava para dizer qual modelo o ComfyUI usa.
_IMAGE_IDENTITY_KEYS = (
    "image.comfyui_engine", "image.comfyui_unet", "image.comfyui_clip",
    "image.comfyui_clip_type", "image.comfyui_clip_device", "image.comfyui_vae",
    "image.comfyui_flux2", "image.comfyui_zimage", "image.comfyui_video",
    "image.comfyui_checkpoint", "image.comfyui_custom", "image.comfyui_loras",
)


def _colab_missing(conn: sqlite3.Connection, service: str, stored: Any) -> bool:
    """O serviço foi posto no Colab e o Colab não está atendendo agora.

    URL do Colab digitada à mão não tem batimento para medir e conta como atendendo.
    O endereço desta máquina não é URL do Colab: quem pinta nele é ela, com o
    modelo dela.
    """
    if _get_override(conn, f"runtime.placements.{service}") != "colab":
        return False
    if stored and stored == effective_runtime_settings(conn)["endpoints"][f"local_{service}"]:
        return True
    registered = _get_override(conn, "runtime.registration.endpoints")
    registered = registered.get(service) if isinstance(registered, dict) else None
    return not (stored and (stored != registered or colab_online(conn)))


def _live_url(conn: sqlite3.Connection, service: str, stored: Any) -> Any:
    """URL que atende agora. Colab que ainda não chegou ou parou de bater não
    derruba o jogo: a máquina local assume até ele voltar."""
    if not _colab_missing(conn, service, stored):
        return stored
    return effective_runtime_settings(conn)["endpoints"][f"local_{service}"] or stored


def _remember_local_identity(conn: sqlite3.Connection) -> None:
    """Guarda os modelos de imagem e vídeo aplicados com o ComfyUI nesta
    máquina. É com eles que ela pinta quando cobre o Colab."""
    _set_override(conn, "runtime.local_identity.comfyui",
                  {key: _get_override(conn, key) for key in _IMAGE_IDENTITY_KEYS})


def _persist_runtime(conn: sqlite3.Connection, config: dict) -> None:
    _set_override(conn, "runtime.mode", config["mode"])
    _set_override(conn, "runtime.placements.llm", config["placements"]["llm"])
    _set_override(conn, "runtime.placements.comfyui", config["placements"]["comfyui"])
    for kind in _RUNTIME_MODEL_KINDS:
        _set_override(conn, f"runtime.models.{kind}", config["models"][kind])
    for key in _RUNTIME_ENDPOINT_KEYS:
        _set_override(conn, f"runtime.endpoints.{key}", config["endpoints"][key])
    _set_override(conn, "runtime.project_url", config["project_url"])


def _endpoint_value(endpoints: dict, key: str) -> str:
    value = endpoints.get(key, "")
    return "" if value is None else str(value).strip()


def _apply_routing(conn: sqlite3.Connection, config: dict) -> None:
    """A URL escolhida entra no llm e no Comfy mesmo quando vem vazia.

    Vazio não cai de volta no outro lado: o health do serviço selecionado fecha.
    Se a URL do LLM mudar de host, sincroniza a api_key com o perfil daquele host
    (ou volta para LLM_API_KEY do .env) para não enviar chave de nuvem ao llama-server local.
    """
    placements = _active_placements(config)
    endpoints = config["endpoints"]
    llm_key = "local_llm" if placements["llm"] == "local" else "colab_llm"
    comfy_key = "local_comfyui" if placements["comfyui"] == "local" else "colab_comfyui"
    new_llm_url = _endpoint_value(endpoints, llm_key)
    prev_llm_url = str(_get_override(conn, "llm.base_url") or "").strip()
    _set_override(conn, "llm.base_url", new_llm_url)
    _set_override(conn, "image.comfyui_base_url", _endpoint_value(endpoints, comfy_key))
    from app import provider_profiles
    # Host e porta: acrescentar /v1 na mesma máquina não apaga a chave digitada.
    if (new_llm_url and prev_llm_url
            and provider_profiles._url_host(prev_llm_url) != provider_profiles._url_host(new_llm_url)):
        matched_key, _ = provider_profiles.find_api_key_for_url(conn, "llm", new_llm_url)
        if matched_key:
            _set_override(conn, "llm.api_key", matched_key)
        else:
            db.delete_setting(conn, "llm.api_key")


# O iniciador do llama-server desta máquina (do root) lê este arquivo.
NARRATOR_CONF = Path.home() / "models" / "llm" / "narrator.conf"


def local_narrator_file() -> str:
    """Nome do GGUF que o jogo pôs como narrador desta máquina. '' é o padrão do serviço."""
    try:
        for line in NARRATOR_CONF.read_text(encoding="utf-8").splitlines():
            if line.startswith("MODEL="):
                return Path(line[6:].strip()).name
    except OSError:
        pass
    return ""


def user_models(conn: sqlite3.Connection) -> dict:
    """Modelos que o usuário trouxe da busca, no mesmo formato do catálogo."""
    stored = _get_override(conn, "runtime.user_models")
    stored = stored if isinstance(stored, dict) else {}
    return {
        kind: {key: value for key, value in (stored.get(kind) or {}).items()
               if isinstance(value, dict)}
        for kind in _RUNTIME_MODEL_KINDS
    }


def save_user_model(conn: sqlite3.Connection, kind: str, model_id: str, entry: dict) -> None:
    models = user_models(conn)
    models[kind][model_id] = entry
    _set_override(conn, "runtime.user_models", models)


def delete_user_model(conn: sqlite3.Connection, kind: str, model_id: str) -> None:
    models = user_models(conn)
    models[kind].pop(model_id, None)
    _set_override(conn, "runtime.user_models", models)


# Opções que só valem para o modelo do narrador desta máquina (MoE e visão).
_NARRATOR_ONLY_FLAGS = ("-ncmoe", "--moe-cache-mib", "--image-min-tokens")


def _user_narrator_runtime(llm_group: dict, entry: dict) -> dict:
    """Como um GGUF da busca sobe no Colab: a linha de comando do narrador
    desta máquina (GPU, 5 slots com KV unificado), sem o que é só daquele
    modelo, e com o contexto que o jogo usa (`{context}`).

    Vale para toda entrada da biblioteca, nova ou antiga: as primeiras foram
    gravadas com a configuração do modelo reserva, que é de CPU e 8k.
    """
    base = next((item for item in llm_group.values()
                 if not item.get("user") and item.get("role") != "fallback"
                 and isinstance(item.get("runtime"), dict)), None)
    if base is None:
        return entry
    runtime = copy.deepcopy(base["runtime"])

    def clean(argv: list) -> list:
        out, skip = [], False
        for token in argv:
            if skip:
                skip = False
            elif token in _NARRATOR_ONLY_FLAGS:
                skip = True
            else:
                out.append(token)
        return out

    before = clean(list(runtime.get("argv_before_model") or []))
    if "-c" in before:
        before[before.index("-c") + 1] = "{context}"
    weights = next((str(art.get("filename")) for art in entry.get("artifacts") or []
                    if art.get("role") == "weights"), "")
    runtime["argv_before_model"] = before
    # O jogo chama o modelo pelo nome do arquivo; sem alias o servidor responde pelo caminho.
    runtime["argv_after_model"] = clean(list(runtime.get("argv_after_model") or [])) + (
        ["--alias", weights] if weights else [])
    return {**entry, "runtime": runtime,
            "dependencies": copy.deepcopy(base.get("dependencies") or [])}


def runtime_catalog(conn: sqlite3.Connection) -> dict:
    """Catálogo do arquivo mais a biblioteca. O id do arquivo vence em colisão."""
    catalog = _provisioning().load_catalog()
    merged = {**catalog, "models": {
        kind: dict(group) for kind, group in (catalog.get("models") or {}).items()
    }}
    for kind, group in user_models(conn).items():
        bucket = merged["models"].setdefault(kind, {})
        for model_id, entry in group.items():
            if model_id in bucket:
                continue
            bucket[model_id] = (_user_narrator_runtime(bucket, entry)
                                if kind == "llm" else entry)
    return merged


def _catalog_models(catalog: dict, kind: str) -> dict:
    models = catalog.get("models") if isinstance(catalog, dict) else None
    bucket = models.get(kind) if isinstance(models, dict) else None
    return bucket if isinstance(bucket, dict) else {}


def _require_catalog_entry(catalog: dict, kind: str, model_id: str) -> dict:
    entry = _catalog_models(catalog, kind).get(model_id)
    if not isinstance(entry, dict):
        raise GameError.bad_request(
            "validation_error", f"Modelo {kind} desconhecido: {model_id}")
    return entry


def _apply_selected_models(conn: sqlite3.Connection, config: dict, catalog: dict) -> None:
    """Aponta alias, engine e pesos; para vídeo aplica também o preset do engine."""
    llm_entry = _require_catalog_entry(catalog, "llm", config["models"]["llm"])
    image_entry = _require_catalog_entry(catalog, "image", config["models"]["image"])
    video_entry = _require_catalog_entry(catalog, "video", config["models"]["video"])
    placements = _active_placements(config)
    weights = next((str(art.get("filename")) for art in llm_entry.get("artifacts") or []
                    if art.get("role") == "weights"), "")
    in_use_here = bool(weights) and weights == local_narrator_file()
    if (placements["llm"] == "local" and str(llm_entry.get("role") or "") == "fallback"
            and not in_use_here):
        raise GameError.bad_request(
            "validation_error",
            "O modelo LLM de reserva exige placement colab ou endpoint dedicado.")
    alias = str(llm_entry.get("model_alias") or "").strip()
    if not alias:
        raise GameError.bad_request(
            "validation_error", "A entrada LLM do catálogo está sem model_alias.")
    _set_override(conn, "llm.model_alias", alias)

    engine = str(image_entry.get("engine") or "").strip().lower()
    if not engine:
        raise GameError.bad_request(
            "validation_error", "A entrada de imagem do catálogo está sem engine.")
    _set_override(conn, "image.comfyui_engine", engine)
    loras = [
        {"name": str(item["name"]), "strength": float(item.get("strength", 1.0))}
        for item in image_entry.get("loras") or []
        if isinstance(item, dict) and str(item.get("name") or "").strip()
    ]
    if loras:
        _set_override(conn, "image.comfyui_loras", loras)
    else:
        db.delete_setting(conn, "image.comfyui_loras")
    for key, block in (("image.comfyui_checkpoint", "checkpoint"),
                       ("image.comfyui_custom", "custom")):
        if engine == block and isinstance(image_entry.get(block), dict):
            _set_override(conn, key, image_entry[block])
        else:
            db.delete_setting(conn, key)
    image_src = _first_dict(image_entry, ("flux2", "quality"))
    if engine in ("checkpoint", "custom"):
        # Os blocos acima já levam tudo; o resto volta ao arquivo.
        for key in _QWEN_OVERRIDE_KEYS.values():
            db.delete_setting(conn, key)
        db.delete_setting(conn, "image.comfyui_flux2")
        db.delete_setting(conn, "image.comfyui_zimage")
    elif engine == "qwen":
        db.delete_setting(conn, "image.comfyui_flux2")
        db.delete_setting(conn, "image.comfyui_zimage")
        identity = _identity_from(image_src, _QWEN_IDENTITY)
        for field, key in _QWEN_OVERRIDE_KEYS.items():
            if field in identity:
                _set_override(conn, key, identity[field])
            else:
                db.delete_setting(conn, key)
    elif engine == "z_image_turbo":
        for key in _QWEN_OVERRIDE_KEYS.values():
            db.delete_setting(conn, key)
        db.delete_setting(conn, "image.comfyui_flux2")
        z_src = _first_dict(image_entry, ("zimage", "quality"))
        overlay = _identity_from(z_src, _ZIMAGE_IDENTITY)
        if overlay:
            _set_override(conn, "image.comfyui_zimage", overlay)
        else:
            db.delete_setting(conn, "image.comfyui_zimage")
    else:
        for key in _QWEN_OVERRIDE_KEYS.values():
            db.delete_setting(conn, key)
        db.delete_setting(conn, "image.comfyui_zimage")
        overlay = _identity_from(image_src, _FLUX2_IDENTITY)
        if overlay:
            _set_override(conn, "image.comfyui_flux2", overlay)
        else:
            db.delete_setting(conn, "image.comfyui_flux2")

    video_src = _first_dict(video_entry, ("video", "config"))
    video_overlay = _identity_from(video_src, _VIDEO_FIELDS)
    video_engine = str(
        video_entry.get("engine") or video_overlay.get("engine") or "").strip().lower()
    if not video_engine:
        raise GameError.bad_request(
            "validation_error", "A entrada de vídeo do catálogo está sem engine.")
    if video_engine == "custom":
        video_overlay["graph"] = video_entry["custom"]["graph"]
    video_overlay["engine"] = video_engine
    _set_override(conn, "image.comfyui_video", video_overlay)


def _merge_runtime_update(current: dict, update: dict) -> dict:
    merged = {
        "mode": current["mode"],
        "placements": dict(current["placements"]),
        "models": dict(current["models"]),
        "endpoints": dict(current["endpoints"]),
        "project_url": current["project_url"],
    }
    if update.get("mode"):
        merged["mode"] = update["mode"]
    for section in ("placements", "models", "endpoints"):
        patch = update.get(section)
        if not isinstance(patch, dict):
            continue
        for key, value in patch.items():
            if value is None or key not in merged[section]:
                continue
            merged[section][key] = value
    if "project_url" in update and update["project_url"] is not None:
        merged["project_url"] = update["project_url"]
    merged["placements"] = _active_placements(merged)
    return merged


def apply_runtime_update(conn: sqlite3.Connection, update: dict) -> dict:
    """Valida, grava `runtime.*` e torna endpoint e modelo efetivos na hora.

    Endpoint Colab em branco pode ficar salvo com o modo local (rascunho).
    Quando o modo ou o placement escolhe Colab, a URL efetiva é essa string,
    inclusive vazia — não permanece a URL local.
    """
    current = effective_runtime_settings(conn)
    merged = _merge_runtime_update(current, update or {})
    prov = _provisioning()
    catalog = strip_secrets(runtime_catalog(conn))
    try:
        normalized = prov.validate_runtime(merged, catalog, require_colab=False)
    except ValueError as exc:
        raise GameError.bad_request("validation_error", str(exc)) from exc
    if not isinstance(normalized, dict):
        raise GameError.bad_request("validation_error", "A configuração do runtime foi recusada.")
    config = _public_runtime(normalized, merged)
    _persist_runtime(conn, config)
    _apply_routing(conn, config)
    _apply_selected_models(conn, config, catalog)
    if config["placements"]["comfyui"] == "local":
        _remember_local_identity(conn)
    if any(config["models"][kind] != current["models"][kind] for kind in ("image", "video")):
        # Trocar o modelo aqui é pedir que o ComfyUI pinte com ele.
        _set_override(conn, "image.provider", "comfyui")
    _invalidate_llm_discovery()
    return effective_runtime_settings(conn)


def learn_gpu_vram(conn: sqlite3.Connection, hardware: dict) -> str:
    """Guarda a VRAM real da placa que o Colab entregou: vale mais que a de
    tabela (a A100 vem com 40 ou 80 GB) e a API do Colab não a informa.
    Devolve o nome da placa reconhecida."""
    from app import gpu_estimate
    gpu_name, vram_mib = str(hardware.get("gpu_name") or ""), hardware.get("vram_total_mib")
    known = next((key for key in gpu_estimate.GPUS if key in gpu_name.replace(" ", "")), "")
    if known and isinstance(vram_mib, (int, float)) and not isinstance(vram_mib, bool) and vram_mib > 0:
        learned = _get_override(conn, "colab.gpu_vram")
        learned = dict(learned) if isinstance(learned, dict) else {}
        learned[known] = round(vram_mib / 1024, 1)
        _set_override(conn, "colab.gpu_vram", learned)
        return known
    return ""


def apply_runtime_registration(conn: sqlite3.Connection, report: dict) -> dict:
    """Confere os modelos, grava o Colab e aplica a URL só no placement Colab."""
    current = effective_runtime_settings(conn)
    reported = report.get("models") if isinstance(report.get("models"), dict) else {}
    selected = current["models"]
    if any(str(reported.get(kind) or "") != str(selected.get(kind) or "")
           for kind in _RUNTIME_MODEL_KINDS):
        raise GameError.conflict(
            "model_mismatch",
            "Os modelos informados não batem com os modelos escolhidos no runtime.")
    incoming = report.get("endpoints") if isinstance(report.get("endpoints"), dict) else {}
    colab_llm = "" if incoming.get("llm") is None else str(incoming.get("llm")).strip()
    colab_comfy = "" if incoming.get("comfyui") is None else str(incoming.get("comfyui")).strip()
    hardware = scrub_public(report.get("hardware") if isinstance(report.get("hardware"), dict) else {}, conn)
    if not isinstance(hardware, dict):
        hardware = {}
    saved_models = {kind: selected[kind] for kind in _RUNTIME_MODEL_KINDS}
    from app import voice_runtime
    new_voice = voice_runtime.register(conn, incoming.get("voice"), report.get("voice_models"))
    if ({"llm": colab_llm, "comfyui": colab_comfy}
            == _get_override(conn, "runtime.registration.endpoints")
            and saved_models == _get_override(conn, "runtime.registration.models")
            and not new_voice):
        # Batimento: mesmo túnel, mesmos modelos. Só a hora muda.
        _set_override(conn, "runtime.registration.last_seen", db.utcnow())
        return effective_runtime_settings(conn)
    placements = _active_placements(current)
    if placements["llm"] == "colab" and not colab_llm:
        raise GameError.bad_request(
            "validation_error", "O endpoint LLM do Colab é obrigatório quando o placement do LLM é colab.")
    if placements["comfyui"] == "colab" and not colab_comfy:
        raise GameError.bad_request(
            "validation_error", "O endpoint ComfyUI do Colab é obrigatório quando o placement do ComfyUI é colab.")
    _set_override(conn, "runtime.registration.endpoints",
                  {"llm": colab_llm, "comfyui": colab_comfy})
    from app import notify
    learn_gpu_vram(conn, hardware)
    serving = [name for name, url, key in (("narrador", colab_llm, "llm"),
                                           ("imagem e vídeo", colab_comfy, "comfyui"))
               if url and placements[key] == "colab"]
    if new_voice and voice_runtime.selection(conn)["placement"] == "colab":
        serving.append("voz")
    if serving:
        gpu = str(hardware.get("gpu_name") or "GPU")
        notify.send(f"Colab pronto ({gpu}). O jogo já usa essa placa para "
                    f"{' e '.join(serving)}.", tags="white_check_mark", conn=conn)
    _set_override(conn, "runtime.registration.hardware", hardware)
    _set_override(conn, "runtime.registration.last_seen", db.utcnow())
    _set_override(conn, "runtime.registration.models", saved_models)
    if colab_llm:
        _set_override(conn, "runtime.endpoints.colab_llm", colab_llm)
    if colab_comfy:
        _set_override(conn, "runtime.endpoints.colab_comfyui", colab_comfy)
    if placements["llm"] == "colab":
        _set_override(conn, "llm.base_url", colab_llm)
    if placements["comfyui"] == "colab":
        _set_override(conn, "image.comfyui_base_url", colab_comfy)
    _invalidate_llm_discovery()
    return effective_runtime_settings(conn)


def strip_secrets(value: Any) -> Any:
    """Tira chaves de credencial. Não mexe em nome de modelo nem em URL."""
    if isinstance(value, dict):
        return {
            str(key): strip_secrets(item)
            for key, item in value.items()
            if str(key).strip().lower() not in _SECRET_KEYS
        }
    if isinstance(value, list):
        return [strip_secrets(item) for item in value]
    return value


def secret_values(conn: sqlite3.Connection) -> set[str]:
    """Segredos já configurados. Não entra valor curto, para não apagar texto comum."""
    found: set[str] = set()
    llm_key = effective_llm_settings(conn).get("api_key")
    image_key = effective_image_settings(conn).get("openai_api_key")
    # A chave do servidor de voz do próprio jogo vai escrita no notebook e
    # não entra aqui: só a do servidor configurado.
    voice_key = configured_voice_settings(conn).get("api_key")
    for value in (llm_key, image_key, voice_key):
        if isinstance(value, str) and len(value) >= 8:
            found.add(value)
    for name in ("AUTH_SECRET", "LLM_API_KEY", "IMAGE_API_KEY", "VOICE_API_KEY",
                 "AUTH_PASSWORD_HASH"):
        env_value = os.environ.get(name)
        if isinstance(env_value, str) and len(env_value) >= 8:
            found.add(env_value)
    return found


def scrub_public(value: Any, conn: sqlite3.Connection | None = None) -> Any:
    """Resposta e notebook saem sem chave de credencial e sem o valor dela."""
    cleaned = strip_secrets(value)
    secrets = secret_values(conn) if conn is not None else set()
    return _redact_values(cleaned, secrets)


def scrub_bytes(payload: bytes, conn: sqlite3.Connection) -> bytes:
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError:
        return payload
    for secret in secret_values(conn):
        text = text.replace(secret, "…")
    return text.encode("utf-8")


def _redact_values(value: Any, secrets: set[str]) -> Any:
    if isinstance(value, str):
        redacted = value
        for secret in secrets:
            if secret and secret in redacted:
                redacted = redacted.replace(secret, "…")
        return redacted
    if isinstance(value, dict):
        return {key: _redact_values(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_values(item, secrets) for item in value]
    return value


# ------------------------------------------------------- qualidade do jogo
# Quanto do contexto vai para memórias, resumo e cartas. A janela recente
# absorve a diferença (context_builder.recent_window_budget).
MEMORY_DEPTHS = {"standard": 1.0, "enhanced": 1.75, "max": 2.5}
IMAGE_RELEVANCE = ("standard", "high", "max")
_DEPTH_BUDGETS = ("memory_bank", "story_summary", "story_cards")
# Memória mais funda não pode comer mais que isto do contexto.
_DEPTH_SHARE = 0.4
GAME_PRESETS = {
    "efficient": {"memory_depth": "standard", "image_relevance": "standard",
                  "item_tiers": False, "item_artwork": False},
    "balanced": {"memory_depth": "enhanced", "image_relevance": "high",
                 "item_tiers": True, "item_artwork": False},
    "advanced": {"memory_depth": "max", "image_relevance": "max",
                 "item_tiers": True, "item_artwork": True},
}


def game_settings(conn: sqlite3.Connection) -> dict:
    """Memória, relevância da imagem e itens. O padrão é o mais leve."""
    depth = _get_override(conn, "game.memory_depth")
    relevance = _get_override(conn, "game.image_relevance")
    out = {
        "memory_depth": depth if depth in MEMORY_DEPTHS else "standard",
        "image_relevance": relevance if relevance in IMAGE_RELEVANCE else "standard",
        "item_tiers": _get_override(conn, "game.item_tiers") is True,
        "item_artwork": _get_override(conn, "game.item_artwork") is True,
    }
    out["preset"] = next((name for name, values in GAME_PRESETS.items() if values == out), "custom")
    # Fora dos presets: baixa arquivos da internet, então é uma escolha à parte.
    out["auto_lora"] = _get_override(conn, "game.auto_lora") is True
    return out


def apply_game_update(conn: sqlite3.Connection, update: dict) -> dict:
    """Grava um preset inteiro ou campos avulsos. Devolve o estado novo."""
    values = dict(GAME_PRESETS.get(update.get("preset") or "", {}))
    for key in ("memory_depth", "image_relevance", "item_tiers", "item_artwork"):
        if update.get(key) is not None:
            values[key] = update[key]
    if values.get("memory_depth") is not None and values["memory_depth"] not in MEMORY_DEPTHS:
        raise ValueError("memory_depth deve ser standard, enhanced ou max.")
    if values.get("image_relevance") is not None and values["image_relevance"] not in IMAGE_RELEVANCE:
        raise ValueError("image_relevance deve ser standard, high ou max.")
    for key, value in values.items():
        _set_override(conn, "game." + key, bool(value) if key.startswith("item_") else value)
    if update.get("auto_lora") is not None:
        _set_override(conn, "game.auto_lora", bool(update["auto_lora"]))
    return game_settings(conn)


def _deepen(budgets: dict, memory_bank: dict, depth: str, context_size: int) -> None:
    """Aplica a profundidade de memória aos tetos, no lugar."""
    factor = MEMORY_DEPTHS.get(depth, 1.0)
    base = sum(int(budgets.get(key, 0) or 0) for key in _DEPTH_BUDGETS)
    if factor <= 1.0 or base <= 0:
        return
    factor = max(1.0, min(factor, context_size * _DEPTH_SHARE / base))
    for key in _DEPTH_BUDGETS:
        if budgets.get(key):
            budgets[key] = int(int(budgets[key]) * factor)
    memory_bank["top_k"] = int(int(memory_bank.get("top_k", 12)) * factor)


# ---------------------------------------------------- config p/ game engine
def runtime_config(conn: sqlite3.Connection) -> dict:
    """Tudo que o context_builder/game_engine precisam (budgets, sampler, stops)."""
    cfg = load_file_settings()
    llm = effective_llm_settings(conn)
    sampler = dict(cfg.get("sampler", {}))
    sampler["max_tokens"] = llm["max_tokens"]
    sampler["temperature"] = llm["temperature"]
    sampler["top_p"] = llm["top_p"]
    sampler["min_p"] = llm["min_p"]
    sampler["repetition_penalty"] = llm["repetition_penalty"]
    sampler["presence_penalty"] = llm["presence_penalty"]
    sampler["frequency_penalty"] = llm["frequency_penalty"]
    sampler["dry_multiplier"] = llm["dry_multiplier"]
    sampler["dry_base"] = llm["dry_base"]
    sampler["dry_allowed_length"] = llm["dry_allowed_length"]
    sampler["dry_penalty_last_n"] = llm["dry_penalty_last_n"]
    sampler["retry_temperature_step"] = llm["retry_temperature_step"]
    sampler["max_retry_temperature"] = llm["max_retry_temperature"]
    budgets = dict(cfg.get("context", {}).get("budgets", {}))
    memory_bank = dict(cfg.get("memory_bank", {}))
    game = game_settings(conn)
    _deepen(budgets, memory_bank, game["memory_depth"], int(llm["context_size"]))
    return {
        "context_size": llm["context_size"],
        "budgets": budgets,
        "dynamic_scaling": dict(cfg.get("context", {}).get("dynamic_scaling", {})),
        "stop_sequences": list(cfg.get("stop_sequences", ["\n> You", "\n> you"])),
        "sampler": sampler,
        "memory_bank": memory_bank,
        "game": game,
        "embeddings": effective_embeddings_settings(conn),
        "story_cards": dict(cfg.get("story_cards", {})),
        "llm": llm,
    }


def get_stop_sequences() -> list[str]:
    return list(load_file_settings().get("stop_sequences", ["\n> You", "\n> you"]))
