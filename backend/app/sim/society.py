"""Facções, estágios de relação e perícias aprendidas com o uso. Sem LLM.

- Facção: reputação do jogador de -100 a 100, com um estágio nomeado
  (Hostil … Aliada). Matar um membro custa reputação; gatilhos mudam o valor.
- Estágio de relação: o número `relationship` do vínculo do NPC (0–100) vira
  um nome (Inimigo … Íntimo) que o narrador e os gatilhos leem.
- Perícia aprendida: usar uma perícia num teste dá XP pela faixa do desfecho;
  o nível soma bônus ao próximo teste e dá XP de personagem.

O mundo pode trocar as tabelas (`faction_stages`, `relationship_stages`,
`skill_settings`).
"""

from __future__ import annotations

import re

from app.sim import world
from app.sim.quests import QuestError
from app.sim.state import fold

REP_MIN, REP_MAX = -100, 100
FACTION_STAGES = (
    {"name": "Hostil", "min": -100},
    {"name": "Desconfiada", "min": -59},
    {"name": "Neutra", "min": -19},
    {"name": "Amistosa", "min": 20},
    {"name": "Aliada", "min": 60},
)
RELATIONSHIP_STAGES = (
    {"name": "Inimigo", "min": 0},
    {"name": "Hostil", "min": 15},
    {"name": "Desconfiado", "min": 30},
    {"name": "Conhecido", "min": 45},
    {"name": "Amigo", "min": 60},
    {"name": "Próximo", "min": 75},
    {"name": "Íntimo", "min": 90},
)
KILL_PENALTY = -20
SKILL_DEFAULTS = {
    "xp": {
        "impossible": 0, "critical_failure": 0, "failure": 20, "mixed": 40,
        "basic_success": 40, "success": 60, "great_success": 100, "critical_success": 150,
    },
    "start_xp": 100,
    "xp_per_level": 40,
    "max_level": 10,
    "learn_chance": 0.1,
    "char_xp_per_level": 5,
    "d20_bonus_cap": 5,
    "d100_bonus_per_level": 5,
}
_FACTIONS_MAX = 20
_SKILLS_MAX = 40
_ID = re.compile(r"[^a-z0-9_-]+")


def _stages(sim: dict | None, key: str, fallback: tuple) -> list[dict]:
    raw = world.section(sim, key)
    rows = []
    if isinstance(raw, list):
        for row in raw:
            if isinstance(row, dict) and isinstance(row.get("name"), str) and row["name"].strip():
                try:
                    rows.append({"name": " ".join(row["name"].split())[:40], "min": int(row.get("min"))})
                except (TypeError, ValueError):
                    continue
    if len(rows) < 2:
        rows = [dict(row) for row in fallback]
    return sorted(rows, key=lambda row: row["min"])


def stage_index(stages: list[dict], value: int) -> int:
    index = 0
    for i, row in enumerate(stages):
        if value >= row["min"]:
            index = i
    return index


def stage_name(stages: list[dict], value: int) -> str:
    return stages[stage_index(stages, value)]["name"]


def stage_rank(stages: list[dict], name: str) -> int:
    want = fold(name)
    for i, row in enumerate(stages):
        if fold(row["name"]) == want:
            return i
    return -1


# --- facções ---------------------------------------------------------------

def faction_stages(sim: dict | None) -> list[dict]:
    return _stages(sim, "faction_stages", FACTION_STAGES)


def relationship_stages(sim: dict | None) -> list[dict]:
    return _stages(sim, "relationship_stages", RELATIONSHIP_STAGES)


def factions_of(sim: dict) -> dict:
    rows = sim.get("factions")
    if not isinstance(rows, dict):
        rows = {}
        sim["factions"] = rows
    return rows


def _clip(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def _clamp(value: int) -> int:
    return max(REP_MIN, min(REP_MAX, int(value)))


def normalize_faction(raw: dict, taken: set[str]) -> dict:
    if not isinstance(raw, dict):
        raise QuestError("invalid_faction", "facção inválida")
    name = _clip(raw.get("name"), 80)
    if not name:
        raise QuestError("invalid_faction", "facção sem nome")
    faction_id = _ID.sub("-", str(raw.get("id") or name).strip().lower()).strip("-")[:60] or "faccao"
    if faction_id in taken:
        raise QuestError("invalid_faction", f"facção repetida: {faction_id}")
    members = raw.get("members") or []
    if not isinstance(members, list) or len(members) > 40:
        raise QuestError("invalid_faction", "membros inválidos")
    try:
        rep = _clamp(int(raw.get("rep") or 0))
    except (TypeError, ValueError):
        raise QuestError("invalid_faction", "reputação inválida") from None
    return {
        "id": faction_id,
        "name": name,
        "description": _clip(raw.get("description"), 400),
        "rep": rep,
        "members": [_clip(row, 80) for row in members if _clip(row, 80)],
        # Só o narrador lê: sai de toda visão do jogador (public_faction).
        **({"secret": _clip(raw.get("secret"), 4000)} if _clip(raw.get("secret"), 4000) else {}),
    }


def public_faction(row: dict) -> dict:
    """A facção como o jogador pode ver: sem o segredo."""
    return {key: value for key, value in row.items() if key != "secret"}


def define_faction(sim: dict, raw: dict) -> dict:
    rows = factions_of(sim)
    if len(rows) >= _FACTIONS_MAX:
        raise QuestError("invalid_faction", "facções demais")
    faction = normalize_faction(raw, set(rows))
    rows[faction["id"]] = faction
    return faction


def delete_faction(sim: dict, faction_id: str) -> None:
    if factions_of(sim).pop(faction_id, None) is None:
        raise QuestError("faction_not_found", "facção não encontrada")


def adjust(sim: dict, faction_id: str, delta: int) -> str:
    """Muda a reputação. Devolve a nota ao jogador."""
    faction = factions_of(sim).get(faction_id)
    if not isinstance(faction, dict):
        raise QuestError("faction_not_found", f"facção não encontrada: {faction_id}")
    before = int(faction.get("rep") or 0)
    after = _clamp(before + int(delta))
    if after == before:
        return ""
    faction["rep"] = after
    stages = faction_stages(sim)
    old, new = stage_name(stages, before), stage_name(stages, after)
    if old != new:
        return f"{faction['name']}: {old} → {new}."
    return f"{faction['name']}: reputação {before} → {after}."


def factions_of_member(sim: dict, card_id: str | None, name: str) -> list[str]:
    want = {fold(name)} if name else set()
    if card_id:
        want.add(fold(str(card_id)))
    return [
        key for key, faction in factions_of(sim).items()
        if isinstance(faction, dict)
        and any(fold(member) in want for member in faction.get("members") or [])
    ]


def on_kills(sim: dict, before: dict) -> list[str]:
    """Reputação cai com cada facção de cada inimigo morto neste turno."""
    old = before.get("foes") if isinstance(before.get("foes"), dict) else {}
    notes = []
    for key, foe in (sim.get("foes") or {}).items():
        if not isinstance(foe, dict) or not foe.get("dead"):
            continue
        if isinstance(old.get(key), dict) and old[key].get("dead"):
            continue
        for faction_id in factions_of_member(sim, foe.get("card_id"), foe.get("name") or ""):
            note = adjust(sim, faction_id, KILL_PENALTY)
            if note:
                notes.append(note)
    return notes


def factions_block(sim: dict) -> str:
    rows = [row for row in factions_of(sim).values() if isinstance(row, dict)]
    if not rows:
        return ""
    stages = faction_stages(sim)
    lines = ["[Facções — atitude diante do jogador]"]
    for row in rows:
        line = f"{row['name']}: {stage_name(stages, int(row.get('rep') or 0))} (reputação {row.get('rep', 0)})."
        if row.get("description"):
            line += f" {row['description']}"
        if row.get("members"):
            line += " Membros: " + ", ".join(row["members"][:8]) + "."
        if row.get("secret"):
            line += f" Segredo (o jogador não sabe; nunca revele de graça): {row['secret'][:400]}"
        lines.append(line)
    lines.append("Membros agem conforme a atitude da facção, a menos que o vínculo pessoal diga outra coisa.")
    return "\n".join(lines)


# --- perícias aprendidas ---------------------------------------------------

def skill_settings(sim: dict | None) -> dict:
    out = {**SKILL_DEFAULTS, "xp": dict(SKILL_DEFAULTS["xp"])}
    raw = world.section(sim, "skill_settings")
    if not isinstance(raw, dict):
        return out
    for key in ("start_xp", "xp_per_level", "max_level", "char_xp_per_level",
                "d20_bonus_cap", "d100_bonus_per_level"):
        value = raw.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10000:
            out[key] = value
    chance = raw.get("learn_chance")
    if isinstance(chance, (int, float)) and not isinstance(chance, bool) and 0 <= chance <= 1:
        out["learn_chance"] = float(chance)
    if isinstance(raw.get("xp"), dict):
        for tier, value in raw["xp"].items():
            if tier in out["xp"] and isinstance(value, int) and 0 <= value <= 10000:
                out["xp"][tier] = value
    return out


def skill_levels(actor: dict) -> dict:
    rows = actor.get("skill_levels")
    if not isinstance(rows, dict):
        rows = {}
        actor["skill_levels"] = rows
    return rows


def skill_level(actor: dict, skill: str) -> int:
    row = (actor.get("skill_levels") or {}).get(fold(skill)) if skill else None
    return int(row.get("level") or 0) if isinstance(row, dict) else 0


def check_bonus(sim: dict | None, actor: dict, skill: str, resolution: str) -> int:
    """Bônus do nível da perícia no teste: d20 soma o nível (com teto), d100 soma 5 por nível."""
    level = skill_level(actor, skill)
    if not level:
        return 0
    cfg = skill_settings(sim)
    if resolution == "d100":
        return level * cfg["d100_bonus_per_level"]
    return min(level, cfg["d20_bonus_cap"])


def _known(actor: dict, skill: str) -> bool:
    folded = fold(skill)
    if folded in (actor.get("skill_levels") or {}):
        return True
    if folded in {fold(row) for row in actor.get("proficient") or []}:
        return True
    return folded in {fold(row) for row in (actor.get("skills") or {})}


def train(sim: dict, actor: dict, skill: str, tier: str, rng) -> tuple[list[str], int]:
    """XP de perícia pelo desfecho. Devolve (notas, XP de personagem ganho)."""
    name = " ".join((skill or "").split())[:40]
    if not name or not tier:
        return [], 0
    cfg = skill_settings(sim)
    rows = skill_levels(actor)
    key = fold(name)
    notes = []
    if not _known(actor, name):
        if len(rows) >= _SKILLS_MAX or rng.random() >= cfg["learn_chance"]:
            return [], 0
        notes.append(f"Aprendeu a perícia {name}.")
    row = rows.get(key) if isinstance(rows.get(key), dict) else {"name": name, "level": 0, "xp": 0}
    rows[key] = row
    gained = int(cfg["xp"].get(tier, 0))
    if not gained or int(row.get("level") or 0) >= cfg["max_level"]:
        return notes, 0
    row["xp"] = int(row.get("xp") or 0) + gained
    char_xp = 0
    while int(row["level"]) < cfg["max_level"]:
        need = cfg["start_xp"] + cfg["xp_per_level"] * int(row["level"])
        if row["xp"] < need:
            break
        row["xp"] -= need
        row["level"] = int(row["level"]) + 1
        char_xp += cfg["char_xp_per_level"]
        notes.append(f"{row['name']} subiu para o nível {row['level']}.")
    return notes, char_xp


def public_skills(actor: dict | None, sim: dict | None = None) -> list[dict]:
    cfg = skill_settings(sim)
    out = []
    for row in ((actor or {}).get("skill_levels") or {}).values():
        if not isinstance(row, dict):
            continue
        level = int(row.get("level") or 0)
        out.append({
            "name": row.get("name") or "",
            "level": level,
            "xp": int(row.get("xp") or 0),
            "next": cfg["start_xp"] + cfg["xp_per_level"] * level,
        })
    return sorted(out, key=lambda row: (-row["level"], row["name"]))
