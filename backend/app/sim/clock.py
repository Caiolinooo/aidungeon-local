"""Relógio do mundo em toda aventura. A prosa manda na hora e o relógio nunca volta. Sem LLM."""

from __future__ import annotations

import re

from app.sim.state import fold

DAY = 1440
_LATE = 180  # alvo absoluto até 3h atrás já passou; mais que isso é o dia seguinte

_ACTION_MINUTES = {"say": 5, "do": 15, "story": 10, "continue": 10}
_DEFAULT_MINUTES = 10
_MAX_HOURS_MINUTES = 720

# --- palavras do jogador (texto já sem acento, `fold`) ------------------------
# Fala entre aspas não é ação; travessão de diálogo só na narração (`narration_only`).
_QUOTED = re.compile(r'"[^"\n]*"|“[^”\n]*”|«[^»\n]*»')
# Oração: pontuação ou conjunção. A negação só vale dentro dela.
_CLAUSE = re.compile(r"[.,;:!?()\[\]\n]+|\s(?:e|mas|porem|and|but|then)\s")
_WORD = re.compile(r"[a-z0-9']+")
NEGATION = frozenset("nao nunca sem nem jamais recuso without don't dont not never".split())
_NEGATION_WINDOW = 3
# Só verbo do jogador: "dormitório", "espero que" e "esperança" não passam horas.
_SLEEP_VERB = re.compile(
    r"\b(?:durmo|dormimos|cochilo|cochilamos|adormeco|tiro um cochilo"
    r"|(?:vou|vamos|tento|decido|resolvo) (?:me deitar para |deitar para )?dormir"
    r"|(?:me )?deito(?:-me)? (?:para|pra) dormir|i sleep|sleep|go to sleep|take a nap|nap)\b")
_WAIT_VERB = re.compile(r"\b(?:espero|esperamos|aguardo|aguardamos|i wait|wait|waiting)\b(?! que\b)")
_TRAVEL_VERB = re.compile(r"\b(?:viajo|viajamos|(?:sigo|seguimos) (?:viagem|jornada|a jornada)"
                          r"|i travel|travel|travelling|traveling)\b")
_REST_VERB = re.compile(r"\b(?:descanso|descansamos|repouso|repousamos|i rest|rest)\b")
_HOURS_RE = re.compile(r"(\d+)\s*(?:horas?|hours?)\b")
_DURATION_RE = re.compile(r"\b(?:por|durante|apos|depois de|for)\s+(?:mais\s+|cerca de\s+|umas?\s+|about\s+)?"
                          r"(\d+)\s*(?:horas?|hours?)\b")
# "Até de manhã" do jogador, junto de dormir, esperar ou descansar: acorda às 8h.
_UNTIL_MORNING = re.compile(
    r"\b(?:ate (?:de |a |o )?(?:manha|amanhecer|raiar do dia|dia seguinte)|a noite (?:toda|inteira)"
    r"|until (?:morning|dawn|daybreak)|through the night|all night)\b")
# Precedência: horas explícitas, dormir, viajar, esperar.
_WORD_MINUTES = ((_SLEEP_VERB, 480), (_TRAVEL_VERB, 240), (_WAIT_VERB, 60))


def strip_quotes(text: str) -> str:
    """O texto sem o que está entre aspas ("", “”, «»)."""
    return _QUOTED.sub(" ", text or "")


def narration_only(text: str) -> str:
    """Só a narração: sem aspas e sem a fala de travessão.

    Numa linha que começa com — ou –, os trechos de índice ímpar ao dividir pelo
    travessão são fala ("— Vamos — diz ela." fica " diz ela.").
    """
    lines = []
    for line in strip_quotes(text).split("\n"):
        if line.lstrip().startswith(("—", "–")):
            parts = re.split(r"[—–]", line)
            line = " ".join(part for index, part in enumerate(parts) if index % 2 == 0)
        lines.append(line)
    return "\n".join(lines)


def clauses(folded: str) -> list[str]:
    """Orações de um texto já sem acento."""
    return [part for part in _CLAUSE.split(folded or "") if part and part.strip()]


def affirmed(clause: str, pattern: re.Pattern) -> re.Match | None:
    """O primeiro acerto do padrão sem negação nas 3 palavras antes, na mesma oração."""
    for match in pattern.finditer(clause):
        before = _WORD.findall(clause[:match.start()])[-_NEGATION_WINDOW:]
        if not NEGATION.intersection(before):
            return match
    return None


def _hours_minutes(digits: str) -> int:
    return min(_MAX_HOURS_MINUTES, (int(digits) if len(digits) <= 6 else 10**6) * 60)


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


# Só para criar o relógio: o período do dia que a abertura cita. Não move o relógio depois.
_START_PERIODS = tuple(
    (re.compile(rf"\b(?:{words})\b", re.IGNORECASE), minute) for words, minute in (
        (r"(?:ao |no )?(?:fim|final|cair) da tarde|late afternoon", 1080),
        (r"(?:à|de|pela) tarde|afternoon", 900),
        (r"(?:de|pela) manhã|in the morning", 540),
        (r"madrugada", 180),
        (r"(?:à|de|pela) noite|at night", 1260),
    ))


def _start_minute(recent_text: str) -> int:
    # Import tardio: scene puxa jobs, que puxa game_engine, que usa este módulo.
    from app.scene import atmosphere_of

    last: tuple[int, int] | None = None
    for pattern, target in (*_PROSE_RE, *_START_PERIODS):
        if target == "relative":
            continue
        minute = target[1] if isinstance(target, tuple) else target
        for match in pattern.finditer(recent_text or ""):
            if last is None or match.start() > last[0]:
                last = (match.start(), minute)
    if last is not None:
        return last[1]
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
    """Minutos de um turno sem motor de regras: tipo de ação, ou verbos do jogador.

    Fala sempre gasta os minutos de fala. Horas explícitas valem com duração
    ("por 2 horas") ou com verbo de espera, sono, viagem ou descanso na mesma oração
    ("Espero 12 horas"); "às 11 horas" não. Negação e texto entre aspas anulam.
    """
    if action_type == "say":
        return _ACTION_MINUTES["say"]
    parts = clauses(fold(strip_quotes(text)))
    for clause in parts:
        duration = affirmed(clause, _DURATION_RE)
        if duration:
            return _hours_minutes(duration.group(1))
        hours = affirmed(clause, _HOURS_RE)
        if hours and any(affirmed(clause, verb) for verb in (_SLEEP_VERB, _WAIT_VERB, _TRAVEL_VERB, _REST_VERB)):
            return _hours_minutes(hours.group(1))
    for pattern, minutes in _WORD_MINUTES:
        if any(affirmed(clause, pattern) for clause in parts):
            return minutes
    return _ACTION_MINUTES.get(action_type or "continue", _DEFAULT_MINUTES)


def until_morning(action_type: str | None, text: str) -> bool:
    """O jogador dorme, espera ou descansa "até de manhã" / "a noite toda"."""
    if action_type == "say":
        return False
    for clause in clauses(fold(strip_quotes(text or ""))):
        if affirmed(clause, _UNTIL_MORNING) and any(
                affirmed(clause, verb) for verb in (_SLEEP_VERB, _WAIT_VERB, _REST_VERB)):
            return True
    return False


def prose_target(text: str, minute: int, *, day: int = 1, start: int | None = None) -> tuple[int, int] | None:
    """(dias à frente, minuto do dia) da última marca de tempo da prosa, ou None.

    Fala (aspas e travessão) não conta. `day` e `minute` são o agora; `start`, o
    minuto absoluto em que o turno começou (padrão: o agora). "Na manhã seguinte"
    é às 8h do dia seguinte ao começo do turno, ou do mesmo dia se o turno começou
    antes das 6h, e só anda se essa hora ainda não passou.
    """
    last: tuple[int, object] | None = None
    prose = narration_only(text or "")
    for pattern, target in _PROSE_RE:
        for match in pattern.finditer(prose):
            if last is None or match.start() >= last[0]:
                last = (match.start(), target)
    if last is None:
        return None
    minute = _int(minute, 0) % DAY
    day = max(1, _int(day, 1))
    target = last[1]
    if target == "relative":
        days, at = divmod(minute + _LATE, DAY)
        return days, at
    if isinstance(target, tuple):
        current = (day - 1) * DAY + minute
        begun = current if start is None else max(0, _int(start, current))
        base = begun // DAY + (1 if begun % DAY >= 360 else 0)
        goal = base * DAY + target[1]
        if goal <= current:
            return None
        return base - (day - 1), target[1]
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
                    *, engine_advanced: bool, start: int | None = None) -> dict:
    """Passa o tempo do turno e depois segue a hora dita na narração.

    `start`: minuto absoluto em que o turno começou, quando o motor já andou o
    relógio antes daqui (padrão: o agora, antes do passo do turno).
    """
    ensure(state)
    begun = now(state) if start is None else _int(start, now(state))
    step = advance(state, 0 if engine_advanced else turn_minutes(action_type, player_text))
    crossed = step["crossed_midnight"]
    jumped = False
    target = prose_target(narration, state["life"]["minute"], day=state["life"]["day"], start=begun)
    if target is None and until_morning(action_type, player_text):
        # Sem hora na narração, "durmo até de manhã" vale como "na manhã seguinte".
        target = prose_target("na manhã seguinte", state["life"]["minute"],
                              day=state["life"]["day"], start=begun)
    if target is not None:
        days, at = target
        jump = advance(state, days * DAY + at - state["life"]["minute"])
        jumped = jump["to"] > jump["from"]
        crossed = crossed or jump["crossed_midnight"]
    return {"now": now(state), "crossed_midnight": crossed, "jumped": jumped}
