"""Música gerada por um modelo local, só quando há endpoint configurado.

Opcional: sem `music.endpoint` nas configurações nada aqui roda e a tela
explica como enviar faixas. Com endpoint, o pedido entra na fila de mídia
(`media_jobs`, tipo `music`) e cada resultado vira uma tomada: uma faixa
`source='generated'`, com nome, guardada sem uso até o autor escolher.

Contrato do endpoint: POST JSON `{"prompt", "duration"}`; a resposta é o
áudio (Content-Type audio/*) ou JSON `{"audio": "<base64>"}`.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

import httpx

from app import db, media_jobs, soundtrack
from app.errors import GameError

SETTING = "music.endpoint"
MIN_SECONDS, MAX_SECONDS, DEFAULT_SECONDS = 5, 300, 60
TIMEOUT_SECONDS = 600.0


def endpoint(conn) -> str:
    return (db.get_setting(conn, SETTING) or "").strip()


def set_endpoint(conn, value: str | None) -> str:
    text = (value or "").strip()
    if not text:
        db.delete_setting(conn, SETTING)
        return ""
    if not text.startswith(("http://", "https://")) or len(text) > 400:
        raise GameError.bad_request("invalid_endpoint", "O endereço precisa começar com http:// ou https://.")
    db.set_setting(conn, SETTING, text)
    return text


def clean_seconds(value) -> int:
    try:
        seconds = int(value)
    except (TypeError, ValueError):
        seconds = DEFAULT_SECONDS
    return max(MIN_SECONDS, min(MAX_SECONDS, seconds))


def request(conn, *, owner: str, prompt: str, name: str = "", seconds=None,
            scenario_id: str | None = None, adventure_id: str | None = None) -> dict:
    if not endpoint(conn):
        raise GameError(503, "music_generation_unavailable",
                        "Não há modelo de música configurado. Envie um arquivo de áudio.")
    prompt = " ".join(str(prompt or "").split())[:600]
    if not prompt:
        raise GameError.bad_request("validation_error", "Descreva a música que você quer.")
    return media_jobs.enqueue(
        conn, "music", owner=owner, scenario_id=scenario_id, adventure_id=adventure_id,
        payload={"prompt": prompt, "name": soundtrack.clean_name(name, "Tomada"),
                 "seconds": clean_seconds(seconds)})


def _audio_from(response: httpx.Response) -> bytes:
    kind = response.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind == "application/json":
        try:
            body = response.json()
            raw = body.get("audio") or body.get("audio_base64") if isinstance(body, dict) else None
            return base64.b64decode(raw, validate=True) if isinstance(raw, str) else b""
        except (ValueError, binascii.Error):
            return b""
    return response.content


@media_jobs.executor("music")
def _execute_music(job: dict, transport: Any) -> dict:
    payload = job.get("payload") or {}
    with db.session() as conn:
        url = endpoint(conn)
    if not url:
        raise GameError(503, "music_generation_unavailable", "Não há modelo de música configurado.")
    kwargs: dict = {"timeout": httpx.Timeout(TIMEOUT_SECONDS, connect=10.0)}
    if transport is not None:
        kwargs["transport"] = transport
    try:
        with httpx.Client(**kwargs) as client:
            response = client.post(url, json={"prompt": payload.get("prompt") or "",
                                              "duration": clean_seconds(payload.get("seconds"))})
    except httpx.HTTPError as exc:
        raise GameError(502, "music_generation_failed",
                        f"O modelo de música não respondeu ({type(exc).__name__}).") from exc
    if response.status_code >= 400:
        raise GameError(502, "music_generation_failed",
                        f"O modelo de música respondeu {response.status_code}.")
    content = _audio_from(response)
    if not content:
        raise GameError(502, "music_generation_failed", "O modelo de música não devolveu áudio.")
    with db.session() as conn:
        scenario_id, adventure_id = job.get("scenario_id"), job.get("adventure_id")
        alive = (db.get_scenario(conn, scenario_id) if scenario_id
                 else db.get_adventure(conn, adventure_id))
        if not media_jobs.still_running(conn, job["id"]) or not alive:
            raise media_jobs.Canceled()
        track = soundtrack.save_track(
            conn, owner=job.get("owner") or "", content=content,
            name=payload.get("name") or "Tomada", scenario_id=scenario_id,
            adventure_id=None if scenario_id else adventure_id, source="generated")
    return {"track": soundtrack.public_track(track)}
