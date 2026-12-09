"""Corpo: estágios das necessidades, privação, condições, avisos e escassez. Sem LLM.

Privação é o tempo seguido, em horas, com fome, sede ou energia em zero.
Limiares com os padrões (`DEFAULT_SETTINGS`, que o mundo sobrescreve na seção
`survival`):

    sede     fraqueza em 12 h (metade de thirst_weak_days), desidratação em 1 dia,
             morte em 3 dias
    fome     fraqueza em 3 dias, desnutrição 1 dia depois, morte em 21 dias
    energia  exaustão em 1 dia (um terço de sleepless_collapse_days), colapso em
             3 dias; não mata sozinha

O aviso de risco de morte começa em dois terços do prazo. Quem decide se a
morte acontece é `nature.resolve_death`; aqui só se diz a causa.
"""

from __future__ import annotations

import re

from app.sim import world
from app.sim.state import fold

DEFAULT_SETTINGS = {"enabled": True, "thirst_weak_days": 1, "thirst_death_days": 3,
                    "hunger_weak_days": 3, "hunger_death_days": 21, "sleepless_collapse_days": 3}
TRACKED = ("fome", "sede", "energia")
ORDER = ("sede", "fome", "energia", "higiene", "social", "diversao", "bexiga")
SCARCITY = ("fartura", "normal", "escassez", "fome")
DANGER = 2 / 3
_LEVELS = ("leve", "forte", "critico")

CONDITIONS = {
    "fraqueza": ("Fraqueza", 1),
    "desidratacao": ("Desidratação", 2),
    "desnutricao": ("Desnutrição", 2),
    "exaustao": ("Exaustão", 2),
}
# Rótulo por estágio (leve, forte, crítico). None: não aparece.
_LABELS = {
    "sede": ("Com sede", "Com muita sede", "Desidratando"),
    "fome": ("Com fome", "Faminto", "Morrendo de fome"),
    "energia": ("Cansado", "Exausto", "Desabando"),
    "higiene": (None, "Precisa de higiene", "Precisa de higiene"),
    "social": (None, "Sozinho", "Sozinho"),
    "diversao": (None, "Entediado", "Entediado"),
    "bexiga": (None, "Apertado", "Apertado"),
}
# Necessidade substituída: {} é a fonte ("sangue", "bateria").
_REPLACED = {
    "sede": ("Com sede de {}", "Com muita sede de {}", "Desesperado por {}"),
    "fome": ("Com fome de {}", "Com muita fome de {}", "Desesperado por {}"),
    "energia": ("{} baixa", "{} fraca", "{} acabando"),
}

# Itens e lugares, já sem acento (state.fold).
_FOOD = re.compile(r"\b(?:paes|pao|carnes?|racao|racoes|frutas?|comidas?|queijos?|"
                   r"food|rations?|breads?|meat|fruits?|cheese)\b")
_DRINK = re.compile(r"\b(?:agua|cantil|cantis|vinhos?|cervejas?|hidromel|odres?|"
                    r"water|waterskin|wine|beer|ale|mead)\b")
_WATER = re.compile(r"\b(?:rio|riacho|lagoa?|fonte|poco|cachoeira|"
                    r"river|stream|lake|well|spring|waterfall)\b")


def _num(value, default):
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _rule(nat, need: str) -> tuple[str, str]:
    """("normal" | "none" | "replaced", fonte) da natureza para a necessidade."""
    from app.sim import nature as nature_mod
    rule = nature_mod.need_rule(nat if isinstance(nat, dict) else nature_mod.DEFAULT, need)
    if isinstance(rule, dict):
        source = str(rule.get("replaced_by") or "").strip()
        return ("replaced", source) if source else ("normal", "")
    return ("none", "") if rule == "none" else ("normal", "")


def settings(state: dict) -> dict:
    """Seção `survival` do mundo sobre os padrões. Número inválido fica no padrão."""
    out = dict(DEFAULT_SETTINGS)
    raw = world.section(state, "survival")
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        if key == "enabled":
            out[key] = value is not False
        elif key in DEFAULT_SETTINGS:
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                out[key] = value
        else:
            out[key] = value
    return out


def _cfg(cfg) -> dict:
    return {**DEFAULT_SETTINGS, **(cfg if isinstance(cfg, dict) else {})}


def stage(value: float) -> str:
    value = _num(value, 0)
    if value >= 60:
        return "ok"
    if value >= 25:
        return "leve"
    if value >= 10:
        return "forte"
    return "critico"


def track(needs: dict, deprivation: dict, minutes: int, nature: dict) -> dict:
    """Horas seguidas em zero de fome, sede e energia. Sobe acima de 0, zera."""
    needs = needs if isinstance(needs, dict) else {}
    old = deprivation if isinstance(deprivation, dict) else {}
    hours = max(0.0, _num(minutes, 0)) / 60
    out = {}
    for need in TRACKED:
        if _rule(nature, need)[0] == "none" or _num(needs.get(need), 1) > 0:
            out[need] = 0
        else:
            out[need] = round(_num(old.get(need), 0) + hours, 3)
    return out


def _limits(cfg: dict) -> dict:
    """Horas de privação: (leve, condição leve, forte, condição forte, morte)."""
    thirst = _num(cfg["thirst_weak_days"], 1) * 24
    hunger = _num(cfg["hunger_weak_days"], 3) * 24
    collapse = _num(cfg["sleepless_collapse_days"], 3) * 24
    return {
        "sede": (thirst / 2, "fraqueza", thirst, "desidratacao", _num(cfg["thirst_death_days"], 3) * 24),
        "fome": (hunger, "fraqueza", hunger + 24, "desnutricao", _num(cfg["hunger_death_days"], 21) * 24),
        "energia": (None, None, collapse / 3, "exaustao", None),
    }


def _hours(deprivation, need: str) -> float:
    return _num((deprivation if isinstance(deprivation, dict) else {}).get(need), 0)


def conditions(deprivation: dict, settings: dict) -> list[dict]:
    cfg = _cfg(settings)
    if not cfg["enabled"]:
        return []
    kinds: list[str] = []
    for need, (mild_at, mild, severe_at, severe, _death) in _limits(cfg).items():
        hours = _hours(deprivation, need)
        if hours <= 0:
            continue
        kind = severe if hours >= severe_at else (mild if mild_at is not None and hours >= mild_at else None)
        if kind and kind not in kinds:
            kinds.append(kind)
    return [{"kind": kind, "label": CONDITIONS[kind][0], "penalty": CONDITIONS[kind][1]} for kind in kinds]


def lethal(deprivation: dict, settings: dict) -> str | None:
    cfg = _cfg(settings)
    if not cfg["enabled"]:
        return None
    limits = _limits(cfg)
    for need in ("sede", "fome"):
        if _hours(deprivation, need) >= limits[need][4]:
            return need
    return None


def _label(need: str, level: str, source: str) -> str | None:
    index = _LEVELS.index(level)
    if not source:
        return _LABELS[need][index]
    if need in _REPLACED:
        text = _REPLACED[need][index].format(source)
        return text[:1].upper() + text[1:]
    return f"Precisa de {source}" if index else None


def stage_labels(needs: dict, nature: dict) -> list[dict]:
    """Necessidades fora do ok, na ordem de urgência."""
    needs = needs if isinstance(needs, dict) else {}
    out = []
    for need in ORDER:
        value = _num(needs.get(need), None)
        if value is None:
            continue
        mode, source = _rule(nature, need)
        level = stage(value)
        if mode == "none" or level == "ok":
            continue
        label = _label(need, level, source)
        if label:
            out.append({"need": need, "stage": level, "label": label})
    return out


def _span(hours: float) -> str:
    if hours >= 24:
        days = int(hours // 24)
        return f"{days} dia" if days == 1 else f"{days} dias"
    whole = int(hours)
    if whole < 1:
        return "menos de 1 hora"
    return f"{whole} hora" if whole == 1 else f"{whole} horas"


def _warning(need: str, hours: float, cfg: dict, source: str) -> str:
    mild_at, _mild, severe_at, _severe, death_at = _limits(cfg)[need]
    span = _span(hours)
    if need == "energia":
        collapse = _num(cfg["sleepless_collapse_days"], 3) * 24
        what = f"Sem {source} há {span}" if source else f"Sem dormir há {span}"
        if hours >= collapse:
            return f"{what}: você está alucinando e vai desabar."
        if hours >= severe_at:
            return f"{what}: você está exausto."
        return f"Você precisa de {source} logo." if source else "Você precisa dormir logo."
    if source:
        noun = need  # "sede de sangue", "fome de almas"
        if hours >= death_at * DANGER:
            return f"Você está definhando de {noun} de {source}: {span} sem {source}."
        if hours >= severe_at:
            return f"A {noun} de {source} está te consumindo: {span} sem {source}."
        if hours >= mild_at:
            return f"A {noun} de {source} te enfraquece: {span} sem {source}."
        return f"Você precisa de {source} logo."
    if need == "sede":
        if hours >= death_at * DANGER:
            return f"Você está morrendo de sede: {span} sem beber."
        if hours >= severe_at:
            return f"Você está desidratando: {span} sem beber."
        if hours >= mild_at:
            return f"Você está fraco de sede: {span} sem beber."
        return "Você precisa beber algo logo."
    if hours >= death_at * DANGER:
        return f"Você está morrendo de fome: {span} sem comer."
    if hours >= severe_at:
        return f"Sem comer há {span}: você está desnutrido."
    if hours >= mild_at:
        return f"Sem comer há {span}: você está fraco de fome."
    return "Você precisa comer algo logo."


def warnings(needs: dict, deprivation: dict, settings: dict, nature: dict) -> list[str]:
    """Frases prontas para o jogador, da sede à energia. Só com a necessidade em zero."""
    cfg = _cfg(settings)
    if not cfg["enabled"]:
        return []
    needs = needs if isinstance(needs, dict) else {}
    out = []
    for need in ("sede", "fome", "energia"):
        mode, source = _rule(nature, need)
        if mode == "none" or _num(needs.get(need), 1) > 0:
            continue
        out.append(_warning(need, _hours(deprivation, need), cfg, source))
    return out


def _scarcity(value) -> str | None:
    label = str(value or "").strip().casefold()
    return label if label in SCARCITY else None


def _sheet(card) -> dict:
    raw = card.get("sheet") if isinstance(card, dict) else None
    if isinstance(raw, str):
        from app.npc_assets import parse_sheet
        raw = parse_sheet(raw)
    return raw if isinstance(raw, dict) else {}


def scarcity_of(state: dict, place_card: dict | None = None) -> str:
    """Ficha do lugar, depois `survival.scarcity` do mundo, depois `scarcity` do mundo."""
    section = world.section(state, "survival")
    for raw in (_sheet(place_card).get("scarcity"),
                section.get("scarcity") if isinstance(section, dict) else None,
                world.section(state, "scarcity")):
        label = _scarcity(raw)
        if label:
            return label
    return "normal"


def _item_text(item) -> str:
    if isinstance(item, dict):
        item = item.get("name") or item.get("title") or ""
    return fold(str(item or ""))


# Recipientes não somem ao beber: gastam cargas (`charges`); vazio não é bebida.
CONTAINER = re.compile(r"\b(?:cantil|cantis|odres?|waterskins?)\b")


def is_container(item) -> bool:
    return bool(CONTAINER.search(_item_text(item)))


def charges_of(item) -> int | None:
    """Cargas do recipiente; None quando nunca foi usado (cheio)."""
    if not isinstance(item, dict) or item.get("charges") is None:
        return None
    return max(0, int(_num(item.get("charges"), 0)))


def usable(item) -> bool:
    """O item ainda serve: recipiente com carga, ou qualquer outro."""
    return not is_container(item) or charges_of(item) != 0


def _place_serves(activity: str, place_kind: str, gold, scarcity: str, place_text: str) -> bool:
    scarcity = _scarcity(scarcity) or "normal"
    if place_kind == "comida_bebida":
        # Sem economia (gold None) não se paga; com economia, ao menos 1 moeda.
        return (gold is None or _num(gold, 0) >= 1) and scarcity != "fome"
    if place_kind == "moradia":
        return scarcity not in ("escassez", "fome")
    if activity == "drink" and place_kind in ("ermo", "outro"):
        return bool(_WATER.search(fold(place_text or "")))
    return False


def consume_source(activity: str, *, place_kind: str, inventory: list, gold: int | None, scarcity: str,
                   nature: dict, place_text: str = "") -> str:
    """De onde vem a comida ou a bebida: "place", "inventory" ou "" (não dá).

    O lugar vem antes do inventário: quem bebe na taverna não gasta o cantil.
    Outras atividades: sempre "place".
    """
    if activity == "feed":
        replaced = any(_rule(nature, need)[0] == "replaced" for need in ("sede", "fome"))
        return "place" if replaced and place_kind != "moradia" else ""
    if activity not in ("eat", "drink"):
        return "place"
    if _rule(nature, "fome" if activity == "eat" else "sede")[0] != "normal":
        return ""
    if _place_serves(activity, place_kind, gold, scarcity, place_text):
        return "place"
    words = _FOOD if activity == "eat" else _DRINK
    if any(usable(item) and words.search(_item_text(item)) for item in inventory or ()):
        return "inventory"
    return ""


def can_consume(activity: str, *, place_kind: str, inventory: list[str], gold: int | None, scarcity: str,
                nature: dict, place_text: str = "") -> bool:
    """Se a atividade consegue suprir a necessidade aqui. Outras atividades: sempre.

    `place_text` (título e texto do lugar) só serve para beber água no ermo.
    `gold` None: aventura sem economia, comer e beber no lugar não custam.
    """
    return bool(consume_source(activity, place_kind=place_kind, inventory=inventory, gold=gold,
                               scarcity=scarcity, nature=nature, place_text=place_text))
