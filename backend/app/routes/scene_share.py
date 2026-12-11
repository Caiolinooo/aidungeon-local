"""Compartilhar um trecho da aventura por link (`/c/:token`).

O link mostra SÓ os turnos escolhidos: texto, quem fala e as imagens de cena
desses turnos. Fichas, memória, turnos fora da faixa, intenções e o chat da
mesa nunca entram na resposta. Por padrão só contas deste servidor abrem o
link; sem login, só quando o dono marca o trecho como público. Revogar vale
na hora.
"""

from __future__ import annotations

import logging
import re
import secrets

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import access, auth, db, likeness
from app.errors import GameError

log = logging.getLogger("app.scene_share")

# Dentro de /api/adventures (protegido): criar, listar, prévia e revogar.
router = APIRouter()
# Leitura do trecho: decide sozinha se exige login (ver `_viewer`).
public_router = APIRouter()

MAX_TURNS = 60
_PLAYER_TYPES = ("do", "say", "story")
_IMAGE_KINDS = ("scene", "backdrop")
_DO = re.compile(r"^>\s*You\s+([\s\S]*)$", re.IGNORECASE)
_SAY = re.compile(r'^>\s*You\s+say\s+"?([\s\S]*?)"?\s*$', re.IGNORECASE)


class RangeBody(BaseModel):
    from_seq: int = Field(ge=0)
    to_seq: int = Field(ge=0)


class ShareBody(RangeBody):
    title: str = Field(default="", max_length=120)
    public: bool = False


class SharePatch(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    public: bool | None = None


# ------------------------------------------------------------------ trecho
def _display(type_: str, text: str) -> str:
    """Tira o prefixo interno `> You ...` da ação do jogador."""
    text = str(text or "").strip()
    if type_ == "say":
        match = _SAY.match(text)
        if match:
            return match.group(1).strip()
    if type_ in ("do", "say"):
        match = _DO.match(text)
        if match:
            return match.group(1).strip()
    return text


def excerpt(conn, adventure_id: str, from_seq: int, to_seq: int) -> dict:
    """Os turnos da faixa, já no formato que o leitor recebe."""
    if to_seq < from_seq:
        raise GameError.bad_request("invalid_range", "o trecho termina antes de começar")
    rows = conn.execute(
        "SELECT seq, type, text, actor FROM actions WHERE adventure_id=? "
        "AND seq BETWEEN ? AND ? ORDER BY seq ASC",
        (adventure_id, from_seq, to_seq),
    ).fetchall()
    if not rows:
        raise GameError.bad_request("invalid_range", "não há turnos nesse trecho")
    if len(rows) > MAX_TURNS:
        raise GameError.bad_request(
            "invalid_range", f"o trecho pode ter até {MAX_TURNS} turnos")
    # Nome do personagem, nunca o nome da conta.
    names = {card["player_username"]: card["title"]
             for card in db.list_player_characters(conn, adventure_id)
             if card.get("title")}
    adv = db.get_adventure(conn, adventure_id) or {}
    images: dict[int, str] = {}
    for row in conn.execute(
            "SELECT id, action_seq, kind, media_type FROM images WHERE adventure_id=? "
            "AND action_seq BETWEEN ? AND ? ORDER BY created_at ASC, id ASC",
            (adventure_id, from_seq, to_seq)):
        kind = row["kind"] or "scene"
        if kind not in _IMAGE_KINDS or not str(row["media_type"] or "image/png").startswith("image/"):
            continue
        # A imagem de cena do turno vence o cenário de fundo do mesmo turno.
        if kind == "scene" or int(row["action_seq"]) not in images:
            images[int(row["action_seq"])] = row["id"]
    beats = []
    for row in rows:
        type_ = row["type"]
        player = type_ in _PLAYER_TYPES
        actor = (row["actor"] or "").strip() or (adv.get("owner") or "")
        beats.append({
            "seq": int(row["seq"]),
            "kind": "player" if player else ("scene" if type_ == "see" else "narration"),
            "type": type_,
            "speaker": (names.get(actor) or "Jogador") if player else
                       ("Cena" if type_ == "see" else "Narrador"),
            "text": _display(type_, row["text"]),
            "image_id": images.get(int(row["seq"])),
        })
    return {"beats": beats, "from_seq": int(rows[0]["seq"]), "to_seq": int(rows[-1]["seq"]),
            "turns": len(beats)}


def _share_dict(row) -> dict:
    return {
        "token": row["token"],
        "adventure_id": row["adventure_id"],
        "from_seq": int(row["from_seq"]),
        "to_seq": int(row["to_seq"]),
        "title": row["title"] or "",
        "public": bool(row["is_public"]),
        "created_at": row["created_at"],
        "revoked_at": row["revoked_at"],
        "path": f"/c/{row['token']}",
    }


def _owned(conn, adventure_id: str, user: str) -> dict:
    """Só o dono da aventura cria e revoga trechos dela."""
    adv = db.get_adventure(conn, adventure_id)
    if not adv or adv.get("source") == "character_studio" \
            or not db.can_access_adventure(conn, adv, user):
        raise GameError.not_found(f"adventure {adventure_id} not found")
    if not db.is_adventure_owner(adv, user):
        raise GameError(403, "forbidden", "só o dono da aventura compartilha um trecho")
    return adv


# -------------------------------------------------------- rotas do dono
@router.get("/{adventure_id}/scene-shares")
def list_shares(adventure_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _owned(conn, adventure_id, info.user)
        rows = conn.execute(
            "SELECT * FROM scene_shares WHERE adventure_id=? AND revoked_at IS NULL "
            "ORDER BY created_at DESC", (adventure_id,)).fetchall()
        bounds = conn.execute(
            "SELECT MIN(seq) AS first, MAX(seq) AS last FROM actions WHERE adventure_id=?",
            (adventure_id,)).fetchone()
    return {"shares": [_share_dict(row) for row in rows],
            "first_seq": bounds["first"], "last_seq": bounds["last"],
            "max_turns": MAX_TURNS}


@router.post("/{adventure_id}/scene-shares/preview")
def preview_share(adventure_id: str, body: RangeBody,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Exatamente o que o link vai mostrar, antes de existir link."""
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        return {"adventure_title": adv["title"],
                **excerpt(conn, adventure_id, body.from_seq, body.to_seq)}


@router.post("/{adventure_id}/scene-shares", status_code=201)
def create_share(adventure_id: str, body: ShareBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        cut = excerpt(conn, adventure_id, body.from_seq, body.to_seq)
        token = secrets.token_urlsafe(18)
        conn.execute(
            "INSERT INTO scene_shares(token, adventure_id, owner, from_seq, to_seq, title, "
            "is_public, created_at) VALUES(?,?,?,?,?,?,?,?)",
            (token, adventure_id, adv.get("owner") or info.user, cut["from_seq"],
             cut["to_seq"], " ".join(body.title.split()), int(body.public), db.utcnow()),
        )
        row = conn.execute("SELECT * FROM scene_shares WHERE token=?", (token,)).fetchone()
    log.info("scene_share: %s shared %s..%s of %s", info.user, cut["from_seq"],
             cut["to_seq"], adventure_id)
    return _share_dict(row)


@router.patch("/{adventure_id}/scene-shares/{token}")
def patch_share(adventure_id: str, token: str, body: SharePatch,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _owned(conn, adventure_id, info.user)
        row = conn.execute(
            "SELECT * FROM scene_shares WHERE token=? AND adventure_id=? AND revoked_at IS NULL",
            (token, adventure_id)).fetchone()
        if row is None:
            raise GameError.not_found("shared scene not found")
        if body.title is not None:
            conn.execute("UPDATE scene_shares SET title=? WHERE token=?",
                         (" ".join(body.title.split()), token))
        if body.public is not None:
            conn.execute("UPDATE scene_shares SET is_public=? WHERE token=?",
                         (int(body.public), token))
        row = conn.execute("SELECT * FROM scene_shares WHERE token=?", (token,)).fetchone()
    return _share_dict(row)


@router.delete("/{adventure_id}/scene-shares/{token}")
def revoke_share(adventure_id: str, token: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _owned(conn, adventure_id, info.user)
        cur = conn.execute(
            "UPDATE scene_shares SET revoked_at=? WHERE token=? AND adventure_id=? "
            "AND revoked_at IS NULL", (db.utcnow(), token, adventure_id))
        if cur.rowcount != 1:
            raise GameError.not_found("shared scene not found")
    return {"revoked": True, "token": token}


# ------------------------------------------------------ leitura pelo link
def _viewer(request: Request, row) -> str:
    """Trecho público abre sem login. Os outros pedem uma conta do servidor."""
    user = access.user_from_request(request) or ""
    if not user and not row["is_public"]:
        raise GameError(401, "unauthorized", "missing or invalid bearer token")
    return user


def _live_share(conn, token: str):
    row = conn.execute("SELECT * FROM scene_shares WHERE token=?", (token,)).fetchone()
    # Revogado, inexistente e aventura apagada respondem o mesmo 404.
    if row is None or row["revoked_at"]:
        raise GameError.not_found("shared scene not found")
    return row


@public_router.get("/shared-scenes/{token}")
def read_share(token: str, request: Request) -> dict:
    with db.session() as conn:
        row = _live_share(conn, token)
        user = _viewer(request, row)
        adv = db.get_adventure(conn, row["adventure_id"])
        if adv is None:
            raise GameError.not_found("shared scene not found")
        try:
            cut = excerpt(conn, row["adventure_id"], row["from_seq"], row["to_seq"])
        except GameError:
            # Os turnos do trecho foram apagados depois: não há o que mostrar.
            raise GameError.not_found("shared scene not found") from None
    out = {
        "token": row["token"],
        "title": row["title"] or adv["title"],
        "adventure_title": adv["title"],
        "public": bool(row["is_public"]),
        "created_at": row["created_at"],
        **cut,
    }
    if user:
        # Nome da conta só para quem também tem conta aqui.
        out["shared_by"] = row["owner"]
    return out


@public_router.get("/shared-scenes/{token}/images/{image_id}")
def read_share_image(token: str, image_id: str, request: Request) -> FileResponse:
    """Só as imagens de cena dos turnos do trecho; qualquer outra dá 404."""
    with db.session() as conn:
        row = _live_share(conn, token)
        _viewer(request, row)
        image = conn.execute(
            "SELECT * FROM images WHERE id=? AND adventure_id=? AND action_seq BETWEEN ? AND ?",
            (image_id, row["adventure_id"], row["from_seq"], row["to_seq"])).fetchone()
    if image is None or (image["kind"] or "scene") not in _IMAGE_KINDS \
            or not str(image["media_type"] or "image/png").startswith("image/"):
        raise GameError.not_found("image not found")
    try:
        path = likeness.stored_image_path(image["file_path"])
    except OSError:
        raise GameError.not_found("image not found") from None
    if not path.is_file():
        raise GameError.not_found("image not found")
    return FileResponse(path, media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600"})
