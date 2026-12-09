"""Vida dos NPCs fora de cena, uma fatia (até 1 hora) por vez. Sem IA.

`step` roda a fatia para todos os NPCs ativos:
1. escolhe a ação por utilidade (necessidade, agenda, desejo, procurar ou
   evitar alguém, clima e um ruído pequeno), o que define `activity` e `place`;
2. junta quem está no mesmo lugar em encontros (conversa, briga, romance...),
   que mexem nas relações dos dois lados, para cima ou para baixo;
3. avança os desejos (realizado em 100, frustrado depois de muitos bloqueios);
4. gasta as necessidades e conta a privação (`survival` e `nature`);
5. decide mortes com causa, sempre passando por `nature.resolve_death`.

Só mexe em `sim_state["life"]` (registro de cada NPC e eventos). Sentimentos,
relações e mortes voltam no resultado para quem chama gravar nas fichas;
`apply_to_cards` faz o mesmo em memória, para a fatia seguinte enxergar.
"""

from __future__ import annotations

import json
import random
import re

from app import npc_assets, npc_feelings, progression
from app.sim import environment, news, survival, world
from app.sim import nature as nature_mod
from app.sim.state import fold

TRAITS = ("sociavel", "corajoso", "empatico", "ambicioso", "impulsivo", "leal", "curioso")
DESIRE_KINDS = ("riqueza", "status", "amor", "vinganca", "seguranca", "conhecimento", "fe",
                "liberdade", "proteger", "fama", "pertencer", "sangue")
MAX_ACTIVE = 40
MAX_DESIRES = 3
NEED_KEYS = nature_mod.NEED_KEYS
NEED_START = 80
TRAIT_DEFAULT = 50
NPC_GOLD = 10  # NPC sem dinheiro na ficha paga a comida com isto
DAY = 1440

# Utilidade de cada opção: urgência + agenda + traços + sentimentos + clima + ruído.
NEED_COMFORT = 60      # abaixo disso a necessidade começa a pesar
NEED_URGENT = 25       # abaixo disso ela grita (como life.choose_npc)
W_NEED = 1.2           # por ponto abaixo de NEED_COMFORT
W_NEED_URGENT = 60     # bônus abaixo de NEED_URGENT
W_WORK = 40            # a agenda manda trabalhar
W_ROUTINE = 25         # a agenda manda comer, lavar, socializar ou se divertir
W_NIGHT_SLEEP = 70     # dormir em casa entre 22h e 6h
W_FIRST_PLACE = 8      # o lugar preferido para a ação
W_TRAIT = 0.15         # por ponto do traço que combina com a ação, acima ou abaixo de 50
W_DESIRE = 0.35        # × intensidade do desejo
W_SEEK = 0.3           # × atração por alguém (afinidade, paixão, saudade)
W_AVOID = 0.3          # × medo ou ressentimento de quem está no lugar
SEEK_MIN = 30          # atração mínima para procurar alguém
AVOID_MIN = 20         # peso mínimo para evitar alguém
FEAR_ESCAPE = 40       # medo a partir do qual ficar em casa vira opção
NOISE = 6              # ruído máximo somado a cada opção
WEATHER_PENALTY = {"chuva": 30, "tempestade": 45, "neve": 40, "calor": 10, "neblina": 5}  # lugar aberto
SHELTER_TEXT = {"chuva": "abrigo da chuva", "tempestade": "abrigo da tempestade", "neve": "abrigo da neve"}

# Encontros.
MEET_CHANCE = 0.3          # por hora, por par no mesmo lugar, com sociável 50
MEET_CROWD = 4             # mais gente que isso divide a atenção
MEET_PULL = 1 / 12000      # raiva × impulsivo ou atração × sociável aproxima (até +0,5/h)
MEET_PULL_MAX = 0.5
FIGHT_MIN_ANGER = 50
FIGHT_MIN_IMPULSE = 55
FIGHT_MAX_TRUST = 40
ROMANCE_MIN_AFFINITY = 70
ROMANCE_MIN_PASSION = 40
BRIGA_DEATH_CHANCE = 0.02      # briga entre dois impulsivos com raiva
DANGER_DEATH_PER_HOUR = 0.001  # lugar do tipo perigo
WITNESSES_MAX = 6

# Desejos.
DESIRE_RATE = 1.0          # progresso por hora servindo o desejo (× intensidade e traço)
BLOCK_LIMIT = 48           # horas em que o desejo competia e não tinha onde acontecer
HUNGER_EVENT_HOURS = 24    # um dia sem comer vira notícia

# Necessidades: a sede é nova; o resto vem de life (lido na hora, ver `_rates`).
BASE_SEDE = -6.0
DRINK_RATES = {"sede": 300.0, "bexiga": -10.0}
FEED_RATE = 200.0
_AWAKE = frozenset(("social", "fun", "eat", "drink", "work", "other", "feed", "rest"))
_NEED_ACTION = {"sede": "drink", "fome": "eat", "energia": "sleep", "bexiga": "bladder",
                "higiene": "wash", "social": "social", "diversao": "fun"}
_NEED_TEXT = {"sede": "sede", "fome": "fome", "energia": "energia", "bexiga": "bexiga",
              "higiene": "higiene", "social": "social", "diversao": "diversão"}
# Onde cada atividade acontece, em ordem de preferência.
_ACTION_PLACES = {
    "drink": ("comida_bebida", "home", "water"),
    "eat": ("home", "comida_bebida"),
    "feed": ("comida_bebida", "encontro", "comercio", "transporte"),
    "sleep": ("home",), "rest": ("home",), "wash": ("home",), "bladder": ("home",),
    "social": ("encontro", "comida_bebida", "comercio"),
    "fun": ("comida_bebida", "encontro"),
    "work": ("work",),
    "other": ("home",),
}

# Lugares genéricos de hoje (mundo sem card de local): nome → (tipo, coberto).
HOME_NAME = "casa"
_GENERIC_PLACES = {
    "casa": ("moradia", True), "taverna": ("comida_bebida", True), "praça": ("encontro", False),
    "mercado": ("comercio", False), "templo": ("culto", True), "quartel": ("seguranca", True),
    "forja": ("trabalho", True), "trabalho": ("trabalho", True), "rua": ("outro", False),
}
_GENERIC_BY_KIND = {"moradia": "casa", "comida_bebida": "taverna", "encontro": "praça",
                    "comercio": "mercado", "culto": "templo", "seguranca": "quartel",
                    "trabalho": "trabalho"}
# Profissão → tipo do lugar de trabalho.
_PROFESSION_KIND = {
    "guarda": "seguranca", "soldado": "seguranca", "guard": "seguranca",
    "taverneiro": "comida_bebida", "estalajadeiro": "comida_bebida", "innkeeper": "comida_bebida",
    "ferreiro": "trabalho", "smith": "trabalho",
    "mercador": "comercio", "merchant": "comercio",
    "sacerdote": "culto", "priest": "culto",
    "bardo": "encontro", "bard": "encontro",
}

# Desejo: (atividade que serve, lugares, traço que puxa, sinal do traço).
_DESIRE_PLAN = {
    "riqueza": ("work", ("work", "comercio"), "ambicioso", 1),
    "status": ("social", ("poder", "encontro"), "ambicioso", 1),
    "amor": ("social", ("target",), "sociavel", 1),
    "vinganca": ("other", ("target",), "impulsivo", 1),
    "seguranca": ("rest", ("home", "seguranca"), "corajoso", -1),
    "conhecimento": ("other", ("trabalho", "culto", "poder"), "curioso", 1),
    "fe": ("other", ("culto",), "leal", 1),
    "liberdade": ("fun", ("ermo", "transporte", "encontro"), "impulsivo", 1),
    "proteger": ("other", ("target",), "leal", 1),
    "fama": ("fun", ("encontro", "comida_bebida"), "ambicioso", 1),
    "pertencer": ("social", ("comida_bebida", "encontro"), "sociavel", 1),
    "sangue": ("feed", ("comida_bebida", "encontro", "comercio", "transporte"), "impulsivo", 1),
}
_NO_TARGET_PLACES = ("encontro", "comida_bebida")
DESIRE_TEXT = {"riqueza": "riqueza", "status": "status", "amor": "amor", "vinganca": "vingança",
               "seguranca": "segurança", "conhecimento": "conhecimento", "fe": "fé",
               "liberdade": "liberdade", "proteger": "proteger alguém", "fama": "fama",
               "pertencer": "pertencer", "sangue": "sangue"}
_DESIRE_BY_NAME = {
    **{kind: kind for kind in DESIRE_KINDS},
    **{fold(text): kind for kind, text in DESIRE_TEXT.items()},
    "proteger": "proteger", "wealth": "riqueza", "love": "amor", "revenge": "vinganca",
    "vengeance": "vinganca", "safety": "seguranca", "security": "seguranca",
    "knowledge": "conhecimento", "faith": "fe", "freedom": "liberdade", "protect": "proteger",
    "fame": "fama", "belonging": "pertencer", "blood": "sangue",
}

# Encontro: (importância, Δ de quem puxa para o outro, Δ do outro para quem puxa,
# sentimento de quem puxa, sentimento do outro). Δ = (trust, fear, affinity).
_MEET = {
    "conversa": (1, (1, 0, 2), (1, 0, 2), None, None),
    "fofoca": (1, (0, 0, 1), (0, 0, 1), None, None),
    "negocio": (1, (2, 0, 1), (2, 0, 1), None, None),
    "ajuda": (2, (1, 0, 3), (5, 0, 5), None, ("gratidao", 40)),
    "flerte": (2, (1, 0, 4), (1, 0, 3), ("paixao", 25), ("curiosidade", 25)),
    "discussao": (2, (-3, 0, -4), (-3, 0, -4), ("raiva", 30), ("raiva", 30)),
    "reconciliacao": (3, (4, -2, 6), (4, -2, 6), ("alivio", 30), ("alivio", 30)),
    "romance": (3, (5, 0, 8), (5, 0, 8), ("paixao", 60), ("paixao", 60)),
    "briga": (3, (-10, 0, -10), (-10, 0, -10), ("raiva", 60), ("raiva", 60)),
    "roubo": (3, (0, 0, -2), (-12, 6, -10), ("culpa", 20), ("raiva", 45)),
}
_MEET_TEXT = {"conversa": "conversa", "fofoca": "fofoca", "negocio": "negócio", "ajuda": "ajuda",
              "flerte": "flerte", "discussao": "discussão", "reconciliacao": "reconciliação",
              "romance": "romance", "briga": "briga", "roubo": "roubo"}
_CAUSE_TEXT = {"sede": "sede", "fome": "fome", "briga": "briga", "perigo": "perigo"}

_GONE = ("dead", "missing", "down")
_BLOCKED = ("imprisoned", "preso")
_HURT = ("injured", "ferido", "ferida")
# Preso não passa fome nem sede até morrer: alguém traz comida e água.
PRISON_FLOOR = 30.0
# Relações com outros NPCs por ficha; as mais fracas saem (a do jogador nunca).
MAX_NPC_RELATIONS = 16
# Caches pequenos: a VM tem pouca memória e o RSS do Python não volta.
_CACHE_MAX = 256
_PARSED_MAX = 2048
_PARSED: dict = {}  # card id → (ficha crua, entry, resultado): só a última versão
_ROWS: dict = {}    # card id → (chave, linha): só a última versão
_AGENDA: dict = {}
_NEXT: dict = {}


# --- utilidades ------------------------------------------------------------------

def _num(value, default: float) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value, low: float, high: float, default: float) -> int:
    return int(max(low, min(high, _num(value, default))))


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _remember(cache: dict, key, value):
    if len(cache) >= _CACHE_MAX:
        cache.clear()
    cache[key] = value
    return value


def _section(state: dict, name: str) -> dict:
    raw = world.section(state, name)
    return raw if isinstance(raw, dict) else {}


def _is_npc(card) -> bool:
    return (isinstance(card, dict) and (card.get("type") or "") == "character"
            and not card.get("player_username") and bool(card.get("id")))


def _rates(activity: str) -> dict[str, float]:
    # Import tardio: life passa a importar este módulo (onda 3).
    from app.sim import life as life_mod
    rates = {"sede": BASE_SEDE, **life_mod.BASE_RATES}
    by_activity = {"drink": DRINK_RATES, **life_mod.ACTIVITY_RATES}
    rates.update(by_activity.get(activity) or {})
    return rates


# --- perfil ---------------------------------------------------------------------

def _desire(raw, day: int = 1) -> dict | None:
    """Desejo válido do contrato, ou None."""
    if not isinstance(raw, dict):
        return None
    kind = _DESIRE_BY_NAME.get(fold(str(raw.get("kind") or "")).strip())
    if not kind:
        return None
    return {
        "kind": kind,
        "target": _text(raw.get("target"), 80),
        "target_name": _text(raw.get("target_name"), 80),
        "intensity": _clamp(raw.get("intensity"), 1, 100, 50),
        "progress": round(max(0.0, min(100.0, _num(raw.get("progress"), 0))), 2),
        "origin": _text(raw.get("origin"), 120),
        "since_day": _clamp(raw.get("since_day"), 0, 10 ** 6, day),
        "blocked": _clamp(raw.get("blocked"), 0, 10 ** 6, 0),
    }


def _inventory(sheet: dict) -> list:
    for key in ("inventory", "items"):
        value = sheet.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, (str, dict))]
    return []


def _profession_key(sheet: dict) -> str:
    """Profissão da ficha como chave de `_PROFESSION_KIND` (o 1º campo preenchido, como life)."""
    for field in ("profession", "occupation", "class", "job", "role"):
        raw = sheet.get(field)
        if isinstance(raw, str) and raw.strip():
            text = fold(raw).strip()
            if text in _PROFESSION_KIND:
                return text
            return next((word for word in re.findall(r"[a-z]+", text) if word in _PROFESSION_KIND), "")
    return ""


def _build_profile(card: dict, sheet: dict) -> dict:
    raw = sheet.get("life_profile") if isinstance(sheet.get("life_profile"), dict) else {}
    given = raw.get("traits") if isinstance(raw.get("traits"), dict) else {}
    desires = raw.get("desires") if isinstance(raw.get("desires"), list) else []
    if isinstance(raw.get("nature"), dict):
        nature = nature_mod.normalize(raw["nature"])
    else:
        # O texto do card (entry) também diz o que o personagem é.
        texts = dict(sheet)
        entry = " ".join(t for t in (sheet.get("entry"), card.get("entry")) if isinstance(t, str) and t)
        if entry:
            texts["entry"] = entry
        nature = nature_mod.from_keywords(texts, items=_inventory(sheet))
    return {
        "traits": {name: _clamp(given.get(name), 0, 100, TRAIT_DEFAULT) for name in TRAITS},
        "desires": [d for d in (_desire(item, 0) for item in desires) if d][:MAX_DESIRES],
        "home": _text(raw.get("home"), 80),
        "work": _text(raw.get("work"), 80),
        "nature": nature,
        "source_hash": _text(raw.get("source_hash"), 80),
    }


def _parsed(card: dict) -> tuple[dict, dict, str]:
    """(ficha, perfil, profissão) do card. Não mexa no que volta.

    O cache guarda só a última versão de cada card: a ficha muda quase toda
    fatia (sentimento, relação), e guardar todas as versões passava de 80 MB.
    """
    raw = card.get("sheet")
    if isinstance(raw, dict):
        raw = json.dumps(raw, sort_keys=True, ensure_ascii=False, default=str)
    raw = raw if isinstance(raw, str) else ""
    cid = str(card.get("id") or "")
    entry = str(card.get("entry") or "")
    hit = _PARSED.get(cid)
    if hit is not None and hit[0] == raw and hit[1] == entry:
        return hit[2]
    sheet = npc_assets.parse_sheet(raw)
    result = (sheet, _build_profile(card, sheet), _profession_key(sheet))
    if not cid:
        return result
    if cid not in _PARSED and len(_PARSED) >= _PARSED_MAX:
        _PARSED.clear()
    _PARSED[cid] = (raw, entry, result)
    return result


def profile_of(card: dict) -> dict:
    """`life_profile` com padrões (traços 50) e `nature` (da ficha ou de `nature.from_keywords`)."""
    return json.loads(json.dumps(_parsed(card)[1]))


# --- lugares --------------------------------------------------------------------

class _Place:
    __slots__ = ("key", "id", "name", "kind", "covered", "text", "scarcity", "water")

    def __init__(self, key, id_, name, kind, covered, text="", scarcity="normal", water=False):
        self.key, self.id, self.name, self.kind, self.covered = key, id_, name, kind, covered
        self.text, self.scarcity, self.water = text, scarcity, water


def _rows(locations) -> list[tuple]:
    """(id, título, tipo, coberto, texto, escassez da ficha, tem água) de cada card de local."""
    rows = []
    seen = set()
    for card in locations or ():
        if not isinstance(card, dict) or not card.get("id") or (card.get("type") or "location") != "location":
            continue
        cid = str(card["id"])
        if cid in seen:
            continue
        seen.add(cid)
        sheet = card.get("sheet")
        sheet_key = sheet if isinstance(sheet, str) else json.dumps(sheet, sort_keys=True, default=str)
        key = (cid, str(card.get("title") or ""), str(card.get("entry") or ""), sheet_key)
        cached = _ROWS.get(cid)
        row = cached[1] if cached is not None and cached[0] == key else None
        if row is None:
            kind, covered = environment.place_kind_of(card)
            title = " ".join(str(card.get("title") or "").split()) or "lugar"
            text = f"{title} {card.get('entry') or ''}"
            parsed = sheet if isinstance(sheet, dict) else npc_assets.parse_sheet(sheet_key)
            scarcity = str(parsed.get("scarcity") or "").strip().casefold()
            water = kind in ("ermo", "outro") and survival.can_consume(
                "drink", place_kind=kind, inventory=[], gold=0, scarcity="normal",
                nature=nature_mod.DEFAULT, place_text=text)
            row = (cid, title, kind, covered, text, scarcity if scarcity in survival.SCARCITY else "", water)
            if cid not in _ROWS and len(_ROWS) >= _PARSED_MAX:
                _ROWS.clear()
            _ROWS[cid] = (key, row)
        rows.append(row)
    return rows


class _Places:
    """Os lugares de uma fatia: cards de local ou, sem nenhum, os nomes genéricos de hoje."""

    def __init__(self, state: dict | None, locations):
        default = survival.scarcity_of(state, None) if state is not None else "normal"
        self.default = default
        self.places = [_Place(row[0], row[0], row[1], row[2], row[3], row[4], row[5] or default, row[6])
                       for row in _rows(locations)]
        self.generic = not self.places
        self.by_id = {place.id: place for place in self.places}
        self.by_title = {fold(place.name).strip(): place.id for place in self.places}
        self.of_kind: dict[str, list[_Place]] = {}
        for place in self.places:
            self.of_kind.setdefault(place.kind, []).append(place)
        self.water = [place for place in self.places if place.water]
        self.home = _Place("", "", HOME_NAME, "moradia", True, "", default)
        self._virtual: dict[str, _Place] = {}

    def named(self, name: str) -> _Place:
        """Lugar genérico pelo nome; em mundo genérico, quem está nele se encontra."""
        place = self._virtual.get(name)
        if place is None:
            kind, covered = _GENERIC_PLACES.get(name, ("outro", None))
            key = f"~{name}" if self.generic and name != HOME_NAME else ""
            place = self._virtual[name] = _Place(key, "", name, kind, covered, "", self.default)
        return place

    def first(self, kind: str) -> _Place | None:
        found = self.of_kind.get(kind)
        if found:
            return found[0]
        if self.generic and kind in _GENERIC_BY_KIND:
            return self.named(_GENERIC_BY_KIND[kind])
        return None

    def resolve(self, value: str) -> str:
        """id de local a partir de um id ou de um título; senão ""."""
        if not value:
            return ""
        if value in self.by_id:
            return value
        return self.by_title.get(fold(value).strip(), "")

    def of_record(self, rec: dict) -> _Place:
        """O lugar onde o registro está agora (para quem não se move)."""
        place = self.by_id.get(rec.get("place") or "")
        if place is not None:
            return place
        name = str(rec.get("place_name") or "")
        if self.generic and name:
            return self.named(name)
        return _Place(str(rec.get("place") or ""), str(rec.get("place") or ""), name, "outro", None,
                      "", self.default)


def _key_of(rec: dict, generic: bool) -> str:
    place = str(rec.get("place") or "")
    if place:
        return place
    name = str(rec.get("place_name") or "")
    return f"~{name}" if generic and name and name != HOME_NAME else ""


def _home_id(profile: dict, places: _Places, name: str) -> str:
    chosen = places.resolve(profile["home"])
    if chosen:
        return chosen
    homes = places.of_kind.get("moradia") or []
    if not homes:
        return ""
    # A casa que leva o nome do NPC ("Casa de Bia"); senão, a primeira.
    first = (fold(name).split() or [""])[0]
    if len(first) >= 3:
        pattern = re.compile(rf"\b{re.escape(first)}\b")
        for home in homes:
            if pattern.search(fold(home.name)):
                return home.id
    return homes[0].id


def _work_id(profile: dict, prof: str, places: _Places) -> str:
    chosen = places.resolve(profile["work"])
    if chosen:
        return chosen
    kind = _PROFESSION_KIND.get(prof)
    found = places.of_kind.get(kind) if kind else None
    return found[0].id if found else ""


def _assign(rec: dict, profile: dict, prof: str, places: _Places) -> None:
    rec["home"] = _home_id(profile, places, rec["name"])
    rec["work"] = _work_id(profile, prof, places)


# --- registro de cada NPC ---------------------------------------------------------

def _ensure_record(bucket: dict, card: dict, profile: dict, day: int) -> dict:
    cid = str(card["id"])
    rec = bucket.get(cid)
    if not isinstance(rec, dict):
        rec = bucket[cid] = {}
    rec["name"] = " ".join(str(card.get("title") or "").split()) or rec.get("name") or "NPC"
    needs = rec.get("needs") if isinstance(rec.get("needs"), dict) else {}
    rec["needs"] = {key: max(0.0, min(100.0, _num(needs.get(key), NEED_START))) for key in NEED_KEYS}
    dep = rec.get("deprivation") if isinstance(rec.get("deprivation"), dict) else {}
    rec["deprivation"] = {key: max(0.0, _num(dep.get(key), 0)) for key in survival.TRACKED}
    for key in ("place", "place_name", "activity", "reason"):
        if not isinstance(rec.get(key), str):
            rec[key] = ""
    if not isinstance(rec.get("agenda_next"), dict):
        rec["agenda_next"] = {}
    rec["pinned_until"] = int(_num(rec.get("pinned_until"), 0))
    rec["dormant"] = bool(rec.get("dormant"))
    desires = rec.get("desires")
    fresh = not isinstance(desires, list)
    if fresh:
        desires = rec["desires"] = []
    # Perfil novo (o job de perfil chegou ou refez): os desejos dele entram.
    if fresh or rec.get("profile_hash", "") != profile["source_hash"]:
        have = {(d.get("kind"), d.get("target")) for d in desires if isinstance(d, dict)}
        for wish in profile["desires"]:
            if len(desires) < MAX_DESIRES and (wish["kind"], wish["target"]) not in have:
                desires.append({**wish, "since_day": wish["since_day"] or day})
        rec["profile_hash"] = profile["source_hash"]
    return rec


def assign_places(life: dict, cards: list[dict], locations: list[dict]) -> None:
    """Casa e trabalho de cada NPC vivo em `life["npcs"][id]` (`home`, `work`: id do card de local ou "").

    1. `life_profile.home`/`work` quando apontam para um local que existe;
    2. a profissão aponta para um tipo de lugar (guarda: segurança...);
    3. a casa é a moradia com o nome do NPC, senão a primeira; sem nenhuma, "".
    Mundo sem card de local fica com "" e usa os nomes genéricos de hoje.
    """
    if not isinstance(life.get("npcs"), dict):
        life["npcs"] = {}
    places = _Places(None, locations)
    day = max(1, int(_num(life.get("day"), 1)))
    for card in cards or ():
        if not _is_npc(card):
            continue
        sheet, profile, prof = _parsed(card)
        if str(sheet.get("status") or "").strip().casefold() in _GONE:
            continue
        _assign(_ensure_record(life["npcs"], card, profile, day), profile, prof, places)


# --- agenda -----------------------------------------------------------------------

def _fake_card(prof: str) -> dict | None:
    return {"sheet": json.dumps({"profession": prof})} if prof else None


def _agenda(prof: str, day: int, hour: int) -> tuple[str, str, str]:
    """`life.agenda_slot` pela profissão, com cache (não relê a ficha a cada fatia)."""
    key = (prof, day, hour)
    hit = _AGENDA.get(key)
    if hit is None:
        from app.sim import life as life_mod
        hit = _remember(_AGENDA, key, life_mod.agenda_slot(_fake_card(prof), day, hour))
    return hit


def _agenda_next(prof: str, day: int, minute: int) -> dict:
    key = (prof, day, minute)
    hit = _NEXT.get(key)
    if hit is None:
        from app.sim import life as life_mod
        hit = _remember(_NEXT, key, life_mod.next_agenda(_fake_card(prof), day, minute))
    return dict(hit)


# --- uma fatia --------------------------------------------------------------------

def _empty() -> dict:
    return {"events": [], "feelings": {}, "relations": [], "deaths": [], "desires": {}, "revived": []}


class _Npc:
    __slots__ = ("cid", "name", "card", "sheet", "profile", "traits", "nature", "prof", "inventory", "gold",
                 "rec", "toward", "loose", "pinned", "frozen", "injured", "dormant", "last_tick", "home",
                 "work", "place", "engaged", "starving", "tries", "seek", "avoid", "fear")

    def trait(self, name: str) -> int:
        return self.traits.get(name, TRAIT_DEFAULT)

    def toward_of(self, other: str) -> dict:
        return self.toward.get(other) or {}


class _Ctx:
    def __init__(self, state, life, hours, slice_min, hour, now, rng):
        self.state, self.life = state, life
        self.hours, self.slice_min, self.hour, self.now = hours, slice_min, hour, now
        self.day = now // DAY + 1
        self.minute = now % DAY
        self.r = random.Random(int(rng.random() * 2 ** 53))
        self.settings = survival.settings(state)
        self.offscreen = _section(state, "life").get("offscreen_deaths") is not False
        # O clima da fatia, sem mexer no relógio de quem chama.
        self.weather = environment.weather_at({**state, "life": {**life, "day": self.day,
                                                                 "minute": self.minute}})
        self.out = _empty()
        self.relations: dict[tuple[str, str], dict] = {}
        self.gossip: list[list[str]] = []
        self.doomed: dict[str, tuple[str, str]] = {}
        self.npcs: dict[str, _Npc] = {}
        self.names: dict[str, str] = {}
        self.known: dict[str, str] = {}  # nome dobrado → id, para alvos que vieram por nome
        self.player_ids: set[str] = set()

    # Saídas.
    def relate(self, a: str, b: str, delta: tuple, reason: str) -> None:
        item = self.relations.get((a, b))
        if item is None:
            item = self.relations[(a, b)] = {"a": a, "b": b, "trust": 0, "fear": 0, "affinity": 0,
                                             "reason": ""}
        item["trust"] += delta[0]
        item["fear"] += delta[1]
        item["affinity"] += delta[2]
        if reason or not item["reason"]:
            item["reason"] = reason[:240]

    def feel(self, cid: str, kind: str, intensity: int, toward: str | None, cause: str) -> None:
        self.out["feelings"].setdefault(cid, []).append(
            {"kind": kind, "intensity": int(intensity), "toward": toward, "cause": cause[:120]})

    def event(self, kind: str, actors: list[str], place: _Place, importance: int, *,
              witnesses=(), public: bool = False) -> None:
        minute = min(DAY - 1, self.minute + int(self.r.random() * self.slice_min))
        saved = news.record(self.life, {
            "day": self.day, "minute": minute, "place": place.id if place else "",
            "place_name": place.name if place else "", "actors": list(actors), "kind": kind,
            "importance": importance, "witnesses": list(witnesses), "public": public,
        })
        self.out["events"].append(saved)

    # Desejos.
    def want(self, npc: _Npc, raw: dict) -> None:
        wish = _desire({**raw, "since_day": self.day}, self.day)
        desires = npc.rec["desires"]
        if not wish or any(d["kind"] == wish["kind"] and d["target"] == wish["target"] for d in desires):
            return
        if len(desires) >= MAX_DESIRES:
            weakest = min(desires, key=lambda d: d["intensity"])
            if weakest["intensity"] >= wish["intensity"]:
                return
            desires.remove(weakest)
        desires.append(wish)

    @staticmethod
    def push(npc: _Npc, kind: str, target: str | None, amount: float) -> bool:
        for wish in npc.rec["desires"]:
            if wish["kind"] == kind and (target is None or wish["target"] == target):
                wish["progress"] = round(min(100.0, wish["progress"] + amount), 2)
                return True
        return False

    def target_id(self, wish: dict) -> str:
        target = wish.get("target") or ""
        if not target or target == "player" or target in self.names:
            return target
        return self.known.get(fold(target).strip(), "")


def _cast(ctx: _Ctx, cards, pinned: set[str]) -> None:
    """Sincroniza os registros com os cards vivos e monta os NPCs da fatia."""
    life = ctx.life
    if not isinstance(life.get("npcs"), dict):
        life["npcs"] = {}
    bucket = life["npcs"]
    keep: set[str] = set()
    for card in cards or ():
        if not isinstance(card, dict) or not card.get("id"):
            continue
        cid = str(card["id"])
        if (card.get("type") or "") != "character":
            continue
        title = " ".join(str(card.get("title") or "").split())
        if card.get("player_username"):
            ctx.player_ids.add(cid)
            continue
        ctx.names[cid] = title
        if title:
            ctx.known.setdefault(fold(title).strip(), cid)
        sheet, profile, prof = _parsed(card)
        status = str(sheet.get("status") or "").strip().casefold()
        if status in _GONE:
            continue
        keep.add(cid)
        rec = _ensure_record(bucket, card, profile, ctx.day)
        # Morte desta simulação que a ficha ainda não recebeu: vale por um dia do jogo.
        if rec.get("status") == "dead":
            if ctx.now - int(_num(rec.get("dead_at"), ctx.now)) < DAY:
                continue
            rec.pop("status", None)
            rec.pop("dead_at", None)
        npc = _Npc()
        npc.cid, npc.name, npc.card, npc.sheet, npc.prof, npc.rec = cid, rec["name"], card, sheet, prof, rec
        npc.profile, npc.traits, npc.nature = profile, profile["traits"], profile["nature"]
        npc.inventory = _inventory(sheet)
        npc.gold = _num(sheet.get("gold"), NPC_GOLD)
        npc.pinned = cid in pinned or rec["pinned_until"] > ctx.now
        npc.frozen = status in _BLOCKED
        npc.injured = status in _HURT
        npc.dormant = False
        life_bits = sheet.get("life") if isinstance(sheet.get("life"), dict) else {}
        npc.last_tick = str(life_bits.get("last_tick") or "")
        npc.toward, npc.loose = {}, {}
        for item in npc_feelings.current(sheet.get("feelings"), ctx.now):
            target = item.get("toward")
            holder = npc.toward.setdefault(target, {}) if target else npc.loose
            holder[item["kind"]] = max(holder.get(item["kind"], 0), item["intensity"])
        npc.engaged = npc.starving = False
        npc.tries, npc.seek, npc.avoid, npc.fear, npc.place = set(), None, {}, None, None
        ctx.npcs[cid] = npc
    for cid in list(bucket):
        if cid not in keep:
            del bucket[cid]
    # Acima de MAX_ACTIVE, dormem os que a história tocou há mais tempo.
    if len(ctx.npcs) > MAX_ACTIVE:
        ranked = sorted(ctx.npcs.values(), key=lambda n: (
            n.pinned, n.last_tick, str(n.card.get("updated_at") or ""), n.cid), reverse=True)
        for npc in ranked[MAX_ACTIVE:]:
            npc.dormant = True
    for npc in ctx.npcs.values():
        npc.rec["dormant"] = npc.dormant


def _bonds(npc: _Npc, ctx: _Ctx) -> None:
    """Quem o NPC procura (afinidade, paixão, saudade) e quem evita (medo, ressentimento)."""
    relations = progression.relations_of(npc.sheet)
    others = set(relations) | {t for t in npc.toward if t}
    partner = npc.rec.get("partner")
    if partner:
        others.add(partner)
    best = None
    impulse = npc.trait("impulsivo") / 100
    for other in sorted(others):
        peer = ctx.npcs.get(other)
        if peer is None or other == npc.cid or peer.dormant or peer.pinned:
            continue
        rel = progression.relation_with(npc.sheet, other) if other in relations else None
        feel = npc.toward_of(other)
        affinity = rel["affinity"] if rel else 0
        attract = max(feel.get("paixao", 0), feel.get("saudade", 0), feel.get("ternura", 0) * 0.8,
                      affinity if affinity >= 60 else 0, 60 if other == partner else 0)
        if attract >= SEEK_MIN and (best is None or attract > best[1]):
            best = (other, attract)
        fear = max(feel.get("medo", 0), rel["fear"] if rel and rel["fear"] >= 50 else 0)
        weight = max(fear, feel.get("ressentimento", 0) * (1 - impulse))
        if weight >= AVOID_MIN:
            npc.avoid[other] = weight
        if fear >= FEAR_ESCAPE and (npc.fear is None or fear > npc.fear[1]):
            npc.fear = (other, fear)
    npc.seek = best


def _penalty(npc: _Npc, place: _Place, ctx: _Ctx, prev: dict[str, str]) -> float:
    cost = 0.0
    rain = WEATHER_PENALTY.get(ctx.weather or "", 0)
    if rain and place.covered is not True:
        cost += rain if place.covered is False else rain / 2
    if npc.avoid and place.key:
        cost += W_AVOID * max((w for o, w in npc.avoid.items() if prev.get(o) == place.key), default=0)
    return cost


def _feasible(npc: _Npc, activity: str, place: _Place, ctx: _Ctx, present: dict[str, int]) -> bool:
    if activity in ("eat", "drink"):
        return survival.can_consume(activity, place_kind=place.kind, inventory=npc.inventory,
                                    gold=npc.gold, scarcity=place.scarcity, nature=npc.nature,
                                    place_text=place.text)
    if activity == "feed":
        # Precisa de alguém vivo por perto: lugar que não está vazio a esta hora.
        if not survival.can_consume("feed", place_kind=place.kind, inventory=[], gold=0,
                                    scarcity=place.scarcity, nature=npc.nature):
            return False
        return environment.crowd(place.kind, ctx.hour, present.get(place.key, 0)) != "vazio"
    return True


def _places_for(npc: _Npc, kinds, ctx: _Ctx, places: _Places, prev: dict[str, str],
                target: str = "") -> list[_Place]:
    out: list[_Place] = []
    for kind in kinds:
        if kind == "home":
            found = [npc.home]
        elif kind == "work":
            found = [npc.work]
        elif kind == "water":
            found = places.water
        elif kind == "target":
            key = prev.get(target, "")
            if not key and target == "player":
                here = ctx.state.get("here") if isinstance(ctx.state.get("here"), dict) else {}
                key = str(here.get("card_id") or "")
            place = places.by_id.get(key) or (places.named(key[1:]) if key.startswith("~") else None)
            found = [place] if place else []
        else:
            found = [places.first(kind)]
        for place in found:
            if place is not None and place not in out:
                out.append(place)
    return out


def _choose(npc: _Npc, ctx: _Ctx, places: _Places, prev: dict[str, str],
            present: dict[str, int]) -> tuple[str, _Place, str]:
    best: list = [None]
    needs = npc.rec["needs"]

    def offer(base: float, activity: str, options: list[_Place], reason: str) -> bool:
        placed = False
        for index, place in enumerate(options):
            if not _feasible(npc, activity, place, ctx, present):
                continue
            placed = True
            score = base + (W_FIRST_PLACE if index == 0 else 0) - _penalty(npc, place, ctx, prev)
            why = reason
            if index and place.covered and ctx.weather in SHELTER_TEXT:
                why = f"{reason}, {SHELTER_TEXT[ctx.weather]}"
            score += ctx.r.random() * NOISE
            if best[0] is None or score > best[0][0]:
                best[0] = (score, activity, place, why)
        return placed

    def mood(trait: str) -> float:
        return (npc.trait(trait) - TRAIT_DEFAULT) * W_TRAIT

    # Necessidades.
    for need in NEED_KEYS:
        rule = nature_mod.need_rule(npc.nature, need)
        value = needs[need]
        if rule == "none" or value >= NEED_COMFORT:
            continue
        base = (NEED_COMFORT - value) * W_NEED + (W_NEED_URGENT if value < NEED_URGENT else 0)
        activity = _NEED_ACTION[need]
        if isinstance(rule, dict) and need in ("sede", "fome"):
            activity = "feed"
        if need in ("social", "diversao"):
            base += mood("sociavel")
        options = _places_for(npc, _ACTION_PLACES[activity], ctx, places, prev)
        if not offer(base, activity, options, f"necessidade: {_NEED_TEXT[need]}") and need in ("sede", "fome"):
            npc.starving = npc.starving or value < NEED_URGENT
    # Noite: dormir em casa.
    sleepless = nature_mod.need_rule(npc.nature, "energia") == "none"
    if not sleepless and (ctx.hour >= 22 or ctx.hour < 6):
        offer(W_NIGHT_SLEEP + (100 - needs["energia"]) * 0.2, "sleep", [npc.home], "noite")
    # Agenda da profissão.
    activity, generic, reason = _agenda(npc.prof, ctx.day, ctx.hour)
    if activity == "sleep" and sleepless:
        activity = "rest"
    if activity == "work":
        kinds, base = ("work",), W_WORK + mood("ambicioso") + mood("leal") / 2
    else:
        first = _GENERIC_PLACES.get(generic, ("outro", None))[0]
        first = "home" if first == "moradia" else first
        kinds = (first,) + tuple(k for k in _ACTION_PLACES.get(activity, ()) if k != first)
        base = W_NIGHT_SLEEP if activity == "sleep" else W_ROUTINE
        if activity in ("social", "fun"):
            base += mood("sociavel")
    offer(base, activity, _places_for(npc, kinds, ctx, places, prev), reason)
    # Desejos.
    blocked = []
    for index, wish in enumerate(npc.rec["desires"]):
        plan_activity, kinds, trait, sign = _DESIRE_PLAN[wish["kind"]]
        target = ctx.target_id(wish)
        if "target" in kinds and not target:
            kinds = _NO_TARGET_PLACES
        base = W_DESIRE * wish["intensity"] + sign * mood(trait)
        options = _places_for(npc, kinds, ctx, places, prev, target)
        if not offer(base, plan_activity, options, f"desejo: {DESIRE_TEXT[wish['kind']]}"):
            blocked.append((base, index))
    # Procurar alguém e fugir de quem dá medo.
    if npc.seek:
        other, weight = npc.seek
        options = _places_for(npc, ("target",), ctx, places, prev, other)
        offer(W_SEEK * weight + mood("sociavel"), "social", options, f"procurando {ctx.names.get(other, '')}")
    if npc.fear and prev.get(npc.fear[0]):
        offer(W_ROUTINE, "rest", [npc.home], f"evitando {ctx.names.get(npc.fear[0], '')}")
    if best[0] is None:
        return "other", places.of_record(npc.rec) if npc.rec.get("place_name") else npc.home, "ocupado"
    # Desejo que competiria com o lazer ou com a escolha, mas não tem onde acontecer: bloqueado.
    npc.tries = {index for base, index in blocked if base + NOISE > min(best[0][0], W_ROUTINE)}
    return best[0][1], best[0][2], best[0][3]


def _rest_hurt(npc: _Npc, ctx: _Ctx, present: dict[str, int]) -> tuple[str, _Place, str]:
    """Ferido fica em casa: bebe e come se der, dorme à noite, senão descansa."""
    needs = npc.rec["needs"]
    for need, activity in (("sede", "drink"), ("fome", "eat")):
        if (nature_mod.need_rule(npc.nature, need) == "normal" and needs[need] < NEED_COMFORT
                and _feasible(npc, activity, npc.home, ctx, present)):
            return activity, npc.home, f"ferido: {_NEED_TEXT[need]}"
    sleepless = nature_mod.need_rule(npc.nature, "energia") == "none"
    if not sleepless and (ctx.hour >= 22 or ctx.hour < 6 or needs["energia"] < NEED_URGENT):
        return "sleep", npc.home, "ferido: dormindo"
    return "rest", npc.home, "ferido: descansando"


def _pair_view(a: _Npc, b: _Npc) -> dict:
    view = {}
    for x, y, tag in ((a, b, "a"), (b, a, "b")):
        rel = progression.relation_with(x.sheet, y.cid)
        feel = x.toward_of(y.cid)
        view[tag] = {
            "rel": rel,
            "anger": max(feel.get("raiva", 0), feel.get("ressentimento", 0), feel.get("ciume", 0) * 0.7,
                         feel.get("inveja", 0) * 0.5),
            "passion": max(feel.get("paixao", 0), feel.get("ternura", 0) * 0.6),
        }
    return view


def _distressed(npc: _Npc) -> bool:
    if max(npc.loose.get("tristeza", 0), npc.loose.get("luto", 0)) >= 40:
        return True
    return any(npc.rec["needs"][need] < NEED_URGENT and nature_mod.need_rule(npc.nature, need) == "normal"
               for need in ("sede", "fome", "energia"))


def _pick_meet(a: _Npc, b: _Npc, view: dict, place: _Place, ctx: _Ctx) -> tuple[str, _Npc, _Npc]:
    va, vb = view["a"], view["b"]
    hot, cold, vh = (a, b, va) if va["anger"] >= vb["anger"] else (b, a, vb)
    hostile = vh["anger"]
    soc = (a.trait("sociavel") + b.trait("sociavel")) / 2
    affinity = (va["rel"]["affinity"] + vb["rel"]["affinity"]) / 2
    low_aff = min(va["rel"]["affinity"], vb["rel"]["affinity"])
    passion = max(va["passion"], vb["passion"])
    lover, loved = (a, b) if va["passion"] >= vb["passion"] else (b, a)
    partners = a.rec.get("partner") == b.cid
    wealth = any(w["kind"] == "riqueza" for n in (a, b) for w in n.rec["desires"])
    options: list[tuple[float, str, _Npc, _Npc]] = []
    if (hostile >= FIGHT_MIN_ANGER and hot.trait("impulsivo") >= FIGHT_MIN_IMPULSE
            and vh["rel"]["trust"] < FIGHT_MAX_TRUST and not (a.injured or b.injured)):
        options.append((hostile * 0.6 + hot.trait("impulsivo") * 0.5 - hot.trait("empatico") * 0.2,
                        "briga", hot, cold))
    if hostile >= 25 or low_aff < 15:
        options.append((30 + hostile * 0.5 - hot.trait("empatico") * 0.1, "discussao", hot, cold))
    if 20 <= hostile < 60 and hot.trait("empatico") >= 60 and affinity >= 30:
        options.append((40 + hot.trait("empatico") * 0.4, "reconciliacao", hot, cold))
    if low_aff >= ROMANCE_MIN_AFFINITY and passion >= ROMANCE_MIN_PASSION and not partners:
        options.append((95, "romance", lover, loved))
    if not partners and (passion >= 20 or (low_aff >= 55 and soc >= 50)):
        options.append((35 + passion * 0.4 + affinity * 0.1, "flerte", lover, loved))
    for x, y in ((a, b), (b, a)):
        if x.trait("empatico") >= 55 and _distressed(y):
            options.append((40 + x.trait("empatico") * 0.3, "ajuda", x, y))
        if x.starving and x.trait("impulsivo") >= 60 and x.trait("empatico") < 40:
            options.append((60, "roubo", x, y))
    if wealth or place.kind in ("comercio", "trabalho"):
        options.append((25 + max(a.trait("ambicioso"), b.trait("ambicioso")) * 0.3 + (15 if wealth else 0),
                        "negocio", a, b))
    options.append((25 + soc * 0.25 + (10 if place.kind in ("comida_bebida", "comercio") else 0),
                    "fofoca", a, b))
    options.append((30 + soc * 0.1 + affinity * 0.1 + (10 if partners else 0), "conversa", a, b))
    scored = [(score + ctx.r.random() * NOISE * 2, kind, x, y) for score, kind, x, y in options]
    _score, kind, first, second = max(scored, key=lambda item: item[0])
    return kind, first, second


def _meet(kind: str, first: _Npc, second: _Npc, group: list[_Npc], ctx: _Ctx, repeat: bool = False) -> None:
    importance, d_first, d_second, f_first, f_second = _MEET[kind]
    if repeat and importance == 2:
        importance = 1  # o mesmo flerte ou a mesma discussão de novo não é notícia
    place = first.place
    label = _MEET_TEXT[kind]
    reason = f"{label} em {place.name}" if place.name else label
    # Conversa, fofoca e negócio mexem no número, mas não entram no histórico:
    # o histórico de cada par crescia todo dia e inchava a ficha e o juiz.
    said = reason if importance >= 2 else ""
    ctx.relate(first.cid, second.cid, d_first, said)
    ctx.relate(second.cid, first.cid, d_second, said)
    if f_first:
        ctx.feel(first.cid, f_first[0], f_first[1], second.cid, f"{label} com {second.name}")
    if f_second:
        ctx.feel(second.cid, f_second[0], f_second[1], first.cid, f"{label} com {first.name}")
    if kind == "briga":
        def power(npc: _Npc) -> float:
            return npc.trait("corajoso") + npc.trait("impulsivo") / 2 + ctx.r.random() * 40
        winner, loser = (first, second) if power(first) >= power(second) else (second, first)
        ctx.relate(loser.cid, winner.cid, (0, 8, 0), reason)
        if loser.trait("corajoso") >= 50:
            ctx.feel(loser.cid, "vergonha", 40, None, f"perdeu uma briga para {winner.name}")
            ctx.want(loser, {"kind": "vinganca", "target": winner.cid, "target_name": winner.name,
                             "intensity": 60, "origin": f"perdeu uma briga para {winner.name}"})
        else:
            ctx.feel(loser.cid, "medo", 45, winner.cid, f"apanhou de {winner.name}")
        ctx.push(winner, "vinganca", loser.cid, 50)
        if (ctx.offscreen and min(first.trait("impulsivo"), second.trait("impulsivo")) >= FIGHT_MIN_IMPULSE
                and ctx.r.random() < BRIGA_DEATH_CHANCE):
            ctx.doomed.setdefault(loser.cid, ("briga", winner.cid))
    elif kind == "romance":
        for x, y in ((first, second), (second, first)):
            x.rec["partner"] = y.cid
            if not ctx.push(x, "amor", y.cid, 40):
                ctx.want(x, {"kind": "amor", "target": y.cid, "target_name": y.name, "intensity": 60,
                             "progress": 40, "origin": f"romance com {y.name}"})
    elif kind == "negocio":
        ctx.push(first, "riqueza", None, 10)
        ctx.push(second, "riqueza", None, 10)
    elif kind == "fofoca":
        ctx.gossip.append([first.cid, second.cid])
    elif kind == "ajuda":
        ctx.push(first, "proteger", second.cid, 15)
    elif kind == "roubo":
        first.rec["needs"]["fome"] = min(100.0, first.rec["needs"]["fome"] + 60)
    if kind in ("conversa", "fofoca") and place.kind in ("comida_bebida", "encontro"):
        ctx.push(first, "pertencer", None, 4)
        ctx.push(second, "pertencer", None, 4)
    if importance >= 2:
        witnesses = [n.cid for n in group if n is not first and n is not second][:WITNESSES_MAX]
        public = kind in ("briga", "roubo") and environment.crowd(place.kind, ctx.hour, len(group)) in (
            "movimentado", "cheio")
        ctx.event(kind, [first.cid, second.cid], place, importance, witnesses=witnesses, public=public)


def _encounters(movers: list[_Npc], ctx: _Ctx) -> None:
    groups: dict[str, list[_Npc]] = {}
    for npc in movers:
        if npc.rec["activity"] in _AWAKE and npc.place.key:
            groups.setdefault(npc.place.key, []).append(npc)
    for key in sorted(groups):
        group = groups[key]
        if len(group) < 2:
            continue
        crowd = min(1.0, MEET_CROWD / (len(group) - 1))
        for index, a in enumerate(group):
            if a.engaged:
                continue
            for b in group[index + 1:]:
                if b.engaged:
                    continue
                view = _pair_view(a, b)
                soc = (a.trait("sociavel") + b.trait("sociavel")) / 200
                pull = max(
                    view["a"]["anger"] * a.trait("impulsivo"), view["b"]["anger"] * b.trait("impulsivo"),
                    _attract(view["a"]) * a.trait("sociavel"), _attract(view["b"]) * b.trait("sociavel"),
                ) * MEET_PULL
                chance = (MEET_CHANCE * (0.5 + soc) * crowd + min(MEET_PULL_MAX, pull)) * ctx.hours
                if ctx.r.random() >= chance:
                    continue
                kind, first, second = _pick_meet(a, b, view, a.place, ctx)
                history = view["a" if first is a else "b"]["rel"]["history"]
                _meet(kind, first, second, group, ctx, repeat=bool(history) and str(history[-1]).startswith(
                    _MEET_TEXT[kind]))
                a.engaged = b.engaged = True
                break


def _attract(side: dict) -> float:
    affinity = side["rel"]["affinity"]
    return max(side["passion"], affinity - 40 if affinity >= 60 else 0)


def _serves(npc: _Npc, wish: dict, ctx: _Ctx) -> bool:
    activity, kinds, _trait, _sign = _DESIRE_PLAN[wish["kind"]]
    if npc.rec["activity"] != activity:
        return False
    place = npc.place
    target = ctx.target_id(wish)
    if "target" in kinds and not target:
        kinds = _NO_TARGET_PLACES
    for kind in kinds:
        if kind == "target":
            peer = ctx.npcs.get(target)
            if peer is not None and peer.place is not None and place.key and peer.place.key == place.key:
                return True
        elif (kind == "home" and place is npc.home) or (kind == "work" and place is npc.work):
            return True
        elif place.kind == kind:
            return True
    return False


def _desires(movers: list[_Npc], ctx: _Ctx) -> None:
    alive = {cid for cid, npc in ctx.npcs.items() if npc.rec.get("status") != "dead"}
    for npc in movers:
        keep = []
        for index, wish in enumerate(npc.rec["desires"]):
            target = ctx.target_id(wish)
            gone = bool(target) and target != "player" and target not in ctx.player_ids and target not in alive
            if gone and wish["kind"] == "vinganca":
                wish["progress"] = 100.0
            elif not gone and _serves(npc, wish, ctx):
                trait, sign = _DESIRE_PLAN[wish["kind"]][2:]
                drive = npc.trait(trait) if sign > 0 else 100 - npc.trait(trait)
                rate = DESIRE_RATE * (0.5 + wish["intensity"] / 100) * (0.5 + drive / 100)
                wish["progress"] = round(min(100.0, wish["progress"] + rate * ctx.hours), 2)
            elif index in npc.tries:
                wish["blocked"] += 1
            text = DESIRE_TEXT[wish["kind"]]
            if wish["progress"] >= 100:
                ctx.event("desejo_realizado", [npc.cid], npc.place, 3)
                ctx.feel(npc.cid, "alegria", 60, None, f"conseguiu: {text}")
                ctx.feel(npc.cid, "orgulho", 50, None, f"conseguiu: {text}")
            elif gone or wish["blocked"] >= BLOCK_LIMIT:
                ctx.event("desejo_frustrado", [npc.cid], npc.place, 3)
                ctx.feel(npc.cid, "raiva", 35, None, f"não conseguiu: {text}")
                ctx.feel(npc.cid, "tristeza", 40, None, f"não conseguiu: {text}")
            else:
                keep.append(wish)
        npc.rec["desires"] = keep


def _needs(npc: _Npc, ctx: _Ctx) -> None:
    if not ctx.settings["enabled"]:
        return
    rec = npc.rec
    needs = rec["needs"]
    before = dict(needs)
    hunger_before = rec["deprivation"].get("fome", 0)
    activity = rec.get("activity") or "other"
    rates = _rates(activity)
    base = _rates("other")
    covered = npc.place.covered if npc.place is not None else True
    for need in NEED_KEYS:
        rule = nature_mod.need_rule(npc.nature, need)
        if rule == "none":
            needs[need] = 100.0
            continue
        rate = rates.get(need, 0.0)
        if isinstance(rule, dict):
            # Necessidade trocada (sangue, bateria): só a fonte certa enche.
            if activity == "feed" and need in ("sede", "fome"):
                rate = FEED_RATE
            elif rate > 0 and need != "energia":
                rate = base.get(need, 0.0)
        if covered is False:
            if ctx.weather == "calor" and need == "sede":
                rate -= 3
            elif ctx.weather == "neve" and need == "energia":
                rate -= 2
        needs[need] = round(max(0.0, min(100.0, needs[need] + rate * ctx.hours)), 2)
    if npc.frozen:
        for need in ("sede", "fome"):
            needs[need] = max(needs[need], PRISON_FLOOR)
    rec["deprivation"] = survival.track(needs, rec["deprivation"], ctx.slice_min, npc.nature)
    hunger = rec["deprivation"].get("fome", 0)
    if hunger_before < HUNGER_EVENT_HOURS <= hunger:
        ctx.event("fome", [npc.cid], npc.place, 2)
        ctx.want(npc, {"kind": "riqueza", "intensity": 60, "origin": "passou fome"})
    if before["social"] >= 15 > needs["social"]:
        ctx.feel(npc.cid, "solidao", 30, None, "muito tempo sem companhia")
    if before["energia"] >= 10 > needs["energia"]:
        ctx.feel(npc.cid, "raiva", 20, None, "exaustão")


def _kill(npc: _Npc, cause: str, killer: str | None, ctx: _Ctx) -> None:
    rec = npc.rec
    rec.update({"status": "dead", "dead_at": ctx.now, "activity": "",
                "reason": f"morreu: {_CAUSE_TEXT.get(cause, cause)}"})
    ctx.out["deaths"].append({"card_id": npc.cid, "cause": cause})
    witnesses = [peer.cid for peer in ctx.npcs.values()
                 if peer is not npc and peer.place is not None and npc.place.key
                 and peer.place.key == npc.place.key][:WITNESSES_MAX]
    actors = [npc.cid] + ([killer] if killer else [])
    ctx.event("morte", actors, npc.place, 4, witnesses=witnesses, public=True)
    for peer in ctx.npcs.values():
        if peer is npc or peer.dormant or peer.rec.get("status") == "dead":
            continue
        close = peer.rec.get("partner") == npc.cid or (
            npc.cid in progression.relations_of(peer.sheet)
            and progression.relation_with(peer.sheet, npc.cid)["affinity"] >= 60)
        if not close:
            continue
        ctx.feel(peer.cid, "luto", 60, npc.cid, f"morte de {npc.name}")
        if killer and killer != peer.cid and peer.cid in witnesses and peer.trait("corajoso") >= 50:
            ctx.want(peer, {"kind": "vinganca", "target": killer, "target_name": ctx.names.get(killer, ""),
                            "intensity": 70, "origin": f"viu {npc.name} morrer"})


def _deaths(candidates: list[_Npc], ctx: _Ctx) -> None:
    if not ctx.offscreen:
        return
    for npc in candidates:
        killer = None
        if npc.cid in ctx.doomed:
            cause, killer = ctx.doomed[npc.cid]
        else:
            cause = survival.lethal(npc.rec["deprivation"], ctx.settings)
            if not cause and npc.place.kind == "perigo" and ctx.r.random() < DANGER_DEATH_PER_HOUR * ctx.hours:
                cause = "perigo"
        if not cause:
            continue
        verdict = nature_mod.resolve_death(npc.nature, cause)
        if verdict["result"] == "dies":
            _kill(npc, cause, killer, ctx)
        elif verdict["result"] == "revives":
            ctx.out["revived"].append({"card_id": npc.cid, "cause": cause, "used": verdict["used"]})
            needs = npc.rec["needs"]
            for need in ("sede", "fome"):
                needs[need] = max(needs[need], 50.0)
            npc.rec["deprivation"] = {key: 0 for key in survival.TRACKED}


def step(state: dict, *, cards: list[dict], locations: list[dict], slice_min: int, hour: int,
         now: int, rng, pinned: set[str]) -> dict:
    """Uma fatia da vida dos NPCs. Mexe só em `state["life"]`; as fichas ficam com quem chama.

    Devolve `{"events", "feelings", "relations", "deaths", "desires", "revived"}`:
    - `feelings`: {card_id: [itens crus para npc_feelings.normalize (alvo já é id)]};
    - `relations`: deltas de `a` para `b`, para `progression.update_relation`;
    - `desires`: a lista nova de quem teve desejo mudado;
    - `revived`: quem voltou pela natureza ({card_id, cause, used}); gaste o uso na ficha.
    """
    life = state.get("life")
    slice_min = max(0, int(_num(slice_min, 0)))
    hours = slice_min / 60
    if not isinstance(life, dict) or hours <= 0 or _section(state, "life").get("enabled") is False:
        return _empty()
    ctx = _Ctx(state, life, hours, slice_min, int(_num(hour, 0)) % 24, max(0, int(_num(now, 0))), rng)
    pinned = set(pinned or ())
    if isinstance(state.get("party"), dict):
        # Companheiro anda com o jogador: não vive nem morre fora de cena.
        from app.sim import party
        pinned |= party.card_ids(state)
    _cast(ctx, cards, pinned)
    if not ctx.npcs:
        return ctx.out
    places = _Places(state, locations)
    awake = [npc for _cid, npc in sorted(ctx.npcs.items()) if not npc.dormant]
    prev = {npc.cid: _key_of(npc.rec, places.generic) for npc in awake}
    present: dict[str, int] = {}
    for key in prev.values():
        if key:
            present[key] = present.get(key, 0) + 1
    desires_before = {npc.cid: json.dumps(npc.rec["desires"], sort_keys=True) for npc in awake}
    movers = []
    for npc in awake:
        rec = npc.rec
        _assign(rec, npc.profile, npc.prof, places)
        npc.home = places.by_id.get(rec["home"]) or places.home
        npc.work = places.by_id.get(rec["work"])
        if npc.work is None:
            # Sem local da profissão: o nome genérico dela (quartel, forja), como hoje.
            from app.sim import life as life_mod
            job = life_mod._PROFESSIONS.get(npc.prof)
            kind = _PROFESSION_KIND.get(npc.prof)
            npc.work = ((places.named(job[0]) if job else None) or (places.first(kind) if kind else None)
                        or places.first("trabalho") or places.named("trabalho"))
        if npc.pinned or npc.frozen:
            npc.place = places.of_record(rec)
            if npc.frozen and not npc.pinned:
                rec.update({"activity": "rest", "reason": "bloqueado: sem liberdade de movimento"})
            continue
        _bonds(npc, ctx)
        movers.append(npc)
    # Quem já decidiu nesta fatia aparece onde vai estar: quem procura não persegue um lugar vazio.
    where = dict(prev)
    for npc in movers:
        rec = npc.rec
        if npc.injured:
            activity, place, reason = _rest_hurt(npc, ctx, present)
        else:
            activity, place, reason = _choose(npc, ctx, places, where, present)
        moved = place.key != prev.get(npc.cid) or place.name != rec.get("place_name")
        npc.place = place
        where[npc.cid] = place.key
        rec.update({"activity": activity, "place": place.id, "place_name": place.name, "reason": reason})
        upcoming = _agenda_next(npc.prof, ctx.day, ctx.minute)
        generic = upcoming.get("place") or ""
        if upcoming.get("activity") == "work":
            upcoming["place"] = npc.work.name
        elif generic == HOME_NAME:
            upcoming["place"] = npc.home.name
        elif not places.generic:
            kind = _GENERIC_PLACES.get(generic, ("outro", None))[0]
            upcoming["place"] = (places.first(kind) or places.named(generic)).name
        rec["agenda_next"] = upcoming
        if moved and npc.trait("corajoso") < 40:
            if place.kind == "perigo":
                ctx.feel(npc.cid, "medo", 30, None, f"lugar perigoso: {place.name}")
            elif ctx.weather == "tempestade" and place.covered is False:
                ctx.feel(npc.cid, "ansiedade", 25, None, "tempestade")
    _encounters(movers, ctx)
    _desires(movers, ctx)
    for npc in awake:
        if not npc.pinned:  # na cena, a história cuida do corpo
            _needs(npc, ctx)
    _deaths([npc for npc in awake if not npc.pinned and not npc.frozen
             and npc.rec.get("status") != "dead"], ctx)
    if ctx.gossip:
        news.spread(life, {f"g{i}": pair for i, pair in enumerate(ctx.gossip)}, ctx.r)
    for npc in awake:
        if json.dumps(npc.rec["desires"], sort_keys=True) != desires_before[npc.cid]:
            ctx.out["desires"][npc.cid] = [dict(wish) for wish in npc.rec["desires"]]
    ctx.out["relations"] = list(ctx.relations.values())
    return ctx.out


def _strength(rel: dict) -> int:
    def num(key: str, default: int) -> int:
        return int(_clamp(rel.get(key), 0, 100, default)) if isinstance(rel, dict) else default
    return abs(num("affinity", 30) - 50) + num("trust", 40) + num("fear", 10)


def _prune_relations(sheet: dict, players: set[str]) -> dict:
    """No máximo MAX_NPC_RELATIONS relações com NPCs: ficam as mais fortes. Jogador nunca sai."""
    relations = sheet.get("relations")
    if not isinstance(relations, dict):
        return sheet
    npcs = [key for key in relations if key not in players and key != "player"]
    if len(npcs) <= MAX_NPC_RELATIONS:
        return sheet
    keep = set(sorted(npcs, key=lambda key: (-_strength(relations[key]), key))[:MAX_NPC_RELATIONS])
    pruned = {key: value for key, value in relations.items()
              if key in keep or key in players or key == "player"}
    return {**sheet, "relations": pruned}


def apply_to_cards(cards: list[dict], result: dict, now: int) -> list[dict]:
    """Cópias dos cards com o resultado de `step` (sentimentos, relações, mortes) aplicado.

    Para a fatia seguinte enxergar o que acabou de acontecer; quem grava no banco
    faz a mesma conta nas fichas. Cards sem mudança voltam como estão.
    """
    feelings = result.get("feelings") or {}
    relations: dict[str, list[dict]] = {}
    for item in result.get("relations") or ():
        relations.setdefault(str(item.get("a")), []).append(item)
    dead = {str(item.get("card_id")) for item in result.get("deaths") or ()}
    players = {str(card.get("id")) for card in cards or () if card.get("player_username")}
    out = []
    for card in cards or ():
        cid = str(card.get("id") or "")
        if cid not in feelings and cid not in relations and cid not in dead:
            out.append(card)
            continue
        raw = card.get("sheet")
        sheet = dict(raw) if isinstance(raw, dict) else npc_assets.parse_sheet(raw or "")
        fresh = [item for item in (npc_feelings.normalize(x, now) for x in feelings.get(cid) or ()) if item]
        if fresh:
            sheet = npc_feelings.write(sheet, npc_feelings.merge(npc_feelings.read(sheet), fresh, now))
        for item in relations.get(cid, ()):
            sheet = progression.update_relation(
                sheet, str(item.get("b")), trust=int(item.get("trust") or 0), fear=int(item.get("fear") or 0),
                affinity=int(item.get("affinity") or 0), event=str(item.get("reason") or ""))
        if cid in relations:
            sheet = _prune_relations(sheet, players)
        if cid in dead:
            sheet["status"] = "dead"
        out.append({**card, "sheet": sheet if isinstance(raw, dict) else json.dumps(sheet, ensure_ascii=False)})
    return out
