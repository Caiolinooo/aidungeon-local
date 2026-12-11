"""Tipos de criatura, tipos de dano e nível de NPC.

Mundo:
    npc_types  [{name, description, resistances, vulnerabilities, immunities, hp_mult,
                 atk_mult, def_bonus, success_mod}]
    regions    [{name, description, npc_level: [min, max], realm}]

Dano tem tipo (`damage_type` na arma ou no poder; padrão "físico"). Contra um
inimigo do tipo: imune ×0, resistente ×0,5, vulnerável ×2. O nível do inimigo
vem da ficha do card (`level`) ou da faixa da região atual; cada nível acima
do 1 soma 10% de vida, +1 de ataque a cada 2 níveis e 20% de XP.

Ajuste por tipo: `atk_mult` (0,25 a 4) multiplica o dano que a criatura causa,
`def_bonus` (−10 a 10) soma à CA dela e `success_mod` (−10 a 10) soma à rolagem
de quem a ataca (no d100 cada ponto vale 5).
"""

from __future__ import annotations

from app.sim import world
from app.sim.state import fold

DEFAULT_DAMAGE = "físico"
MAX_LEVEL = 30


def _qerr(code: str, message: str):
    from app.sim.quests import QuestError
    return QuestError(code, message)


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _names(value) -> list[str]:
    rows = value if isinstance(value, list) else []
    return [fold(_text(row, 40)) for row in rows if _text(row, 40)][:12]


def _bounded(value, limit: int = 10) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0
    return max(-limit, min(limit, int(value)))


def normalize_type(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise _qerr("invalid_npc_type", "tipo de criatura inválido")
    name = _text(raw.get("name"), 60)
    if not name:
        raise _qerr("invalid_npc_type", "tipo de criatura sem nome")
    mult = raw.get("hp_mult", 1)
    mult = float(mult) if isinstance(mult, (int, float)) and not isinstance(mult, bool) else 1.0
    atk = raw.get("atk_mult", 1)
    atk = float(atk) if isinstance(atk, (int, float)) and not isinstance(atk, bool) else 1.0
    return {
        "atk_mult": max(0.25, min(4.0, atk)),
        "def_bonus": _bounded(raw.get("def_bonus")),
        "success_mod": _bounded(raw.get("success_mod")),
        "name": name,
        "description": _text(raw.get("description"), 300),
        "resistances": _names(raw.get("resistances")),
        "vulnerabilities": _names(raw.get("vulnerabilities")),
        "immunities": _names(raw.get("immunities")),
        "hp_mult": max(0.25, min(4.0, mult)),
    }


def _level_range(value) -> list[int] | None:
    if isinstance(value, int) and not isinstance(value, bool):
        value = [value, value]
    if not isinstance(value, list) or len(value) != 2:
        return None
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in value):
        return None
    low, high = sorted(max(1, min(MAX_LEVEL, v)) for v in value)
    return [low, high]


def normalize_region(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise _qerr("invalid_region", "região inválida")
    name = _text(raw.get("name"), 80)
    if not name:
        raise _qerr("invalid_region", "região sem nome")
    if "npc_level" in raw and _level_range(raw.get("npc_level")) is None:
        raise _qerr("invalid_region", f"{name}: npc_level é [mínimo, máximo]")
    return {
        "name": name,
        "description": _text(raw.get("description"), 300),
        "npc_level": _level_range(raw.get("npc_level")),
        "realm": _text(raw.get("realm"), 80),
    }


def _table(sim: dict | None, key: str, fn) -> dict:
    from app.sim.quests import QuestError
    out = {}
    rows = world.section(sim, key)
    for raw in rows if isinstance(rows, list) else []:
        try:
            row = fn(raw)
        except (QuestError, TypeError, ValueError, AttributeError):
            continue
        out[fold(row["name"])] = row
    return out


def types(sim: dict | None) -> dict:
    return _table(sim, "npc_types", normalize_type)


def regions(sim: dict | None) -> dict:
    return _table(sim, "regions", normalize_region)


def type_names(sim: dict | None) -> list[str]:
    return [row["name"] for row in types(sim).values()]


def find_type(sim: dict | None, name: str) -> dict | None:
    want = fold(name or "")
    if not want:
        return None
    table = types(sim)
    if want in table:
        return table[want]
    return next((row for key, row in table.items() if key in want or want in key), None)


def damage_type(source: dict | None) -> str:
    value = _text((source or {}).get("damage_type"), 40)
    return fold(value) if value else fold(DEFAULT_DAMAGE)


def multiplier(sim: dict | None, foe: dict, kind: str) -> float:
    row = find_type(sim, foe.get("type") or "")
    if not row:
        return 1.0
    kind = fold(kind or DEFAULT_DAMAGE)
    if kind in row["immunities"]:
        return 0.0
    if kind in row["resistances"]:
        return 0.5
    if kind in row["vulnerabilities"]:
        return 2.0
    return 1.0


def apply_damage(sim: dict | None, foe: dict, amount: int, kind: str) -> tuple[int, str]:
    """Dano depois da resistência, e a etiqueta para o passo ("" se ×1)."""
    mult = multiplier(sim, foe, kind)
    if mult == 1.0:
        return amount, ""
    final = int(amount * mult)
    label = {0.0: "imune", 0.5: "resiste", 2.0: "vulnerável"}[mult]
    return final, f" ({foe.get('name') or 'alvo'} {label} a {kind}: {amount}→{final})"


def current_region(sim: dict | None) -> dict | None:
    here = (sim or {}).get("here")
    name = here.get("region") if isinstance(here, dict) else ""
    return regions(sim).get(fold(name or "")) if name else None


def card_type(card: dict | None) -> str:
    from app import npc_assets
    if not card:
        return ""
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    return _text(sheet.get("creature") or sheet.get("npc_type"), 60)


def level_for(sim: dict | None, card: dict | None, rng) -> int:
    from app import npc_assets
    sheet = npc_assets.parse_sheet((card or {}).get("sheet") or "") if card else {}
    own = sheet.get("level")
    if isinstance(own, int) and not isinstance(own, bool) and own > 0:
        return min(MAX_LEVEL, own)
    region = current_region(sim)
    span = (region or {}).get("npc_level")
    if span:
        low, high = span
        return low + int(rng.random() * (high - low + 1)) % (high - low + 1)
    return 1


def scale(foe: dict, level: int, row: dict | None) -> None:
    """Aplica nível e tipo ao inimigo recém-criado."""
    level = max(1, min(MAX_LEVEL, int(level or 1)))
    foe["level"] = level
    bump = level - 1
    hp_mult = (row or {}).get("hp_mult", 1.0) * (1 + 0.1 * bump)
    foe["hp"] = foe["hp_max"] = max(1, round(int(foe.get("hp_max") or 1) * hp_mult))
    foe["atk"] = int(foe.get("atk") or 0) + bump // 2
    foe["xp"] = round(int(foe.get("xp") or 0) * (1 + 0.2 * bump))
    if row:
        foe["type"] = row["name"]
        if row.get("atk_mult", 1.0) != 1.0:
            foe["dmg_mult"] = round(float(foe.get("dmg_mult") or 1.0) * row["atk_mult"], 3)
        if row.get("def_bonus") and foe.get("ac") is not None:
            foe["ac"] = max(1, int(foe["ac"]) + row["def_bonus"])
        if row.get("success_mod"):
            foe["success_mod"] = row["success_mod"]


def narrator_line(sim: dict | None) -> str:
    """Tipos dos inimigos engajados, para o narrador descrever o efeito do dano."""
    bits = []
    for foe in ((sim or {}).get("foes") or {}).values():
        if not isinstance(foe, dict) or foe.get("dead"):
            continue
        row = find_type(sim, foe.get("type") or "")
        if not row and int(foe.get("level") or 1) <= 1:
            continue
        text = f"{foe.get('name')} (nível {int(foe.get('level') or 1)}"
        if row:
            text += f", {row['name']}"
            if row["immunities"]:
                text += f", imune a {', '.join(row['immunities'])}"
            if row["resistances"]:
                text += f", resiste a {', '.join(row['resistances'])}"
            if row["vulnerabilities"]:
                text += f", vulnerável a {', '.join(row['vulnerabilities'])}"
        bits.append(text + ")")
    return ("Natureza dos inimigos: " + "; ".join(bits) + ".") if bits else ""
