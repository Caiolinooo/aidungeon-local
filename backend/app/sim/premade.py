"""Personagens prontos do mundo, escolhidos no começo da aventura.

`premade_characters`: [{name, description, backstory, traits, attributes, items}].
`character_creation.custom_allowed` false obriga a escolher um pronto antes
de escolher traços à mão.
"""

from __future__ import annotations

from app.sim import world
from app.sim.state import fold

_ABILITIES = ("str", "dex", "con", "int", "wis", "cha")


def _qerr(code: str, message: str):
    from app.sim.quests import QuestError
    return QuestError(code, message)


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def normalize(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise _qerr("invalid_premade", "personagem pronto inválido")
    name = _text(raw.get("name"), 80)
    if not name:
        raise _qerr("invalid_premade", "personagem pronto sem nome")
    attrs = raw.get("attributes")
    attrs = {} if attrs is None else attrs
    if not isinstance(attrs, dict):
        raise _qerr("invalid_premade", f"{name}: attributes precisa ser objeto")
    clean_attrs = {}
    for key, value in attrs.items():
        if key in _ABILITIES and isinstance(value, int) and not isinstance(value, bool):
            clean_attrs[key] = max(3, min(20, value))
    items = []
    for row in raw.get("items") if isinstance(raw.get("items"), list) else []:
        label = _text((row or {}).get("name") if isinstance(row, dict) else row, 80)
        if label:
            qty = row.get("qty") if isinstance(row, dict) and isinstance(row.get("qty"), int) else 1
            items.append({"name": label, "qty": max(1, min(99, qty))})
    traits = raw.get("traits") if isinstance(raw.get("traits"), list) else []
    return {
        "name": name,
        "description": _text(raw.get("description"), 400),
        "backstory": _text(raw.get("backstory"), 1200),
        "traits": [_text(t, 60) for t in traits if _text(t, 60)][:6],
        "attributes": clean_attrs,
        "items": items[:12],
    }


def catalog(sim: dict | None) -> list[dict]:
    rows = world.section(sim, "premade_characters")
    out = []
    for raw in rows if isinstance(rows, list) else []:
        try:
            out.append(normalize(raw))
        except (TypeError, ValueError, AttributeError):
            continue
    return out[:20]


def custom_allowed(sim: dict | None) -> bool:
    cfg = world.section(sim, "character_creation")
    return not (isinstance(cfg, dict) and cfg.get("custom_allowed") is False)


def pristine(actor: dict) -> bool:
    """Ainda dá para escolher um pronto: nada de traço, pronto ou nível."""
    return (not actor.get("premade") and not actor.get("traits")
            and int(actor.get("level") or 1) == 1 and not int(actor.get("xp") or 0))


def choose(sim: dict, actor: dict, pack: dict | None, name: str) -> str:
    from app.sim import gear, rules, traits
    row = next((p for p in catalog(sim) if fold(p["name"]) == fold(name or "")), None)
    if row is None:
        raise _qerr("premade_not_found", f"personagem pronto desconhecido: {name}")
    if not pristine(actor):
        raise _qerr("premade_locked", "o personagem já foi montado; o dono pode recomeçar a ficha")
    if row["attributes"] and (pack or {}).get("resolution") == "d20":
        abilities = {**(actor.get("abilities") or {}), **row["attributes"]}
        fresh: dict = {"actors": {}}
        rules.ensure_actor(fresh, pack, "_", actor.get("name") or "", abilities)
        made = fresh["actors"]["_"]
        # A ferida já sofrida continua: trocar de ficha não cura.
        lost = max(0, int(actor.get("hp_max") or 0) - int(actor.get("hp") or 0)) if actor.get("hp") is not None else 0
        for key in ("abilities", "hp_max", "ac"):
            actor[key] = made[key]
        actor["hp"] = max(1, made["hp_max"] - lost) if not actor.get("down") else 0
    actor["premade"] = row["name"]
    actor["background"] = row["backstory"] or row["description"]
    table = traits.trait_catalog(sim, pack)
    for trait_name in row["traits"]:
        trait = table.get(fold(trait_name))
        if trait and trait["name"] not in traits.chosen(actor):
            traits.chosen(actor).append(trait["name"])
            for item in trait["items"]:
                rules._add_item(actor, item["name"], item["qty"])
    for item in row["items"]:
        rules._add_item(actor, item["name"], item["qty"])
    gear.refresh(sim, actor, pack)
    return f"Você agora é {row['name']}."


def _offered(sim: dict | None, pack: dict | None) -> list[dict]:
    from app.sim import traits
    free = {row["id"]: row["name"] for row in traits.categories(sim, pack) if row["start"] > 0}
    out = []
    for trait in traits.trait_catalog(sim, pack).values():
        if trait["min_level"] > 1 or trait["category"] not in free:
            continue
        out.append({
            "name": trait["name"], "category": free[trait["category"]],
            "description": trait["description"] or trait["narrative"],
            "items": trait["items"], "powers": trait["powers"],
        })
    return out[:40]


def start_traits(config: dict | None) -> list[dict]:
    """Classes e traços que o mundo oferece na criação, com o kit inicial.

    Só entram os de nível 1 em categoria com escolha grátis no começo
    (`trait_categories[].start` > 0). Mundo sem traços próprios usa os do
    sistema de regras dele (o d20 traz classes).
    """
    from app.sim import packs
    config = config if isinstance(config, dict) else {}
    pack = packs.load_pack(config["rules"]) if config.get("rules") in ("d20", "d100") else None
    return _offered({"world": config}, pack)


def choose_start_trait(sim: dict, actor: dict, pack: dict | None, name: str) -> str:
    """A escolha de classe/traço da criação: só o que o mundo oferece no começo."""
    from app.sim import traits
    if fold(name or "") not in {fold(row["name"]) for row in _offered(sim, pack)}:
        raise _qerr("trait_not_found", f"este mundo não oferece {name} na criação")
    return traits.choose(sim, actor, pack, name)


def public(sim: dict | None, actor: dict | None) -> dict:
    return {
        "options": catalog(sim),
        "custom_allowed": custom_allowed(sim),
        "chosen": (actor or {}).get("premade") or "",
        "can_choose": bool(catalog(sim)) and (not actor or pristine(actor)),
    }
