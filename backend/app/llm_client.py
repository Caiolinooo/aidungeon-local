"""Cliente do servidor llama.cpp (API OpenAI-compatível) da VM.

- Descoberta de modelo: `model_alias == "auto"` → `GET {base_url}/models`,
  usa o id do primeiro modelo e cacheia por (base_url, model_alias).
  `invalidate_discovery_cache()` é chamada quando base_url/model_alias mudam
  via `PUT /api/settings/llm`.
- Roles e slots (contrato C1, docs/agents/CONTRATOS.md): cada chamada declara
  um role. `GET {base}/props` (`base` = base_url sem `/v1`) informa
  `total_slots`; com ≥ 2 slots a narrativa fica no slot 0 com
  `cache_prompt=true` e as auxiliares não usam o slot 0. Com 4 slots:
  choices → 1, chronicle/summary/assets/life → 2, image_prompt/assistant/meta → 3,
  sim_intent/turn_gate → 3, turn_check → 2. Com 5+ os três papéis de turno
  mudam (intent/gate 3, check 4); o resto do mapa de 4 permanece. Com 1 slot
  só sim_intent, turn_check e turn_gate fixam o slot 0.
  `scheduler.role_overrides[role].slot` (inteiro >= 0) fixa o slot e não chama
  /props. `role_config` copia o cfg e só substitui base_url, model_alias e
  api_key desse papel. Sem override, o mapa e o servidor principal permanecem.
  `life` (vida do mundo) sem modelo próprio usa o override e o prazo da
  `chronicle` (`ROLE_FALLBACK`).
  Auxiliares vão com `cache_prompt=false`: slot fixado + prompt cache trava o
  llama.cpp em modelos híbridos (llama.cpp #28280).
- A narrativa vem em SSE; as auxiliares em JSON (`stream=false`). Cancelar
  (`cancel`) ou estourar o prazo do role derruba o socket; o llama-server
  percebe o cliente desconectado e libera o slot (vale para os dois modos).
  Isso também é o cancelamento das auxiliares: sem stream, o socket derrubado
  faz o servidor largar a tarefa do mesmo jeito.
- Toda chamada pede a vez ao `llm_scheduler` (prioridade, uma auxiliar por
  slot, teto de auxiliares, circuit breaker). O prazo do role começa quando a
  chamada é admitida.
- Narrativa parada (G3): sem token em `scheduler.stall.first_token_s` (30 s) e
  sem `prompt_progress` em `scheduler.stall.progress_s` (15 s), o socket cai e
  a narrativa é repetida uma vez no slot de image_prompt, sem cache, tomando o
  slot de quem estiver nele. A dica em `scheduler.stall_hint_path` deixa o
  watchdog reiniciar o servidor mais cedo se o slot continuar preso.
- `disable_thinking=true` (default) → toda chamada inclui
  `chat_template_kwargs={"enable_thinking": false}`. Com `false`, só a
  narrativa pensa (Qwen3.x híbrido): ganha `reasoning_budget_tokens` próprio,
  somado ao `max_tokens`, para o raciocínio não comer a narração. Auxiliares e
  JSON seguem sem pensar: com limites curtos devolveriam content VAZIO.
- Erros: 401/403 → `LlmAuthError` ("auth_error"); falha de conexão →
  `LlmUnreachable` ("unreachable"); prazo → `LlmTimeout`; cancelada →
  `LlmCancelled`; breaker aberto → `LlmDegraded`; demais → `LlmError`.

A api_key NUNCA é escrita em logs/mensagens de erro.
"""

from __future__ import annotations

import collections
import json
import logging
import math
import re
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import httpx

from app import llm_scheduler

log = logging.getLogger("aidungeon.llm")

PROBE_TIMEOUT = 15.0

ROLES = ("narrative", "choices", "chronicle", "summary",
         "image_prompt", "assistant", "meta", "assets",
         "sim_intent", "turn_check", "turn_gate", "life")

# Papel sem modelo próprio que usa o de outro: a vida do mundo (perfis e
# crônica do dia, só em jobs) cai na crônica.
ROLE_FALLBACK = {"life": "chronicle"}

# Slot de cada auxiliar quando o servidor tem 4+ slots.
# Papéis do turno não entram: com 4 slots o check usa o 2 e intent/gate o 3;
# com 5+ o check usa o 4 e intent/gate continuam no 3 (image_prompt também,
# com prioridade menor). `assets` divide o slot 2 com chronicle/summary.
_AUX_SLOTS_4 = {"choices": 1, "chronicle": 2, "summary": 2, "assets": 2,
                "life": 2, "image_prompt": 3, "assistant": 3, "meta": 3}
_TURN_ROLES = ("sim_intent", "turn_check", "turn_gate")

# chronicle: 45 s não cabiam 2100 tokens de JSON com a placa pintando ao mesmo
# tempo (uns 28 tok/s); a crônica estourava o prazo e nada do turno era gravado.
DEFAULT_ROLE_TIMEOUTS = {"choices": 15.0, "chronicle": 150.0, "summary": 60.0,
                         "image_prompt": 45.0, "assistant": 90.0, "meta": 45.0,
                         "assets": 120.0, "sim_intent": 20.0, "life": 150.0,
                         # turn_gate: 3,5 mil tokens de entrada e uns 300 de
                         # resposta levam de 9 a 12 s sozinho. Com a crônica
                         # do turno anterior ainda gerando, a placa divide a
                         # vazão e ele passa de 15 s. Com 15 s de prazo e
                         # quatro NPCs na cena o juiz estourava sempre.
                         "turn_check": 12.0, "turn_gate": 25.0}

# Cache de descoberta: (base_url, model_alias) -> id do modelo (ou None)
_discovery_cache: dict[tuple[str, str], str | None] = {}
# Cache de slots: base_url sem sufixo /v1 -> (total_slots, expira_em).
# 0 = um slot ou falha. A falha expira logo: sem slot conhecido as auxiliares
# vão sem id_slot e podem cair no slot 0, apagando o cache da narrativa.
_slot_cache: dict[str, tuple[int, float]] = {}
_SLOT_CACHE_TTL_S = 300.0
_SLOT_FAILURE_TTL_S = 30.0

# Últimas chamadas (role, slot, tempos do llama-server) para /api/health/llm.
_recent_calls: collections.deque = collections.deque(maxlen=200)
_recent_lock = threading.Lock()


class LlmError(Exception):
    code = "error"

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class LlmUnreachable(LlmError):
    code = "unreachable"


class LlmAuthError(LlmError):
    code = "auth_error"


class LlmTimeout(LlmError):
    code = "llm_timeout"


class LlmQueueTimeout(LlmTimeout):
    """A chamada nem foi admitida pelo scheduler; não conta para o breaker."""


class LlmStalled(LlmTimeout):
    """Narrativa sem token e sem progresso de prompt."""


class LlmCancelled(LlmError):
    code = "llm_cancelled"


class LlmPreempted(LlmCancelled):
    """O fallback da narrativa tomou o slot; a auxiliar é repetida uma vez."""


class LlmDegraded(LlmError):
    code = "llm_degraded"


class StreamState:
    """O teto de tokens (`finish_reason` length) corta a frase no meio.

    `timings` guarda o bloco de tempos do llama-server da última resposta
    (prompt_n, cache_n, predicted_per_second...); `ttft_s` o tempo até o
    primeiro token; `progress` o último `prompt_progress`; `fallback` diz que
    a narrativa foi repetida fora do slot 0."""

    def __init__(self) -> None:
        self.truncated = False
        self.timings: dict = {}
        self.ttft_s: float | None = None
        self.slot: int | None = None
        self.progress: dict = {}
        self.fallback = False
        self.waited_s = 0.0


def invalidate_discovery_cache() -> None:
    _discovery_cache.clear()
    _slot_cache.clear()


def invalidate_slot_cache() -> None:
    """O llama-server reiniciou (watchdog, troca de -np): relê `total_slots`."""
    _slot_cache.clear()


def cached_discovery(base_url: str, model_alias: str) -> str | None:
    return _discovery_cache.get((base_url.rstrip("/"), model_alias))


def recent_calls(limit: int = 50) -> list[dict]:
    with _recent_lock:
        return list(_recent_calls)[-limit:]


def _percentile(values: list[float], q: float) -> float | None:
    """Nearest-rank sobre a lista já ordenada."""
    if not values:
        return None
    return values[min(len(values) - 1, max(0, math.ceil(q * len(values)) - 1))]


def narrative_stats(window: int = 20) -> dict:
    """TTFT e tok/s das últimas `window` narrativas ok e a última narrativa
    (qualquer outcome), para /api/health/llm."""
    with _recent_lock:
        calls = [dict(c) for c in _recent_calls if c["role"] == "narrative"]
    ok = [c for c in calls if c["outcome"] == "ok"][-window:]
    ttfts = sorted(c["ttft_s"] for c in ok if c["ttft_s"] is not None)
    speeds = sorted(c["predicted_per_second"] for c in ok if c["predicted_per_second"])
    last = calls[-1] if calls else None
    if last is not None:
        last["at"] = datetime.fromtimestamp(last["at"], timezone.utc).isoformat(
            timespec="seconds").replace("+00:00", "Z")
    return {
        "samples": len(ok),
        "ttft_p50_s": _percentile(ttfts, 0.50),
        "ttft_p95_s": _percentile(ttfts, 0.95),
        "tok_s_p50": _percentile(speeds, 0.50),
        "last": last,
    }


def _record_call(role: str, slot: int | None, state: StreamState,
                 started: float, outcome: str) -> None:
    timings = state.timings or {}
    entry = {
        "role": role,
        "slot": slot,
        "outcome": outcome,
        "at": time.time(),
        "total_s": round(time.monotonic() - started, 3),
        "waited_s": round(state.waited_s, 3),
        "ttft_s": round(state.ttft_s, 3) if state.ttft_s is not None else None,
        "prompt_n": timings.get("prompt_n"),
        "cache_n": timings.get("cache_n"),
        "predicted_n": timings.get("predicted_n"),
        "prompt_per_second": timings.get("prompt_per_second"),
        "predicted_per_second": timings.get("predicted_per_second"),
        "fallback": state.fallback,
    }
    with _recent_lock:
        _recent_calls.append(entry)
    if role == "narrative" or outcome != "ok":
        log.info("llm %s slot=%s %s total=%.1fs wait=%.1fs ttft=%s prompt_n=%s cache_n=%s"
                 " tok/s=%s%s",
                 role, slot, outcome, entry["total_s"], entry["waited_s"], entry["ttft_s"],
                 entry["prompt_n"], entry["cache_n"], entry["predicted_per_second"],
                 " fallback" if state.fallback else "")


# ---------------------------------------------------------------- helpers
def _is_cloud_openai(cfg: dict) -> bool:
    from app import provider_models
    return provider_models.is_cloud_openai_url(str(cfg.get("base_url") or ""))


def _is_gemini_openai(cfg: dict) -> bool:
    return "generativelanguage.googleapis.com" in str(cfg.get("base_url") or "").lower()


_NOUS_DEFAULT_TAGS = ("user=aidungeon",)


def _is_nous_openai(cfg: dict) -> bool:
    return "nousresearch.com" in str(cfg.get("base_url") or "").lower()


def _nous_fields(cfg: dict, role: str, payload: dict) -> None:
    """Tags exigidas pela Nous e, fora da narração que pensa, raciocínio desligado.

    O DeepSeek V4.x da Nous raciocina por conta própria em pedidos longos e
    gasta o max_tokens inteiro no raciocínio, devolvendo content vazio
    (medido em 9 dez 2026: 4.717 caracteres de raciocínio e nenhum de resposta).
    """
    if not _is_nous_openai(cfg):
        return
    payload["tags"] = list(_NOUS_DEFAULT_TAGS)
    if not thinks(cfg, role):
        payload["reasoning_effort"] = "none"


_OPENAI_REASONING_RE = re.compile(r"^(?:o1|o3|o4|gpt-5)(?:$|[-_.])", re.IGNORECASE)


def _is_openai_reasoning_model(cfg: dict, model: str) -> bool:
    base = str(cfg.get("base_url") or "").lower()
    if "api.openai.com" not in base and "openai.azure.com" not in base:
        return False
    clean = str(model or "").strip().rsplit("/", 1)[-1].lower()
    if not clean or "chat" in clean:
        return False
    return bool(_OPENAI_REASONING_RE.match(clean))


def _cloud_stop_sequences(stop: list[str] | None, *, limit: int = 4) -> list[str]:
    """Deduplica e limita `stop` ao teto universal de APIs OpenAI-compatíveis.

    OpenAI, Groq, xAI, Mistral e maioria dos gateways aceitam no máximo 4
    sequências; Google Gemini aceita no máximo 5. O `output_sanitizer` cobre
    eventuais marcadores excedentes no pós-processamento.
    """
    if not stop:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in stop:
        if not isinstance(item, str) or not item:
            continue
        if item not in seen:
            seen.add(item)
            out.append(item)
            if len(out) >= limit:
                break
    return out


_LLAMA_CPP_ONLY_FIELDS = frozenset({
    "return_progress",
    "cache_prompt",
    "id_slot",
    "chat_template_kwargs",
    "min_p",
    "repeat_penalty",
    "dry_multiplier",
    "dry_base",
    "dry_allowed_length",
    "dry_penalty_last_n",
    "dry_sequence_breakers",
})

_OPTIONAL_SAMPLER_FIELDS = frozenset({
    "frequency_penalty",
    "presence_penalty",
    "top_p",
    "stop",
    "temperature",
    "reasoning_effort",
})

_UNKNOWN_PARAM_MARKERS = (
    "unknown name",
    "unknown field",
    "unknown parameter",
    "unrecognized request argument",
    "unrecognized field",
    "extra inputs are not permitted",
    "unsupported parameter",
    "unsupported value",
    "is not supported",
    "not supported",
    "additional properties are not allowed",
    "cannot find field",
    "invalid_argument",
    "must not exceed",
    "cannot both be specified",
    "too many",
    "at most",
    "missing tags",
    "missing user tag",
)

_STOP_LIMIT_RE = re.compile(
    r"(?:not exceed|at most|max(?:imum)?(?: of)?|up to|limit(?: of)?)\s+(\d+)",
    re.IGNORECASE,
)


def _strip_rejected_fields(payload: dict[str, Any], error_body: str) -> tuple[dict[str, Any], list[str]] | None:
    """Remove ou ajusta campos rejeitados num HTTP 400/422 para retry automático.

    Retorna `(novo_payload, campos_alterados)` se houve saneamento aplicável,
    ou `None` quando o erro não indica parâmetro desconhecido/limite de sampler.
    """
    lower = (error_body or "").lower()
    if not any(marker in lower for marker in _UNKNOWN_PARAM_MARKERS):
        return None

    cleaned = dict(payload)
    changed: set[str] = set()

    # 0. Gateways como Nous Research exigem `tags: ["user=..."]` em modelos :free
    if ("missing tags" in lower or "missing user tag" in lower) and cleaned.get("tags") != list(_NOUS_DEFAULT_TAGS):
        cleaned["tags"] = list(_NOUS_DEFAULT_TAGS)
        changed.add("tags")

    # 1. OpenAI o1/o3/o4/gpt-5: max_tokens -> max_completion_tokens
    if "max_completion_tokens" in lower and "max_tokens" in cleaned:
        cleaned["max_completion_tokens"] = cleaned.pop("max_tokens")
        changed.add("max_tokens->max_completion_tokens")

    # 2. Limite ou rejeição de stop / stop_sequences (ex.: Gemini > 5, OpenAI > 4)
    if "stop" in cleaned and ("stop_sequences" in lower or "stop sequence" in lower):
        stops = cleaned.get("stop")
        m = _STOP_LIMIT_RE.search(error_body or "")
        limit = int(m.group(1)) if m else 4
        safe_limit = max(0, min(limit, 4))
        if isinstance(stops, list) and safe_limit > 0 and len(stops) > safe_limit:
            cleaned["stop"] = stops[:safe_limit]
            changed.add(f"stop[:{safe_limit}]")
        else:
            cleaned.pop("stop", None)
            changed.add("stop")

    # 3. Proxies Anthropic/Bedrock: temperature e top_p mutuamente exclusivos
    if "cannot both be specified" in lower and "temperature" in cleaned and "top_p" in cleaned:
        cleaned.pop("top_p", None)
        changed.add("top_p")

    # 4. Campos opcionais ou extensões llama.cpp citados pelo nome no corpo do erro
    strippable = _LLAMA_CPP_ONLY_FIELDS | _OPTIONAL_SAMPLER_FIELDS
    matched_llama = False
    for key in list(cleaned.keys()):
        if key not in strippable:
            continue
        if re.search(rf"(?<![a-zA-Z0-9_]){re.escape(key)}(?![a-zA-Z0-9_])", error_body):
            cleaned.pop(key, None)
            changed.add(key)
            if key in _LLAMA_CPP_ONLY_FIELDS:
                matched_llama = True

    # Se algum campo llama.cpp foi rejeitado (ou erro genérico de extra fields),
    # limpa todas as extensões llama.cpp de uma vez para evitar múltiplos 400s.
    if matched_llama or not changed:
        for key in list(cleaned.keys()):
            if key in _LLAMA_CPP_ONLY_FIELDS:
                cleaned.pop(key, None)
                changed.add(key)

    if not changed:
        return None
    return cleaned, sorted(changed)


def _headers(cfg: dict) -> dict[str, str]:
    headers = {"Accept": "application/json"}
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    if "openrouter.ai" in str(cfg.get("base_url") or "").lower():
        headers["X-Title"] = "AI Dungeon Local"
    return headers


def _make_client(cfg: dict, transport: httpx.BaseTransport | None,
                 timeout: float) -> httpx.Client:
    t = httpx.Timeout(timeout, connect=min(10.0, timeout))
    kwargs: dict[str, Any] = {"timeout": t, "trust_env": False}
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.Client(**kwargs)


def probe_models(cfg: dict, transport: httpx.BaseTransport | None = None) -> list[dict]:
    """GET {base_url}/models em tempo real. Levanta LlmError subclasses."""
    base = cfg["base_url"].rstrip("/")
    timeout = min(float(cfg.get("timeout_seconds", 180)), PROBE_TIMEOUT)
    try:
        with _make_client(cfg, transport, timeout) as client:
            resp = client.get(f"{base}/models", headers=_headers(cfg))
    except httpx.TransportError as exc:
        raise LlmUnreachable(f"IA fora do ar: {type(exc).__name__}") from exc
    if resp.status_code in (401, 403):
        raise LlmAuthError(f"auth_error: HTTP {resp.status_code} em /models")
    if resp.status_code != 200:
        raise LlmError(f"HTTP {resp.status_code} em /models: {resp.text[:200]}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise LlmError("resposta de /models não é JSON") from exc
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    models = data.get("data") if isinstance(data, dict) else None
    if not isinstance(models, list):
        raise LlmError("resposta de /models sem lista 'data'")
    return models


def resolve_model(cfg: dict, transport: httpx.BaseTransport | None = None) -> str | None:
    """Modelo usado na geração: alias explícito ou descoberta cacheada."""
    alias = (cfg.get("model_alias") or "auto").strip()
    if alias and alias != "auto":
        return alias
    base = cfg["base_url"].rstrip("/")
    key = (base, "auto")
    if key not in _discovery_cache:
        models = probe_models(cfg, transport)
        _discovery_cache[key] = models[0].get("id") if models else None
    return _discovery_cache[key]


def _model_matches_alias(model: dict, alias: str) -> bool:
    """llama.cpp pode anunciar o id como caminho absoluto e o alias como nome."""
    wanted = Path(str(alias)).name
    values = [model.get("id"), model.get("model")]
    aliases = model.get("aliases")
    if isinstance(aliases, list):
        values.extend(aliases)
    for value in values:
        if not value:
            continue
        if str(value) == alias or Path(str(value)).name == wanted:
            return True
    return False


def health(cfg: dict, transport: httpx.BaseTransport | None = None) -> dict:
    """Sonda /models em tempo real → schema LlmHealth (sempre devolve dict)."""
    base = cfg["base_url"].rstrip("/")
    alias = cfg.get("model_alias") or "auto"
    result = {
        "status": "ok",
        "provider": cfg.get("provider", "llamacpp"),
        "base_url": cfg.get("base_url"),
        "model_alias": alias,
        "model_discovered": None,
        "model_loaded": False,
        "details": None,
    }
    try:
        models = probe_models(cfg, transport)
    except LlmError as exc:
        result["status"] = exc.code
        result["details"] = exc.message
        return result
    except Exception as exc:  # defesa extra — health nunca derruba a API
        result["status"] = "error"
        result["details"] = f"{type(exc).__name__}: {exc}"
        return result

    result["model_loaded"] = len(models) > 0
    if alias == "auto":
        discovered = models[0].get("id") if models else None
        _discovery_cache[(base, "auto")] = discovered
        result["model_discovered"] = discovered
        if discovered is None:
            result["status"] = "degraded"
            result["details"] = "servidor respondeu, mas nenhum modelo carregado"
    else:
        result["model_discovered"] = alias
        if not models:
            result["status"] = "degraded"
            result["details"] = "servidor respondeu, mas nenhum modelo carregado"
        elif not any(_model_matches_alias(m, alias) for m in models):
            result["status"] = "degraded"
            result["details"] = f"alias '{alias}' não consta em /models"
    return result


# ---------------------------------------------------------------- slots
def _props_base(cfg: dict) -> str:
    """base_url sem barra final e sem o sufixo `/v1` (só esse sufixo)."""
    return cfg["base_url"].rstrip("/").removesuffix("/v1")


def server_slot_count(cfg: dict, transport: httpx.BaseTransport | None = None) -> int:
    """GET {base}/props → `total_slots`.

    Qualquer falha (exceção, HTTP ≠ 200, corpo não-JSON, valor ilegível)
    cacheia e devolve 0. A chave do cache é o base_url já normalizado.
    Provedores OpenAI em nuvem não expõem /props e retornam 0 sem chamada extra.
    """
    if _is_cloud_openai(cfg):
        return 0
    base = _props_base(cfg)
    now = time.monotonic()
    cached = _slot_cache.get(base)
    if cached is not None and cached[1] > now:
        return cached[0]
    timeout = min(float(cfg.get("timeout_seconds", 180)), PROBE_TIMEOUT)
    count = 0
    ok = False
    try:
        with _make_client(cfg, transport, timeout) as client:
            resp = client.get(f"{base}/props", headers=_headers(cfg))
        if resp.status_code == 200:
            data = resp.json()
            count = int(data.get("total_slots") or 0)
            ok = True
    except Exception:
        count = 0
    ttl = _SLOT_CACHE_TTL_S if ok else _SLOT_FAILURE_TTL_S
    _slot_cache[base] = (count, now + ttl)
    return count


def _forget_slots(cfg: dict) -> None:
    """Relê `total_slots` na próxima chamada. O servidor pode ter voltado com
    menos slots, e um `id_slot` que não existe fica na fila do llama-server
    até o prazo."""
    _slot_cache.pop(_props_base(cfg), None)


def normalize_role(role: str | None) -> str:
    if role == "aux" or not role:
        return "assistant"
    if role not in ROLES:
        raise ValueError(f"Papel de LLM desconhecido: {role}")
    return role


def _turn_slot(role: str, total: int) -> int | None:
    """Slot de sim_intent, turn_check e turn_gate.

    Total desconhecido (0) não fixa slot. 1 → 0. 2 → 1. 3 → check 1 e
    intent/gate 2. 4 → check 2 e intent/gate 3. 5+ → check 4 e intent/gate 3.
    """
    if total < 1:
        return None
    if total == 1:
        return 0
    if total == 2:
        return 1
    if role == "turn_check":
        if total == 3:
            return 1
        if total == 4:
            return 2
        return 4
    if total == 3:
        return 2
    return 3


def _role_slot_for_total(role: str, total: int) -> int | None:
    if role in _TURN_ROLES:
        return _turn_slot(role, total)
    if total < 2:
        return None
    if role == "narrative":
        return 0
    if total >= 4:
        return _AUX_SLOTS_4[role]
    if total == 3:
        return 1 if role == "choices" else 2
    return 1


def _own_override(cfg: dict, role: str) -> dict | None:
    raw = cfg.get("scheduler") if isinstance(cfg, dict) else None
    if not isinstance(raw, dict):
        return None
    overrides = raw.get("role_overrides")
    if not isinstance(overrides, dict):
        return None
    spec = overrides.get(role)
    return spec if isinstance(spec, dict) else None


def _role_override(cfg: dict, role: str) -> dict | None:
    """Override do role. Sem modelo próprio (base_url/model_alias), o papel de
    `ROLE_FALLBACK` empresta o dele; o slot próprio só vale no mesmo servidor."""
    spec = _own_override(cfg, role)
    parent = ROLE_FALLBACK.get(role)
    if parent is None or (spec and (_override_text(spec, "base_url")
                                    or _override_text(spec, "model_alias"))):
        return spec
    inherited = _own_override(cfg, parent)
    if inherited is None:
        return spec
    merged = dict(inherited)
    if spec and "slot" in spec and not _override_text(inherited, "base_url"):
        merged["slot"] = spec["slot"]
    return merged


def _override_text(spec: dict, key: str) -> str | None:
    value = spec.get(key)
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or not text.isascii() or not text.isprintable():
        return None
    return text


def _override_slot(cfg: dict, role: str) -> int | None:
    """Slot pinado no override, ou None para cair no mapa e no /props."""
    spec = _role_override(cfg, role)
    if spec is None or "slot" not in spec:
        return None
    value = spec.get("slot")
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


def role_config(cfg: dict, role: str) -> dict:
    """Cópia rasa de cfg com base_url, model_alias e api_key do override do role.

    Sem override, os valores copiados são os do cfg. O slot não é copiado para
    o topo: `slot_for` lê `scheduler.role_overrides` e, com slot explícito,
    não consulta /props.
    """
    role = normalize_role(role)
    out = dict(cfg) if isinstance(cfg, dict) else {}
    spec = _role_override(out, role)
    if spec is None:
        return out
    for key in ("base_url", "model_alias", "api_key"):
        text = _override_text(spec, key)
        if text is not None:
            out[key] = text
    return out


def slot_for(cfg: dict, role: str,
             transport: httpx.BaseTransport | None = None) -> int | None:
    """Slot fixo do role, ou None (o servidor escolhe).

    Slot explícito no override daquele role volta direto, sem GET /props.
    Sem o campo, o mapa C1 consulta /props como antes.
    """
    role = normalize_role(role)
    pinned = _override_slot(cfg, role)
    if pinned is not None:
        return pinned
    return _role_slot_for_total(role, server_slot_count(cfg, transport))


def slot_roles(cfg: dict, transport: httpx.BaseTransport | None = None) -> dict:
    """`total_slots` do servidor e o slot de cada role (None: o servidor escolhe)."""
    total = server_slot_count(cfg, transport)
    return {"total": total,
            "roles": {role: _role_slot_for_total(role, total) for role in ROLES}}


def probe_slot_roles(cfg: dict, transport: httpx.BaseTransport | None = None) -> dict:
    """Sonda estrita para health: 401/403 nunca vira falso positivo."""
    if _is_cloud_openai(cfg):
        return {"total": None, "roles": {},
                "details": "provedor externo (API OpenAI); slots gerenciados na nuvem"}
    base = _props_base(cfg)
    timeout = min(float(cfg.get("timeout_seconds", 180)), PROBE_TIMEOUT)
    try:
        with _make_client(cfg, transport, timeout) as client:
            resp = client.get(f"{base}/props", headers=_headers(cfg))
    except httpx.TransportError as exc:
        raise LlmUnreachable(f"Sonda de slots sem resposta: {type(exc).__name__}") from exc
    if resp.status_code in (401, 403):
        raise LlmAuthError(f"auth_error: HTTP {resp.status_code} em /props")
    if resp.status_code == 404:
        return {"total": None, "roles": {},
                "details": "servidor não expõe /props; slots automáticos"}
    if resp.status_code != 200:
        raise LlmError(f"HTTP {resp.status_code} em /props")
    try:
        total = int(resp.json().get("total_slots") or 0)
    except (ValueError, TypeError, AttributeError) as exc:
        raise LlmError("resposta inválida em /props") from exc
    if total < 0:
        raise LlmError("total_slots negativo em /props")
    _slot_cache[base] = (total, time.monotonic() + _SLOT_CACHE_TTL_S)
    return {"total": total,
            "roles": {role: _role_slot_for_total(role, total) for role in ROLES}}


def role_timeout(cfg: dict, role: str) -> float:
    """Prazo total (s) de uma auxiliar: `cfg.role_timeouts` ou o padrão C1."""
    role = normalize_role(role)
    overrides = cfg.get("role_timeouts") or {}
    if role not in overrides and ROLE_FALLBACK.get(role) in overrides:
        role = ROLE_FALLBACK[role]
    try:
        value = float(overrides.get(role, DEFAULT_ROLE_TIMEOUTS.get(role, 60.0)))
    except (TypeError, ValueError):
        value = DEFAULT_ROLE_TIMEOUTS.get(role, 60.0)
    return max(1.0, value)


def scaled_timeout(cfg: dict, role: str, max_tokens: int, *,
                   tokens_per_s: float = 12.0, overhead_s: float = 30.0) -> float:
    """Prazo de uma saída longa (rascunho de cenário): o do role ou o tempo de
    gerar `max_tokens` com folga, o que for maior."""
    return max(role_timeout(cfg, role), max_tokens / tokens_per_s + overhead_s)


def _cache_prompt(cfg: dict, role: str) -> bool:
    if role == "narrative":
        return True
    return bool(cfg.get("aux_cache_prompt", False))


# --------------------------------------------------------------- scheduler
def _scheduler_cfg(cfg: dict) -> dict:
    raw = cfg.get("scheduler")
    return raw if isinstance(raw, dict) else {}


def _acquire(cfg: dict, role: str, slot: int | None, cancel: threading.Event | None,
             max_wait: float | None, state: StreamState) -> llm_scheduler.Ticket:
    """Vez no scheduler; erros dele viram os do contrato C1. A espera que
    estoura também vai para `recent_calls`."""
    started = time.monotonic()
    limits = llm_scheduler.Limits.from_settings(_scheduler_cfg(cfg))
    try:
        ticket = llm_scheduler.acquire(role, slot, cancel=cancel, max_wait=max_wait,
                                       limits=limits)
    except llm_scheduler.SchedulerError as exc:
        state.waited_s = time.monotonic() - started
        if isinstance(exc, llm_scheduler.Degraded):
            error: LlmError = LlmDegraded(str(exc))
            outcome = "degraded"
        elif isinstance(exc, llm_scheduler.Cancelled):
            error, outcome = LlmCancelled(str(exc)), "cancelled"
        else:
            error, outcome = LlmQueueTimeout(str(exc)), "queue_timeout"
        _record_call(role, slot, state, started, outcome)
        raise error from None
    state.waited_s = ticket.waited_s
    return ticket


def _stall_limits(cfg: dict) -> tuple[float, float] | None:
    """(sem token, sem progresso) em segundos; None desliga o fallback."""
    stall = _scheduler_cfg(cfg).get("stall")
    stall = stall if isinstance(stall, dict) else {}
    if stall.get("enabled", True) is False:
        return None
    try:
        first_token_s = float(stall.get("first_token_s", 30.0))
        progress_s = float(stall.get("progress_s", 15.0))
    except (TypeError, ValueError):
        return 30.0, 15.0
    if first_token_s <= 0 or progress_s <= 0:
        return None
    return first_token_s, progress_s


def _fallback_slot(cfg: dict, transport: httpx.BaseTransport | None) -> int | None:
    """Slot do image_prompt (3 com 4+ slots); None com menos de 2 slots."""
    return slot_for(cfg, "image_prompt", transport)


def _write_stall_hint(cfg: dict, slot: int | None) -> None:
    """Dica para o slot_watchdog: o app viu o slot parado e largou a conexão."""
    raw = str(_scheduler_cfg(cfg).get("stall_hint_path") or "").strip()
    if not raw or slot is None:
        return
    path = Path(raw)
    now = time.time()
    hint = {
        "ts": now,
        "at": datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds"),
        "slot": slot,
        "reason": "narrative_stalled",
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(hint), encoding="utf-8")
        tmp.chmod(0o644)
        tmp.replace(path)
    except OSError as exc:
        log.warning("não gravou a dica de slot parado em %s: %s", path, exc)


# ------------------------------------------------------------ cancelamento
def _stream_socket(stream: Any) -> socket.socket | None:
    if stream is None:
        return None
    try:
        sock = stream.get_extra_info("socket")
    except Exception:
        return None
    return sock if isinstance(sock, socket.socket) else None


class _CallGuard:
    """Vigia `cancel`, a preempção do scheduler, o prazo e (na narrativa) a
    parada sem token nem progresso. Ao disparar, derruba o socket (shutdown):
    a leitura bloqueada acorda na hora e o llama-server solta o slot.

    O socket vem do trace `connection.connect_tcp.complete`: sem stream o
    llama-server só manda os headers no fim da geração, então esperar a
    resposta para pegar o socket deixaria o cancelamento sem efeito."""

    def __init__(self, cancel: threading.Event | None, deadline: float | None, *,
                 preempt: threading.Event | None = None,
                 stall: tuple[float, float] | None = None):
        self.cancel = cancel
        self.preempt = preempt
        self.deadline = deadline
        self.stall = stall
        self.reason: str | None = None
        self.started = time.monotonic()
        self.last_progress = self.started
        self.got_token = False
        self._sock: socket.socket | None = None
        self._done = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if (self.cancel is None and self.deadline is None and self.preempt is None
                and self.stall is None):
            return
        self._thread = threading.Thread(target=self._run, name="llm-call-guard",
                                        daemon=True)
        self._thread.start()

    def token(self) -> None:
        self.got_token = True

    def progress(self) -> None:
        self.last_progress = time.monotonic()

    def attach(self, sock: socket.socket | None) -> None:
        if sock is None:
            return
        self._sock = sock
        if self.reason:
            self._shutdown()

    def trace(self, event: str, info: dict) -> None:
        if event == "connection.connect_tcp.complete":
            self.attach(_stream_socket(info.get("return_value")))

    def _run(self) -> None:
        while not self._done.wait(0.1):
            if self._expired():
                self._shutdown()
                return

    def _expired(self) -> bool:
        if self.reason:
            return True
        now = time.monotonic()
        if self.cancel is not None and self.cancel.is_set():
            self.reason = "cancel"
        elif self.preempt is not None and self.preempt.is_set():
            self.reason = "preempt"
        elif self.deadline is not None and now >= self.deadline:
            self.reason = "timeout"
        elif self._stalled(now):
            self.reason = "stall"
        return self.reason is not None

    def _stalled(self, now: float) -> bool:
        if self.stall is None or self.got_token:
            return False
        first_token_s, progress_s = self.stall
        return now - self.started >= first_token_s and now - self.last_progress >= progress_s

    def _shutdown(self) -> None:
        sock = self._sock
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def check(self) -> None:
        if self._expired():
            raise self.error()

    def error(self) -> LlmError:
        if self.reason == "cancel":
            return LlmCancelled("Chamada à IA cancelada.")
        if self.reason == "preempt":
            return LlmPreempted("Chamada à IA interrompida para dar vez à narrativa.")
        if self.reason == "stall":
            return LlmStalled("A narrativa parou: sem token e sem avanço no prompt.")
        return LlmTimeout("A IA demorou demais para responder.")

    def stop(self) -> None:
        self._done.set()


# ---------------------------------------------------------------- geração
# Raciocínio da narrativa com o pensamento ligado: ~15-20 s a 35-57 tok/s.
THINKING_BUDGET_TOKENS = 768


def thinks(cfg: dict, role: str) -> bool:
    """Só a narrativa pensa, e só com llm.disable_thinking desligado."""
    return not cfg.get("disable_thinking", True) and role == "narrative"


def _thinking_fields(cfg: dict, role: str, payload: dict) -> None:
    if thinks(cfg, role):
        payload["reasoning_budget_tokens"] = THINKING_BUDGET_TOKENS
        payload["max_tokens"] = int(payload.get("max_tokens") or 0) + THINKING_BUDGET_TOKENS
    else:
        payload["chat_template_kwargs"] = {"enable_thinking": False}


def build_chat_payload(cfg: dict, messages: list[dict], *, sampler: dict,
                       stop: list[str], model: str,
                       transport: httpx.BaseTransport | None = None,
                       role: str = "narrative") -> dict:
    """Payload de /chat/completions (inclui o flag anti-thinking do Qwen3.x no llama.cpp)."""
    role = normalize_role(role)
    if _is_cloud_openai(cfg):
        reasoning = _is_openai_reasoning_model(cfg, model)
        max_tok = int(sampler.get("max_tokens", 300))
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": True,
        }
        if reasoning:
            payload["max_completion_tokens"] = max_tok
        else:
            payload["temperature"] = sampler.get("temperature", 0.85)
            payload["top_p"] = sampler.get("top_p", 1.0)
            payload["max_tokens"] = max_tok
            if not _is_gemini_openai(cfg):
                payload["presence_penalty"] = sampler.get("presence_penalty", 0.15)
                payload["frequency_penalty"] = sampler.get("frequency_penalty", 0.10)
            cloud_stops = _cloud_stop_sequences(stop, limit=4)
            if cloud_stops:
                payload["stop"] = cloud_stops
        _nous_fields(cfg, role, payload)
        return payload

    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": sampler.get("temperature", 0.85),
        "top_p": sampler.get("top_p", 1.0),
        "min_p": sampler.get("min_p", 0.08),
        # llama.cpp ignora "repetition_penalty" (nome HF); a chave efetiva é "repeat_penalty"
        "repeat_penalty": sampler.get("repetition_penalty", 1.02),
        "presence_penalty": sampler.get("presence_penalty", 0.15),
        "frequency_penalty": sampler.get("frequency_penalty", 0.10),
        "dry_multiplier": sampler.get("dry_multiplier", 0.8),
        "dry_base": sampler.get("dry_base", 1.75),
        "dry_allowed_length": int(sampler.get("dry_allowed_length", 2)),
        "dry_penalty_last_n": _dry_window(cfg, sampler),
        "dry_sequence_breakers": list(sampler.get("dry_sequence_breakers", ["\n", ":", "\"", "*"])),
        "max_tokens": int(sampler.get("max_tokens", 300)),
        "stop": list(stop),
        "cache_prompt": _cache_prompt(cfg, role),
    }
    slot = slot_for(cfg, role, transport)
    if slot is not None:
        payload["id_slot"] = slot
    _thinking_fields(cfg, role, payload)
    return payload


def _dry_window(cfg: dict, sampler: dict) -> int:
    """`dry_penalty_last_n` que o servidor aceita.

    -1 queria dizer "o contexto inteiro", mas o llama.cpp upstream (b12296)
    recusa valor negativo com HTTP 400 e o turno inteiro falhava: produção
    tinha -1 gravado nas configurações. Negativo vira o tamanho do contexto.
    """
    try:
        value = int(sampler.get("dry_penalty_last_n", -1))
    except (TypeError, ValueError):
        value = -1
    if value >= 0:
        return value
    try:
        return max(0, int(cfg.get("context_size") or 0)) or 4096
    except (TypeError, ValueError):
        return 4096


_RATE_LIMIT_BACKOFFS = (1.5, 3.0, 5.0)


def _rate_limit_delay(resp: httpx.Response, attempt: int, guard: _CallGuard) -> float | None:
    """Calcula espera de backoff para HTTP 429/503 respeitando Retry-After e deadline."""
    raw_retry = (resp.headers.get("retry-after") or "").strip()
    delay: float | None = None
    if raw_retry:
        try:
            delay = float(raw_retry)
        except ValueError:
            delay = None
    if delay is None:
        idx = min(attempt, len(_RATE_LIMIT_BACKOFFS) - 1)
        delay = _RATE_LIMIT_BACKOFFS[idx]
    delay = max(0.0, min(delay, 8.0))
    if guard.deadline is not None:
        remaining = guard.deadline - time.monotonic()
        if remaining <= delay + 1.5:
            return None
    return delay


def _sleep_guarded(delay: float, guard: _CallGuard) -> None:
    if delay <= 0:
        guard.check()
        return
    until = time.monotonic() + delay
    while True:
        guard.check()
        left = until - time.monotonic()
        if left <= 0:
            return
        time.sleep(min(0.1, left))


def _iter_content(cfg: dict, payload: dict, *, transport: httpx.BaseTransport | None,
                  read_timeout: float, guard: _CallGuard,
                  state: StreamState) -> Iterator[str]:
    """POST /chat/completions e devolve o conteúdo pedaço a pedaço.

    Aceita SSE (stream) e JSON (servidor ou mock que ignora `stream`)."""
    base = cfg["base_url"].rstrip("/")
    started = time.monotonic()
    saw_content = False
    saw_reasoning = False
    finished = False
    current_payload = payload
    cloud = _is_cloud_openai(cfg)
    try:
        with _make_client(cfg, transport, read_timeout) as client:
            for attempt in range(4):
                with client.stream("POST", f"{base}/chat/completions",
                                   json=current_payload, headers=_headers(cfg),
                                   extensions={"trace": guard.trace}) as resp:
                    guard.attach(_stream_socket(resp.extensions.get("network_stream")))
                    if resp.status_code in (401, 403):
                        resp.read()
                        raise LlmAuthError(f"auth_error: HTTP {resp.status_code} em /chat/completions")
                    if (resp.status_code == 429 or (resp.status_code == 503 and cloud)) and attempt < 3:
                        resp.read()
                        delay = _rate_limit_delay(resp, attempt, guard)
                        if delay is not None:
                            log.warning(
                                "HTTP %s em /chat/completions; aguardando %.1fs antes de tentar novamente (%d/3)",
                                resp.status_code, delay, attempt + 1,
                            )
                            _sleep_guarded(delay, guard)
                            continue
                    if resp.status_code in (400, 422) and attempt < 3:
                        resp.read()
                        sanitized = _strip_rejected_fields(current_payload, resp.text)
                        if sanitized is not None:
                            current_payload, removed = sanitized
                            log.warning(
                                "HTTP %s em /chat/completions por campo rejeitado (%s); "
                                "repetindo sem esses campos",
                                resp.status_code,
                                ", ".join(removed),
                            )
                            continue
                        raise LlmError(f"HTTP {resp.status_code} em /chat/completions:"
                                       f" {resp.text[:300]}")
                    if resp.status_code != 200:
                        resp.read()
                        raise LlmError(f"HTTP {resp.status_code} em /chat/completions:"
                                       f" {resp.text[:300]}")
                    ctype = resp.headers.get("content-type", "")
                    if "event-stream" not in ctype:
                        resp.read()
                        guard.check()
                        try:
                            data = resp.json()
                            msg = (data.get("choices") or [{}])[0].get("message") or {}
                        except (ValueError, IndexError, AttributeError) as exc:
                            raise LlmError("resposta de /chat/completions inválida "
                                           "(sem choices[0].message)") from exc
                        if isinstance(data.get("timings"), dict):
                            state.timings = data["timings"]
                        choice = (data.get("choices") or [{}])[0]
                        if choice.get("finish_reason") in ("length", "max_tokens"):
                            state.truncated = True
                        finished = True
                        content = msg.get("content") or ""
                        if content:
                            state.ttft_s = time.monotonic() - started
                            guard.token()
                            yield content
                            return
                        if msg.get("reasoning_content"):
                            saw_reasoning = True
                    else:
                        for line in resp.iter_lines():
                            guard.check()
                            if not line or not line.startswith("data:"):
                                continue
                            data = line[len("data:"):].strip()
                            if data == "[DONE]":
                                finished = True
                                break
                            try:
                                chunk = json.loads(data)
                            except ValueError:
                                continue
                            if isinstance(chunk.get("timings"), dict):
                                state.timings = chunk["timings"]
                            if isinstance(chunk.get("prompt_progress"), dict):
                                state.progress = chunk["prompt_progress"]
                                guard.progress()
                            for choice in chunk.get("choices") or []:
                                delta = choice.get("delta") or {}
                                token = delta.get("content")
                                if token:
                                    if not saw_content:
                                        state.ttft_s = time.monotonic() - started
                                    saw_content = True
                                    guard.token()
                                    yield token
                                elif delta.get("reasoning_content"):
                                    saw_reasoning = True
                                    # Pensando não é parado: conta como progresso.
                                    guard.progress()
                                if choice.get("finish_reason"):
                                    finished = True
                                if choice.get("finish_reason") in ("length", "max_tokens"):
                                    state.truncated = True
                        if not finished and guard.reason:
                            # Socket derrubado pelo guard: o corpo pode ter terminado
                            # "limpo", mas a resposta está incompleta.
                            raise guard.error()
                    break
    except httpx.TimeoutException as exc:
        if guard.reason:
            raise guard.error() from exc
        raise LlmTimeout(f"A IA demorou demais para responder: {type(exc).__name__}") from exc
    except httpx.TransportError as exc:
        if guard.reason:
            raise guard.error() from exc
        _forget_slots(cfg)
        raise LlmUnreachable(f"IA fora do ar: {type(exc).__name__}") from exc

    if not saw_content and saw_reasoning:
        # Fallback defensivo: Qwen3.x respondeu só com reasoning_content —
        # quase certeza de chat_template_kwargs.enable_thinking não aplicado.
        log.warning("LLM devolveu content vazio com reasoning_content presente; "
                    "verifique llm.disable_thinking (chat_template_kwargs.enable_thinking)")
        raise LlmError("config_error: content vazio, o modelo só raciocinou e não escreveu "
                       "a resposta; desligue o pensamento (llm.disable_thinking) ou aumente "
                       "o limite de tokens")


def _stream_attempt(cfg: dict, payload: dict, *, role: str,
                    transport: httpx.BaseTransport | None, read_timeout: float,
                    deadline: float | None, cancel: threading.Event | None,
                    preempt: threading.Event | None,
                    stall: tuple[float, float] | None,
                    state: StreamState) -> Iterator[str]:
    """Uma tentativa em stream. Devolve o outcome; "stalled" só quando nenhum
    token saiu (depois do primeiro token, parada vira timeout)."""
    guard = _CallGuard(cancel, deadline, preempt=preempt, stall=stall)
    guard.start()
    started = time.monotonic()
    outcome = "error"
    yielded = False
    try:
        for token in _iter_content(cfg, payload, transport=transport,
                                   read_timeout=read_timeout, guard=guard, state=state):
            yielded = True
            yield token
        outcome = "ok"
    except LlmStalled:
        if yielded:
            outcome = "timeout"
            raise LlmTimeout("A IA parou de escrever depois do primeiro token.") from None
        outcome = "stalled"
    except GeneratorExit:
        outcome = "aborted"
        raise
    except LlmCancelled:
        outcome = "cancelled"
        raise
    except LlmTimeout:
        outcome = "timeout"
        _forget_slots(cfg)
        raise
    finally:
        guard.stop()
        _record_call(role, state.slot, state, started, outcome)
    return outcome


def _narrative_fallback(cfg: dict, payload: dict, *, role: str,
                        transport: httpx.BaseTransport | None, read_timeout: float,
                        deadline: float | None, cancel: threading.Event | None,
                        stall: tuple[float, float] | None,
                        state: StreamState) -> Iterator[str]:
    """Slot da narrativa parado: repete uma vez no slot do image_prompt, sem
    cache, tomando o slot de quem estiver nele."""
    stuck = state.slot
    _write_stall_hint(cfg, stuck)
    slot = _fallback_slot(cfg, transport)
    if slot is None or slot == stuck:
        raise LlmStalled("A narrativa parou e não há slot de reserva.")
    llm_scheduler.note_outcome("stalled")
    log.warning("narrativa parada no slot %s; repetindo no slot %s sem cache", stuck, slot)
    retry = dict(payload, id_slot=slot, cache_prompt=False)
    state.slot = slot
    state.fallback = True
    state.timings = {}
    state.ttft_s = None
    state.progress = {}
    with llm_scheduler.preempt(slot):
        outcome = yield from _stream_attempt(
            cfg, retry, role=role, transport=transport, read_timeout=read_timeout,
            deadline=deadline, cancel=cancel, preempt=None, stall=stall, state=state)
    if outcome == "stalled":
        raise LlmStalled("A narrativa parou também no slot de reserva.")
    return outcome


def stream_chat_completion(cfg: dict, messages: list[dict], *, sampler: dict,
                           stop: list[str],
                           transport: httpx.BaseTransport | None = None,
                           state: StreamState | None = None,
                           role: str = "narrative",
                           cancel: threading.Event | None = None,
                           timeout_s: float | None = None) -> Iterator[str]:
    """Stream de tokens via SSE. Levanta LlmError e subclasses.

    A narrativa nunca espera na fila do scheduler e pede `return_progress`:
    parada sem token nem progresso, é repetida uma vez fora do slot 0."""
    role = normalize_role(role)
    # Modelo próprio daquela função, quando há (Configurações > Modelos por função).
    cfg = role_config(cfg, role)
    state = state if state is not None else StreamState()
    model = resolve_model(cfg, transport)
    if not model:
        raise LlmError("nenhum modelo descoberto em /models (model_alias=auto)")
    payload = build_chat_payload(cfg, messages, sampler=sampler, stop=stop, model=model,
                                 transport=transport, role=role)
    stall = None if _is_cloud_openai(cfg) else (_stall_limits(cfg) if role == "narrative" else None)
    if stall is not None:
        payload["return_progress"] = True
    state.slot = payload.get("id_slot")
    read_timeout = float(cfg.get("timeout_seconds", 180))
    ticket = _acquire(cfg, role, state.slot, cancel,
                      float(timeout_s) if timeout_s else role_timeout(cfg, role), state)
    deadline = time.monotonic() + timeout_s if timeout_s else None
    outcome = "error"
    try:
        outcome = yield from _stream_attempt(
            cfg, payload, role=role, transport=transport, read_timeout=read_timeout,
            deadline=deadline, cancel=cancel, preempt=ticket.preempt, stall=stall,
            state=state)
        if outcome == "stalled":
            outcome = "error"
            outcome = yield from _narrative_fallback(
                cfg, payload, role=role, transport=transport, read_timeout=read_timeout,
                deadline=deadline, cancel=cancel, stall=stall, state=state)
    except GeneratorExit:
        outcome = "aborted"
        raise
    except LlmCancelled:
        outcome = "cancelled"
        raise
    except LlmTimeout:
        outcome = "timeout"
        raise
    finally:
        llm_scheduler.release(ticket, outcome)


def chat_completion(cfg: dict, messages: list[dict], *, role: str = "assistant",
                    timeout_s: float | None = None,
                    cancel: threading.Event | None = None,
                    temperature: float = 0.3,
                    max_tokens: int = 200, stop: list[str] | None = None,
                    transport: httpx.BaseTransport | None = None,
                    state: StreamState | None = None,
                    response_format: dict | None = None) -> str:
    """Chamada auxiliar: devolve o texto inteiro (stripped).

    Slot e `cache_prompt` seguem o role (C1). `timeout_s` (padrão: prazo do
    role) limita a espera na fila e, depois, a chamada; `cancel` aborta a
    qualquer momento. Preemptada pelo fallback da narrativa, é repetida uma
    vez. Levanta LlmError e subclasses.
    """
    role = normalize_role(role)
    cfg = role_config(cfg, role)
    if cancel is None:
        cancel = getattr(transport, "llm_cancel", None)
    state = state if state is not None else StreamState()
    model = resolve_model(cfg, transport)
    if not model:
        raise LlmError("nenhum modelo descoberto em /models (model_alias=auto)")
    cloud = _is_cloud_openai(cfg)
    reasoning = cloud and _is_openai_reasoning_model(cfg, model)
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": False,
    }
    if reasoning:
        payload["max_completion_tokens"] = int(max_tokens)
    else:
        payload["temperature"] = temperature
        payload["max_tokens"] = int(max_tokens)
    if cloud:
        if not reasoning:
            cloud_stops = _cloud_stop_sequences(stop, limit=4)
            if cloud_stops:
                payload["stop"] = cloud_stops
        _nous_fields(cfg, role, payload)
        slot = None
    else:
        payload["stop"] = list(stop or [])
        payload["cache_prompt"] = _cache_prompt(cfg, role)
        slot = slot_for(cfg, role, transport)
        if slot is not None:
            payload["id_slot"] = slot
        # JSON estruturado nunca pensa: o raciocínio comeria a resposta.
        if response_format is not None:
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        else:
            _thinking_fields(cfg, role, payload)
    if response_format is not None:
        payload["response_format"] = response_format
    state.slot = slot

    total = float(timeout_s) if timeout_s else role_timeout(cfg, role)
    try:
        return _complete_once(cfg, payload, role=role, slot=slot, total=total,
                              cancel=cancel, transport=transport, state=state)
    except LlmPreempted:
        log.info("llm %s preemptada no slot %s; repetindo uma vez", role, slot)
    except LlmError as exc:
        if response_format is None or ("HTTP 400" not in exc.message and "HTTP 422" not in exc.message):
            raise
        log.warning("llm %s rejeitou JSON schema; repetindo sem response_format", role)
        payload.pop("response_format", None)
        return _complete_once(cfg, payload, role=role, slot=slot, total=total,
                              cancel=cancel, transport=transport, state=state)
    state.timings = {}
    state.ttft_s = None
    return _complete_once(cfg, payload, role=role, slot=slot, total=total,
                          cancel=cancel, transport=transport, state=state)


def _complete_once(cfg: dict, payload: dict, *, role: str, slot: int | None,
                   total: float, cancel: threading.Event | None,
                   transport: httpx.BaseTransport | None, state: StreamState) -> str:
    """Uma tentativa: espera a vez (até `total`) e tem `total` depois dela."""
    ticket = _acquire(cfg, role, slot, cancel, total, state)
    guard = _CallGuard(cancel, time.monotonic() + total, preempt=ticket.preempt)
    guard.start()
    started = time.monotonic()
    outcome = "error"
    parts: list[str] = []
    try:
        for piece in _iter_content(cfg, payload, transport=transport,
                                   read_timeout=total + 1.0, guard=guard, state=state):
            parts.append(piece)
        outcome = "ok"
    except LlmPreempted:
        outcome = "preempted"
        raise
    except LlmCancelled:
        outcome = "cancelled"
        raise
    except LlmTimeout:
        outcome = "timeout"
        _forget_slots(cfg)
        raise
    finally:
        guard.stop()
        llm_scheduler.release(ticket, outcome)
        _record_call(role, slot, state, started, outcome)
    return "".join(parts).strip()
