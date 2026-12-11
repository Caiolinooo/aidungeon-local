"""Missões locais em `sim_state`. Sem LLM. Transições explícitas e idempotentes.

Campos de uma missão além de título, descrição, estágios e progresso:

    requires     [id de missão]: enquanto alguma não estiver concluída, a missão
                 fica planejada; quando todas concluem, fica disponível sozinha
                 (`unlock_chained`, chamado por `progress.on_quests`).
    xp           XP ao concluir; sem o campo vale `level_progression.quest_xp`.
    reward       {gold, items: [{name, qty}]}: pago a cada personagem ao concluir.
    delivery     {npc, item, gold}: missão de entrega (o ouro é pago na entrega).
    personal     objetivo pessoal de um jogador (`owner_user`): só ele e o dono da
                 aventura veem; não paga XP nem recompensa e não entra em gatilho.

Os fatos e efeitos de gatilho estão na tabela do docstring de `triggers.py`.
"""

from __future__ import annotations

import re
import uuid

from app.sim import state as sim_state

STATUSES = ("hidden", "planned", "available", "accepted", "completed", "failed")
_PLAYER_STATUSES = frozenset({"available", "accepted", "completed", "failed"})
TRANSITIONS = {
    "hidden": {"planned", "available"},
    "planned": {"hidden", "available"},
    "available": {"hidden", "accepted", "failed"},
    "accepted": {"completed", "failed"},
    "completed": set(),
    "failed": {"planned"},
}
FACTS = (
    "hp", "gold", "san", "resource", "item", "location", "relation",
    "outcome", "turn", "flag", "quest", "event", "arc", "faction", "stage",
    "level", "party", "ended", "semantic",
    "npc_state", "foe_type", "in_combat", "skill", "attribute", "xp",
)
OPS = ("eq", "ne", "lt", "lte", "gt", "gte")
EFFECT_TYPES = (
    "quest", "story", "flag", "event_start", "quest_add", "arc_reveal", "arc_status", "faction",
    "xp", "item", "resource", "party_add", "party_remove", "end_game", "realm_reveal",
    "attribute", "skill", "location_move",
    "music",
)
MAX_GOALS = 12
NPC_STATES = ("alive", "dead", "missing", "down")
# Fatos cujo valor é texto (status, faixa de desfecho) e não número.
_TEXT_FACTS = ("outcome", "quest", "event", "arc")
# Instrução de história de um gatilho. Mods trazidos do Voyage passam de 600.
STORY_EFFECT_CHARS = 1500
_RELATION_STATS = (
    "trust", "fear", "affinity", "relationship", "distrust", "desire", "boldness", "value",
)


class QuestError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _new_id(prefix: str, taken: set[str]) -> str:
    for _ in range(6):
        candidate = prefix + uuid.uuid4().hex[:10]
        if candidate not in taken:
            return candidate
    return prefix + uuid.uuid4().hex


def _text(value, limit: int, field: str) -> str:
    if not isinstance(value, str):
        raise QuestError("invalid_quest", f"{field} inválido")
    text = " ".join(value.split()).strip()
    if len(text) > limit:
        raise QuestError("invalid_quest", f"{field} longo demais")
    return text


def _optional_int(value) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, str) and re.fullmatch(r"-?\d{1,6}", value.strip()):
        return int(value.strip())
    if isinstance(value, bool) or not isinstance(value, int):
        raise QuestError("invalid_trigger", "número inválido")
    return value


def quests_of(sim: dict) -> list:
    rows = sim.get("quests")
    if not isinstance(rows, list):
        rows = []
        sim["quests"] = rows
    return rows


def triggers_of(sim: dict) -> list:
    rows = sim.get("triggers")
    if not isinstance(rows, list):
        rows = []
        sim["triggers"] = rows
    return rows


def _ids(rows: list) -> set[str]:
    return {row.get("id") for row in rows if isinstance(row, dict) and row.get("id")}


def find_quest(sim: dict, quest_id: str) -> dict:
    for quest in quests_of(sim):
        if isinstance(quest, dict) and quest.get("id") == quest_id:
            return quest
    raise QuestError("quest_not_found", "Missão não encontrada.")


def _progress(quest: dict) -> dict:
    raw = quest.get("progress") if isinstance(quest.get("progress"), dict) else {}
    target = raw.get("target")
    value = raw.get("value")
    target = int(target) if isinstance(target, int) and target >= 1 else 1
    value = int(value) if isinstance(value, int) and value >= 0 else 0
    progress = {"value": min(value, target), "target": target}
    quest["progress"] = progress
    return progress


def _sync_progress_from_stages(quest: dict) -> None:
    stages = quest.get("stages") if isinstance(quest.get("stages"), list) else []
    if not stages:
        return
    progress = _progress(quest)
    progress["target"] = len(stages)
    progress["value"] = min(sum(1 for stage in stages if isinstance(stage, dict) and stage.get("done")), len(stages))


def transition_status(quest: dict, status: str) -> None:
    if status not in STATUSES:
        raise QuestError("invalid_transition", "Status de missão inválido.")
    current = quest.get("status")
    if current == status:
        return
    allowed = TRANSITIONS.get(current, set())
    if status not in allowed:
        raise QuestError("invalid_transition", f"Mudança de status de missão inválida: {current} -> {status}")
    quest["status"] = status
    if status == "completed":
        for stage in quest.get("stages") or []:
            if isinstance(stage, dict):
                stage["done"] = True
        progress = _progress(quest)
        progress["value"] = progress["target"]


def mark_stage(quest: dict, stage_id: str, done: bool) -> None:
    for stage in quest.get("stages") or []:
        if isinstance(stage, dict) and stage.get("id") == stage_id:
            stage["done"] = bool(done)
            _sync_progress_from_stages(quest)
            return
    raise QuestError("invalid_quest", "Etapa não encontrada.")


def set_progress(quest: dict, value: int) -> None:
    progress = _progress(quest)
    progress["value"] = max(0, min(progress["target"], int(value)))


def add_progress(quest: dict, delta: int) -> None:
    progress = _progress(quest)
    set_progress(quest, progress["value"] + int(delta))


def apply_update(quest: dict, *, status: str | None = None, stage_id: str | None = None,
                 done: bool | None = None, progress: int | None = None,
                 progress_delta: int | None = None) -> None:
    if status:
        transition_status(quest, status)
    if stage_id:
        mark_stage(quest, stage_id, True if done is None else bool(done))
    if progress is not None:
        set_progress(quest, progress)
    if progress_delta is not None:
        add_progress(quest, progress_delta)


def _normalize_stage(raw: dict, taken: set[str]) -> dict:
    if not isinstance(raw, dict):
        raise QuestError("invalid_quest", "stage inválido")
    title = _text(raw.get("title") or "", 120, "stage")
    if not title:
        raise QuestError("invalid_quest", "stage sem título")
    description = _text(raw.get("description") or "", 500, "stage")
    stage_id = raw.get("id") if isinstance(raw.get("id"), str) else ""
    stage_id = stage_id.strip()
    if not stage_id or stage_id in taken:
        stage_id = _new_id("s", taken)
    taken.add(stage_id)
    return {
        "id": stage_id,
        "title": title,
        "description": description,
        "done": bool(raw.get("done")),
    }


def _normalize_clause(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise QuestError("invalid_trigger", "cláusula inválida")
    fact = raw.get("fact")
    if fact not in FACTS:
        raise QuestError("invalid_trigger", "fato de gatilho inválido")
    op = raw.get("op") or None
    if op is not None and op not in OPS:
        raise QuestError("invalid_trigger", "operador de gatilho inválido")
    clause: dict = {"fact": fact}
    if op:
        clause["op"] = op
    if fact == "semantic":
        query = _text(raw.get("query") or "", 1000, "condição narrativa")
        if not query or raw.get("source") not in ("action", "story"):
            raise QuestError("invalid_trigger", "Condição narrativa inválida.")
        return {"fact": fact, "query": query, "source": raw["source"]}
    if fact in _TEXT_FACTS:
        return _text_clause(clause, raw)
    if fact == "flag":
        name = _text(raw.get("name") or "", 60, "flag")
        if not name:
            raise QuestError("invalid_trigger", "flag sem nome")
        clause["name"] = name
        value = raw.get("value")
        if value is not None:
            if not isinstance(value, (str, int, float, bool)):
                raise QuestError("invalid_trigger", "valor de flag inválido")
            clause["value"] = _text(value, 120, "flag") if isinstance(value, str) else value
        return clause
    if fact == "party":
        name = _text(raw.get("name") or "", 80, "companheiro")
        card_id = raw.get("card_id") if isinstance(raw.get("card_id"), str) else ""
        if not name and not card_id.strip():
            raise QuestError("invalid_trigger", "companheiro sem nome nem card")
        if name:
            clause["name"] = name
        if card_id.strip():
            clause["card_id"] = card_id.strip()[:80]
        clause["value"] = raw.get("value") is not False
        return clause
    if fact == "ended":
        value = raw.get("value")
        if value not in (None, "", "win", "lose", "end"):
            raise QuestError("invalid_trigger", "final deve ser win, lose ou end")
        if value:
            clause["value"] = value
        return clause
    if fact == "stage":
        card_id = raw.get("card_id") if isinstance(raw.get("card_id"), str) else ""
        stage = raw.get("value")
        if not card_id.strip() or not isinstance(stage, str) or not stage.strip():
            raise QuestError("invalid_trigger", "estágio precisa de personagem e nome")
        clause["card_id"] = card_id.strip()[:80]
        clause["value"] = _text(stage, 40, "estágio")
        clause.setdefault("op", "gte")
        return clause
    if fact == "npc_state":
        # NPC pelo card ou pelo nome; `value` é o estado da ficha (padrão: dead).
        card_id = raw.get("card_id") if isinstance(raw.get("card_id"), str) else ""
        name = _text(raw.get("name") or "", 80, "personagem")
        if not card_id.strip() and not name:
            raise QuestError("invalid_trigger", "npc_state precisa de card_id ou name")
        wanted = raw.get("value") or "dead"
        if wanted not in NPC_STATES:
            raise QuestError("invalid_trigger", f"estado de NPC: use {', '.join(NPC_STATES)}")
        if clause.get("op") not in (None, "eq", "ne"):
            raise QuestError("invalid_trigger", "estado só compara com eq ou ne")
        if card_id.strip():
            clause["card_id"] = card_id.strip()[:80]
        if name:
            clause["name"] = name
        clause["value"] = wanted
        clause.setdefault("op", "eq")
        return clause
    if fact == "foe_type":
        # Há um inimigo desse tipo de criatura em luta (`state: engaged`) ou já derrotado.
        kind = _text(raw.get("value") or raw.get("name") or "", 60, "tipo de criatura")
        where = raw.get("state") or "engaged"
        if not kind or where not in ("engaged", "defeated"):
            raise QuestError("invalid_trigger", "foe_type precisa do tipo e de state engaged ou defeated")
        return {"fact": fact, "value": kind, "state": where}
    if fact == "in_combat":
        return {"fact": fact, "value": raw.get("value") is not False}
    if fact in ("skill", "attribute"):
        name = _text(raw.get("name") or "", 40, "nome")
        amount = _optional_int(raw.get("value"))
        if not name or amount is None:
            raise QuestError("invalid_trigger", f"{fact} precisa de name e value")
        clause["name"] = name
        clause["value"] = amount
        clause.setdefault("op", "gte")
        return clause
    if fact == "xp":
        amount = _optional_int(raw.get("value"))
        if amount is None:
            raise QuestError("invalid_trigger", "gatilho sem valor")
        clause["value"] = amount
        clause.setdefault("op", "gte")
        return clause
    value = _optional_int(raw.get("value"))
    if fact == "faction":
        faction_id = raw.get("faction_id") if isinstance(raw.get("faction_id"), str) else ""
        if not faction_id.strip() or value is None:
            raise QuestError("invalid_trigger", "facção precisa de id e valor")
        clause["faction_id"] = faction_id.strip()[:80]
        clause["value"] = value
        clause.setdefault("op", "gte")
        return clause
    if fact == "turn":
        if value is None:
            raise QuestError("invalid_trigger", "gatilho sem valor")
        clause["value"] = value
        clause.setdefault("op", "gte")
        return clause
    if fact in ("hp", "gold", "san", "resource", "relation", "level"):
        if value is None:
            raise QuestError("invalid_trigger", "gatilho sem valor")
        clause["value"] = value
    elif value is not None:
        clause["value"] = value
    if fact == "resource":
        name = _text(raw.get("name") or "", 40, "resource")
        if not name:
            raise QuestError("invalid_trigger", "recurso sem nome")
        clause["name"] = name
    if fact == "item":
        name = _text(raw.get("name") or "", 80, "item")
        if not name:
            raise QuestError("invalid_trigger", "item sem nome")
        clause["name"] = name
        qty = _optional_int(raw.get("qty"))
        clause["qty"] = 1 if qty is None else max(0, min(999, qty))
        clause.setdefault("op", "gte")
    if fact == "location":
        location_id = raw.get("location_id") or raw.get("id") or ""
        title = raw.get("title") or ""
        place = raw.get("place") or ""
        card_id = raw.get("card_id") or ""
        if isinstance(location_id, str) and location_id.strip():
            clause["location_id"] = location_id.strip()[:80]
        if isinstance(title, str) and title.strip():
            clause["title"] = _text(title, 120, "local")
        if isinstance(place, str) and place.strip():
            clause["place"] = _text(place, 80, "lugar")
        if isinstance(card_id, str) and card_id.strip():
            clause["card_id"] = card_id.strip()[:80]
        if not any(clause.get(key) for key in ("location_id", "title", "place")):
            raise QuestError("invalid_trigger", "local sem referência")
    if fact == "relation":
        for key, limit in (("a", 80), ("b", 80), ("card_id", 80), ("other_id", 80)):
            raw_value = raw.get(key) or ""
            if isinstance(raw_value, str) and raw_value.strip():
                clause[key] = _text(raw_value, limit, key)
        stat = raw.get("stat") or ""
        if isinstance(stat, str) and stat.strip():
            stat = stat.strip()
            if stat not in _RELATION_STATS:
                raise QuestError("invalid_trigger", "stat de relação inválido")
            clause["stat"] = stat
        life = clause.get("a") and clause.get("b")
        card = clause.get("card_id")
        if not life and not card:
            raise QuestError("invalid_trigger", "relação sem alvo")
        clause.setdefault("op", "gte")
        if not life:
            clause.setdefault("stat", "trust")
    return clause


_TEXT_KEYS = {"quest": "quest_id", "event": "event_id", "arc": "arc_id"}


def _text_clause(clause: dict, raw: dict) -> dict:
    fact = clause["fact"]
    value = raw.get("value")
    if not isinstance(value, str) or not value.strip():
        raise QuestError("invalid_trigger", "gatilho sem valor")
    clause["value"] = _text(value, 60, "valor")
    if fact == "outcome":
        kind = raw.get("kind")
        if kind in ("skill", "attack"):
            clause["kind"] = kind
        clause.setdefault("op", "eq")
        return clause
    if clause.get("op") not in (None, "eq", "ne"):
        raise QuestError("invalid_trigger", "status só compara com eq ou ne")
    key = _TEXT_KEYS[fact]
    ident = raw.get(key) if isinstance(raw.get(key), str) else ""
    if not ident.strip():
        raise QuestError("invalid_trigger", f"{key} obrigatório")
    clause[key] = ident.strip()[:80]
    clause.setdefault("op", "eq")
    return clause


def normalize_effect(raw: dict, quest_id: str) -> dict:
    """Efeito de gatilho ou de evento. Sem `type` é o efeito de missão antigo."""
    if not isinstance(raw, dict):
        raise QuestError("invalid_trigger", "efeito inválido")
    kind = raw.get("type") or "quest"
    if kind not in EFFECT_TYPES:
        raise QuestError("invalid_trigger", "tipo de efeito inválido")
    if kind != "quest":
        return _world_effect(kind, raw)
    effect: dict = {}
    target = raw.get("quest_id") if isinstance(raw.get("quest_id"), str) else ""
    effect["quest_id"] = target.strip() or quest_id
    if not effect["quest_id"]:
        raise QuestError("invalid_trigger", "efeito sem missão")
    status = raw.get("status") or None
    if status is not None:
        if status not in STATUSES:
            raise QuestError("invalid_trigger", "status de efeito inválido")
        effect["status"] = status
    stage_id = raw.get("stage_id") if isinstance(raw.get("stage_id"), str) else ""
    if stage_id.strip():
        effect["stage_id"] = stage_id.strip()[:80]
        if raw.get("done") is not None:
            effect["done"] = bool(raw.get("done"))
    progress = _optional_int(raw.get("progress"))
    if progress is not None:
        effect["progress"] = max(0, min(999, progress))
    delta = _optional_int(raw.get("progress_delta"))
    if delta is not None:
        effect["progress_delta"] = max(-999, min(999, delta))
    if not any(key in effect for key in ("status", "stage_id", "progress", "progress_delta")):
        raise QuestError("invalid_trigger", "efeito vazio")
    return effect


def _ident(raw: dict, key: str) -> str:
    value = raw.get(key) if isinstance(raw.get(key), str) else ""
    value = value.strip()[:80]
    if not value:
        raise QuestError("invalid_trigger", f"{key} obrigatório")
    return value


def _world_effect(kind: str, raw: dict) -> dict:
    if kind == "story":
        text = _text(raw.get("text") or "", STORY_EFFECT_CHARS, "texto")
        if not text:
            raise QuestError("invalid_trigger", "instrução vazia")
        return {"type": kind, "text": text}
    if kind == "flag":
        name = _text(raw.get("name") or "", 60, "flag")
        delta = raw.get("delta")
        if delta is not None:
            # Contador: soma ao valor atual (flag ausente vale 0).
            if not name or type(delta) not in (int, float) or not delta or abs(delta) > 1_000_000:
                raise QuestError("invalid_trigger", "contador inválido")
            return {"type": kind, "name": name, "delta": delta}
        value = raw.get("value", True)
        if not name or not isinstance(value, (str, int, float, bool)):
            raise QuestError("invalid_trigger", "flag inválida")
        return {"type": kind, "name": name,
                "value": _text(value, 120, "flag") if isinstance(value, str) else value}
    if kind == "event_start":
        return {"type": kind, "event_id": _ident(raw, "event_id")}
    if kind == "faction":
        delta = _optional_int(raw.get("delta"))
        if not delta:
            raise QuestError("invalid_trigger", "facção precisa de delta")
        return {"type": kind, "faction_id": _ident(raw, "faction_id"),
                "delta": max(-200, min(200, delta))}
    if kind == "arc_reveal":
        effect = {"type": kind, "arc_id": _ident(raw, "arc_id")}
        index = raw.get("index")
        if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < 20:
            effect["index"] = index
        return effect
    if kind == "xp":
        amount = _optional_int(raw.get("amount"))
        if not amount or amount < 0:
            raise QuestError("invalid_trigger", "xp precisa de amount positivo")
        return {"type": kind, "amount": min(100000, amount)}
    if kind == "item":
        name = _text(raw.get("name") or "", 80, "item")
        qty = _optional_int(raw.get("qty"))
        qty = 1 if qty is None else qty
        if not name or not qty:
            raise QuestError("invalid_trigger", "item precisa de nome e qty diferente de 0")
        return {"type": kind, "name": name, "qty": max(-99, min(99, qty))}
    if kind == "resource":
        name = _text(raw.get("name") or "", 40, "recurso")
        delta = _optional_int(raw.get("delta"))
        if not name or not delta:
            raise QuestError("invalid_trigger", "recurso precisa de nome e delta")
        return {"type": kind, "name": name, "delta": max(-9999, min(9999, delta))}
    if kind in ("party_add", "party_remove"):
        name = _text(raw.get("name") or "", 80, "companheiro")
        card_id = raw.get("card_id") if isinstance(raw.get("card_id"), str) else ""
        if not name and not card_id.strip():
            raise QuestError("invalid_trigger", "companheiro sem nome nem card")
        effect = {"type": kind, "name": name, "card_id": card_id.strip()[:80]}
        if kind == "party_add" and raw.get("band") in ("weak", "normal", "tough"):
            effect["band"] = raw["band"]
        return effect
    if kind in ("attribute", "skill"):
        # Soma `delta` ao atributo ou à perícia de quem disparou o gatilho.
        name = _text(raw.get("name") or "", 40, "nome")
        delta = _optional_int(raw.get("delta"))
        if not name or not delta:
            raise QuestError("invalid_trigger", f"{kind} precisa de name e delta diferente de 0")
        return {"type": kind, "name": name, "delta": max(-100, min(100, delta))}
    if kind == "location_move":
        # Leva o grupo para um card de local, pelo id ou pelo título.
        card_id = raw.get("card_id") if isinstance(raw.get("card_id"), str) else ""
        title = _text(raw.get("title") or "", 120, "local")
        if not card_id.strip() and not title:
            raise QuestError("invalid_trigger", "location_move precisa de card_id ou title")
        effect = {"type": kind}
        if card_id.strip():
            effect["card_id"] = card_id.strip()[:80]
        if title:
            effect["title"] = title
        text = _text(raw.get("text") or "", 300, "texto")
        if text:
            effect["text"] = text
        return effect
    if kind == "realm_reveal":
        name = _text(raw.get("name") or "", 80, "reino")
        if not name:
            raise QuestError("invalid_trigger", "realm_reveal precisa do nome do reino")
        return {"type": kind, "name": name}
    if kind == "music":
        # Trilha: fixa uma faixa ou solta (app/soundtrack.py).
        from app import soundtrack
        try:
            return soundtrack.normalize_effect(raw)
        except ValueError as exc:
            raise QuestError("invalid_trigger", str(exc)) from exc
    if kind == "end_game":
        result = raw.get("result") or "end"
        if result not in ("win", "lose", "end"):
            raise QuestError("invalid_trigger", "result deve ser win, lose ou end")
        return {"type": kind, "result": result, "text": _text(raw.get("text") or "", 300, "texto")}
    if kind == "arc_status":
        status = raw.get("status")
        if status not in ("active", "concluded", "failed"):
            raise QuestError("invalid_trigger", "status de arco inválido")
        return {"type": kind, "arc_id": _ident(raw, "arc_id"), "status": status}
    # quest_add: cria a missão quando o gatilho dispara.
    title = _text(raw.get("title") or "", 120, "título")
    if not title:
        raise QuestError("invalid_trigger", "missão sem título")
    status = raw.get("status") or "available"
    if status not in STATUSES:
        raise QuestError("invalid_trigger", "status de missão inválido")
    effect = {
        "type": kind,
        "title": title,
        "description": _text(raw.get("description") or "", 2000, "descrição"),
        "status": status,
    }
    arc_id = raw.get("arc_id") if isinstance(raw.get("arc_id"), str) else ""
    if arc_id.strip():
        effect["arc_id"] = arc_id.strip()[:80]
    stages = raw.get("stages") or []
    if stages:
        if not isinstance(stages, list) or len(stages) > 20:
            raise QuestError("invalid_trigger", "estágios inválidos")
        effect["stages"] = [_normalize_stage(row, set()) for row in stages]
    return effect


def _is_quest_effect(effect) -> bool:
    return isinstance(effect, dict) and (effect.get("type") or "quest") == "quest"


def normalize_trigger(raw: dict, quest_id: str, taken: set[str]) -> dict:
    if not isinstance(raw, dict):
        raise QuestError("invalid_trigger", "gatilho inválido")
    when_raw = raw.get("when")
    apply_raw = raw.get("apply")
    if not isinstance(when_raw, list) or not when_raw or len(when_raw) > 12:
        raise QuestError("invalid_trigger", "gatilho sem condições")
    if not isinstance(apply_raw, list) or not apply_raw or len(apply_raw) > 8:
        raise QuestError("invalid_trigger", "gatilho sem efeitos")
    trigger_id = raw.get("id") if isinstance(raw.get("id"), str) else ""
    trigger_id = trigger_id.strip()
    if not trigger_id or trigger_id in taken:
        trigger_id = _new_id("t", taken)
    taken.add(trigger_id)
    return {
        "id": trigger_id,
        "when": [_normalize_clause(clause) for clause in when_raw],
        "apply": [normalize_effect(effect, quest_id) for effect in apply_raw],
        "applied": bool(raw.get("applied")),
        "recurring": raw.get("recurring") is True,
    }


def _blank_progress(stages: list[dict], target: int | None, status: str) -> dict:
    if stages:
        progress_target = len(stages)
        value = sum(1 for stage in stages if stage.get("done"))
    else:
        progress_target = target or 1
        value = 0
    if status == "completed":
        value = progress_target
        for stage in stages:
            stage["done"] = True
    return {"value": min(value, progress_target), "target": progress_target}


def create(sim: dict, payload: dict) -> dict:
    title = _text((payload or {}).get("title") or "", 120, "título")
    if not title:
        raise QuestError("invalid_quest", "título obrigatório")
    description = _text((payload or {}).get("description") or "", 2000, "descrição")
    status = (payload or {}).get("status") or "planned"
    if status not in STATUSES:
        raise QuestError("invalid_quest", "status inicial inválido")
    stage_rows = (payload or {}).get("stages") or []
    if not isinstance(stage_rows, list) or len(stage_rows) > 20:
        raise QuestError("invalid_quest", "estágios inválidos")
    taken_stages: set[str] = set()
    stages = [_normalize_stage(row, taken_stages) for row in stage_rows]
    target = _optional_int((payload or {}).get("progress_target"))
    if target is not None and not 1 <= target <= 999:
        raise QuestError("invalid_quest", "progresso alvo inválido")
    quest_rows = quests_of(sim)
    taken_ids = _ids(quest_rows)
    # Missão de um JSON de mundo pode trazer id próprio para gatilhos a citarem.
    wanted = (payload or {}).get("id")
    if isinstance(wanted, str) and re.fullmatch(r"[a-z0-9_-]{1,40}", wanted) and wanted not in taken_ids:
        quest_id = wanted
    else:
        quest_id = _new_id("q", taken_ids)
    quest = {
        "id": quest_id,
        "title": title,
        "description": description,
        "status": status,
        "stages": stages,
        "progress": _blank_progress(stages, target, status),
    }
    if "delivery" in payload:
        delivery = payload["delivery"]
        if not isinstance(delivery, dict):
            raise QuestError("invalid_quest", "entrega inválida")
        item = _text(delivery.get("item") or "", 80, "item")
        npc = _text(delivery.get("npc") or "", 80, "destinatário")
        gold = delivery.get("gold", 0)
        if not item or not npc or type(gold) is not int or not 0 <= gold <= 100000:
            raise QuestError("invalid_quest", "Confira o item, destinatário e recompensa da entrega.")
        quest["delivery"] = {"npc": npc, "item": item, "gold": gold}
    arc_id = (payload or {}).get("arc_id")
    if isinstance(arc_id, str) and arc_id.strip():
        quest["arc_id"] = arc_id.strip()[:80]
    # XP ao concluir; sem o campo vale `level_progression.quest_xp`.
    xp = _optional_int((payload or {}).get("xp"))
    if xp is not None:
        quest["xp"] = max(0, min(100000, xp))
    reward = _normalize_reward((payload or {}).get("reward"))
    if reward:
        quest["reward"] = reward
    requires = _normalize_requires((payload or {}).get("requires"), quest_id)
    if requires:
        quest["requires"] = requires
        # Ainda falta concluir alguma: não nasce disponível nem aceita.
        if status in ("available", "accepted") and missing_requirements(sim, quest):
            quest["status"] = "planned"
    if (payload or {}).get("personal") is True:
        owner_user = _text((payload or {}).get("owner_user") or "", 80, "jogador")
        if not owner_user:
            raise QuestError("invalid_quest", "objetivo pessoal sem jogador")
        quest["personal"] = True
        quest["owner_user"] = owner_user
    trigger_rows = (payload or {}).get("triggers") or []
    normalized_triggers: list[dict] = []
    if trigger_rows:
        if not isinstance(trigger_rows, list) or len(trigger_rows) > 12:
            raise QuestError("invalid_trigger", "gatilhos inválidos")
        taken = _ids(triggers_of(sim))
        for row in trigger_rows:
            normalized_triggers.append(normalize_trigger(row, quest_id, taken))
    quest_rows.append(quest)
    if normalized_triggers:
        triggers_of(sim).extend(normalized_triggers)
    return quest


def _normalize_reward(raw) -> dict:
    """{gold, items: [{name, qty}]} limpo; {} quando não há recompensa."""
    if raw is None or raw == {}:
        return {}
    if not isinstance(raw, dict):
        raise QuestError("invalid_quest", "recompensa inválida")
    out: dict = {}
    gold = raw.get("gold", 0)
    if type(gold) is not int or not 0 <= gold <= 100000:
        raise QuestError("invalid_quest", "recompensa: ouro entre 0 e 100000")
    if gold:
        out["gold"] = gold
    rows = raw.get("items") or []
    if not isinstance(rows, list) or len(rows) > 8:
        raise QuestError("invalid_quest", "recompensa: até 8 itens")
    items = []
    for row in rows:
        if isinstance(row, str):
            row = {"name": row}
        if not isinstance(row, dict):
            raise QuestError("invalid_quest", "recompensa: item inválido")
        name = _text(row.get("name") or "", 80, "item")
        qty = row.get("qty", 1)
        if not name or type(qty) is not int or not 1 <= qty <= 99:
            raise QuestError("invalid_quest", "recompensa: item precisa de nome e qty de 1 a 99")
        items.append({"name": name, "qty": qty})
    if items:
        out["items"] = items
    return out


def _normalize_requires(raw, own_id: str) -> list[str]:
    if raw is None or raw == []:
        return []
    if not isinstance(raw, list) or len(raw) > 8:
        raise QuestError("invalid_quest", "requires: lista de até 8 ids de missão")
    out: list[str] = []
    for value in raw:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > 80:
            raise QuestError("invalid_quest", "requires: id de missão inválido")
        ident = value.strip()
        if ident == own_id:
            raise QuestError("invalid_quest", "uma missão não pode exigir ela mesma")
        if ident not in out:
            out.append(ident)
    return out


def missing_requirements(sim: dict, quest: dict) -> list[str]:
    """Ids de `requires` que ainda não estão concluídos (id desconhecido conta como falta)."""
    wanted = quest.get("requires") if isinstance(quest.get("requires"), list) else []
    if not wanted:
        return []
    done = {row.get("id") for row in quests_of(sim)
            if isinstance(row, dict) and row.get("status") == "completed"}
    return [ident for ident in wanted if ident not in done]


def unlock_chained(sim: dict) -> list[str]:
    """Missão oculta ou planejada com `requires` todo concluído fica disponível.

    Devolve as notas ao jogador. Rodar de novo não muda nada.
    """
    notes: list[str] = []
    for quest in quests_of(sim):
        if not isinstance(quest, dict) or not quest.get("requires"):
            continue
        if quest.get("status") not in ("hidden", "planned") or quest.get("chain_done"):
            continue
        if missing_requirements(sim, quest):
            continue
        quest["status"] = "available"
        # Só uma vez: se o dono esconder de novo, a cadeia não reabre sozinha.
        quest["chain_done"] = True
        notes.append(f"Nova missão disponível: {quest.get('title')}.")
    return notes


def reward_xp(quest: dict, default: int) -> int:
    """XP que a missão paga ao concluir (objetivo pessoal não paga)."""
    if quest.get("personal"):
        return 0
    return int(quest["xp"]) if isinstance(quest.get("xp"), int) else int(default)


def grant_reward(sim: dict, quest: dict, actors: list[dict], pack: dict | None) -> list[str]:
    """Paga ouro e itens de `reward` a cada personagem. Uma vez por missão."""
    reward = quest.get("reward") if isinstance(quest.get("reward"), dict) else {}
    if not reward or quest.get("reward_paid") or quest.get("personal"):
        return []
    from app.sim import gear, rules
    quest["reward_paid"] = True
    bits = []
    gold = int(reward.get("gold") or 0)
    items = [row for row in reward.get("items") or [] if isinstance(row, dict) and row.get("name")]
    for actor in actors:
        if gold:
            resources = actor.setdefault("resources", {"gold": 0, "san": None})
            resources["gold"] = int(resources.get("gold") or 0) + gold
        for row in items:
            rules._add_item(actor, row["name"], int(row.get("qty") or 1))
        if items:
            gear.refresh(sim, actor, pack)
    if gold:
        bits.append(f"{gold} de ouro")
    bits.extend(row["name"] + (f" ×{row['qty']}" if int(row.get("qty") or 1) > 1 else "") for row in items)
    return [f"Recompensa de {quest.get('title')}: {', '.join(bits)}."] if bits and actors else []


# --- objetivos pessoais ------------------------------------------------------

def add_goal(sim: dict, user: str, payload: dict) -> dict:
    """Objetivo pessoal de `user`: nasce aceito, sem gatilho, XP nem recompensa."""
    mine = [row for row in quests_of(sim) if isinstance(row, dict) and row.get("personal")
            and row.get("owner_user") == user and row.get("status") == "accepted"]
    if len(mine) >= MAX_GOALS:
        raise QuestError("goal_limit", f"no máximo {MAX_GOALS} objetivos pessoais abertos")
    return create(sim, {
        "title": (payload or {}).get("title") or "",
        "description": (payload or {}).get("description") or "",
        "status": "accepted",
        "xp": 0,
        "personal": True,
        "owner_user": user,
    })


def find_goal(sim: dict, user: str, quest_id: str) -> dict:
    """O objetivo pessoal de `user`. De outro jogador, ou missão comum: não encontrado."""
    quest = find_quest(sim, quest_id)
    if not quest.get("personal") or quest.get("owner_user") != user:
        raise QuestError("quest_not_found", "Missão não encontrada.")
    return quest


def finish_goal(sim: dict, user: str, quest_id: str, done: bool = True) -> dict:
    quest = find_goal(sim, user, quest_id)
    if done:
        transition_status(quest, "completed")
    elif quest.get("status") == "completed":
        # Marcou sem querer: volta a aberto.
        quest["status"] = "accepted"
        _progress(quest)["value"] = 0
    return quest


def delete_goal(sim: dict, user: str, quest_id: str) -> None:
    find_goal(sim, user, quest_id)
    delete(sim, quest_id)


def update(sim: dict, quest_id: str, payload: dict) -> dict:
    quest = find_quest(sim, quest_id)
    if "title" in payload and payload.get("title") is not None:
        title = _text(payload.get("title") or "", 120, "título")
        if not title:
            raise QuestError("invalid_quest", "título obrigatório")
        quest["title"] = title
    if "description" in payload and payload.get("description") is not None:
        quest["description"] = _text(payload.get("description") or "", 2000, "descrição")
    if payload.get("stages") is not None:
        stage_rows = payload.get("stages")
        if not isinstance(stage_rows, list) or len(stage_rows) > 20:
            raise QuestError("invalid_quest", "estágios inválidos")
        taken: set[str] = set()
        quest["stages"] = [_normalize_stage(row, taken) for row in stage_rows]
        _sync_progress_from_stages(quest)
        if not quest["stages"]:
            progress = _progress(quest)
            progress["target"] = max(1, progress["target"])
            progress["value"] = min(progress["value"], progress["target"])
    if payload.get("progress_target") is not None and not quest.get("stages"):
        target = _optional_int(payload.get("progress_target"))
        if target is None or not 1 <= target <= 999:
            raise QuestError("invalid_quest", "progresso alvo inválido")
        progress = _progress(quest)
        progress["target"] = target
        progress["value"] = min(progress["value"], target)
    if payload.get("status"):
        transition_status(quest, payload["status"])
    return quest


def transition(sim: dict, quest_id: str, payload: dict) -> dict:
    quest = find_quest(sim, quest_id)
    status = payload.get("status") or None
    stage_id = payload.get("stage_id") or None
    if isinstance(stage_id, str):
        stage_id = stage_id.strip() or None
    progress = payload.get("progress")
    if status is None and stage_id is None and progress is None:
        raise QuestError("invalid_quest", "transição vazia")
    apply_update(
        quest,
        status=status,
        stage_id=stage_id,
        done=payload.get("done"),
        progress=progress if progress is not None else None,
    )
    return quest


def delete(sim: dict, quest_id: str) -> None:
    rows = quests_of(sim)
    kept = [quest for quest in rows if not (isinstance(quest, dict) and quest.get("id") == quest_id)]
    if len(kept) == len(rows):
        raise QuestError("quest_not_found", "Missão não encontrada.")
    sim["quests"] = kept
    kept_triggers = []
    for trigger in triggers_of(sim):
        if not isinstance(trigger, dict):
            continue
        effects = [
            effect for effect in (trigger.get("apply") or [])
            if not (_is_quest_effect(effect) and effect.get("quest_id") == quest_id)
        ]
        if len(effects) != len(trigger.get("apply") or []):
            if not effects:
                continue
            trigger = dict(trigger)
            trigger["apply"] = effects
        kept_triggers.append(trigger)
    sim["triggers"] = kept_triggers


def add_trigger(sim: dict, payload: dict) -> dict:
    quest_id = payload.get("quest_id") if isinstance(payload.get("quest_id"), str) else ""
    effects = payload.get("apply") if isinstance(payload.get("apply"), list) else []
    if not quest_id:
        for effect in effects:
            if _is_quest_effect(effect) and effect.get("quest_id"):
                quest_id = effect["quest_id"]
                break
    if quest_id:
        find_quest(sim, quest_id)
    stored = triggers_of(sim)
    trigger = normalize_trigger(payload, quest_id, _ids(stored))
    for effect in trigger["apply"]:
        if _is_quest_effect(effect):
            find_quest(sim, effect["quest_id"])
    stored.append(trigger)
    return trigger


def delete_trigger(sim: dict, trigger_id: str) -> None:
    rows = triggers_of(sim)
    kept = [row for row in rows if not (isinstance(row, dict) and row.get("id") == trigger_id)]
    if len(kept) == len(rows):
        raise QuestError("trigger_not_found", "Gatilho não encontrado.")
    sim["triggers"] = kept


def _default_xp(sim: dict | None) -> int:
    from app.sim import progress
    return int(progress.settings(sim)["quest_xp"]) if sim is not None else 0


def public_reward(quest: dict, default_xp: int = 0) -> dict:
    """O que a missão paga: {xp, gold, items}. O ouro de uma entrega entra em `gold`."""
    reward = quest.get("reward") if isinstance(quest.get("reward"), dict) else {}
    delivery = quest.get("delivery") if isinstance(quest.get("delivery"), dict) else {}
    return {
        "xp": reward_xp(quest, default_xp),
        "gold": int(reward.get("gold") or 0) + int(delivery.get("gold") or 0),
        "items": [{"name": row["name"], "qty": int(row.get("qty") or 1)}
                  for row in reward.get("items") or [] if isinstance(row, dict) and row.get("name")],
    }


def public_quest(quest: dict, sim: dict | None = None, *, owner: bool = False) -> dict:
    progress = _progress(quest)
    stages = []
    for stage in quest.get("stages") or []:
        if not isinstance(stage, dict):
            continue
        stages.append({
            "id": stage.get("id") or "",
            "title": stage.get("title") or "",
            "description": stage.get("description") or "",
            "done": bool(stage.get("done")),
        })
    return {
        "id": quest.get("id") or "",
        "title": quest.get("title") or "",
        "description": quest.get("description") or "",
        "status": quest.get("status") if quest.get("status") in STATUSES else "planned",
        "stages": stages,
        "progress": {"value": progress["value"], "target": progress["target"]},
        "arc_id": quest.get("arc_id") or "",
        **({"delivery": quest["delivery"]} if quest.get("delivery") else {}),
        "xp": reward_xp(quest, _default_xp(sim)),
        "reward": public_reward(quest, _default_xp(sim)),
        **({"requires": _public_requires(sim, quest, owner)} if quest.get("requires") else {}),
        **({"personal": True, "owner_user": quest.get("owner_user") or ""} if quest.get("personal") else {}),
    }


def _public_requires(sim: dict | None, quest: dict, owner: bool = False) -> list[dict]:
    """[{id, title, done}] das missões exigidas. Quem não pode ver a exigida recebe título vazio."""
    known = {row.get("id"): row for row in (quests_of(sim) if sim is not None else [])
             if isinstance(row, dict)}
    out = []
    for ident in quest.get("requires") or []:
        row = known.get(ident) or {}
        shown = owner or (row.get("status") in _PLAYER_STATUSES and not row.get("personal"))
        out.append({"id": ident, "title": (row.get("title") or "") if shown else "",
                    "done": row.get("status") == "completed"})
    return out


def public_quests(sim: dict, *, owner: bool = False, user: str | None = None) -> list[dict]:
    """Missões que `user` pode ver. Objetivo pessoal: só o jogador dele e o dono
    da aventura; sem `user` (estado público genérico) nenhum objetivo pessoal sai."""
    visible = []
    for quest in quests_of(sim):
        if not isinstance(quest, dict) or not quest.get("id"):
            continue
        status = quest.get("status") if quest.get("status") in STATUSES else "planned"
        if not owner and status not in _PLAYER_STATUSES:
            continue
        if quest.get("personal") and not owner and (not user or quest.get("owner_user") != user):
            continue
        row = public_quest(quest, sim, owner=owner)
        if quest.get("personal"):
            # `mine`: quem pode concluir e apagar (o dono da aventura só vê o dos outros).
            row["mine"] = bool(user) and quest.get("owner_user") == user
        visible.append(row)
    return visible


def public_trigger(trigger: dict) -> dict:
    return {
        "id": trigger.get("id") or "",
        "when": list(trigger.get("when") or []),
        "apply": list(trigger.get("apply") or []),
        "applied": bool(trigger.get("applied")),
        "recurring": bool(trigger.get("recurring")),
    }


def public_triggers(sim: dict, *, owner: bool = False) -> list[dict]:
    if not owner:
        return []
    return [
        public_trigger(trigger)
        for trigger in triggers_of(sim)
        if isinstance(trigger, dict) and trigger.get("id")
    ]


def public_sim(sim: dict) -> dict:
    """Estado de jogo para quem não é dono: sem RNG e sem missão ou gatilho oculto."""
    loaded = sim_state.load({"sim_state": sim if isinstance(sim, dict) else {}})
    loaded.pop("rng", None)
    loaded.pop("story_queue", None)
    loaded.pop("flags", None)
    # O texto do mundo é do dono; a visão em que a aventura abre é de todos.
    hidden_world = loaded.pop("world", None)
    if isinstance(hidden_world, dict) and hidden_world.get("start_view") == "cena":
        loaded["start_view"] = "cena"
    loaded.pop("npc_plans", None)
    loaded["quests"] = public_quests(loaded, owner=False)
    loaded["triggers"] = public_triggers(loaded, owner=False)
    from app.sim import story
    shown = story.public(loaded)
    loaded["arcs"] = {row["id"]: row for row in shown["arcs"]}
    loaded["events"] = {row["id"]: row for row in shown["events"]}
    from app.sim import society
    loaded["factions"] = {key: society.public_faction(row)
                          for key, row in (loaded.get("factions") or {}).items() if isinstance(row, dict)}
    return loaded


def folded_items(actor: dict | None) -> dict[str, int]:
    totals: dict[str, int] = {}
    inventory = (actor or {}).get("inventory") if isinstance((actor or {}).get("inventory"), list) else []
    for row in inventory:
        if not isinstance(row, dict) or not row.get("name"):
            continue
        key = sim_state.fold(str(row.get("name")))
        try:
            qty = int(row.get("qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        totals[key] = totals.get(key, 0) + max(0, qty)
    return totals


def perform_delivery(sim, actor, intent, pack, out):
    from app.sim import gear
    target = sim_state.fold(intent.get("target") or "")
    quest_id = intent.get("quest_id")
    matches = [q for q in quests_of(sim) if q.get("delivery") and
               sim_state.fold(q["delivery"]["npc"]) == target and
               (q["id"] == quest_id if quest_id else q["status"] in ("available", "accepted"))]
    if len(matches) != 1:
        out.refusal = "Escolha a missão e seu destinatário."
        return
    quest = matches[0]
    delivery = quest["delivery"]
    if intent["kind"] == "accept_quest" and quest["status"] == "available":
        transition_status(quest, "accepted")
        note = f"{delivery['npc']}: missão aceita — {quest['title']}."
    elif intent["kind"] == "deliver" and quest["status"] == "accepted":
        name = sim_state.fold(delivery["item"])
        row = next((r for r in actor["inventory"] if sim_state.fold(r["name"]) == name), None)
        if not row or (intent.get("item") and sim_state.fold(intent["item"]) != name):
            out.refusal = f"Entregue {delivery['item']} a {delivery['npc']}."
            return
        transition_status(quest, "completed")
        row["qty"] -= 1
        if not row["qty"]:
            actor["inventory"].remove(row)
        actor["resources"]["gold"] += delivery["gold"]
        gear.refresh(sim, actor, pack)
        note = f"{delivery['npc']} recebeu {delivery['item']}. Recompensa: {delivery['gold']} de ouro."
    else:
        out.refusal = "A missão não está disponível para essa ação."
        return
    out.steps.append({"label": intent["kind"], "text": note})
