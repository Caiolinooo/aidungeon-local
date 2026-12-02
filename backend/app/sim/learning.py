"""Poderes aprendidos pela IA.

Um grande sucesso ou sucesso crítico marca `actor["power_pending"]` (no máximo
um a cada `interval` turnos). No turno seguinte, antes do lock, uma chamada ao
modelo transforma a façanha num poder; a resolução grava o poder no actor
(`learned_power_defs`). Mundo: `power_learning` {enabled, interval, max}.
"""

from __future__ import annotations

import json
import logging

from app.sim import world
from app.sim.state import fold

log = logging.getLogger("aidungeon.sim.learning")

TRIGGER_TIERS = ("great_success", "critical_success")
_SYSTEM = """O personagem acabou de fazer uma façanha notável. Crie UM poder que ele aprendeu com ela.
Responda JSON estrito, sem markdown:
{"name":"nome curto (2 a 4 palavras)","description":"uma frase do que o poder faz na história","bonus":1,"cooldown":5,"kinds":["skill"],"damage":"","heal":""}
Regras:
- kinds: lista com "attack", "skill", "save" ou "any".
- bonus de 1 a 3. cooldown de 3 a 10 turnos.
- damage (só se kinds tem attack) e heal são expressões de dados como "1d6", ou "".
- Não repita um poder que o personagem já tem.
- O poder nasce da façanha descrita, no tom do mundo.
"""


def settings(sim: dict | None) -> dict:
    raw = world.section(sim, "power_learning")
    raw = raw if isinstance(raw, dict) else {}

    def _int(key, default, low, high):
        value = raw.get(key)
        if isinstance(value, bool) or not isinstance(value, int):
            return default
        return max(low, min(high, value))

    return {
        "enabled": raw.get("enabled") is not False,
        "interval": _int("interval", 10, 1, 200),
        "max": _int("max", 6, 0, 30),
    }


def defs(actor: dict) -> list[dict]:
    rows = actor.get("learned_power_defs")
    return [row for row in rows if isinstance(row, dict) and row.get("name")] if isinstance(rows, list) else []


def mark(sim: dict, actor: dict, actor_key: str, outcome: dict | None, action_text: str, skill: str) -> bool:
    """Depois de resolver: esta façanha pode ensinar um poder?"""
    if not outcome or outcome.get("tier") not in TRIGGER_TIERS:
        return False
    cfg = settings(sim)
    if not cfg["enabled"] or len(defs(actor)) >= cfg["max"]:
        return False
    turn = int(sim.get("turn") or 0)
    last = actor.get("learned_turn")
    if isinstance(last, int) and turn - last < cfg["interval"]:
        return False
    actor["power_pending"] = {
        "actor": actor_key, "turn": turn, "tier": outcome["tier"],
        "action": " ".join((action_text or "").split())[:300], "skill": (skill or "")[:60],
    }
    return True


def generate(pending: dict, actor_view: dict, llm_cfg: dict, transport, cfg: dict, cancel=None) -> dict | None:
    """Fase sem lock. None quando o modelo falha ou devolve algo inválido."""
    from app import llm_client, npc_assets
    from app.sim import traits
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": json.dumps({
            "facanha": pending.get("action"),
            "pericia": pending.get("skill"),
            "desfecho": pending.get("tier"),
            "personagem": actor_view,
        }, ensure_ascii=False)},
    ]
    try:
        reply = llm_client.chat_completion(
            llm_client.role_config(llm_cfg, "sim_intent"), messages, role="sim_intent", temperature=0.6,
            max_tokens=220, timeout_s=cfg.get("timeout_seconds", 20), transport=transport, cancel=cancel,
        )
        raw = npc_assets._extract_json(reply)
        return clamp(traits.normalize_power(raw))
    except llm_client.LlmCancelled:
        raise
    except Exception:
        log.warning("sim learning: poder não gerado", exc_info=True)
        return None


def _small_dice(expr) -> str:
    """Até 2 dados de até d8, modificador até ±2. Fora disso, nada."""
    from app.sim import dice
    try:
        count, faces, modifier = dice.parse(expr or "")
    except ValueError:
        return ""
    if faces == "F" or count > 2 or int(faces) > 8 or abs(modifier) > 2:
        return ""
    return expr.strip()


def clamp(power: dict) -> dict:
    power = dict(power)
    for key in ("damage", "heal"):
        if key in power and not _small_dice(power[key]):
            power.pop(key)
    power["bonus"] = max(1, min(3, int(power.get("bonus") or 1)))
    power["cooldown"] = max(3, min(10, int(power.get("cooldown") or 5)))
    power["min_level"] = 1
    power.pop("cost", None)
    if "attack" not in power.get("kinds", []) and "any" not in power.get("kinds", []):
        power.pop("damage", None)
    power["learned"] = True
    return power


def apply(sim: dict, actor: dict, actor_key: str, power: dict | None, pack: dict | None = None) -> str:
    """Grava o poder e limpa a marca. Devolve a nota ao jogador."""
    pending = actor.pop("power_pending", None)
    if not isinstance(pending, dict) or not power:
        return ""
    from app.sim import story, traits
    have = {fold(p["name"]) for p in traits.powers(sim, actor, pack)} | {fold(p["name"]) for p in defs(actor)}
    if fold(power["name"]) in have:
        return ""
    actor["learned_power_defs"] = [*defs(actor), power]
    actor["learned_turn"] = int(sim.get("turn") or 0)
    story.queue(sim, f"[Poder aprendido] {actor.get('name') or 'O personagem'} aprendeu {power['name']}: "
                     f"{power.get('description') or 'uma nova técnica'}. Mencione isso de passagem.")
    return f"Poder aprendido: {power['name']}."


def forget(actor: dict, name: str) -> bool:
    rows = defs(actor)
    kept = [row for row in rows if fold(row["name"]) != fold(name or "")]
    if len(kept) == len(rows):
        return False
    actor["learned_power_defs"] = kept
    return True
