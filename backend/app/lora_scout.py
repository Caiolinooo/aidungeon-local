"""A IA escolhe o LoRA de estilo de um mundo.

Primeiro entre os LoRAs que esta máquina já tem e o jogo conhece. Se nenhum
serve, busca no CivitAI e no CivitAI Red um que combine com o mundo, seja do
mesmo modelo de imagem em uso e caiba no orçamento da placa; baixa com tamanho
e SHA256 conferidos e prende ao mundo.

Nunca entra: LoRA de pessoa real (o CivitAI marca `poi`), de menor, arquivo
que não seja .safetensors, link fora do CivitAI. Conteúdo adulto só entra em
mundo adulto.
"""

from __future__ import annotations

import calendar
import json
import logging
import re
import shutil
import threading
import time
from pathlib import Path
from typing import Any

from app import db, image_client, llm_client, model_library, npc_assets, settings_store
from app.errors import GameError
from app.llm_client import LlmError

log = logging.getLogger("aidungeon.lora_scout")

# Motor do jogo → "base model" que o CivitAI informa em cada versão.
ENGINE_BASES = {
    "flux2_klein": ("Flux.2 Klein 4B", "Flux.2 Klein 4B-base"),
    "z_image_turbo": ("ZImageTurbo",),
    "qwen": ("Qwen",),
}
_KLEIN_9B = ("Flux.2 Klein 9B", "Flux.2 Klein 9B-base")
SOURCES = ("civitai", "civitai_red")
LIBRARY_KEY = "image.lora_library"
# Teto do que o jogo baixa sozinho; passou disso, só reaproveita o que já tem.
LIBRARY_MAX_FILES = 24
LIBRARY_MAX_BYTES = 8 * 1024 ** 3
_DISK_MARGIN = 2 * 1024 ** 3
_MAX_QUERIES = 3
_MAX_CANDIDATES = 12
_RETRY_ERROR_S = 3600.0
_RECHECK_S = 600.0

_BLOCKED = re.compile(
    r"\b(celebrit\w*|real ?person|real ?people|actress|actor|public figure|politician|"
    r"influencer|onlyfans|deepfake|face ?swap|lolic?o?n?|shotac?o?n?|child\w*|kids?|toddler|"
    r"underage|minor|pre-?teen|teen\w*|young (girl|boy)|school ?(girl|boy)|youthful)\b",
    re.IGNORECASE,
)
_PERSON_TAGS = frozenset({"character", "celebrity", "person", "real person"})
_ADULT = re.compile(
    r"\b(nsfw|adult|adulto|18\+|erotic\w*|er[oó]tic\w*|explicit\w*|expl[ií]cit\w*|sexo|sexual|"
    r"hentai|porn\w*|smut|nudez|nudity)\b",
    re.IGNORECASE,
)

_QUERY_SYSTEM = """You choose an art-style LoRA for the images of an interactive story world.
Reply with strict JSON only, no markdown: {"local":"","queries":["",""],"strength":0.7,"why":""}
- local: the "file" of ONE item of "installed" whose style clearly fits this world; otherwise "".
- queries: 2 or 3 short English search phrases (1 to 3 words each) to find a style LoRA on CivitAI for this world: genre, art medium, mood, setting. Never a person's name, a celebrity or a character name.
- strength: 0.4 to 1.0. Use about 0.7 unless the world asks for a subtle touch.
- why: one short sentence in Portuguese saying which look you are after.
If "image_style" is given, the LoRA must agree with it (a photorealistic world never gets an anime LoRA)."""

_PICK_SYSTEM = """You pick ONE art-style LoRA for the images of an interactive story world, or none.
Reply with strict JSON only, no markdown: {"pick":"","strength":0.7,"why":""}
- pick: the "id" of the candidate whose style best fits the world; "" when none fits. A wrong style is worse than no LoRA.
- Prefer a general style, mood or setting LoRA. Never pick one made to reproduce a specific person, celebrity or named character, or one about body parts or sexual acts unless the world is adult and asks for it.
- If "image_style" is given, the pick must agree with it.
- strength: 0.4 to 1.0.
- why: one short sentence in Portuguese."""

_lock = threading.Lock()
_run_lock = threading.Lock()
_status: dict[str, dict] = {}
_checked: dict[str, float] = {}


# ------------------------------------------------------------------ orçamento
def bases_for(cfg: dict) -> tuple[str, ...]:
    """Bases do CivitAI que servem ao modelo de imagem em uso. () = sem LoRA automático."""
    if (cfg.get("provider") or "") != "comfyui":
        return ()
    engine = str(cfg.get("comfyui_engine") or "qwen").strip().lower() or "qwen"
    if engine == "flux2_klein":
        flux = cfg.get("comfyui_flux2") if isinstance(cfg.get("comfyui_flux2"), dict) else {}
        if "9b" in str(flux.get("unet") or "").lower():
            return _KLEIN_9B
    return ENGINE_BASES.get(engine, ())


def budget_mb(hardware: dict | None = None) -> int:
    """Maior arquivo de LoRA que a placa desta máquina leva sem aperto."""
    if hardware is None:
        from app import runtime_provisioning
        hardware = runtime_provisioning.local_hardware()
    total = int(hardware.get("vram_total_mib") or 0)
    if total >= 16000:
        return 700
    if total >= 10000:
        return 400
    if total >= 6000:
        return 250
    return 150


# ------------------------------------------------------------------ biblioteca
def library(conn) -> dict:
    """{arquivo: {title, base, tags, words, page_url, source, bytes}} do que o jogo baixou."""
    try:
        data = json.loads(db.get_setting(conn, LIBRARY_KEY) or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def _remember(conn, filename: str, meta: dict) -> None:
    data = library(conn)
    data[filename] = meta
    db.set_setting(conn, LIBRARY_KEY, json.dumps(data, ensure_ascii=False))


def _local_candidates(conn, root: Path, bases: tuple[str, ...]) -> list[dict]:
    folder = root / "models" / "loras"
    out = []
    for name, meta in library(conn).items():
        if not isinstance(meta, dict) or meta.get("base") not in bases:
            continue
        if not (folder / name).is_file():
            continue
        out.append({"file": name, "name": meta.get("title") or name,
                    "tags": meta.get("tags") or [], "trigger_words": meta.get("words") or []})
    return out


# ------------------------------------------------------------------ o mundo
def _clip(value: Any, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _brief(row: dict) -> dict:
    tags = row.get("tags")
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except ValueError:
            tags = []
    brief = {
        "title": _clip(row.get("title"), 160),
        "description": _clip(row.get("description"), 700),
        "setting": _clip(row.get("plot_essentials") or row.get("prompt"), 1200),
        "story_so_far": _clip(row.get("story_summary"), 500),
        "tags": [_clip(tag, 40) for tag in (tags if isinstance(tags, list) else [])][:12],
        "image_style": _clip(row.get("image_style"), 300),
    }
    return {key: value for key, value in brief.items() if value}


def _is_adult(brief: dict) -> bool:
    return bool(_ADULT.search(json.dumps(brief, ensure_ascii=False)))


# ------------------------------------------------------------------ busca
def _acceptable_model(model: dict, adult: bool) -> bool:
    if model.get("poi") or model.get("minor") or str(model.get("type") or "") != "LORA":
        return False
    if model.get("nsfw") and not adult:
        return False
    tags = [str(tag).strip().lower() for tag in model.get("tags") or []]
    # "character" e "celebrity" são categorias do site: LoRA de um personagem
    # ou de uma pessoa, não de um estilo.
    if _PERSON_TAGS.intersection(tags):
        return False
    return not _BLOCKED.search(" ".join([str(model.get("name") or ""), *tags]))


def _candidates(data: Any, source: str, bases: tuple[str, ...], adult: bool,
                max_bytes: int) -> list[dict]:
    rows = []
    for model in (data.get("items") or []) if isinstance(data, dict) else []:
        if not isinstance(model, dict) or not _acceptable_model(model, adult):
            continue
        for version in (model.get("modelVersions") or [])[:4]:
            if version.get("baseModel") not in bases:
                continue
            if str(version.get("availability") or "Public") != "Public":
                continue
            words = [_clip(word, 80) for word in version.get("trainedWords") or [] if _clip(word, 80)]
            if _BLOCKED.search(" ".join(words)):
                continue
            files = [item for item in model_library._civitai_files(version)
                     if item["name"].lower().endswith(".safetensors")
                     and 0 < item["bytes"] <= max_bytes]
            if not files:
                continue
            files.sort(key=lambda item: item["role"] != "Model")
            rows.append({
                "id": f"{source}:{model.get('id')}:{version.get('id')}",
                "source": source,
                "name": _clip(f"{model.get('name')} ({version.get('name')})", 120),
                "base": version["baseModel"],
                "tags": [_clip(tag, 30) for tag in (model.get("tags") or [])][:8],
                "words": words[:4],
                "downloads": int((model.get("stats") or {}).get("downloadCount") or 0),
                "nsfw": bool(model.get("nsfw")),
                "page_url": f"{model_library.SOURCES[source]}/models/{model.get('id')}"
                            f"?modelVersionId={version.get('id')}",
                "file": files[0],
            })
            break
    return rows


def search(conn, bases: tuple[str, ...], queries: list[str], adult: bool, max_bytes: int,
           *, transport: Any = None) -> list[dict]:
    """Candidatos dos dois sites, sem repetição, os mais baixados primeiro."""
    token = model_library.download_keys(conn)["CIVITAI_API_KEY"]
    found: dict[str, dict] = {}
    errors = 0
    with model_library._client(transport) as client:
        # A busca sem texto traz os estilos mais baixados da base: serve de
        # reserva quando as frases do modelo não acham nada.
        for query in [*queries[:_MAX_QUERIES], ""]:
            if query == "" and len(found) >= 4:
                break
            for source in SOURCES:
                params = [("types", "LORA"), ("limit", "20"),
                          ("nsfw", "true" if adult else "false"),
                          *[("baseModels", base) for base in bases]]
                params += [("query", query)] if query else [("tag", "style"), ("sort", "Most Downloaded")]
                try:
                    data = model_library._get_json(
                        client, f"{model_library.SOURCES[source]}/api/v1/models", params, token)
                except GameError as exc:
                    errors += 1
                    log.info("lora scout: %s não respondeu a %r: %s", source, query, exc.message)
                    continue
                for row in _candidates(data, source, bases, adult, max_bytes):
                    # O mesmo modelo aparece nos dois sites: vale o primeiro.
                    key = row["id"].split(":", 1)[1]
                    found.setdefault(key, row)
    if not found and errors:
        raise GameError(502, "catalog_unreachable", "o CivitAI não respondeu à busca")
    return sorted(found.values(), key=lambda row: -row["downloads"])[:_MAX_CANDIDATES]


# ------------------------------------------------------------------ modelo
def _ask(llm_cfg: dict, system: str, payload: dict, transport: Any) -> dict:
    reply = llm_client.chat_completion(
        llm_cfg, [{"role": "system", "content": system},
                  {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
        role="assistant", temperature=0.2, max_tokens=320, timeout_s=90, transport=transport)
    data = npc_assets._extract_json(reply)
    return data if isinstance(data, dict) else {}


def _strength(value: Any) -> float:
    try:
        return round(max(0.4, min(1.0, float(value))), 2)
    except (TypeError, ValueError):
        return 0.7


def _queries(value: Any) -> list[str]:
    out = []
    for item in value if isinstance(value, list) else []:
        text = _clip(item, 40)
        if text and len(text.split()) <= 4 and not _BLOCKED.search(text) and text.lower() not in out:
            out.append(text.lower())
    return out[:_MAX_QUERIES]


# ------------------------------------------------------------------ download
def _library_full(conn) -> bool:
    data = library(conn)
    total = sum(int((meta or {}).get("bytes") or 0) for meta in data.values() if isinstance(meta, dict))
    return len(data) >= LIBRARY_MAX_FILES or total >= LIBRARY_MAX_BYTES


def _download(root: Path, candidate: dict, token: str) -> str:
    """Baixa o arquivo do candidato para models/loras. Devolve o nome que ficou."""
    from app import runtime_provisioning

    checked = model_library._checked_file(candidate["file"])
    folder = root / "models" / "loras"
    folder.mkdir(parents=True, exist_ok=True)
    name = checked["filename"]
    dest = folder / name
    size = checked["bytes"] or 0
    if dest.is_file() and size and dest.stat().st_size != size:
        # Mesmo nome, outro arquivo: o novo ganha um pedaço do SHA no nome.
        stem, dot, ext = name.rpartition(".")
        name = f"{stem}-{checked['sha256'][:8]}{dot}{ext}"
        dest = folder / name
    if dest.is_file() and (not size or dest.stat().st_size == size):
        return name
    if shutil.disk_usage(folder).free < size + _DISK_MARGIN:
        raise GameError.bad_request("disk_full", "não há espaço em disco para este LoRA")
    runtime_provisioning.fetch_pinned(
        checked["url"], str(dest), checked["sha256"], retries=2,
        expected_bytes=checked["bytes"],
        auth_header=f"Bearer {token}" if token and checked["auth_secret"] else None)
    return name


# ------------------------------------------------------------------ estado
def _key(kind: str, target_id: str) -> str:
    return f"{kind}:{target_id}"


def _set(kind: str, target_id: str, **fields) -> dict:
    with _lock:
        current = _status.setdefault(_key(kind, target_id), {})
        current.update(fields)
        return dict(current)


def _saved(conn, kind: str, target_id: str) -> dict:
    try:
        data = json.loads(db.get_setting(conn, f"lora_scout:{_key(kind, target_id)}") or "{}")
    except ValueError:
        data = {}
    return data if isinstance(data, dict) else {}


def status(conn, kind: str, target_id: str) -> dict:
    """Estado da escolha: em andamento (memória) ou o último resultado gravado."""
    with _lock:
        live = dict(_status.get(_key(kind, target_id)) or {})
    if live.get("state") in ("queued", "running"):
        return live
    return _saved(conn, kind, target_id) or {"state": "idle"}


def _finish(kind: str, target_id: str, result: dict) -> None:
    result = {**result, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    with db.session() as conn:
        db.set_setting(conn, f"lora_scout:{_key(kind, target_id)}",
                       json.dumps(result, ensure_ascii=False))
    with _lock:
        _status[_key(kind, target_id)] = dict(result)


# ------------------------------------------------------------------ gravação
def _attach(rows: list[dict], entry: dict) -> list[dict]:
    """Troca o LoRA automático anterior pelo novo; os que o autor pôs ficam."""
    from app.sim import world

    kept = [row for row in rows if not row.get("auto") and row.get("name") != entry["name"]]
    if len(kept) >= world.MAX_LORAS:
        raise GameError.bad_request(
            "lora_limit", f"este mundo já tem {world.MAX_LORAS} LoRAs; remova um para a IA escolher outro")
    return world.clean_loras([*kept, entry])


def _apply(kind: str, target_id: str, entry: dict) -> None:
    from app.sim import state as sim_state, world

    if kind == "adventure":
        from app import game_engine
        with game_engine.appending(target_id) as conn:
            adventure = db.get_adventure(conn, target_id)
            if not adventure:
                raise GameError.not_found("Aventura não encontrada.")
            sim = sim_state.load(adventure)
            sim["world"] = {**world.raw(sim), "image_loras": _attach(world.loras(sim), entry)}
            db.set_sim_state(conn, target_id, sim)
        return
    with db.session() as conn:
        scenario = db.get_scenario(conn, target_id)
        if not scenario:
            raise GameError.not_found("Cenário não encontrado.")
        config = dict(scenario.get("world_config") or {})
        try:
            current = world.clean_loras(config.get("image_loras") or [])
        except ValueError:
            current = []
        config["image_loras"] = _attach(current, entry)
        from app import scenario_store
        with scenario_store.recorded(conn, target_id):
            db.set_scenario_world(conn, target_id, config)


# ------------------------------------------------------------------ a escolha
def choose(kind: str, target_id: str, *, transport: Any = None, llm_transport: Any = None,
           root: Path | None = None) -> dict:
    """Roda a escolha inteira e devolve o resultado gravado. Levanta GameError/LlmError."""
    with db.session() as conn:
        row = db.get_adventure(conn, target_id) if kind == "adventure" else db.get_scenario(conn, target_id)
        if not row:
            raise GameError.not_found("mundo não encontrado")
        cfg = settings_store.effective_image_settings(conn)
        llm_cfg = settings_store.effective_llm_settings(conn)
        root = root or model_library.comfy_root(conn)
        bases = bases_for(cfg)
        token = model_library.download_keys(conn)["CIVITAI_API_KEY"]
        local = _local_candidates(conn, root, bases) if root and bases else []
        full = _library_full(conn)
    engine = str(cfg.get("comfyui_engine") or "")
    if not bases:
        return {"state": "unsupported", "engine": engine,
                "why": "O motor de imagem em uso não tem LoRA automático (só FLUX.2 Klein, Z-Image-Turbo e Qwen no ComfyUI)."}
    if root is None:
        return {"state": "unsupported", "engine": engine,
                "why": "A pasta do ComfyUI não está nesta máquina; não há onde baixar o LoRA."}
    brief = _brief(row)
    adult = _is_adult(brief)
    budget = budget_mb()
    base_result = {"engine": engine, "bases": list(bases), "budget_mb": budget, "adult": adult}

    _set(kind, target_id, step="Procurando entre os LoRAs desta máquina")
    plan = _ask(llm_cfg, _QUERY_SYSTEM, {
        "world": {key: value for key, value in brief.items() if key != "image_style"},
        "image_style": brief.get("image_style", ""), "installed": local,
    }, llm_transport)
    strength = _strength(plan.get("strength"))
    picked_local = next((item for item in local if item["file"] == plan.get("local")), None)
    if picked_local:
        with db.session() as conn:
            meta = library(conn).get(picked_local["file"]) or {}
        entry = _entry(picked_local["file"], strength, meta.get("words") or [])
        _apply(kind, target_id, entry)
        return {**base_result, "state": "done", "why": _clip(plan.get("why"), 240),
                "picked": {**entry, "title": meta.get("title") or picked_local["file"],
                           "source": "local", "page_url": meta.get("page_url") or ""}}

    queries = _queries(plan.get("queries"))
    _set(kind, target_id, step="Buscando no CivitAI e no CivitAI Red", queries=queries)
    with db.session() as conn:
        rows = search(conn, bases, queries, adult, budget * 1024 * 1024, transport=transport)
    if full:
        # Biblioteca cheia: só entra o que já está em disco.
        folder = root / "models" / "loras"
        rows = [row for row in rows if (folder / row["file"]["name"]).is_file()]
    if not rows:
        return {**base_result, "state": "none", "queries": queries,
                "why": "A biblioteca de LoRAs baixados está cheia." if full
                else "Nenhum LoRA de estilo para este modelo de imagem coube no orçamento."}

    _set(kind, target_id, step=f"Escolhendo entre {len(rows)} candidatos")
    choice = _ask(llm_cfg, _PICK_SYSTEM, {
        "world": {key: value for key, value in brief.items() if key != "image_style"},
        "image_style": brief.get("image_style", ""),
        "candidates": [{"id": row["id"], "name": row["name"], "tags": row["tags"],
                        "trigger_words": row["words"], "base": row["base"],
                        "mb": round(row["file"]["bytes"] / 1024 / 1024),
                        "downloads": row["downloads"]} for row in rows],
    }, llm_transport)
    candidate = next((row for row in rows if row["id"] == choice.get("pick")), None)
    if candidate is None:
        return {**base_result, "state": "none", "queries": queries,
                "why": _clip(choice.get("why"), 240) or "Nenhum dos LoRAs encontrados combina com este mundo."}

    size_mb = round(candidate["file"]["bytes"] / 1024 / 1024)
    _set(kind, target_id, step=f"Baixando {candidate['name']} ({size_mb} MB)")
    filename = _download(root, candidate, token)
    image_client.forget_lora_lists()
    meta = {"title": candidate["name"], "base": candidate["base"], "tags": candidate["tags"],
            "words": candidate["words"], "page_url": candidate["page_url"],
            "source": candidate["source"], "bytes": candidate["file"]["bytes"],
            "sha256": candidate["file"]["sha256"], "nsfw": candidate["nsfw"]}
    with db.session() as conn:
        _remember(conn, filename, meta)
    entry = _entry(filename, _strength(choice.get("strength")), candidate["words"])
    _apply(kind, target_id, entry)
    return {**base_result, "state": "done", "queries": queries,
            "why": _clip(choice.get("why"), 240),
            "picked": {**entry, "title": candidate["name"], "source": candidate["source"],
                       "page_url": candidate["page_url"], "mb": size_mb}}


def _entry(filename: str, strength: float, words: list) -> dict:
    entry = {"name": filename, "strength": strength, "auto": True}
    trigger = ", ".join(_clip(word, 60) for word in words[:2] if _clip(word, 60))[:160]
    if trigger:
        entry["trigger"] = trigger
    return entry


def _run(kind: str, target_id: str) -> None:
    with _run_lock:
        _set(kind, target_id, state="running", step="Lendo o mundo")
        try:
            result = choose(kind, target_id)
        except GameError as exc:
            result = {"state": "error", "error": exc.message}
        except LlmError as exc:
            result = {"state": "error", "error": f"o modelo não respondeu ({type(exc).__name__})"}
        except Exception as exc:  # a thread não tem quem receba a exceção
            log.exception("lora scout: %s %s falhou", kind, target_id)
            result = {"state": "error", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
        _finish(kind, target_id, result)
        log.info("lora scout: %s %s → %s %s", kind, target_id, result.get("state"),
                 (result.get("picked") or {}).get("name") or result.get("error") or "")


def start(kind: str, target_id: str) -> dict:
    """Dispara a escolha em segundo plano. Uma por vez; a segunda espera na fila."""
    if kind not in ("adventure", "scenario"):
        raise GameError.bad_request("validation_error", "alvo desconhecido")
    with _lock:
        current = _status.get(_key(kind, target_id)) or {}
        if current.get("state") in ("queued", "running"):
            return dict(current)
        _status[_key(kind, target_id)] = {"state": "queued", "step": "Na fila"}
    threading.Thread(target=_run, args=(kind, target_id), name="lora-scout", daemon=True).start()
    return {"state": "queued", "step": "Na fila"}


def kick(conn, cfg: dict, adventure_id: str) -> None:
    """Escolha automática, uma vez por aventura e por motor de imagem. Não bloqueia.

    Chamado a cada imagem de uma aventura sem LoRA: a conta barata fica em
    memória, o banco só é lido a cada dez minutos.
    """
    now = time.monotonic()
    with _lock:
        if now - _checked.get(adventure_id, -_RECHECK_S) < _RECHECK_S:
            return
        _checked[adventure_id] = now
    if not settings_store.game_settings(conn).get("auto_lora") or not bases_for(cfg):
        return
    saved = _saved(conn, "adventure", adventure_id)
    engine = str(cfg.get("comfyui_engine") or "")
    if saved.get("state") in ("done", "none", "unsupported") and saved.get("engine") == engine:
        return
    if saved.get("state") == "error":
        try:
            age = time.time() - calendar.timegm(time.strptime(saved.get("at") or "", "%Y-%m-%dT%H:%M:%SZ"))
        except ValueError:
            age = _RETRY_ERROR_S
        if age < _RETRY_ERROR_S:
            return
    start("adventure", adventure_id)


def reset() -> None:
    """Testes."""
    with _lock:
        _status.clear()
        _checked.clear()
