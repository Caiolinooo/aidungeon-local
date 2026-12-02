"""Companheiros: NPCs que andam com o jogador e lutam ao lado dele.

`sim["party"]` = {chave: {name, card_id, hp, hp_max, ac, atk, dmg, down}}.
A chave é o id do card, ou `n:<nome>` quando um gatilho cita só o nome.
Os números vêm do porte no pack (`toughness`); sem pack, o companheiro é só
narrativo (sem vida) e não entra nas rolagens.
"""

from __future__ import annotations

from app.sim.state import fold

MAX_MEMBERS = 4
BANDS = ("weak", "normal", "tough")


def _qerr(code: str, message: str):
    from app.sim.quests import QuestError
    return QuestError(code, message)


def members(sim: dict) -> dict:
    rows = sim.get("party")
    if not isinstance(rows, dict):
        rows = {}
        sim["party"] = rows
    return rows


def key_for(card_id: str = "", name: str = "") -> str:
    if card_id:
        return str(card_id)[:80]
    return "n:" + fold(" ".join((name or "").split()))[:60]


def find(sim: dict, ident: str) -> tuple[str, dict] | None:
    rows = members(sim)
    if ident in rows:
        return ident, rows[ident]
    want = fold(ident or "")
    for key, row in rows.items():
        if isinstance(row, dict) and fold(row.get("name") or "") == want:
            return key, row
    return None


def join(sim: dict, pack: dict | None, *, card_id: str = "", name: str = "", band: str = "normal") -> str:
    name = " ".join((name or "").split())[:80]
    if not name:
        raise _qerr("invalid_party", "companheiro sem nome")
    key = key_for(card_id, name)
    rows = members(sim)
    if key in rows or find(sim, name):
        return ""
    if len(rows) >= MAX_MEMBERS:
        raise _qerr("party_full", f"o grupo já tem {MAX_MEMBERS} companheiros")
    band = band if band in BANDS else "normal"
    member: dict = {"name": name, "card_id": card_id or None, "band": band, "down": False}
    stats_row = ((pack or {}).get("toughness") or {}).get(band) or {}
    if pack and stats_row:
        member.update({
            "hp": int(stats_row.get("hp") or 10),
            "hp_max": int(stats_row.get("hp") or 10),
            "ac": stats_row.get("ac"),
            "atk": int(stats_row.get("atk") or 0),
            "dmg": stats_row.get("dmg") or "1d4",
        })
    rows[key] = member
    return f"{name} entrou no grupo."


def leave(sim: dict, ident: str) -> str:
    hit = find(sim, ident)
    if hit is None:
        raise _qerr("party_not_found", f"{ident} não está no grupo")
    key, row = hit
    del members(sim)[key]
    return f"{row.get('name')} deixou o grupo."


def card_ids(sim: dict) -> set[str]:
    return {str(row.get("card_id")) for row in members(sim).values() if isinstance(row, dict) and row.get("card_id")}


def _standing(sim: dict) -> list[dict]:
    return [
        row for row in members(sim).values()
        if isinstance(row, dict) and row.get("hp") is not None and not row.get("down")
    ]


def act(out, sim: dict, actor: dict, pack: dict, rng) -> None:
    """Cada companheiro de pé ataca um inimigo engajado, antes dos inimigos."""
    from app.sim import combat, dice, rules
    for member in _standing(sim):
        targets = [foe for _key, foe in combat.active_foes(sim)]
        if not targets:
            return
        foe = targets[int(rng.random() * len(targets)) % len(targets)]
        name = member.get("name") or "Companheiro"
        if pack.get("resolution") == "d100":
            rolled = dice.roll_d100(rng)
            hit = rolled <= max(5, 25 + 5 * int(member.get("atk") or 0))
            text = f"{name} ataca {foe.get('name')}: d100 {rolled} — {'ACERTO' if hit else 'ERRO'}"
        else:
            die, _rolls = dice.roll_d20(rng, "")
            total = die + int(member.get("atk") or 0)
            ac = int(foe.get("ac") if foe.get("ac") is not None else 10)
            hit = die != 1 and (die == 20 or total >= ac)
            text = f"{name} ataca {foe.get('name')}: d20 {die} +{int(member.get('atk') or 0)} = {total} vs CA {ac} — {'ACERTO' if hit else 'ERRO'}"
        out.steps.append({"label": "ally", "text": text})
        if not hit:
            continue
        damage = max(1, dice.roll(str(member.get("dmg") or "1d4"), rng).total)
        before = int(foe.get("hp") or 0)
        foe["hp"] = max(0, before - damage)
        out.changes.append({"who": foe.get("name") or "Inimigo", "what": "PV", "from": before, "to": foe["hp"]})
        out.steps.append({"label": "ally-damage", "text": f"Dano {damage}. {foe.get('name')} PV {before}→{foe['hp']}."})
        if foe["hp"] <= 0:
            foe["dead"] = True
            rules._on_kill(out, actor, pack, foe, rng, sim)


def pick_target(sim: dict, actor: dict, rng) -> dict | None:
    """O inimigo escolhe entre o jogador e os companheiros de pé. None = jogador."""
    standing = _standing(sim)
    if not standing:
        return None
    choice = int(rng.random() * (len(standing) + 1))
    return None if choice >= len(standing) else standing[choice]


def foe_hits(out, member: dict, foe: dict, pack: dict, rng) -> None:
    from app.sim import dice
    name = member.get("name") or "Companheiro"
    foe_name = foe.get("name") or "Inimigo"
    if pack.get("resolution") == "d100":
        rolled = dice.roll_d100(rng)
        hit = rolled <= int(foe.get("atk") or 0)
        out.steps.append({"label": "counter", "text": f"Ataque de {foe_name} em {name}: d100 {rolled} — {'ACERTO' if hit else 'ERRO'}"})
    else:
        die, _rolls = dice.roll_d20(rng, "")
        total = die + int(foe.get("atk") or 0)
        ac = int(member.get("ac") if member.get("ac") is not None else 10)
        hit = die != 1 and (die == 20 or total >= ac)
        out.steps.append({"label": "counter", "text": f"Ataque de {foe_name} em {name}: d20 {die} +{int(foe.get('atk') or 0)} = {total} vs CA {ac} — {'ACERTO' if hit else 'ERRO'}"})
    if not hit:
        return
    damage = max(1, round(dice.roll(str(foe.get("dmg") or "1d4"), rng).total * float(foe.get("dmg_mult") or 1.0)))
    before = int(member.get("hp") or 0)
    member["hp"] = max(0, before - damage)
    out.changes.append({"who": name, "what": "PV", "from": before, "to": member["hp"]})
    out.steps.append({"label": "counter-damage", "text": f"Dano {damage}. {name} PV {before}→{member['hp']}."})
    if member["hp"] == 0:
        member["down"] = True
        out.steps.append({"label": "down", "text": f"{name} caiu."})


def rest(sim: dict, minutes: int) -> None:
    for row in members(sim).values():
        if not isinstance(row, dict) or row.get("hp") is None:
            continue
        if minutes >= 360:
            row["hp"], row["down"] = int(row.get("hp_max") or 1), False
        elif minutes >= 60:
            row["hp"] = min(int(row.get("hp_max") or 1), int(row.get("hp") or 0) + max(1, int(row.get("hp_max") or 1) // 4))
            row["down"] = row["hp"] <= 0


def narrator_line(sim: dict) -> str:
    rows = [row for row in members(sim).values() if isinstance(row, dict)]
    if not rows:
        return ""
    bits = []
    for row in rows:
        text = row.get("name") or "?"
        if row.get("hp") is not None:
            text += f" (PV {row['hp']}/{row.get('hp_max')}" + (", caído" if row.get("down") else "") + ")"
        bits.append(text)
    return "Grupo do jogador: " + ", ".join(bits) + ". Companheiros agem e falam por conta própria."


def public(sim: dict) -> list[dict]:
    return [{"key": key, **row} for key, row in members(sim).items() if isinstance(row, dict)]
