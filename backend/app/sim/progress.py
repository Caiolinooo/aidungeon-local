"""Nível do personagem: uma curva de XP e as recompensas de cada nível.

Única fonte de nível quando a aventura tem actor no motor. XP vem de inimigo
morto, perícia que sobe, missão concluída e local descoberto. Cada nível pode
dar vida, pontos de atributo, escolha de traço, recurso máximo e título.

O mundo ajusta em `level_progression` (ver DEFAULTS). A curva é a tabela
`xp_levels` do pack quando ele tem uma e o mundo não define `first_level_xp`.

Título: cada nível de `titles` libera um. Enquanto o jogador não escolhe, vale o
mais alto liberado; depois de escolher (`choose_title`), a escolha fica e um
título novo só é avisado.
"""

from __future__ import annotations

from app import stats
from app.sim import world

DEFAULTS = {
    "first_level_xp": 100,
    "extra_xp_per_level": 50,
    "max_level": 20,
    "attribute_every": 4,
    "attribute_points": 2,
    "max_attribute_d20": 20,
    "max_attribute_d100": 90,
    "trait_every": 3,
    "trait_picks": 1,
    "quest_xp": 100,
    "discovery_xp": 25,
    "titles": [],
}
_INT_KEYS = tuple(key for key, value in DEFAULTS.items() if isinstance(value, int))


def settings(sim: dict | None) -> dict:
    cfg = dict(DEFAULTS)
    custom = world.section(sim, "level_progression")
    custom = custom if isinstance(custom, dict) else {}
    for key in _INT_KEYS:
        value = custom.get(key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            cfg[key] = value
    cfg["max_level"] = max(1, min(100, cfg["max_level"]))
    titles = custom.get("titles")
    if isinstance(titles, list):
        cfg["titles"] = sorted(
            (
                {"level": int(row["level"]), "title": " ".join(str(row["title"]).split())[:60]}
                for row in titles
                if isinstance(row, dict) and isinstance(row.get("level"), int)
                and isinstance(row.get("title"), str) and row["title"].strip()
            ),
            key=lambda row: row["level"],
        )
    cfg["own_curve"] = "first_level_xp" in custom
    return cfg


def _pack_curve(pack: dict | None) -> list[int] | None:
    levels = (pack or {}).get("xp_levels")
    if isinstance(levels, list) and len(levels) >= 2 and all(isinstance(n, int) for n in levels):
        return levels
    return None


def max_level(cfg: dict, pack: dict | None) -> int:
    curve = None if cfg.get("own_curve") else _pack_curve(pack)
    return min(cfg["max_level"], len(curve)) if curve else cfg["max_level"]


def xp_for(level: int, cfg: dict, pack: dict | None) -> int:
    """XP total para chegar a `level` (nível 1 = 0)."""
    curve = None if cfg.get("own_curve") else _pack_curve(pack)
    if curve:
        return int(curve[min(level, len(curve)) - 1])
    steps = max(0, level - 1)
    return steps * cfg["first_level_xp"] + cfg["extra_xp_per_level"] * steps * (steps - 1) // 2


def title_for(cfg: dict, level: int) -> str:
    current = ""
    for row in cfg.get("titles") or []:
        if row["level"] <= level:
            current = row["title"]
    return current


def points(actor: dict) -> dict:
    raw = actor.get("points") if isinstance(actor.get("points"), dict) else {}
    clean = {"attribute": int(raw.get("attribute") or 0), "trait": int(raw.get("trait") or 0)}
    actor["points"] = clean
    return clean


def _record(out, who: str, what: str, before: int, after: int) -> None:
    if out is not None and int(before) != int(after):
        out.changes.append({"who": who, "what": what, "from": int(before), "to": int(after)})


def _step(out, label: str, text: str) -> None:
    if out is not None:
        out.steps.append({"label": label, "text": text})


def gain(sim: dict, actor: dict, pack: dict | None, amount: int, out=None) -> list[str]:
    """Soma XP e sobe quantos níveis couberem. Devolve as notas ao jogador."""
    amount = int(amount or 0)
    if amount <= 0 or not isinstance(actor, dict):
        return []
    who = actor.get("name") or "Jogador"
    before = int(actor.get("xp") or 0)
    actor["xp"] = before + amount
    _record(out, who, "XP", before, actor["xp"])
    _step(out, "xp", f"XP {before}→{actor['xp']}.")
    cfg = settings(sim)
    top = max_level(cfg, pack)
    notes: list[str] = []
    while int(actor.get("level") or 1) < top:
        level = int(actor.get("level") or 1)
        if actor["xp"] < xp_for(level + 1, cfg, pack):
            break
        actor["level"] = level + 1
        notes.extend(_rewards(sim, actor, pack, cfg, out))
    return notes


def _rewards(sim: dict, actor: dict, pack: dict | None, cfg: dict, out) -> list[str]:
    level = int(actor["level"])
    who = actor.get("name") or "Jogador"
    notes = [f"{who} chegou ao nível {level}!"]
    _step(out, "level", f"Nível {level}!")
    if (pack or {}).get("resolution") == "d20" and actor.get("hp_max") is not None:
        per = int(((pack or {}).get("hp") or {}).get("per_level") or 0)
        con = int((actor.get("abilities") or {}).get("con", 10))
        hp_gain = max(1, per + stats.stat_modifier(con))
        before_max, before_hp = int(actor["hp_max"]), int(actor.get("hp") or 0)
        actor["hp_max"] = before_max + hp_gain
        actor["hp"] = before_hp + hp_gain
        _record(out, who, "PV máx", before_max, actor["hp_max"])
        _record(out, who, "PV", before_hp, actor["hp"])
    owned = points(actor)
    if cfg["attribute_every"] and level % cfg["attribute_every"] == 0 and cfg["attribute_points"]:
        owned["attribute"] += cfg["attribute_points"]
        notes.append(f"+{cfg['attribute_points']} ponto(s) de atributo para distribuir.")
    if cfg["trait_every"] and level % cfg["trait_every"] == 0 and cfg["trait_picks"]:
        owned["trait"] += cfg["trait_picks"]
        notes.append("Um novo traço pode ser escolhido.")
    title = title_for(cfg, level)
    if title and title != title_for(cfg, level - 1):
        if actor.get("title_chosen"):
            notes.append(f"Novo título disponível: {title}.")
        else:
            actor["title"] = title
            notes.append(f"Novo título: {title}.")
    from app.sim import gear
    gear.on_level(sim, actor)
    return notes


def unlocked_titles(cfg: dict, level: int) -> list[str]:
    """Títulos já liberados, do mais antigo ao mais novo, sem repetir."""
    out: list[str] = []
    for row in cfg.get("titles") or []:
        if row["level"] <= level and row["title"] not in out:
            out.append(row["title"])
    return out


def choose_title(sim: dict, actor: dict, title: str) -> str:
    """O jogador escolhe um título entre os liberados. Vazio volta ao automático."""
    from app.sim.quests import QuestError
    cfg = settings(sim)
    level = int(actor.get("level") or 1)
    wanted = " ".join(str(title or "").split())
    if not wanted:
        actor.pop("title_chosen", None)
        actor["title"] = title_for(cfg, level)
        return "Título automático."
    hit = next((row for row in unlocked_titles(cfg, level) if row.casefold() == wanted.casefold()), None)
    if hit is None:
        raise QuestError("title_locked", f"título ainda não liberado: {wanted[:60]}")
    actor["title"] = hit
    actor["title_chosen"] = True
    return f"Título: {hit}."


def attribute_cap(sim: dict, pack: dict | None) -> int:
    cfg = settings(sim)
    d100 = (pack or {}).get("resolution") == "d100"
    return cfg["max_attribute_d100"] if d100 else cfg["max_attribute_d20"]


def spend_attribute(sim: dict, actor: dict, pack: dict | None, ability: str) -> str:
    """Gasta um ponto de atributo. d20 sobe 1; d100 sobe a escala do pack."""
    from app.sim.quests import QuestError
    owned = points(actor)
    if owned["attribute"] <= 0:
        raise QuestError("no_points", "nenhum ponto de atributo para gastar")
    abilities = actor.get("abilities") if isinstance(actor.get("abilities"), dict) else {}
    if ability not in abilities:
        raise QuestError("invalid_ability", f"atributo desconhecido: {ability}")
    cfg = settings(sim)
    d100 = (pack or {}).get("resolution") == "d100"
    step = int((pack or {}).get("ability_scale") or 5) if d100 else 1
    cap = cfg["max_attribute_d100"] if d100 else cfg["max_attribute_d20"]
    before = int(abilities[ability])
    if before + step > cap:
        raise QuestError("attribute_cap", f"{ability} já está no máximo ({cap})")
    abilities[ability] = before + step
    owned["attribute"] -= 1
    if not d100 and actor.get("hp_max") is not None:
        old_mod, new_mod = stats.stat_modifier(before), stats.stat_modifier(before + step)
        if ability == "con" and new_mod > old_mod:
            gained = int(actor.get("level") or 1)
            actor["hp_max"] = int(actor["hp_max"]) + gained
            actor["hp"] = int(actor.get("hp") or 0) + gained
        if ability == "dex" and new_mod > old_mod and actor.get("ac") is not None:
            actor["ac"] = int(actor["ac"]) + 1
    return f"{ability.upper()} {before}→{abilities[ability]}."


def view(sim: dict, actor: dict | None, pack: dict | None) -> dict | None:
    if not isinstance(actor, dict):
        return None
    cfg = settings(sim)
    level = int(actor.get("level") or 1)
    top = max_level(cfg, pack)
    return {
        "level": level,
        "xp": int(actor.get("xp") or 0),
        "next_xp": xp_for(level + 1, cfg, pack) if level < top else None,
        "max_level": top,
        "title": actor.get("title") or title_for(cfg, level),
        "points": points(dict(actor)),
        # Cartão de evolução: títulos liberados, se a escolha é do jogador e os limites.
        "titles": unlocked_titles(cfg, level),
        "title_chosen": bool(actor.get("title_chosen")),
        "attribute_cap": attribute_cap(sim, pack),
        "attribute_step": int((pack or {}).get("ability_scale") or 5)
        if (pack or {}).get("resolution") == "d100" else 1,
    }


def narrator_line(actor: dict) -> str:
    level = int(actor.get("level") or 1)
    title = actor.get("title") or ""
    return f"nível {level}" + (f", {title}" if title else "") + f" (XP {int(actor.get('xp') or 0)})"


def actor_for_card(adventure: dict, card: dict) -> dict | None:
    """O actor do motor do jogador dono deste card, se existir."""
    from app.sim import state
    loaded = state.load(adventure)
    actors = loaded.get("actors") if isinstance(loaded.get("actors"), dict) else {}
    actor = actors.get(state.actor_key(card.get("player_username") or ""))
    return actor if isinstance(actor, dict) else None


def on_quests(sim: dict, before: dict, pack: dict | None) -> list[str]:
    """Missão que virou `completed` desde `before` dá XP a cada personagem."""
    from app.sim import quests
    old = {
        row.get("id"): row.get("status")
        for row in (before or {}).get("quests") or [] if isinstance(row, dict)
    }
    actors = [a for a in (sim.get("actors") or {}).values() if isinstance(a, dict)]
    cfg = settings(sim)
    notes: list[str] = []
    for quest in quests.quests_of(sim) if actors else ():
        if not isinstance(quest, dict) or quest.get("status") != "completed":
            continue
        if old.get(quest.get("id")) == "completed" or quest.get("personal"):
            # Objetivo pessoal é anotação do jogador: não paga XP nem recompensa.
            continue
        amount = quests.reward_xp(quest, cfg["quest_xp"])
        if amount > 0:
            notes.append(f"Missão concluída: {quest.get('title')} (+{amount} XP).")
            for actor in actors:
                notes.extend(gain(sim, actor, pack, amount))
        notes.extend(quests.grant_reward(sim, quest, actors, pack))
    # Encadeamento: missão que esperava outra fica disponível quando a outra conclui.
    notes.extend(quests.unlock_chained(sim))
    return notes


def seed_from_sheet(sim: dict, actor: dict, pack: dict | None, sheet: dict | None) -> None:
    """Uma vez por actor: aventura antiga tinha nível na ficha (XP por turno).
    O actor herda esse nível pelas regras de agora, com as recompensas."""
    if actor.get("sheet_seeded"):
        return
    actor["sheet_seeded"] = True
    raw = (sheet or {}).get("progression") if isinstance((sheet or {}).get("progression"), dict) else {}
    try:
        level = int(raw.get("level") or 1)
    except (TypeError, ValueError):
        return
    cfg = settings(sim)
    level = max(1, min(level, max_level(cfg, pack)))
    if level <= int(actor.get("level") or 1):
        return
    missing = xp_for(level, cfg, pack) - int(actor.get("xp") or 0)
    if missing > 0:
        gain(sim, actor, pack, missing)
