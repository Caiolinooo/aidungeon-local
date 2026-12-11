"""Rotas da tela inicial: mundos originais, busca global e atividade do jogador."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app import auth, db, player_stats, search, starter_worlds

router = APIRouter()


@router.get("/starter-worlds")
def get_starter_worlds(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Mundos originais do jogo que este usuário pode começar agora ("Comece por aqui")."""
    with db.session() as conn:
        return {"worlds": starter_worlds.home_strip(conn, info.user)}


@router.get("/search")
def get_search(q: str = Query("", max_length=80),
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Busca por título e descrição em aventuras, cenários, publicações e mods visíveis a quem pergunta."""
    with db.session() as conn:
        return search.run(conn, info.user, q)


@router.get("/users/me/stats")
def get_my_stats(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Atividade de quem está logado: turnos, aventuras, mundos criados e horas estimadas."""
    with db.session() as conn:
        return player_stats.for_user(conn, info.user)
