"""POST /api/adventures/{id}/ask — perguntar ao narrador, fora da ficção.

Não grava ação, memória nem evento, e não pega o lock de geração: a história
não anda. Ver `app.ask_narrator`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import ask_narrator, auth, db, llm_client, settings_store
from app.deps import get_http_transport
from app.errors import GameError

router = APIRouter()


class AskExchange(BaseModel):
    question: str = Field(default="", max_length=ask_narrator.MAX_QUESTION)
    answer: str = Field(default="", max_length=ask_narrator.MAX_ANSWER)


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=ask_narrator.MAX_QUESTION)
    # A conversa da sessão vem do navegador: o servidor não guarda nada.
    history: list[AskExchange] = Field(default_factory=list, max_length=ask_narrator.MAX_HISTORY)


@router.post("/{adventure_id}/ask")
def ask_the_narrator(adventure_id: str, body: AskRequest,
                     transport: Any = Depends(get_http_transport),
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    question = body.question.strip()
    if not question:
        raise GameError.bad_request("empty_question", "Escreva a pergunta.")
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure or not db.can_access_adventure(conn, adventure, info.user):
            raise GameError.not_found(f"adventure {adventure_id} not found")
        cfg = settings_store.effective_llm_settings(conn)
        messages = ask_narrator.build_messages(
            conn, adventure, info.user, question,
            [row.model_dump() for row in body.history])
    try:
        answer = llm_client.chat_completion(
            cfg, messages, role="assistant", max_tokens=ask_narrator.MAX_TOKENS,
            transport=transport).strip()
    except llm_client.LlmError as exc:
        raise GameError(503, exc.code, exc.message) from exc
    if not answer:
        raise GameError(502, "empty_reply", "O narrador não respondeu. Tente novamente.")
    return {"answer": answer}
