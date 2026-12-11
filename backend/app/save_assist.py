"""Assistente do dono dentro da partida: propõe mudanças em cards e no estado.

O dono escreve um pedido ("reviva o ferreiro", "dê 50 moedas à Marina",
"troque a voz do capitão"). O modelo devolve mudanças num vocabulário pequeno;
o servidor confere cada uma contra o save e devolve o antes e o depois. Nada é
gravado na proposta. O que o dono confirmar passa pelo log de edições, então
cada mudança pode ser desfeita sem desfazer turnos.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app import db, edit_log
from app.errors import GameError

MAX_CHANGES = 12
MAX_REQUEST_CHARS = 1200
CARD_FIELDS = ("title", "entry", "triggers", "pinned", "voice", "portrait_prompt")
SHEET_FIELDS = ("status", "personality", "speech", "goals", "notes", "sentiments")
STATUSES = ("alive", "dead", "missing", "injured")
_FIELD_NAMES = {
    "title": "título", "entry": "texto", "triggers": "gatilhos", "pinned": "fixado", "voice": "voz",
    "portrait_prompt": "retrato", "status": "estado", "personality": "personalidade", "speech": "jeito de falar",
    "goals": "objetivos", "notes": "notas", "sentiments": "sentimentos", "hp": "PV", "gold": "ouro",
}

_SYSTEM = """Você ajuda o dono de uma partida de RPG a mexer no save, fora da história.
Você recebe os cards, os personagens com ficha de jogo, as vozes disponíveis e o pedido.
Responda SOMENTE com um objeto JSON, sem markdown:
{"reply": "uma frase para o dono, em português", "changes": [mudanças]}
Mudança num card: {"kind": "card", "card": "título exato", "set": {campo: valor}}.
Campos de card: title, entry, triggers (lista), pinned (true/false), voice (uma das vozes listadas),
portrait_prompt, status (alive, dead, missing ou injured), personality, speech, goals, notes, sentiments.
Mudança num personagem com ficha de jogo: {"kind": "actor", "actor": "nome exato", "set": {recurso: valor},
"add": {recurso: quanto somar ou tirar}, "revive": true}. Recursos: hp, gold e os outros listados na ficha.
Reviver alguém: status "alive" no card; se tiver ficha de jogo, também "revive": true.
Use só nomes que estão nas listas. Mude só o que o pedido pede.
Se o pedido não pede mudança, devolva "changes": [] e responda em "reply"."""


def _fold(text: Any) -> str:
    from app.sim.state import fold
    return fold(str(text or ""))


def _sheet(card: dict) -> dict:
    raw = card.get("sheet")
    if isinstance(raw, dict):
        return dict(raw)
    try:
        parsed = json.loads(raw) if isinstance(raw, str) and raw.strip() else {}
    except ValueError:
        parsed = {}
    return parsed if isinstance(parsed, dict) else {}


def _voices(conn: sqlite3.Connection) -> list[str]:
    from app import settings_store
    try:
        rows = settings_store.effective_voice_settings(conn).get("voices") or []
    except Exception:
        return []
    names = [row if isinstance(row, str) else (row.get("id") or row.get("name") or "")
             for row in rows if isinstance(row, (str, dict))]
    return [name for name in names if name][:60]


def _context(conn: sqlite3.Connection, adventure: dict) -> tuple[list[dict], dict, list[str]]:
    from app.sim import state
    cards = db.list_cards(conn, adventure["id"])
    return cards, state.load(adventure), _voices(conn)


def _brief(cards: list[dict], sim: dict, voices: list[str]) -> str:
    lines = ["Cards:"]
    for card in cards[:80]:
        sheet = _sheet(card)
        bits = [f"- {card.get('title')} ({card.get('type') or 'other'})"]
        if sheet.get("status"):
            bits.append(f"estado {sheet['status']}")
        if card.get("voice"):
            bits.append(f"voz {card['voice']}")
        if card.get("player_username"):
            bits.append("personagem de jogador")
        lines.append(", ".join(bits))
    lines.append("Personagens com ficha de jogo:")
    for group in ("actors", "foes"):
        for row in (sim.get(group) or {}).values():
            if not isinstance(row, dict) or not row.get("name"):
                continue
            resources = row.get("resources") if isinstance(row.get("resources"), dict) else {}
            shown = ", ".join(f"{name} {value}" for name, value in resources.items() if value is not None)
            state = "morto" if row.get("dead") else ("caído" if row.get("down") else "de pé")
            lines.append(f"- {row['name']}: hp {row.get('hp')}/{row.get('hp_max')}, {state}"
                         + (f", {shown}" if shown else ""))
    lines.append("Vozes: " + (", ".join(voices) if voices else "(nenhuma lista disponível)"))
    return "\n".join(lines)[:9000]


# --- conferir cada mudança contra o save -----------------------------------------

def _find_card(cards: list[dict], title: Any) -> dict | None:
    want = _fold(title)
    exact = [card for card in cards if _fold(card.get("title")) == want]
    if len(exact) == 1:
        return exact[0]
    # "o ferreiro" acha "Ferreiro Dorn" quando só um card combina.
    loose = [card for card in cards if want and want in _fold(card.get("title"))]
    return loose[0] if not exact and len(loose) == 1 else None


def _find_actor(sim: dict, name: Any) -> tuple[str, str, dict] | None:
    want = _fold(name)
    found = [(group, key, row) for group in ("actors", "foes")
             for key, row in (sim.get(group) or {}).items()
             if isinstance(row, dict) and want and _fold(row.get("name")) == want]
    return found[0] if len(found) == 1 else None


def _shown(value: Any) -> str:
    if value is True:
        return "sim"
    if value is False:
        return "não"
    if value in (None, ""):
        return "vazio"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "vazio"
    text = str(value)
    return text if len(text) <= 120 else text[:120].rstrip() + "…"


def _card_change(raw: dict, cards: list[dict], voices: list[str]) -> dict:
    card = _find_card(cards, raw.get("card"))
    if card is None:
        return {"kind": "card", "error": f"Não achei um card chamado “{_shown(raw.get('card'))}”."}
    values = raw.get("set") if isinstance(raw.get("set"), dict) else {}
    sheet = _sheet(card)
    fields, update, sheet_update = [], {}, {}
    for field, value in values.items():
        if field in CARD_FIELDS:
            if field == "triggers":
                value = [str(item).strip()[:80] for item in value if str(item).strip()][:20] \
                    if isinstance(value, list) else None
            elif field == "pinned":
                value = value if isinstance(value, bool) else None
            elif isinstance(value, str):
                value = value.strip()[:8000 if field == "entry" else 600]
            else:
                value = None
            if value is None or (field == "title" and not value):
                return {"kind": "card", "error": f"Valor inválido para {_FIELD_NAMES[field]} de {card['title']}."}
            if field == "voice" and voices and value not in voices:
                return {"kind": "card", "error": f"A voz “{value}” não existe. Vozes: {', '.join(voices[:12])}."}
            before = card.get(field)
            if field == "pinned":
                before = bool(before)
            if before != value:
                update[field] = value
                fields.append({"field": _FIELD_NAMES[field], "before": _shown(before), "after": _shown(value)})
        elif field in SHEET_FIELDS:
            if not isinstance(value, str) or (field == "status" and value not in STATUSES):
                return {"kind": "card", "error": f"Valor inválido para {_FIELD_NAMES[field]} de {card['title']}."}
            value = value.strip()[:800]
            if sheet.get(field) != value:
                sheet_update[field] = value
                fields.append({"field": _FIELD_NAMES[field], "before": _shown(sheet.get(field)),
                               "after": _shown(value)})
        else:
            return {"kind": "card", "error": f"Não sei mudar “{field}” num card."}
    if not fields:
        return {"kind": "card", "error": f"{card['title']} já está assim."}
    return {"kind": "card", "target_id": card["id"], "label": card["title"], "fields": fields,
            "update": update, "sheet": sheet_update,
            "text": f"{card['title']}: " + "; ".join(f"{f['field']} {f['before']} → {f['after']}" for f in fields)}


def _number(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value)


def _actor_change(raw: dict, sim: dict) -> dict:
    found = _find_actor(sim, raw.get("actor"))
    if found is None:
        return {"kind": "actor", "error": f"Não achei a ficha de jogo de “{_shown(raw.get('actor'))}”."}
    group, key, actor = found
    resources = actor.get("resources") if isinstance(actor.get("resources"), dict) else {}
    known = {_fold(name): name for name in resources}
    after: dict[str, int] = {}
    for mode in ("set", "add"):
        values = raw.get(mode) if isinstance(raw.get(mode), dict) else {}
        for name, value in values.items():
            amount = _number(value)
            target = "hp" if _fold(name) in ("hp", "pv", "vida") else known.get(_fold(name))
            if amount is None or target is None:
                return {"kind": "actor", "error": f"{actor['name']} não tem “{name}” para mudar."}
            current = after.get(target, actor.get("hp") if target == "hp" else resources.get(target))
            new = amount if mode == "set" else int(current or 0) + amount
            if target == "hp" and actor.get("hp_max") is not None:
                new = min(new, int(actor["hp_max"]))
            after[target] = max(0, min(new, 10_000_000))
    revive = raw.get("revive") is True and bool(actor.get("dead") or actor.get("down") or not (actor.get("hp") or 0))
    fields = []
    for target, value in after.items():
        before = actor.get("hp") if target == "hp" else resources.get(target)
        if before != value:
            fields.append({"field": _FIELD_NAMES.get(target, target), "key": target,
                           "before": _shown(before), "after": _shown(value), "value": value})
    if revive:
        fields.append({"field": "estado", "key": "revive", "before": "morto" if actor.get("dead") else "caído",
                       "after": "de pé"})
    if not fields:
        return {"kind": "actor", "error": f"{actor['name']} já está assim."}
    return {"kind": "actor", "target_id": key, "group": group, "label": actor["name"], "fields": fields,
            "text": f"{actor['name']}: " + "; ".join(f"{f['field']} {f['before']} → {f['after']}" for f in fields)}


def resolve(conn: sqlite3.Connection, adventure: dict, changes: Any) -> list[dict]:
    """Cada mudança conferida: alvo achado, antes e depois, ou o motivo de não dar."""
    cards, sim, voices = _context(conn, adventure)
    out = []
    for raw in (changes if isinstance(changes, list) else [])[:MAX_CHANGES]:
        if not isinstance(raw, dict) or raw.get("kind") not in ("card", "actor"):
            out.append({"kind": "", "error": "Mudança em formato que não conheço."})
            continue
        row = _card_change(raw, cards, voices) if raw["kind"] == "card" else _actor_change(raw, sim)
        row["change"] = {key: raw[key] for key in ("kind", "card", "actor", "set", "add", "revive") if key in raw}
        out.append(row)
    return out


def _public(row: dict) -> dict:
    return {key: row[key] for key in ("kind", "label", "text", "fields", "error", "change") if key in row}


def propose(conn: sqlite3.Connection, adventure: dict, request: str, llm_cfg: dict, transport: Any) -> dict:
    from app import assistant
    request = " ".join((request or "").split())[:MAX_REQUEST_CHARS]
    if not request:
        raise GameError.bad_request("empty_request", "Escreva o que você quer mudar.")
    cards, sim, voices = _context(conn, adventure)
    raw = assistant._chat_object(llm_cfg, _SYSTEM, f"{_brief(cards, sim, voices)}\n\nPedido: {request}",
                                 max_tokens=900, temperature=0.2, transport=transport)
    if not isinstance(raw, dict):
        raise GameError(502, "invalid_proposal", "A IA não devolveu uma proposta legível. Tente de novo.")
    rows = resolve(conn, adventure, raw.get("changes"))
    return {"reply": " ".join(str(raw.get("reply") or "").split())[:800],
            "changes": [_public(row) for row in rows],
            "ok": any("error" not in row for row in rows)}


def apply(conn: sqlite3.Connection, adventure: dict, changes: Any, user: str) -> dict:
    """Aplica as mudanças confirmadas; cada uma vira uma linha no log de edições."""
    from app.sim import state
    rows = resolve(conn, adventure, changes)
    if not rows or all("error" in row for row in rows):
        raise GameError(422, "nothing_to_apply",
                        next((row["error"] for row in rows if "error" in row), "Não há mudança para aplicar."))
    applied, skipped, card_ids = [], [], []
    adventure_id = adventure["id"]
    for row in rows:
        if "error" in row:
            skipped.append(row["error"])
            continue
        if row["kind"] == "card":
            before = db.get_card(conn, adventure_id, row["target_id"])
            fields = dict(row["update"])
            if row["sheet"]:
                fields["sheet"] = json.dumps({**_sheet(before), **row["sheet"]}, ensure_ascii=False)
            after = db.update_card(conn, adventure_id, row["target_id"], fields)
            edit_id = edit_log.record_card(conn, adventure_id, user, before, after)
            card_ids.append(row["target_id"])
        else:
            sim = state.load(db.get_adventure(conn, adventure_id) or {})
            actor = (sim.get(row["group"]) or {}).get(row["target_id"])
            if not isinstance(actor, dict):
                skipped.append(f"{row['label']} saiu da partida.")
                continue
            for field in row["fields"]:
                if field["key"] == "revive":
                    actor["dead"] = False
                    actor["down"] = False
                    if not (actor.get("hp") or 0):
                        actor["hp"] = 1
                elif field["key"] == "hp":
                    actor["hp"] = field["value"]
                else:
                    actor.setdefault("resources", {})[field["key"]] = field["value"]
            edit_id = edit_log.record_sim(conn, adventure_id, user, sim, label=f"Assistente: {row['text']}"[:200])
            db.set_sim_state(conn, adventure_id, sim)
        applied.append({"text": row["text"], "edit_id": edit_id})
    return {"applied": applied, "skipped": skipped, "card_ids": card_ids}
