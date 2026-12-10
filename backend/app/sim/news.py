"""Notícias e boatos do mundo vivo. Sem LLM.

Os eventos ficam em `life["events"]` (teto de 300); o que o jogador sabe fica
em `life["known"]` como `[{"id", "seen"}]`. Quem sabe de cada evento está em
`event["known_by"]`, e o boca a boca (`spread`) passa adiante entre quem está
no mesmo lugar.
"""

from __future__ import annotations

import random

EVENT_KINDS = (
    "conversa",
    "ajuda",
    "fofoca",
    "negocio",
    "flerte",
    "discussao",
    "reconciliacao",
    "romance",
    "briga",
    "desejo_realizado",
    "desejo_frustrado",
    "morte",
    "fome",
    "roubo",
    "mudanca",
    "chegada",
)

MAX_EVENTS = 300
# Ao estourar o teto, sai primeiro o mais antigo abaixo desta importância.
KEEP_IMPORTANCE = 3
# Boca a boca: chance por evento = SPREAD_CHANCE × importância; até SPREAD_PER_PAIR por direção.
SPREAD_CHANCE = 0.15
SPREAD_PER_PAIR = 2
# Jogador: taverna e mercado espalham tudo; o resto, metade.
HEARSAY_CHANCE = {"comida_bebida": 1.0, "comercio": 1.0}
HEARSAY_DEFAULT = 0.5
PUBLIC_MIN_IMPORTANCE = 4
LEARN_PER_CALL = 2
# Quem sabe de cada evento: as testemunhas primeiro, depois os mais recentes.
# Sem teto o sim_state crescia 7 KB por dia de jogo.
MAX_KNOWN_BY = 24
# Boato com mais de 3 dias de jogo não se espalha mais.
SPREAD_MAX_AGE = 3 * 1440

SOMEONE = "alguém"

# {a}: primeiro ator; {b}: os outros. O lugar entra depois, como " em <lugar>".
_WITH_OTHER = {
    "conversa": "{a} conversou com {b}",
    "ajuda": "{a} ajudou {b}",
    "fofoca": "{a} trocou fofocas com {b}",
    "negocio": "{a} fechou negócio com {b}",
    "flerte": "{a} flertou com {b}",
    "discussao": "{a} discutiu com {b}",
    "reconciliacao": "{a} fez as pazes com {b}",
    "romance": "{a} começou um romance com {b}",
    "briga": "{a} brigou com {b}",
    "roubo": "{a} roubou {b}",
}
_ALONE = {
    "desejo_realizado": "{a} conseguiu o que tanto queria",
    "desejo_frustrado": "{a} viu um plano antigo dar errado",
    "morte": "{a} morreu",
    "fome": "{a} está passando fome",
}
_FALLBACK = "algo aconteceu com {a}"


def _ids(raw) -> list[str]:
    out: list[str] = []
    for item in raw if isinstance(raw, (list, tuple)) else ():
        if isinstance(item, str) and item and item not in out:
            out.append(item)
    return out


def _int(raw, default: int) -> int:
    if isinstance(raw, bool):
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _abs_minute(day, minute) -> int:
    return (max(1, _int(day, 1)) - 1) * 1440 + max(0, _int(minute, 0))


def _when(event: dict) -> int:
    return _abs_minute(event.get("day"), event.get("minute"))


def _events(life: dict) -> list[dict]:
    events = life.get("events")
    if not isinstance(events, list):
        return []
    return [event for event in events if isinstance(event, dict)]


def _known_ids(life: dict) -> list[str]:
    out: list[str] = []
    for item in life.get("known") or ():
        eid = item.get("id") if isinstance(item, dict) else item
        if isinstance(eid, str) and eid not in out:
            out.append(eid)
    return out


def _names_from(life: dict) -> dict[str, str]:
    npcs = life.get("npcs")
    if not isinstance(npcs, dict):
        return {}
    return {cid: str(npc.get("name") or "") for cid, npc in npcs.items() if isinstance(npc, dict)}


def _join(names: list[str]) -> str:
    if len(names) <= 1:
        return names[0] if names else SOMEONE
    return ", ".join(names[:-1]) + " e " + names[-1]


def template(event: dict, names: dict[str, str]) -> str:
    """Frase pronta em português para o evento, sem IA."""
    labels = [str((names or {}).get(cid) or "").strip() or SOMEONE for cid in _ids(event.get("actors"))]
    a = labels[0] if labels else SOMEONE
    others: list[str] = []
    for label in labels[1:]:
        if label not in others:
            others.append(label)
    b = _join(others or [SOMEONE])
    kind = str(event.get("kind") or "")
    place = str(event.get("place_name") or "").strip()
    if kind == "mudanca":
        text = f"{a} se mudou para {place}" if place else f"{a} se mudou"
    elif kind == "chegada":
        text = f"{a} chegou em {place}" if place else f"{a} chegou"
    else:
        pattern = _WITH_OTHER.get(kind) or _ALONE.get(kind) or _FALLBACK
        text = pattern.format(a=a, b=b) + (f" em {place}" if place else "")
    return text[:1].upper() + text[1:] + "."


def _cap(event: dict) -> list[str]:
    """`known_by` com no máximo MAX_KNOWN_BY: atores e testemunhas, depois os mais recentes."""
    ids = _ids(event.get("known_by"))
    if len(ids) <= MAX_KNOWN_BY:
        return ids
    core = [cid for cid in _ids(_ids(event.get("actors")) + _ids(event.get("witnesses"))) if cid in ids]
    core = core[:MAX_KNOWN_BY]
    rest = [cid for cid in ids if cid not in core]
    room = MAX_KNOWN_BY - len(core)
    return core + (rest[-room:] if room > 0 else [])


def _evict(life: dict, events: list[dict]) -> None:
    removed: set[str] = set()
    while len(events) > MAX_EVENTS:
        low = [(_when(e), i) for i, e in enumerate(events) if _int(e.get("importance"), 1) < KEEP_IMPORTANCE]
        pool = low or [(_when(e), i) for i, e in enumerate(events)]
        _, index = min(pool)
        removed.add(str(events.pop(index).get("id")))
    if removed and isinstance(life.get("known"), list):
        life["known"] = [
            item for item in life["known"] if (item.get("id") if isinstance(item, dict) else item) not in removed
        ]


def record(life: dict, event: dict) -> dict:
    """Grava o evento com id `e{day}-{minute}-{n}` e devolve o registro salvo."""
    events = life.get("events")
    if not isinstance(events, list):
        events = []
        life["events"] = events
    day = max(1, _int(event.get("day", life.get("day")), 1))
    minute = max(0, _int(event.get("minute", life.get("minute")), 0))
    actors = _ids(event.get("actors"))
    witnesses = _ids(event.get("witnesses"))
    used = {e.get("id") for e in events if isinstance(e, dict)}
    n = 0
    while f"e{day}-{minute}-{n}" in used:
        n += 1
    saved = {
        "id": f"e{day}-{minute}-{n}",
        "day": day,
        "minute": minute,
        "place": str(event.get("place") or ""),
        "place_name": str(event.get("place_name") or ""),
        "actors": actors,
        "kind": str(event.get("kind") or ""),
        "importance": min(5, max(1, _int(event.get("importance"), 2))),
        "text": "",
        "prose": str(event.get("prose") or ""),
        "witnesses": witnesses,
        # Quem agiu e quem viu já sabem.
        "known_by": _ids(actors + witnesses + _ids(event.get("known_by"))),
        "public": bool(event.get("public")),
    }
    saved["known_by"] = _cap(saved)
    saved["text"] = str(event.get("text") or "").strip() or template(saved, _names_from(life))
    events.append(saved)
    _evict(life, events)
    return saved


def _rank(event: dict) -> tuple:
    # Mais importante primeiro; no empate, o mais recente.
    return (-_int(event.get("importance"), 1), -_when(event), str(event.get("id")))


def spread(life: dict, groups: dict[str, list[str]], rng) -> int:
    """Boca a boca entre quem está no mesmo lugar. Devolve quantas vezes alguém ouviu algo novo.

    Usa o que cada um sabia no começo da chamada: o boato anda um passo por chamada.
    """
    # Índice = posição no ranking: o menor índice é o mais importante.
    now = _abs_minute(life.get("day"), life.get("minute"))
    events = sorted(_events(life), key=_rank)
    if not events:
        return 0
    # Um bit por evento, na ordem do ranking. O bit menos significativo é a
    # notícia prioritária. Evita criar e ordenar um conjunto para cada par.
    live: dict[str, int] = {}
    for index, event in enumerate(events):
        event["known_by"] = _cap(event)
        if now - _when(event) > SPREAD_MAX_AGE:
            continue
        bit = 1 << index
        for cid in event["known_by"]:
            live[cid] = live.get(cid, 0) | bit
    snap = live.copy()
    passed = 0
    for members in (groups or {}).values():
        people = _ids(members)
        for i, first in enumerate(people):
            for second in people[i + 1 :]:
                for teller, listener in ((first, second), (second, first)):
                    fresh = snap.get(teller, 0) & ~live.get(listener, 0)
                    for _ in range(SPREAD_PER_PAIR):
                        if not fresh:
                            break
                        bit = fresh & -fresh
                        fresh ^= bit
                        event = events[bit.bit_length() - 1]
                        if rng.random() < SPREAD_CHANCE * _int(event.get("importance"), 1):
                            event["known_by"].append(listener)
                            if len(event["known_by"]) > MAX_KNOWN_BY:
                                event["known_by"] = _cap(event)
                            live[listener] = live.get(listener, 0) | bit
                            passed += 1
    return passed


def player_learns(
    life: dict,
    *,
    place_id: str,
    present_ids: list[str],
    place_kind: str,
    seed: int | str | None = None,
) -> list[str]:
    """O que o jogador ouve aqui. Devolve os ids novos (até 2) e grava em `life["known"]`.

    Com `seed`, cada boato passa com a chance do lugar (rng `f"{seed}:{now}"`);
    sem `seed`, ficam deterministicamente os mais importantes.
    """
    known = _known_ids(life)
    present = set(_ids(present_ids))
    chance = HEARSAY_CHANCE.get(str(place_kind or ""), HEARSAY_DEFAULT)
    roll = None
    if seed is not None and chance < 1.0:
        now = _abs_minute(life.get("day"), life.get("minute"))
        roll = random.Random(f"{seed}:{now}")
    learned: list[str] = []
    for event in sorted(_events(life), key=_rank):
        if len(learned) >= LEARN_PER_CALL:
            break
        eid = event.get("id")
        if not isinstance(eid, str) or eid in known or eid in learned:
            continue
        importance = _int(event.get("importance"), 1)
        if event.get("public") and importance >= PUBLIC_MIN_IMPORTANCE:
            learned.append(eid)
        elif present.intersection(_ids(event.get("known_by"))):
            if roll is None or roll.random() < chance:
                learned.append(eid)
    if learned:
        if not isinstance(life.get("known"), list):
            life["known"] = []
        life["known"].extend({"id": eid, "seen": False} for eid in learned)
    return learned


def known(life: dict, limit: int = 20) -> list[dict]:
    """Notícias que o jogador conhece, da última ouvida para a primeira."""
    by_id = {event.get("id"): event for event in _events(life)}
    out: list[dict] = []
    for item in reversed(life.get("known") or []):
        if len(out) >= max(0, int(limit)):
            break
        eid = item.get("id") if isinstance(item, dict) else item
        event = by_id.get(eid)
        if event is None:
            continue
        minute = _int(event.get("minute"), 0) % 1440
        out.append(
            {
                "id": eid,
                "day": _int(event.get("day"), 1),
                "clock": f"{minute // 60:02d}:{minute % 60:02d}",
                "text": str(event.get("prose") or "").strip() or str(event.get("text") or ""),
                "importance": _int(event.get("importance"), 1),
                "new": not (isinstance(item, dict) and item.get("seen")),
            }
        )
    return out


def mark_seen(life: dict) -> None:
    """Marca todas as notícias conhecidas como vistas."""
    items = life.get("known")
    if not isinstance(items, list):
        return
    life["known"] = [
        {"id": item.get("id") if isinstance(item, dict) else item, "seen": True}
        for item in items
        if isinstance(item, (dict, str))
    ]
