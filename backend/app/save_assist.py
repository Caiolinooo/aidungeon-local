"""Assistente do dono dentro da partida: propõe mudanças em cards e no estado.

O dono escreve um pedido ("reviva o ferreiro", "dê 50 moedas à Marina",
"troque a voz do capitão", "crie uma loja no cais", "feche a missão do sino",
"ponha um farol no mapa"). O modelo devolve mudanças num vocabulário pequeno;
o servidor confere cada uma contra o save e devolve o antes e o depois. Nada é
gravado na proposta. O que o dono confirmar passa pelo log de edições, então
cada mudança pode ser desfeita sem desfazer turnos.

Tipos de mudança (`kind`):
- card, actor: cards, fichas e inventário;
- world: uma seção de `sim["world"]` (itens, lojas, encontros, morte, clima,
  instruções ao narrador...), conferida pelo validador do editor de mundo;
- quest, faction, event, arc, trigger, flag: o conteúdo vivo da aventura, pelas
  mesmas funções das rotas do painel;
- place, route: locais e rotas do mapa.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from typing import Any

from app import db, edit_log
from app.errors import GameError

MAX_CHANGES = 12
MAX_REQUEST_CHARS = 1200
SIM_KINDS = ("world", "quest", "faction", "event", "arc", "trigger", "flag")
MAP_KINDS = ("place", "route")
KINDS = ("card", "actor") + SIM_KINDS + MAP_KINDS
_OPS = ("add", "set", "remove")
_CHANGE_KEYS = ("kind", "card", "actor", "set", "add", "revive", "give", "take", "op", "section", "name",
                "value", "from", "to", "start")
CARD_FIELDS = ("title", "entry", "triggers", "pinned", "voice", "portrait_prompt")
SHEET_FIELDS = ("status", "personality", "speech", "goals", "notes", "sentiments")
STATUSES = ("alive", "dead", "missing", "injured")
_FIELD_NAMES = {
    "title": "título", "entry": "texto", "triggers": "gatilhos", "pinned": "fixado", "voice": "voz",
    "portrait_prompt": "retrato", "status": "estado", "personality": "personalidade", "speech": "jeito de falar",
    "goals": "objetivos", "notes": "notas", "sentiments": "sentimentos", "hp": "PV", "gold": "ouro",
    "description": "descrição", "rep": "reputação", "members": "membros", "name": "nome", "beats": "roteiro",
    "target_turns": "duração em turnos", "theme": "tema", "premise": "premissa", "conclusion": "conclusão",
    "secrets": "segredos", "secret": "segredo", "stages": "estágios", "progress": "progresso",
    "price": "preço", "value": "valor", "stock": "estoque", "category": "categoria", "weight": "peso",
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
Inventário de quem tem ficha de jogo: "give": [{"name": "item", "qty": 1}] e "take": [{"name": "item", "qty": 1}].
Mundo da aventura (seções listadas em "Mundo"): {"kind": "world", "section": "seção", "op": "add" | "set" | "remove", ...}.
- seção de lista (itens, lojas, encontros...): "add" com "set": {linha inteira, com name};
  "set" com "name": "nome exato" e "set": {campo: valor}; "remove" com "name".
- seção de objeto (death, survival, level_progression...): "set" com "set": {chave: valor}; chave de dentro
  se escreve com ponto ("respawn.local"); valor null apaga a chave.
- seção de texto (narrator, climate, scarcity...): "set" com "value": "texto"; "remove" volta ao padrão.
Missão: {"kind": "quest", "op": "add", "set": {"title", "description", "status"}};
"set" com "name": "título" e "set": {title, description, status, progress}; "remove" com "name".
Status de missão: hidden, planned, available, accepted, completed, failed.
Facção: {"kind": "faction", "op": "add", "set": {"name", "description", "rep"}}; "set" com "name" e
"set": {description, rep, members} ou "add": {"rep": quanto somar}; "remove" com "name".
Evento: {"kind": "event", "op": "add", "set": {"title", "beats", "target_turns"}}; "set" com "name" e
"set": {campos} ou "start": true para começar agora; "remove" com "name".
Arco: {"kind": "arc", "op": "add", "set": {"title", "premise", "conclusion", "secrets"}}; "set" com "name" e
"set": {campos, status: active | concluded | failed}; "remove" com "name".
Marca: {"kind": "flag", "op": "set", "name": "nome", "value": valor}; "remove" com "name".
Gatilho: {"kind": "trigger", "op": "add", "set": {"when": [...], "apply": [...]}}; "remove" com "name": "id".
Local no mapa: {"kind": "place", "op": "add", "name": "nome", "set": {"entry": "descrição"}, "from": "local vizinho"};
"remove" com "name". Texto de um local que já existe se muda como card.
Rota: {"kind": "route", "op": "add" | "remove", "from": "local", "to": "local"}.
Use só nomes que estão nas listas. Mude só o que o pedido pede.
Se o pedido não pede mudança, devolva "changes": [] e responda em "reply"."""


class _No(Exception):
    """A mudança não dá para fazer; a mensagem vai para o dono."""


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


def _world_lines(sim: dict) -> list[str]:
    """O mundo e o conteúdo vivo em poucas linhas, com os nomes que o modelo pode citar."""
    from app import world_edit
    from app.sim import quests, society, story, world
    table = world.raw(sim)
    lines = ["Mundo (seção: o que tem):"]
    for section in world_edit.sections():
        value = table.get(section)
        if value in (None, "", [], {}):
            continue
        kind = world_edit.shape(section)
        if kind == "list":
            key = world_edit.row_key(section)
            names = [str(row.get(key) or "") for row in value if isinstance(row, dict)] if isinstance(value, list) else []
            lines.append(f"- {section} (lista): " + "; ".join(name for name in names[:40] if name))
        else:
            lines.append(f"- {section} ({'texto' if kind == 'text' else 'objeto'}): {_shown(value)}")
    empty = [section for section in world_edit.sections() if table.get(section) in (None, "", [], {})]
    lines.append("Seções vazias que também existem: " + ", ".join(empty))
    rows = [row for row in quests.quests_of(sim) if isinstance(row, dict) and not row.get("personal")]
    lines.append("Missões: " + ("; ".join(f"{row.get('title')} ({row.get('status')})" for row in rows[:40]) or "nenhuma"))
    factions = [row for row in society.factions_of(sim).values() if isinstance(row, dict)]
    lines.append("Facções: " + ("; ".join(f"{row.get('name')} (reputação {row.get('rep') or 0})"
                                          for row in factions) or "nenhuma"))
    events = [row for row in story.events_of(sim).values() if isinstance(row, dict)]
    lines.append("Eventos: " + ("; ".join(f"{row.get('title')} ({row.get('status')})" for row in events) or "nenhum"))
    arcs = [row for row in story.arcs_of(sim).values() if isinstance(row, dict)]
    lines.append("Arcos: " + ("; ".join(f"{row.get('title')} ({row.get('status')})" for row in arcs) or "nenhum"))
    flags = story.flags_of(sim)
    if flags:
        lines.append("Marcas: " + "; ".join(f"{name}={_shown(value)}" for name, value in list(flags.items())[:40]))
    triggers = [str(row.get("id")) for row in quests.triggers_of(sim)
                if isinstance(row, dict) and not str(row.get("id") or "").startswith("mod:")]
    if triggers:
        lines.append("Gatilhos (id): " + ", ".join(triggers[:40]))
    return lines


def _map_lines(conn: sqlite3.Connection, adventure_id: str, cards: list[dict]) -> list[str]:
    from app import world_map
    places = {card["id"]: card.get("title") or "" for card in cards if (card.get("type") or "") == "location"}
    if not places:
        return ["Locais do mapa: nenhum"]
    current = world_map.current_location(conn, adventure_id)
    lines = ["Locais do mapa: " + "; ".join(list(places.values())[:60])]
    if current:
        lines.append(f"Local atual: {current.get('title')}")
    routes = [f"{places[row['from_card_id']]} ↔ {places[row['to_card_id']]}"
              for row in world_map._link_rows(conn, adventure_id)
              if row.get("from_card_id") in places and row.get("to_card_id") in places]
    if routes:
        lines.append("Rotas: " + "; ".join(routes[:60]))
    return lines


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
            if row.get("inventory"):
                lines[-1] += ", inventário: " + ", ".join(
                    f"{item.get('name')} x{item.get('qty') or 1}" for item in row["inventory"][:20]
                    if isinstance(item, dict))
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
    if isinstance(value, dict) or (isinstance(value, list) and any(isinstance(item, (dict, list)) for item in value)):
        text = json.dumps(value, ensure_ascii=False)
    elif isinstance(value, list):
        return ", ".join(str(item) for item in value) or "vazio"
    else:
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
    try:
        inventory, moved = _inventory_after(actor, raw)
    except _No as exc:
        return {"kind": "actor", "error": str(exc)}
    fields.extend(moved)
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
            "inventory": inventory,
            "text": f"{actor['name']}: " + "; ".join(f"{f['field']} {f['before']} → {f['after']}" for f in fields)}


def _inventory_after(actor: dict, raw: dict) -> tuple[list | None, list[dict]]:
    """(inventário depois de `give`/`take`, linhas de antes e depois). None sem mudança."""
    from app.sim import rules
    if not raw.get("give") and not raw.get("take"):
        return None, []
    inventory = rules._clean_inventory(copy.deepcopy(actor.get("inventory")) if isinstance(actor.get("inventory"), list) else [])
    fields = []
    for mode in ("give", "take"):
        rows = raw.get(mode)
        if rows in (None, []):
            continue
        if not isinstance(rows, list):
            raise _No(f"Valor inválido no inventário de {actor['name']}.")
        for item in rows:
            name = " ".join(str(item.get("name") or "").split())[:80] if isinstance(item, dict) else ""
            qty = _number(item.get("qty", 1)) if isinstance(item, dict) else None
            if not name or qty is None or not 1 <= qty <= 999:
                raise _No(f"Item inválido no inventário de {actor['name']}.")
            have = next((row for row in inventory if _fold(row["name"]) == _fold(name)), None)
            before = have["qty"] if have else 0
            if mode == "take" and not have:
                raise _No(f"{actor['name']} não tem “{name}”.")
            after = min(999, before + qty) if mode == "give" else max(0, before - qty)
            if have and after:
                have["qty"] = after
            elif have:
                inventory.remove(have)
            else:
                inventory.append({"name": name, "qty": after})
            fields.append({"field": f"inventário › {have['name'] if have else name}", "key": "inventory",
                           "before": str(before), "after": str(after)})
    if len(inventory) > 40:
        raise _No(f"O inventário de {actor['name']} está cheio.")
    return inventory, fields


# --- mundo e conteúdo vivo (estado do motor) ---------------------------------------

def _op(raw: dict) -> str:
    if raw.get("op") not in _OPS:
        raise _No("Diga o que fazer: op add, set ou remove.")
    return raw["op"]


def _values(raw: dict) -> dict:
    return dict(raw["set"]) if isinstance(raw.get("set"), dict) else {}


def _diffs(before: dict, after: dict) -> str:
    """'campo antes → depois; ...' do que mudou entre duas linhas."""
    parts = [f"{_FIELD_NAMES.get(key, key)} {_shown(before.get(key))} → {_shown(after.get(key))}"
             for key in list(before) + [key for key in after if key not in before]
             if json.dumps(before.get(key), sort_keys=True) != json.dumps(after.get(key), sort_keys=True)]
    return "; ".join(parts[:8])


def _named(rows: list, name: Any, keys: tuple[str, ...], what: str) -> dict:
    """A linha com esse nome (ou id). Aceita um pedaço do nome quando só uma combina."""
    want = _fold(name)
    rows = [row for row in rows if isinstance(row, dict)]
    exact = [row for row in rows if want and any(_fold(row.get(key)) == want for key in keys)]
    if len(exact) == 1:
        return exact[0]
    loose = [row for row in rows if want and want in _fold(row.get(keys[0]))]
    if not exact and len(loose) == 1:
        return loose[0]
    raise _No(f"Não achei {what} “{_shown(name)}”.")


def _only(values: dict, allowed: tuple[str, ...], what: str) -> None:
    for field in values:
        if field not in allowed:
            raise _No(f"Não sei mudar “{field}” {what}.")


def _world_change(raw: dict, sim: dict) -> str:
    from app import world_edit, world_schema
    from app.sim import world as sim_world
    section = raw.get("section")
    kind = world_edit.shape(section)
    if not kind:
        raise _No(f"Não conheço a seção “{_shown(section)}” do mundo.")
    label = world_schema.label(section)
    op, values = _op(raw), _values(raw)
    table = dict(sim_world.raw(sim))
    current = copy.deepcopy(table.get(section))
    if kind == "list":
        rows = current if isinstance(current, list) else []
        key = world_edit.row_key(section)
        if op == "add":
            row = dict(values)
            if not row.get(key) and isinstance(raw.get("name"), str):
                row[key] = raw["name"]
            if not isinstance(row.get(key), str) or not row[key].strip():
                raise _No(f"{label}: a linha nova precisa de nome.")
            if world_edit.find_row(rows, key, row[key]) >= 0:
                raise _No(f"{label}: já existe “{row[key]}”.")
            rows.append(row)
            extra = _diffs({}, {field: value for field, value in row.items() if field != key})
            text = f"{label}: adiciona “{row[key]}”" + (f" ({extra.replace(' vazio → ', ' ')})" if extra else "")
        else:
            index = world_edit.find_row(rows, key, raw.get("name"))
            if index < 0:
                raise _No(f"{label}: não achei “{_shown(raw.get('name'))}”.")
            before = rows[index]
            if op == "remove":
                del rows[index]
                text = f"{label}: remove “{before.get(key)}”"
            else:
                after = {field: value for field, value in {**before, **values}.items() if value is not None}
                changed = _diffs(before, after)
                if not values or not changed:
                    raise _No(f"{label} › {before.get(key)} já está assim.")
                rows[index] = after
                text = f"{label} › {before.get(key)}: {changed}"
        new: Any = rows
    elif kind == "dict":
        data = current if isinstance(current, dict) else {}
        before = copy.deepcopy(data)
        if op == "remove":
            values = {raw.get("name"): None}
        if not values:
            raise _No(f"{label}: diga qual chave mudar.")
        shown_before, shown_after = {}, {}
        try:
            for path, value in values.items():
                parts = world_edit.split_path(path)
                shown_before[path] = world_edit.get_path(before, parts)[1]
                if value is None:
                    world_edit.del_path(data, parts)
                else:
                    world_edit.set_path(data, parts, value)
                    shown_after[path] = value
        except ValueError as exc:
            raise _No(f"{label}: {exc}.") from exc
        changed = _diffs(shown_before, shown_after)
        if not changed:
            raise _No(f"{label} já está assim.")
        new, text = data, f"{label}: {changed}"
    elif op == "remove":
        if current in (None, ""):
            raise _No(f"{label} já está no padrão.")
        new, text = None, f"{label}: volta ao padrão (era {_shown(current)})"
    else:
        value = raw.get("value") if "value" in raw else values.get("text", values.get("value"))
        if not isinstance(value, str) or not value.strip():
            raise _No(f"{label}: precisa de um texto.")
        new = value
    if new is not None:
        new, errors = world_edit.check(section, new, table)
        if errors:
            raise _No("O mundo não aceita: " + "; ".join(errors[:3]))
        if kind == "text":
            if new == current:
                raise _No(f"{label} já está assim.")
            text = f"{label}: {_shown(current)} → {_shown(new)}"
        table[section] = new
    else:
        table.pop(section, None)
    if len(json.dumps(table, ensure_ascii=False)) > sim_world.MAX_CHARS:
        raise _No("O mundo passou do limite de tamanho.")
    sim["world"] = table
    if section == "shops" and op != "add" and isinstance(sim.get("shop_state"), dict):
        # A loja em jogo é uma cópia da linha do mundo: sai para nascer de novo da linha mudada.
        sim["shop_state"].pop(_fold(raw.get("name")), None)
    return text


def _quest_change(raw: dict, sim: dict) -> str:
    from app.sim import quests
    op, values = _op(raw), _values(raw)
    rows = [row for row in quests.quests_of(sim) if isinstance(row, dict) and not row.get("personal")]
    if op == "add":
        payload = {key: value for key, value in values.items() if key not in ("personal", "owner_user")}
        if not payload.get("title") and isinstance(raw.get("name"), str):
            payload["title"] = raw["name"]
        if any(_fold(row.get("title")) == _fold(payload.get("title")) for row in rows):
            raise _No(f"Já existe a missão “{_shown(payload.get('title'))}”.")
        quest = quests.create(sim, payload)
        return f"Missão nova: {quest['title']} ({quest['status']})"
    quest = _named(rows, raw.get("name"), ("title", "id"), "a missão")
    if op == "remove":
        quests.delete(sim, quest["id"])
        return f"Missão apagada: {quest['title']}"
    _only(values, ("title", "description", "stages", "progress_target", "status", "progress"), "numa missão")
    before = {**copy.deepcopy(quest), "progress": (quest.get("progress") or {}).get("value")}
    quests.update(sim, quest["id"], {key: value for key, value in values.items() if key != "progress"})
    if values.get("progress") is not None:
        quests.transition(sim, quest["id"], {"progress": values["progress"]})
    now = quests.find_quest(sim, quest["id"])
    changed = _diffs(before, {**now, "progress": (now.get("progress") or {}).get("value")})
    if not changed:
        raise _No(f"A missão {quest['title']} já está assim.")
    return f"Missão {quest['title']}: {changed}"


def _faction_change(raw: dict, sim: dict) -> str:
    from app.sim import society
    op, values = _op(raw), _values(raw)
    rows = society.factions_of(sim)
    fields = ("name", "description", "rep", "members", "secret")
    if op == "add":
        _only(values, fields + ("id",), "numa facção")
        payload = dict(values)
        if not payload.get("name") and isinstance(raw.get("name"), str):
            payload["name"] = raw["name"]
        faction = society.define_faction(sim, payload)
        return f"Facção nova: {faction['name']}"
    faction = _named(list(rows.values()), raw.get("name"), ("name", "id"), "a facção")
    if op == "remove":
        society.delete_faction(sim, faction["id"])
        return f"Facção apagada: {faction['name']}"
    _only(values, fields, "numa facção")
    before = dict(faction)
    if values:
        rows[faction["id"]] = society.normalize_faction(
            {**faction, **values, "id": faction["id"]}, set(rows) - {faction["id"]})
    delta = _number((raw.get("add") or {}).get("rep")) if isinstance(raw.get("add"), dict) else None
    if delta:
        society.adjust(sim, faction["id"], delta)
    changed = _diffs(before, rows[faction["id"]])
    if not changed:
        raise _No(f"A facção {faction['name']} já está assim.")
    return f"Facção {faction['name']}: {changed}"


def _event_change(raw: dict, sim: dict) -> str:
    from app.sim import story
    op, values = _op(raw), _values(raw)
    rows = story.events_of(sim)
    fields = ("title", "beats", "target_turns", "on_complete", "status")
    if op == "add":
        _only(values, fields + ("id",), "num evento")
        payload = dict(values)
        if not payload.get("title") and isinstance(raw.get("name"), str):
            payload["title"] = raw["name"]
        event = story.define_event(sim, payload)
        return f"Evento novo: {event['title']}"
    event = _named(list(rows.values()), raw.get("name"), ("title", "id"), "o evento")
    if op == "remove":
        story.delete_event(sim, event["id"])
        return f"Evento apagado: {event['title']}"
    _only(values, fields, "num evento")
    before = dict(event)
    if values:
        fresh = story.normalize_event({**event, **values, "id": event["id"]}, set(rows) - {event["id"]})
        # O andamento do evento fica: o pedido muda o texto, não zera a contagem.
        fresh.update({key: event.get(key) for key in ("turns_done", "last_turn")})
        rows[event["id"]] = fresh
    if raw.get("start") is True:
        story.start_event(sim, event["id"])
    changed = _diffs({key: before.get(key) for key in fields}, {key: rows[event["id"]].get(key) for key in fields})
    if not changed:
        raise _No(f"O evento {event['title']} já está assim.")
    return f"Evento {event['title']}: {changed}"


def _arc_change(raw: dict, sim: dict) -> str:
    from app.sim import story
    op, values = _op(raw), _values(raw)
    rows = story.arcs_of(sim)
    fields = ("title", "theme", "premise", "conclusion", "min_quests", "secrets", "status")
    if op == "add":
        _only(values, fields + ("id",), "num arco")
        payload = dict(values)
        if not payload.get("title") and isinstance(raw.get("name"), str):
            payload["title"] = raw["name"]
        arc = story.define_arc(sim, payload)
        return f"Arco novo: {arc['title']}"
    arc = _named(list(rows.values()), raw.get("name"), ("title", "id"), "o arco")
    if op == "remove":
        story.delete_arc(sim, arc["id"])
        return f"Arco apagado: {arc['title']}"
    _only(values, fields, "num arco")
    before = dict(arc)
    rest = {key: value for key, value in values.items() if key != "status"}
    if rest:
        fresh = story.normalize_arc({**arc, **rest, "id": arc["id"]}, set(rows) - {arc["id"]})
        fresh["revealed"] = [i for i in arc.get("revealed") or [] if isinstance(i, int) and i < len(fresh["secrets"])]
        rows[arc["id"]] = fresh
    if values.get("status"):
        story.set_arc_status(sim, arc["id"], values["status"])
    changed = _diffs({key: before.get(key) for key in fields}, {key: rows[arc["id"]].get(key) for key in fields})
    if not changed:
        raise _No(f"O arco {arc['title']} já está assim.")
    return f"Arco {arc['title']}: {changed}"


def _trigger_change(raw: dict, sim: dict) -> str:
    from app.sim import quests
    op = _op(raw)
    if op == "add":
        trigger = quests.add_trigger(sim, _values(raw))
        return f"Gatilho novo: {trigger['id']}"
    if op != "remove":
        raise _No("Gatilho se cria ou se apaga; para mudar, apague e crie de novo.")
    trigger = _named(quests.triggers_of(sim), raw.get("name"), ("id",), "o gatilho")
    if str(trigger.get("id") or "").startswith("mod:"):
        raise _No("Este gatilho é de um mod: desligue o mod para tirá-lo.")
    quests.delete_trigger(sim, trigger["id"])
    return f"Gatilho apagado: {trigger['id']}"


def _flag_change(raw: dict, sim: dict) -> str:
    from app.sim import story
    op = _op(raw)
    flags = story.flags_of(sim)
    name = " ".join(str(raw.get("name") or "").split())[:60]
    if not name:
        raise _No("A marca precisa de nome.")
    if op == "remove":
        if name not in flags:
            raise _No(f"Não achei a marca “{name}”.")
        return f"Marca apagada: {name} (era {_shown(flags.pop(name))})"
    value = raw.get("value") if "value" in raw else _values(raw).get("value")
    if value is None:
        raise _No(f"A marca {name} precisa de um valor.")
    before = flags.get(name)
    story.set_flag(sim, name, value)
    if name in flags and flags[name] == before and before is not None:
        raise _No(f"A marca {name} já está assim.")
    return f"Marca {name}: {_shown(before)} → {_shown(flags.get(name))}"


_SIM_STEPS = {"world": _world_change, "quest": _quest_change, "faction": _faction_change,
              "event": _event_change, "arc": _arc_change, "trigger": _trigger_change, "flag": _flag_change}


def _sim_step(raw: dict, sim: dict) -> str:
    """Faz a mudança em `sim` e devolve a frase para o dono. `_No` se não dá."""
    from app.sim import packs, progress, quests, state
    before = state.snapshot(sim)
    try:
        text = _SIM_STEPS[raw["kind"]](raw, sim)
    except quests.QuestError as exc:
        raise _No(exc.message) from exc
    except (TypeError, ValueError, AttributeError, KeyError) as exc:
        raise _No(f"Formato inválido ({exc}).") from exc
    # Como nas rotas do painel: missão concluída paga XP e libera a seguinte.
    pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
    progress.on_quests(sim, before, pack)
    return text


# --- mapa: locais e rotas ----------------------------------------------------------

def _place(ctx: dict, name: Any, *, real: bool = False) -> dict:
    """O local com esse nome; `{id: None}` se ele nasce nesta mesma proposta."""
    found = _find_card(ctx["places"], name)
    if found is not None:
        return found
    pending = ctx["pending"].get(_fold(name))
    if pending and not real:
        return {"id": None, "title": pending}
    raise _No(f"Não achei um local chamado “{_shown(name)}”.")


def _link_between(ctx: dict, a: dict, b: dict) -> dict | None:
    for link in ctx["links"]:
        if {link.get("from_card_id"), link.get("to_card_id")} == {a.get("id"), b.get("id")}:
            return link
    return None


def _place_change(raw: dict, ctx: dict) -> dict:
    op, values = _op(raw), _values(raw)
    if op == "set":
        # O texto de um local é o card dele.
        row = _card_change({"card": raw.get("name"), "set": values}, ctx["places"], ctx["voices"])
        return {**row, "kind": "card"}
    if op == "remove":
        card = _place(ctx, raw.get("name"), real=True)
        if ctx["current"] and ctx["current"].get("id") == card["id"]:
            raise _No(f"{card['title']} é o local atual da aventura: viaje para outro antes de apagar.")
        routes = sum(1 for link in ctx["links"] if card["id"] in (link.get("from_card_id"), link.get("to_card_id")))
        return {"kind": "place", "op": "remove", "target_id": card["id"], "label": card["title"],
                "text": f"Local apagado: {card['title']}" + (f" (e {routes} rota(s) do mapa)" if routes else "")}
    title = " ".join(str(raw.get("name") or values.get("title") or "").split())[:200]
    if not title:
        raise _No("O local novo precisa de nome.")
    if any(_fold(card.get("title")) == _fold(title) for card in ctx["places"]) or _fold(title) in ctx["pending"]:
        raise _No(f"Já existe um local chamado “{title}”.")
    entry = values.get("entry", "")
    triggers = values.get("triggers", [title])
    if not isinstance(entry, str) or not isinstance(triggers, list):
        raise _No(f"Valor inválido para o local {title}.")
    origin = _place(ctx, raw["from"]) if raw.get("from") else ctx["current"]
    ctx["pending"][_fold(title)] = title
    return {"kind": "place", "op": "add", "label": title,
            "data": {"title": title, "entry": entry.strip()[:8000],
                     "triggers": [str(item).strip()[:80] for item in triggers if str(item).strip()][:20],
                     "from": origin.get("title") if origin else "", "hidden": values.get("hidden") is True},
            "text": f"Local novo: {title}" + (f" (rota a partir de {origin['title']})" if origin else " (sem rota)")}


def _route_change(raw: dict, ctx: dict) -> dict:
    op, values = _op(raw), _values(raw)
    if op == "set":
        raise _No("Rota se cria ou se apaga.")
    a, b = _place(ctx, raw.get("from"), real=op == "remove"), _place(ctx, raw.get("to"), real=op == "remove")
    if _fold(a["title"]) == _fold(b["title"]):
        raise _No("A rota precisa ligar dois locais diferentes.")
    link = _link_between(ctx, a, b) if a.get("id") and b.get("id") else None
    two_way = values.get("bidirectional") is not False
    if op == "remove":
        if link is None:
            raise _No(f"Não há rota entre {a['title']} e {b['title']}.")
        return {"kind": "route", "op": "remove", "target_id": link["id"], "label": f"{a['title']} ↔ {b['title']}",
                "text": f"Rota apagada: {a['title']} ↔ {b['title']}"}
    if link is not None:
        raise _No(f"Já existe uma rota entre {a['title']} e {b['title']}.")
    for key, limit in (("travel_text", 500), ("travel_cost", 80)):
        if not isinstance(values.get(key, ""), str) or len(values.get(key, "")) > limit:
            raise _No("Texto de viagem inválido.")
    arrow = "↔" if two_way else "→"
    return {"kind": "route", "op": "add", "label": f"{a['title']} {arrow} {b['title']}",
            "data": {"from": a["title"], "to": b["title"], "travel_text": values.get("travel_text", ""),
                     "travel_cost": values.get("travel_cost", ""), "bidirectional": two_way,
                     "hidden": values.get("hidden") is True},
            "text": f"Rota nova: {a['title']} {arrow} {b['title']}"}


def _map_context(conn: sqlite3.Connection, adventure_id: str, cards: list[dict], voices: list[str]) -> dict:
    from app import world_map
    return {"places": [card for card in cards if (card.get("type") or "") == "location"],
            "links": world_map._link_rows(conn, adventure_id), "voices": voices, "pending": {},
            "current": world_map.current_location(conn, adventure_id)}


def resolve(conn: sqlite3.Connection, adventure: dict, changes: Any) -> list[dict]:
    """Cada mudança conferida: alvo achado, antes e depois, ou o motivo de não dar.

    Mudanças no estado do motor são conferidas em sequência numa cópia: a segunda
    já enxerga o que a primeira fez (um item novo e a loja que o vende).
    """
    cards, sim, voices = _context(conn, adventure)
    work = copy.deepcopy(sim)
    ctx = _map_context(conn, adventure["id"], cards, voices)
    out = []
    for raw in (changes if isinstance(changes, list) else [])[:MAX_CHANGES]:
        if not isinstance(raw, dict) or raw.get("kind") not in KINDS:
            out.append({"kind": "", "error": "Mudança em formato que não conheço."})
            continue
        kind = raw["kind"]
        if kind == "card":
            row = _card_change(raw, cards, voices)
        elif kind == "actor":
            row = _actor_change(raw, sim)
        elif kind in SIM_KINDS:
            trial = copy.deepcopy(work)
            try:
                row = {"kind": kind, "text": _sim_step(raw, trial), "raw": raw}
                work = trial
            except _No as exc:
                row = {"kind": kind, "error": str(exc)}
        else:
            try:
                row = (_place_change if kind == "place" else _route_change)(raw, ctx)
            except _No as exc:
                row = {"kind": kind, "error": str(exc)}
        row["change"] = {key: raw[key] for key in _CHANGE_KEYS if key in raw}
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
    brief = "\n".join([_brief(cards, sim, voices), *_world_lines(sim),
                       *_map_lines(conn, adventure["id"], cards)])[:14000]
    raw = assistant._chat_object(llm_cfg, _SYSTEM, f"{brief}\n\nPedido: {request}",
                                 max_tokens=1400, temperature=0.2, transport=transport)
    if not isinstance(raw, dict):
        raise GameError(502, "invalid_proposal", "A IA não devolveu uma proposta legível. Tente de novo.")
    rows = resolve(conn, adventure, raw.get("changes"))
    return {"reply": " ".join(str(raw.get("reply") or "").split())[:800],
            "changes": [_public(row) for row in rows],
            "ok": any("error" not in row for row in rows)}


def _apply_map(conn: sqlite3.Connection, adventure_id: str, row: dict, user: str) -> tuple[str | None, str]:
    """Grava uma mudança do mapa. Devolve (id da edição, id do card mexido ou '')."""
    from app import events, world_map
    label = f"Assistente: {row['text']}"[:200]
    places = {_fold(card.get("title")): card for card in db.list_cards(conn, adventure_id)
              if (card.get("type") or "") == "location"}
    data = row.get("data") or {}
    if row["kind"] == "place" and row["op"] == "add":
        card = db.insert_card(conn, adventure_id, type="location", title=data["title"], entry=data["entry"],
                              triggers=data["triggers"])
        origin = places.get(_fold(data["from"])) if data["from"] else None
        if origin:
            world_map.ensure_link(conn, adventure_id, origin["id"], card["id"], discovered=not data["hidden"])
        events.record(conn, adventure_id, "card_created", {"card_id": card["id"]}, actor=user, entity_id=card["id"])
        return edit_log.record_card_created(conn, adventure_id, user, card, label=label), card["id"]
    if row["kind"] == "place":
        deleted, edit_id = edit_log.delete_card(conn, adventure_id, row["target_id"], user, label=label)
        if not deleted:
            raise _No(f"{row['label']} não existe mais.")
        events.record(conn, adventure_id, "card_deleted", {"card_id": row["target_id"]}, actor=user,
                      entity_id=row["target_id"])
        return edit_id, row["target_id"]
    if row["op"] == "add":
        a, b = places.get(_fold(data["from"])), places.get(_fold(data["to"]))
        if not a or not b:
            raise _No(f"Um dos locais de {row['label']} não existe mais.")
        link = world_map.ensure_link(conn, adventure_id, a["id"], b["id"], travel_text=data["travel_text"],
                                     travel_cost=data["travel_cost"], bidirectional=data["bidirectional"],
                                     discovered=not data["hidden"])
        return edit_log.record_link(conn, adventure_id, user, link, created=True, label=label), ""
    link = conn.execute("SELECT * FROM location_links WHERE id=? AND adventure_id=?",
                        (row["target_id"], adventure_id)).fetchone()
    if link is None:
        raise _No(f"A rota {row['label']} não existe mais.")
    conn.execute("DELETE FROM location_links WHERE id=?", (row["target_id"],))
    return edit_log.record_link(conn, adventure_id, user, dict(link), created=False, label=label), ""


def apply(conn: sqlite3.Connection, adventure: dict, changes: Any, user: str) -> dict:
    """Aplica as mudanças confirmadas; cada uma vira uma linha no log de edições."""
    from app import events
    from app.sim import gear, packs, rules, state
    rows = resolve(conn, adventure, changes)
    if not rows or all("error" in row for row in rows):
        raise GameError(422, "nothing_to_apply",
                        next((row["error"] for row in rows if "error" in row), "Não há mudança para aplicar."))
    applied, skipped, card_ids = [], [], []
    adventure_id = adventure["id"]
    sim_touched = False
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
        elif row["kind"] in SIM_KINDS:
            # De novo sobre o estado de agora: a mudança anterior desta lista já está gravada.
            sim = state.load(db.get_adventure(conn, adventure_id) or {})
            try:
                text = _sim_step(row["raw"], sim)
            except _No as exc:
                skipped.append(str(exc))
                continue
            row["text"] = text
            edit_id = edit_log.record_sim(conn, adventure_id, user, sim, label=f"Assistente: {text}"[:200])
            db.set_sim_state(conn, adventure_id, sim)
            sim_touched = True
        elif row["kind"] in MAP_KINDS:
            try:
                edit_id, card_id = _apply_map(conn, adventure_id, row, user)
            except _No as exc:
                skipped.append(str(exc))
                continue
            if card_id:
                card_ids.append(card_id)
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
                elif field["key"] != "inventory":
                    actor.setdefault("resources", {})[field["key"]] = field["value"]
            if row.get("inventory") is not None:
                actor["inventory"] = rules._clean_inventory(row["inventory"])
                gear.refresh(sim, actor, packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None)
            edit_id = edit_log.record_sim(conn, adventure_id, user, sim, label=f"Assistente: {row['text']}"[:200])
            db.set_sim_state(conn, adventure_id, sim)
        applied.append({"text": row["text"], "edit_id": edit_id})
    if sim_touched:
        sim = state.load(db.get_adventure(conn, adventure_id) or {})
        events.record(conn, adventure_id, "quest_updated", {"quests": sim.get("quests") or {}}, actor=user)
    return {"applied": applied, "skipped": skipped, "card_ids": card_ids}
