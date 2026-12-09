"""Ambiente da cena: clima do dia, tipo de lugar e movimento. Código puro, sem LLM.

O clima sai da seed da aventura por dia e bloco de 6 horas; a prosa vence até o
fim do dia (`weather_override`). Mundo com `climate: "nenhum"` não tem clima.
"""

from __future__ import annotations

import copy
import json
import logging
import random
import re

from app.sim import clock

log = logging.getLogger(__name__)

WEATHERS = ("limpo", "nublado", "chuva", "tempestade", "neblina", "calor", "neve")
WEATHER_LABEL = {
    "limpo": "Limpo", "nublado": "Nublado", "chuva": "Chuva", "tempestade": "Tempestade",
    "neblina": "Neblina", "calor": "Calor forte", "neve": "Neve",
}
CLIMATES = ("temperado", "tropical", "arido", "frio", "nenhum")

# Pesos do temperado por estação, na ordem de WEATHERS.
_SEASON_WEIGHTS = {
    "Primavera": (4, 3, 3, 1, 1, 0, 0),
    "Verão": (5, 2, 2, 1, 0, 3, 0),
    "Outono": (3, 4, 3, 1, 2, 0, 0),
    "Inverno": (2, 4, 2, 1, 2, 0, 2),
}
# Os outros climas multiplicam os pesos do temperado.
_CLIMATE_FACTORS = {
    "tropical": {"chuva": 2, "calor": 2, "neve": 0},
    "arido": {"limpo": 2, "calor": 3, "chuva": 0.2, "tempestade": 0.5, "neve": 0},
    "frio": {"calor": 0},
}
_COLD_SNOW_SEASONS = ("Outono", "Inverno")  # frio: neve x3
_SHIFT_CHANCE = 0.35
_SHIFT_BLOCK = 360  # o clima troca no máximo a cada 6 horas
_DAY = 1440
_NEIGHBORS = {
    "limpo": ("nublado", "calor"), "nublado": ("limpo", "chuva", "neblina"),
    "chuva": ("nublado", "tempestade"), "tempestade": ("chuva",), "neblina": ("nublado",),
    "calor": ("limpo",), "neve": ("nublado",),
}
# Dedução do clima pelo JSON do mundo (sem acento), nesta ordem. "nave" com limite
# de palavra: "navegação" não fecha o céu de um mundo de piratas.
_CLIMATE_HINTS = (
    (re.compile(r"estacao espacial|\bnaves?\b|space station|spaceship|\bbunker|subterrane"), "nenhum"),
    (re.compile(r"desert|sertao|arido"), "arido"),
    (re.compile(r"tropical|selva|jungle"), "tropical"),
    (re.compile(r"tundra|geleira|inverno eterno|glacier"), "frio"),
)
_HINT_CHARS = 4000

# Clima na prosa, palavra inteira (sem acento): "never" não é neve, "terrain" não é chuva.
_STORM_RE = re.compile(
    r"(?<!\w)(?:tempestades?|storms?|stormy|trovao|trovoes|trovoadas?|trovej\w*|thunder\w*)(?!\w)")
_RAIN_RE = re.compile(
    r"(?<!\w)(?:chuv\w*|chov\w*|garoa\w*|aguaceiros?|rain|rains|rainy|raining|rained|rainfall"
    r"|downpour)(?!\w)")
_SNOW_RE = re.compile(r"(?<!\w)(?:neve|neves|nevando|nevava|nevou|nevad\w*|nevasca\w*|snow\w*|blizzards?)(?!\w)")

# Tipo de lugar: (tipo, coberto, palavras sem acento). Vale o primeiro tipo da lista.
_PLACE_KINDS = (
    ("comida_bebida", True, "taverna|estalagem|bar|refeitorio|cantina|restaurante|tavern|inn|mess hall"),
    ("moradia", True, "casa|lar|quarto|cabana|apartamento|home|house|cabin"),
    ("culto", True, "templo|igreja|capela|santuario|temple|church|shrine"),
    ("seguranca", True, "quartel|guarita|prisao|cadeia|delegacia|barracks|prison"),
    ("poder", True, "palacio|castelo|fortaleza|trono|palace|castle|fortress"),
    ("perigo", True, "masmorra|caverna|ruina|covil|dungeon|cave|ruins|lair"),
    ("trabalho", True, "forja|oficina|fazenda|mina|laboratorio|forge|workshop|farm|mine|lab"),
    ("comercio", False, "mercado|loja|feira|bazar|market|shop"),
    ("encontro", False, "praca|salao|arena|plaza|square|hall"),
    ("transporte", False, "porto|cais|doca|estacao|estrada|ponte|port|dock|harbor|station|road"),
    ("ermo", False, "floresta|deserto|montanha|campo|selva|rio|riacho|corrego|lago|lagoa|cachoeira"
             "|cascata|praia|bosque|clareira|trilha|pantano|brejo|forest|desert|mountain|wilds"
             "|river|creek|stream|lake|waterfall|beach|woods|clearing|trail|swamp"),
)
_PLACE_RE = tuple(
    (kind, covered, re.compile(rf"(?<!\w)(?:{words})(?:s|es)?(?!\w)"))
    for kind, covered, words in _PLACE_KINDS
)
PLACE_KINDS = tuple(kind for kind, _covered, _words in _PLACE_KINDS) + ("outro",)
_COVERED = {kind: covered for kind, covered, _words in _PLACE_KINDS}
_KIND_TEXT = {"comida_bebida": "comida e bebida", "comercio": "comércio", "seguranca": "segurança"}

# Movimento: base 0 nos lugares quietos; nos outros, 2 no horário cheio [início, fim) e 1 fora.
CROWD_LEVELS = ("vazio", "pouco movimento", "movimentado", "cheio")
_QUIET = ("moradia", "ermo", "perigo", "outro")
_BUSY_HOURS = {
    "comida_bebida": (18, 24), "comercio": (8, 18), "encontro": (10, 21), "transporte": (6, 19),
    "culto": (7, 12), "trabalho": (7, 18), "seguranca": (0, 24), "poder": (8, 18),
}

_NARRATOR_ACTIONS = 3
_NARRATOR_TAIL = ". Use lugar, hora e clima como textura; não os contradiga."


def _fold(text: str) -> str:
    from app.sim.state import fold
    return fold(text)


def _int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _life(state: dict) -> dict:
    life = (state or {}).get("life")
    return life if isinstance(life, dict) else {}


# --- clima -----------------------------------------------------------------

def climate_of(state: dict) -> str:
    """`climate` do mundo quando válido; senão deduzido das palavras do mundo; senão temperado."""
    world = (state or {}).get("world")
    world = world if isinstance(world, dict) else {}
    declared = world.get("climate")
    if isinstance(declared, str) and declared.strip().lower() in CLIMATES:
        return declared.strip().lower()
    text = _fold(json.dumps(world, ensure_ascii=False, default=str)[:_HINT_CHARS])
    for pattern, climate in _CLIMATE_HINTS:
        if pattern.search(text):
            return climate
    return "temperado"


def _weights(climate: str, season: str) -> dict[str, float]:
    weights = dict(zip(WEATHERS, _SEASON_WEIGHTS.get(season) or _SEASON_WEIGHTS["Primavera"]))
    for name, factor in _CLIMATE_FACTORS.get(climate, {}).items():
        weights[name] *= factor
    if climate == "frio" and season in _COLD_SNOW_SEASONS:
        weights["neve"] *= 3
    return weights


def _seed(state: dict) -> int:
    """Seed da aventura sem gravar nada. Sem seed ainda, 0 (note_prose_weather faz nascer uma)."""
    raw = (state or {}).get("rng")
    seed = raw.get("seed") if isinstance(raw, dict) else None
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        return 0
    return seed


def weather_at(state: dict) -> str | None:
    """Clima agora. None quando o mundo não tem clima. Só lê o estado."""
    climate = climate_of(state)
    if climate == "nenhum":
        return None
    life = _life(state)
    day = max(1, _int(life.get("day"), 1))
    minute = _int(life.get("minute"), 0) % _DAY
    override = life.get("weather_override")
    if (isinstance(override, dict) and _int(override.get("day"), 0) == day
            and override.get("weather") in WEATHER_LABEL):
        return override["weather"]
    from app.sim.life import weekday_season
    weights = _weights(climate, weekday_season(day)[1])
    seed = _seed(state)
    base = random.Random(f"{seed}:{day}").choices(WEATHERS, weights=[weights[w] for w in WEATHERS])[0]
    shift = random.Random(f"{seed}:{day}:{minute // _SHIFT_BLOCK}")
    if shift.random() < _SHIFT_CHANCE:
        # Vizinho impossível no clima e na estação (calor no frio) não entra.
        options = [name for name in _NEIGHBORS[base] if weights[name] > 0]
        if options:
            return shift.choice(options)
    return base


def note_prose_weather(state: dict, narration: str) -> None:
    """A narração que fala do clima define o clima até o fim do dia do jogo.

    Também faz nascer a seed da aventura (uma vez), para o clima sorteado ser
    só dela e não mudar entre leituras.
    """
    if climate_of(state) == "nenhum":
        return
    from app.sim import rng
    rng.ensure(state)
    text = _fold(narration or "")
    if _STORM_RE.search(text):
        weather = "tempestade"
    elif _RAIN_RE.search(text):
        weather = "chuva"
    elif _SNOW_RE.search(text):
        weather = "neve"
    else:
        return
    life = clock.ensure(state)
    life["weather_override"] = {"day": max(1, _int(life.get("day"), 1)), "weather": weather}


# --- lugar e movimento ------------------------------------------------------

def _sheet(card: dict) -> dict:
    raw = card.get("sheet")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def place_kind_of(card: dict) -> tuple[str, bool | None]:
    """(tipo, coberto) do card de local. A ficha do dono vence as palavras."""
    if not isinstance(card, dict):
        return "outro", None
    sheet = _sheet(card)
    kind = sheet.get("place_kind")
    if not (isinstance(kind, str) and kind in PLACE_KINDS):
        kind = "outro"
        for text in (card.get("title"), card.get("entry")):
            folded = _fold(str(text or ""))
            found = next((name for name, _covered, pattern in _PLACE_RE if pattern.search(folded)), None)
            if found:
                kind = found
                break
    covered = sheet.get("covered")
    if not isinstance(covered, bool):
        covered = _COVERED.get(kind)
    return kind, covered


def crowd(place_kind: str, hour: int, present: int) -> str:
    """Movimento do lugar pela hora e por quantas pessoas estão nele."""
    hour = _int(hour, 0) % 24
    present = max(0, _int(present, 0))
    if place_kind in _QUIET or place_kind not in _BUSY_HOURS:
        level = 0
    else:
        start, end = _BUSY_HOURS[place_kind]
        level = 2 if start <= hour < end else 1
    if present >= 3:
        level += 1
    if present >= 6:
        level += 2
    return CROWD_LEVELS[min(level, len(CROWD_LEVELS) - 1)]


def current_place(conn, adventure: dict, recent_text: str) -> dict | None:
    """Card onde o jogador está: `here` do motor, senão o local citado por último na prosa."""
    from app import db
    from app.npc_bonds import _last_mention
    from app.sim import state as sim_state
    cards = db.list_cards(conn, adventure["id"])
    here = sim_state.load(adventure).get("here")
    card_id = here.get("card_id") if isinstance(here, dict) else None
    if card_id:
        found = next((card for card in cards if card.get("id") == card_id), None)
        if found is not None:
            return found
    text = recent_text or ""
    best: tuple[int, dict] | None = None
    for card in cards:
        if (card.get("type") or "") != "location":
            continue
        names = [str(card.get("title") or ""), *(card.get("triggers") or [])]
        names = [" ".join(str(name).split()) for name in names]
        positions = [_last_mention(text, name) for name in names if name]
        pos = max(positions, default=-1)
        if pos >= 0 and (best is None or pos > best[0]):
            best = (pos, card)
    return best[1] if best else None


def _here(life: dict, place_id: str) -> set[str]:
    """Ids dos NPCs que a simulação pôs neste lugar: vivos e acordados para o mundo."""
    npcs = life.get("npcs") if isinstance(life.get("npcs"), dict) else {}
    if not place_id:
        return set()
    return {str(cid) for cid, rec in npcs.items()
            if isinstance(rec, dict) and str(rec.get("place") or "") == place_id
            and rec.get("status") != "dead" and not rec.get("dormant")}


def scene_env(conn, adventure: dict, recent_text: str, present) -> dict:
    """Lugar, hora, clima e movimento da cena. Lê uma cópia do estado; não grava nada.

    `present` é quem a cena já tem: um número ou os ids do elenco. Os registros de
    `life.npcs` no lugar atual somam ao movimento; com ids, quem está nos dois conta uma vez.
    """
    from app.sim import life as sim_life
    from app.sim import state as sim_state
    sim = copy.deepcopy(sim_state.load(adventure))
    life = clock.ensure(sim, recent_text)
    minute = _int(life.get("minute"), 0) % _DAY
    hour = minute // 60
    card = current_place(conn, adventure, recent_text)
    kind, covered = place_kind_of(card) if card else ("outro", None)
    weather = weather_at(sim)
    here = _here(life, str((card or {}).get("id") or ""))
    if isinstance(present, (list, tuple, set, frozenset)):
        count = len({str(cid) for cid in present} | here)
    else:
        count = max(0, _int(present, 0)) + len(here)
    movement = crowd(kind, hour, count)
    return {
        "place": " ".join(str((card or {}).get("title") or "").split()),
        "place_id": str((card or {}).get("id") or ""),
        "place_kind": kind,
        "covered": covered,
        "clock": sim_life.clock(minute),
        "hour": hour,
        "weather": weather,
        "weather_label": WEATHER_LABEL.get(weather, "") if weather else "",
        "crowd": movement,
        "flags": {
            "public": movement in ("movimentado", "cheio"),
            "guards": kind == "seguranca",
            "night": hour >= 20 or hour < 6,
            "wild": kind in ("ermo", "perigo"),
        },
    }


def line(env: dict) -> str:
    """"Cais das Gaivotas (transporte, aberto) · 20h · chuva · pouco movimento"."""
    parts = []
    place = " ".join(str(env.get("place") or "").split())
    if place:
        kind = str(env.get("place_kind") or "outro")
        bits = [_KIND_TEXT.get(kind, kind.replace("_", " "))]
        covered = env.get("covered")
        if isinstance(covered, bool):
            bits.append("coberto" if covered else "aberto")
        parts.append(f"{place} ({', '.join(bits)})")
    parts.append(f"{_int(env.get('hour'), 0)}h")
    label = str(env.get("weather_label") or "").strip()
    if label:
        parts.append(label.lower())
    movement = str(env.get("crowd") or "").strip()
    if movement:
        parts.append(movement)
    return " · ".join(parts)


def narrator_block(conn, adventure: dict, actions: list[dict]) -> str:
    """Linha [Ambiente] do narrador, com o texto das 3 últimas actions. Falha vira ""."""
    try:
        recent = "\n".join(
            str(action.get("text") or "")
            for action in (actions or [])[-_NARRATOR_ACTIONS:]
            if isinstance(action, dict)
        )
        env = scene_env(conn, adventure, recent, present=0)
        return "[Ambiente] " + line(env) + _NARRATOR_TAIL
    except Exception:  # noqa: BLE001 - o ambiente nunca derruba a narração
        log.warning("bloco de ambiente falhou", exc_info=True)
        return ""
