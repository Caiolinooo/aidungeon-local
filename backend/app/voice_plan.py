"""Quem fala cada trecho da narração: o narrador ou um NPC com voz própria.

A narração chega como um texto só. As falas entre aspas ("…", “…”, «…») e as
de travessão no começo da linha (— Vamos. — disse Marina.) viram trechos à
parte. Cada fala é de quem aparece ao lado dela: primeiro o nome logo depois
("…", disse Marina), depois o nome logo antes (Marina gritou: "…"). Sem nome
por perto, ou com um personagem sem voz, a fala fica com o narrador.

Sem nenhum NPC com voz citado, sai um trecho só: a narração de sempre.
"""

from __future__ import annotations

import re

from app import npc_bonds

_QUOTE = re.compile(r'"([^"\n]{1,2000})"|“([^”\n]{1,2000})”|«([^»\n]{1,2000})»')
_DASH_LINE = re.compile(r"(?m)^[ \t]*[—–―][ \t]*(\S.*)$")
# Dentro da linha de travessão, " — " separa a fala da marcação do narrador.
_DASH_SPLIT = re.compile(r"\s+[—–―]\s*")
_SENTENCE_END = re.compile(r"[.!?…\n]")
_AFTER_CHARS = 120
_BEFORE_CHARS = 160


def _speech_spans(text: str) -> list[tuple[int, int]]:
    """(início, fim) de cada fala, sem as aspas, em ordem."""
    spans: list[tuple[int, int]] = []
    for match in _QUOTE.finditer(text):
        group = next(i for i in (1, 2, 3) if match.group(i) is not None)
        spans.append((match.start(group), match.end(group)))
    for match in _DASH_LINE.finditer(text):
        line_start, line_end = match.start(1), match.end(1)
        if any(line_start <= start < line_end for start, _ in spans):
            continue  # a linha já tem aspas: valem as aspas
        cursor = line_start
        speaking = True
        for sep in _DASH_SPLIT.finditer(text, line_start, line_end):
            if speaking and sep.start() > cursor:
                spans.append((cursor, sep.start()))
            cursor = sep.end()
            speaking = not speaking
        if speaking and line_end > cursor:
            spans.append((cursor, line_end))
    spans.sort()
    return spans


def _speakers(cards: list[dict]) -> list[tuple[dict, list[str]]]:
    return [
        (card, npc_bonds._names(card))
        for card in cards
        if (card.get("type") or "") == "character" and not card.get("player_username")
    ]


def _first_named(speakers, text: str) -> dict | None:
    best, best_at = None, None
    for card, names in speakers:
        for name in names:
            at = npc_bonds._mention_at(text, name)
            if at >= 0 and (best_at is None or at < best_at):
                best, best_at = card, at
    return best


def _last_named(speakers, text: str) -> dict | None:
    best, best_at = None, -1
    for card, names in speakers:
        for name in names:
            at = npc_bonds._last_mention(text, name)
            if at > best_at:
                best, best_at = card, at
    return best


def _after(text: str, end: int, next_start: int) -> str:
    """Do fim da fala até a próxima fala ou o fim da frase."""
    stop = min(next_start, end + _AFTER_CHARS)
    chunk = text[end:stop]
    # Pula a pontuação que fecha a fala ("…", disse) antes de procurar o fim.
    lead = len(chunk) - len(chunk.lstrip('"”»,.!?… \t'))
    found = _SENTENCE_END.search(chunk, lead)
    return chunk[: found.start()] if found else chunk


def _before(text: str, start: int, prev_end: int) -> str:
    """Do começo da frase (ou da fala anterior) até a fala."""
    begin = max(prev_end, start - _BEFORE_CHARS)
    chunk = text[begin:start]
    cut = -1
    for found in _SENTENCE_END.finditer(chunk.rstrip('"“« \t')):
        cut = found.end()
    return chunk[cut + 1:] if cut >= 0 else chunk


def plan(text: str, cards: list[dict], usable, speed_of=None) -> list[dict]:
    """Trechos [{text, voice, card_id, speed}] na ordem do texto.

    `voice` None é o narrador. `usable(voice)` diz se esta pessoa pode usar a
    voz do card (clones de outra pessoa não servem). `speed_of(card)` é a
    velocidade da voz do mundo daquela ficha; o narrador fala em 1,0 e quem
    toca multiplica pela preferência de quem ouve."""
    clean = str(text or "").strip()
    if not clean:
        return []
    speakers = _speakers(cards)
    voiced = [(card, names) for card, names in speakers if str(card.get("voice") or "").strip()]
    if not voiced or _first_named(voiced, clean) is None:
        return [{"text": clean, "voice": None, "card_id": None, "speed": 1.0}]

    spans = _speech_spans(clean)
    pieces: list[dict] = []
    cursor = 0
    previous: dict | None = None
    for index, (start, end) in enumerate(spans):
        next_start = spans[index + 1][0] if index + 1 < len(spans) else len(clean)
        prev_end = spans[index - 1][1] if index else 0
        card = _first_named(speakers, _after(clean, end, next_start)) \
            or _last_named(speakers, _before(clean, start, prev_end))
        if card is None and previous is not None:
            # Mesma linha, ninguém mais citado no meio: a fala continua de quem
            # falou antes (— Vamos — disse Marina. — Agora!).
            between = clean[prev_end:start]
            if "\n" not in between and _first_named(speakers, between) in (None, previous):
                card = previous
        previous = card
        voice = str((card or {}).get("voice") or "").strip() or None
        if voice and not usable(voice):
            voice = None
        if start > cursor:
            pieces.append({"text": clean[cursor:start], "voice": None, "card_id": None, "speed": 1.0})
        pieces.append({"text": clean[start:end], "voice": voice,
                       "card_id": (card or {}).get("id") if voice else None,
                       "speed": _speed(speed_of, card) if voice else 1.0})
        cursor = end
    if cursor < len(clean):
        pieces.append({"text": clean[cursor:], "voice": None, "card_id": None, "speed": 1.0})
    return _merge(pieces)


def _speed(speed_of, card) -> float:
    try:
        value = float(speed_of(card)) if speed_of and card else 1.0
    except (TypeError, ValueError):
        return 1.0
    return round(min(2.0, max(0.5, value)), 2)


def _merge(pieces: list[dict]) -> list[dict]:
    """Junta trechos vizinhos da mesma voz (e da mesma velocidade) e larga os
    que são só pontuação."""
    merged: list[dict] = []
    for piece in pieces:
        words = " ".join(piece["text"].split()).strip('"”»“«—–― ')
        if not re.search(r"\w", words):
            continue
        if merged and merged[-1]["voice"] == piece["voice"] and merged[-1]["speed"] == piece["speed"]:
            joined = f"{merged[-1]['text']} {words}"
            merged[-1]["text"] = re.sub(r"\s+([,;:.!?…])", r"\1", joined)
            continue
        merged.append({**piece, "text": words})
    for piece in merged:
        # Marcação que sobra da fala ("…", disse Marina) não começa com vírgula.
        piece["text"] = piece["text"].lstrip(",;: ").strip()
    return [piece for piece in merged if piece["text"]]
