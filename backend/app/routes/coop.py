"""Rotas da mesa cooperativa (rodada simultânea, chat da mesa e convite local).

Tudo sob /api/adventures/{id}/coop passa pelo middleware de acesso (quem não
participa toma 404). A entrada por código fica em /api/coop/join, fora do
caminho da aventura, porque quem entra ainda não é participante.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app import auth, coop, db, events, game_engine
from app.deps import get_http_transport
from app.errors import GameError
from app.routes import generation

router = APIRouter()
join_router = APIRouter()


class CoopConfig(BaseModel):
    enabled: bool | None = None
    absence_policy: Literal["wait", "present"] | None = None
    max_seats: int | None = Field(None, ge=coop.SEATS_MIN, le=coop.SEATS_MAX)
    round_timer_s: Literal[0, 60, 120, 300] | None = None
    turn_timeout_s: Literal[0, 60, 120, 300] | None = None
    pvp: bool | None = None
    gm_timeout: Literal["resolve", "wait"] | None = None


class TimerBody(BaseModel):
    paused: bool


class IntentBody(BaseModel):
    type: Literal["do", "say", "story"] = "do"
    text: str = Field(..., max_length=coop.MAX_INTENT)
    client_id: str = Field("", max_length=80)


class MarkBody(BaseModel):
    status: Literal["returned", "absent", "present"]
    reply: str = Field("", max_length=500)


class NoteBody(BaseModel):
    gm_note: str = Field("", max_length=1000)


class ResolveBody(BaseModel):
    round_id: str = ""


class ChatBody(BaseModel):
    text: str = Field(..., max_length=coop.MAX_CHAT)
    client_id: str = Field("", max_length=80)
    to_user: str = Field("", max_length=80)
    reply_to: int | None = Field(None, ge=1)


class ChatEdit(BaseModel):
    text: str = Field(..., max_length=coop.MAX_CHAT)


class NpcLineBody(BaseModel):
    npc_id: str = Field(..., min_length=1, max_length=64)
    text: str = Field(..., max_length=coop.MAX_NPC_LINE)


class JoinBody(BaseModel):
    code: str = Field(..., min_length=4, max_length=16)


def _visible(conn, adventure_id: str, user: str, *, passive: bool = False) -> dict:
    """`passive`: leitura de aba oculta (só para o aviso do navegador); não conta presença."""
    adv = db.get_adventure(conn, adventure_id)
    if not adv or adv.get("source") == "character_studio" \
            or not db.can_access_adventure(conn, adv, user):
        raise GameError.not_found(f"adventure {adventure_id} not found")
    if not passive:
        coop.touch(adventure_id, user)
    return adv


def _owned(conn, adventure_id: str, user: str) -> dict:
    adv = _visible(conn, adventure_id, user)
    if not db.is_adventure_owner(adv, user):
        raise GameError(403, "forbidden", "só o dono da mesa pode fazer isso")
    return adv


def _active(conn, adv: dict) -> None:
    if not coop.enabled(conn, adv["id"]):
        raise GameError.conflict("coop_disabled", "a rodada simultânea está desligada")


def _view(conn, adv: dict, user: str) -> dict:
    """Estado da mesa como `user` deve ver: texto alheio só para o dono/mestre."""
    cfg = coop.table_config(conn, adv["id"])
    owner = db.is_adventure_owner(adv, user)
    participants = db.adventure_participants(conn, adv)
    mine = coop.dead_actor(adv, user)
    out: dict[str, Any] = {
        **cfg,
        "policy_text": coop.policy_text(cfg["absence_policy"]),
        "gm_timeout_text": coop.gm_timeout_text(cfg, adv),
        "participants": participants,
        "shared": len(participants) > 1,
        "seats_taken": len(participants),
        "characters": {card["player_username"]: (card.get("title") or "").strip()
                       for card in db.list_player_characters(conn, adv["id"])},
        "me": {"username": user, "is_owner": owner,
               "is_gm": owner and bool(adv.get("dm_mode")),
               "has_character": db.player_character(conn, adv["id"], user) is not None,
               "dead": ({"character": coop._label(conn, adv["id"], user),
                         "why": coop.death_text(mine),
                         # Mesa inteira caída (ou jogo solo): não há como voltar com outro.
                         "table_over": coop.table_over(adv)} if mine else None)},
        "dm_mode": bool(adv.get("dm_mode")),
        "fallen": coop.fallen(conn, adv),
        "turn": coop.turn_view(conn, adv, user),
        "chat_rev": coop.chat_rev(conn, adv["id"]),
    }
    if owner:
        out["invites"] = coop.list_invites(conn, adv["id"])
        out["cast"] = coop.scene_cast(conn, adv["id"])
    if not cfg["enabled"]:
        return out
    rnd = coop.current_round(conn, adv["id"])
    counts = coop.tally(conn, adv, rnd)
    ok, why = coop.can_resolve(conn, adv, user, rnd, counts)
    intents = coop.list_round_intents(conn, rnd["id"])
    mine_intent = next((item for item in intents if item["username"] == user), None)
    out["round"] = {
        **{key: rnd[key] for key in ("id", "number", "status", "resolver")},
        "gm_note": rnd["gm_note"] if owner else "",
        "npc_lines": rnd["npc_lines"] if owner else [],
        "ready": counts["ready"], "waiting": counts["waiting"], "absent": counts["absent"],
        "can_resolve": ok, "blocked_reason": why,
        "timer": coop.timer_view(cfg, rnd),
        "my_intent": mine_intent,
        "intents": [item for item in intents if item["status"] == "ready"] if owner else [],
    }
    last = coop.last_resolved(conn, adv["id"])
    out["last_round"] = ({"id": last["id"], "number": last["number"],
                          "action_id": last["action_id"]} if last else None)
    return out


_emit = coop.emit
_notify = coop.notify


@router.get("/{adventure_id}/coop")
def get_coop(adventure_id: str, passive: bool = Query(False),
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    # Os lugares da mesa chegam ao motor por aqui (a morte de um não encerra a dos outros).
    coop.sync_seats(adventure_id)
    with db.session() as conn:
        adv = _visible(conn, adventure_id, info.user, passive=passive)
        skipped = coop.watch_turn(conn, adv)
        if skipped:
            adv = db.get_adventure(conn, adventure_id) or adv
        view = _view(conn, adv, info.user)
    if skipped:
        _notify(adventure_id, "", "turn")
    return view


@router.patch("/{adventure_id}/coop")
def patch_coop(adventure_id: str, body: CoopConfig,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        coop.set_config(conn, adventure_id, by=info.user, enabled_=body.enabled,
                        absence_policy=body.absence_policy, max_seats=body.max_seats,
                        round_timer_s=body.round_timer_s, turn_timeout_s=body.turn_timeout_s,
                        pvp=body.pvp, gm_timeout=body.gm_timeout,
                        players=len(db.adventure_participants(conn, adv)))
        if body.enabled:
            coop.current_round(conn, adventure_id)
        view = _view(conn, adv, info.user)
    _notify(adventure_id, info.user)
    return view


@router.put("/{adventure_id}/coop/intent")
def put_intent(adventure_id: str, body: IntentBody,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _visible(conn, adventure_id, info.user)
        _active(conn, adv)
        if adv.get("dm_mode") and db.is_adventure_owner(adv, info.user):
            raise GameError.conflict("gm_uses_note", "o mestre conduz a rodada pela nota do mestre")
        if db.player_character(conn, adventure_id, info.user) is None:
            raise GameError(428, "character_required", "crie seu personagem para jogar")
        coop.require_alive(conn, adv, info.user)
        intent = coop.submit_intent(conn, adv, info.user, type_=body.type,
                                    text=body.text, client_id=body.client_id)
        view = _view(conn, adv, info.user)
    if not intent.get("replayed"):
        _notify(adventure_id, info.user)
    return {"intent": intent, "coop": view}


@router.delete("/{adventure_id}/coop/intent")
def delete_intent(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _visible(conn, adventure_id, info.user)
        _active(conn, adv)
        coop.withdraw_intent(conn, adventure_id, info.user)
        view = _view(conn, adv, info.user)
    _notify(adventure_id, info.user)
    return view


@router.post("/{adventure_id}/coop/players/{username}")
def mark_player(adventure_id: str, username: str, body: MarkBody,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        _active(conn, adv)
        if username not in db.adventure_participants(conn, adv):
            raise GameError.not_found("player not found")
        coop.mark(conn, adventure_id, username, status=body.status, reply=body.reply)
        view = _view(conn, adv, info.user)
    _notify(adventure_id, info.user)
    return view


@router.put("/{adventure_id}/coop/note")
def put_note(adventure_id: str, body: NoteBody,
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        _active(conn, adv)
        coop.set_gm_note(conn, adventure_id, body.gm_note)
        return _view(conn, adv, info.user)


@router.put("/{adventure_id}/coop/timer")
def put_timer(adventure_id: str, body: TimerBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Dono/mestre pausa ou retoma o cronômetro da rodada aberta."""
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        _active(conn, adv)
        coop.set_timer_paused(conn, adventure_id, body.paused)
        view = _view(conn, adv, info.user)
    _notify(adventure_id, info.user)
    return view


@router.post("/{adventure_id}/coop/resolve")
async def resolve(adventure_id: str, body: ResolveBody,
                  transport: Any = Depends(get_http_transport),
                  info: auth.AuthInfo = Depends(auth.require_auth)):
    """Uma narração para a rodada inteira. Perdedores da corrida tomam 409."""
    with db.session() as conn:
        adv = _visible(conn, adventure_id, info.user)
        _active(conn, adv)

    def factory(cancel):
        with db.session() as conn:
            fresh = db.get_adventure(conn, adventure_id)
            rnd, text, actor = coop.begin(conn, fresh, info.user, body.round_id)
        _notify(adventure_id, info.user)
        try:
            stream = game_engine.handle_action(
                adventure_id, "story", text, transport=transport,
                user=actor, cancel=cancel, turn_runner=coop.round_runner(rnd["id"]))
        except BaseException:
            with db.session() as conn:
                coop.reopen(conn, rnd["id"])
            raise

        def closing():
            try:
                yield from coop.watch(rnd["id"], stream)
            finally:
                _notify(adventure_id, info.user, "round")
        return closing()

    return generation._response(adventure_id, factory)


@router.get("/{adventure_id}/coop/chat")
def get_chat(adventure_id: str, after: int = Query(0, ge=0), passive: bool = Query(False),
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible(conn, adventure_id, info.user, passive=passive)
        return {"messages": coop.list_chat(conn, adventure_id, after, viewer=info.user),
                "chat_rev": coop.chat_rev(conn, adventure_id)}


@router.post("/{adventure_id}/coop/chat", status_code=201)
def post_chat(adventure_id: str, body: ChatBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _visible(conn, adventure_id, info.user)
        message = coop.post_chat(
            conn, adventure_id, info.user, body.text, body.client_id,
            to_user=body.to_user, reply_to=body.reply_to,
            participants=db.adventure_participants(conn, adv))
    _notify(adventure_id, info.user, "chat")
    return {"message": message}


@router.patch("/{adventure_id}/coop/chat/{message_id}")
def patch_chat(adventure_id: str, message_id: int, body: ChatEdit,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible(conn, adventure_id, info.user)
        message = coop.edit_chat(conn, adventure_id, info.user, message_id, body.text)
    _notify(adventure_id, info.user)
    return {"message": message}


@router.delete("/{adventure_id}/coop/chat/{message_id}")
def delete_chat(adventure_id: str, message_id: int,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _visible(conn, adventure_id, info.user)
        message = coop.delete_chat(conn, adventure_id, info.user, message_id)
    _notify(adventure_id, info.user)
    return {"message": message}


@router.post("/{adventure_id}/coop/typing", status_code=202)
def post_typing(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """"Fulano está escrevendo…": efêmero, no máximo um aviso a cada 2 s por jogador."""
    with db.session() as conn:
        _visible(conn, adventure_id, info.user)
    sent = coop.typing_allowed(adventure_id, info.user)
    if sent:
        _emit(adventure_id, "coop_typing", {"user": info.user})
    return {"sent": sent}


@router.post("/{adventure_id}/coop/turn/skip")
def post_skip_turn(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Dono: passa a vez de quem travou a mesa (modo turno)."""
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        skipped = coop.skip_turn(conn, adv, by=info.user, reason="owner")
        view = _view(conn, db.get_adventure(conn, adventure_id) or adv, info.user)
    _notify(adventure_id, info.user, "turn")
    return {"skipped": skipped, "coop": view}


@router.post("/{adventure_id}/coop/npc-line", status_code=201)
def post_npc_line(adventure_id: str, body: NpcLineBody,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Mestre fala como um NPC. Com rodada ligada, a fala entra no texto da rodada;
    sem rodada, vira uma linha da história atribuída ao NPC (sem gastar narração)."""
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        if coop.enabled(conn, adventure_id):
            coop.add_npc_line(conn, adventure_id, body.npc_id, body.text)
            view = _view(conn, adv, info.user)
            action = None
        else:
            name, text = coop.npc_for_line(conn, adventure_id, body.npc_id, body.text)
            view = None
    if view is None:
        game_engine._refuse_if_ended(adv)
        if game_engine.is_generation_active(adventure_id):
            raise GameError.conflict("generation_in_progress", "espere a narração terminar")
        with game_engine.appending(adventure_id) as conn:
            action = game_engine.append_action(
                conn, adventure_id, "story", coop.npc_line_text(name, text), actor=info.user)
            db.merge_action_rules(conn, action["id"], {"npc_line": {"npc": name}})
            events.record(conn, adventure_id, "player_action", action, actor=info.user,
                          entity_id=str(action["id"]), turn_seq=action["seq"])
        with db.session() as conn:
            view = _view(conn, db.get_adventure(conn, adventure_id) or adv, info.user)
    _notify(adventure_id, info.user)
    return {"action": action, "coop": view}


@router.delete("/{adventure_id}/coop/npc-line/{index}")
def delete_npc_line(adventure_id: str, index: int,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adv = _owned(conn, adventure_id, info.user)
        _active(conn, adv)
        coop.remove_npc_line(conn, adventure_id, index)
        return _view(conn, adv, info.user)


@router.post("/{adventure_id}/coop/character/retire")
def post_retire(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Personagem morto de vez: a ficha antiga fica na história e o jogador cria
    outro personagem na mesma campanha (PUT /character, como da primeira vez)."""
    with db.session() as conn:
        _visible(conn, adventure_id, info.user)
    result = coop.retire_character(adventure_id, info.user)
    events.publish(adventure_id, "character_changed", {"username": info.user})
    _notify(adventure_id, info.user)
    return result


@router.post("/{adventure_id}/coop/invites", status_code=201)
def post_invite(adventure_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _owned(conn, adventure_id, info.user)
        return coop.create_invite(conn, adventure_id, info.user)


@router.delete("/{adventure_id}/coop/invites/{code}")
def delete_invite(adventure_id: str, code: str,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _owned(conn, adventure_id, info.user)
        if not coop.revoke_invite(conn, adventure_id, code):
            raise GameError(404, "invite_not_found", "convite inválido ou vencido")
        return {"revoked": True}


@join_router.post("/join")
def join(body: JoinBody, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Quem tem conta local entra na mesa pelo código e vai criar o personagem."""
    with db.session() as conn:
        adventure_id = coop.redeem_invite(conn, body.code)
        adv = db.get_adventure(conn, adventure_id)
        if adv is None:
            raise GameError(404, "invite_not_found", "convite inválido ou vencido")
        already = db.can_access_adventure(conn, adv, info.user)
        if not already:
            coop.require_seat(conn, adv)
            try:
                db.share_adventure(conn, adventure_id, info.user)
            except sqlite3.IntegrityError:
                already = True
            else:
                events.record(conn, adventure_id, "sharing_changed",
                              {"username": info.user, "shared": True}, actor=info.user)
        needs_character = db.player_character(conn, adventure_id, info.user) is None
    return {"adventure_id": adventure_id, "joined": not already,
            "needs_character": needs_character}
