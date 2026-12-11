"""Conversa particular com um NPC: de quem é cada fala e as frases de abertura.

Cada linha de conversa é uma memória `dialogue` do NPC com o `username` de quem
falou. O histórico que a tela mostra, e o que volta ao modelo como conversa
anterior, é só o de quem está perguntando. O narrador não passa por aqui: ele
lê as memórias do NPC inteiras (`context_builder`), então uma promessa feita em
particular vale na cena seguinte.

Linhas antigas, gravadas antes de a coluna existir, não têm dono. Elas aparecem
para quem tem o nome de quem fala no começo da linha, e para o dono de uma
aventura sem convidados.
"""

from __future__ import annotations

import json
import logging
import re
import threading

from app import db, llm_client

log = logging.getLogger("aidungeon.npc_chat")

STARTER_COUNT = 3
STARTER_CHARS = 110
_SCAN = 600  # linhas mais novas examinadas ao filtrar por dono


def speaker_names(conn, adventure_id: str, username: str) -> list[str]:
    """Como esta pessoa assina as falas: o personagem dela e o próprio login."""
    player = db.player_character(conn, adventure_id, username) if username else None
    names = [str((player or {}).get("title") or "").strip(), str(username or "").strip()]
    return [name for name in dict.fromkeys(names) if name]


def own_dialogue(conn, adventure: dict, card_id: str, viewer: str, limit: int) -> list[dict]:
    """Falas de `viewer` com o NPC, da mais nova para a mais antiga: [{id, text}]."""
    adventure_id = adventure["id"]
    rows = conn.execute(
        "SELECT id, text, username FROM npc_memories WHERE adventure_id=? AND card_id=? "
        "AND kind='dialogue' ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (adventure_id, card_id, _SCAN),
    ).fetchall()
    names = speaker_names(conn, adventure_id, viewer)
    alone = (db.is_adventure_owner(adventure, viewer)
             and not [name for name in db.adventure_participants(conn, adventure) if name != viewer])
    out: list[dict] = []
    for row in rows:
        owner = row["username"] or ""
        if owner:
            mine = owner == viewer
        else:
            text = row["text"] or ""
            mine = alone or any(text.startswith(f"{name}: ") for name in names)
        if mine:
            out.append({"id": row["id"], "text": row["text"]})
            if len(out) >= limit:
                break
    return out


def visible_memories(conn, adventure: dict, card_id: str, viewer: str, limit: int = 20) -> list[dict]:
    """Memórias do NPC para a ficha: as conversas particulares dos outros ficam de fora."""
    mine = {row["id"] for row in own_dialogue(conn, adventure, card_id, viewer, _SCAN)}
    rows = db.list_npc_memories(conn, adventure["id"], card_id, limit=limit + _SCAN)
    return [row for row in rows if row.get("kind") != "dialogue" or row.get("id") in mine][:limit]


def save_line(conn, adventure_id: str, card_id: str, username: str, text: str,
              memory_id: str) -> None:
    conn.execute(
        "INSERT INTO npc_memories(id, adventure_id, card_id, kind, text, mood, created_at, username)"
        " VALUES(?,?,?,?,?,?,?,?)",
        (memory_id, adventure_id, card_id, "dialogue", text, "", db.utcnow(), username or ""),
    )


# --------------------------------------------------------- frases de abertura
_cache_lock = threading.Lock()
_cache: dict[tuple, list[str]] = {}
_CACHE_MAX = 200


def reset() -> None:
    with _cache_lock:
        _cache.clear()


def fallback_starters(name: str) -> list[str]:
    return [
        f"{name}, tem um minuto para conversar?",
        "O que você achou do que acabou de acontecer?",
        "Preciso de um conselho seu.",
    ]


def parse_starters(content: str) -> list[str]:
    """Três frases curtas de um JSON `["...", ...]` ou `{"starters": [...]}`."""
    cleaned = re.sub(r"```(?:json)?", "", content or "").strip()
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("resposta sem lista JSON")
    raw = json.loads(cleaned[start:end + 1])
    if not isinstance(raw, list):
        raise ValueError("resposta não é uma lista")
    out: list[str] = []
    for item in raw:
        if isinstance(item, dict):
            item = item.get("text")
        text = " ".join(str(item or "").split()).strip('"“”')[:STARTER_CHARS].strip()
        if text and text not in out:
            out.append(text)
        if len(out) >= STARTER_COUNT:
            break
    if len(out) < STARTER_COUNT:
        raise ValueError("menos de três frases")
    return out


def starter_messages(card: dict, speaker: str, scene: list[str], last_line: str) -> list[dict]:
    from app import npc_assets
    sheet = npc_assets.parse_sheet(card.get("sheet"))
    context = {
        "personagem": card.get("title") or "",
        "perfil": (card.get("entry") or "")[:800],
        "personalidade": sheet.get("personality"),
        "quem_fala": speaker,
        "cena_recente": scene,
        "ultima_conversa_particular": last_line[-600:],
    }
    return [
        {"role": "system", "content": (
            "Sugira três frases curtas para o jogador abrir uma conversa particular com o "
            "personagem abaixo. Cada frase é dita pelo jogador, em primeira pessoa, no idioma "
            "da cena, com no máximo 14 palavras, e parte do que acabou de acontecer ou do que "
            "o personagem é. Varie a intenção: uma pergunta, um pedido e algo pessoal. Não "
            "responda pelo personagem. Devolva só um array JSON de três strings.\n"
            + json.dumps({k: v for k, v in context.items() if v}, ensure_ascii=False))},
        {"role": "user", "content": "Três frases de abertura."},
    ]


def starters(conn_factory, adventure_id: str, card_id: str, viewer: str, transport) -> dict:
    """{"starters": [3 frases], "source": "llm" | "fallback"}.

    Uma geração por NPC, jogador e turno (cache em memória, como as sugestões de
    ação). Se o modelo falhar, a tela recebe frases fixas e nada fica no cache.
    """
    from app import settings_store
    with conn_factory() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        card = db.get_card(conn, adventure_id, card_id) if adventure else None
        if not adventure or not card:
            return {}
        turn = db.max_seq(conn, adventure_id)
        mine = own_dialogue(conn, adventure, card_id, viewer, 1)
        key = (adventure_id, card_id, viewer, turn, (mine[0]["id"] if mine else ""))
        with _cache_lock:
            cached = _cache.get(key)
        if cached:
            return {"starters": list(cached), "source": "llm"}
        recent = conn.execute(
            "SELECT text FROM actions WHERE adventure_id=? AND type IN ('start','story','continue') "
            "ORDER BY seq DESC LIMIT 2", (adventure_id,)).fetchall()
        names = speaker_names(conn, adventure_id, viewer)
        cfg = settings_store.effective_llm_settings(conn)
    name = card.get("title") or "Personagem"
    messages = starter_messages(card, names[0] if names else "Jogador",
                                [row["text"][-500:] for row in reversed(recent)],
                                mine[0]["text"] if mine else "")
    try:
        content = llm_client.chat_completion(
            cfg, messages, role="choices", temperature=0.8, max_tokens=160, transport=transport)
        lines = parse_starters(content)
    except llm_client.LlmError as exc:
        log.info("frases de abertura: modelo indisponível (%s)", exc.code)
        return {"starters": fallback_starters(name), "source": "fallback"}
    except (ValueError, TypeError) as exc:
        log.info("frases de abertura: resposta não aproveitável (%s)", exc)
        return {"starters": fallback_starters(name), "source": "fallback"}
    with _cache_lock:
        if len(_cache) >= _CACHE_MAX:
            _cache.clear()
        _cache[key] = lines
    return {"starters": list(lines), "source": "llm"}
