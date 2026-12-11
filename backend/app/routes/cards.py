"""Router /api/adventures/{id}/cards — CRUD de story cards."""

from __future__ import annotations

import json
import logging
from uuid import UUID, NAMESPACE_URL, uuid5

from pydantic import BaseModel, Field

from fastapi import APIRouter, Depends, Response

from app import auth, db, events, llm_client, npc_assets, settings_store
from app.deps import get_http_transport
from app.errors import GameError
from app.schemas import CardBulkAction, CardEnrichRequest, CardRegenerateRequest, StoryCardUpsert
from app import edit_log
from app.sim import world as sim_world

router = APIRouter()
log = logging.getLogger(__name__)


def _adventure_or_404(adventure_id: str) -> None:
    with db.session() as conn:
        if not db.get_adventure(conn, adventure_id):
            raise GameError.not_found(f"adventure {adventure_id} not found")


def _sheet_str(sheet: dict | None) -> str:
    """Ficha do body (dict) → JSON canônico p/ a coluna; None/∅ → ''."""
    return json.dumps(sheet, ensure_ascii=False) if sheet else ""


def _show_card(conn, adventure_id: str, adventure: dict, card: dict, viewer: str) -> bool:
    """Não-dono não vê location fora do mapa revelado. Dono e os outros tipos seguem."""
    if (card.get("type") or "") != "location":
        return True
    if db.is_adventure_owner(adventure, viewer):
        return True
    from app import world_map
    return world_map.location_visible(conn, adventure_id, card["id"], viewer=viewer)


def _queue_profile(conn, adventure_id: str, card: dict | None) -> None:
    """Personagem novo ou editado: perfil de vida (traços, desejos, natureza) na fila.

    A fila nunca derruba a gravação do card.
    """
    if not card or (card.get("type") or "") != "character":
        return
    try:
        from app import npc_profile
        npc_profile.enqueue_missing(conn, adventure_id)
    except Exception:
        log.warning("cards: perfil de vida não entrou na fila", exc_info=True)


def _publish_card(adventure_id: str, card_id: str, action: str) -> None:
    """Avisa a mesa depois do commit. action: created|updated|deleted|regenerated."""
    events.publish(adventure_id, "card_changed",
                   {"card_id": card_id, "action": action})


@router.post("/{adventure_id}/cards", status_code=201)
def create_card(adventure_id: str, body: StoryCardUpsert,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    _adventure_or_404(adventure_id)
    with db.session() as conn:
        card = db.insert_card(
            conn, adventure_id,
            title=body.title or "", type=body.type or "other",
            triggers=body.triggers or [], entry=body.entry or "",
            pinned=bool(body.pinned),
            use_for_character_creation=bool(body.use_for_character_creation),
            portrait_prompt=body.portrait_prompt or "",
            voice=body.voice or "", vrm_id=body.vrm_id or "",
            sheet=_sheet_str(body.sheet),
        )
        edit_log.record_card_created(conn, adventure_id, info.user, card)
        card = db.attach_portrait(conn, card)
        events.record(conn, adventure_id, "card_created", {"card_id": card["id"]}, entity_id=card["id"])
        _queue_profile(conn, adventure_id, card)
    _publish_card(adventure_id, card["id"], "created")
    return card


@router.get("/{adventure_id}/cards")
def list_cards(
    adventure_id: str,
    q: str | None = None,
    type: str | None = None,
    pinned: bool | None = None,
    info: auth.AuthInfo = Depends(auth.require_auth),
) -> list[dict]:
    _adventure_or_404(adventure_id)
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id) or {}
        visible = [
            c for c in db.list_cards(conn, adventure_id, q=q, card_type=type, pinned=pinned)
            if _show_card(conn, adventure_id, adventure, c, info.user)
        ]
        # Velocidade da voz do mundo de cada ficha com voz: quem toca a fala usa.
        from app import world_voices
        world_voices.attach_speed(adventure, visible)
        return [db.attach_portrait(conn, c) for c in visible]


@router.post("/{adventure_id}/cards/bulk")
def bulk_cards(adventure_id: str, body: CardBulkAction,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    _adventure_or_404(adventure_id)
    if body.action == "retype":
        if not body.new_type or not body.new_type.strip():
            raise GameError.bad_request("invalid_payload", "new_type is required for retype action")
    with db.session() as conn:
        new_type = body.new_type.strip() if body.new_type else None
        if body.action == "delete":
            # Um a um, pelo log de edições: cada card apagado pode voltar sozinho.
            updated_count = sum(1 for card_id in dict.fromkeys(body.card_ids)
                                if edit_log.delete_card(conn, adventure_id, card_id, info.user)[0])
        else:
            updated_count = db.bulk_cards_action(
                conn, adventure_id, body.action, body.card_ids, new_type=new_type
            )
        if updated_count:
            kind = "card_deleted" if body.action == "delete" else "card_updated"
            for card_id in body.card_ids:
                events.record(conn, adventure_id, kind, {"card_id": card_id}, entity_id=card_id)
    if updated_count:
        kind = "deleted" if body.action == "delete" else "updated"
        for card_id in body.card_ids:
            _publish_card(adventure_id, card_id, kind)
    return {"updated": updated_count, "action": body.action}


@router.get("/{adventure_id}/cards/{card_id}")
def get_card(adventure_id: str, card_id: str,
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        card = db.get_card(conn, adventure_id, card_id)
        if card:
            adventure = db.get_adventure(conn, adventure_id) or {}
            if not _show_card(conn, adventure_id, adventure, card, info.user):
                card = None
            else:
                db.attach_portrait(conn, card)
    if not card:
        raise GameError.not_found(f"card {card_id} not found")
    return card


@router.patch("/{adventure_id}/cards/{card_id}")
def update_card(adventure_id: str, card_id: str, body: StoryCardUpsert,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    fields = body.model_dump(exclude_unset=True)
    with db.session() as conn:
        current = db.get_card(conn, adventure_id, card_id)
        if current and "sheet" in fields:
            fields["sheet"] = db._merge_player_sheet(
                current.get("sheet") or "", _sheet_str(fields["sheet"]))
        card = db.update_card(conn, adventure_id, card_id, fields)
        if card and ("voice_id" in fields or "voice" in fields):
            # Voz do mundo: `voice_id` liga a ficha a ela; voz trocada à mão desfaz a ligação.
            from app import world_voices
            world_voices.link_card(conn, db.get_adventure(conn, adventure_id), card_id,
                                   fields.get("voice_id"))
            card = db.get_card(conn, adventure_id, card_id)
        if card and "sheet" in fields:
            try:
                from app import portrait_sync
                portrait_sync.sync_card(conn, adventure_id, card_id)
                card = db.get_card(conn, adventure_id, card_id)
            except Exception:
                pass
        if card:
            edit_log.record_card(conn, adventure_id, info.user, current, card)
            db.attach_portrait(conn, card)
            events.record(conn, adventure_id, "card_updated", {"card_id": card_id}, entity_id=card_id)
            _queue_profile(conn, adventure_id, card)
    if not card:
        raise GameError.not_found(f"card {card_id} not found")
    _publish_card(adventure_id, card_id, "updated")
    return card


def _card_or_404(conn, adventure_id: str, card_id: str) -> tuple[dict, dict]:
    adv = db.get_adventure(conn, adventure_id)
    if not adv:
        raise GameError.not_found(f"adventure {adventure_id} not found")
    card = db.get_card(conn, adventure_id, card_id)
    if not card:
        raise GameError.not_found(f"card {card_id} not found")
    return adv, card


@router.post("/{adventure_id}/cards/{card_id}/regenerate")
def regenerate_card(adventure_id: str, card_id: str, body: CardRegenerateRequest,
                    transport=Depends(get_http_transport)) -> dict:
    """Regenera um campo da ficha, ou os nove textos vivos."""
    with db.session() as conn:
        adv, card = _card_or_404(conn, adventure_id, card_id)
        llm_cfg = settings_store.effective_llm_settings(conn)
        try:
            result = npc_assets.regenerate_card(
                conn, adv, card, llm_cfg, scope=body.scope, field=body.field,
                overwrite=body.overwrite, transport=transport,
            )
        except llm_client.LlmError as exc:
            raise GameError(503, "llm_unreachable", "LLM service unavailable") from exc
    _publish_card(adventure_id, card_id, "regenerated")
    return result


@router.post("/{adventure_id}/cards/{card_id}/enrich")
def enrich_card(adventure_id: str, card_id: str, body: CardEnrichRequest | None = None,
                transport=Depends(get_http_transport)) -> dict:
    """Preenche ficha e retrato; com web_search, fundamenta fatos na internet."""
    with db.session() as conn:
        adv, card = _card_or_404(conn, adventure_id, card_id)
        llm_cfg = settings_store.effective_llm_settings(conn)
        try:
            card = npc_assets.enrich_card(
                conn, adv, card, llm_cfg, transport=transport,
                web_search=bool(body and body.web_search),
            )
        except llm_client.LlmError as exc:
            raise GameError(503, "llm_unreachable", "LLM service unavailable") from exc
        card = db.attach_portrait(conn, card)
    _publish_card(adventure_id, card_id, "updated")
    return card


class NpcMessage(BaseModel):
    text: str = Field(min_length=1, max_length=1400)
    request_id: UUID


def _chat_access(conn, adventure_id: str, card_id: str, viewer: str) -> tuple[dict, dict]:
    """Aventura e card para a conversa. Quem não vê o card toma o mesmo 404."""
    adv, card = _card_or_404(conn, adventure_id, card_id)
    if not _show_card(conn, adventure_id, adv, card, viewer):
        raise GameError.not_found(f"card {card_id} not found")
    return adv, card


@router.get("/{adventure_id}/cards/{card_id}/chat")
def get_npc_chat(adventure_id: str, card_id: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Só as falas de quem pede: a conversa de cada jogador com o NPC é particular."""
    from app import npc_chat
    with db.session() as conn:
        adv, _card = _chat_access(conn, adventure_id, card_id, info.user)
        rows = npc_chat.own_dialogue(conn, adv, card_id, info.user, 100)
        return {"lines": [row["text"] for row in reversed(rows)]}


@router.get("/{adventure_id}/cards/{card_id}/chat/starters")
def get_npc_chat_starters(adventure_id: str, card_id: str,
                          info: auth.AuthInfo = Depends(auth.require_auth),
                          transport=Depends(get_http_transport)) -> dict:
    """Três frases curtas para abrir a conversa. Não envia nem grava nada."""
    from app import npc_chat, npc_life
    with db.session() as conn:
        _adv, card = _chat_access(conn, adventure_id, card_id, info.user)
        if card["type"] != "character" or card.get("player_username") or not npc_life._can_act(card):
            return {"starters": [], "source": "none"}
    return npc_chat.starters(db.session, adventure_id, card_id, info.user, transport) \
        or {"starters": [], "source": "none"}


@router.post("/{adventure_id}/cards/{card_id}/chat")
def talk_to_npc(adventure_id: str, card_id: str, body: NpcMessage,
                info: auth.AuthInfo = Depends(auth.require_auth),
                transport=Depends(get_http_transport)) -> dict:
    from app import npc_chat, npc_life
    message = body.text.strip()
    if not message:
        raise GameError.bad_request("empty_message", "Escreva uma mensagem.")
    mid = uuid5(NAMESPACE_URL, json.dumps([adventure_id, card_id, info.user, str(body.request_id)])).hex
    with db.session() as conn:
        adv, card = _chat_access(conn, adventure_id, card_id, info.user)
        if card["type"] != "character" or card.get("player_username") or not npc_life._can_act(card):
            raise GameError(409, "unavailable", "Este personagem não pode conversar agora.")
        saved = conn.execute("SELECT text FROM npc_memories WHERE id=?", (mid,)).fetchone()
        if saved:
            return {"text": saved["text"]}
        # A conversa anterior que volta ao modelo é só a deste jogador.
        history = npc_chat.own_dialogue(conn, adv, card_id, info.user, 6)
        last_chat = history[0] if history else None
        memories = npc_life.list_memories(conn, adventure_id, card_id, limit=12)
        recent = conn.execute("SELECT text FROM actions WHERE adventure_id=? AND type IN ('start','story','continue') "
                              "ORDER BY seq DESC LIMIT 3", (adventure_id,)).fetchall()
        player = db.player_character(conn, adventure_id, info.user) or {}
        speaker = player.get("title") or info.user
        cfg = settings_store.effective_llm_settings(conn)
    sheet = npc_assets.parse_sheet(card.get("sheet"))
    context = {"personagem": card["title"], "perfil": card["entry"],
               "personalidade": sheet.get("personality"), "interlocutor": speaker,
               "premissa": (adv.get("plot_essentials") or "")[:1500],
               "cena": [row["text"][-600:] for row in reversed(recent)],
               "memorias": [m["text"][:800] for m in reversed(memories) if m["kind"] != "dialogue"]}
    messages = [{"role": "system", "content": "Interprete somente o NPC em conversa. Responda à última "
                 "fala no idioma do interlocutor. Respeite o que sabe, lembra e deseja. Pode fazer promessas. "
                 "Não avance o tempo, não resolva ações e não fale pelo jogador. Contexto da ficção:\n"
                 + json.dumps(context, ensure_ascii=False)}]
    messages[0]["content"] += sim_world.task_instructions(adv, "dialogue", block=True)
    for row in reversed(history):
        question, separator, answer = row["text"].partition(f"\n{card['title']}: ")
        if separator:
            messages.extend([{"role": "user", "content": question}, {"role": "assistant", "content": answer}])
    messages.append({"role": "user", "content": f"{speaker}: {message}"})
    try:
        reply = llm_client.chat_completion(cfg, messages, role="assistant", max_tokens=260, transport=transport).strip()
    except llm_client.LlmError as exc:
        raise GameError(503, exc.code, exc.message) from exc
    if not reply:
        raise GameError(502, "empty_reply", "O personagem não respondeu. Tente novamente.")
    line = f"{speaker}: {message}\n{card['title']}: {reply}"
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        adv, _card = _chat_access(conn, adventure_id, card_id, info.user)
        saved = conn.execute("SELECT text FROM npc_memories WHERE id=?", (mid,)).fetchone()
        if saved:
            return {"text": saved["text"]}
        # Só uma fala deste mesmo jogador (outra aba) invalida a resposta; a
        # conversa de outro jogador com o NPC não interfere nem aparece aqui.
        latest = npc_chat.own_dialogue(conn, adv, card_id, info.user, 1)
        if (latest[0] if latest else {}).get("id") != (last_chat or {}).get("id"):
            raise GameError.conflict("chat_changed", "Outra fala chegou enquanto o personagem respondia. Tente novamente.")
        npc_chat.save_line(conn, adventure_id, card_id, info.user, line, mid)
    return {"text": line}


@router.get("/{adventure_id}/cards/{card_id}/memories")
def list_card_memories(adventure_id: str, card_id: str,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import npc_chat
    with db.session() as conn:
        adv = db.get_adventure(conn, adventure_id)
        if not adv or not db.get_card(conn, adventure_id, card_id):
            raise GameError.not_found(f"card {card_id} not found")
        # Conversa particular de outro jogador não entra na ficha de ninguém.
        return {"memories": npc_chat.visible_memories(conn, adv, card_id, info.user, limit=20)}


@router.delete("/{adventure_id}/cards/{card_id}/portrait", status_code=204)
def delete_portrait(adventure_id: str, card_id: str) -> Response:
    """Apaga o retrato e a âncora. 204 mesmo se já não havia imagem."""
    with db.session() as conn:
        card = db.get_card(conn, adventure_id, card_id)
        if not card:
            raise GameError.not_found(f"card {card_id} not found")
        seen: list[str] = []
        for key in ("portrait_image_id", "portrait_anchor_id"):
            image_id = str(card.get(key) or "")
            if image_id and image_id not in seen:
                seen.append(image_id)
        for image_id in seen:
            db.delete_image(conn, image_id)
        db.clear_card_portrait(conn, card_id)
    _publish_card(adventure_id, card_id, "updated")
    return Response(status_code=204)


@router.delete("/{adventure_id}/cards/{card_id}", status_code=204)
def delete_card(adventure_id: str, card_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> Response:
    with db.session() as conn:
        ok, _edit_id = edit_log.delete_card(conn, adventure_id, card_id, info.user)
        if ok:
            events.record(conn, adventure_id, "card_deleted", {"card_id": card_id}, entity_id=card_id)
    if not ok:
        raise GameError.not_found(f"card {card_id} not found")
    _publish_card(adventure_id, card_id, "deleted")
    return Response(status_code=204)

