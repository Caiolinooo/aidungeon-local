"""Eventos narrativos, arcos, flags e instruções de uma vez ao narrador.

Sem LLM. Um evento narrativo é um beat dirigido ao narrador por N turnos; ao
terminar aplica seus efeitos (os mesmos dos gatilhos). Um arco guarda tema,
premissa e segredos: o narrador vê os segredos como "não revele ainda" até um
efeito revelá-los. Tudo mora em `sim_state`.
"""

from __future__ import annotations

import re

from app.sim import quests
from app.sim.quests import QuestError

EVENT_STATUSES = ("idle", "active", "completed")
ARC_STATUSES = ("active", "concluded", "failed")
_QUEUE_MAX = 6
_EVENTS_MAX = 40
_ARCS_MAX = 12
_SECRETS_MAX = 8
_ID = re.compile(r"[^a-z0-9_-]+")


def _slug(value, fallback: str) -> str:
    text = _ID.sub("-", str(value or "").strip().lower()).strip("-")[:60]
    return text or fallback


def _clip(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _map(sim: dict, key: str) -> dict:
    rows = sim.get(key)
    if not isinstance(rows, dict):
        rows = {}
        sim[key] = rows
    return rows


def events_of(sim: dict) -> dict:
    return _map(sim, "events")


def arcs_of(sim: dict) -> dict:
    return _map(sim, "arcs")


def flags_of(sim: dict) -> dict:
    return _map(sim, "flags")


def has_world(sim: dict) -> bool:
    """O turno precisa passar pelo motor mesmo sem pack de regras?"""
    return any(
        bool(sim.get(key))
        for key in ("triggers", "events", "arcs", "story_queue", "factions")
    )


# --- instruções de uma vez -------------------------------------------------

def queue(sim: dict, text: str) -> None:
    line = _clip(text, 1500)  # quests.STORY_EFFECT_CHARS
    if not line:
        return
    rows = sim.get("story_queue") if isinstance(sim.get("story_queue"), list) else []
    if line not in rows:
        rows.append(line)
    sim["story_queue"] = rows[-_QUEUE_MAX:]


def drain(sim: dict) -> list[str]:
    rows = sim.get("story_queue") if isinstance(sim.get("story_queue"), list) else []
    sim["story_queue"] = []
    return [row for row in rows if isinstance(row, str) and row.strip()]


def set_flag(sim: dict, name: str, value) -> None:
    key = _clip(name, 60)
    if not key:
        raise QuestError("invalid_trigger", "flag sem nome")
    if not isinstance(value, (str, int, float, bool)) and value is not None:
        raise QuestError("invalid_trigger", "valor de flag inválido")
    flags_of(sim)[key] = _clip(value, 120) if isinstance(value, str) else value


# --- eventos narrativos ----------------------------------------------------

def normalize_event(raw: dict, taken: set[str]) -> dict:
    if not isinstance(raw, dict):
        raise QuestError("invalid_event", "evento inválido")
    title = _clip(raw.get("title"), 120)
    beats = _clip(raw.get("beats"), 1500)
    if not title or not beats:
        raise QuestError("invalid_event", "evento precisa de título e beats")
    try:
        target = int(raw.get("target_turns") or 3)
    except (TypeError, ValueError):
        target = 3
    event_id = _slug(raw.get("id") or title, "evento")
    if event_id in taken:
        raise QuestError("invalid_event", f"evento repetido: {event_id}")
    effects = raw.get("on_complete") or []
    if not isinstance(effects, list) or len(effects) > 8:
        raise QuestError("invalid_event", "efeitos do evento inválidos")
    return {
        "id": event_id,
        "title": title,
        "beats": beats,
        "target_turns": max(1, min(20, target)),
        "on_complete": [quests.normalize_effect(effect, "") for effect in effects],
        "status": raw.get("status") if raw.get("status") in EVENT_STATUSES else "idle",
        "turns_done": 0,
        "last_turn": None,
    }


def define_event(sim: dict, raw: dict) -> dict:
    rows = events_of(sim)
    if len(rows) >= _EVENTS_MAX:
        raise QuestError("invalid_event", "eventos demais")
    event = normalize_event(raw, set(rows))
    rows[event["id"]] = event
    return event


def delete_event(sim: dict, event_id: str) -> None:
    if events_of(sim).pop(event_id, None) is None:
        raise QuestError("event_not_found", "evento não encontrado")


def start_event(sim: dict, event_id: str) -> str:
    event = events_of(sim).get(event_id)
    if not isinstance(event, dict):
        raise QuestError("event_not_found", f"evento não encontrado: {event_id}")
    if event.get("status") == "active":
        return ""
    event["status"] = "active"
    event["turns_done"] = 0
    event["last_turn"] = None
    return f"Evento começou: {event.get('title')}."


def tick_events(sim: dict) -> tuple[list[str], list[list[dict]], list[str]]:
    """Avança cada evento ativo uma vez por turno.

    Devolve (linhas ao narrador, efeitos de cada evento concluído, notas ao jogador).
    """
    turn = int(sim.get("turn") or 0)
    lines: list[str] = []
    effects: list[list[dict]] = []
    notes: list[str] = []
    for event in events_of(sim).values():
        if not isinstance(event, dict) or event.get("status") != "active":
            continue
        if event.get("last_turn") == turn:
            continue
        event["last_turn"] = turn
        done = int(event.get("turns_done") or 0) + 1
        target = int(event.get("target_turns") or 1)
        event["turns_done"] = done
        lines.append(
            f"[Evento em curso: {event.get('title')} — turno {done} de {target}] "
            f"{event.get('beats')} Conduza o próximo passo deste evento agora, "
            "sem resolvê-lo antes da hora."
            if done < target else
            f"[Evento em curso: {event.get('title')} — último turno] "
            f"{event.get('beats')} Conclua este evento neste turno."
        )
        if done >= target:
            event["status"] = "completed"
            batch = [e for e in event.get("on_complete") or [] if isinstance(e, dict)]
            if batch:
                effects.append(batch)
            notes.append(f"Evento concluído: {event.get('title')}.")
    return lines, effects, notes


# --- arcos -----------------------------------------------------------------

def normalize_arc(raw: dict, taken: set[str]) -> dict:
    if not isinstance(raw, dict):
        raise QuestError("invalid_arc", "arco inválido")
    title = _clip(raw.get("title"), 120)
    if not title:
        raise QuestError("invalid_arc", "arco sem título")
    arc_id = _slug(raw.get("id") or title, "arco")
    if arc_id in taken:
        raise QuestError("invalid_arc", f"arco repetido: {arc_id}")
    secrets = raw.get("secrets") or []
    if not isinstance(secrets, list) or len(secrets) > _SECRETS_MAX:
        raise QuestError("invalid_arc", "segredos inválidos")
    try:
        min_quests = int(raw.get("min_quests") or 0)
    except (TypeError, ValueError):
        min_quests = 0
    return {
        "id": arc_id,
        "title": title,
        "theme": _clip(raw.get("theme"), 300),
        "premise": _clip(raw.get("premise"), 300),
        "conclusion": _clip(raw.get("conclusion"), 400),
        "min_quests": max(0, min(20, min_quests)),
        "secrets": [_clip(row, 300) for row in secrets if _clip(row, 300)],
        "revealed": [],
        "status": raw.get("status") if raw.get("status") in ARC_STATUSES else "active",
    }


def define_arc(sim: dict, raw: dict) -> dict:
    rows = arcs_of(sim)
    if len(rows) >= _ARCS_MAX:
        raise QuestError("invalid_arc", "arcos demais")
    arc = normalize_arc(raw, set(rows))
    rows[arc["id"]] = arc
    return arc


def delete_arc(sim: dict, arc_id: str) -> None:
    if arcs_of(sim).pop(arc_id, None) is None:
        raise QuestError("arc_not_found", "arco não encontrado")


def _arc(sim: dict, arc_id: str) -> dict:
    arc = arcs_of(sim).get(arc_id)
    if not isinstance(arc, dict):
        raise QuestError("arc_not_found", f"arco não encontrado: {arc_id}")
    return arc


def reveal(sim: dict, arc_id: str, index: int | None = None) -> str:
    """Revela o segredo `index`, ou o próximo ainda oculto. Vazio se nada mudou."""
    arc = _arc(sim, arc_id)
    secrets = arc.get("secrets") or []
    revealed = [i for i in arc.get("revealed") or [] if isinstance(i, int)]
    if index is None:
        index = next((i for i in range(len(secrets)) if i not in revealed), None)
    if index is None or not 0 <= index < len(secrets) or index in revealed:
        return ""
    revealed.append(index)
    arc["revealed"] = sorted(revealed)
    queue(sim, f"Revele agora, pela ação da cena, este segredo do arco {arc['title']}: {secrets[index]}")
    return f"Arco {arc['title']}: um segredo veio à tona."


def set_arc_status(sim: dict, arc_id: str, status: str) -> str:
    if status not in ARC_STATUSES:
        raise QuestError("invalid_arc", "status de arco inválido")
    arc = _arc(sim, arc_id)
    if arc.get("status") == status:
        return ""
    arc["status"] = status
    if status == "concluded":
        ending = arc.get("conclusion") or "a história deste arco se fecha."
        queue(sim, f"O arco {arc['title']} chega ao fim neste turno: {ending}")
        return f"Arco concluído: {arc['title']}."
    if status == "failed":
        return f"Arco perdido: {arc['title']}."
    return f"Arco retomado: {arc['title']}."


def check_arcs(sim: dict) -> list[str]:
    """Conclui o arco que já tem missões concluídas suficientes."""
    notes = []
    finished: dict[str, int] = {}
    for quest in quests.quests_of(sim):
        if isinstance(quest, dict) and quest.get("status") == "completed" and quest.get("arc_id"):
            finished[quest["arc_id"]] = finished.get(quest["arc_id"], 0) + 1
    for arc in arcs_of(sim).values():
        if not isinstance(arc, dict) or arc.get("status") != "active":
            continue
        need = int(arc.get("min_quests") or 0)
        if need and finished.get(arc.get("id"), 0) >= need:
            note = set_arc_status(sim, arc["id"], "concluded")
            if note:
                notes.append(note)
    return notes


# --- texto ao narrador -----------------------------------------------------

def world_block(sim: dict) -> str:
    """Arcos e eventos ativos para o <lore>. Segredos só para o narrador."""
    lines = []
    for arc in arcs_of(sim).values():
        if not isinstance(arc, dict) or arc.get("status") != "active":
            continue
        head = f"Arco {arc['title']}"
        bits = [part for part in (arc.get("theme"), arc.get("premise")) if part]
        lines.append(head + (": " + " — ".join(bits) if bits else "") + ".")
        secrets = arc.get("secrets") or []
        revealed = set(arc.get("revealed") or [])
        shown = [secrets[i] for i in sorted(revealed) if 0 <= i < len(secrets)]
        hidden = [row for i, row in enumerate(secrets) if i not in revealed]
        if shown:
            lines.append("  Já revelado: " + " ".join(shown))
        if hidden:
            lines.append(
                "  Segredos (só o narrador sabe; não revele, mas deixe pistas coerentes): "
                + " ".join(hidden)
            )
    for event in events_of(sim).values():
        if isinstance(event, dict) and event.get("status") == "active":
            lines.append(f"Evento em curso: {event.get('title')}.")
    if not lines:
        return ""
    return "[Arcos e eventos]\n" + "\n".join(lines)


def public(sim: dict) -> dict:
    """Recorte para quem não é dono: sem segredos ocultos, sem eventos parados."""
    arcs = []
    for arc in arcs_of(sim).values():
        if not isinstance(arc, dict):
            continue
        secrets = arc.get("secrets") or []
        arcs.append({
            "id": arc.get("id"),
            "title": arc.get("title"),
            "theme": arc.get("theme") or "",
            "status": arc.get("status"),
            "revealed": [secrets[i] for i in arc.get("revealed") or [] if 0 <= i < len(secrets)],
        })
    events = [
        {"id": e.get("id"), "title": e.get("title"), "status": e.get("status"),
         "turns_done": e.get("turns_done"), "target_turns": e.get("target_turns")}
        for e in events_of(sim).values()
        if isinstance(e, dict) and e.get("status") in ("active", "completed")
    ]
    return {"arcs": arcs, "events": events}
