"""App FastAPI — AI Dungeon Local (contrato: docs/openapi.yaml).

- Auth Bearer obrigatória em TODAS as rotas /api, exceto POST /api/auth/login
  (app/auth.py; credenciais via .env — fail closed, nunca aberto, se ausentes).
- CORS: origins de config/settings.json → cors_origins (domínio Vercel entra lá).
- Erros no schema `Error`: {"error": {"code", "message"}}.
- Banco SQLite inicializado no startup (backend/schema.sql).
- Estáticos da SPA (fora de /api) são PÚBLICOS — a página de login precisa carregar.

Rodar a partir de backend/:  uvicorn app.main:app --port 8000
"""

from __future__ import annotations

import logging
import signal
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import auth as auth_core
from app import access, db, events, jobs, settings_store, users
from app.sim import runtime as sim_runtime
from app.auth import require_auth
from app.errors import GameError
from app.routes import (actions, adventure_scripts, adventures, assistant, cards, choices,
                        consistency as consistency_routes,
                        generation, health, images, import_export, jobs as jobs_routes,
                        memory, scenarios, scene as scene_routes, settings, ui_profile,
                        voice, runtimes)
from app.routes import auth as auth_routes
from app.routes import character_catalog as character_catalog_routes
from app.routes import coop as coop_routes
from app.routes import events as events_routes
from app.routes import likeness as likeness_routes
from app.routes import models as models_routes
from app.routes import rulesets as rulesets_routes
from app.routes import sim as sim_routes
from app.routes import publications as publication_routes
from app.routes import mods as mods_routes
from app.routes import studio as studio_routes
from app.routes import loras as loras_routes
from app.routes import world_map as world_map_routes
from app.routes import users as users_routes
from app.routes import community as community_routes
from app.routes import ask as ask_routes
from app.routes import achievements as achievements_routes
from app.routes import home as home_routes
from app import startup_tasks
from app.routes import media_library as media_routes

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger(__name__)


def _drain_events_on_term() -> None:
    """No SIGTERM, fecha os streams de eventos antes de o uvicorn esperar por eles.

    O handler só dispara uma thread: `events.drain` pega locks, e um handler de
    sinal roda no meio da thread principal, que pode estar com um deles.
    """
    try:
        previous = signal.getsignal(signal.SIGTERM)
        if not callable(previous):
            return

        def handler(signum, frame):
            threading.Thread(target=events.drain, name="events-drain", daemon=True).start()
            previous(signum, frame)

        signal.signal(signal.SIGTERM, handler)
    except ValueError:
        # Fora da thread principal (TestClient): não há sinal para tratar.
        pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    _drain_events_on_term()
    cfg = auth_core.auth_config()
    if cfg is not None:
        with db.session() as conn:
            users.ensure_seed(conn, cfg)
    startup_tasks.run(cfg)
    if auth_core.auth_config() is None:
        log.warning(
            "AUTH NÃO CONFIGURADA — defina AUTH_USER, AUTH_PASSWORD_HASH e AUTH_SECRET "
            "no .env da raiz. Fail closed: rotas /api respondem 401 e "
            "POST /api/auth/login responde 503."
        )
    jobs.start_worker(app)
    sim_runtime.start_worker(app)
    try:
        yield
    finally:
        sim_runtime.stop_worker(app)
        jobs.stop_worker(app)


app = FastAPI(title="AI Dungeon Local — API", version="0.4.0", lifespan=lifespan)

# CORS: lista vem de config/settings.json (cors_origins) — adicionar lá o
# domínio da Vercel quando o frontend for publicado.
_cors_origins = settings_store.load_file_settings().get("cors_origins") or [
    "http://127.0.0.1:8000", "http://localhost:8000", "http://localhost:5173",
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(_cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ------------------------------------------------------- exception handlers
@app.exception_handler(GameError)
def game_error_handler(request: Request, exc: GameError) -> JSONResponse:
    error = {"code": exc.code, "message": exc.message}
    if exc.hint:
        error["hint"] = exc.hint
    return JSONResponse(status_code=exc.status, content={"error": error})


# O que o pydantic diz em inglês, na língua do jogador. Tipo fora da lista
# fica com o texto original.
_VALIDATION_TEXT = {
    "missing": "campo obrigatório",
    "extra_forbidden": "campo não permitido",
    "string_type": "deve ser texto",
    "string_too_short": "deve ter pelo menos {min_length} caractere(s)",
    "string_too_long": "deve ter no máximo {max_length} caractere(s)",
    "string_pattern_mismatch": "formato inválido",
    "int_type": "deve ser um número inteiro",
    "int_parsing": "deve ser um número inteiro",
    "int_from_float": "deve ser um número inteiro",
    "float_type": "deve ser um número",
    "float_parsing": "deve ser um número",
    "bool_type": "deve ser verdadeiro ou falso",
    "bool_parsing": "deve ser verdadeiro ou falso",
    "greater_than": "deve ser maior que {gt}",
    "greater_than_equal": "deve ser no mínimo {ge}",
    "less_than": "deve ser menor que {lt}",
    "less_than_equal": "deve ser no máximo {le}",
    "literal_error": "deve ser {expected}",
    "enum": "deve ser {expected}",
    "dict_type": "deve ser um objeto",
    "model_type": "deve ser um objeto",
    "model_attributes_type": "deve ser um objeto",
    "list_type": "deve ser uma lista",
    "too_short": "deve ter pelo menos {min_length} item(ns)",
    "too_long": "deve ter no máximo {max_length} item(ns)",
    "json_invalid": "JSON inválido",
}


def _validation_text(error: dict) -> str:
    message = str(error.get("msg") or "")
    kind = error.get("type")
    if kind == "value_error":
        return message.removeprefix("Value error, ")
    template = _VALIDATION_TEXT.get(kind)
    if template is None:
        return message
    context = dict(error.get("ctx") or {})
    if isinstance(context.get("expected"), str):
        context["expected"] = context["expected"].replace(" or ", " ou ")
    try:
        return template.format(**context)
    except (KeyError, IndexError, ValueError):
        return message


@app.exception_handler(RequestValidationError)
def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    messages = "; ".join(
        f"{'.'.join(str(p) for p in e.get('loc', []))}: {_validation_text(e)}"
        for e in exc.errors()
    )
    return JSONResponse(status_code=422,
                        content={"error": {"code": "validation_error",
                                           "message": messages or "Dados inválidos."}})


# ------------------------------------------------------------------ routers
# POST /api/auth/login é PÚBLICO (security: [] no contrato); TODAS as demais
# rotas /api exigem Bearer — a dependência vai no include_router, sem editar
# cada rota individualmente.
app.include_router(auth_routes.router, prefix="/api", tags=["auth"])


@app.middleware("http")
async def own_stories(request: Request, call_next):
    """História de outra pessoa responde 404, o mesmo de um id que não existe."""
    user = access.user_from_request(request)
    if user and access.hidden_path(request.url.path, user, request.method):
        return JSONResponse(
            status_code=404,
            content={"error": {"code": "not_found", "message": "Não encontrado."}},
        )
    # Consultas periódicas de status/saúde continuam mesmo sem ninguém jogando.
    interactive = user and request.url.path.startswith("/api/") and (
        request.method in ("POST", "PUT", "PATCH", "DELETE")
        or request.url.path in ("/api/adventures", "/api/scenarios", "/api/publications")
    ) and not request.url.path.startswith("/api/runtime/register")
    if not interactive:
        return await call_next(request)
    events.interactive_request(True)
    try:
        return await call_next(request)
    finally:
        events.interactive_request(False)

_protected = [Depends(require_auth)]
app.include_router(character_catalog_routes.router, prefix="/api", tags=["character-catalog"],
                   dependencies=_protected)
app.include_router(home_routes.router, prefix="/api", tags=["home"],
                   dependencies=_protected)
app.include_router(users_routes.router, prefix="/api", tags=["users"],
                   dependencies=_protected)
app.include_router(achievements_routes.router, prefix="/api", tags=["users"], dependencies=_protected)
app.include_router(scenarios.router, prefix="/api/scenarios", tags=["scenarios"],
                   dependencies=_protected)
app.include_router(adventures.router, prefix="/api/adventures", tags=["adventures"],
                   dependencies=_protected)
app.include_router(adventure_scripts.router, prefix="/api/adventures",
                   tags=["scripts"], dependencies=_protected)
app.include_router(publication_routes.router, prefix="/api/publications",
                   tags=["publications"], dependencies=_protected)
app.include_router(mods_routes.router, prefix="/api", tags=["mods"],
                   dependencies=_protected)
app.include_router(studio_routes.router, prefix="/api", tags=["studio"],
                   dependencies=_protected)
app.include_router(loras_routes.router, prefix="/api", tags=["loras"],
                   dependencies=_protected)
app.include_router(rulesets_routes.router, prefix="/api", tags=["rulesets"],
                   dependencies=_protected)
app.include_router(sim_routes.router, prefix="/api/adventures", tags=["sim"],
                   dependencies=_protected)
app.include_router(scene_routes.router, prefix="/api/adventures", tags=["scene"],
                   dependencies=_protected)
app.include_router(generation.router, prefix="/api/adventures", tags=["generation"],
                   dependencies=_protected)
app.include_router(choices.router, prefix="/api/adventures", tags=["generation"],
                   dependencies=_protected)
app.include_router(ui_profile.router, prefix="/api/adventures", tags=["ui-profile"],
                   dependencies=_protected)
app.include_router(images.router, prefix="/api", tags=["images"],
                   dependencies=_protected)
app.include_router(assistant.router, prefix="/api", tags=["assistant"],
                   dependencies=_protected)
app.include_router(actions.router, prefix="/api/actions", tags=["actions"],
                   dependencies=_protected)
app.include_router(cards.router, prefix="/api/adventures", tags=["cards"],
                   dependencies=_protected)
app.include_router(likeness_routes.router, prefix="/api", tags=["likeness"],
                   dependencies=_protected)
app.include_router(jobs_routes.router, prefix="/api/adventures", tags=["assets"],
                   dependencies=_protected)
app.include_router(consistency_routes.router, prefix="/api/adventures",
                   tags=["consistency"], dependencies=_protected)
app.include_router(memory.router, prefix="/api/adventures", tags=["memory"],
                   dependencies=_protected)
app.include_router(import_export.router, prefix="/api", tags=["import-export"],
                   dependencies=_protected)
app.include_router(settings.router, prefix="/api", tags=["settings"],
                   dependencies=_protected)
app.include_router(runtimes.router, prefix="/api", tags=["settings"],
                   dependencies=_protected)
app.include_router(runtimes.register_router, prefix="/api", tags=["settings"])
app.include_router(models_routes.router, prefix="/api", tags=["settings"],
                   dependencies=_protected)
app.include_router(voice.router, prefix="/api", tags=["voice"],
                   dependencies=_protected)
app.include_router(health.router, prefix="/api", tags=["health"],
                   dependencies=_protected)
app.include_router(world_map_routes.router, prefix="/api", tags=["world-map"],
                   dependencies=_protected)
app.include_router(coop_routes.router, prefix="/api/adventures", tags=["coop"],
                   dependencies=_protected)
app.include_router(coop_routes.join_router, prefix="/api/coop", tags=["coop"],
                   dependencies=_protected)
community_routes.register(app)  # avisos, manutenção, mesas abertas, trecho por link
app.include_router(ask_routes.router, prefix="/api/adventures", tags=["ask"],
                   dependencies=_protected)
app.include_router(media_routes.router, prefix="/api", tags=["media"],
                   dependencies=_protected)
app.include_router(media_routes.public_router, prefix="/api", tags=["media"])

# --- Grok (G4): eventos em SSE. Fora do _protected porque o EventSource do
# navegador não manda header: a rota aceita Bearer ou ?token= e checa o dono.
app.include_router(events_routes.router, prefix="/api/adventures", tags=["events"])
# --- Grok (G5): GET /api/jobs/{id}, polling do See assíncrono (C6).
app.include_router(jobs_routes.by_id, prefix="/api", tags=["assets"],
                   dependencies=_protected)


# ------------------------------------------------------------------ frontend
# Serve o build do frontend (frontend/dist) na raiz, com fallback p/ index.html
# (rotas client-side como /login e /play/:id). Montado DEPOIS dos routers:
# /api/* mantém precedência; 404s de /api/* não caem no fallback SPA.
class _SpaStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        served = path
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and not path.startswith(("api/", "assets/")):
                # SPA fallback: client routes such as /play/:id serve index.html.
                # Missing hashed assets must stay 404, never become JavaScript HTML.
                served = "index.html"
                response = await super().get_response(served, scope)
            else:
                raise
        else:
            # GET / is a directory. Starlette serves dist/index.html with path ".".
            if path in (".", ""):
                served = "index.html"
        if served in ("index.html", "sw.js", "manifest.webmanifest"):
            response.headers["Cache-Control"] = "no-cache"
        elif served.startswith("assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


_frontend_dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if _frontend_dist.is_dir():
    app.mount("/", _SpaStaticFiles(directory=_frontend_dist, html=True), name="spa")
