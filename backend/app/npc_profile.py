"""Perfil de vida do personagem (job `npc_profile`, papel de IA `life`).

O perfil fica na ficha, em `sheet.life_profile`: sete traços de 0 a 100, até
3 desejos, casa e trabalho (ids de cards de local) e a natureza
(`sim/nature.py`). `source_hash` é o hash do que o personagem é: título, os
campos de identidade da ficha (classe, raça, espécie, condição) e a natureza
calculada da ficha, do inventário, dos efeitos e dos poderes. Mudou um deles, o
perfil é refeito. Entry, personalidade, nomes de itens e quantidades não entram:
a crônica mexe neles quase todo turno, e cada mudança pagaria um perfil novo.

Uma chamada de IA por lote de até 6 cards, só dentro do job. Sem IA (erro,
JSON ruim ou vazio): traços 50, desejos pelas palavras dos objetivos e
natureza por palavras-chave. Um perfil que já existia mantém traços, desejos e
lugares; só a natureza é refeita.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import unicodedata
from typing import Any

from app import consequences, db, llm_client, npc_assets, settings_store
from app.sim import nature
from app.sim import state as sim_state

try:  # npc_sim chega na mesma onda; até lá valem os nomes do contrato
    from app.sim.npc_sim import DESIRE_KINDS, TRAITS
except ImportError:
    TRAITS = ("sociavel", "corajoso", "empatico", "ambicioso", "impulsivo", "leal", "curioso")
    DESIRE_KINDS = ("riqueza", "status", "amor", "vinganca", "seguranca", "conhecimento", "fe",
                    "liberdade", "proteger", "fama", "pertencer", "sangue")

log = logging.getLogger("aidungeon.npc_profile")

BATCH = 6
MAX_DESIRES = 3
ORIGIN_MAX = 120
TRAIT_DEFAULT = 50
# Troque a versão quando o hash mudar de forma. O perfil gravado leva `hash_v`;
# o perfil sem a versão atual não refaz enquanto a natureza calculada bater com a dele.
_HASH_VERSION = 2
# Quem o personagem é. Entry, personalidade e notas ficam fora (a crônica anexa
# fatos quase todo turno); o que eles dizem de natureza entra pela natureza.
_IDENTITY_FIELDS = ("class", "race", "species", "especie", "condition")
_CARD_TEXT_MAX = 900
_WORLD_TEXT_MAX = 1500
_NAME_MAX = 80
_UNITS_MAX = 9
_PLAYER_WORDS = frozenset(("player", "jogador", "jogadora", "voce", "you"))
_GONE = ("dead", "missing")

# Tipo de desejo por palavras (texto sem acento). Serve para o `kind` torto
# da IA e para os objetivos da ficha quando não há IA.
_DESIRE_WORDS = tuple((kind, re.compile(pattern)) for kind, pattern in (
    ("vinganca", r"\bvinga|\brevenge|\bvengean|\baveng"),
    ("riqueza", r"\brique|\bric[oa]s?\b|\bfortuna|\bdinheiro|\bouro\b|\blucro|\bwealth|\brich"
                r"|\bmoney|\bgold\b|\bfortune"),
    ("amor", r"\bamor\b|\bamar\b|\bapaixon|\bcasar|\blove\b|\bmarry|\bromance"),
    ("proteger", r"\bproteg|\bdefender|\bcuidar d|\bprotect|\bdefend"),
    ("conhecimento", r"\bconhecimento|\baprender|\bestudar|\bsabedoria|\bsegredos?\b"
                     r"|\bknowledge|\blearn|\bstudy|\bwisdom|\bsecrets?\b"),
    ("fama", r"\bfama\b|\bfamos|\bgloria|\brenome|\bfame\b|\bfamous|\bglory|\brenown"),
    ("status", r"\bstatus\b|\bprestigio|\bnobreza|\bprestige|\bnobility"),
    ("liberdade", r"\bliberdade|\blivre\b|\bescapar|\bfreedom|\bescape"),
    ("seguranca", r"\bseguranca|\bsafety|\bsecurity|\babrigo|\bshelter"),
    ("fe", r"\bfe\b|\bfaith|\bdevocao|\bdevotion|\bsalvacao|\bsalvation"),
    ("pertencer", r"\bpertenc|\bfamilia\b|\bbelong|\bfamily"),
    ("sangue", r"\bsangue|\bblood"),
))

_SYSTEM = f"""You build the life profile of characters for a living-world simulation in an interactive story.
Output STRICT JSON (no markdown) with exactly this shape:
{{"characters": [
  {{"name": "canonical name, as given",
   "traits": {{{", ".join(f'"{trait}": 0-100' for trait in TRAITS)}}},
   "desires": [{{"kind": "desire kind", "target": "name of another character, \\"player\\" or \\"\\"",
                "intensity": 1-100, "origin": "why they want it, at most 120 characters"}}],
   "home": "exact title of a listed location, or \\"\\"",
   "work": "exact title of a listed location, or \\"\\"",
   "nature": {{"needs": {{{", ".join(f'"{need}": "normal"' for need in nature.NEED_KEYS)}}},
              "death": "mortal", "revive": null, "weaknesses": [], "label": "",
              "sources": ["where each part comes from: \\"ficha: <what the sheet says>\\", \\"item: <item>\\", \\"efeito: <effect>\\" or \\"poder: <power>\\""]}}}}
]}}
Traits go from 0 to 100 and 50 is average: sociavel (sociable), corajoso (brave),
empatico (empathetic), ambicioso (ambitious), impulsivo (impulsive), leal (loyal),
curioso (curious). Read them from personality, goals, habits and history.
Desire kinds: {", ".join(DESIRE_KINDS)}. At most {MAX_DESIRES} per character, strongest first.
"proteger" protects someone, "sangue" is a hunger for blood.
Nature is the body. fome is hunger, sede thirst, energia sleep, then higiene, social,
diversao (fun) and bexiga (bladder). Each need is "normal", "none" or
{{"replaced_by": "source"}} (a vampire's sede is {{"replaced_by": "sangue"}}). death is
"mortal", "immortal" or "revives"; revive is {{"source": "item or effect", "uses": n}} or null;
weaknesses kill even the immortal. An ordinary person keeps every need "normal", death
"mortal", revive null and no weaknesses. Change nature only when the sheet, items,
effects or powers say so. sources says where it comes from: an immortality that only an
item or an effect gives is "item: <name>" or "efeito: <text>", never "ficha".
home and work: copy a title from the location list exactly, or use "".
Output ONLY the JSON object."""


def _fold(text: Any) -> str:
    """Sem acento, minúsculas e espaços simples, para comparar nomes."""
    raw = " ".join(text.split()) if isinstance(text, str) else ""
    decomposed = unicodedata.normalize("NFKD", raw)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def _clean(value: Any, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return int(round(value))
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return default


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


def _sheet(card: dict) -> dict:
    raw = card.get("sheet")
    if isinstance(raw, dict):
        return raw
    return npc_assets.parse_sheet(raw or "")


def _alive(card: dict) -> bool:
    return _fold(_sheet(card).get("status")) not in _GONE


def _names(rows: Any) -> list[str]:
    """Nomes de itens ou poderes; uma linha com qty repete o nome (usos de volta)."""
    out: list[str] = []
    for row in rows if isinstance(rows, list) else ():
        if isinstance(row, str):
            name, qty = row, 1
        elif isinstance(row, dict):
            name, qty = row.get("name"), _int(row.get("qty"), 1)
        else:
            continue
        name = _clean(name, _NAME_MAX)
        if name:
            out += [name] * _clamp(qty, 1, _UNITS_MAX)
    return out


def _texts(values: Any) -> list[str]:
    out = []
    for value in values or ():
        if isinstance(value, dict):
            value = value.get("name") or value.get("summary") or value.get("text")
        text = _fold(value)
        if text:
            out.append(text)
    return sorted(out)


def _nature_source(card: dict) -> dict:
    """O que `nature.from_keywords` lê: a ficha e a entry do card."""
    return {"entry": card.get("entry") or "", "sheet": _sheet(card)}


def _panel_items(adventure: dict) -> list[str]:
    """Inventário do painel (`ui_state`) da aventura sem pacote: é lá que ele fica."""
    state = adventure.get("ui_state") if isinstance(adventure.get("ui_state"), dict) else {}
    named = state.get("inventory")
    if isinstance(named, list):
        return _names(named)
    out: list[str] = []
    for value in state.values():
        if isinstance(value, list) and any(isinstance(row, dict) and "name" in row for row in value):
            out += _names([row for row in value if isinstance(row, dict) and "name" in row])
    return out


# ------------------------------------------------------------- entradas
def _actor_powers(sim: dict, actor: dict) -> list[str]:
    from app.sim import packs, traits
    try:
        found = traits.powers(sim, actor, packs.load_pack(sim.get("pack") or ""))
    except Exception:
        log.warning("npc_profile: poderes ilegíveis", exc_info=True)
        return []
    return _names([{"name": row.get("name")} for row in found if isinstance(row, dict)])


def gather_inputs(adventure: dict, card: dict) -> tuple[list[str], list[str], list[str]]:
    """(itens, efeitos, poderes) do card: o que entra no perfil e no hash.

    O jogador tem inventário e poderes no actor do `sim_state`; o NPC, só se a
    ficha trouxer `inventory`/`items`/`powers`. Efeito de mundo inteiro não
    entra: ele refaria o perfil de todo o elenco de uma vez.
    """
    sheet = _sheet(card)
    items = _names(sheet.get("inventory")) + _names(sheet.get("items"))
    powers = _names(sheet.get("powers"))
    user = str(card.get("player_username") or "")
    if user:
        sim = sim_state.load(adventure)
        actor = sim["actors"].get(sim_state.actor_key(user))
        if isinstance(actor, dict):
            items += _names(actor.get("inventory"))
            powers += _actor_powers(sim, actor)
        if not sim.get("pack"):
            items += _panel_items(adventure)
    title = _fold(card.get("title"))
    effects = [
        _clean(str(row.get("summary") or ""), 200)
        for row in consequences.active_effects(adventure, target=card.get("title") or "")
        if title and _fold(row.get("target")) == title
    ]
    return items, [text for text in effects if text], powers


def _calc_nature(card: dict, items, effects, powers) -> dict:
    return nature.normalize(nature.from_keywords(_nature_source(card), items, effects, powers))


def inputs_hash(card: dict, items: list[str], effects: list[str], powers: list[str]) -> str:
    """Hash do que o personagem é: título, identidade da ficha e a natureza calculada.

    Os nomes de itens, efeitos e poderes só contam pelo que mudam na natureza
    (o anel da imortalidade conta; o terceiro pão, não).
    """
    sheet = _sheet(card)
    identity = {key: sheet[key] for key in _IDENTITY_FIELDS if sheet.get(key) not in (None, "", [], {})}
    payload = {
        "v": _HASH_VERSION,
        "title": _clean(card.get("title"), 200),
        "sheet": identity,
        "nature": _calc_nature(card, items, effects, powers),
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def _same_nature(stored, now: dict) -> bool:
    """O que muda a vida do corpo: necessidades, morte e se volta."""
    old, new = nature.normalize(stored), nature.normalize(now)
    return (old["needs"] == new["needs"] and old["death"] == new["death"]
            and bool(old["revive"]) == bool(new["revive"]))


def needs_profile(card: dict, digest: str, *, nature_now: dict | None = None) -> bool:
    """Perfil ausente ou de outras entradas. Perfil de uma versão antiga do hash vale
    enquanto a natureza calculada agora (`nature_now`) bater com a dele."""
    if card.get("type") != "character":
        return False
    profile = _sheet(card).get("life_profile")
    if not isinstance(profile, dict):
        return True
    if profile.get("source_hash") == digest:
        return False
    if (profile.get("hash_v") != _HASH_VERSION and nature_now is not None
            and isinstance(profile.get("nature"), dict)):
        return not _same_nature(profile["nature"], nature_now)
    return True


def _pending(adventure: dict, cards: list[dict]) -> list[tuple[dict, str, tuple]]:
    """(card, hash, entradas) de quem precisa de perfil; o jogador primeiro."""
    out = []
    for card in cards:
        if card.get("type") != "character" or not _alive(card):
            continue
        inputs = gather_inputs(adventure, card)
        digest = inputs_hash(card, *inputs)
        if needs_profile(card, digest, nature_now=_calc_nature(card, *inputs)):
            out.append((card, digest, inputs))
    out.sort(key=lambda row: not row[0].get("player_username"))
    return out


# ---------------------------------------------------------------- prompt
def build_prompt(cards: list[dict], location_titles: list[str], world_text: str, *,
                 extras: dict[str, dict] | None = None) -> list[dict]:
    """Mensagens do lote. `extras[card_id]` traz itens, efeitos e poderes."""
    places = "; ".join(t for t in (_clean(t, _NAME_MAX) for t in location_titles) if t)
    blocks = []
    for card in cards:
        title = _clean(card.get("title"), _NAME_MAX)
        head = f"### {title}" + (" (player character)" if card.get("player_username") else "")
        lines = [head, npc_assets.card_canon_text(card)[:_CARD_TEXT_MAX]]
        extra = (extras or {}).get(card.get("id") or "") or {}
        for label, key in (("Items", "items"), ("Effects", "effects"), ("Powers", "powers")):
            values = [_clean(v, _NAME_MAX) for v in extra.get(key) or () if isinstance(v, str)]
            if values:
                lines.append(f"{label}: " + ", ".join(dict.fromkeys(v for v in values if v)))
        blocks.append("\n".join(lines))
    user = (f"World: {_clean(world_text, _WORLD_TEXT_MAX) or '(not described)'}\n\n"
            f"Locations: {places or '(none)'}\n\n"
            "Characters:\n\n" + "\n\n".join(blocks))
    return [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}]


def _world_text(adventure: dict) -> str:
    parts = (adventure.get("title"), adventure.get("description"), adventure.get("plot_essentials"))
    return _clean(" ".join(p for p in parts if isinstance(p, str)), _WORLD_TEXT_MAX)


# ------------------------------------------------------------- normalizar
def _traits(raw: Any) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    return {trait: _clamp(_int(raw.get(trait), TRAIT_DEFAULT), 0, 100) for trait in TRAITS}


def _desire_kind(raw: Any) -> str | None:
    text = _fold(raw)
    if text in DESIRE_KINDS:
        return text
    for kind, pattern in _DESIRE_WORDS:
        if pattern.search(text):
            return kind
    return None


def _people(cards: list[dict]) -> dict:
    characters = [c for c in cards if c.get("type") == "character"]
    return {
        "titles": {c["id"]: _clean(c.get("title"), _NAME_MAX) for c in characters},
        "by_name": {_fold(c.get("title")): c["id"] for c in characters if _fold(c.get("title"))},
        "players": {c["id"] for c in characters if c.get("player_username")},
    }


def _target(raw: Any, hint: Any, people: dict, own_id: str) -> tuple[str, str]:
    """(target, target_name): id de card, "player" ou ""; o nome fica mesmo sem card."""
    value = _clean(raw, _NAME_MAX)
    players = people["players"]
    player_name = next((people["titles"][pid] for pid in players), "")
    if value == "player" or _fold(value) in _PLAYER_WORDS:
        return "player", _clean(hint, _NAME_MAX) or player_name
    card_id = value if value in people["titles"] else people["by_name"].get(_fold(value))
    if card_id == own_id:
        return "", ""
    if card_id in players:
        return "player", people["titles"][card_id]
    if card_id:
        return card_id, people["titles"][card_id]
    return "", value or _clean(hint, _NAME_MAX)


def _desires(raw: Any, people: dict, own_id: str, day: int) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in raw if isinstance(raw, list) else ():
        if not isinstance(item, dict):
            continue
        kind = _desire_kind(item.get("kind"))
        if kind is None:
            continue
        target, name = _target(item.get("target"), item.get("target_name"), people, own_id)
        if (kind, target or name) in seen:
            continue
        seen.add((kind, target or name))
        out.append({
            "kind": kind, "target": target, "target_name": name,
            "intensity": _clamp(_int(item.get("intensity"), 50), 1, 100),
            "progress": _clamp(_int(item.get("progress"), 0), 0, 100),
            "origin": _clean(item.get("origin"), ORIGIN_MAX),
            "since_day": max(1, _int(item.get("since_day"), day)),
            "blocked": max(0, _int(item.get("blocked"), 0)),
        })
        if len(out) >= MAX_DESIRES:
            break
    return out


def _keyword_desires(sheet: dict) -> list[dict]:
    """Desejos pelas palavras dos objetivos, na ordem em que aparecem."""
    goals = sheet.get("goals")
    if isinstance(goals, list):
        goals = ", ".join(g for g in goals if isinstance(g, str))
    text = _fold(goals)
    found = []
    for kind, pattern in _DESIRE_WORDS:
        match = pattern.search(text)
        if match:
            found.append((match.start(), kind))
    origin = _clean(goals, ORIGIN_MAX)
    return [{"kind": kind, "target": "", "intensity": 50, "origin": origin}
            for _, kind in sorted(found)[:MAX_DESIRES]]


def _place(raw: Any, places: dict) -> str:
    value = _clean(raw, 200)
    if value in places["ids"]:
        return value
    return places["by_title"].get(_fold(value), "")


def _life_day(adventure: dict) -> int:
    life = (adventure.get("sim_state") or {}).get("life")
    return max(1, _int(life.get("day"), 1)) if isinstance(life, dict) else 1


def _keyword_nature(card: dict, inputs: tuple) -> dict:
    items, effects, powers = inputs
    return nature.from_keywords(_nature_source(card), items, effects, powers)


def _from_reply(reply: dict, card: dict, inputs: tuple) -> dict:
    """Resposta da IA para um card; itens e palavras-chave somam na natureza.

    Imortalidade ou volta que só os itens e efeitos explicam não vira da ficha:
    sem o anel, o personagem volta a ser mortal.
    """
    data = dict(reply)
    said = nature.normalize(reply.get("nature"))
    items, effects, powers = inputs
    sheet_only = nature.from_keywords(_nature_source(card))
    gear = nature.from_keywords({}, items, effects, powers)
    rank = nature.DEATHS.index
    borrowed = (said["death"] in ("immortal", "revives")
                and rank(sheet_only["death"]) < rank(said["death"])
                and rank(gear["death"]) >= rank(said["death"]))
    if borrowed:
        said["death"] = sheet_only["death"]
        said["revive"] = None
        said["sources"] = [src for src in said["sources"] if not src.startswith("ficha:")]
        said["label"] = sheet_only["label"]
        said = nature.normalize(said)
    elif said["revive"] and gear["revive"]:
        said["revive"] = None  # o item já conta os usos; a IA não soma outra volta
        said = nature.normalize(said)
    if said != nature.normalize({}) and not said["sources"] and not borrowed:
        said["sources"] = [f"ficha: {said['label'] or 'natureza'}"]
    data["nature"] = nature.combine(said, _keyword_nature(card, inputs))
    return data


def _fallback(card: dict, inputs: tuple) -> dict:
    """Sem IA: o perfil anterior (ou traços 50 e desejos dos objetivos)."""
    sheet = _sheet(card)
    previous = sheet.get("life_profile")
    previous = previous if isinstance(previous, dict) else {}
    desires = previous.get("desires") if previous else _keyword_desires(sheet)
    return {
        "traits": previous.get("traits"),
        "desires": desires if isinstance(desires, list) else [],
        "home": previous.get("home") or "",
        "work": previous.get("work") or "",
        "nature": _keyword_nature(card, inputs),
    }


def apply(conn, adventure_id: str, card: dict, data: dict, digest: str) -> dict:
    """Normaliza `data` e grava `sheet.life_profile`. Devolve o perfil gravado."""
    data = data if isinstance(data, dict) else {}
    current = db.get_card(conn, adventure_id, card["id"]) or card
    cards = db.list_cards(conn, adventure_id)
    locations = [c for c in cards if c.get("type") == "location"]
    places = {"ids": {c["id"] for c in locations},
              "by_title": {_fold(c.get("title")): c["id"] for c in locations if _fold(c.get("title"))}}
    day = _life_day(db.get_adventure(conn, adventure_id) or {})
    profile = {
        "traits": _traits(data.get("traits")),
        "desires": _desires(data.get("desires"), _people(cards), current["id"], day),
        "home": _place(data.get("home"), places),
        "work": _place(data.get("work"), places),
        "nature": nature.normalize(data.get("nature")),
        "source_hash": str(digest or ""),
        "hash_v": _HASH_VERSION,
    }
    sheet = _sheet(current)
    sheet["life_profile"] = profile
    db.update_card(conn, adventure_id, current["id"], {
        "sheet": json.dumps(sheet, ensure_ascii=False),
    })
    return profile


# ------------------------------------------------------------------- job
def _ask(llm_cfg: dict, batch: list[tuple], titles: list[str], world_text: str,
         transport: Any, task: str = "") -> dict[str, dict]:
    """{nome dobrado: item} da IA; {} quando ela falha (erro, JSON ruim ou vazio)."""
    extras = {card["id"]: {"items": items, "effects": effects, "powers": powers}
              for card, _, (items, effects, powers) in batch}
    messages = build_prompt([card for card, _, _ in batch], titles, world_text, extras=extras)
    messages[0]["content"] += task
    try:
        content = llm_client.chat_completion(
            llm_cfg, messages, role="life", temperature=0.3, max_tokens=1600,
            transport=transport,
        )
        data = npc_assets._extract_json(content)
        items = data.get("characters")
        if not isinstance(items, list):
            raise ValueError("resposta sem characters")
    except (llm_client.LlmError, ValueError, TypeError) as exc:
        log.warning("npc_profile: IA falhou (%s); perfil por palavras-chave", exc)
        return {}
    return {_fold(item.get("name")): item for item in items
            if isinstance(item, dict) and _fold(item.get("name"))}


def run(adventure_id: str, transport=None) -> dict:
    """Executor do job: um lote de até 6 cards que precisam de perfil."""
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return {"profiled": 0, "fallback": 0, "remaining": 0}
        cards = db.list_cards(conn, adventure_id)
        pending = _pending(adventure, cards)
        if not pending:
            return {"profiled": 0, "fallback": 0, "remaining": 0}
        llm_cfg = settings_store.effective_llm_settings(conn)
    batch = pending[:BATCH]
    titles = [c.get("title") or "" for c in cards if c.get("type") == "location"]
    from app.sim import world
    replies = _ask(llm_cfg, batch, titles, _world_text(adventure), transport,
                   world.task_instructions(adventure, "new_npc", block=True))
    profiled = fallback = 0
    with db.session() as conn:
        for card, digest, inputs in batch:
            fresh = db.get_card(conn, adventure_id, card["id"])
            if not fresh or fresh.get("type") != "character":
                continue
            reply = replies.get(_fold(card.get("title")))
            if reply is None:
                data = _fallback(fresh, inputs)
                fallback += 1
            else:
                data = _from_reply(reply, fresh, inputs)
            # O hash é o das entradas que a IA viu: card editado no meio volta à fila.
            apply(conn, adventure_id, fresh, data, digest)
            profiled += 1
        adventure = db.get_adventure(conn, adventure_id) or adventure
        remaining = len(_pending(adventure, db.list_cards(conn, adventure_id)))
    return {"profiled": profiled, "fallback": fallback, "remaining": remaining}


# Última assinatura sem pendência por aventura: turno igual não relê todos os cards.
_QUIET: dict[str, str] = {}
_QUIET_MAX = 256


def _signature(adventure: dict, cards: list[dict]) -> str:
    """O que pode pedir perfil novo: os cards de personagem, o inventário e os poderes
    dos actors, o painel (inventário e efeitos) e o pacote."""
    digest = hashlib.sha1()
    for card in cards:
        if card.get("type") != "character":
            continue
        for part in (card.get("id"), card.get("updated_at"), card.get("title"), card.get("entry"),
                     card.get("player_username"), card.get("sheet")):
            raw = part if isinstance(part, str) else json.dumps(part, sort_keys=True, default=str)
            digest.update(raw.encode("utf-8", "replace"))
            digest.update(b"\0")
    sim = adventure.get("sim_state") if isinstance(adventure.get("sim_state"), dict) else {}
    actors = sim.get("actors") if isinstance(sim.get("actors"), dict) else {}
    live = {key: {field: actor.get(field) for field in ("inventory", "powers", "traits")}
            for key, actor in actors.items() if isinstance(actor, dict)}
    ui = adventure.get("ui_state") if isinstance(adventure.get("ui_state"), dict) else {}
    panel = {key: value for key, value in ui.items()
             if key in ("inventory", "world_effects")
             or (isinstance(value, list) and any(isinstance(row, dict) and "name" in row for row in value))}
    extra = {"pack": sim.get("pack") or "", "actors": live, "panel": panel}
    digest.update(json.dumps(extra, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8"))
    return digest.hexdigest()


def enqueue_missing(conn, adventure_id: str) -> dict | None:
    """Job novo quando algum personagem vivo precisa de perfil; None se não
    precisa ou se já há um job ativo.

    Roda em todo turno: com a mesma assinatura da última vez sem pendência,
    devolve None sem reler fichas e natureza de todo o elenco.
    """
    from app import jobs
    if db.find_active_job(conn, "npc_profile", adventure_id):
        return None
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure:
        return None
    cards = db.list_cards(conn, adventure_id)
    signature = _signature(adventure, cards)
    if _QUIET.get(adventure_id) == signature:
        return None
    if not _pending(adventure, cards):
        if adventure_id not in _QUIET and len(_QUIET) >= _QUIET_MAX:
            _QUIET.clear()
        _QUIET[adventure_id] = signature
        return None
    _QUIET.pop(adventure_id, None)
    return jobs.enqueue(conn, "npc_profile", adventure_id, adventure_id, {},
                        priority=jobs.PRIORITY_LIFE_TICK)
