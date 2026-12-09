"""Bloco [Vida] do narrador: o dia, o corpo do jogador, quem está aqui, laços e boatos.

Só lê. No máximo 6 linhas e ~500 caracteres, sem números e sem a hora (a hora
já está em [Ambiente]). Nada a dizer além do dia: lista vazia, sem bloco.
"""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

MAX_PLAYERS = 2
MAX_PEOPLE = 3
MAX_PAIRS = 2
MAX_RUMORS = 2
_TAIL = 3  # últimas ações lidas para saber quem está em cena
# Teto de caracteres por linha: cabeçalho + estas + fecho ficam perto de 500.
_BODY_CHARS = 150
_HERE_CHARS = 160
_PERSON_CHARS = 75
_PAIRS_CHARS = 60
_RUMORS_CHARS = 110
_RUMOR_CHARS = 60
CLOSING = "Use com naturalidade; não cite números."

# Prazos dos avisos de privação em palavras ("13 horas" vira "horas").
_SPANS = (
    (re.compile(r"\bmenos de 1 hora\b"), "pouco tempo"),
    (re.compile(r"\b1 hora\b"), "uma hora"),
    (re.compile(r"\b1 dia\b"), "um dia"),
    (re.compile(r"\b\d+ horas\b"), "horas"),
    (re.compile(r"\b\d+ dias\b"), "dias"),
    (re.compile(r"\s*\(\d+ vezes\)"), ""),
)


def _clip(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:(")
    return cut + "…"


def _no_numbers(text: str) -> str:
    for pattern, words in _SPANS:
        text = pattern.sub(words, text)
    return " ".join(re.sub(r"\d+", " ", text).split())


def _name(card: dict | None, default: str = "Alguém") -> str:
    return " ".join(str((card or {}).get("title") or "").split()) or default


def _sheet(card: dict | None) -> dict:
    from app import npc_assets
    raw = (card or {}).get("sheet")
    sheet = raw if isinstance(raw, dict) else npc_assets.parse_sheet(raw or "")
    return sheet if isinstance(sheet, dict) else {}


# --- desejo principal (também o do juiz de NPC) ---------------------------------

def main_wish(card: dict, record) -> dict | None:
    """O desejo mais forte: o da simulação (`life.npcs`); sem ele, o do perfil."""
    from app.sim import npc_sim
    desires = record.get("desires") if isinstance(record, dict) else None
    if not isinstance(desires, list) or not desires:
        profile = _sheet(card).get("life_profile")
        desires = profile.get("desires") if isinstance(profile, dict) else None
    wishes = [wish for wish in (npc_sim._desire(raw) for raw in desires or ()) if wish]
    return max(wishes, key=lambda wish: wish["intensity"], default=None)


def wish_text(wish: dict, names: dict[str, str]) -> str:
    """"quer vingança (Nara)"; alvo sem nome conhecido, sem os parênteses."""
    from app.sim import npc_sim
    target = str(wish.get("target") or "")
    who = names.get(target) or str(wish.get("target_name") or "").strip()
    text = f"quer {npc_sim.DESIRE_TEXT.get(wish['kind'], wish['kind'])}"
    return f"{text} ({who})" if who else text


# --- corpo do jogador ------------------------------------------------------------

def _effect_key(row) -> str:
    """Texto do efeito como a natureza o guarda (80 letras, sem acento), como no turno."""
    from app.sim.state import fold
    text = (row.get("summary") or row.get("text")) if isinstance(row, dict) else row
    return fold(" ".join(str(text or "").split())[:80].strip())


def _player_nature(adventure: dict, state: dict, actor: dict, card: dict | None) -> dict:
    from app.sim import life, nature
    try:
        effects = []
        if card:
            from app import consequences
            try:
                effects = consequences.active_effects(adventure, target=_name(card, ""))
            except Exception:  # efeito estranho na ui_state não derruba o prompt
                effects = []
        spent = {_effect_key(row) for row in actor.get("spent_effects") or ()}
        if spent:
            # Volta por efeito já gasta: o efeito segue no painel, mas não traz de volta de novo.
            effects = [row for row in effects if _effect_key(row) not in spent]
        body = actor
        if not state.get("pack"):
            # Sem pacote o inventário mora no painel (`ui_state`): o anel conta.
            from app import npc_profile
            panel = npc_profile._panel_items(adventure)
            if panel:
                body = {**actor, "inventory": list(actor.get("inventory") or []) + panel}
        return life.player_nature(state, body, card, effects=effects)
    except Exception:  # noqa: BLE001
        log.warning("life_narration: natureza do jogador ilegível", exc_info=True)
        return nature.normalize(None)


def _bodies(adventure: dict, state: dict, cards: list[dict]) -> list[tuple[dict | None, dict]]:
    """(card, actor) dos jogadores com corpo: primeiro quem tem card; sem card, o dono."""
    from app.sim.state import actor_key
    actors = state.get("actors") if isinstance(state.get("actors"), dict) else {}
    out: list[tuple[dict | None, dict]] = []
    seen: set[str] = set()
    for card in cards:
        user = card.get("player_username") if isinstance(card, dict) else None
        if not user:
            continue
        key = actor_key(user)
        actor = actors.get(key)
        if key not in seen and isinstance(actor, dict):
            seen.add(key)
            out.append((card, actor))
    if not out:
        actor = actors.get(actor_key(adventure.get("owner") or ""))
        if isinstance(actor, dict) and isinstance(actor.get("needs"), dict):
            out.append((None, actor))
    return [(card, actor) for card, actor in out if not actor.get("dead")][:MAX_PLAYERS]


def _body_lines(adventure: dict, state: dict, cards: list[dict]) -> list[str]:
    from app.sim import nature, survival
    bodies = _bodies(adventure, state, cards)
    cfg = survival.settings(state)
    out = []
    for card, actor in bodies:
        needs = actor.get("needs") if isinstance(actor.get("needs"), dict) else {}
        deprivation = actor.get("deprivation") if isinstance(actor.get("deprivation"), dict) else {}
        nat = _player_nature(adventure, state, actor, card)
        bits = [row["label"] for row in survival.stage_labels(needs, nat)]
        bits += [row["label"] for row in survival.conditions(deprivation, cfg)]
        warned = [text.rstrip(". ") for text in survival.warnings(needs, deprivation, cfg, nat)]
        if not bits and not warned:
            continue
        # A natureza antes dos avisos: se o teto cortar, corta o aviso longo.
        unusual = nature.describe(nat)
        bits += ([unusual] if unusual else []) + warned
        who = "Você" if len(bodies) == 1 else _name(card, str(actor.get("name") or "Jogador"))
        out.append(_clip(_no_numbers(f"{who}: " + "; ".join(bits)) + ".", _BODY_CHARS))
    return out


# --- quem está aqui --------------------------------------------------------------

def _dead(card: dict, record) -> bool:
    return (isinstance(record, dict) and record.get("status") == "dead") \
        or str(_sheet(card).get("status") or "") == "dead"


def _people(cards: list[dict], records: dict, recent: str, place_id: str) -> list[tuple[dict, dict | None]]:
    """Os citados nas últimas ações primeiro; depois quem a simulação pôs aqui, vivo e acordado."""
    from app import npc_bonds
    out: list[tuple[dict, dict | None]] = []
    seen: set[str] = set()
    for card in npc_bonds.characters_in_text(cards, recent):
        cid = str(card.get("id") or "")
        record = records.get(cid)
        if not cid or card.get("player_username") or cid in seen or _dead(card, record):
            continue
        seen.add(cid)
        out.append((card, record if isinstance(record, dict) else None))
    if place_id:
        by_id = {str(card.get("id")): card for card in cards if card.get("id")}
        for cid, record in records.items():
            if len(out) >= MAX_PEOPLE:
                break
            card = by_id.get(str(cid))
            if (card is None or str(cid) in seen or not isinstance(record, dict)
                    or record.get("place") != place_id or record.get("dormant")
                    or card.get("player_username") or _dead(card, record)):
                continue
            seen.add(str(cid))
            out.append((card, record))
    return out[:MAX_PEOPLE]


def _person(card: dict, record: dict | None, place_id: str, names: dict[str, str], now: int) -> str:
    from app import npc_feelings
    from app.sim import life
    bits = []
    # Atividade só de quem a simulação pôs aqui: a de outro lugar engana o narrador.
    if record and record.get("activity") and record.get("place") == place_id:
        bits.append(life._VERB.get(str(record["activity"]), "ocupado"))
    feeling = npc_feelings.dominant(npc_feelings.read(_sheet(card)), now)
    if feeling:
        bits.append(npc_feelings.describe(feeling, names))
    wish = main_wish(card, record)
    if wish:
        bits.append(wish_text(wish, names))
    name = _name(card)
    return _clip(f"{name} ({'; '.join(bits)})" if bits else name, _PERSON_CHARS)


def _pairs(people: list[tuple[dict, dict | None]]) -> list[str]:
    """Até 2 pares dos presentes com laço gravado na ficha, dos mais fortes."""
    from app import progression
    from app.sim import life
    rows = []
    for index, (left, _rec) in enumerate(people):
        for right, _other in people[index + 1:]:
            left_id, right_id = str(left["id"]), str(right["id"])
            sides = []
            for sheet, other in ((_sheet(left), right_id), (_sheet(right), left_id)):
                if other in progression.relations_of(sheet):
                    sides.append(progression.relation_with(sheet, other)["affinity"])
            if not sides:
                continue
            value = round(sum(sides) / len(sides) * 2 - 100)
            label = life.relation_label(value)
            if label != "conhecidos":
                rows.append((abs(value), f"{_name(left)}–{_name(right)}, {label}"))
    rows.sort(key=lambda row: -row[0])
    return [text for _weight, text in rows[:MAX_PAIRS]]


def _rumors(life_state: dict) -> list[str]:
    from app.sim import news
    fresh = [item for item in news.known(life_state, limit=10) if item.get("new") and item.get("text")]
    return [_clip(str(item["text"]).rstrip(". "), _RUMOR_CHARS) for item in fresh[:MAX_RUMORS]]


def lines(conn, adventure: dict, state: dict, actions: list[dict]) -> list[str]:
    """Linhas do bloco [Vida]; [] quando só sobraria o dia."""
    from app import db
    from app.sim import clock, environment, life
    life_state = state.get("life") if isinstance(state.get("life"), dict) else {}
    try:
        day = max(1, int(life_state.get("day") or 1))
    except (TypeError, ValueError):
        day = 1
    week, season = life.weekday_season(day)
    cards = [card for card in db.list_cards(conn, adventure.get("id") or "") if isinstance(card, dict)]
    out: list[str] = _body_lines(adventure, state, cards)

    recent = "\n".join(str(action.get("text") or "") for action in (actions or [])[-_TAIL:])
    place = environment.current_place(conn, adventure, recent) if adventure.get("id") else None
    place_id = str((place or {}).get("id") or "")
    records = life_state.get("npcs") if isinstance(life_state.get("npcs"), dict) else {}
    people = _people(cards, records, recent, place_id)
    if people:
        names = {str(card.get("id")): _name(card) for card in cards if card.get("id")}
        names["player"] = "você"
        try:
            now = clock.now({"life": {**life_state, "day": day}})
        except Exception:  # noqa: BLE001
            now = 0
        pieces = ", ".join(_person(card, record, place_id, names, now) for card, record in people)
        out.append(_clip(f"Aqui: {pieces}.", _HERE_CHARS))
        pairs = _pairs(people)
        if pairs:
            out.append(_clip("Entre eles: " + "; ".join(pairs) + ".", _PAIRS_CHARS))
    rumors = _rumors(life_state)
    if rumors:
        out.append(_clip("Boatos aqui: " + "; ".join(rumors) + ".", _RUMORS_CHARS))
    if not out:
        return []
    return [f"[Vida] Dia {day} ({week}, {season}).", *out, CLOSING]
