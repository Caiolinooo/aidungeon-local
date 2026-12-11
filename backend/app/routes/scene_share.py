"""Compartilhar um trecho da aventura por link (`/c/:token`).

O link mostra SÓ os turnos escolhidos: texto, quem fala e as imagens de cena
desses turnos. Fichas, memória, turnos fora da faixa, intenções e o chat da
mesa nunca entram na resposta. Por padrão só contas deste servidor abrem o
link; sem login, só quando o trecho é marcado como público. Revogar vale
na hora.

Quem compartilha:
- o dono da aventura (e o admin), qualquer faixa;
- quem joga na mesa, só cenas de que participou: a faixa precisa ter uma ação
  dele e não pode começar antes de ele entrar na mesa. O dono regula isso com
  a regra `coop_tables.scene_share_players` (migration 061): "off" (ninguém
  além do dono), "accounts" (padrão: link só para contas do servidor) ou
  "public" (o jogador também pode abrir o link para quem não tem conta).

O que o trecho de um jogador mostra é o que o próprio jogador lê na história:
o texto dos turnos é o mesmo para toda a mesa (`db.adventure_state` não corta
turnos por leitor), e o que é de um leitor só nunca passa por aqui: conversa
particular com NPC (`npc_memories`), sussurros do chat, intenções, notas do
mestre, fatos privados e fichas ocultas. Imagem enviada por outra pessoa fica
de fora, como na galeria (`images.uploaded_by`). O link de um jogador vale
enquanto ele estiver na mesa e a regra deixar; quem criou o link e o dono
podem revogá-lo.
"""

from __future__ import annotations

import logging
import re
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import access, auth, community, db, likeness
from app.errors import GameError

log = logging.getLogger("app.scene_share")

# Dentro de /api/adventures (protegido): criar, listar, prévia e revogar.
router = APIRouter()
# Leitura do trecho: decide sozinha se exige login (ver `_open_share`).
public_router = APIRouter()

MAX_TURNS = 60
_PLAYER_TYPES = ("do", "say", "story")
_IMAGE_KINDS = ("scene", "backdrop")
_DO = re.compile(r"^>\s*You\s+([\s\S]*)$", re.IGNORECASE)
_SAY = re.compile(r'^>\s*You\s+say\s+"?([\s\S]*?)"?\s*$', re.IGNORECASE)
# Regra da mesa para quem joga sem ser o dono.
PLAYER_RULES = ("off", "accounts", "public")
PLAYER_RULE_DEFAULT = "accounts"


class RangeBody(BaseModel):
    from_seq: int = Field(ge=0)
    to_seq: int = Field(ge=0)


class ShareBody(RangeBody):
    title: str = Field(default="", max_length=120)
    public: bool = False


class SharePatch(BaseModel):
    title: str | None = Field(default=None, max_length=120)
    public: bool | None = None


class PlayersRuleBody(BaseModel):
    players: Literal["off", "accounts", "public"]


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


def excerpt(conn, adventure_id: str, from_seq: int, to_seq: int, *,
            uploads_of: str | None = None) -> dict:
    """Os turnos da faixa, já no formato que o leitor recebe.

    `uploads_of`: quando o trecho é de um jogador, só entram imagens geradas
    pelo jogo ou enviadas por ele mesmo."""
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
            "SELECT id, action_seq, kind, media_type, uploaded_by FROM images WHERE adventure_id=? "
            "AND action_seq BETWEEN ? AND ? ORDER BY created_at ASC, id ASC",
            (adventure_id, from_seq, to_seq)):
        kind = row["kind"] or "scene"
        if kind not in _IMAGE_KINDS or not str(row["media_type"] or "image/png").startswith("image/"):
            continue
        if not _upload_visible(row["uploaded_by"], uploads_of):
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


def _upload_visible(uploaded_by: str | None, viewer: str | None) -> bool:
    return viewer is None or (uploaded_by or "") in ("", viewer)


def _creator(row) -> str:
    """Quem criou o link. Linha de antes da 061 só tem o dono da aventura."""
    return row["created_by"] or row["owner"] or ""


def _share_dict(row, *, viewer: str = "", owner: bool = False) -> dict:
    creator = _creator(row)
    return {
        "created_by": creator,
        "mine": bool(viewer) and creator == viewer,
        "can_revoke": owner or (bool(viewer) and creator == viewer),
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


# ------------------------------------------------------- regra da mesa
def players_rule(conn, adventure_id: str) -> str:
    """O que quem joga na mesa pode fazer: off, accounts (padrão) ou public."""
    row = conn.execute(
        "SELECT scene_share_players FROM coop_tables WHERE adventure_id=?",
        (adventure_id,)).fetchone()
    value = row["scene_share_players"] if row else PLAYER_RULE_DEFAULT
    return value if value in PLAYER_RULES else PLAYER_RULE_DEFAULT


def set_players_rule(conn, adventure_id: str, value: str, *, by: str) -> str:
    """A linha de `coop_tables` nasce aqui se a mesa ainda não tinha configuração
    (como em `open_tables.set_flag`); a rodada simultânea continua desligada."""
    if value not in PLAYER_RULES:
        raise GameError.bad_request("invalid_rule", "players deve ser off, accounts ou public.")
    conn.execute(
        "INSERT INTO coop_tables(adventure_id, scene_share_players, updated_at, updated_by) "
        "VALUES(?,?,?,?) ON CONFLICT(adventure_id) DO UPDATE SET "
        "scene_share_players=excluded.scene_share_players",
        (adventure_id, value, db.utcnow(), by),
    )
    return players_rule(conn, adventure_id)


# ------------------------------------------------------------- quem pode
def _visible(conn, adventure_id: str, user: str) -> tuple[dict, bool]:
    """A aventura e se `user` manda nela; 404 para quem não está na mesa."""
    adv = db.get_adventure(conn, adventure_id)
    if not adv or adv.get("source") == "character_studio" \
            or not db.can_access_adventure(conn, adv, user):
        raise GameError.not_found("Aventura não encontrada.")
    return adv, db.is_adventure_owner(adv, user)


def _scope(conn, adventure_id: str, user: str) -> tuple[dict, bool]:
    """Quem pode criar e ver prévia: o dono sempre; quem só joga, enquanto a
    regra da mesa deixar."""
    adv, owner = _visible(conn, adventure_id, user)
    if not owner and players_rule(conn, adventure_id) == "off":
        raise GameError(403, "scene_share_off",
                        "o dono da mesa desligou o compartilhamento de cenas pelos jogadores")
    return adv, owner


def joined_seq(conn, adventure_id: str, user: str) -> int | None:
    """Primeiro turno escrito depois que `user` entrou na mesa (None: nenhum)."""
    row = conn.execute(
        "SELECT created_at FROM adventure_shares WHERE adventure_id=? AND username=?",
        (adventure_id, user)).fetchone()
    if row is None:
        return None
    found = conn.execute(
        "SELECT MIN(seq) FROM actions WHERE adventure_id=? AND created_at >= ?",
        (adventure_id, row["created_at"] or "")).fetchone()[0]
    return int(found) if found is not None else None


def _took_part(conn, adventure_id: str, user: str, from_seq: int, to_seq: int) -> bool:
    """Há na faixa uma ação de `user`: um turno dele, ou uma rodada simultânea
    em que ele mandou a sua parte."""
    return conn.execute(
        "SELECT 1 FROM actions a WHERE a.adventure_id=? AND a.seq BETWEEN ? AND ? AND ("
        "a.actor=? OR EXISTS(SELECT 1 FROM coop_rounds r JOIN coop_intents i ON i.round_id=r.id "
        "WHERE r.action_id=a.id AND i.username=? AND i.text!='')) LIMIT 1",
        (adventure_id, from_seq, to_seq, user, user)).fetchone() is not None


def _cut_for(conn, adv: dict, user: str, owner: bool, from_seq: int, to_seq: int) -> dict:
    """O trecho como `user` pode compartilhar; 403 se a cena não é dele."""
    cut = excerpt(conn, adv["id"], from_seq, to_seq, uploads_of=None if owner else user)
    if owner:
        return cut
    first = joined_seq(conn, adv["id"], user)
    if first is None or cut["from_seq"] < first:
        raise GameError(403, "not_your_scene",
                        "você só compartilha cenas de quando já estava na mesa")
    if not _took_part(conn, adv["id"], user, cut["from_seq"], cut["to_seq"]):
        raise GameError(403, "not_your_scene", "o trecho precisa ter pelo menos uma ação sua")
    return cut


def _player_link_state(conn, adv: dict, row) -> str | None:
    """None quando o link é do dono. Para link de jogador, a regra em vigor;
    "off" também quando ele já saiu da mesa."""
    creator = _creator(row)
    if db.is_adventure_owner(adv, creator):
        return None
    if not db.can_access_adventure(conn, adv, creator):
        return "off"
    return players_rule(conn, adv["id"])


def _is_public(row, state: str | None) -> bool:
    return bool(row["is_public"]) and state in (None, "public")


def _require_public_allowed(state: str | None) -> None:
    if state not in (None, "public"):
        raise GameError(403, "public_not_allowed",
                        "nesta mesa, o trecho de um jogador abre só para contas do servidor")


def _manageable(conn, adventure_id: str, token: str, user: str):
    """Link vivo que `user` pode mudar ou revogar: o dele, ou qualquer um se
    for o dono da mesa."""
    adv, owner = _visible(conn, adventure_id, user)
    row = conn.execute(
        "SELECT * FROM scene_shares WHERE token=? AND adventure_id=? AND revoked_at IS NULL",
        (token, adventure_id)).fetchone()
    if row is None:
        raise GameError.not_found("Cena compartilhada não encontrada.")
    if not owner and _creator(row) != user:
        raise GameError(403, "forbidden", "só quem criou o link ou o dono da mesa faz isso")
    return adv, owner, row


# --------------------------------------------------- rotas de quem joga
@router.get("/{adventure_id}/scene-shares")
def list_shares(adventure_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O dono vê todos os links da aventura; quem joga, só os seus (e continua
    vendo-os com a regra desligada, para poder revogar)."""
    with db.session() as conn:
        adv, owner = _visible(conn, adventure_id, info.user)
        rows = conn.execute(
            "SELECT * FROM scene_shares WHERE adventure_id=? AND revoked_at IS NULL "
            "ORDER BY created_at DESC", (adventure_id,)).fetchall()
        if not owner:
            rows = [row for row in rows if _creator(row) == info.user]
        bounds = conn.execute(
            "SELECT MIN(seq) AS first, MAX(seq) AS last FROM actions WHERE adventure_id=?",
            (adventure_id,)).fetchone()
        first, last = bounds["first"], bounds["last"]
        rule = players_rule(conn, adventure_id)
        if not owner:
            # A faixa de quem joga começa quando ele entrou na mesa.
            first = joined_seq(conn, adventure_id, info.user)
            if first is None:
                last = None
        shares = []
        for row in rows:
            state = _player_link_state(conn, adv, row)
            shares.append({**_share_dict(row, viewer=info.user, owner=owner),
                           "public": _is_public(row, state), "paused": state == "off",
                           "can_public": state in (None, "public")})
    return {"shares": shares, "first_seq": first, "last_seq": last,
            "max_turns": MAX_TURNS, "is_owner": owner, "players": rule,
            "can_share": owner or rule != "off",
            "can_public": owner or rule == "public"}


@router.put("/{adventure_id}/scene-shares/players")
def put_players_rule(adventure_id: str, body: PlayersRuleBody,
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Regra da mesa: quem joga pode compartilhar cenas? Só o dono muda."""
    with db.session() as conn:
        _adv, owner = _visible(conn, adventure_id, info.user)
        if not owner:
            raise GameError(403, "forbidden", "só o dono da mesa muda essa regra")
        return {"players": set_players_rule(conn, adventure_id, body.players, by=info.user)}


@router.post("/{adventure_id}/scene-shares/preview")
def preview_share(adventure_id: str, body: RangeBody,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Exatamente o que o link vai mostrar, antes de existir link."""
    with db.session() as conn:
        adv, owner = _scope(conn, adventure_id, info.user)
        return {"adventure_title": adv["title"],
                **_cut_for(conn, adv, info.user, owner, body.from_seq, body.to_seq)}


@router.post("/{adventure_id}/scene-shares", status_code=201)
def create_share(adventure_id: str, body: ShareBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv, owner = _scope(conn, adventure_id, info.user)
        cut = _cut_for(conn, adv, info.user, owner, body.from_seq, body.to_seq)
        if body.public:
            _require_public_allowed(None if owner else players_rule(conn, adventure_id))
        token = secrets.token_urlsafe(18)
        conn.execute(
            "INSERT INTO scene_shares(token, adventure_id, owner, from_seq, to_seq, title, "
            "is_public, created_at, created_by) VALUES(?,?,?,?,?,?,?,?,?)",
            (token, adventure_id, adv.get("owner") or info.user, cut["from_seq"],
             cut["to_seq"], " ".join(body.title.split()), int(body.public), db.utcnow(),
             info.user),
        )
        if not owner:
            # O dono fica sabendo na hora e pode revogar.
            community.notify(conn, adv.get("owner") or "", "scene_share", {
                "adventure_id": adventure_id, "title": adv.get("title") or "",
                "by": info.user, "turns": cut["turns"],
            })
        row = conn.execute("SELECT * FROM scene_shares WHERE token=?", (token,)).fetchone()
    log.info("scene_share: %s shared %s..%s of %s", info.user, cut["from_seq"],
             cut["to_seq"], adventure_id)
    return _share_dict(row, viewer=info.user, owner=owner)


@router.patch("/{adventure_id}/scene-shares/{token}")
def patch_share(adventure_id: str, token: str, body: SharePatch,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv, owner, row = _manageable(conn, adventure_id, token, info.user)
        if body.title is not None:
            conn.execute("UPDATE scene_shares SET title=? WHERE token=?",
                         (" ".join(body.title.split()), token))
        if body.public is not None:
            if body.public:
                _require_public_allowed(_player_link_state(conn, adv, row))
            conn.execute("UPDATE scene_shares SET is_public=? WHERE token=?",
                         (int(body.public), token))
        row = conn.execute("SELECT * FROM scene_shares WHERE token=?", (token,)).fetchone()
    return _share_dict(row, viewer=info.user, owner=owner)


@router.delete("/{adventure_id}/scene-shares/{token}")
def revoke_share(adventure_id: str, token: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Quem criou o link e o dono da mesa revogam. Vale mesmo com a regra
    desligada: o jogador sempre tira do ar o que ele mesmo abriu."""
    with db.session() as conn:
        _manageable(conn, adventure_id, token, info.user)
        cur = conn.execute(
            "UPDATE scene_shares SET revoked_at=? WHERE token=? AND adventure_id=? "
            "AND revoked_at IS NULL", (db.utcnow(), token, adventure_id))
        if cur.rowcount != 1:
            raise GameError.not_found("Cena compartilhada não encontrada.")
    return {"revoked": True, "token": token}


# ------------------------------------------------------ leitura pelo link
def _open_share(conn, token: str, request: Request) -> tuple:
    """(linha, aventura, leitor, regra do link). Revogado, inexistente, aventura
    apagada e link de jogador fora da regra respondem o mesmo 404."""
    row = conn.execute("SELECT * FROM scene_shares WHERE token=?", (token,)).fetchone()
    if row is None or row["revoked_at"]:
        raise GameError.not_found("Cena compartilhada não encontrada.")
    adv = db.get_adventure(conn, row["adventure_id"])
    if adv is None:
        raise GameError.not_found("Cena compartilhada não encontrada.")
    state = _player_link_state(conn, adv, row)
    if state == "off":
        raise GameError.not_found("Cena compartilhada não encontrada.")
    # Trecho público abre sem login. Os outros pedem uma conta do servidor.
    user = access.user_from_request(request) or ""
    if not user and not _is_public(row, state):
        raise GameError(401, "unauthorized", "Token de acesso ausente ou inválido.")
    return row, adv, user, state


def _uploads_of(row, state: str | None) -> str | None:
    return None if state is None else _creator(row)


@public_router.get("/shared-scenes/{token}")
def read_share(token: str, request: Request) -> dict:
    with db.session() as conn:
        row, adv, user, state = _open_share(conn, token, request)
        try:
            cut = excerpt(conn, row["adventure_id"], row["from_seq"], row["to_seq"],
                          uploads_of=_uploads_of(row, state))
        except GameError:
            # Os turnos do trecho foram apagados depois: não há o que mostrar.
            raise GameError.not_found("Cena compartilhada não encontrada.") from None
    out = {
        "token": row["token"],
        "title": row["title"] or adv["title"],
        "adventure_title": adv["title"],
        "public": _is_public(row, state),
        "created_at": row["created_at"],
        **cut,
    }
    if user:
        # Nome da conta só para quem também tem conta aqui.
        out["shared_by"] = _creator(row)
    return out


@public_router.get("/shared-scenes/{token}/images/{image_id}")
def read_share_image(token: str, image_id: str, request: Request) -> FileResponse:
    """Só as imagens de cena dos turnos do trecho; qualquer outra dá 404."""
    with db.session() as conn:
        row, _adv, _user, state = _open_share(conn, token, request)
        image = conn.execute(
            "SELECT * FROM images WHERE id=? AND adventure_id=? AND action_seq BETWEEN ? AND ?",
            (image_id, row["adventure_id"], row["from_seq"], row["to_seq"])).fetchone()
    if image is None or (image["kind"] or "scene") not in _IMAGE_KINDS \
            or not str(image["media_type"] or "image/png").startswith("image/") \
            or not _upload_visible(image["uploaded_by"], _uploads_of(row, state)):
        raise GameError.not_found("Imagem não encontrada.")
    try:
        path = likeness.stored_image_path(image["file_path"])
    except OSError:
        raise GameError.not_found("Imagem não encontrada.") from None
    if not path.is_file():
        raise GameError.not_found("Imagem não encontrada.")
    return FileResponse(path, media_type="image/png",
                        headers={"Cache-Control": "private, max-age=3600"})
