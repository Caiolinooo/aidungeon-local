"""Relógio, necessidades e corpo do jogador, e a vida dos NPCs (`npc_sim`). Sem LLM.

`advance` anda o relógio em fatias de até uma hora: gasta as necessidades do
jogador pela natureza dele (`nature`), conta a privação (`survival`) e roda
`npc_sim.step` em cada fatia. Fichas e banco ficam com `write_out`.
"""

from __future__ import annotations

import json
import re

from app import npc_assets
from app.sim import nature as nature_mod
from app.sim import npc_sim, survival, world
from app.sim.state import fold

NEEDS = ("fome", "sede", "energia", "higiene", "social", "diversao", "bexiga")
NEED_START = 80
NEED_LABELS_LOW = {
    "fome": "faminto",
    "sede": "desidratado",
    "energia": "exausto",
    "higiene": "sujo",
    "social": "solitário",
    "diversao": "entediado",
    "bexiga": "apertado",
}
# ok ≥ 60, mid ≥ 25, low < 25. A faixa baixa reusa NEED_LABELS_LOW.
NEED_BANDS = {
    "fome": ("saciado", "com fome", "faminto"),
    "sede": ("hidratado", "com sede", "desidratado"),
    "energia": ("descansado", "cansado", "exausto"),
    "higiene": ("limpo", "sujo", "imundo"),
    "social": ("em companhia", "isolado", "sozinho"),
    "diversao": ("entretido", "entediado", "entediado"),
    "bexiga": ("confortável", "apertado", "urgente"),
}
NEED_NAMES = {
    "fome": "fome",
    "sede": "sede",
    "energia": "energia",
    "higiene": "higiene",
    "social": "social",
    "diversao": "diversão",
    "bexiga": "bexiga",
}
SEASONS = ("Primavera", "Verão", "Outono", "Inverno")
WEEKDAYS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

BASE_RATES = {
    "fome": -4.0,
    "sede": -6.0,
    "energia": -3.0,
    "higiene": -2.0,
    "social": -2.0,
    "diversao": -2.0,
    "bexiga": -5.0,
}
ACTIVITY_RATES = {
    "eat": {"fome": 100.0, "bexiga": -8.0},
    "drink": {"sede": 300.0, "bexiga": -10.0},
    # A necessidade trocada (sangue, almas) enche com FEED_RATE; ver `_player_rates`.
    "feed": {},
    "sleep": {"energia": 12.5, "fome": -2.0, "bexiga": -2.0},
    "rest": {"energia": 6.0},
    "wash": {"higiene": 120.0},
    "social": {"social": 40.0, "diversao": 10.0},
    "fun": {"diversao": 40.0},
    "work": {"energia": -6.0, "fome": -4.0, "diversao": -4.0},
    "bladder": {"bexiga": 600.0},
    "other": {},
}
_VERB = {
    "eat": "comendo",
    "drink": "bebendo",
    "feed": "se alimentando",
    "sleep": "dormindo",
    "rest": "descansando",
    "wash": "se lavando",
    "social": "socializando",
    "fun": "se divertindo",
    "work": "trabalhando",
    "bladder": "no banheiro",
    "other": "ocupado",
}

DEFAULT_ROUTINE: dict[int, tuple[str, str]] = {}
for _hour in range(0, 6):
    DEFAULT_ROUTINE[_hour] = ("sleep", "casa")
DEFAULT_ROUTINE[6] = ("wash", "casa")
DEFAULT_ROUTINE[7] = ("eat", "casa")
for _hour in range(8, 12):
    DEFAULT_ROUTINE[_hour] = ("work", "trabalho")
DEFAULT_ROUTINE[12] = ("eat", "taverna")
for _hour in range(13, 18):
    DEFAULT_ROUTINE[_hour] = ("work", "trabalho")
DEFAULT_ROUTINE[18] = ("social", "praça")
DEFAULT_ROUTINE[19] = ("eat", "casa")
for _hour in range(20, 22):
    DEFAULT_ROUTINE[_hour] = ("fun", "taverna")
for _hour in range(22, 24):
    DEFAULT_ROUTINE[_hour] = ("sleep", "casa")


def enable(state: dict, wage_per_hour: int = 5) -> None:
    state["life"] = {
        "enabled": True,
        "day": 1,
        "minute": 480,
        "wage_per_hour": int(wage_per_hour),
        "npcs": {},
        "relations": {},
        "relations_day": {},
        # Nasce no formato novo: não passa pela migração.
        "world_on": True,
        "migrated": MIGRATION,
    }


def disable(state: dict) -> None:
    life = state.get("life")
    if not isinstance(life, dict):
        life = {
            "enabled": False, "day": 1, "minute": 480, "wage_per_hour": 5,
            "npcs": {}, "relations": {}, "relations_day": {},
        }
        state["life"] = life
    life["enabled"] = False


def penalty(actor: dict, pack: dict | None = None) -> int:
    """Necessidades abaixo de 15 (no máximo 2) mais as condições da privação."""
    actor = actor or {}
    needs = actor.get("needs")
    low = 0
    if isinstance(needs, dict):
        low = min(2, sum(1 for key in NEEDS if int(needs.get(key, 100) or 0) < 15))
    extra = sum(int(row["penalty"]) for row in survival.conditions(actor.get("deprivation"), {}))
    return low + extra


def mood(needs: dict | None) -> str:
    if not isinstance(needs, dict) or not needs:
        return "Ok"
    values = [int(needs.get(key, 0) or 0) for key in NEEDS]
    average = sum(values) / len(NEEDS)
    if average >= 75:
        return "Ótimo"
    if average >= 55:
        return "Bem"
    if average >= 35:
        return "Ok"
    if average >= 15:
        return "Mal"
    return "Péssimo"


def relation_label(value: int) -> str:
    if value < -50:
        return "inimigos"
    if value < -10:
        return "desafeto"
    if value < 10:
        return "conhecidos"
    if value < 50:
        return "amigos"
    return "próximos"


def clock(minute: int) -> str:
    minute = int(minute) % 1440
    return f"{minute // 60:02d}:{minute % 60:02d}"


def weekday_season(day: int) -> tuple[str, str]:
    day = max(1, int(day))
    return WEEKDAYS[(day - 1) % 7], SEASONS[((day - 1) // 30) % 4]


def _rates(activity: str) -> dict[str, float]:
    rates = dict(BASE_RATES)
    replacement = ACTIVITY_RATES.get(activity) or ACTIVITY_RATES["other"]
    rates.update(replacement)
    return rates


def _blank_needs() -> dict[str, int]:
    return {key: NEED_START for key in NEEDS}


_PROFESSIONS = {
    "guarda": ("quartel", (8, 18)),
    "soldado": ("quartel", (8, 18)),
    "guard": ("quartel", (8, 18)),
    "taverneiro": ("taverna", (10, 23)),
    "estalajadeiro": ("taverna", (10, 23)),
    "innkeeper": ("taverna", (10, 23)),
    "ferreiro": ("forja", (7, 17)),
    "smith": ("forja", (7, 17)),
    "mercador": ("mercado", (8, 17)),
    "sacerdote": ("templo", (6, 18)),
    "priest": ("templo", (6, 18)),
    "bardo": ("praça", (16, 23)),
    "bard": ("praça", (16, 23)),
}
_WEEKEND_WORK = {"taverneiro", "estalajadeiro", "innkeeper"}


def _profession(sheet: dict) -> str:
    for key in ("profession", "occupation", "class", "job", "role"):
        raw = sheet.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip().casefold()
    return ""


def agenda_slot(card: dict | None, day: int, hour: int) -> tuple[str, str, str]:
    """Agenda determinística: profissão, dia da semana e estação. Sem aleatório."""
    day = max(1, int(day))
    hour = int(hour) % 24
    week, season = weekday_season(day)
    sheet = npc_assets.parse_sheet((card or {}).get("sheet") or "") if card else {}
    profession = _profession(sheet)
    activity, place = DEFAULT_ROUTINE.get(hour, ("other", "rua"))
    reason = "agenda"
    job = _PROFESSIONS.get(profession)
    weekend = week in ("sábado", "domingo")
    if job and job[1][0] <= hour < job[1][1]:
        if weekend and profession not in _WEEKEND_WORK:
            activity, place, reason = "fun", "praça", "fim de semana"
        else:
            activity, place, reason = "work", job[0], "profissão"
    elif weekend and activity == "work":
        activity, place, reason = "fun", "praça", "fim de semana"
    if season == "Inverno" and hour >= 21:
        activity, place, reason = "sleep", "casa", "inverno"
    return activity, place, reason


def next_agenda(card: dict | None, day: int, minute: int) -> dict:
    minute = int(minute) % 1440
    day = max(1, int(day))
    hour = minute // 60
    current = agenda_slot(card, day, hour)
    for step in range(1, 25):
        future = minute + step * 60
        slot = agenda_slot(card, day + future // 1440, (future // 60) % 24)
        if (slot[0], slot[1]) != (current[0], current[1]):
            return {
                "activity": slot[0], "place": slot[1], "reason": slot[2],
                "clock": clock(future % 1440),
            }
    return {
        "activity": current[0], "place": current[1], "reason": current[2],
        "clock": clock(hour * 60),
    }


MIGRATION = 2
FEED_RATE = 200.0
_ZERO = {key: 0 for key in survival.TRACKED}


def world_on(state: dict) -> bool:
    """Vida do mundo ligada: o relógio já nasceu e o mundo não a desligou."""
    life = state.get("life") if isinstance(state, dict) else None
    if not isinstance(life, dict):
        return False
    section = world.section(state, "life")
    if isinstance(section, dict) and section.get("enabled") is False:
        return False
    flag = life.get("world_on")
    return flag is True or (flag is None and life.get("enabled") is True)


def _fill(actor: dict) -> None:
    """Necessidades e privação completas (actor antigo sem `sede` ganha 80)."""
    needs = actor.get("needs") if isinstance(actor.get("needs"), dict) else {}
    actor["needs"] = {key: needs.get(key, NEED_START) for key in NEEDS}
    old = actor.get("deprivation") if isinstance(actor.get("deprivation"), dict) else {}
    actor["deprivation"] = {key: old.get(key, 0) for key in survival.TRACKED}


def ensure_player(state: dict, key: str, name: str = "") -> dict:
    """Actor mínimo do jogador sem motor de regras: nome, necessidades e privação. Sem PV."""
    actors = state.get("actors")
    if not isinstance(actors, dict):
        actors = state["actors"] = {}
    actor = actors.get(key)
    if not isinstance(actor, dict):
        actor = actors[key] = {"name": (name or "").strip() or "Jogador"}
    _fill(actor)
    return actor


def migrate(state: dict) -> bool:
    """Primeira passagem pelo mundo vivo: todos com necessidades em 80 e sem privação.

    As relações de `life.relations` vão para as fichas em `write_out`, que tem os cards.
    """
    life = state.get("life")
    if not isinstance(life, dict) or life.get("migrated") == MIGRATION:
        return False
    life["migrated"] = MIGRATION
    life["world_on"] = True
    for actor in (state.get("actors") or {}).values():
        if isinstance(actor, dict):
            actor["needs"] = _blank_needs()
            actor["deprivation"] = dict(_ZERO)
    for rec in (life.get("npcs") or {}).values():
        if isinstance(rec, dict):
            rec["needs"] = {key: float(NEED_START) for key in nature_mod.NEED_KEYS}
            rec["deprivation"] = dict(_ZERO)
    return True


def migrate_relations(state: dict, cards: list[dict]) -> list[dict]:
    """`life.relations` (−100 a 100, por par) vira deltas de afinidade nas fichas dos dois lados.

    Sem relação na ficha, a afinidade vai a (valor + 100) / 2; com relação, soma metade
    do valor. Só migra o par cujos dois cards existem; o par migrado sai de `life.relations`.
    """
    life = state.get("life") if isinstance(state.get("life"), dict) else {}
    pairs = life.get("relations") if isinstance(life.get("relations"), dict) else {}
    if not pairs:
        return []
    sheets = {str(card.get("id")): npc_assets.parse_sheet(card.get("sheet") or "")
              if not isinstance(card.get("sheet"), dict) else card["sheet"]
              for card in cards or () if isinstance(card, dict) and card.get("id")}
    from app import progression
    out: list[dict] = []
    for key in list(pairs):
        if not isinstance(key, str) or "|" not in key:
            continue
        left, right = key.split("|", 1)
        if left not in sheets or right not in sheets:
            continue
        try:
            value = max(-100, min(100, int(pairs[key] or 0)))
        except (TypeError, ValueError):
            value = 0
        for a, b in ((left, right), (right, left)):
            if b in progression.relations_of(sheets[a]):
                delta = round(value / 2)
            else:
                delta = round((value + 100) / 2) - progression.relation_with(sheets[a], b)["affinity"]
            if delta:
                out.append({"a": a, "b": b, "trust": 0, "fear": 0, "affinity": delta,
                            "reason": "convivência"})
        del pairs[key]
    return out


def _sheet_of(card: dict | None) -> dict:
    raw = (card or {}).get("sheet")
    return raw if isinstance(raw, dict) else npc_assets.parse_sheet(raw or "")


def _items(actor: dict | None, sheet: dict) -> list:
    rows = [row for row in (actor or {}).get("inventory") or () if isinstance(row, (dict, str))]
    for key in ("inventory", "items"):
        value = sheet.get(key)
        if isinstance(value, list):
            rows += [item for item in value if isinstance(item, (dict, str))]
            break
    return rows


_LIVE = ("item:", "efeito:")


def player_nature(state: dict, actor: dict | None, card: dict | None, effects=(), powers=None) -> dict:
    """Natureza do jogador: o perfil (ou as palavras da ficha) mais itens, efeitos e poderes de agora.

    Do perfil fica só o que o personagem é: item e efeito do perfil podem ter saído
    (a pena já foi usada), então valem só os que estão no inventário agora.
    """
    sheet = _sheet_of(card)
    profile = sheet.get("life_profile") if isinstance(sheet.get("life_profile"), dict) else {}
    core = None
    if isinstance(profile.get("nature"), dict):
        core = nature_mod.normalize(profile["nature"])
        live_only = [src for src in core["sources"] if src.startswith(_LIVE)]
        core["sources"] = [src for src in core["sources"] if not src.startswith(_LIVE)]
        core["revive"] = None
        if core["death"] == "revives" or (core["death"] == "immortal" and live_only and not core["sources"]):
            core["death"] = "mortal"
        core = nature_mod.normalize(core)
    texts = {}
    if core is None:
        texts = dict(sheet)
        entry = " ".join(t for t in (sheet.get("entry"), (card or {}).get("entry"))
                         if isinstance(t, str) and t)
        if entry:
            texts["entry"] = entry
    if powers is None:
        powers = [row.get("name") if isinstance(row, dict) else row
                  for row in (actor or {}).get("powers") or () if isinstance(row, (dict, str))]
    live = nature_mod.from_keywords(texts, items=_items(actor, sheet), effects=list(effects or ()),
                                    powers=[p for p in powers if isinstance(p, str)])
    return nature_mod.combine(core, live) if core is not None else live


_nature_of = player_nature


def _player_card(state: dict, key: str, cards: list[dict]) -> dict | None:
    from app.sim.state import actor_key
    for card in cards or ():
        if isinstance(card, dict) and card.get("player_username") and actor_key(card["player_username"]) == key:
            return card
    return None


# Atividade por palavras (texto já sem acento). Lavar antes de beber: "tomo um banho".
_ACTIVITY_WORDS = (
    ("wash", re.compile(r"\bbanho\b|\bme lav|\blav[oa]-?me\b|\bse lava|\bwash|\bbath")),
    # Sangue e almas: só quem tem a necessidade trocada consegue (survival.can_consume).
    ("feed", re.compile(r"\bsangue\b|\bmord\w* (?:o|a|seu|sua) pescoco|\bblood\b|\bfeed (?:on|from)\b")),
    ("drink", re.compile(r"\bbeb[aeiou]\w*|\btom[oa] (?:um |uma )?(?:gole|agua|vinho|cerveja)"
                         r"|\bdrink\w*|\bsip\b")),
    ("eat", re.compile(r"\bcomer\b|\bcomendo\b|\bcomi\b|\bcomo (?:o|a|os|as|um|uma|algo|algum|pao|carne)\b"
                       r"|\balmoc|\bjant[oa]r?\b|\bjantando\b|\beat\w*|\bate (?:a|an|the|some)\b")),
    ("sleep", re.compile(r"\bdurm|\bdorm|\bsleep|\bslept\b|\bcochil|\bnap\b")),
    ("work", re.compile(r"\btrabalh|\bwork")),
)
# Na narração, só o que acontece com o jogador ("você bebe"), na mesma frase.
_SECOND_PERSON = re.compile(r"\bvoce\b|\byou\b")
_NARRATED = (("eat", re.compile(r"\bvoce (?:\w+ )?come\b")),)


def activity_of(player_text: str, narration: str = "") -> str:
    """Atividade do turno pelas palavras do jogador; senão, pela narração em segunda pessoa."""
    text = fold(player_text or "")
    for activity, pattern in _ACTIVITY_WORDS:
        if pattern.search(text):
            return activity
    for sentence in re.split(r"[.!?\n]+", fold(narration or "")):
        if not _SECOND_PERSON.search(sentence):
            continue
        for activity, pattern in _ACTIVITY_WORDS + _NARRATED:
            if pattern.search(sentence):
                return activity
    return "other"


def _player_rates(activity: str, nat: dict) -> dict[str, float | None]:
    """Taxa por hora de cada necessidade do jogador; None: a natureza não tem essa necessidade."""
    rates = _rates(activity)
    base = _rates("other")
    out: dict[str, float | None] = {}
    for need in NEEDS:
        rule = nature_mod.need_rule(nat, need)
        if rule == "none":
            out[need] = None
            continue
        rate = rates.get(need, 0.0)
        if isinstance(rule, dict):
            # Necessidade trocada (sangue, bateria): só a fonte certa enche.
            if activity == "feed" and need in ("sede", "fome"):
                rate = FEED_RATE
            elif rate > 0 and need != "energia":
                rate = base.get(need, 0.0)
        out[need] = rate
    return out


def advance(state: dict, minutes: int, activity: str, actor_key_: str,
            cards: list[dict], rng, ctx_npc_chance: float = 0.25, *, locations=(),
            pinned=frozenset(), now: int | None = None, player_nature: dict | None = None) -> dict:
    """Avança o relógio em fatias de no máximo uma hora: corpo do jogador e vida dos NPCs.

    Devolve o salto (`minutes`, `from`, `to`, `day`, `crossed_midnight`, `reactions`) e o
    que quem chama grava: `events`, `deaths`, `feelings`, `relations`, `desires`,
    `revived` (de `npc_sim.step`), mais `warnings`, `conditions` e `lethal` do jogador.
    `now` é aceito pelo contrato; o relógio de `state["life"]` manda.
    """
    from app.sim import clock as clock_mod
    life = state.get("life")
    if not isinstance(life, dict):
        life = clock_mod.ensure(state)
    migrate(state)
    actors = state.get("actors") if isinstance(state.get("actors"), dict) else {}
    actor = actors.get(actor_key_) if isinstance(actors.get(actor_key_), dict) else None
    settings = survival.settings(state)
    nat = None
    if actor is not None:
        _fill(actor)
        nat = player_nature if isinstance(player_nature, dict) else _nature_of(
            state, actor, _player_card(state, actor_key_, cards))
        actor["nature"] = nat
    body = actor is not None and settings["enabled"] and not actor.get("dead")
    player_needs = {key: float(actor["needs"].get(key, NEED_START) or 0) for key in NEEDS} if actor else None
    running = dict(player_needs) if player_needs else None
    start_minute = int(life.get("minute") or 0) % 1440
    life["minute"] = start_minute
    life["day"] = max(1, int(life.get("day") or 1))
    if activity not in ACTIVITY_RATES:
        activity = "other"
    rates = _player_rates(activity, nat) if body else {}
    remaining = max(0, int(minutes))
    worked = 0
    crossed = False
    pinned = set(pinned or ())
    cards = list(cards or ())
    locations = list(locations or ())
    out = {"events": [], "feelings": {}, "relations": [], "deaths": [], "desires": {}, "revived": []}
    while remaining > 0:
        minute = int(life["minute"])
        until_hour = 60 - (minute % 60)
        slice_min = min(60, remaining, until_hour or 60)
        hour = (minute // 60) % 24
        slice_now = (int(life["day"]) - 1) * 1440 + minute
        if body:
            for key in NEEDS:
                rate = rates.get(key)
                running[key] = 100.0 if rate is None else max(0.0, min(100.0, running[key] + rate * slice_min / 60))
            actor["deprivation"] = survival.track(running, actor["deprivation"], slice_min, nat)
        if actor is not None and activity == "work":
            worked += slice_min
        step = npc_sim.step(state, cards=cards, locations=locations, slice_min=slice_min, hour=hour,
                            now=slice_now, rng=rng, pinned=pinned)
        if any(step.get(name) for name in out):
            cards = npc_sim.apply_to_cards(cards, step, slice_now + slice_min)
            out["events"] += step["events"]
            out["relations"] += step["relations"]
            out["deaths"] += step["deaths"]
            out["revived"] += step["revived"]
            out["desires"].update(step["desires"])
            for cid, items in step["feelings"].items():
                out["feelings"].setdefault(cid, []).extend(items)
        life["minute"] = minute + slice_min
        while int(life["minute"]) >= 1440:
            life["minute"] = int(life["minute"]) - 1440
            life["day"] = int(life["day"]) + 1
            life["relations_day"] = {}
            crossed = True
        remaining -= slice_min
    reactions: list[str] = []
    warnings: list[str] = []
    conditions: list[dict] = []
    lethal = None
    if body:
        final_needs = {key: int(max(0, min(100, round(running[key])))) for key in NEEDS}
        reactions = _react(life, player_needs, final_needs)
        actor["needs"] = final_needs
        warnings = survival.warnings(final_needs, actor["deprivation"], settings, nat)
        conditions = survival.conditions(actor["deprivation"], settings)
        lethal = survival.lethal(actor["deprivation"], settings)
    if worked and actor is not None:
        wage = int(life.get("wage_per_hour") or 0)
        resources = actor.setdefault("resources", {"gold": 0, "san": None})
        resources["gold"] = int(resources.get("gold") or 0) + (worked * wage) // 60
    return {
        "minutes": int(minutes),
        "from": clock(start_minute),
        "to": clock(int(life["minute"])),
        "day": int(life["day"]),
        "crossed_midnight": crossed,
        "reactions": reactions,
        **out,
        "warnings": warnings,
        "conditions": conditions,
        "lethal": lethal,
        "now": (int(life["day"]) - 1) * 1440 + int(life["minute"]),
    }


_WARN: dict[str, str] = {
    "fome": "A fome aperta.",
    "sede": "A sede aperta.",
    "energia": "O cansaço pesa.",
    "higiene": "O cheiro começa a incomodar.",
    "social": "A solidão pesa.",
    "diversao": "O tédio domina.",
    "bexiga": "A bexiga reclama.",
}
_CRIT: dict[str, str] = {
    "fome": "Fome crítica — forças se esvaindo.",
    "sede": "Sede crítica — a boca seca, a cabeça gira.",
    "energia": "Exaustão crítica — difícil ficar de pé.",
    "higiene": "Imundo — todos notam.",
    "social": "Isolamento crítico — angústia.",
    "diversao": "Tédio crítico — nada tem graça.",
    "bexiga": "Bexiga no limite — precisa de banheiro já.",
}


def _react(life: dict, start: dict[str, float], final: dict[str, int]) -> list[str]:
    """Reações ao cruzar limiares de necessidade. Consequências em 0 (Sims-like):
    bexiga 0 → acidente (higiene despenca, alívio forçado); energia 0 → desmaio
    (dorme onde está). As outras só avisam — a penalidade nos testes já morde."""
    fired: list[str] = []
    for key in NEEDS:
        before = float(start.get(key, NEED_START) or 0)
        after = int(final.get(key, 0))
        if after == 0 and before > 0:
            if key == "bexiga":
                final["higiene"] = max(0, int(final.get("higiene", 0)) - 40)
                final["bexiga"] = 20
                fired.append("Não aguentou: acidente! A higiene despenca.")
            elif key == "energia":
                final["energia"] = 25
                fired.append("Desabou de exaustão e dormiu onde estava.")
            else:
                fired.append(_CRIT[key])
        elif after < 15 and before >= 15:
            fired.append(_CRIT[key])
        elif after < 25 and before >= 25:
            fired.append(_WARN[key])
    if fired:
        bucket = life.setdefault("reactions", [])
        if not isinstance(bucket, list):
            bucket = []
            life["reactions"] = bucket
        day = int(life.get("day") or 1)
        at = clock(int(life.get("minute") or 0))
        for text in fired:
            bucket.append({"day": day, "clock": at, "text": text})
        del bucket[:-10]
    return fired


def _need_band(key: str, value: int) -> str:
    ok, mid, _low = NEED_BANDS[key]
    if value >= 60:
        return ok
    if value >= 25:
        return mid
    return NEED_LABELS_LOW[key]


def _need_bits(needs: dict, only_low: bool = False) -> str:
    bits = []
    for key in NEEDS:
        value = int(needs.get(key, 0) or 0)
        if only_low and value >= 25:
            continue
        bits.append(f"{NEED_NAMES[key]} {value} ({_need_band(key, value)})")
    return ", ".join(bits)


def render(state: dict, user: str, scene_cards: list[dict]) -> str:
    life = state.get("life") if isinstance(state.get("life"), dict) else None
    if not life or not (life.get("enabled") or world_on(state)):
        return ""
    from app.sim import packs
    from app.sim.state import actor_key
    day = max(1, int(life.get("day") or 1))
    week, season = weekday_season(day)
    lines = [f"[Vida] Dia {day} ({week}, {season}), {clock(int(life.get('minute') or 0))}."]
    pack = packs.load_pack(state.get("pack") or "")
    currency = (pack or {}).get("currency") or "Moedas"
    actors = state.get("actors") if isinstance(state.get("actors"), dict) else {}
    if user:
        chosen = [actors[actor_key(user)]] if actor_key(user) in actors else []
    else:
        chosen = [actor for actor in actors.values() if isinstance(actor, dict)]
    for actor in chosen:
        if not isinstance(actor, dict):
            continue
        needs = actor.get("needs") if isinstance(actor.get("needs"), dict) else None
        if not needs:
            continue
        gold = int((actor.get("resources") or {}).get("gold") or 0)
        lines.append(
            f"{actor.get('name') or 'Jogador'}: {_need_bits(needs)}; "
            f"humor {mood(needs)}; {gold} {currency}."
        )
    scene_ids = []
    npc_bits = []
    bucket = life.get("npcs") if isinstance(life.get("npcs"), dict) else {}
    for card in scene_cards or []:
        card_id = card.get("id")
        npc = bucket.get(card_id) if card_id else None
        if not isinstance(npc, dict):
            continue
        scene_ids.append(str(card_id))
        verb = _VERB.get(npc.get("activity") or "", "ocupado")
        place = npc.get("place_name") or npc.get("place") or "rua"
        low = _need_bits(npc.get("needs") or {}, only_low=True)
        piece = f"{npc.get('name') or card.get('title') or 'NPC'}: {verb} ({place})"
        if npc.get("reason"):
            piece += f" — {npc['reason']}"
        if low:
            piece += f", {low}"
        npc_bits.append(piece)
    if npc_bits:
        lines.append(". ".join(npc_bits) + ".")
    relations = dict(life.get("relations") if isinstance(life.get("relations"), dict) else {})
    # As fichas mandam: média da afinidade dos dois lados, de −100 a 100.
    from app import progression
    by_id = {str(card.get("id")): _sheet_of(card) for card in scene_cards or () if card.get("id")}
    for left in scene_ids:
        for right in scene_ids:
            if left < right and (right in progression.relations_of(by_id.get(left) or {})
                                 or left in progression.relations_of(by_id.get(right) or {})):
                mean = (progression.relation_with(by_id.get(left) or {}, right)["affinity"]
                        + progression.relation_with(by_id.get(right) or {}, left)["affinity"]) / 2
                relations[f"{left}|{right}"] = round(mean * 2 - 100)
    rel_bits = []
    seen: set[str] = set()
    for key, value in relations.items():
        if not isinstance(key, str) or "|" not in key:
            continue
        left, right = key.split("|", 1)
        if left not in scene_ids or right not in scene_ids:
            continue
        if key in seen:
            continue
        seen.add(key)
        name_a = (bucket.get(left) or {}).get("name") or left
        name_b = (bucket.get(right) or {}).get("name") or right
        rel_bits.append(f"{name_a}–{name_b}: {relation_label(int(value or 0))}")
    if rel_bits:
        lines.append("Relações: " + ". ".join(rel_bits) + ".")
    recent = life.get("reactions") if isinstance(life.get("reactions"), list) else []
    bits = [str(item.get("text") or "") for item in recent[-2:] if isinstance(item, dict)]
    bits = [bit for bit in bits if bit]
    if bits:
        lines.append("Recente: " + " ".join(bits))
    lines.append("Use estes fatos com naturalidade; não cite números.")
    return "\n".join(lines)


# --- banco: quem chama `advance` dentro de uma transação -----------------------

def locations_of(cards: list[dict]) -> list[dict]:
    return [card for card in cards or () if isinstance(card, dict) and (card.get("type") or "") == "location"]


def scene_of(conn, adventure: dict, state: dict, cards: list[dict], *, user: str, text: str,
             actor: dict | None = None) -> dict:
    """O que o turno do jogador lê do banco: card dele, lugar, natureza e quem está na cena."""
    from app import consequences, db, npc_bonds
    from app.sim import environment
    adventure_id = adventure.get("id") or ""
    card = db.player_character(conn, adventure_id, user) if user else None
    place = environment.current_place(conn, adventure, text)
    name = " ".join(str((card or {}).get("title") or "").split())
    try:
        effects = consequences.active_effects(adventure, target=name) if name else []
    except Exception:  # efeito estranho na ui_state não derruba o turno
        effects = []
    nat = player_nature(state, actor, card, effects=effects) if actor is not None else None
    cast = [str(row.get("id")) for row in npc_bonds.characters_in_text(cards, text) if row.get("id")]
    return {"card": card, "place": place, "nature": nat, "pinned": set(cast), "locations": locations_of(cards)}


def feasible(state: dict, activity: str, actor: dict | None, scene: dict, narration: str = "") -> str:
    """A atividade, se dá para fazer aqui (comer sem comida não enche a fome); senão "other".

    A narração dizendo que o jogador comeu ou bebeu também vale.
    """
    if activity not in ("eat", "drink", "feed") or actor is None:
        return activity
    from app.sim import environment
    place = scene.get("place")
    kind = environment.place_kind_of(place)[0] if place else "outro"
    text = " ".join(str((place or {}).get(key) or "") for key in ("title", "entry"))
    gold = (actor.get("resources") or {}).get("gold") if isinstance(actor.get("resources"), dict) else 0
    ok = survival.can_consume(activity, place_kind=kind, inventory=_items(actor, _sheet_of(scene.get("card"))),
                              gold=int(gold or 0), scarcity=survival.scarcity_of(state, place),
                              nature=scene.get("nature") or {}, place_text=text)
    if ok or (narration and activity_of("", narration) == activity):
        return activity
    return "other"


def pin_to_scene(state: dict, pinned, place: dict | None, now: int) -> None:
    """Quem a narração citou está com o jogador: no lugar dele, preso à cena por uma hora."""
    bucket = (state.get("life") or {}).get("npcs") or {}
    for cid in pinned or ():
        rec = bucket.get(cid)
        if not isinstance(rec, dict):
            continue
        rec["pinned_until"] = int(now) + 60
        if place and place.get("id"):
            rec["place"] = str(place["id"])
            rec["place_name"] = " ".join(str(place.get("title") or "").split())


def _save_sheet(conn, adventure_id: str, card_id: str, sheet: dict) -> None:
    from app import db
    db.update_card(conn, adventure_id, card_id, {"sheet": json.dumps(sheet, ensure_ascii=False)})


def write_out(conn, adventure_id: str, out: dict, *, cards: list[dict], state: dict,
              now: int | None = None) -> list[dict]:
    """Grava nas fichas o que `advance` devolveu: sentimentos, relações, mortes e voltas.

    Também migra `life.relations` para as fichas e deixa memória em quem viu ou era
    próximo de quem morreu e nos envolvidos em eventos fortes. Devolve os cards novos.
    """
    from app import db, progression
    from app.sim import ending, news
    now = int(now if now is not None else out.get("now") or 0)
    relations = list(out.get("relations") or ()) + migrate_relations(state, cards)
    changes = {"feelings": out.get("feelings") or {}, "relations": relations, "deaths": out.get("deaths") or ()}
    updated = npc_sim.apply_to_cards(cards, changes, now)
    revived = {str(row.get("card_id")): row for row in out.get("revived") or () if isinstance(row, dict)}
    result = []
    for old, card in zip(cards, updated):
        cid = str(card.get("id") or "")
        sheet = _sheet_of(card)
        changed = card is not old
        if cid in revived:
            used = revived[cid].get("used") or ""
            for key in ("inventory", "items"):
                rows = ending.consume(sheet.get(key), used)
                if rows is not None:
                    sheet[key] = rows
                    changed = True
                    break
            profile = sheet.get("life_profile")
            if isinstance(profile, dict) and isinstance(profile.get("nature"), dict):
                sheet["life_profile"] = {**profile, "nature": nature_mod.after_revive(profile["nature"])}
                changed = True
        if changed and cid:
            _save_sheet(conn, adventure_id, cid, sheet)
            card = {**card, "sheet": json.dumps(sheet, ensure_ascii=False)}
        result.append(card)
    names = {str(card.get("id")): " ".join(str(card.get("title") or "").split()) for card in cards or ()}
    sheets = {str(card.get("id")): _sheet_of(card) for card in result if card.get("id")}
    for death in out.get("deaths") or ():
        dead = str(death.get("card_id") or "")
        event = next((row for row in out.get("events") or () if row.get("kind") == "morte"
                      and dead in (row.get("actors") or ())), {})
        text = news.template(event, names) if event else f"{names.get(dead) or 'Alguém'} morreu."
        near = set(event.get("witnesses") or ())
        for cid, sheet in sheets.items():
            if cid != dead and progression.relation_with(sheet, dead)["affinity"] >= 60:
                near.add(cid)
        for cid in sorted(near):
            if cid in names and cid != dead:
                db.insert_npc_memory(conn, adventure_id=adventure_id, card_id=cid, kind="event",
                                     text=text, mood="luto")
    for event in out.get("events") or ():
        if event.get("kind") == "morte" or int(event.get("importance") or 0) < 3:
            continue
        text = news.template(event, names)
        for cid in dict.fromkeys(event.get("actors") or ()):
            if cid in names:
                db.insert_npc_memory(conn, adventure_id=adventure_id, card_id=cid, kind="event", text=text)
    return result


def settle_player_death(conn, adventure_id: str, state: dict, actor: dict, card: dict | None,
                        nat: dict | None, cause: str, *, marked_dead: bool = False) -> dict:
    """`ending.resolve_player_death` e o lado do banco: o item gasto sai da ficha, a ficha
    marcada como morta pela crônica volta a viva, e a natureza é recalculada do inventário."""
    from app.sim import ending
    verdict = ending.resolve_player_death(state, actor, nat, cause)
    if not card or not card.get("id"):
        return verdict
    sheet = _sheet_of(card)
    changed = False
    if verdict["result"] == "revives" and not verdict["consumed"]:
        for key in ("inventory", "items"):
            rows = ending.consume(sheet.get(key), verdict["used"] or "")
            if rows is not None:
                sheet[key] = rows
                verdict["consumed"] = changed = True
                break
    if verdict["result"] in ("survives", "revives") and (marked_dead or str(sheet.get("status") or "") == "dead"):
        sheet["status"] = "alive"
        changed = True
    elif verdict["result"] == "dies" and verdict["permadeath"] and sheet.get("status") != "dead":
        sheet["status"] = "dead"
        changed = True
    if changed:
        _save_sheet(conn, adventure_id, str(card["id"]), sheet)
        card = {**card, "sheet": json.dumps(sheet, ensure_ascii=False)}
    if verdict["result"] == "revives":
        actor["nature"] = player_nature(state, actor, card)
    return verdict
