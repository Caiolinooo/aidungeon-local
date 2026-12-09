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
