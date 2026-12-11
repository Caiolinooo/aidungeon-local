"""Conquistas do jogador logado."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app import achievements, auth, db

router = APIRouter()


@router.get("/users/me/achievements")
def get_my_achievements(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return achievements.for_user(conn, info.user)
