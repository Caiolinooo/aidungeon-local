"""Estados perto da morte do personagem do jogador.

    Quase morto   PV acima de zero e em 15% do máximo ou menos: só um aviso.
    Morrendo      PV em zero: uma contagem de turnos antes da morte. Cura (poção,
                  poder, descanso) ou um aliado de pé estabiliza e para a contagem.
    Estabilizado  volta a 35% do PV máximo, de pé.
    Caído         PV em zero sem contagem (o mundo desligou a contagem, ou a
                  contagem acabou num mundo sem morte permanente).

A contagem mora em `actor["dying"] = {"turns": n, "by": "fogo Dragão"}`. Quando
ela acaba, a morte segue o caminho de sempre (`ending.resolve_player_death`:
natureza do personagem, depois o mundo). Quem não pode morrer (imortal) não
entra em contagem: a natureza decide na hora da queda, como antes.

O mundo ajusta em `death.dying_turns` (0 a 10; 0 desliga e a queda mata na hora).
"""

from __future__ import annotations

import math

from app.sim import world

NEAR_DEATH_PCT = 0.15
STABLE_PCT = 0.35
DYING_TURNS = 3
LABELS = {"near_death": "Quase morto", "dying": "Morrendo", "down": "Caído", "dead": "Morto"}


def dying_turns(sim: dict | None) -> int:
    raw = world.section(sim, "death")
    value = raw.get("dying_turns") if isinstance(raw, dict) else None
    if isinstance(value, int) and not isinstance(value, bool):
        return max(0, min(10, value))
    return DYING_TURNS


def _hp(actor: dict) -> tuple[int, int] | None:
    hp, top = actor.get("hp"), actor.get("hp_max")
    if isinstance(hp, bool) or isinstance(top, bool):
        return None
    if not isinstance(hp, (int, float)) or not isinstance(top, (int, float)) or top <= 0:
        return None
    return int(hp), int(top)


def turns_left(actor: dict | None) -> int:
    row = (actor or {}).get("dying")
    if not isinstance(row, dict):
        return 0
    turns = row.get("turns")
    return max(0, int(turns)) if isinstance(turns, int) and not isinstance(turns, bool) else 0


def is_dying(actor: dict | None) -> bool:
    return turns_left(actor) > 0


def state_of(actor: dict | None) -> str:
    """"" (bem), "near_death", "dying", "down" ou "dead"."""
    if not isinstance(actor, dict):
        return ""
    if actor.get("dead"):
        return "dead"
    if is_dying(actor):
        return "dying"
    if actor.get("down"):
        return "down"
    pair = _hp(actor)
    if pair and 0 < pair[0] <= pair[1] * NEAR_DEATH_PCT:
        return "near_death"
    return ""


def label_of(actor: dict | None) -> str:
    return LABELS.get(state_of(actor), "")


def public(actor: dict | None) -> dict:
    """Para a barra da cena e o Diário: estado, rótulo e turnos que restam."""
    return {"state": state_of(actor), "state_label": label_of(actor), "dying_turns": turns_left(actor)}


def stable_hp(actor: dict) -> int:
    pair = _hp(actor)
    return max(1, math.ceil(pair[1] * STABLE_PCT)) if pair else 1


def stabilize(actor: dict, out=None, by: str = "") -> bool:
    """De pé com pelo menos 35% do PV máximo. True se havia o que estabilizar."""
    if not isinstance(actor, dict) or actor.get("dead"):
        return False
    if not (actor.get("down") or is_dying(actor)):
        return False
    actor.pop("dying", None)
    actor["down"] = False
    pair = _hp(actor)
    if pair is None:
        return True
    before = pair[0]
    actor["hp"] = min(pair[1], max(before, stable_hp(actor)))
    if out is not None:
        who = actor.get("name") or "Jogador"
        if actor["hp"] != before:
            out.changes.append({"who": who, "what": "PV", "from": before, "to": actor["hp"]})
        head = f"{by} estabiliza {who}" if by else f"{who} está estabilizado"
        out.steps.append({"label": "stabilized", "text": f"{head}. PV {before}→{actor['hp']}."})
    return True


def healed(actor: dict, out=None) -> bool:
    """Depois de qualquer cura: quem estava caído ou morrendo e tem PV de novo está estabilizado."""
    pair = _hp(actor) if isinstance(actor, dict) else None
    if pair is None or pair[0] <= 0:
        return False
    return stabilize(actor, out)


def sync(actor: dict) -> None:
    """PV mexido à mão (Diário): com PV, ninguém fica caído nem morrendo."""
    pair = _hp(actor) if isinstance(actor, dict) else None
    if pair and pair[0] > 0 and not actor.get("dead"):
        actor.pop("dying", None)
        actor["down"] = False


def _immortal(actor: dict, cause: str) -> bool:
    from app.sim import nature
    try:
        return nature.resolve_death(actor.get("nature") or {}, cause)["result"] == "survives"
    except Exception:  # natureza estranha na ficha: vale a regra comum
        return False


def _helper(sim: dict) -> str:
    """Nome de um companheiro de pé que pode socorrer, ou ""."""
    from app.sim import party
    for row in party.members(sim).values():
        if isinstance(row, dict) and not row.get("down") and (row.get("hp") is None or int(row.get("hp") or 0) > 0):
            return str(row.get("name") or "Companheiro")
    return ""


def after_turn(sim: dict, actor: dict, out, *, was_down: bool, was_dying: bool) -> None:
    """Fim da resolução de um turno aceito.

    Caiu agora: começa a contagem (ou marca `out.death_due`, se o mundo a desligou
    ou o personagem não pode morrer). Já estava morrendo: um companheiro de pé
    estabiliza; sem ninguém, a contagem anda e em zero a morte é devida.
    """
    if not isinstance(actor, dict) or actor.get("dead"):
        return
    pair = _hp(actor)
    if pair is None:
        return
    if actor.get("down") and not was_down and pair[0] <= 0:
        by = str(getattr(out, "player_hit_by", "") or "")
        turns = dying_turns(sim)
        if turns <= 0 or _immortal(actor, f"queda: {by}" if by else "queda"):
            out.death_due = True
            return
        actor["dying"] = {"turns": turns, "by": by}
        out.steps.append({"label": "dying", "text": (
            f"Morrendo: {turns} turno(s) para ser curado ou estabilizado por um aliado.")})
        return
    if not (was_dying and is_dying(actor)):
        return
    helper = _helper(sim)
    if helper:
        stabilize(actor, out, by=helper)
        return
    row = actor["dying"]
    row["turns"] = turns_left(actor) - 1
    if row["turns"] > 0:
        out.steps.append({"label": "dying", "text": f"Morrendo: restam {row['turns']} turno(s)."})
        return
    if not getattr(out, "player_hit_by", ""):
        out.player_hit_by = str(row.get("by") or "")
    actor.pop("dying", None)
    out.death_due = True
    out.steps.append({"label": "dying", "text": "Ninguém socorreu a tempo."})


def death_due(actor: dict, was_down: bool, resolution) -> bool:
    """A morte precisa ser decidida agora? Contagem que acabou, ou queda sem contagem."""
    if getattr(resolution, "death_due", False):
        return True
    return bool(actor.get("down")) and not was_down and not is_dying(actor)


def rescue(sim: dict, helper: dict, target_name: str, out) -> None:
    """Um jogador socorre outro que está morrendo (ação direta "stabilize")."""
    from app.sim.state import fold
    want = fold(" ".join(str(target_name or "").split()))
    rows = [row for row in (sim.get("actors") or {}).values()
            if isinstance(row, dict) and row is not helper and (is_dying(row) or row.get("down"))
            and not row.get("dead")]
    hit = next((row for row in rows if fold(str(row.get("name") or "")) == want), None)
    if hit is None and not want and len(rows) == 1:
        hit = rows[0]
    if hit is None:
        out.refusal = "Ninguém com esse nome precisa de socorro."
        return
    if helper.get("down") or is_dying(helper):
        out.refusal = "Seu personagem está caído e não pode socorrer ninguém."
        return
    stabilize(hit, out, by=str(helper.get("name") or "Um aliado"))


def allies(sim: dict, own_key: str) -> list[dict]:
    """Outros personagens de jogador caídos ou morrendo, para o botão de socorro."""
    out = []
    for key, row in (sim.get("actors") or {}).items():
        if key == own_key or not isinstance(row, dict):
            continue
        current = state_of(row)
        if current in ("dying", "down"):
            out.append({"name": str(row.get("name") or ""), **public(row)})
    return out


def narrator_condition(actor: dict) -> str:
    """Frase para o estado do personagem no prompt do narrador, ou ""."""
    current = state_of(actor)
    if current == "dying":
        return f" Condição: morrendo ({turns_left(actor)} turno(s) para ser estabilizado)."
    if current == "down":
        return " Condição: caído."
    if current == "near_death":
        return " Condição: quase morto, mal se aguenta em pé."
    return ""


def changes(old: dict, new: dict) -> list[tuple[str, str, str, str]]:
    """(kind, tom, rótulo, detalhe) do que mudou no estado entre duas fotos do actor."""
    before, after = state_of(old), state_of(new)
    if before == after or after == "dead":
        return []
    pair = _hp(new)
    vida = f"{pair[0]}/{pair[1]}" if pair else ""
    if after == "dying":
        return [("down", "bad", LABELS["dying"], f"{turns_left(new)} turno(s) para ser socorrido")]
    if after == "down":
        return [("down", "bad", LABELS["down"], "")]
    if after == "near_death":
        if before in ("dying", "down"):
            return [("stabilized", "good", "Estabilizado", vida)]
        return [("near_death", "bad", LABELS["near_death"], vida)]
    if before in ("dying", "down"):
        return [("stabilized", "good", "Estabilizado", vida)]
    return []
