"""NPCs agem em combate: cada inimigo engajado escolhe e executa seu turno.

Um inimigo fica engajado quando o jogador o ataca e ele revida (`hostile`),
ou quando um NPC em cena tem intenção de ataque (`npc_bonds.attack_intent`)
e puxa a briga. O engajamento
vale por `ENGAGE_TURNS` turnos depois do último golpe trocado: se o jogador
foge ou para de lutar, a luta termina sozinha.

A decisão de cada inimigo vem de uma política sem LLM (fugir, se render ou
atacar, pela vida que resta e pelo porte). Com `sim.npc_tactics_llm` ligado,
o motor pede antes ao modelo um plano por inimigo e a política só cobre quem
o plano não decidiu. A execução do ataque é sempre do motor.
"""

from __future__ import annotations

import json
import logging
import re

log = logging.getLogger("aidungeon.sim.combat")

ENGAGE_TURNS = 2
# Ações por turno pelo porte. Um contra-ataque por turno para fraco e normal
# mantém o pack d20 equilibrado; forte e chefe pesam mais.
ACTIONS = {"weak": 1, "normal": 1, "tough": 2, "boss": 3}
PLANS = ("attack", "flee", "surrender", "hold")
_LOW_HP = 0.25


def _turn(state: dict) -> int:
    return int(state.get("turn") or 0)


def engage(state: dict, foe: dict) -> None:
    foe["engaged_until"] = _turn(state) + ENGAGE_TURNS
    foe.pop("fled", None)
    foe.pop("surrendered", None)


def is_active(state: dict, foe: dict) -> bool:
    if not isinstance(foe, dict) or foe.get("dead") or foe.get("fled") or foe.get("surrendered"):
        return False
    until = foe.get("engaged_until")
    return isinstance(until, int) and until >= _turn(state)


def active_foes(state: dict) -> list[tuple[str, dict]]:
    foes = state.get("foes") if isinstance(state.get("foes"), dict) else {}
    return [(key, foe) for key, foe in foes.items() if is_active(state, foe)]


def _decide(foe: dict, rng) -> str:
    hp = int(foe.get("hp") or 0)
    hp_max = max(1, int(foe.get("hp_max") or 1))
    if hp > hp_max * _LOW_HP:
        return "attack"
    band = foe.get("toughness") or "normal"
    if band == "weak":
        return "flee"
    if band == "normal":
        return "surrender" if rng.random() < 0.5 else "attack"
    return "attack"


def npc_turn(out, state: dict, actor: dict, pack: dict, rng, counter) -> None:
    """Cada inimigo engajado age. `counter` é o ataque do motor (rules._counter)."""
    from app.sim import party
    plans = state.pop("npc_plans", None)
    plans = plans if isinstance(plans, dict) else {}
    # Companheiros agem primeiro; quem eles derrubam não revida.
    if active_foes(state):
        party.act(out, state, actor, pack, rng)
    for key, foe in active_foes(state):
        if actor.get("down"):
            return
        name = foe.get("name") or "Inimigo"
        plan = plans.get(key) if isinstance(plans.get(key), dict) else None
        choice = plan.get("action") if plan and plan.get("action") in PLANS else _decide(foe, rng)
        tactic = (plan or {}).get("tactic") or ""
        if tactic:
            out.steps.append({"label": "npc", "text": f"{name}: {tactic}"})
        if choice == "flee":
            foe["fled"] = True
            out.steps.append({"label": "npc", "text": f"{name} foge da luta."})
            continue
        if choice == "surrender":
            foe["surrendered"] = True
            out.steps.append({"label": "npc", "text": f"{name} se rende."})
            continue
        if choice == "hold":
            out.steps.append({"label": "npc", "text": f"{name} recua e não ataca neste turno."})
            continue
        for _ in range(ACTIONS.get(foe.get("toughness") or "normal", 1)):
            target = party.pick_target(state, actor, rng)
            if target is not None:
                party.foe_hits(out, target, foe, pack, rng)
                continue
            counter(out, actor, pack, foe, rng)
            if actor.get("down"):
                return


def stance_aggressors(state: dict, pack: dict | None, cards: list[dict], scene_text: str) -> list[str]:
    """NPCs em cena com intenção real de ataque puxam a briga: viram inimigos engajados.

    A regra é `npc_bonds.attack_intent`: vínculo hostil ou raiva forte contra o
    jogador. Ambiente e ruído mudam a fala, nunca começam uma luta sozinhos.
    """
    if not pack:
        return []
    from app import npc_assets, npc_bonds, npc_feelings
    from app.sim import clock, party, rules
    started = []
    allies = party.card_ids(state)
    now = clock.now(state) if isinstance(state.get("life"), dict) else 0
    for card in npc_bonds.characters_in_text(cards, scene_text)[:4]:
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        if sheet.get("status") in ("dead", "missing") or card.get("player_username"):
            continue
        if str(card.get("id")) in allies:
            continue
        bonds = npc_bonds.read_bonds(sheet)
        feelings = npc_feelings.current(npc_feelings.read(sheet), now)
        if not npc_bonds.attack_intent(bonds, feelings=feelings,
                                       obedience=npc_bonds._obedience_of(card)):
            continue
        foe = rules._find_or_create_foe(state, pack, {"target": card.get("title") or ""}, cards)
        # Quem já morreu, fugiu ou se rendeu não volta sozinho para a luta.
        if foe.get("dead") or foe.get("fled") or foe.get("surrendered") or is_active(state, foe):
            continue
        engage(state, foe)
        started.append(foe.get("name") or "")
    return [name for name in started if name]


# --- plano opcional pelo modelo -------------------------------------------

_SYSTEM = """Você decide o que cada inimigo tenta fazer neste turno de combate de um RPG.
Responda SOMENTE JSON: {"plans": [{"id": "...", "action": "attack|flee|surrender|hold", "tactic": "..."}]}
- Uma entrada por inimigo da lista, usando o id dado.
- action: attack para lutar; flee para fugir; surrender para se render; hold para recuar, ameaçar ou se reposicionar sem atacar.
- tactic: uma frase curta no imperativo, em português, dizendo COMO tenta (arma, posição, truque). Não diga se acerta.
- Lute conforme o caráter: covardes fogem cedo, orgulhosos não se rendem, bandos cercam, líderes dão ordens.
- Varie entre turnos. Nem toda luta é até a morte.
"""


def llm_plans(state: dict, recent: str, llm_cfg: dict, transport, cfg: dict,
              cancel=None) -> dict | None:
    """Plano por inimigo engajado; None se não há luta ou se a chamada falha."""
    rows = active_foes(state)
    if not rows:
        return None
    from app import llm_client, npc_assets
    foes = [{
        "id": key,
        "nome": foe.get("name"),
        "porte": foe.get("toughness"),
        "pv": f"{foe.get('hp')}/{foe.get('hp_max')}",
    } for key, foe in rows]
    from app.sim import world
    npc_rules = world.mode(state).get("npc_instructions") or ""
    system = _SYSTEM + (f"- Neste modo de jogo: {npc_rules}\n" if npc_rules else "")
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(
            {"inimigos": foes, "cena_recente": recent[-1500:]}, ensure_ascii=False)},
    ]
    try:
        reply = llm_client.chat_completion(
            llm_client.role_config(llm_cfg, "sim_intent"), messages, role="sim_intent",
            temperature=0.6, max_tokens=int(cfg.get("max_tokens", 220)) + 80,
            timeout_s=cfg.get("timeout_seconds", 20), transport=transport, cancel=cancel,
        )
        data = npc_assets._extract_json(reply)
    except llm_client.LlmCancelled:
        raise
    except Exception:
        log.warning("combat: plano do modelo falhou; política padrão", exc_info=True)
        return None
    known = {key for key, _foe in rows}
    plans = {}
    for row in (data or {}).get("plans") or []:
        if not isinstance(row, dict) or row.get("id") not in known:
            continue
        action = row.get("action") if row.get("action") in PLANS else "attack"
        tactic = re.sub(r"\s+", " ", str(row.get("tactic") or "")).strip()[:160]
        plans[row["id"]] = {"action": action, "tactic": tactic}
    return plans or None


def foe_label(foe: dict) -> str:
    """Nome com o estado de luta, para o bloco do narrador."""
    name = foe.get("name") or "Inimigo"
    bits = f"{foe.get('hp')}/{foe.get('hp_max')} PV"
    if foe.get("surrendered"):
        return f"{name} (rendido, {bits})"
    if foe.get("fled"):
        return f"{name} (fugiu)"
    return f"{name} {bits}"


# --- ajuste do autor (seção `combat` do mundo) ------------------------------

# Padrões: o que o motor fazia antes de a seção existir. XP vem da tabela de
# porte do pacote, a cura vale o que o dado dá e inimigo não se recupera sozinho.
DEFAULTS = {"xp_by_type": {}, "heal_mult": 1.0, "npc_daily_heal": 0.0}


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def normalize_settings(raw) -> dict:
    """Seção `combat` limpa. Levanta QuestError com o campo que está errado.

        xp_by_type      {porte ou tipo de criatura: XP de uma morte (0 a 100000)}.
                        Porte: weak, normal, tough, boss. O tipo vale mais que o porte.
        heal_mult       multiplicador de toda cura do jogador (0 a 5; padrão 1).
        npc_daily_heal  fração da vida máxima que inimigo fora de luta e companheiro
                        recuperam por dia do mundo (0 a 1; padrão 0).
    """
    from app.sim.quests import QuestError
    from app.sim.state import fold
    if not isinstance(raw, dict):
        raise QuestError("invalid_world", "combat: precisa ser objeto")
    out = {"xp_by_type": {}, "heal_mult": DEFAULTS["heal_mult"], "npc_daily_heal": DEFAULTS["npc_daily_heal"]}
    table = raw.get("xp_by_type", {})
    if not isinstance(table, dict) or len(table) > 60:
        raise QuestError("invalid_world", "combat.xp_by_type: objeto {porte ou tipo: XP}")
    for key, value in table.items():
        amount = _number(value)
        name = fold(" ".join(str(key).split()))[:60]
        if not name or amount is None or not 0 <= amount <= 100000:
            raise QuestError("invalid_world", f"combat.xp_by_type.{key}: XP entre 0 e 100000")
        out["xp_by_type"][name] = int(amount)
    for key, top in (("heal_mult", 5.0), ("npc_daily_heal", 1.0)):
        if key not in raw:
            continue
        value = _number(raw[key])
        if value is None or not 0 <= value <= top:
            raise QuestError("invalid_world", f"combat.{key}: número entre 0 e {top:g}")
        out[key] = value
    return out


def settings(sim: dict | None) -> dict:
    from app.sim import world
    from app.sim.quests import QuestError
    raw = world.section(sim, "combat")
    if not isinstance(raw, dict):
        return {"xp_by_type": {}, "heal_mult": DEFAULTS["heal_mult"], "npc_daily_heal": DEFAULTS["npc_daily_heal"]}
    try:
        return normalize_settings(raw)
    except QuestError:
        return {"xp_by_type": {}, "heal_mult": DEFAULTS["heal_mult"], "npc_daily_heal": DEFAULTS["npc_daily_heal"]}


def foe_xp(sim: dict | None, band: str, default: int, type_name: str = "", level: int = 1) -> int:
    """XP de matar o inimigo. Sem `type_name`: o do porte (mundo ou pacote). Com ele:
    o do tipo de criatura, já com o nível; sem entrada para o tipo, fica `default`."""
    from app.sim.state import fold
    table = settings(sim)["xp_by_type"]
    if type_name:
        own = table.get(fold(type_name))
        if own is None:
            return int(default)
        return round(own * (1 + 0.2 * (max(1, int(level or 1)) - 1)))
    return int(table.get(fold(band or ""), default))


def healing(sim: dict | None, amount: int) -> int:
    """Cura depois do `heal_mult` do mundo. Cura que existia não vira zero por arredondamento."""
    amount = int(amount or 0)
    mult = settings(sim)["heal_mult"]
    if amount <= 0 or mult == 1.0:
        return max(0, amount)
    return max(1, round(amount * mult)) if mult > 0 else 0


def daily_heal(sim: dict) -> None:
    """Uma vez por dia do mundo: inimigo vivo fora de luta e companheiro recuperam
    `npc_daily_heal` da vida máxima. Sem relógio do mundo ou com 0, não faz nada."""
    life = sim.get("life") if isinstance(sim.get("life"), dict) else None
    day = life.get("day") if life else None
    rate = settings(sim)["npc_daily_heal"]
    if rate <= 0 or not isinstance(day, int) or isinstance(day, bool):
        return
    last = sim.get("npc_heal_day")
    sim["npc_heal_day"] = day
    if not isinstance(last, int) or isinstance(last, bool) or day <= last:
        return
    share = rate * (day - last)
    foes = sim.get("foes") if isinstance(sim.get("foes"), dict) else {}
    party = sim.get("party") if isinstance(sim.get("party"), dict) else {}
    rows = [foe for foe in foes.values() if isinstance(foe, dict) and not foe.get("dead")
            and not is_active(sim, foe)]
    rows += [row for row in party.values() if isinstance(row, dict)]
    for row in rows:
        top, hp = row.get("hp_max"), row.get("hp")
        if not isinstance(top, int) or not isinstance(hp, int) or hp >= top:
            continue
        row["hp"] = min(top, hp + max(1, round(top * share)))
        if row["hp"] > 0 and "down" in row:
            row["down"] = False
