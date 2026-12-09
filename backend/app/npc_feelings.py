"""Sentimentos do NPC: vários ao mesmo tempo, com alvo, causa e decaimento.

Ficam na ficha do card (`sheet["feelings"]`). O decaimento é calculado na
leitura (`current`), a partir do minuto absoluto do jogo; só `refresh_all`,
na virada do dia, regrava as fichas.

Item: {kind, label, intensity 1-100, toward ("player" | card_id | None),
cause (até 120), since, updated}.
"""

from __future__ import annotations

import json
import unicodedata

from app import db, npc_assets

# tipo → (rótulo, emoção base, decaimento por dia do jogo)
FEELINGS: dict[str, tuple[str, str, float]] = {
    "alegria": ("Alegria", "joy", 25),
    "gratidao": ("Gratidão", "joy", 8),
    "orgulho": ("Orgulho", "joy", 10),
    "esperanca": ("Esperança", "joy", 10),
    "alivio": ("Alívio", "joy", 40),
    "admiracao": ("Admiração", "joy", 5),
    "ternura": ("Ternura", "tenderness", 5),
    "paixao": ("Paixão", "tenderness", 5),
    "tristeza": ("Tristeza", "sadness", 10),
    "luto": ("Luto", "sadness", 3),
    "saudade": ("Saudade", "sadness", 5),
    "solidao": ("Solidão", "sadness", 10),
    "culpa": ("Culpa", "sadness", 6),
    "vergonha": ("Vergonha", "sadness", 8),
    "medo": ("Medo", "fear", 15),
    "ansiedade": ("Ansiedade", "fear", 20),
    "desconfianca": ("Desconfiança", "fear", 6),
    "raiva": ("Raiva", "anger", 20),
    "ressentimento": ("Ressentimento", "anger", 4),
    "ciume": ("Ciúme", "anger", 10),
    "inveja": ("Inveja", "anger", 6),
    "desprezo": ("Desprezo", "disgust", 5),
    "nojo": ("Nojo", "disgust", 20),
    "surpresa": ("Surpresa", "surprise", 60),
    "curiosidade": ("Curiosidade", "surprise", 30),
    "tedio": ("Tédio", "neutral", 40),
}

MAX_ACTIVE = 4
CAUSE_MAX = 120
DEFAULT_INTENSITY = 50
_DAY = 1440


class _Any:
    def __repr__(self) -> str:
        return "ANY"


# `dominant(..., toward=ANY)`: qualquer alvo (None quer dizer "sem alvo").
ANY = _Any()


def _fold(text) -> str:
    """Sem acento, sem caixa: "Gratidão" → "gratidao"."""
    raw = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in raw if not unicodedata.combining(ch)).casefold().strip()


_BY_NAME = {
    **{_fold(label): kind for kind, (label, _base, _decay) in FEELINGS.items()},
    **{kind: kind for kind in FEELINGS},
}


def _kind_of(value) -> str | None:
    if not isinstance(value, str):
        return None
    return _BY_NAME.get(_fold(value))


def _number(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalize(raw: dict, now: int, resolve_toward=None) -> dict | None:
    """Item cru (mente, adjudicador, simulação) → item da ficha, ou None.

    `resolve_toward(name)` devolve "player", um card_id ou None; sem ele o
    nome passa como está.
    """
    if not isinstance(raw, dict):
        return None
    kind = _kind_of(raw.get("kind"))
    if not kind:
        return None
    value = _number(raw.get("intensity"))
    intensity = DEFAULT_INTENSITY if value is None else max(1, min(100, int(value)))
    name = " ".join(str(raw.get("toward") or "").split())
    toward = None
    if name:
        toward = resolve_toward(name) if resolve_toward else name
    cause = " ".join(str(raw.get("cause") or "").split())[:CAUSE_MAX]
    return {
        "kind": kind,
        "label": FEELINGS[kind][0],
        "intensity": intensity,
        "toward": toward or None,
        "cause": cause,
        "since": int(now),
        "updated": int(now),
    }


def current(feelings, now: int) -> list[dict]:
    """Intensidade de agora, já com decaimento. Cópias, da mais forte à mais fraca."""
    if not isinstance(feelings, list):
        return []
    out = []
    for item in feelings:
        if not isinstance(item, dict):
            continue
        kind = _kind_of(item.get("kind"))
        value = _number(item.get("intensity"))
        if not kind or value is None:
            continue
        updated = _number(item.get("updated"))
        updated = now if updated is None else int(updated)
        intensity = round(min(100.0, value) - FEELINGS[kind][2] * max(0, now - updated) / _DAY)
        if intensity <= 0:
            continue
        # Relógio para trás (desfazer): não marca um "updated" anterior, senão
        # o mesmo intervalo decai duas vezes.
        out.append({**item, "kind": kind, "label": FEELINGS[kind][0],
                    "intensity": int(intensity), "updated": max(int(now), updated)})
    out.sort(key=lambda f: -f["intensity"])
    return out


def merge(feelings, new_items: list[dict], now: int) -> list[dict]:
    """Junta itens novos: mesmo (kind, toward) reforça; fica no máximo 4."""
    out: list[dict] = []
    index: dict[tuple, dict] = {}
    for item in current(feelings, now):
        key = (item["kind"], item.get("toward") or None)
        if key not in index:  # ficha antiga duplicada: fica a mais forte
            index[key] = item
            out.append(item)
    fresh = [item for item in (new_items or []) if isinstance(item, dict)]
    for item in current(fresh, now):
        key = (item["kind"], item.get("toward") or None)
        old = index.get(key)
        if old is None:
            index[key] = item
            out.append(item)
            continue
        old["intensity"] = min(100, max(old["intensity"], item["intensity"]) + 10)
        old["cause"] = item.get("cause") or old.get("cause") or ""
        old["updated"] = item["updated"]
    out.sort(key=lambda f: -f["intensity"])
    return out[:MAX_ACTIVE]


def dominant(feelings, now: int, *, toward=ANY) -> dict | None:
    """O mais forte agora; com `toward`, só os com esse alvo."""
    for item in current(feelings, now):
        if toward is ANY or (item.get("toward") or None) == toward:
            return item
    return None


def base_emotion(kind: str) -> str:
    key = _kind_of(kind)
    return FEELINGS[key][1] if key else "neutral"


def level(intensity: int) -> str:
    if intensity >= 70:
        return "forte"
    if intensity >= 35:
        return "moderado"
    return "leve"


def _toward_name(feeling: dict, names: dict[str, str] | None) -> str:
    toward = feeling.get("toward") or None
    if not toward:
        return ""
    names = names or {}
    if toward == "player":
        return names.get("player") or "você"
    return names.get(toward) or ""


def _label(feeling: dict) -> str:
    kind = _kind_of(feeling.get("kind"))
    return FEELINGS[kind][0] if kind else str(feeling.get("label") or "")


def describe(feeling: dict, names: dict[str, str]) -> str:
    """"ressentimento forte por você"; sem nome conhecido, sem o "por"."""
    if not isinstance(feeling, dict):
        return ""
    text = f"{_label(feeling).lower()} {level(int(_number(feeling.get('intensity')) or 0))}"
    who = _toward_name(feeling, names)
    return f"{text} por {who}" if who else text


def view(feeling: dict, names: dict[str, str]) -> dict | None:
    """Forma curta para a cena e a interface."""
    if not isinstance(feeling, dict):
        return None
    return {
        "kind": _kind_of(feeling.get("kind")) or "",
        "label": _label(feeling),
        "level": level(int(_number(feeling.get("intensity")) or 0)),
        "toward": feeling.get("toward") or None,
        "toward_name": _toward_name(feeling, names),
    }


def read(sheet: dict) -> list[dict]:
    """Itens da ficha como estão gravados (cópias); lixo que não é dict sai."""
    if isinstance(sheet, str):
        sheet = npc_assets.parse_sheet(sheet)
    if not isinstance(sheet, dict):
        return []
    items = sheet.get("feelings")
    if not isinstance(items, list):
        return []
    return [dict(item) for item in items if isinstance(item, dict)]


def write(sheet: dict, feelings: list[dict]) -> dict:
    """Cópia da ficha com os sentimentos; lista vazia tira a chave."""
    out = dict(sheet or {})
    items = [dict(item) for item in (feelings or []) if isinstance(item, dict)]
    if items:
        out["feelings"] = items
    else:
        out.pop("feelings", None)
    return out


def _signature(items: list) -> list[str]:
    sig = []
    for item in items:
        if not isinstance(item, dict):
            sig.append(repr(item))
            continue
        sig.append(repr((item.get("kind"), item.get("toward") or None, item.get("intensity"))))
    return sorted(sig)


def refresh_all(conn, adventure_id: str, now: int) -> int:
    """Aplica o decaimento nas fichas. Regrava só as que mudaram de verdade.

    "Mudou" é intensidade, item sumido ou lixo limpo; só o `updated` novo não
    conta, e assim o decaimento fracionário continua contando da marca antiga.
    """
    changed = 0
    for card in db.list_cards(conn, adventure_id):
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        raw = sheet.get("feelings")
        if raw is None:
            continue
        fresh = current(raw, now)
        if isinstance(raw, list) and _signature(raw) == _signature(fresh):
            continue
        db.update_card(conn, adventure_id, card["id"], {
            "sheet": json.dumps(write(sheet, fresh), ensure_ascii=False),
        })
        changed += 1
    return changed
