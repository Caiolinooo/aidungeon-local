"""Equipamento, bônus somados e recursos (mana, vigor) do personagem.

Catálogo de itens: `gear` e `weapons` do pack por baixo de `items` do mundo.
Um item equipado fica marcado na própria linha do inventário (`equipped`).
Os bônus de equipamento e de traços ficam somados em `actor["mods"]`, que
`refresh` recalcula; as regras só leem esse cache.

Recursos do mundo (`resources`) moram em `actor["resources"]`, junto de ouro e
sanidade, que é onde os gatilhos já sabem ler.

`item_settings` do mundo: `slots` (espaços de equipamento), `sell_ratio`,
`sell_cap` e `categories` ([{name, color}]: as categorias que o autor quer no
filtro do inventário, cada uma com uma cor `#rrggbb`).
"""

from __future__ import annotations

import re

from app.sim import world
from app.sim.state import fold

BONUS_TYPES = ("armor", "attack", "damage", "attribute", "skill", "resource_max")
DEFAULT_SLOTS = (
    {"slot": "arma", "category": "weapon", "qty": 1},
    {"slot": "armadura", "category": "armor", "qty": 1},
    {"slot": "escudo", "category": "shield", "qty": 1},
    {"slot": "cabeça", "category": "head", "qty": 1},
    {"slot": "acessório", "category": "accessory", "qty": 2},
)
_RESERVED = ("gold", "san")


def _qerr(code: str, message: str):
    from app.sim.quests import QuestError
    return QuestError(code, message)


def _int(value, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


# --- catálogo ---------------------------------------------------------------

def normalize_bonuses(raw) -> list[dict]:
    out = []
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict) or row.get("type") not in BONUS_TYPES:
            raise _qerr("invalid_item", f"bônus inválido: {row!r}"[:120])
        value = _int(row.get("value"))
        if not value:
            continue
        bonus = {"type": row["type"], "value": max(-20, min(20, value))}
        target = row.get("target") or row.get("variable") or ""
        if row["type"] in ("attribute", "skill", "resource_max"):
            if not isinstance(target, str) or not target.strip():
                raise _qerr("invalid_item", f"bônus {row['type']} precisa de target")
            bonus["target"] = target.strip()[:40]
        out.append(bonus)
    return out[:8]


def normalize_item(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise _qerr("invalid_item", "item inválido")
    name = " ".join(str(raw.get("name") or "").split())[:80]
    if not name:
        raise _qerr("invalid_item", "item sem nome")
    item = {"name": name, "bonuses": normalize_bonuses(raw.get("bonuses"))}
    for key, limit in (("category", 40), ("slot", 40), ("tier", 40), ("description", 400), ("text", 4000)):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            item[key] = " ".join(value.split())[:limit] if key != "text" else value.strip()[:limit]
    for key in ("dice", "ability", "skill", "heal", "damage_type"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            item[key] = value.strip()[:40]
    if raw.get("value") is not None:
        item["value"] = max(0, _int(raw.get("value")))
    return item


def catalog(sim: dict | None, pack: dict | None) -> dict[str, dict]:
    """{nome dobrado: item}. Mundo vence pack; arma do pack vira item de arma."""
    out: dict[str, dict] = {}
    for name, spec in ((pack or {}).get("weapons") or {}).items():
        if name == "desarmado" or not isinstance(spec, dict):
            continue
        out[fold(name)] = {"name": name, "category": "weapon", "slot": "arma", "bonuses": [], **spec}
    for name, spec in ((pack or {}).get("gear") or {}).items():
        if isinstance(spec, dict):
            out[fold(name)] = {"name": name, "bonuses": [], **spec}
    rows = world.section(sim, "items")
    for row in rows if isinstance(rows, list) else []:
        try:
            item = normalize_item(row)
        except (TypeError, ValueError, AttributeError):
            continue
        out[fold(item["name"])] = item
    return out


def lookup(sim: dict | None, pack: dict | None, name: str) -> dict | None:
    items = catalog(sim, pack)
    want = fold(name)
    if not want:
        return None
    if want in items:
        return items[want]
    best = ""
    for key in items:
        if key and key in want and len(key) > len(best):
            best = key
    return items.get(best) if best else None


def slots(sim: dict | None) -> list[dict]:
    custom = (world.section(sim, "item_settings") or {})
    rows = custom.get("slots") if isinstance(custom, dict) else None
    if isinstance(rows, list) and rows:
        out = []
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("slot"), str) and row["slot"].strip():
                out.append({
                    "slot": row["slot"].strip()[:40],
                    "category": str(row.get("category") or row["slot"]).strip()[:40],
                    "qty": max(1, min(6, _int(row.get("qty") or row.get("quantity"), 1))),
                })
        if out:
            return out
    return [dict(row) for row in DEFAULT_SLOTS]


_COLOR = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")


def categories(sim: dict | None) -> list[dict]:
    """Categorias de item do autor: [{name, color}]. Cor fora de `#rgb`/`#rrggbb` vira ""."""
    custom = world.section(sim, "item_settings")
    rows = custom.get("categories") if isinstance(custom, dict) else None
    out, seen = [], set()
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, str):
            row = {"name": row}
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            continue
        name = " ".join(row["name"].split())[:40]
        if not name or fold(name) in seen:
            continue
        seen.add(fold(name))
        color = row.get("color") if isinstance(row.get("color"), str) else ""
        out.append({"name": name, "color": color.strip() if _COLOR.match(color.strip()) else ""})
    return out[:24]


def _slot_for(sim: dict | None, item: dict) -> str:
    table = slots(sim)
    wanted = item.get("slot") or ""
    for row in table:
        if fold(row["slot"]) == fold(wanted):
            return row["slot"]
    category = fold(item.get("category") or "")
    for row in table:
        if category and fold(row["category"]) == category:
            return row["slot"]
    return ""


# --- equipar ----------------------------------------------------------------

def _inventory(actor: dict) -> list:
    rows = actor.get("inventory")
    if not isinstance(rows, list):
        rows = []
        actor["inventory"] = rows
    return rows


def _find(actor: dict, name: str) -> dict | None:
    from app.sim.rules import _find_item
    return _find_item(_inventory(actor), name)


def equip(sim: dict, actor: dict, pack: dict | None, name: str) -> str:
    row = _find(actor, name)
    if row is None:
        raise _qerr("item_not_found", f"'{name}' não está no inventário")
    item = lookup(sim, pack, row.get("name") or "")
    slot = _slot_for(sim, item or {})
    if not item or not slot:
        raise _qerr("not_equippable", f"{row.get('name')} não é equipável")
    capacity = next((r["qty"] for r in slots(sim) if r["slot"] == slot), 1)
    holding = [r for r in _inventory(actor) if isinstance(r, dict) and r.get("equipped") == slot and r is not row]
    notes = []
    while len(holding) >= capacity:
        evicted = holding.pop(0)
        evicted.pop("equipped", None)
        notes.append(f"{evicted.get('name')} volta para a mochila.")
    row["equipped"] = slot
    refresh(sim, actor, pack)
    return " ".join([f"{row.get('name')} equipado ({slot})."] + notes)


def unequip(sim: dict, actor: dict, pack: dict | None, name: str) -> str:
    row = _find(actor, name)
    if row is None or not row.get("equipped"):
        raise _qerr("item_not_found", f"'{name}' não está equipado")
    row.pop("equipped", None)
    refresh(sim, actor, pack)
    return f"{row.get('name')} guardado."


def equipped(actor: dict) -> list[dict]:
    return [r for r in _inventory(actor) if isinstance(r, dict) and r.get("equipped")]


def equipped_weapon(sim: dict | None, actor: dict, pack: dict | None) -> dict | None:
    """Ficha da arma equipada ({dice, ability|skill, _name}), ou None."""
    for row in equipped(actor):
        item = lookup(sim, pack, row.get("name") or "")
        if item and item.get("dice") and fold(item.get("category") or "") in ("weapon", "arma"):
            spec = {key: item[key] for key in ("dice", "ability", "skill", "damage_type") if item.get(key)}
            spec.setdefault("ability", "str")
            spec["_name"] = row.get("name") or item["name"]
            return spec
    return None


# --- bônus ------------------------------------------------------------------

def refresh(sim: dict, actor: dict, pack: dict | None) -> dict:
    """Recalcula `actor["mods"]` com equipamento e traços."""
    from app.sim import traits
    mods: dict = {"armor": 0, "attack": 0, "damage": 0, "attribute": {}, "skill": {}, "resource_max": {}}
    sources: list[dict] = []
    for row in equipped(actor):
        item = lookup(sim, pack, row.get("name") or "")
        if item:
            sources.extend(item.get("bonuses") or [])
    sources.extend(traits.bonuses(sim, actor, pack))
    for bonus in sources:
        kind, value = bonus.get("type"), _int(bonus.get("value"))
        if kind in ("armor", "attack", "damage"):
            mods[kind] += value
        elif kind in ("attribute", "skill", "resource_max"):
            target = bonus.get("target") or ""
            key = fold(target) if kind == "skill" else target
            mods[kind][key] = mods[kind].get(key, 0) + value
    actor["mods"] = mods
    ensure_resources(sim, actor)
    return mods


def mods(actor: dict) -> dict:
    raw = actor.get("mods") if isinstance(actor.get("mods"), dict) else {}
    return raw


def flat(actor: dict, kind: str) -> int:
    return _int(mods(actor).get(kind))


def attribute_bonus(actor: dict, ability: str) -> int:
    return _int((mods(actor).get("attribute") or {}).get(ability))


def skill_bonus(actor: dict, skill: str) -> int:
    return _int((mods(actor).get("skill") or {}).get(fold(skill or "")))


def armor_class(actor: dict) -> int | None:
    """CA da ficha + armadura + o que um bônus de DES muda no modificador."""
    if actor.get("ac") is None:
        return None
    from app import stats
    dex = int((actor.get("abilities") or {}).get("dex", 10))
    shift = stats.stat_modifier(dex + attribute_bonus(actor, "dex")) - stats.stat_modifier(dex)
    return int(actor["ac"]) + flat(actor, "armor") + shift


# --- recursos ---------------------------------------------------------------

def normalize_resource(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise _qerr("invalid_resource", "recurso inválido")
    name = " ".join(str(raw.get("name") or "").split())[:40]
    if not name or fold(name) in _RESERVED:
        raise _qerr("invalid_resource", "recurso sem nome ou com nome reservado")
    top = max(1, min(9999, _int(raw.get("max") or raw.get("maxValue"), 10)))
    return {
        "name": name,
        "max": top,
        "initial": max(0, min(top, _int(raw.get("initial", raw.get("initialValue", top)), top))),
        "recharge": max(0, min(top, _int(raw.get("recharge") or raw.get("rechargeRate")))),
        "gain_per_level": max(0, min(999, _int(raw.get("gain_per_level") or raw.get("gainPerLevel")))),
        "color": str(raw.get("color") or "")[:20],
        "usage": " ".join(str(raw.get("usage") or raw.get("usageInstructions") or "").split())[:400],
    }


def resource_defs(sim: dict | None) -> list[dict]:
    rows = world.section(sim, "resources")
    out = []
    for row in rows if isinstance(rows, list) else []:
        try:
            out.append(normalize_resource(row))
        except (TypeError, ValueError, AttributeError):
            continue
    return out[:8]


def resource_max(sim: dict | None, actor: dict, spec: dict) -> int:
    level = int(actor.get("level") or 1)
    extra = _int((mods(actor).get("resource_max") or {}).get(spec["name"]))
    return max(0, spec["max"] + spec["gain_per_level"] * (level - 1) + extra)


def _bucket(actor: dict) -> dict:
    resources = actor.get("resources")
    if not isinstance(resources, dict):
        resources = {"gold": 0, "san": None}
        actor["resources"] = resources
    return resources


def ensure_resources(sim: dict | None, actor: dict) -> None:
    bucket = _bucket(actor)
    for spec in resource_defs(sim):
        top = resource_max(sim, actor, spec)
        if not isinstance(bucket.get(spec["name"]), int):
            bucket[spec["name"]] = min(spec["initial"], top)
        bucket[spec["name"]] = max(0, min(top, bucket[spec["name"]]))


def tick(sim: dict, actor: dict) -> None:
    """Recarga por turno."""
    bucket = _bucket(actor)
    for spec in resource_defs(sim):
        if spec["recharge"] and isinstance(bucket.get(spec["name"]), int):
            bucket[spec["name"]] = min(resource_max(sim, actor, spec), bucket[spec["name"]] + spec["recharge"])


def rest(sim: dict, actor: dict, minutes: int) -> list[str]:
    """Descanso longo enche; descanso de 1 h devolve um quarto."""
    bucket = _bucket(actor)
    lines = []
    for spec in resource_defs(sim):
        current = bucket.get(spec["name"])
        if not isinstance(current, int):
            continue
        top = resource_max(sim, actor, spec)
        if minutes >= 360:
            after = top
        elif minutes >= 60:
            after = min(top, current + max(1, top // 4))
        else:
            continue
        if after != current:
            bucket[spec["name"]] = after
            lines.append(f"{spec['name']} {current}→{after}")
    return lines


def spend(sim: dict, actor: dict, name: str, amount: int) -> bool:
    bucket = _bucket(actor)
    spec = next((row for row in resource_defs(sim) if fold(row["name"]) == fold(name)), None)
    if spec is None:
        return False
    current = bucket.get(spec["name"])
    if not isinstance(current, int) or current < amount:
        return False
    bucket[spec["name"]] = current - amount
    return True


def adjust(sim: dict, actor: dict, name: str, delta: int) -> str:
    """Efeito de gatilho: soma ao recurso, sem passar do máximo nem de zero."""
    bucket = _bucket(actor)
    if fold(name) == "gold":
        before = int(bucket.get("gold") or 0)
        bucket["gold"] = max(0, before + delta)
        return f"Ouro {before}→{bucket['gold']}."
    if fold(name) in ("hp", "health", "vida") and isinstance(actor.get("hp"), int):
        before = actor["hp"]
        top = actor.get("hp_max") if isinstance(actor.get("hp_max"), int) else max(before, before + delta)
        actor["hp"] = max(0, min(top, before + delta))
        if delta > 0:
            from app.sim import vitality
            vitality.healed(actor)
        return f"Vida {before}→{actor['hp']}."
    spec = next((row for row in resource_defs(sim) if fold(row["name"]) == fold(name)), None)
    if spec is None:
        raise _qerr("invalid_resource", f"recurso desconhecido: {name}")
    before = int(bucket.get(spec["name"]) or 0)
    bucket[spec["name"]] = max(0, min(resource_max(sim, actor, spec), before + delta))
    return f"{spec['name']} {before}→{bucket[spec['name']]}."


def on_level(sim: dict, actor: dict) -> None:
    bucket = _bucket(actor)
    for spec in resource_defs(sim):
        if spec["gain_per_level"] and isinstance(bucket.get(spec["name"]), int):
            bucket[spec["name"]] = min(resource_max(sim, actor, spec), bucket[spec["name"]] + spec["gain_per_level"])


def public_resources(sim: dict | None, actor: dict | None) -> list[dict]:
    if not isinstance(actor, dict):
        return []
    bucket = actor.get("resources") if isinstance(actor.get("resources"), dict) else {}
    return [
        {"name": spec["name"], "value": int(bucket.get(spec["name"]) or 0),
         "max": resource_max(sim, actor, spec), "color": spec["color"],
         "usage": spec["usage"], "recharge": spec["recharge"]}
        for spec in resource_defs(sim)
    ]


def resource_line(sim: dict | None, actor: dict) -> str:
    rows = public_resources(sim, actor)
    return ", ".join(f"{row['name']} {row['value']}/{row['max']}" for row in rows)


def narrator_block(sim: dict | None) -> str:
    lines = [f"{spec['name']}: {spec['usage']}" for spec in resource_defs(sim) if spec["usage"]]
    return ("[Recursos do mundo] " + " ".join(lines)) if lines else ""


# --- usar agora -------------------------------------------------------------
# A tela não decide o que dá para usar: lê `usable` e `usable_reason` de cada
# item (e de cada poder) e só desenha. `use_as` diz como o item entra no jogo:
# "action" (vira "Uso <item>" no turno) ou "equipment" (equipa pela mochila).

USE_ENDED = "A aventura terminou."
USE_DEAD = "Seu personagem morreu."
USE_EMPTY = "Acabou."
USE_EQUIPPED = "Está equipado."
USE_EQUIPMENT = "É de equipar, não de usar."


def use_block(sim: dict | None, actor: dict | None) -> str:
    """O que impede este personagem de usar qualquer coisa agora, ou ""."""
    from app.sim import ending
    if ending.ended(sim):
        return USE_ENDED
    if isinstance(actor, dict) and actor.get("dead"):
        return USE_DEAD
    return ""


def item_use(row: dict, slot: str, block: str = "") -> dict:
    """`{use_as, usable, usable_reason}` de uma linha do inventário.

    `slot` é o espaço em que o item equiparia ("" se não equipa); `block` vem de
    `use_block`. Caído ou morrendo ainda usa item: é a poção que o levanta.
    """
    if row.get("equipped") or slot:
        reason = USE_EQUIPPED if row.get("equipped") else USE_EQUIPMENT
        return {"use_as": "equipment", "usable": False, "usable_reason": reason}
    qty = row.get("qty")
    if qty is not None and _int(qty, 1) <= 0:
        reason = USE_EMPTY
    else:
        reason = block
    return {"use_as": "action", "usable": not reason, "usable_reason": reason}


def mark_powers(sim: dict | None, actor: dict | None, powers: list) -> list:
    """Põe `usable` e `usable_reason` em cada poder de `traits.public` (precisa de `ready_in`).

    Mesma ordem de `traits.use`: recarga primeiro, depois o custo em recurso.
    """
    block = use_block(sim, actor)
    actor = actor if isinstance(actor, dict) else {}
    bucket = actor.get("resources") if isinstance(actor.get("resources"), dict) else {}
    specs = {fold(spec["name"]): spec for spec in resource_defs(sim)}
    for power in powers if isinstance(powers, list) else []:
        if not isinstance(power, dict):
            continue
        wait = _int(power.get("ready_in"))
        cost = power.get("cost") if isinstance(power.get("cost"), dict) else None
        reason = block
        if not reason and wait > 0:
            reason = f"Recarrega em {wait} {'turno' if wait == 1 else 'turnos'}"
        if not reason and cost:
            spec = specs.get(fold(str(cost.get("resource") or "")))
            have = bucket.get(spec["name"]) if spec else None
            if spec and not isinstance(have, int):
                # Recurso ainda não aberto na ficha: o turno abre com o valor inicial.
                have = min(spec["initial"], resource_max(sim, actor, spec))
            if spec is None or have < _int(cost.get("amount")):
                reason = f"Falta {spec['name'] if spec else cost.get('resource')}"
        power["usable"] = not reason
        power["usable_reason"] = reason
    return powers


def public_items(sim: dict | None, actor: dict | None, pack: dict | None) -> list[dict]:
    """Inventário com o que o catálogo sabe de cada item e se dá para usá-lo agora."""
    out = []
    colors = {fold(row["name"]): row["color"] for row in categories(sim)}
    block = use_block(sim, actor)
    for row in _inventory(actor or {}):
        if not isinstance(row, dict) or not row.get("name"):
            continue
        item = lookup(sim, pack, row["name"]) or {}
        slot = _slot_for(sim, item) if item else ""
        category = " ".join(str(item.get("category") or "").split())[:40]
        out.append({
            "category": category,
            "category_color": colors.get(fold(category), "") if category else "",
            "name": row["name"],
            "qty": int(row.get("qty") or 1),
            "equipped": row.get("equipped") or "",
            "slot": slot,
            "bonuses": item.get("bonuses") or [],
            "description": item.get("description") or "",
            "text": item.get("text") or "",
            "dice": item.get("dice") or "",
            "tier": item.get("tier") or "",
            "value": item.get("value"),
            "damage_type": item.get("damage_type") or "",
            **item_use(row, slot, block),
        })
    return out
