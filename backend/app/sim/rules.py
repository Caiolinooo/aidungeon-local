"""Resolução determinística. Sem LLM. O rng entra de fora para o teste repetir."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from app import stats
from app.sim import combat, dice, gear, outcomes, progress, society, traits, vitality, world
from app.sim.state import fold

_ABILITY_SHORT = {
    "str": "FOR", "dex": "DES", "con": "CON", "int": "INT", "wis": "SAB", "cha": "CAR",
    "for": "FOR", "des": "DES", "tam": "TAM", "app": "APP", "pod": "POD", "edu": "EDU",
}
_D100_FROM = {
    "for": "str", "con": "con", "des": "dex", "int": "int",
    "pod": "wis", "app": "cha", "edu": "int",
}
_KINDS_WITHOUT_PACK = ("buy", "sell", "take", "use_item", "equip", "none")
# Dificuldade do modo de jogo: pontos percentuais somados à chance do jogador.
# No d20 cada 5 pontos valem 1 no alvo (CD ou CA); no d100 somam direto ao alvo.
ROLL_SHIFT = {"very easy": 20, "easy": 10, "medium": 0, "hard": -10, "very hard": -20}
_SHIFT_NAMES = {"very easy": "muito fácil", "easy": "fácil", "hard": "difícil", "very hard": "muito difícil"}


@dataclass
class Resolution:
    steps: list[dict] = field(default_factory=list)
    changes: list[dict] = field(default_factory=list)
    refusal: str | None = None
    card_status: dict[str, str] = field(default_factory=dict)
    outcome: str = ""
    outcome_kind: str = ""
    notes: list[str] = field(default_factory=list)
    # card_id → tipo de dano do golpe que matou (a natureza do NPC decide se morre).
    kill_causes: dict[str, str] = field(default_factory=dict)
    # "tipo nome" de quem derrubou o jogador a 0 PV ("fogo Dragão").
    player_hit_by: str = ""
    # A morte do jogador precisa ser decidida neste turno (vitality.after_turn).
    death_due: bool = False


def ensure_actor(state: dict, pack: dict | None, user: str, name: str,
                 sheet_stats: dict | None, legacy_inventory: list | None = None) -> dict:
    """Cria o actor uma vez. Edição posterior não é refeita."""
    from app.sim.state import actor_key
    key = actor_key(user)
    actors = state.setdefault("actors", {})
    current = actors.get(key)
    if isinstance(current, dict):
        return current
    actor: dict = {
        "name": (name or "").strip() or "Jogador",
        "hp": None,
        "hp_max": None,
        "ac": None,
        "abilities": {},
        "skills": {},
        "proficient": [],
        "level": 1,
        "xp": 0,
        "resources": {"gold": 0, "san": None},
        "inventory": _clean_inventory(legacy_inventory),
        "down": False,
        "needs": None,
    }
    resolution = (pack or {}).get("resolution")
    if resolution == "d20":
        normalized = stats.normalize_stats(sheet_stats or {})
        actor["abilities"] = {key_: normalized[key_] for key_ in stats.ABILITIES}
        hp_max = max(1, int(pack["hp"]["base"]) + stats.stat_modifier(actor["abilities"]["con"]))
        actor["hp_max"] = hp_max
        actor["hp"] = hp_max
        actor["ac"] = int(pack["ac"]["base"]) + stats.stat_modifier(actor["abilities"]["dex"])
        actor["resources"]["gold"] = int(pack.get("start_gold") or 0)
    elif resolution == "d100":
        base = stats.normalize_stats(sheet_stats or {})
        scale = int(pack.get("ability_scale") or 5)
        abilities = {}
        for key_ in pack.get("abilities") or []:
            abilities[key_] = _d100_score(key_, base, scale)
        actor["abilities"] = abilities
        hp_max = max(1, (int(abilities.get("con") or 0) + int(abilities.get("tam") or 0)) // 10)
        actor["hp_max"] = hp_max
        actor["hp"] = hp_max
        actor["resources"]["gold"] = int(pack.get("start_gold") or 0)
        san_cfg = pack.get("san") or {}
        if isinstance(san_cfg, dict) and san_cfg.get("start"):
            actor["resources"]["san"] = int(abilities.get(san_cfg["start"]) or 0)
    actors[key] = actor
    return actor


def _d100_score(key: str, base: dict, scale: int) -> int:
    if key == "tam":
        return 60
    source = _D100_FROM.get(key)
    if not source:
        return 10 * scale
    return int(base.get(source, 10)) * scale


def resolve(state: dict, pack: dict | None, intent: dict, actor_key_: str,
            cards: list[dict], penalty: int, rng) -> Resolution:
    out = Resolution()
    actors = state.setdefault("actors", {})
    actor = actors.get(actor_key_)
    if not isinstance(actor, dict):
        return out
    kind = intent.get("kind") or "none"
    was_down, was_dying = bool(actor.get("down")), vitality.is_dying(actor)
    gear.refresh(state, actor, pack)
    combat.daily_heal(state)
    if pack is None and kind not in _KINDS_WITHOUT_PACK:
        _sanity(out, actor, pack, intent, rng)
        return out
    power = None
    if intent.get("power") and not (kind == "attack" and actor.get("down")):
        power = traits.use(state, actor, pack, intent["power"], kind, out, rng)
    # Bônus de poder: no d20 soma ao total (entra como penalidade negativa, o
    # passo mostra o líquido); no d100 vale 5 pontos percentuais, como o equipamento.
    boost = int((power or {}).get("bonus") or 0)
    d100 = (pack or {}).get("resolution") == "d100"
    edge = int(penalty or 0) - (0 if d100 else boost)
    pct = 5 * boost if d100 else 0
    if kind in ("skill", "save"):
        _skill(out, actor, pack, intent, edge, rng, state, pct)
    elif kind == "attack":
        _attack(out, state, actor, pack, intent, cards, edge, rng, power, pct)
    elif kind == "use_item":
        _use_item(out, actor, pack, intent, rng, state)
    elif kind == "equip":
        _equip(out, state, actor, pack, intent)
    elif kind in ("accept_quest", "deliver"):
        from app.sim import quests
        quests.perform_delivery(state, actor, intent, pack, out)
    elif kind in ("buy", "sell") and world.section(state, "shops"):
        from app.sim import shops
        shops.trade(state, actor, pack, intent, out)
    elif kind == "buy":
        _buy(out, actor, intent, state, pack)
    elif kind == "sell":
        _sell(out, actor, intent, state, pack)
    elif kind == "take":
        _take(out, actor, intent)
    elif kind == "rest":
        _rest(out, actor, intent, state)
    elif kind == "stabilize":
        vitality.rescue(state, actor, intent.get("target") or "", out)
    if out.refusal is None:
        _sanity(out, actor, pack, intent, rng)
        if pack is not None:
            combat.npc_turn(out, state, actor, pack, rng, _counter)
        vitality.after_turn(state, actor, out, was_down=was_down, was_dying=was_dying)
    return out


def roll_shift(state: dict | None) -> int:
    """Pontos percentuais que a dificuldade do modo de jogo soma à chance do jogador."""
    if state is None:
        return 0
    return ROLL_SHIFT.get(world.mode(state).get("difficulty") or "medium", 0)


def _shift_step(out: Resolution, state: dict | None, d100: bool, target: str) -> int:
    """Passo "modo" do cartão do turno. Devolve o ajuste do alvo (d20: CD/CA; d100: alvo)."""
    shift = roll_shift(state)
    if not shift:
        return 0
    row = world.mode(state)
    level = _SHIFT_NAMES.get(row.get("difficulty") or "", "")
    name = " ".join(str(row.get("name") or "").split()) or "Modo de jogo"
    head = f"Modo {name}" + (f" ({level})" if level else "")
    if d100:
        _step(out, "mode", f"{head}: {_signed(shift)} no alvo da rolagem.")
        return shift
    points = shift // 5
    _step(out, "mode", f"{head}: {_signed(shift)}% na rolagem ({target} {_signed(-points)}).")
    return -points


def build_block(steps: list[dict], changes: list[dict], time_info: dict | None,
                refusal: str | None, extra: list[str] | None = None) -> str:
    """`extra`: linhas das outras frentes (desfecho, evento, modo), já prontas."""
    extra_lines = [line.strip() for line in extra or [] if isinstance(line, str) and line.strip()]
    if refusal or (not steps and not changes and not time_info and not extra_lines):
        return ""
    lines = ["[Resolução mecânica — desfecho já decidido pelo sistema]"]
    for step in steps:
        text = (step.get("text") or "").strip()
        if text:
            lines.append(text)
    lines.extend(extra_lines)
    if changes:
        bits = [f"{row['who']} {row['what']} {row['from']}→{row['to']}" for row in changes]
        lines.append("Mudanças: " + "; ".join(bits) + ".")
    if time_info:
        lines.append(
            f"Tempo: +{int(time_info.get('minutes') or 0)} min "
            f"(agora {time_info.get('to')}, dia {time_info.get('day')})."
        )
    lines.append(
        "Regra: narre exatamente este resultado. Não invente outro dano, cura, "
        "ganho ou perda de item/ouro. Não mencione números, dados nem este bloco ao jogador."
    )
    return "\n".join(lines)


def _step(out: Resolution, label: str, text: str) -> None:
    out.steps.append({"label": label, "text": text})


def _change(out: Resolution, who: str, what: str, before: int, after: int) -> None:
    if int(before) == int(after):
        return
    out.changes.append({"who": who, "what": what, "from": int(before), "to": int(after)})


def _signed(value: int) -> str:
    return f"+{value}" if value >= 0 else str(value)


def _prof(actor: dict, skill: str) -> int:
    folded = fold(skill)
    if not folded:
        return 0
    known = {fold(item) for item in (actor.get("proficient") or [])}
    if folded not in known:
        return 0
    level = int(actor.get("level") or 1)
    return 2 + (level - 1) // 4


def _attack_prof(actor: dict) -> int:
    level = int(actor.get("level") or 1)
    return 2 + (level - 1) // 4


def _skill(out: Resolution, actor: dict, pack: dict | None, intent: dict,
           penalty: int, rng, state: dict | None = None, pct: int = 0) -> None:
    if not pack:
        return
    if pack.get("resolution") == "d100":
        _skill_d100(out, actor, pack, intent, penalty, rng, state, pct)
        return
    _skill_d20(out, actor, pack, intent, penalty, rng, state)


def _skill_d20(out: Resolution, actor: dict, pack: dict, intent: dict,
               penalty: int, rng, state: dict | None = None) -> None:
    alias = pack.get("ability_alias") or {}
    ability = alias.get(intent.get("ability") or "wis") or alias.get("wis") or "wis"
    abilities = actor.get("abilities") or {}
    score = int(abilities.get(ability, 10)) + gear.attribute_bonus(actor, ability)
    modifier = stats.stat_modifier(score)
    prof = _prof(actor, intent.get("skill") or "")
    prof += society.check_bonus(state, actor, intent.get("skill") or "", "d20")
    prof += gear.skill_bonus(actor, intent.get("skill") or "")
    die, rolls = dice.roll_d20(rng, intent.get("advantage") or "")
    total = die + modifier + prof - int(penalty or 0)
    table = pack.get("dc") or {}
    target = int(table.get(intent.get("difficulty") or "medium", 15))
    target = max(1, target + _shift_step(out, state, False, "CD"))
    tier = outcomes.d20_skill(die, total - target)
    label = outcomes.label(tier)
    skill = (intent.get("skill") or "").strip() or ability
    short = world.attribute_short(state, ability) or _ABILITY_SHORT.get(ability, ability.upper())
    net = modifier + prof - int(penalty or 0)
    dice_txt = str(die) if len(rolls) == 1 else "/".join(str(n) for n in rolls)
    net_txt = "" if net == 0 else f" {_signed(net)}"
    _step(out, "skill",
          f"{skill} ({short}): d20 {dice_txt}{net_txt} = {total} vs CD {target} — {label}")
    out.outcome = tier
    out.outcome_kind = "skill"


def _d100_base(actor: dict, pack: dict, skill: str, ability: str) -> int:
    folded = fold(skill)
    actor_skills = {fold(key): int(value) for key, value in (actor.get("skills") or {}).items()}
    if folded and folded in actor_skills:
        return actor_skills[folded]
    pack_skills = {fold(key): int(value) for key, value in (pack.get("skills") or {}).items()}
    if folded and folded in pack_skills:
        return pack_skills[folded]
    if ability:
        alias = (pack.get("ability_alias") or {}).get(ability) or ability
        abilities = actor.get("abilities") or {}
        if alias in abilities:
            return int(abilities[alias])
    return int(pack.get("skill_default") if pack.get("skill_default") is not None else 20)


def _d100_target(base: int, penalty: int, pack: dict, difficulty: str, shift: int = 0) -> int:
    mult = float((pack.get("difficulty") or {}).get(difficulty, 1.0) or 1.0)
    scaled = max(1, base - int(penalty or 0) * 10) * mult
    return max(1, min(99, int(scaled) + int(shift or 0))) if shift else max(1, int(scaled))


def _d100_level(roll: int, alvo: int, base: int) -> str:
    if roll == 1:
        return "CRÍTICO"
    if roll == 100 or (base < 50 and roll >= 96):
        return "DESASTRE"
    if roll <= alvo // 5:
        return "EXTREMO"
    if roll <= alvo // 2:
        return "DIFÍCIL"
    if roll <= alvo:
        return "SUCESSO"
    return "FALHA"


def _skill_d100(out: Resolution, actor: dict, pack: dict, intent: dict,
                penalty: int, rng, state: dict | None = None, pct: int = 0) -> None:
    skill = (intent.get("skill") or "").strip() or "Perícia"
    base = _d100_base(actor, pack, intent.get("skill") or "", intent.get("ability") or "")
    base += society.check_bonus(state, actor, intent.get("skill") or "", "d100")
    alias = (pack.get("ability_alias") or {}).get(intent.get("ability") or "") or intent.get("ability") or ""
    base += 5 * (gear.skill_bonus(actor, intent.get("skill") or "") + gear.attribute_bonus(actor, alias)) + pct
    base = max(1, min(99, base))
    alvo = _d100_target(base, penalty, pack, intent.get("difficulty") or "medium",
                        _shift_step(out, state, True, "alvo"))
    rolled = dice.roll_d100(rng)
    label = _d100_level(rolled, alvo, base)
    tier = outcomes.d100_skill(label, rolled, alvo)
    if tier == "mixed":
        label = "SUCESSO COM CUSTO"
    _step(out, "skill", f"{skill}: d100 {rolled} vs {alvo} — {label}")
    out.outcome = tier
    out.outcome_kind = "skill"


def _attack(out: Resolution, state: dict, actor: dict, pack: dict | None,
            intent: dict, cards: list[dict], penalty: int, rng, power: dict | None = None,
            pct: int = 0) -> None:
    if not pack:
        return
    if actor.get("down"):
        out.refusal = "Seu personagem está caído e não pode atacar."
        return
    foe = _find_or_create_foe(state, pack, intent, cards, rng)
    if foe.get("dead"):
        out.refusal = f"{foe.get('name') or 'O alvo'} já está morto."
        return
    weapon = _pick_weapon(state, actor, pack, intent.get("weapon") or "")
    # `success_mod` do tipo de criatura: mais fácil (+) ou mais difícil (−) de acertar.
    mod = int(foe.get("success_mod") or 0)
    if pack.get("resolution") == "d100":
        hit, crit = _attack_d100(out, actor, pack, intent, weapon, penalty, rng, pct + 5 * mod,
                                 _shift_step(out, state, True, "alvo"))
    else:
        hit, crit = _attack_d20(out, actor, pack, weapon, foe, penalty - mod, intent, rng,
                                _shift_step(out, state, False, "CA"))
    if intent.get("hostile"):
        combat.engage(state, foe)
    if not hit:
        return
    from app.sim import creatures
    damage, note = creatures.apply_damage(
        state, foe, _weapon_damage(actor, weapon, pack, crit, rng), creatures.damage_type(weapon),
    )
    if power and power.get("damage"):
        extra, extra_note = creatures.apply_damage(
            state, foe, max(0, dice.roll(power["damage"], rng).total), creatures.damage_type(power),
        )
        damage += extra
        note += extra_note
    before = int(foe.get("hp") or 0)
    foe["hp"] = before - damage
    _change(out, foe.get("name") or "Inimigo", "PV", before, max(0, int(foe["hp"])))
    _step(out, "damage", f"Dano {damage}{note}. {foe.get('name')} PV {before}→{max(0, int(foe['hp']))}.")
    if int(foe["hp"]) <= 0:
        foe["hp"] = 0
        foe["dead"] = True
        source = power if power and power.get("damage") else weapon
        _on_kill(out, actor, pack, foe, rng, state, cause=creatures.damage_type(source))


def _attack_d20(out, actor, pack, weapon, foe, penalty, intent, rng, shift: int = 0) -> tuple[bool, bool]:
    ability = weapon.get("ability") or "str"
    modifier = stats.stat_modifier(_score(actor, ability))
    prof = _attack_prof(actor) + gear.flat(actor, "attack")
    die, rolls = dice.roll_d20(rng, intent.get("advantage") or "")
    net = modifier + prof - int(penalty or 0)
    total = die + net
    ac = max(1, int(foe.get("ac") if foe.get("ac") is not None else 10) + int(shift or 0))
    dice_txt = str(die) if len(rolls) == 1 else "/".join(str(n) for n in rolls)
    net_txt = "" if net == 0 else f" {_signed(net)}"
    name = weapon.get("_name") or "desarmado"
    hit = die != 1 and (die == 20 or total >= ac)
    out.outcome = outcomes.d20_attack(die, hit, total - ac)
    out.outcome_kind = "attack"
    if die == 1:
        _step(out, "attack", f"Ataque ({name}): d20 {dice_txt}{net_txt} = {total} vs CA {ac} — ERRO")
        return False, False
    if die == 20 or total >= ac:
        label = "CRÍTICO" if die == 20 else "ACERTO"
        _step(out, "attack", f"Ataque ({name}): d20 {dice_txt}{net_txt} = {total} vs CA {ac} — {label}")
        return True, die == 20
    _step(out, "attack", f"Ataque ({name}): d20 {dice_txt}{net_txt} = {total} vs CA {ac} — ERRO")
    return False, False


def _attack_d100(out, actor, pack, intent, weapon, penalty, rng, pct: int = 0,
                 shift: int = 0) -> tuple[bool, bool]:
    skill = weapon.get("skill") or intent.get("skill") or "luta"
    base = max(1, min(99, _d100_base(actor, pack, skill, "") + 5 * gear.flat(actor, "attack") + pct))
    alvo = _d100_target(base, penalty, pack, intent.get("difficulty") or "medium", shift)
    rolled = dice.roll_d100(rng)
    label = _d100_level(rolled, alvo, base)
    name = weapon.get("_name") or skill
    _step(out, "attack", f"Ataque ({name}): d100 {rolled} vs {alvo} — {label}")
    out.outcome = outcomes.d100_attack(label)
    out.outcome_kind = "attack"
    if label in ("DESASTRE", "FALHA"):
        return False, False
    return True, label in ("CRÍTICO", "EXTREMO")


def _weapon_damage(actor: dict, weapon: dict, pack: dict, crit: bool, rng) -> int:
    """d20: dados + modificador da habilidade; crítico rola os dados de novo.
    d100 extremo/crítico: máximo dos dados mais uma rolagem extra."""
    expr = weapon.get("dice") or "1d3"
    rolled = dice.roll(expr, rng)
    bonus = gear.flat(actor, "damage")
    if pack.get("resolution") == "d100":
        if crit:
            return max(1, dice.roll_max(expr) + rolled.total + bonus)
        return max(1, rolled.total + bonus)
    ability = weapon.get("ability") or "str"
    total = rolled.total + stats.stat_modifier(_score(actor, ability)) + bonus
    if crit:
        extra = dice.roll(expr, rng)
        total += extra.total - extra.modifier
    return max(1, total)


def _score(actor: dict, ability: str) -> int:
    return int((actor.get("abilities") or {}).get(ability, 10)) + gear.attribute_bonus(actor, ability)


def _pick_weapon(state: dict, actor: dict, pack: dict, text: str) -> dict:
    """A arma citada (catálogo do mundo ou do pack); sem citação, a equipada."""
    if text.strip():
        item = gear.lookup(state, pack, text)
        if item and item.get("dice"):
            spec = {key: item[key] for key in ("dice", "ability", "skill", "damage_type") if item.get(key)}
            spec.setdefault("ability", "str")
            spec["_name"] = item["name"]
            return spec
    chosen = _weapon(pack, text)
    if chosen.get("_name") != "desarmado":
        return chosen
    return gear.equipped_weapon(state, actor, pack) or chosen


def _weapon(pack: dict, text: str) -> dict:
    """A maior chave do pack contida no texto da arma. Senão, desarmado.

    `_score` é preenchido pelo ataque d20 antes do dano — aqui só a ficha da arma.
    """
    hay = fold(text)
    weapons = pack.get("weapons") or {}
    best_key = ""
    for key in weapons:
        folded = fold(key)
        if folded and folded in hay and len(folded) > len(fold(best_key)):
            best_key = key
    chosen = best_key or "desarmado"
    data = dict(weapons.get(chosen) or weapons.get("desarmado") or {"dice": "1d3", "ability": "str"})
    data["_name"] = chosen
    return data


def _find_or_create_foe(state: dict, pack: dict, intent: dict, cards: list[dict], rng=None) -> dict:
    target = (intent.get("target") or "").strip()
    slug = re.sub(r"\s+", "-", fold(target) or "inimigo") or "inimigo"
    foes = state.setdefault("foes", {})
    if not isinstance(foes, dict):
        foes = {}
        state["foes"] = foes
    current = foes.get(slug)
    if isinstance(current, dict):
        return current
    band = intent.get("toughness") if intent.get("toughness") in ("weak", "normal", "tough", "boss") else "normal"
    stats_row = (pack.get("toughness") or {}).get(band) or (pack.get("toughness") or {}).get("normal") or {}
    card = _matching_card(cards, target)
    mult = world.multipliers(state)
    hp = max(1, round(int(stats_row.get("hp") or 1) * mult["hp"]))
    foe = {
        "name": target or "Inimigo",
        "toughness": band,
        "hp": hp,
        "hp_max": hp,
        "dmg_mult": mult["dmg"],
        "ac": stats_row.get("ac"),
        "atk": int(stats_row.get("atk") or 0),
        "dmg": stats_row.get("dmg") or "1d4",
        "xp": combat.foe_xp(state, band, int(stats_row.get("xp") or 0)),
        "gold": stats_row.get("gold") or "",
        "card_id": card.get("id") if card else None,
        "dead": False,
    }
    from app.sim import creatures, rng as sim_rng
    # Tipo: a ficha do card ou o encontro do mundo mandam; o palpite tirado da
    # frase do jogador só vale como último recurso e nunca encolhe a vida.
    sheet_type = creatures.card_type(card)
    kind = creatures.find_type(state, sheet_type or intent.get("creature") or "")
    if kind and not sheet_type and not intent.get("_world"):
        kind = {**kind, "hp_mult": max(1.0, kind["hp_mult"])}
    level = creatures.level_for(state, card, rng or sim_rng.gameplay_rng(state))
    if kind or level > 1:
        creatures.scale(foe, level, kind)
    if kind:
        foe["xp"] = combat.foe_xp(state, band, foe["xp"], kind["name"], level)
    foes[slug] = foe
    _prune_foes(foes)
    return foe


def _prune_foes(foes: dict) -> None:
    while len(foes) > 20:
        dead_key = next((key for key, foe in foes.items() if isinstance(foe, dict) and foe.get("dead")), None)
        if dead_key is None:
            break
        del foes[dead_key]


def _matching_card(cards: list[dict], target: str) -> dict | None:
    want = fold(target)
    if not want:
        return None
    for card in cards or []:
        if (card.get("type") or "") != "character":
            continue
        if fold(card.get("title") or "") == want:
            return card
    return None


_PVP_KINDS = ("attack", "take")


def player_target(intent: dict, cards: list[dict], actor_key_: str) -> str:
    """Nome do personagem de OUTRO jogador que este ataque ou furto mira; "" se nenhum.

    Ataque: o alvo é o personagem (nome inteiro ou uma palavra dele). Pegar: o alvo,
    ou o nome dele dentro do item ("a bolsa de Lira").
    """
    from app.sim.state import actor_key
    kind = (intent or {}).get("kind")
    if kind not in _PVP_KINDS:
        return ""
    target = set(fold((intent or {}).get("target") or "").split())
    item = set(fold((intent or {}).get("item") or "").split()) if kind == "take" else set()
    for card in cards or []:
        owner = card.get("player_username") if isinstance(card, dict) else ""
        if not owner or actor_key(owner) == actor_key_:
            continue
        title = " ".join(str(card.get("title") or "").split())
        words = {word for word in fold(title).split() if len(word) > 2}
        if not words:
            continue
        if (target and (target <= set(fold(title).split()) or words <= target)) or (words & item):
            return title
    return ""


def _on_kill(out: Resolution, actor: dict, pack: dict, foe: dict, rng, state: dict | None = None, *,
             cause: str = "") -> None:
    _step(out, "kill", f"{foe.get('name')} morre.")
    xp = int(foe.get("xp") or 0)
    if xp:
        out.notes.extend(progress.gain(state, actor, pack, xp, out))
    gold_expr = foe.get("gold") or ""
    if gold_expr and pack.get("resolution") == "d20":
        gained = max(0, dice.roll(str(gold_expr), rng).total)
        resources = actor.setdefault("resources", {"gold": 0, "san": None})
        before = int(resources.get("gold") or 0)
        resources["gold"] = before + gained
        _change(out, actor.get("name") or "Jogador", "Ouro", before, resources["gold"])
        _step(out, "gold", f"Ouro {before}→{resources['gold']}.")
    card_id = foe.get("card_id")
    if card_id:
        out.card_status[str(card_id)] = "dead"
        if cause:
            out.kill_causes[str(card_id)] = cause


def _counter(out: Resolution, actor: dict, pack: dict, foe: dict, rng) -> None:
    if actor.get("hp") is None:
        return
    if pack.get("resolution") == "d100":
        rolled = dice.roll_d100(rng)
        hit = rolled <= int(foe.get("atk") or 0)
        crit = rolled == 1 and hit
        _step(out, "counter",
              f"Ataque de {foe.get('name') or 'Inimigo'}: d100 {rolled} vs "
              f"{int(foe.get('atk') or 0)} — {'ACERTO' if hit else 'ERRO'}")
    else:
        die, _rolls = dice.roll_d20(rng, "")
        total = die + int(foe.get("atk") or 0)
        ac = gear.armor_class(actor)
        ac = 10 if ac is None else int(ac)
        if die == 1:
            hit, crit = False, False
        else:
            hit = die == 20 or total >= ac
            crit = die == 20 and hit
        label = "CRÍTICO" if crit else ("ACERTO" if hit else "ERRO")
        _step(out, "counter",
              f"Ataque de {foe.get('name') or 'Inimigo'}: d20 {die} "
              f"+{int(foe.get('atk') or 0)} = {total} vs CA {ac} — {label}")
    if not hit:
        return
    expr = str(foe.get("dmg") or "1d4")
    rolled = dice.roll(expr, rng)
    damage = rolled.total
    if crit:
        damage += dice.roll(expr, rng).total - rolled.modifier
    damage = max(1, round(damage * float(foe.get("dmg_mult") or 1.0)))
    before = int(actor.get("hp") or 0)
    actor["hp"] = max(0, before - damage)
    who = actor.get("name") or "Jogador"
    _change(out, who, "PV", before, actor["hp"])
    _step(out, "counter-damage", f"Dano {damage}. {who} PV {before}→{actor['hp']}.")
    if actor["hp"] == 0:
        actor["down"] = True
        from app.sim import creatures
        out.player_hit_by = " ".join(f"{creatures.damage_type(foe)} {foe.get('name') or 'Inimigo'}".split())
        _step(out, "down", "Você caiu (0 PV).")


def _use_item(out: Resolution, actor: dict, pack: dict | None, intent: dict, rng,
              state: dict | None = None) -> None:
    item = (intent.get("item") or "").strip()
    row = _find_item(actor.get("inventory") or [], item)
    if row is None:
        shown = item or "isso"
        out.refusal = (
            f"Você não tem '{shown}' no inventário "
            "(a aba Diário permite adicioná-lo)."
        )
        return
    consumable = _consumable(pack, row.get("name") or item)
    heal = (consumable or {}).get("heal") if isinstance(consumable, dict) else None
    if heal and actor.get("hp") is not None and actor.get("hp_max") is not None:
        gained = combat.healing(state, max(0, dice.roll(str(heal), rng).total))
        before = int(actor["hp"])
        actor["hp"] = min(int(actor["hp_max"]), before + gained)
        _change(out, actor.get("name") or "Jogador", "PV", before, actor["hp"])
        _step(out, "heal", f"{row.get('name')}: cura {gained}. PV {before}→{actor['hp']}.")
        vitality.healed(actor, out)
        _consume(actor, row)
        return
    _step(out, "item", f"Você usa {row.get('name')}.")


def _equip(out: Resolution, state: dict, actor: dict, pack: dict | None, intent: dict) -> None:
    from app.sim.quests import QuestError
    item = (intent.get("item") or intent.get("weapon") or "").strip()
    if not item:
        return
    try:
        _step(out, "equip", gear.equip(state, actor, pack, item))
    except QuestError as exc:
        out.refusal = exc.message


def _buy(out: Resolution, actor: dict, intent: dict, state: dict | None = None,
         pack: dict | None = None) -> None:
    item = (intent.get("item") or "").strip()
    if not item:
        return
    resources = actor.setdefault("resources", {"gold": 0, "san": None})
    have = int(resources.get("gold") or 0)
    # Item do catálogo com valor: o preço é o do catálogo, não o palpite do modelo.
    known = gear.lookup(state, pack, item) if state is not None else None
    if known and known.get("value") is not None:
        item, cost = known["name"], int(known["value"])
    else:
        cost = int(intent.get("gold") or 0)
    if cost > have:
        out.refusal = f"Ouro insuficiente: precisa de {cost}, tem {have}."
        return
    resources["gold"] = have - cost
    _change(out, actor.get("name") or "Jogador", "Ouro", have, resources["gold"])
    _add_item(actor, item, 1)
    _step(out, "buy", f"Compra {item} por {cost}. Ouro {have}→{resources['gold']}.")


def _sell(out: Resolution, actor: dict, intent: dict, state: dict, pack: dict | None) -> None:
    """Vende uma unidade do inventário. Valor do catálogo × `item_settings.sell_ratio`
    (padrão 0,5). Item fora do catálogo vale o preço pedido até `sell_cap`
    (padrão 5): pegar algo de graça e vender não pode virar fonte de ouro."""
    name = (intent.get("item") or "").strip()
    if not name:
        return
    row = _find_item(actor.get("inventory") or [], name)
    if row is None:
        out.refusal = f"Você não tem {name} para vender."
        return
    cfg = world.section(state, "item_settings")
    cfg = cfg if isinstance(cfg, dict) else {}
    ratio = cfg.get("sell_ratio", 0.5)
    ratio = float(ratio) if isinstance(ratio, (int, float)) and not isinstance(ratio, bool) else 0.5
    cap = cfg.get("sell_cap", 5)
    cap = max(0, int(cap)) if isinstance(cap, int) and not isinstance(cap, bool) else 5
    # Só o nome exato do catálogo: "espada quebrada" não vale o preço de "espada".
    known = gear.catalog(state, pack).get(fold(row.get("name") or ""))
    if known and known.get("value") is not None:
        price = int(int(known["value"]) * max(0.0, min(1.0, ratio)))
    else:
        price = max(0, min(cap, int(intent.get("gold") or 0)))
    if int(row.get("qty") or 1) <= 1:
        row.pop("equipped", None)
    _consume(actor, row)
    gear.refresh(state, actor, pack)
    resources = actor.setdefault("resources", {"gold": 0, "san": None})
    have = int(resources.get("gold") or 0)
    resources["gold"] = have + price
    _change(out, actor.get("name") or "Jogador", "Ouro", have, resources["gold"])
    _step(out, "sell", f"Vende {row.get('name')} por {price}. Ouro {have}→{resources['gold']}.")


def _take(out: Resolution, actor: dict, intent: dict) -> None:
    item = (intent.get("item") or "").strip()
    if not item:
        return
    _add_item(actor, item, 1)
    _step(out, "take", f"Você pega {item}.")


def _rest(out: Resolution, actor: dict, intent: dict, state: dict | None = None) -> None:
    minutes = int(intent.get("minutes") or 0)
    recovered = gear.rest(state or {}, actor, minutes)
    if state is not None:
        from app.sim import party
        party.rest(state, minutes)
    if recovered:
        _step(out, "rest-resources", "Recupera " + ", ".join(recovered) + ".")
    if actor.get("hp") is None or actor.get("hp_max") is None:
        return
    before = int(actor["hp"])
    hp_max = int(actor["hp_max"])
    if minutes >= 360:
        actor["hp"] = hp_max
        _step(out, "rest", f"Descanso longo. PV {before}→{actor['hp']}.")
    elif minutes >= 60:
        actor["hp"] = min(hp_max, before + combat.healing(state, hp_max // 4))
        _step(out, "rest", f"Descanso. PV {before}→{actor['hp']}.")
    else:
        return
    _change(out, actor.get("name") or "Jogador", "PV", before, actor["hp"])
    if not vitality.healed(actor, out) and minutes >= 360:
        actor["down"] = False


def _sanity(out: Resolution, actor: dict, pack: dict | None, intent: dict, rng) -> None:
    shock = intent.get("shock") or "none"
    if shock == "none":
        return
    resources = actor.get("resources") if isinstance(actor.get("resources"), dict) else None
    if not resources or resources.get("san") is None:
        return
    if not pack:
        return
    table = (pack.get("sanity_loss") or {}).get(shock)
    if not isinstance(table, (list, tuple)) or len(table) < 2:
        return
    san = int(resources.get("san") or 0)
    rolled = dice.roll_d100(rng)
    passed = rolled <= san
    loss = _loss_amount(table[0] if passed else table[1], rng)
    resources["san"] = max(0, san - loss)
    who = actor.get("name") or "Jogador"
    _change(out, who, "SAN", san, resources["san"])
    label = "SUCESSO" if passed else "FALHA"
    _step(out, "san", f"Sanidade: d100 {rolled} vs {san} — {label}. Perda {loss}.")
    if loss >= 5:
        _step(out, "insanity", "Insanidade temporária.")
    if resources["san"] == 0:
        _step(out, "madness", "Loucura indefinida.")


def _loss_amount(expr, rng) -> int:
    if expr in (0, "0", "", None):
        return 0
    if isinstance(expr, int):
        return max(0, expr)
    text = str(expr).strip()
    if text.isdigit():
        return int(text)
    return max(0, dice.roll(text, rng).total)


def _find_item(inventory: list, name: str) -> dict | None:
    needle = fold(name)
    if not needle:
        return None
    best = None
    best_len = -1
    for row in inventory:
        if not isinstance(row, dict):
            continue
        hay = fold(row.get("name") or "")
        if not hay:
            continue
        if needle in hay or hay in needle:
            if len(hay) > best_len:
                best = row
                best_len = len(hay)
    return best


def _consumable(pack: dict | None, name: str) -> dict | None:
    if not pack:
        return None
    needle = fold(name)
    for key, value in (pack.get("consumables") or {}).items():
        folded = fold(key)
        if folded and (folded in needle or needle in folded):
            return value if isinstance(value, dict) else None
    return None


def _consume(actor: dict, row: dict) -> None:
    row["qty"] = int(row.get("qty") or 1) - 1
    if row["qty"] <= 0:
        inventory = actor.get("inventory") or []
        if row in inventory:
            inventory.remove(row)


def _add_item(actor: dict, name: str, qty: int) -> None:
    inventory = actor.setdefault("inventory", [])
    found = _find_item(inventory, name)
    if found is not None and fold(found.get("name") or "") == fold(name):
        found["qty"] = min(999, int(found.get("qty") or 0) + qty)
        return
    inventory.append({"name": name[:80], "qty": max(1, min(999, qty))})


def _clean_inventory(rows: list | None) -> list:
    clean = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()[:80]
        if not name:
            continue
        try:
            qty = int(row.get("qty") or 1)
        except (TypeError, ValueError):
            qty = 1
        item = {"name": name, "qty": max(1, min(999, qty))}
        slot = row.get("equipped")
        if isinstance(slot, str) and slot.strip():
            item["equipped"] = slot.strip()[:40]
        clean.append(item)
        if len(clean) >= 40:
            break
    return clean
