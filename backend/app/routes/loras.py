"""LoRA de estilo escolhido pela IA para um mundo (cenário) ou uma aventura.

- GET  /loras/auto?adventure_id=… | scenario_id=…  → estado da escolha
- POST /loras/auto {adventure_id | scenario_id}    → dispara a escolha (202)
- GET  /loras/library                              → o que o jogo já baixou

A escolha roda em segundo plano (app/lora_scout.py): lê o mundo, procura nos
LoRAs desta máquina e, se nenhum serve, baixa um do CivitAI.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app import access, auth, db, lora_scout, model_library, settings_store
from app.errors import GameError
from app.routes.adventures import _managed_adventure
from app.sim import state as sim_state, world

router = APIRouter()


class AutoBody(BaseModel):
    adventure_id: str | None = Field(default=None, max_length=64)
    scenario_id: str | None = Field(default=None, max_length=64)


def _target(conn, user: str, adventure_id: str | None, scenario_id: str | None) -> tuple[str, str, list]:
    """(tipo, id, LoRAs atuais). Só o dono ou o admin mexe no estilo de um mundo."""
    if bool(adventure_id) == bool(scenario_id):
        raise GameError.bad_request("validation_error", "informe adventure_id ou scenario_id")
    if adventure_id:
        adventure = _managed_adventure(conn, adventure_id, user)
        return "adventure", adventure_id, world.loras(sim_state.load(adventure))
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    if not access.can_manage(user, scenario["owner"]):
        raise GameError(403, "forbidden", "só o dono ou o admin troca o estilo deste mundo")
    try:
        current = world.clean_loras((scenario.get("world_config") or {}).get("image_loras") or [])
    except ValueError:
        current = []
    return "scenario", scenario_id, current


def _response(conn, kind: str, target_id: str, current: list) -> dict:
    cfg = settings_store.effective_image_settings(conn)
    bases = lora_scout.bases_for(cfg)
    return {
        **lora_scout.status(conn, kind, target_id),
        "loras": current,
        "supported": bool(bases) and model_library.comfy_root(conn) is not None,
        "engine": str(cfg.get("comfyui_engine") or ""),
        "automatic": bool(settings_store.game_settings(conn)["auto_lora"]),
    }


@router.get("/loras/auto")
def get_auto(adventure_id: str | None = Query(default=None, max_length=64),
             scenario_id: str | None = Query(default=None, max_length=64),
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        kind, target_id, current = _target(conn, info.user, adventure_id, scenario_id)
        return _response(conn, kind, target_id, current)


@router.post("/loras/auto", status_code=202)
def post_auto(body: AutoBody, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        kind, target_id, current = _target(conn, info.user, body.adventure_id, body.scenario_id)
        response = _response(conn, kind, target_id, current)
    if not response["supported"]:
        raise GameError(422, "lora_unsupported",
                        "O motor de imagem em uso não tem LoRA automático nesta máquina.")
    return {**response, **lora_scout.start(kind, target_id)}


@router.get("/loras/library")
def get_library(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """LoRAs que o jogo baixou sozinho, com a página de origem de cada um."""
    with db.session() as conn:
        data = lora_scout.library(conn)
    rows = [{"file": name, "title": meta.get("title") or name, "base": meta.get("base") or "",
             "page_url": meta.get("page_url") or "", "source": meta.get("source") or "",
             "mb": round(int(meta.get("bytes") or 0) / 1024 / 1024)}
            for name, meta in data.items() if isinstance(meta, dict)]
    return {"loras": rows, "budget_mb": lora_scout.budget_mb(),
            "max_files": lora_scout.LIBRARY_MAX_FILES}
