"""Quem pode abrir uma história. O Caio vê todas; os outros, as suas e as
compartilhadas com eles.

Aventura sem dono (testes e bancos antigos antes da migração) continua
visível para quem está logado. Na migração, as histórias existentes passam
a ser do Caio.
"""

from __future__ import annotations

import re

from fastapi import Depends, Request

from app import auth, db
from app.errors import GameError
from app.users import is_admin

_ADVENTURE = re.compile(r"^/api/adventures/([0-9a-fA-F]{32})(?:/|$)")
_IMAGE = re.compile(r"^/api/images/([0-9a-fA-F]{32})(?:/|$)")
_ACTION = re.compile(r"^/api/actions/(\d+)(?:/|$)")


def user_from_request(request: Request) -> str | None:
    cfg = auth.auth_config()
    if cfg is None:
        return None
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    ok, user, _exp = auth.verify_token(token.strip(), cfg["secret"])
    return user if ok else None


def can_see(username: str, owner: str | None) -> bool:
    if is_admin(username):
        return True
    owner = owner or ""
    return owner == "" or owner == username


def can_manage(username: str, owner: str | None) -> bool:
    """Somente o dono ou admin; registros sem dono ficam sob o admin."""
    return is_admin(username) or bool(owner) and owner == username


def require_admin(info: auth.AuthInfo = Depends(auth.require_auth)) -> auth.AuthInfo:
    if not is_admin(info.user):
        raise GameError(403, "forbidden", "Só o administrador pode alterar as configurações globais.")
    return info


def adventure_visible(conn, username: str, adventure_id: str) -> bool:
    row = conn.execute(
        "SELECT * FROM adventures WHERE id=?", (adventure_id,)
    ).fetchone()
    if row is None:
        return True  # a rota responde o 404 de aventura inexistente
    if row["deleted_at"]:
        return False  # na lixeira
    return db.can_access_adventure(conn, db.adventure_to_dict(row), username)


def hidden_path(path: str, username: str, method: str = "GET") -> bool:
    """True quando a URL aponta para história de outra pessoa."""
    adventure_id = None
    match = _ADVENTURE.match(path)
    if match:
        adventure_id = match.group(1)
    else:
        match = _IMAGE.match(path)
        if match:
            with db.session() as conn:
                row = conn.execute(
                    "SELECT adventure_id FROM images WHERE id=?", (match.group(1),)
                ).fetchone()
            if row is None:
                return False
            adventure_id = row["adventure_id"]
        else:
            match = _ACTION.match(path)
            if match:
                with db.session() as conn:
                    row = conn.execute(
                        "SELECT adventure_id FROM actions WHERE id=?",
                        (int(match.group(1)),),
                    ).fetchone()
                if row is None:
                    return False
                adventure_id = row["adventure_id"]
    if not adventure_id:
        return False
    with db.session() as conn:
        from app import trash
        if trash.deleted_at(conn, adventure_id):
            # Na lixeira: nada dela responde, fora restaurar e apagar de vez.
            return not trash.path_allowed(path, method)
        adv = db.get_adventure(conn, adventure_id)
        if adv and adv.get("source") == "character_studio" and _ADVENTURE.match(path):
            # A edição do estúdio passa pelo catálogo. Somente o upload/leitura da
            # foto reutiliza a rota da ficha comum, sem expor o JSON interno ao editor.
            reference = re.fullmatch(r"/api/adventures/[0-9a-f]{32}/cards/[0-9a-f]{32}/reference/?", path)
            return username != adv["owner"] or not reference or method not in ("GET", "PUT")
        return bool(adv and not db.can_access_adventure(conn, adv, username))
