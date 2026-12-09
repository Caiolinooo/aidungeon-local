"""Crônica do dia do mundo vivo (job `world_chronicle`, papel de IA `life`).

Quando o dia do jogo vira durante a partida, o gancho do turno chama
`enqueue_if_due`. O job pega até 8 eventos com importância ≥ 3 e sem prosa,
dos dias depois de `life.chronicle.last_day`, e uma chamada de IA escreve uma
frase para cada um, no idioma da história e sem inventar fatos. Até 3
personagens envolvidos ganham uma reflexão (`npc_memories`, kind
`reflection`). Sem IA, os eventos ficam com o texto dos modelos de frase.

O tempo automático sem jogador nunca chama `enqueue_if_due`: os dias que
passam sozinhos ficam com o texto pronto e não geram chamada paga.
"""

from __future__ import annotations

import logging
import unicodedata
from typing import Any

from app import db, llm_client, npc_assets, settings_store

log = logging.getLogger("aidungeon.world_chronicle")

EVENT_LIMIT = 8
MIN_IMPORTANCE = 3
REFLECTION_LIMIT = 3
PROSE_MAX = 300
REFLECTION_MAX = 400
_EXCERPT_MAX = 600
_ENTRY_MAX = 200
_GONE = ("dead", "missing")
_DAY = 1440

_SYSTEM = """You turn the off-screen events of a living world into chronicle lines for an interactive story.
Output STRICT JSON (no markdown) with exactly this shape:
{"events": [{"id": "event id, exactly as given", "prose": "one sentence"}],
 "reflections": [{"name": "character name, as given", "text": "a short private thought"}]}
Rules:
- One sentence per event, in the same language as the story excerpt.
- Use only the facts given: who, what, where and when. Do not invent causes, injuries,
  deaths, outcomes or new people. Skip an event rather than guess.
- Romance stays as affection and courtship; nothing explicit.
- Reflections only for the listed characters, at most 3, each at most 300 characters,
  in their own voice and about these events.
Output ONLY the JSON object."""


def _int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fold(text: Any) -> str:
    raw = " ".join(text.split()) if isinstance(text, str) else ""
    decomposed = unicodedata.normalize("NFKD", raw)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _clean(value: Any, limit: int) -> str:
    return " ".join(value.split())[:limit].strip() if isinstance(value, str) else ""


def _alive(card: dict) -> bool:
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    return _fold(sheet.get("status")) not in _GONE


def _life_of(sim: Any) -> dict | None:
    life = sim.get("life") if isinstance(sim, dict) else None
    return life if isinstance(life, dict) else None


def _last_day(life: dict) -> int:
    chronicle = life.get("chronicle")
    return _int(chronicle.get("last_day"), 0) if isinstance(chronicle, dict) else 0


def _when(event: dict) -> int:
    return (max(1, _int(event.get("day"), 1)) - 1) * _DAY + max(0, _int(event.get("minute"), 0))


def _eligible(life: dict) -> list[dict]:
    """Até 8 eventos sem prosa e importantes, dos dias depois de `last_day`."""
    last = _last_day(life)
    events = [
        event for event in life.get("events") or ()
        if isinstance(event, dict) and isinstance(event.get("id"), str)
        and _int(event.get("importance"), 0) >= MIN_IMPORTANCE
        and not str(event.get("prose") or "").strip()
        and _int(event.get("day"), 0) > last
    ]
    events.sort(key=lambda event: (-_int(event.get("importance"), 0), -_when(event)))
    return events[:EVENT_LIMIT]


def _due(life: dict | None) -> bool:
    """Há um dia inteiro sem crônica e algo que valha a frase."""
    if life is None:
        return False
    return _int(life.get("day"), 1) - 1 > _last_day(life) and bool(_eligible(life))


def _names(cards: list[dict], life: dict) -> dict[str, str]:
    npcs = life.get("npcs") if isinstance(life.get("npcs"), dict) else {}
    names = {cid: str(npc.get("name") or "") for cid, npc in npcs.items() if isinstance(npc, dict)}
    for card in cards:
        names[card["id"]] = str(card.get("title") or "")
        if card.get("player_username"):
            names.setdefault("player", str(card.get("title") or ""))
    return names


def _candidates(events: list[dict], cards: list[dict]) -> list[dict]:
    """Até 3 NPCs vivos dos eventos, os mais envolvidos primeiro."""
    weight: dict[str, int] = {}
    for event in events:
        for actor in event.get("actors") or ():
            if isinstance(actor, str):
                weight[actor] = weight.get(actor, 0) + _int(event.get("importance"), 0)
    alive = [card for card in cards
             if card["id"] in weight and not card.get("player_username") and _alive(card)]
    alive.sort(key=lambda card: (-weight[card["id"]], _fold(card.get("title"))))
    return alive[:REFLECTION_LIMIT]


def _excerpt(conn, adventure_id: str) -> str:
    """Final da história, para a IA escrever no mesmo idioma."""
    rows = conn.execute(
        "SELECT text FROM actions WHERE adventure_id=? AND type<>'see' ORDER BY seq DESC LIMIT 8",
        (adventure_id,),
    ).fetchall()
    text = "".join(row["text"] or "" for row in reversed(rows))
    return " ".join(text[-_EXCERPT_MAX:].split())


def _prompt(events: list[dict], names: dict[str, str], candidates: list[dict],
            excerpt: str) -> list[dict]:
    lines = []
    for event in sorted(events, key=_when):
        minute = _int(event.get("minute"), 0) % _DAY
        who = ", ".join(names.get(a) or "alguém" for a in event.get("actors") or () if isinstance(a, str))
        parts = [f"id {event['id']}", f"day {_int(event.get('day'), 1)}, {minute // 60:02d}:{minute % 60:02d}",
                 _clean(event.get("place_name"), 80), who, _clean(event.get("kind"), 40),
                 _clean(event.get("text"), 300)]
        lines.append("- " + " | ".join(part for part in parts if part))
    people = [f"- {_clean(card.get('title'), 80)}: {_clean(card.get('entry'), _ENTRY_MAX)}"
              for card in candidates]
    user = (f"Story excerpt (write in its language):\n{excerpt or '(none; write in Brazilian Portuguese)'}"
            "\n\nEvents:\n" + "\n".join(lines)
            + "\n\nCharacters who may reflect:\n" + ("\n".join(people) or "(none)"))
    return [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}]


def _parse(content: str, ids: set[str], candidates: list[dict]) -> tuple[dict, list]:
    """(prosa por id, [(card_id, reflexão)]). Id ou nome fora da lista sai."""
    data = npc_assets._extract_json(content)
    events = data.get("events")
    if not isinstance(events, list):
        raise ValueError("resposta sem events")
    prose: dict[str, str] = {}
    for item in events:
        eid = item.get("id") if isinstance(item, dict) else None
        text = _clean(item.get("prose"), PROSE_MAX) if eid in ids and eid not in prose else ""
        if text:
            prose[eid] = text
    by_name = {_fold(card.get("title")): card["id"] for card in candidates}
    reflections: list[tuple[str, str]] = []
    raw = data.get("reflections")
    for item in raw if isinstance(raw, list) else ():
        if not isinstance(item, dict):
            continue
        card_id = by_name.get(_fold(item.get("name")))
        text = _clean(item.get("text"), REFLECTION_MAX)
        if card_id and text and card_id not in {cid for cid, _ in reflections}:
            reflections.append((card_id, text))
    return prose, reflections[:REFLECTION_LIMIT]


def _key(event: dict) -> tuple:
    """O mesmo evento: id, dia, minuto, tipo e texto (um desfazer e refazer pode repetir o id)."""
    return (event.get("id"), _int(event.get("day"), 0), _int(event.get("minute"), 0),
            str(event.get("kind") or ""), str(event.get("text") or ""))


def _canceled(conn, job_id: str | None) -> bool:
    if not job_id:
        return False
    job = db.get_job(conn, job_id)
    return bool(job) and job.get("status") == "canceled"


def run(adventure_id: str, transport=None, *, job_id: str | None = None) -> dict:
    """Executor do job: prosa dos eventos do dia e reflexões; grava `last_day`.

    Vale a mesma regra de `enqueue_if_due`: um `npc_day_tick` antigo ou
    repetido não paga outra crônica no mesmo dia. Na gravação, só vale o que
    ainda existe: evento desfeito durante a chamada não ganha prosa nem
    reflexão, e `last_day` não passa do dia de agora. Job cancelado não grava.
    """
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        life = _life_of((adventure or {}).get("sim_state"))
        if life is None:
            return {"events": 0, "reflections": 0, "last_day": 0}
        last_day = _last_day(life)
        if not _due(life):
            return {"events": 0, "reflections": 0, "last_day": last_day}
        picked = _eligible(life)
        cards = [card for card in db.list_cards(conn, adventure_id) if card.get("type") == "character"]
        llm_cfg = settings_store.effective_llm_settings(conn)
        excerpt = _excerpt(conn, adventure_id)
    cutoff = max(last_day, _int(life.get("day"), 1) - 1)
    candidates = _candidates(picked, cards)
    messages = _prompt(picked, _names(cards, life), candidates, excerpt)
    prose: dict[str, str] = {}
    reflections: list[tuple[str, str]] = []
    try:
        content = llm_client.chat_completion(
            llm_cfg, messages, role="life", temperature=0.5, max_tokens=900,
            transport=transport,
        )
        prose, reflections = _parse(content, {event["id"] for event in picked}, candidates)
    except (llm_client.LlmError, ValueError, TypeError) as exc:
        log.warning("world_chronicle: IA falhou (%s); fica o texto dos modelos", exc)
    from app import game_engine
    read = {_key(event) for event in picked}
    # Relê dentro do lock: um turno (ou um desfazer) pode ter gravado durante a chamada.
    with game_engine.appending(adventure_id) as conn:
        adventure = db.get_adventure(conn, adventure_id)
        sim = (adventure or {}).get("sim_state")
        life = _life_of(sim)
        if life is None or _canceled(conn, job_id):
            return {"events": 0, "reflections": 0, "last_day": last_day}
        # Os eventos lidos que ainda existem, iguais: só eles valem.
        survived = [event for event in life.get("events") or ()
                    if isinstance(event, dict) and _key(event) in read]
        involved = {actor for event in survived for actor in event.get("actors") or () if isinstance(actor, str)}
        written = 0
        for event in survived:
            if event.get("id") in prose and not str(event.get("prose") or "").strip():
                event["prose"] = prose[event["id"]]
                written += 1
        last = _last_day(life)
        # Dia desfeito: `last_day` não pula para um dia que ainda não acabou.
        if _int(life.get("day"), 1) - 1 >= cutoff:
            last = max(last, cutoff)
        if written or last != _last_day(life):
            chronicle = life.get("chronicle") if isinstance(life.get("chronicle"), dict) else {}
            life["chronicle"] = {**chronicle, "last_day": last}
            db.set_sim_state(conn, adventure_id, sim)
        kept = 0
        for card_id, text in reflections:
            if card_id not in involved:
                continue
            card = db.get_card(conn, adventure_id, card_id)
            if card and _alive(card):
                db.insert_npc_memory(conn, adventure_id=adventure_id, card_id=card_id,
                                     kind="reflection", text=text)
                kept += 1
    return {"events": written, "reflections": kept, "last_day": last}


def enqueue_if_due(conn, adventure_id: str, *, state: dict | None = None) -> dict | None:
    """Job novo quando há um dia inteiro sem crônica e evento importante; None
    quando não há ou quando a crônica (ou um `npc_day_tick`) já está na fila.

    Só o gancho do turno chama isto. `state` é o `sim_state` que o turno tem
    em mãos (ainda não gravado); sem ele, lê o do banco.
    """
    from app import jobs
    for kind in ("world_chronicle", "npc_day_tick"):
        if db.find_active_job(conn, kind, adventure_id):
            return None
    if not isinstance(state, dict):
        state = (db.get_adventure(conn, adventure_id) or {}).get("sim_state")
    life = _life_of(state)
    if not _due(life):
        return None
    return jobs.enqueue(conn, "world_chronicle", adventure_id, adventure_id,
                        {"day": _int(life.get("day"), 1)}, priority=jobs.PRIORITY_LIFE_TICK)
