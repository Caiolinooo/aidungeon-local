"""Avisos do sino, aviso de manutenção e mesas abertas.

`register(app)` monta também o trecho compartilhado (scene_share): assim o
main.py ganha uma linha só.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import access, auth, community, db, events, open_tables
from app.errors import GameError
from app.routes import scene_share

log = logging.getLogger("app.community")

router = APIRouter()
# GET /api/maintenance é público: a tela de login também mostra o aviso.
public_router = APIRouter()

MAINTENANCE_KEY = "maintenance.notice"
MAINTENANCE_EVENT = "maintenance"


# ------------------------------------------------------------------ avisos
class ReadBody(BaseModel):
    ids: list[int] | None = Field(default=None, max_length=200)


@router.get("/notifications")
def get_notifications(limit: int = 50,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return community.list_notifications(conn, info.user, limit=limit)


@router.post("/notifications/read")
def read_notifications(body: ReadBody | None = None,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Sem `ids`, marca todos como lidos."""
    with db.session() as conn:
        marked = community.mark_read(conn, info.user, body.ids if body else None)
        unread = community.list_notifications(conn, info.user, limit=1)["unread"]
    return {"marked": marked, "unread": unread}


# -------------------------------------------------------------- manutenção
class MaintenanceBody(BaseModel):
    minutes: int = Field(ge=1, le=24 * 60)
    message: str = Field(default="", max_length=200)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


def maintenance_state(conn, now: datetime | None = None) -> dict:
    """Aviso em vigor, ou `{active: false}` quando não há ou já venceu."""
    now = now or datetime.now(timezone.utc)
    raw = db.get_setting(conn, MAINTENANCE_KEY)
    data = db._loads(raw, {}) if isinstance(raw, str) else (raw or {})
    if not isinstance(data, dict) or not data.get("until"):
        return {"active": False}
    try:
        until = datetime.fromisoformat(str(data["until"]).replace("Z", "+00:00"))
    except ValueError:
        return {"active": False}
    left = (until - now).total_seconds()
    if left <= 0:
        return {"active": False}
    return {
        "active": True,
        "until": _iso(until),
        "minutes": max(1, round(left / 60)),
        "message": str(data.get("message") or ""),
    }


@public_router.get("/maintenance")
def get_maintenance() -> dict:
    with db.session() as conn:
        return maintenance_state(conn)


@router.post("/admin/maintenance")
def post_maintenance(body: MaintenanceBody,
                     info: auth.AuthInfo = Depends(access.require_admin)) -> dict:
    """Avisa todo mundo: "Voltamos em ~N min". Quem está numa partida recebe
    na hora pelo canal de eventos; as outras telas leem GET /api/maintenance."""
    now = datetime.now(timezone.utc)
    notice = {
        "until": _iso(now + timedelta(minutes=body.minutes)),
        "message": " ".join(body.message.split()),
        "by": info.user,
    }
    with db.session() as conn:
        db.set_setting(conn, MAINTENANCE_KEY, json.dumps(notice, ensure_ascii=False))
        state = maintenance_state(conn, now)
    reached = len(events.broadcast(MAINTENANCE_EVENT, state))
    log.info("maintenance: %s avisa %s min (%s canais)", info.user, body.minutes, reached)
    return {**state, "channels": reached}


@router.delete("/admin/maintenance")
def delete_maintenance(info: auth.AuthInfo = Depends(access.require_admin)) -> dict:
    with db.session() as conn:
        db.delete_setting(conn, MAINTENANCE_KEY)
    events.broadcast(MAINTENANCE_EVENT, {"active": False})
    return {"active": False}


# ------------------------------------------------------------ mesas abertas
class OpenTableBody(BaseModel):
    open: bool
    note: str | None = Field(default=None, max_length=open_tables.NOTE_MAX)


class OpenJoinBody(BaseModel):
    # Herói salvo de quem entra; vazio = criar um personagem novo na mesa.
    hero_id: str = Field(default="", max_length=64)


def _table_owner(conn, adventure_id: str, user: str) -> dict:
    adv = db.get_adventure(conn, adventure_id)
    if not adv or adv.get("source") == "character_studio" \
            or not db.can_access_adventure(conn, adv, user):
        raise GameError.not_found(f"adventure {adventure_id} not found")
    if not db.is_adventure_owner(adv, user):
        raise GameError(403, "forbidden", "só o dono da mesa pode fazer isso")
    return adv


@router.get("/coop/open")
def get_open_tables(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return {"tables": open_tables.list_open(conn, info.user),
                "orientation": list(open_tables.ORIENTATION)}


@router.get("/coop/open/{adventure_id}")
def get_open_flag(adventure_id: str,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _table_owner(conn, adventure_id, info.user)
        return open_tables.get_flag(conn, adventure_id)


@router.put("/coop/open/{adventure_id}")
def put_open_flag(adventure_id: str, body: OpenTableBody,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _table_owner(conn, adventure_id, info.user)
        return open_tables.set_flag(conn, adventure_id, by=info.user,
                                    open_=body.open, note=body.note)


@router.post("/coop/open/{adventure_id}/join")
def join_open_table(adventure_id: str, body: OpenJoinBody | None = None,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    return open_tables.join_table(adventure_id, info.user, hero_id=body.hero_id if body else "")


def register(app) -> None:
    """Monta as rotas desta frente. Chamado uma vez em main.py."""
    protected = [Depends(auth.require_auth)]
    app.include_router(router, prefix="/api", tags=["community"], dependencies=protected)
    app.include_router(public_router, prefix="/api", tags=["community"])
    app.include_router(scene_share.router, prefix="/api/adventures", tags=["scene-share"],
                       dependencies=protected)
    app.include_router(scene_share.public_router, prefix="/api", tags=["scene-share"])
