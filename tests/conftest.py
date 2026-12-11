"""Fixtures compartilhadas — banco temporário, app FastAPI e mock do LLM."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import httpx
import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import auth as auth_core  # noqa: E402
from app import choices_service, db, events, image_client, image_english, llm_client, llm_scheduler, users  # noqa: E402

# Credenciais de TESTE para a auth (nunca as do .env real — ver `_auth_env` e
# `_clean_llm_state`, que aponta AIDUNGEON_ENV_PATH para um arquivo inexistente).
TEST_AUTH_USER = "tester"
TEST_AUTH_PASSWORD = "correct-horse-battery-staple"
TEST_AUTH_SECRET = "test-secret-0123456789abcdef"


@pytest.fixture()
def tmp_db(tmp_path, monkeypatch):
    """Banco SQLite isolado por teste (env AIDUNGEON_DB_PATH)."""
    monkeypatch.setenv("AIDUNGEON_DB_PATH", str(tmp_path / "test.db"))
    db.init_db()
    # A suíte legada mocka SDWebUI; o default FineView é testado explicitamente.
    with db.session() as conn:
        db.set_setting(conn, "image.provider", json.dumps("sdwebui"))
    return tmp_path / "test.db"


@pytest.fixture(autouse=True)
def _clean_llm_state(monkeypatch):
    """Cache de descoberta limpo + api_key de ambiente neutralizada por teste."""
    llm_client.invalidate_discovery_cache()
    monkeypatch.setenv("AIDUNGEON_CHRONICLE", "0")
    # O giro 360° espera o jogo ficar parado; nos testes ele roda na hora.
    monkeypatch.setenv("AIDUNGEON_TURNAROUND_IDLE_S", "0")
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.setenv("AIDUNGEON_ENV_PATH", str(Path("/nonexistent/.env")))
    yield
    llm_client.invalidate_discovery_cache()


@pytest.fixture(autouse=True)
def _image_english_reset():
    """Prompts memoizados não vazam entre transports e respostas de teste."""
    with image_english._CACHE_LOCK:
        image_english._CACHE.clear()
    yield
    with image_english._CACHE_LOCK:
        image_english._CACHE.clear()


@pytest.fixture(autouse=True)
def _scheduler_reset():
    """Fila, slots ocupados e breaker do llm_scheduler não vazam entre testes."""
    from app import post_turn_state
    post_turn_state.reset()
    llm_scheduler.reset()
    yield
    llm_scheduler.reset()


@pytest.fixture(autouse=True)
def _events_reset():
    """Canais de eventos e cache de choices não vazam entre testes."""
    events.reset()
    choices_service.reset()
    yield
    choices_service.reset()
    events.reset()


@pytest.fixture(autouse=True)
def _auth_env(monkeypatch):
    """Auth configurada com credenciais de teste (todas as rotas /api, exceto
    login, exigem Bearer — sem isto os testes existentes tomariam 401)."""
    monkeypatch.setenv("AUTH_USER", TEST_AUTH_USER)
    monkeypatch.setenv(
        "AUTH_PASSWORD_HASH",
        hashlib.sha256(TEST_AUTH_PASSWORD.encode("utf-8")).hexdigest(),
    )
    monkeypatch.setenv("AUTH_SECRET", TEST_AUTH_SECRET)


@pytest.fixture(autouse=True)
def _jobs_worker_off(monkeypatch):
    """Worker de jobs desligado nos testes — a fila é drenada explicitamente
    via jobs.process_pending(transport) para determinismo."""
    monkeypatch.setenv("AIDUNGEON_JOBS_WORKER", "0")



@pytest.fixture(autouse=True)
def _starter_worlds_off(monkeypatch):
    """O boot não instala os mundos originais nos testes; quem testa isso liga de volta."""
    monkeypatch.setenv("AIDUNGEON_STARTER_WORLDS", "0")


@pytest.fixture(autouse=True)
def _auto_clips_off(monkeypatch):
    """Testes legados drenam só os jobs criados; follow-ups automáticos são opt-in."""
    real = image_client.video_settings

    def isolated(cfg):
        return {
            **real(cfg), "auto_scene": False, "auto_portraits": False,
            "auto_turnaround": False,
        }

    monkeypatch.setattr(image_client, "video_settings", isolated)

@pytest.fixture()
def auth_token() -> str:
    """Bearer token válido emitido com as credenciais de teste."""
    return auth_core.make_token(TEST_AUTH_USER, TEST_AUTH_SECRET, ttl_h=1)



@pytest.fixture()
def admin_token() -> str:
    """Bearer do admin para testes de operações globais privilegiadas."""
    return auth_core.make_token("Caio", TEST_AUTH_SECRET, ttl_h=1)

@pytest.fixture()
def client(tmp_db, auth_token):
    """TestClient autenticado (Authorization: Bearer em todas as chamadas).

    ensure_seed promove AUTH_USER a admin. Esta suíte usa essa conta como
    jogador comum, então o papel volta a user depois do startup. O teste do
    seed chama ensure_seed de novo e confere o papel admin.
    """
    from fastapi.testclient import TestClient

    from app.main import app
    app.dependency_overrides.clear()
    with TestClient(app) as c:
        if TEST_AUTH_USER != users.ADMIN_USERNAME:
            with db.session() as conn:
                conn.execute(
                    "UPDATE users SET role='user' WHERE username=?",
                    (TEST_AUTH_USER,),
                )
        c.headers["Authorization"] = f"Bearer {auth_token}"
        yield c
    app.dependency_overrides.clear()


# ------------------------------------------------------------------ mock LLM
IMAGE_ENGLISH_SYSTEM_PREFIX = "You rewrite an image-model prompt into English."


def image_english_echo(payload: dict) -> str | None:
    messages = payload.get("messages") or []
    system = next((m.get("content") or "" for m in messages if m.get("role") == "system"), "")
    if not str(system).startswith(IMAGE_ENGLISH_SYSTEM_PREFIX):
        return None
    user = next((m.get("content") or "" for m in messages if m.get("role") == "user"), "")
    # O tradutor de produção recusa um eco em português. O mock de teste
    # devolve inglês estável nesse caso, e o original quando já é inglês.
    if image_english._is_probable_english(user):
        return user
    # A resposta de teste precisa conservar [[0]], senão o tradutor recusa.
    placeholders = " ".join(re.findall(r"\[\[\d+\]\]", user))
    breaks = " BREAK" * len(re.findall(r"\bBREAK\b", user))
    english = "wide cinematic scene, fully clothed, natural light"
    return f"{english} {placeholders}{breaks}".strip()


def sse_body(tokens, reasoning_only: bool = False,
             finish_reason: str | None = None) -> str:
    """Corpo SSE fake de /chat/completions."""
    lines = []
    for t in tokens:
        delta = {"reasoning_content": t} if reasoning_only else {"content": t}
        lines.append(f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\n")
    if finish_reason:
        lines.append(
            "data: "
            + json.dumps({"choices": [{"delta": {}, "finish_reason": finish_reason}]})
            + "\n\n"
        )
    lines.append("data: [DONE]\n\n")
    return "".join(lines)


def make_llm_transport(tokens=("You", " open"), model_id="mock-model",
                       capture: list | None = None, fail: str | None = None,
                       reasoning_only: bool = False,
                       finish_reason: str | None = None) -> httpx.MockTransport:
    """MockTransport do servidor llama.cpp: /models + /chat/completions (SSE).

    fail: 'connect' (queima conexão), 'auth' (401), 'http500'.
    capture: lista que recebe os payloads JSON de /chat/completions.
    """
    def handler(request: httpx.Request) -> httpx.Response:
        if fail == "connect":
            raise httpx.ConnectError("mock: connection refused")
        path = request.url.path
        if path.endswith("/models"):
            if fail == "auth":
                return httpx.Response(401, json={"error": "unauthorized"})
            return httpx.Response(200, json={
                "object": "list",
                "data": [{"id": model_id, "object": "model"}],
            })
        if path.endswith("/chat/completions"):
            if fail == "auth":
                return httpx.Response(401, json={"error": "unauthorized"})
            if fail == "http500":
                return httpx.Response(500, text="boom")
            payload = json.loads(request.content.decode("utf-8"))
            if not payload.get("stream"):
                echo = image_english_echo(payload)
                if echo is not None:
                    return httpx.Response(200, json={
                        "choices": [{"message": {"content": echo}}]})
            if capture is not None:
                capture.append(payload)
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"},
                text=sse_body(tokens, reasoning_only=reasoning_only,
                              finish_reason=finish_reason),
            )
        return httpx.Response(404, json={"error": f"no mock route: {path}"})

    return httpx.MockTransport(handler)


# --------------------------------------------------------------- dados base
def make_adventure(**fields) -> dict:
    """Cria aventura direto no banco (sem passar pela API)."""
    with db.session() as conn:
        return db.insert_adventure(conn, title=fields.pop("title", "Test Adventure"),
                                   **fields)


def add_action(adventure_id: str, seq: int, type_: str, text: str) -> dict:
    with db.session() as conn:
        return db.insert_action(conn, adventure_id, seq, type_, text)
