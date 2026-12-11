"""Traços (raça, origem, classe) e poderes com recarga.

Traço dá modificadores (atributo, perícia, recurso, bônus de item), itens
iniciais e poderes. Poder soma um bônus à rolagem, pode curar ou somar dano,
tem recarga em turnos e pode custar um recurso.

O catálogo vem do mundo (`traits`, `powers`, `trait_categories`); sem nada
no mundo, do pack (o d20 traz quatro classes). O actor guarda só os nomes
escolhidos (`traits`) e quando cada poder volta (`cooldowns`).
"""

from __future__ import annotations

from app.sim import world
from app.sim.state import fold

_KINDS = ("attack", "skill", "save", "any")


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


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _names(raw, limit: int = 8) -> list[str]:
    return [_text(row, 60) for row in (raw if isinstance(raw, list) else []) if _text(row, 60)][:limit]


# --- normalização -----------------------------------------------------------

def normalize_trait(raw: dict) -> dict:
    from app.sim import gear
    if not isinstance(raw, dict):
        raise _qerr("invalid_trait", "traço inválido")
    name = _text(raw.get("name"), 60)
    if not name:
        raise _qerr("invalid_trait", "traço sem nome")
    numeric = {}
    for key, limit in (("attributes", 10), ("skills", 10), ("resources", 50)):
        value = raw.get(key) or {}
        if isinstance(value, list):  # formato Voyage: [{attribute|skill|resource, modifier}]
            value = {
                str(row.get("attribute") or row.get("skill") or row.get("resource") or ""): row.get("modifier")
                for row in value if isinstance(row, dict)
            }
        if not isinstance(value, dict):
            raise _qerr("invalid_trait", f"{name}: {key} precisa ser objeto")
        numeric[key] = {
            str(k).strip()[:40]: max(-limit, min(limit, _int(v)))
            for k, v in value.items() if str(k).strip() and _int(v)
        }
    items = []
    for row in _list(raw.get("items") or raw.get("startingItems")):
        if isinstance(row, dict) and _text(row.get("name") or row.get("item"), 80):
            items.append({"name": _text(row.get("name") or row.get("item"), 80),
                          "qty": max(1, min(99, _int(row.get("qty") or row.get("quantity"), 1)))})
    return {
        "name": name,
        "category": fold(_text(raw.get("category"), 40)) or "traço",
        "description": _text(raw.get("description"), 300),
        "narrative": _text(raw.get("narrative") or raw.get("traitNarrativeEffects"), 400),
        "bonuses": gear.normalize_bonuses(raw.get("bonuses")),
        **numeric,
        "items": items[:8],
        "powers": _names(raw.get("powers") or raw.get("abilities")),
        "min_level": max(1, min(100, _int(raw.get("min_level"), 1))),
        "excludes": _names(raw.get("excludes") or raw.get("excludedBy")),
        # Traços que o personagem precisa ter antes de escolher este.
        "requires": _names(raw.get("requires") or raw.get("requiredTraits")),
    }


def normalize_power(raw: dict) -> dict:
    from app.sim import dice
    if not isinstance(raw, dict):
        raise _qerr("invalid_power", "poder inválido")
    name = _text(raw.get("name"), 60)
    if not name:
        raise _qerr("invalid_power", "poder sem nome")
    power = {
        "name": name,
        "description": _text(raw.get("description"), 300),
        "bonus": max(0, min(10, _int(raw.get("bonus")))),
        "cooldown": max(0, min(50, _int(raw.get("cooldown")))),
        "kinds": [k for k in _list(raw.get("kinds")) if k in _KINDS] or ["any"],
        "min_level": max(1, min(100, _int(raw.get("min_level"), 1))),
    }
    if _text(raw.get("damage_type"), 40):
        power["damage_type"] = _text(raw.get("damage_type"), 40)
    for key in ("damage", "heal"):
        expr = raw.get(key)
        if isinstance(expr, str) and expr.strip():
            try:
                dice.parse(expr)
            except ValueError as exc:
                raise _qerr("invalid_power", f"{name}: {key} inválido ({exc})") from exc
            power[key] = expr.strip()[:20]
    cost = raw.get("cost")
    if isinstance(cost, dict) and _text(cost.get("resource"), 40) and _int(cost.get("amount")) > 0:
        power["cost"] = {"resource": _text(cost.get("resource"), 40),
                         "amount": min(999, _int(cost.get("amount")))}
    return power


def normalize_category(raw: dict) -> dict:
    if not isinstance(raw, dict) or not _text(raw.get("id") or raw.get("name"), 40):
        raise _qerr("invalid_trait", "categoria de traço inválida")
    return {
        "id": fold(_text(raw.get("id") or raw.get("name"), 40)),
        "name": _text(raw.get("name") or raw.get("id"), 40),
        "start": max(0, min(5, _int(raw.get("start"), 1))),
    }


# --- catálogo ---------------------------------------------------------------

def _source(sim: dict | None, pack: dict | None, key: str):
    rows = world.section(sim, key)
    if isinstance(rows, list) and rows:
        return rows
    rows = (pack or {}).get(key)
    return rows if isinstance(rows, list) else []


def _table(rows: list, fn) -> dict[str, dict]:
    out = {}
    for row in rows:
        try:
            item = fn(row)
        except (TypeError, ValueError, AttributeError):
            continue
        out[fold(item["name"])] = item
    return out


def trait_catalog(sim: dict | None, pack: dict | None) -> dict[str, dict]:
    return _table(_source(sim, pack, "traits"), normalize_trait)


def power_catalog(sim: dict | None, pack: dict | None) -> dict[str, dict]:
    return _table(_source(sim, pack, "powers"), normalize_power)


def categories(sim: dict | None, pack: dict | None) -> list[dict]:
    rows = []
    for raw in _source(sim, pack, "trait_categories"):
        try:
            rows.append(normalize_category(raw))
        except (TypeError, ValueError, AttributeError):
            continue
    known = {row["id"] for row in rows}
    for trait in trait_catalog(sim, pack).values():
        if trait["category"] not in known:
            known.add(trait["category"])
            # Categoria que o mundo não declarou: uma escolha grátis na criação.
            rows.append({"id": trait["category"], "name": trait["category"].capitalize(), "start": 1})
    return rows


# --- traços do actor --------------------------------------------------------

def chosen(actor: dict) -> list[str]:
    rows = actor.get("traits")
    if not isinstance(rows, list):
        rows = []
        actor["traits"] = rows
    return rows


def actor_traits(sim: dict | None, actor: dict, pack: dict | None) -> list[dict]:
    table = trait_catalog(sim, pack)
    return [table[fold(name)] for name in chosen(actor) if fold(name) in table]


def choose(sim: dict, actor: dict, pack: dict | None, name: str) -> str:
    """Escolhe um traço. A escolha inicial de cada categoria é de graça; depois, gasta ponto."""
    from app.sim import gear, progress, rules
    trait = trait_catalog(sim, pack).get(fold(name or ""))
    if trait is None:
        raise _qerr("trait_not_found", f"traço desconhecido: {name}")
    if any(fold(row) == fold(trait["name"]) for row in chosen(actor)):
        raise _qerr("trait_taken", f"{trait['name']} já foi escolhido")
    from app.sim import premade
    if not actor.get("premade") and not premade.custom_allowed(sim) and premade.catalog(sim):
        raise _qerr("premade_required", "este mundo pede escolher um personagem pronto primeiro")
    if int(actor.get("level") or 1) < trait["min_level"]:
        raise _qerr("trait_locked", f"{trait['name']} pede nível {trait['min_level']}")
    mine = actor_traits(sim, actor, pack)
    blocked = {fold(x) for row in mine for x in row["excludes"]} | {fold(x) for x in trait["excludes"]}
    if fold(trait["name"]) in blocked or any(fold(row["name"]) in blocked for row in mine):
        raise _qerr("trait_excluded", f"{trait['name']} não combina com os traços atuais")
    missing = missing_requirements(trait, mine)
    if missing:
        raise _qerr("trait_locked", f"{trait['name']} pede antes: {', '.join(missing)}")
    category = next((row for row in categories(sim, pack) if row["id"] == trait["category"]), None)
    taken_here = sum(1 for row in mine if row["category"] == trait["category"])
    free = category is not None and taken_here < category["start"]
    owned = progress.points(actor)
    if not free:
        if owned["trait"] <= 0:
            raise _qerr("no_points", "nenhuma escolha de traço disponível")
        owned["trait"] -= 1
    chosen(actor).append(trait["name"])
    for row in trait["items"]:
        rules._add_item(actor, row["name"], row["qty"])
    gear.refresh(sim, actor, pack)
    return f"Traço escolhido: {trait['name']}."


def missing_requirements(trait: dict, mine: list[dict]) -> list[str]:
    """Nomes de `requires` que o personagem ainda não tem."""
    have = {fold(row["name"]) for row in mine}
    return [name for name in trait.get("requires") or [] if fold(name) not in have]


def drop(sim: dict, actor: dict, pack: dict | None, name: str) -> str:
    """Só o dono remove traço (correção); os itens dados ficam."""
    from app.sim import gear
    rows = chosen(actor)
    hit = next((row for row in rows if fold(row) == fold(name)), None)
    if hit is None:
        raise _qerr("trait_not_found", f"{name} não está entre os traços")
    rows.remove(hit)
    gear.refresh(sim, actor, pack)
    return f"Traço removido: {hit}."


def bonuses(sim: dict | None, actor: dict, pack: dict | None) -> list[dict]:
    """Traços em formato de bônus, para gear.refresh somar."""
    out: list[dict] = []
    for trait in actor_traits(sim, actor, pack):
        out.extend(trait["bonuses"])
        out.extend({"type": "attribute", "target": k, "value": v} for k, v in trait["attributes"].items())
        out.extend({"type": "skill", "target": k, "value": v} for k, v in trait["skills"].items())
        out.extend({"type": "resource_max", "target": k, "value": v} for k, v in trait["resources"].items())
    return out


# --- poderes ----------------------------------------------------------------

def powers(sim: dict | None, actor: dict, pack: dict | None) -> list[dict]:
    """Poderes que o actor tem: dos traços e os aprendidos, com o nível pedido."""
    from app.sim import learning
    table = dict(power_catalog(sim, pack))
    names: list[str] = []
    for trait in actor_traits(sim, actor, pack):
        names.extend(trait["powers"])
    names.extend(row for row in (actor.get("learned_powers") or []) if isinstance(row, str))
    for row in learning.defs(actor):
        table.setdefault(fold(row["name"]), row)
        names.append(row["name"])
    level = int(actor.get("level") or 1)
    out, seen = [], set()
    for name in names:
        power = table.get(fold(name))
        if power and fold(power["name"]) not in seen and level >= power["min_level"]:
            seen.add(fold(power["name"]))
            out.append(power)
    return out


def _cooldowns(actor: dict) -> dict:
    rows = actor.get("cooldowns")
    if not isinstance(rows, dict):
        rows = {}
        actor["cooldowns"] = rows
    return rows


def _until(actor: dict, power: dict) -> int:
    return _int(_cooldowns(actor).get(fold(power["name"])))


def blocked_for(sim: dict, actor: dict, power: dict) -> int:
    """Turnos bloqueados contando o atual (o turno já foi incrementado)."""
    return max(0, _until(actor, power) - int(sim.get("turn") or 0))


def ready_in(sim: dict, actor: dict, power: dict) -> int:
    """Para a tela, entre turnos: quantos dos próximos turnos ainda bloqueiam."""
    return max(0, _until(actor, power) - int(sim.get("turn") or 0) - 1)


def find_power(sim: dict | None, actor: dict, pack: dict | None, name: str) -> dict | None:
    want = fold(name or "")
    if not want:
        return None
    for power in powers(sim, actor, pack):
        key = fold(power["name"])
        if key == want or key in want or want in key:
            return power
    return None


def use(sim: dict, actor: dict, pack: dict | None, name: str, kind: str, out, rng) -> dict | None:
    """Tenta usar o poder citado pela intenção. Devolve o poder ativo, ou None.

    Recarregando ou sem recurso: a ação segue sem o poder e o passo diz por quê.
    """
    from app.sim import combat, dice, gear, vitality
    power = find_power(sim, actor, pack, name)
    if power is None:
        return None
    if "any" not in power["kinds"] and kind not in power["kinds"]:
        return None
    wait = blocked_for(sim, actor, power)
    if wait:
        out.steps.append({"label": "power", "text": f"{power['name']} ainda recarrega ({wait} turno(s)): sem efeito."})
        return None
    cost = power.get("cost")
    if cost and not gear.spend(sim, actor, cost["resource"], cost["amount"]):
        out.steps.append({"label": "power", "text": f"{power['name']}: falta {cost['resource']}, sem efeito."})
        return None
    if power["cooldown"]:
        _cooldowns(actor)[fold(power["name"])] = int(sim.get("turn") or 0) + power["cooldown"] + 1
    text = f"Poder: {power['name']}"
    if power["bonus"]:
        text += f" (+{power['bonus']})"
    if cost:
        text += f", gasta {cost['amount']} de {cost['resource']}"
    out.steps.append({"label": "power", "text": text + "."})
    heal = power.get("heal")
    if heal and actor.get("hp") is not None and actor.get("hp_max") is not None:
        gained = combat.healing(sim, max(0, dice.roll(heal, rng).total))
        before = int(actor["hp"])
        actor["hp"] = min(int(actor["hp_max"]), before + gained)
        who = actor.get("name") or "Jogador"
        if actor["hp"] != before:
            out.changes.append({"who": who, "what": "PV", "from": before, "to": actor["hp"]})
        out.steps.append({"label": "heal", "text": f"{power['name']}: cura {gained}. PV {before}→{actor['hp']}."})
        vitality.healed(actor, out)
    return power


def public(sim: dict | None, actor: dict | None, pack: dict | None) -> dict:
    """Catálogo e escolhas para a aba Regras."""
    from app.sim import progress
    actor = actor if isinstance(actor, dict) else {}
    mine = {fold(name) for name in actor.get("traits") or [] if isinstance(name, str)}
    return {
        "categories": categories(sim, pack),
        "catalog": list(trait_catalog(sim, pack).values()),
        "chosen": [name for name in actor.get("traits") or [] if isinstance(name, str)],
        "points": progress.points(dict(actor)) if actor else {"attribute": 0, "trait": 0},
        "powers": [
            {**power, "ready_in": ready_in(sim or {}, dict(actor), power)}
            for power in (powers(sim, actor, pack) if actor else [])
        ],
        "mine": sorted(mine),
    }


def narrator_line(sim: dict | None, actor: dict, pack: dict | None) -> str:
    """Traços (com o efeito narrativo) e poderes prontos, para o estado do personagem."""
    bits = []
    for trait in actor_traits(sim, actor, pack):
        bits.append(trait["name"] + (f" ({trait['narrative']})" if trait["narrative"] else ""))
    line = ("Traços: " + "; ".join(bits) + ".") if bits else ""
    ready = [p["name"] for p in powers(sim, actor, pack) if not ready_in(sim or {}, dict(actor), p)]
    if ready:
        line += (" " if line else "") + "Poderes prontos: " + ", ".join(ready) + "."
    return line
