"""Efeitos públicos de um turno: o que mudou no mundo persistente.

Compara o estado antes e depois do turno e devolve uma lista curta, já em
pt-BR, para a tela mostrar sob a ação (estilo "o mundo mudou"). Nunca lê
gatilhos, flags, missões ocultas/planejadas, segredos não revelados nem
eventos parados: o mesmo recorte de `quests.public_quests(owner=False)` e
`story.public`.
"""

from __future__ import annotations

import math

from app.sim import outcomes

KINDS = (
    "ended", "down", "level", "hp", "xp", "gold", "resource",
    "item_gained", "item_lost", "skill_level",
    "quest_started", "quest_progress", "quest_done", "quest_failed",
    "faction", "foe_engaged", "foe_defeated", "foe_fled", "foe_surrendered",
    "party_join", "party_leave", "location", "event_started", "arc_revealed",
    "need", "revive", "immortal", "death",
    # Estados perto da morte (vitality.py): o "down" leva o rótulo Morrendo ou Caído.
    "near_death", "stabilized",
)
_LIMIT = 24
_PLAYER_STATUSES = ("available", "accepted", "completed", "failed")
_END_TONE = {"win": "good", "lose": "bad", "end": "neutral"}
_END_NAMES = {"win": "Vitória", "lose": "Derrota", "end": "Fim"}


def _clip(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _effect(kind: str, tone: str, label, *, delta: int | None = None,
            detail=None, ref: tuple[str, str] | None = None) -> dict | None:
    text = _clip(label, 60)
    if not text:
        return None
    row: dict = {"kind": kind, "tone": tone, "label": text}
    if delta is not None:
        row["delta"] = int(delta)
    if detail:
        row["detail"] = _clip(detail, 80)
    if ref and ref[1]:
        row["ref"] = {"type": ref[0], "id": _clip(ref[1], 80)}
    return row


def _signed(value: int) -> str:
    return f"+{value}" if value > 0 else str(value)


def currency(sim: dict) -> str:
    pack_id = sim.get("pack") or ""
    if pack_id:
        try:
            from app.sim import packs
            pack = packs.load_pack(pack_id) or {}
            if pack.get("currency"):
                return _clip(pack["currency"], 20)
        except Exception:  # pack sumiu do disco: o rótulo padrão basta
            pass
    return "Ouro"


def _inventory(actor: dict) -> dict[str, tuple[str, int]]:
    out: dict[str, tuple[str, int]] = {}
    for row in actor.get("inventory") or []:
        if not isinstance(row, dict):
            continue
        name = _clip(row.get("name"), 60)
        if not name:
            continue
        key = name.casefold()
        qty = max(1, _int(row.get("qty") or row.get("quantity"), 1))
        prev = out.get(key)
        out[key] = (name, (prev[1] if prev else 0) + qty)
    return out


def _actor_effects(old: dict, new: dict, currency: str) -> list:
    rows: list = []
    if not old:
        # Personagem criado neste turno: a ficha inicial não é efeito do turno.
        return rows
    from app.sim import vitality
    for kind, tone, label, detail in vitality.changes(old, new):
        rows.append(_effect(kind, tone, label, detail=detail))
    # Nível herdado da ficha antiga (progress.seed_from_sheet) também não foi ganho agora.
    seeded_now = bool(new.get("sheet_seeded")) and not old.get("sheet_seeded")
    level_old, level_new = _int(old.get("level"), 1), _int(new.get("level"), 1)
    if level_new > level_old and not seeded_now:
        rows.append(_effect("level", "good", f"Nível {level_new}", delta=level_new - level_old,
                            detail=new.get("title") or ""))
    hp_old, hp_new = old.get("hp"), new.get("hp")
    if hp_old is not None and hp_new is not None and _int(hp_new) != _int(hp_old) and not seeded_now:
        delta = _int(hp_new) - _int(hp_old)
        detail = f"{_int(hp_new)}/{_int(new.get('hp_max'))}" if new.get("hp_max") is not None else ""
        rows.append(_effect("hp", "good" if delta > 0 else "bad", f"{_signed(delta)} PV",
                            delta=delta, detail=detail))
    xp_delta = _int(new.get("xp")) - _int(old.get("xp"))
    if xp_delta > 0 and not seeded_now:
        rows.append(_effect("xp", "good", f"+{xp_delta} XP", delta=xp_delta))
    res_old, res_new = _dict(old.get("resources")), _dict(new.get("resources"))
    for name in sorted(set(res_old) | set(res_new)):
        before_value, after_value = res_old.get(name), res_new.get(name)
        if not isinstance(after_value, (int, float)) or isinstance(after_value, bool):
            continue
        if not isinstance(before_value, (int, float)) or isinstance(before_value, bool):
            continue  # recurso criado agora (ensure_resources): valor inicial, não ganho
        if not (math.isfinite(before_value) and math.isfinite(after_value)):
            continue
        delta = _int(after_value) - _int(before_value)
        if delta == 0:
            continue
        if name == "gold":
            rows.append(_effect("gold", "good" if delta > 0 else "bad",
                                f"{_signed(delta)} {currency}", delta=delta))
        else:
            rows.append(_effect("resource", "neutral", f"{_signed(delta)} {_clip(name, 30)}",
                                delta=delta))
    inv_old, inv_new = _inventory(old), _inventory(new)
    for key, (name, qty) in inv_new.items():
        gained = qty - inv_old.get(key, ("", 0))[1]
        if gained > 0:
            rows.append(_effect("item_gained", "good", name, delta=gained))
    for key, (name, qty) in inv_old.items():
        lost = qty - inv_new.get(key, ("", 0))[1]
        if lost > 0:
            rows.append(_effect("item_lost", "bad", name, delta=-lost))
    skills_old, skills_new = _dict(old.get("skill_levels")), _dict(new.get("skill_levels"))
    for key, row in skills_new.items():
        if not isinstance(row, dict):
            continue
        level = _int(row.get("level"))
        if level > _int(_dict(skills_old.get(key)).get("level")):
            rows.append(_effect("skill_level", "good", row.get("name") or key,
                                detail=f"nível {level}"))
    return rows


def _quests(before: dict, after: dict) -> list:
    old = {
        row.get("id"): row for row in before.get("quests") or []
        if isinstance(row, dict) and row.get("id")
    }
    rows: list = []
    for quest in after.get("quests") or []:
        if not isinstance(quest, dict) or not quest.get("id"):
            continue
        status = quest.get("status")
        if status not in _PLAYER_STATUSES or quest.get("personal"):
            # Objetivo pessoal é só de quem o criou: não vira efeito público do turno.
            continue
        ref = ("quest", str(quest["id"]))
        title = quest.get("title") or quest.get("name") or "Missão"
        prev = old.get(quest["id"]) or {}
        prev_status = prev.get("status")
        if prev_status not in _PLAYER_STATUSES:
            # Ficou visível agora (nova, ou saiu de oculta/planejada).
            kind = {"completed": "quest_done", "failed": "quest_failed"}.get(status, "quest_started")
            tone = {"quest_done": "good", "quest_failed": "bad"}.get(kind, "info")
            rows.append(_effect(kind, tone, title, ref=ref))
            continue
        if status != prev_status:
            if status == "completed":
                rows.append(_effect("quest_done", "good", title, ref=ref))
            elif status == "failed":
                rows.append(_effect("quest_failed", "bad", title, ref=ref))
            elif status == "accepted":
                rows.append(_effect("quest_started", "info", title, ref=ref))
            continue
        progress, prev_progress = _dict(quest.get("progress")), _dict(prev.get("progress"))
        value, target = _int(progress.get("value")), _int(progress.get("target"))
        if value > _int(prev_progress.get("value")) and target > 0:
            rows.append(_effect("quest_progress", "info", title, detail=f"{value}/{target}", ref=ref))
    return rows


def _factions(before: dict, after: dict, config: dict) -> list:
    from app.sim import society
    stages = society.faction_stages(config)
    old = _dict(before.get("factions"))
    rows: list = []
    for key, faction in _dict(after.get("factions")).items():
        if not isinstance(faction, dict):
            continue
        rep = _int(faction.get("rep"))
        prev = old.get(key)
        prev_rep = _int(prev.get("rep")) if isinstance(prev, dict) else None
        if prev_rep is None or rep == prev_rep:
            continue
        delta = rep - prev_rep
        was, now = society.stage_name(stages, prev_rep), society.stage_name(stages, rep)
        rows.append(_effect("faction", "good" if delta > 0 else "bad",
                            faction.get("name") or key, delta=delta,
                            detail=f"{was} → {now}" if was != now else now,
                            ref=("faction", str(key))))
    return rows


def _engaged(sim: dict, foe: dict) -> bool:
    from app.sim import combat
    return combat.is_active(sim, foe)


def _foes(before: dict, after: dict) -> list:
    old = _dict(before.get("foes"))
    rows: list = []
    for key, foe in _dict(after.get("foes")).items():
        if not isinstance(foe, dict):
            continue
        name = foe.get("name") or "Inimigo"
        prev = old.get(key) if isinstance(old.get(key), dict) else {}
        if foe.get("dead") and not prev.get("dead"):
            rows.append(_effect("foe_defeated", "good", name))
        elif foe.get("surrendered") and not prev.get("surrendered"):
            rows.append(_effect("foe_surrendered", "good", name))
        elif foe.get("fled") and not prev.get("fled"):
            rows.append(_effect("foe_fled", "neutral", name))
        elif _engaged(after, foe) and not (prev and _engaged(before, prev)):
            rows.append(_effect("foe_engaged", "bad", name))
    return rows


def _party(before: dict, after: dict) -> list:
    old, new = _dict(before.get("party")), _dict(after.get("party"))
    rows: list = []
    for key, row in new.items():
        if key not in old and isinstance(row, dict):
            rows.append(_effect("party_join", "good", row.get("name") or key))
    for key, row in old.items():
        if key not in new and isinstance(row, dict):
            rows.append(_effect("party_leave", "bad", row.get("name") or key))
    return rows


def _location(before: dict, after: dict) -> list:
    here, prev = _dict(after.get("here")), _dict(before.get("here"))
    card_id = here.get("card_id")
    if not card_id or card_id == prev.get("card_id"):
        return []
    visited = before.get("visited") if isinstance(before.get("visited"), list) else []
    detail = "novo local" if card_id not in visited else (here.get("region") or "")
    return [_effect("location", "info", here.get("title") or "Novo lugar", detail=detail,
                    ref=("location", str(card_id)))]


def _story(before: dict, after: dict) -> list:
    rows: list = []
    old_events = _dict(before.get("events"))
    for key, event in _dict(after.get("events")).items():
        if not isinstance(event, dict) or event.get("status") != "active":
            continue
        if _dict(old_events.get(key)).get("status") != "active":
            rows.append(_effect("event_started", "info", event.get("title") or "Evento"))
    old_arcs = _dict(before.get("arcs"))
    for key, arc in _dict(after.get("arcs")).items():
        if not isinstance(arc, dict):
            continue
        secrets = arc.get("secrets") if isinstance(arc.get("secrets"), list) else []
        seen = set(_dict(old_arcs.get(key)).get("revealed") or [])
        for index in arc.get("revealed") or []:
            if index in seen or not isinstance(index, int) or not 0 <= index < len(secrets):
                continue
            rows.append(_effect("arc_revealed", "info", "Segredo revelado",
                                detail=secrets[index] if isinstance(secrets[index], str) else ""))
    return rows


def _ending(before: dict, after: dict) -> list:
    now = _dict(after.get("ended"))
    if now.get("result") not in _END_NAMES or _dict(before.get("ended")).get("result"):
        return []
    return [_effect("ended", _END_TONE[now["result"]],
                    now.get("name") or _END_NAMES[now["result"]])]


_STAGE_RANK = {"ok": 0, "leve": 1, "forte": 2, "critico": 3}


def body(old: dict, new: dict, config: dict | None = None) -> list:
    """Corpo do jogador: necessidade que piorou para forte ou crítico, condição nova, morte."""
    from app.sim import survival
    old, new = _dict(old), _dict(new)
    rows: list = []
    if new.get("dead") and not old.get("dead"):
        rows.append(_effect("death", "bad", "Morreu"))
    needs_new = _dict(new.get("needs"))
    if not needs_new:
        return rows
    nature = _dict(new.get("nature"))
    settings = survival.settings(config) if isinstance(config, dict) else {}
    was = {row["need"]: row["stage"] for row in survival.stage_labels(_dict(old.get("needs")), nature)}
    for row in survival.stage_labels(needs_new, nature):
        rank = _STAGE_RANK.get(row["stage"], 0)
        if rank >= 2 and rank > _STAGE_RANK.get(was.get(row["need"], "ok"), 0):
            # Em zero, o aviso com o tempo ("Você está desidratando: 1 dia sem beber").
            warned = survival.warnings({row["need"]: needs_new.get(row["need"])}, new.get("deprivation"),
                                       settings, nature) if row["need"] in survival.TRACKED else []
            rows.append(_effect("need", "bad", row["label"], detail=warned[0] if warned else None))
    had = {row["kind"] for row in survival.conditions(old.get("deprivation"), settings)}
    for row in survival.conditions(new.get("deprivation"), settings):
        if row["kind"] not in had:
            rows.append(_effect("need", "bad", row["label"], detail=f"-{row['penalty']} nos testes"))
    return rows


def from_verdicts(verdicts) -> list:
    """Vereditos de `ending.resolve_player_death`: escapou, voltou ou morreu."""
    rows: list = []
    for verdict in verdicts or ():
        if not isinstance(verdict, dict):
            continue
        result = verdict.get("result")
        if result == "survives":
            rows.append(_effect("immortal", "info", "Não pode morrer", detail=verdict.get("reason") or ""))
        elif result == "revives":
            rows.append(_effect("revive", "info", "Voltou à vida", detail=verdict.get("used") or ""))
        elif result == "dies" and verdict.get("permadeath"):
            rows.append(_effect("death", "bad", "Morreu", detail=verdict.get("cause") or ""))
    return [row for row in rows if row]


def merge(rows: list, extra: list) -> list:
    """Soma efeitos sem repetir (mesmo kind e rótulo)."""
    seen = {(row.get("kind"), row.get("label")) for row in rows if isinstance(row, dict)}
    out = list(rows)
    for row in extra or ():
        if isinstance(row, dict) and (row.get("kind"), row.get("label")) not in seen:
            seen.add((row.get("kind"), row.get("label")))
            out.append(row)
    return out[:_LIMIT]


def compute(before: dict | None, after: dict | None, actor_key: str,
            config: dict | None = None) -> list[dict]:
    """Lista pública do que o turno mudou. `config` dá nomes de estágios (o mundo)."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return []
    config = config if isinstance(config, dict) else after
    old_actor = _dict(_dict(before.get("actors")).get(actor_key))
    new_actor = _dict(_dict(after.get("actors")).get(actor_key))
    rows = _ending(before, after)
    if new_actor:
        rows += _actor_effects(old_actor, new_actor, currency(after))
        if old_actor:
            rows += body(old_actor, new_actor, config)
    rows += _quests(before, after)
    rows += _factions(before, after, config)
    rows += _foes(before, after)
    rows += _party(before, after)
    rows += _location(before, after)
    rows += _story(before, after)
    return [row for row in rows if row][:_LIMIT]


def decorate_outcome(outcome: dict | None) -> dict | None:
    """Posição do desfecho na escala de 8 faixas (1 = impossível)."""
    if not isinstance(outcome, dict) or outcome.get("tier") not in outcomes.TIERS:
        return outcome
    return {**outcome, "rank": outcomes.TIERS.index(outcome["tier"]) + 1,
            "ladder": len(outcomes.TIERS)}


def actor_key_of(resolution_before: dict, resolution_after: dict) -> str:
    """Ações antigas não gravam quem agiu: o único actor que mudou, ou o único que existe."""
    old, new = _dict(resolution_before.get("actors")), _dict(resolution_after.get("actors"))
    changed = [key for key, row in new.items() if row != old.get(key)]
    if len(changed) == 1:
        return changed[0]
    if len(new) == 1:
        return next(iter(new))
    return ""
