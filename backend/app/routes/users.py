"""Gerência de usuários. Só um admin cria, apaga e redefine senha alheia."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import auth, community, db, users
from app.errors import GameError
from app.schemas import UserCreate, UserPassword

router = APIRouter()


def _admin(info: auth.AuthInfo) -> None:
    if not users.is_admin(info.user):
        raise GameError(403, "forbidden", "Só o administrador pode gerenciar usuários.")


@router.get("/users")
def get_users(info: auth.AuthInfo = Depends(auth.require_auth)) -> list[dict]:
    _admin(info)
    with db.session() as conn:
        return users.list_users(conn)


@router.post("/users", status_code=201)
def post_user(body: UserCreate,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    _admin(info)
    try:
        with db.session() as conn:
            return users.create_user(conn, body.username, body.password)
    except ValueError as exc:
        code = "user_exists" if "já existe" in str(exc) or "reservado" in str(exc) else "invalid_user"
        status = 409 if code == "user_exists" else 400
        raise GameError(status, code, str(exc)) from exc


@router.delete("/users/{username}")
def remove_user(username: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    _admin(info)
    try:
        with db.session() as conn:
            users.delete_user(conn, username)
    except PermissionError as exc:
        raise GameError(403, "forbidden", "A conta do administrador não pode ser apagada.") from exc
    except KeyError as exc:
        raise GameError.not_found("Usuário não encontrado.") from exc
    return {"deleted": True, "username": username}


@router.put("/users/{username}/password")
def reset_password(username: str, body: UserPassword,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    _admin(info)
    try:
        with db.session() as conn:
            users.set_password(conn, username, body.password)
    except KeyError as exc:
        raise GameError.not_found("Usuário não encontrado.") from exc
    except ValueError as exc:
        raise GameError.bad_request("invalid_password", str(exc)) from exc
    return {"ok": True, "username": username}


# ------------------------------------------------- perfil, seguir e preferências
class PrefsBody(BaseModel):
    prefs: dict[str, Any]


@router.get("/users/me/prefs")
def get_my_prefs(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Tema e preferências de leitura da conta, para qualquer aparelho."""
    with db.session() as conn:
        return community.get_prefs(conn, info.user)


@router.put("/users/me/prefs")
def put_my_prefs(body: PrefsBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return community.put_prefs(conn, info.user, body.prefs)


@router.get("/users/me/following")
def get_my_following(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return {"authors": community.following_list(conn, info.user)}


@router.get("/users/{username}/profile")
def get_profile(username: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Perfil público de uma conta do servidor: publicações e destaques."""
    with db.session() as conn:
        return community.profile(conn, username, viewer=info.user)


@router.put("/users/{username}/follow")
def follow_user(username: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return community.follow(conn, follower=info.user, author=username, on=True)


@router.delete("/users/{username}/follow")
def unfollow_user(username: str,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return community.follow(conn, follower=info.user, author=username, on=False)
