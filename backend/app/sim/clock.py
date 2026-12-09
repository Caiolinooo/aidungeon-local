"""Relógio do mundo em toda aventura. A prosa manda na hora e o relógio nunca volta. Sem LLM."""

from __future__ import annotations

import re

DAY = 1440
_LATE = 180  # alvo absoluto até 3h atrás já passou; mais que isso é o dia seguinte

_ACTION_MINUTES = {"say": 5, "do": 15, "story": 10, "continue": 10}
_DEFAULT_MINUTES = 10
_MAX_HOURS_MINUTES = 720

# Precedência: horas explícitas, dormir, viajar, esperar.
_HOURS_RE = re.compile(r"(\d+)\s*(?:horas?|hours?)\b", re.IGNORECASE)
_WORD_MINUTES = (
    (re.compile(r"\b(?:dorm\w*|durm\w*|sleep\w*)", re.IGNORECASE), 480),
    (re.compile(r"\b(?:viaj\w*|travel\w*|jornada)", re.IGNORECASE), 240),
    (re.compile(r"\b(?:esper\w*|wait\w*)", re.IGNORECASE), 60),
)

# Marcas de tempo na narração. Inteiro é minuto do dia; tupla é (dias à frente, minuto);
# "relative" soma 3h. "noite" sozinha não move o relógio.
_PROSE_MARKS = (
    (r"amanhecer|amanheceu|ao raiar do dia|dawn|sunrise|daybreak", 360),
    (r"na manhã seguinte|no dia seguinte|next morning|the next day", (1, 480)),
    (r"meio-dia|ao meio dia|noon|midday", 720),
    (r"entardecer|p[oô]r do sol|o sol se pôs|sunset|dusk", 1080),
    (r"anoitecer|anoiteceu|a noite caiu|nightfall", 1200),
    (r"meia[- ]noite|midnight", 0),
    (r"de madrugada|madrugada adentro", 180),
    (r"horas depois|hours later", "relative"),
)
_PROSE_RE = [(re.compile(rf"\b(?:{words})\b", re.IGNORECASE), target) for words, target in _PROSE_MARKS]


def _start_minute(recent_text: str) -> int:
    # Import tardio: scene puxa jobs, que puxa game_engine, que usa este módulo.
    from app.scene import atmosphere_of

    flags = atmosphere_of(recent_text or "").split("+")
    if "night" in flags:
        return 1260
    if "day" in flags:
        return 540
    return 480


def ensure(state: dict, recent_text: str = "") -> dict:
    """`state["life"]`, criando o relógio se faltar. Não liga as necessidades."""
    life = state.get("life")
    if not isinstance(life, dict):
        life = {
            "enabled": False, "world_on": True, "day": 1, "minute": _start_minute(recent_text),
            "wage_per_hour": 5, "npcs": {}, "relations": {}, "relations_day": {},
        }
        state["life"] = life
    life["world_on"] = True
    return life


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _day_minute(life: dict) -> tuple[int, int]:
    return max(1, _int(life.get("day"), 1)), _int(life.get("minute"), 0) % DAY


def now(state: dict) -> int:
    """Minuto absoluto do jogo: (day - 1) * 1440 + minute. Sem relógio, 0."""
    life = state.get("life")
    if not isinstance(life, dict):
        return 0
    day, minute = _day_minute(life)
    return (day - 1) * DAY + minute


def turn_minutes(action_type: str | None, text: str) -> int:
    """Minutos de um turno sem motor de regras: tipo de ação, ou palavras do jogador."""
    text = text or ""
    hours = _HOURS_RE.search(text)
    if hours:
        digits = hours.group(1)
        return min(_MAX_HOURS_MINUTES, (int(digits) if len(digits) <= 6 else 10**6) * 60)
    for pattern, minutes in _WORD_MINUTES:
        if pattern.search(text):
            return minutes
    return _ACTION_MINUTES.get(action_type or "continue", _DEFAULT_MINUTES)


def prose_target(text: str, minute: int) -> tuple[int, int] | None:
    """(dias à frente, minuto do dia) da última marca de tempo da prosa, ou None."""
    last: tuple[int, object] | None = None
    for pattern, target in _PROSE_RE:
        for match in pattern.finditer(text or ""):
            if last is None or match.start() >= last[0]:
                last = (match.start(), target)
    if last is None:
        return None
    minute = _int(minute, 0) % DAY
    target = last[1]
    if target == "relative":
        days, at = divmod(minute + _LATE, DAY)
        return days, at
    if isinstance(target, tuple):
        return target
    if target > minute:
        return 0, target
    if minute - target <= _LATE:
        return None
    return 1, target


def advance(state: dict, minutes: int) -> dict:
    """Anda o relógio. Só mexe no tempo, nunca nas necessidades."""
    life = ensure(state)
    day, minute = _day_minute(life)
    start = (day - 1) * DAY + minute
    end = start + max(0, _int(minutes, 0))
    crossed = end // DAY > start // DAY
    life["day"] = end // DAY + 1
    life["minute"] = end % DAY
    if crossed:
        # Mesma virada de dia de life.advance: o teto diário de relações recomeça.
        life["relations_day"] = {}
    return {"from": start, "to": end, "day": life["day"], "crossed_midnight": crossed}


def after_narration(state: dict, action_type: str | None, player_text: str, narration: str,
                    *, engine_advanced: bool) -> dict:
    """Passa o tempo do turno e depois segue a hora dita na narração."""
    ensure(state)
    step = advance(state, 0 if engine_advanced else turn_minutes(action_type, player_text))
    crossed = step["crossed_midnight"]
    jumped = False
    target = prose_target(narration, state["life"]["minute"])
    if target is not None:
        days, at = target
        jump = advance(state, days * DAY + at - state["life"]["minute"])
        jumped = jump["to"] > jump["from"]
        crossed = crossed or jump["crossed_midnight"]
    return {"now": now(state), "crossed_midnight": crossed, "jumped": jumped}
