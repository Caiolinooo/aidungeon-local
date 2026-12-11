"""Fila de mídia que não cabe na tabela `jobs` (que exige uma aventura).

Dois tipos:
- `card_image`: arte de uma ficha de mundo (retrato de NPC ou ilustração de
  local), pedida no editor de cenário antes de existir aventura. O resultado
  vai para `media_images` e o id é gravado na ficha do cenário.
- `music`: faixa gerada por um modelo local de música, quando há endpoint
  configurado (app/soundtrack.py).

O worker de jobs drena esta fila só quando a fila principal está vazia e não
há narrativa em curso, um pedido por ciclo: a arte de mundo nunca passa na
frente do que o jogador está vendo. Os testes chamam `process_pending`.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable

from app import db
from app.errors import GameError

log = logging.getLogger("aidungeon.media_jobs")

ACTIVE = ("pending", "running")
_EXECUTORS: dict[str, Callable[[dict, Any], dict]] = {}
_recovered = False


class Canceled(Exception):
    """O pedido foi cancelado enquanto rodava: o resultado é descartado."""


def executor(type_: str):
    def register(fn):
        _EXECUTORS[type_] = fn
        return fn
    return register


def job_to_dict(row) -> dict:
    def loads(raw, default):
        try:
            return json.loads(raw) if raw else default
        except (TypeError, ValueError):
            return default
    return {
        "id": row["id"], "owner": row["owner"] or "",
        "scenario_id": row["scenario_id"], "adventure_id": row["adventure_id"],
        "type": row["type"], "status": row["status"], "ref": row["ref"] or "",
        "payload": loads(row["payload"], {}), "result": loads(row["result"], None),
        "error": row["error"], "created_at": row["created_at"],
        "started_at": row["started_at"], "finished_at": row["finished_at"],
    }


def get(conn, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM media_jobs WHERE id=?", (job_id,)).fetchone()
    return job_to_dict(row) if row else None


def enqueue(conn, type_: str, *, owner: str, scenario_id: str | None = None,
            adventure_id: str | None = None, ref: str = "", payload: dict | None = None) -> dict:
    """Pedido novo. O mesmo alvo (tipo + escopo + ref) pendente é substituído."""
    scope_sql = "scenario_id IS ?" if scenario_id else "adventure_id IS ?"
    if ref:
        conn.execute(
            f"UPDATE media_jobs SET status='canceled', error='superseded', finished_at=?"
            f" WHERE type=? AND {scope_sql} AND ref=? AND status='pending'",
            (db.utcnow(), type_, scenario_id or adventure_id, ref))
    job_id = db.new_id()
    conn.execute(
        "INSERT INTO media_jobs(id, owner, scenario_id, adventure_id, type, status, ref, payload,"
        " created_at) VALUES(?,?,?,?,?,'pending',?,?,?)",
        (job_id, owner or "", scenario_id, adventure_id, type_, ref or "",
         json.dumps(payload or {}, ensure_ascii=False), db.utcnow()))
    from app import jobs
    jobs.wake()
    return get(conn, job_id)


def list_jobs(conn, *, scenario_id: str | None = None, adventure_id: str | None = None,
              type_: str | None = None, limit: int = 40) -> list[dict]:
    """Pedidos do escopo: os ativos primeiro, depois os mais recentes."""
    sql = "SELECT * FROM media_jobs WHERE " + (
        "scenario_id=?" if scenario_id else "adventure_id=?")
    params: list = [scenario_id or adventure_id]
    if type_:
        sql += " AND type=?"
        params.append(type_)
    sql += (" ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'pending' THEN 1 ELSE 2 END,"
            " CASE WHEN status IN ('pending','running') THEN created_at END ASC,"
            " created_at DESC LIMIT ?")
    return [job_to_dict(row) for row in conn.execute(sql, (*params, max(1, min(200, limit))))]


def cancel(conn, job_id: str) -> dict | None:
    """Cancela pendente ou em curso; o worker descarta o que estava fazendo."""
    conn.execute(
        "UPDATE media_jobs SET status='canceled', error='Cancelada a pedido.', finished_at=?"
        " WHERE id=? AND status IN ('pending','running')", (db.utcnow(), job_id))
    return get(conn, job_id)


def still_running(conn, job_id: str) -> bool:
    row = conn.execute("SELECT status FROM media_jobs WHERE id=?", (job_id,)).fetchone()
    return bool(row and row["status"] == "running")


def _claim(conn) -> dict | None:
    row = conn.execute(
        "SELECT id FROM media_jobs WHERE status='pending' ORDER BY created_at ASC, id LIMIT 1"
    ).fetchone()
    if not row:
        return None
    cur = conn.execute(
        "UPDATE media_jobs SET status='running', started_at=? WHERE id=? AND status='pending'",
        (db.utcnow(), row["id"]))
    return get(conn, row["id"]) if cur.rowcount == 1 else None


def _finish(job_id: str, status: str, *, result: dict | None = None,
            error: str | None = None) -> None:
    with db.session() as conn:
        conn.execute(
            "UPDATE media_jobs SET status=?, result=?, error=?, finished_at=?"
            " WHERE id=? AND status='running'",
            (status, json.dumps(result, ensure_ascii=False) if result is not None else None,
             error, db.utcnow(), job_id))


def recover_interrupted() -> int:
    """Processo reiniciado no meio: o que ficou `running` volta para a fila."""
    with db.session() as conn:
        return conn.execute(
            "UPDATE media_jobs SET status='pending', started_at=NULL WHERE status='running'"
        ).rowcount


def process_pending(transport: Any = None, *, limit: int | None = None) -> int:
    """Roda os pedidos pendentes em ordem de chegada. Devolve quantos rodou."""
    global _recovered
    from app import image_client, llm_client
    if not _recovered:
        _recovered = True
        if limit is not None:  # só o worker de produção retoma; teste drena o que criou
            recover_interrupted()
    done = 0
    while limit is None or done < limit:
        with db.session() as conn:
            job = _claim(conn)
        if not job:
            break
        done += 1
        run = _EXECUTORS.get(job["type"])
        try:
            if run is None:
                raise GameError(500, "generation_failed", f"Tipo de tarefa de mídia desconhecido: {job['type']}")
            result = run(job, transport)
        except Canceled:
            log.info("media job %s (%s): cancelado, resultado descartado", job["id"], job["type"])
        except (GameError, image_client.ImageError, llm_client.LlmError) as exc:
            message = getattr(exc, "message", str(exc))
            log.warning("media job %s (%s) falhou: %s", job["id"], job["type"], message)
            _finish(job["id"], "error", result={"code": getattr(exc, "code", "generation_failed")},
                    error=message)
        except Exception:
            log.exception("media job %s (%s) erro inesperado", job["id"], job["type"])
            _finish(job["id"], "error", result={"code": "generation_failed"},
                    error="Erro interno inesperado.")
        else:
            _finish(job["id"], "done", result=result)
    return done


# Os executores se registram ao importar os módulos donos de cada tipo.
from app import music_gen, world_media  # noqa: E402,F401
