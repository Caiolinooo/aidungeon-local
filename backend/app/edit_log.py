"""Log de edições feitas pelos painéis do dono, para desfazer uma sem desfazer turnos.

Cada edição de card (PATCH), cada card criado ou apagado, cada edição da ficha
de jogo e cada mudança de missão, gatilho, facção, arco, evento ou opção do
mundo feita pelas rotas do painel grava uma linha em `edit_log` com o valor de
antes e o de depois só do que mudou. Desfazer devolve o de antes, e recusa se o
registro já mudou de novo: a edição mais recente tem de sair primeiro.

Formato de `before_json`/`after_json`:
- card: `{campo: valor}` dos campos que mudaram;
- card_created: depois = campos do card; desfazer apaga o card, e esse apagar
  vira outra linha do log (dá para trazer o card de volta);
- card_deleted: antes = o card e tudo o que sumiu junto (`mods._card_snapshot`);
- link_created / link_deleted: a linha de `location_links` (rota do mapa);
- estado do motor: `[{"path": [...], "value": v, "missing": bool, "index": n}]`.
  Um segmento `{"id": x}` é o item daquele id numa lista (missões, gatilhos);
  `{"name": x}` é a linha com aquele nome numa tabela do mundo (itens, lojas).

As rotas chamam um helper cada (`record_card`, `record_sim`); nada aqui muda o
que elas respondem. Falha ao gravar o log não barra a edição.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from app import db
from app.errors import GameError

log = logging.getLogger("aidungeon.edit_log")

CARD_FIELDS = ("title", "type", "triggers", "entry", "pinned", "use_for_character_creation",
               "portrait_prompt", "voice", "vrm_id", "sheet", "player_username")
_CARD_NAMES = {
    "title": "título", "type": "tipo", "triggers": "gatilhos", "entry": "texto", "pinned": "fixado",
    "use_for_character_creation": "uso na criação de personagem", "portrait_prompt": "prompt do retrato",
    "voice": "voz", "vrm_id": "avatar", "sheet": "ficha", "player_username": "jogador",
}
# Chave de topo do estado -> (tipo do alvo, nome na tela).
_KINDS = {
    "quests": ("quest", "Missão"), "triggers": ("trigger", "Gatilho"), "factions": ("faction", "Facção"),
    "arcs": ("arc", "Arco"), "events": ("event", "Evento"), "world": ("world", "Mundo"),
    "mode": ("sim", "Modo de jogo"), "flags": ("sim", "Marca"), "actors": ("actor", "Personagem"),
}
# Tipos de alvo que moram em tabelas, não no estado do motor.
_ROW_KINDS = ("card", "card_created", "card_deleted", "link_created", "link_deleted")
_ACTOR_NAMES = {
    "hp": "PV", "hp_max": "PV máximo", "gold": "ouro", "level": "nível", "xp": "XP",
    "abilities": "atributos", "skills": "perícias", "proficient": "proficiências",
    "inventory": "inventário", "resources": "recursos", "mods": "bônus",
}
# Mudam sozinhas a cada gravação e não são edição de ninguém.
_NOISE = ("rng", "seq", "updated_at")
_MISSING = object()
_MAX_ROWS = 400
REFUSED = "Este registro mudou de novo depois desta edição. Desfaça primeiro a edição mais recente."


def _same(a: Any, b: Any) -> bool:
    return json.dumps(a, sort_keys=True, ensure_ascii=False) == json.dumps(b, sort_keys=True, ensure_ascii=False)


def _insert(conn: sqlite3.Connection, adventure_id: str, actor: str, kind: str, target_id: str,
            label: str, before: Any, after: Any) -> str:
    edit_id = db.new_id()
    conn.execute(
        "INSERT INTO edit_log(id, adventure_id, actor, target_kind, target_id, label, before_json,"
        " after_json, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
        (edit_id, adventure_id, actor or "", kind, target_id or "", label[:300],
         json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), db.utcnow()))
    # O log não cresce sem fim: ficam as edições mais novas de cada aventura.
    conn.execute(
        "DELETE FROM edit_log WHERE adventure_id=? AND id NOT IN ("
        "SELECT id FROM edit_log WHERE adventure_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?)",
        (adventure_id, adventure_id, _MAX_ROWS))
    return edit_id


# --- cards -----------------------------------------------------------------

def record_card(conn: sqlite3.Connection, adventure_id: str, actor: str,
                before: dict | None, after: dict | None) -> str | None:
    """Uma linha com os campos do card que o PATCH mudou. Sem mudança, nada."""
    try:
        if not before or not after:
            return None
        changed = [field for field in CARD_FIELDS if not _same(before.get(field), after.get(field))]
        if not changed:
            return None
        return _insert(conn, adventure_id, actor, "card", after.get("id") or before.get("id") or "",
                       f"Card alterado: {after.get('title') or before.get('title') or 'sem título'}",
                       {field: before.get(field) for field in changed},
                       {field: after.get(field) for field in changed})
    except Exception as exc:  # o log nunca derruba a edição
        log.warning("edit log (card) skipped on %s: %s", adventure_id, exc)
        return None


def _card_blocked(conn: sqlite3.Connection, adventure_id: str, row: sqlite3.Row) -> str:
    card = db.get_card(conn, adventure_id, row["target_id"])
    if card is None:
        return "O card não existe mais."
    after = db._loads(row["after_json"], {})
    if any(not _same(card.get(field), value) for field, value in after.items()):
        return REFUSED
    return ""


def record_card_created(conn: sqlite3.Connection, adventure_id: str, actor: str, card: dict | None,
                        *, label: str | None = None) -> str | None:
    """Card novo. Desfazer apaga o card (e esse apagar também fica no log)."""
    try:
        if not card or not card.get("id"):
            return None
        return _insert(conn, adventure_id, actor, "card_created", card["id"],
                       label or f"Card criado: {card.get('title') or 'sem título'}",
                       None, {field: card.get(field) for field in CARD_FIELDS})
    except Exception as exc:  # o log nunca derruba a edição
        log.warning("edit log (card created) skipped on %s: %s", adventure_id, exc)
        return None


def delete_card(conn: sqlite3.Connection, adventure_id: str, card_id: str, actor: str,
                *, label: str | None = None) -> tuple[bool, str | None]:
    """Apaga o card guardando ele e o que some junto (rotas, memórias, posição).

    Devolve (apagou?, id da edição). Sem conseguir guardar, apaga do mesmo jeito.
    """
    snapshot = None
    try:
        from app import mods
        snapshot = mods._card_snapshot(conn, adventure_id, card_id)
    except Exception as exc:
        log.warning("edit log (card deleted) snapshot failed on %s: %s", adventure_id, exc)
    if not db.delete_card(conn, adventure_id, card_id):
        return False, None
    if snapshot is None:
        return True, None
    try:
        title = (snapshot.get("card") or {}).get("title") or "sem título"
        return True, _insert(conn, adventure_id, actor, "card_deleted", card_id,
                             label or f"Card apagado: {title}", snapshot, None)
    except Exception as exc:
        log.warning("edit log (card deleted) skipped on %s: %s", adventure_id, exc)
        return True, None


def _created_blocked(conn: sqlite3.Connection, adventure_id: str, row: sqlite3.Row) -> str:
    return "" if db.get_card(conn, adventure_id, row["target_id"]) else "O card não existe mais."


def _deleted_blocked(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
    if conn.execute("SELECT 1 FROM story_cards WHERE id=?", (row["target_id"],)).fetchone():
        return "O card já existe de novo."
    return ""


# --- rotas do mapa -------------------------------------------------------------

def record_link(conn: sqlite3.Connection, adventure_id: str, actor: str, link: dict | None,
                *, created: bool, label: str) -> str | None:
    """Rota criada (`created`) ou apagada. `link` é a linha de `location_links`."""
    try:
        if not link or not link.get("id"):
            return None
        row = {key: link[key] for key in link.keys()}
        return _insert(conn, adventure_id, actor, "link_created" if created else "link_deleted",
                       row["id"], label, None if created else row, row if created else None)
    except Exception as exc:
        log.warning("edit log (link) skipped on %s: %s", adventure_id, exc)
        return None


def _link_blocked(conn: sqlite3.Connection, adventure_id: str, row: sqlite3.Row) -> str:
    if row["target_kind"] == "link_created":
        found = conn.execute("SELECT 1 FROM location_links WHERE id=? AND adventure_id=?",
                             (row["target_id"], adventure_id)).fetchone()
        return "" if found else "A rota não existe mais."
    link = db._loads(row["before_json"], {})
    ends = [link.get("from_card_id"), link.get("to_card_id")]
    if any(db.get_card(conn, adventure_id, str(card_id or "")) is None for card_id in ends):
        return "Um dos locais desta rota não existe mais."
    if conn.execute("SELECT 1 FROM location_links WHERE adventure_id=? AND (id=? OR "
                    "(from_card_id=? AND to_card_id=?))", (adventure_id, row["target_id"], *ends)).fetchone():
        return "A rota já existe de novo."
    return ""


def _row_blocked(conn: sqlite3.Connection, adventure_id: str, row: sqlite3.Row) -> str:
    kind = row["target_kind"]
    if kind == "card":
        return _card_blocked(conn, adventure_id, row)
    if kind == "card_created":
        return _created_blocked(conn, adventure_id, row)
    if kind == "card_deleted":
        return _deleted_blocked(conn, row)
    return _link_blocked(conn, adventure_id, row)


# --- estado do motor ---------------------------------------------------------

def _by_key(rows: Any) -> tuple[str, dict] | None:
    """(campo, {valor: (índice, item)}) quando a lista é de objetos com chave única.

    A chave é `id` (missões, gatilhos); sem id em todas as linhas, `name` (tabelas
    do mundo: itens, lojas, encontros). Lista vazia serve para qualquer das duas.
    """
    if not isinstance(rows, list):
        return None
    if not rows:
        return "", {}
    for field in ("id", "name"):
        out: dict = {}
        for index, row in enumerate(rows):
            value = row.get(field) if isinstance(row, dict) else None
            if not isinstance(value, (str, int)) or isinstance(value, bool) or value in out \
                    or (field == "name" and not value):
                break
            out[value] = (index, row)
        else:
            return field, out
    return None


def _segment(segment: dict) -> tuple[str, Any]:
    """(campo, valor) de um segmento de caminho que aponta um item de lista."""
    field = "id" if "id" in segment else next(iter(segment), "id")
    return field, segment.get(field)


def _diff(before: Any, after: Any, path: list, depth: int, out: list) -> None:
    if _same(before, after):
        return
    if depth > 0 and isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(set(before) | set(after), key=str):
            if not path and key in _NOISE:
                continue
            old_value, new_value = before.get(key, _MISSING), after.get(key, _MISSING)
            # Contêiner que nasce ou some junto com o primeiro/último item: o que
            # mudou é o item, não a tabela inteira.
            other = new_value if old_value is _MISSING else old_value
            nested = not path and ((isinstance(other, dict) and other) or (_by_key(other) or ("", {}))[1])
            if old_value is _MISSING and nested:
                old_value = {} if isinstance(other, dict) else []
            elif new_value is _MISSING and nested:
                new_value = {} if isinstance(other, dict) else []
            if old_value is _MISSING or new_value is _MISSING:
                out.append((path + [key], old_value, new_value, None))
            else:
                _diff(old_value, new_value, path + [key], depth - 1, out)
        return
    old_key, new_key = _by_key(before), _by_key(after)
    if old_key is not None and new_key is not None and (old_key[1] or new_key[1]) \
            and (not old_key[0] or not new_key[0] or old_key[0] == new_key[0]):
        field, old, new = old_key[0] or new_key[0], old_key[1], new_key[1]
        for key in list(old) + [key for key in new if key not in old]:
            if key not in new:
                out.append((path + [{field: key}], old[key][1], _MISSING, old[key][0]))
            elif key not in old:
                out.append((path + [{field: key}], _MISSING, new[key][1], new[key][0]))
            elif not _same(old[key][1], new[key][1]):
                out.append((path + [{field: key}], old[key][1], new[key][1], old[key][0]))
        return
    out.append((path, before, after, None))


def _name(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("title", "name", "id"):
            if isinstance(value.get(key), (str, int)) and str(value[key]).strip():
                return str(value[key])
    return ""


def _label(changes: list, before_root: dict, after_root: dict) -> tuple[str, str, str]:
    """(tipo do alvo, id do alvo, frase) a partir da mudança mais significativa."""
    def weight(change) -> int:
        top = change[0][0]
        return 0 if top in ("quests", "triggers", "factions", "arcs", "events") else 1 if top == "world" else 2

    path, before, after, _index = sorted(changes, key=weight)[0]
    top = path[0]
    kind, noun = _KINDS.get(top, ("sim", str(top)))
    target = path[1] if len(path) > 1 else ""
    target_id = str(_segment(target)[1] if isinstance(target, dict) else target)
    record = _resolve(after_root, path[:2])[2]
    if record is _MISSING:
        record = _resolve(before_root, path[:2])[2]
    name = _name(record) or _name(after if after is not _MISSING else before) or target_id
    whole = len(path) <= 2
    verb = "criado" if whole and before is _MISSING else "apagado" if whole and after is _MISSING else "alterado"
    if noun.endswith("ão") or noun.endswith("a"):
        verb = verb[:-1] + "a"
    if top == "mode":
        return kind, "mode", f"Modo de jogo: {before if before is not _MISSING else '—'} → {after}"
    return kind, target_id, f"{noun} {verb}: {name}" if name else f"{noun} {verb}"


def _encode(changes: list, side: int) -> list[dict]:
    rows = []
    for change in changes:
        value = change[side]
        row = {"path": change[0], "missing": value is _MISSING, "value": None if value is _MISSING else value}
        if change[3] is not None:
            row["index"] = change[3]
        rows.append(row)
    return rows


def record_sim(conn: sqlite3.Connection, adventure_id: str, actor: str, sim_after: dict,
               *, label: str | None = None, kind: str | None = None,
               before: dict | None = None, depth: int = 3) -> str | None:
    """Compara o estado que está no banco com o que vai ser gravado e loga a diferença.

    Chame logo antes de `db.set_sim_state`: o "antes" é lido do banco. Operação em
    vários passos (que já gravou no meio) passa o próprio `before`. `depth` é até
    onde a diferença desce: 4 separa cada campo de uma ficha de jogo.
    """
    try:
        if before is None:
            row = conn.execute("SELECT sim_state FROM adventures WHERE id=?", (adventure_id,)).fetchone()
            if row is None:
                return None
            # O mesmo carregador dos dois lados: chave que `state.load` completa com o
            # padrão vazio não vira edição.
            before = _loaded(row["sim_state"])
        else:
            before = _loaded(json.dumps(before, ensure_ascii=False))
        after = json.loads(json.dumps(sim_after if isinstance(sim_after, dict) else {}, ensure_ascii=False))
        changes: list = []
        _diff(before, after, [], depth, changes)
        if not changes:
            return None
        auto_kind, target_id, auto_label = _label(changes, before, after)
        return _insert(conn, adventure_id, actor, kind or auto_kind, target_id, label or auto_label,
                       _encode(changes, 1), _encode(changes, 2))
    except Exception as exc:  # o log nunca derruba a edição
        log.warning("edit log (sim) skipped on %s: %s", adventure_id, exc)
        return None


def _resolve(sim: dict, path: list) -> tuple[Any, Any, Any]:
    """(contêiner, chave ou índice, valor atual ou _MISSING) do caminho."""
    node: Any = sim
    for depth, segment in enumerate(path):
        last = depth == len(path) - 1
        if isinstance(segment, dict):
            if not isinstance(node, list):
                return None, None, _MISSING
            field, wanted = _segment(segment)
            index = next((i for i, item in enumerate(node)
                          if isinstance(item, dict) and item.get(field) == wanted), None)
            if last:
                return node, index, _MISSING if index is None else node[index]
            if index is None:
                return None, None, _MISSING
            node = node[index]
        else:
            if not isinstance(node, dict):
                return None, None, _MISSING
            if last:
                return node, segment, node.get(segment, _MISSING)
            if segment not in node:
                return None, None, _MISSING
            node = node[segment]
    return None, None, _MISSING


def _sim_blocked(sim: dict, after: list[dict]) -> str:
    for change in after:
        _container, _key, current = _resolve(sim, change["path"])
        if change.get("missing"):
            if current is not _MISSING:
                return REFUSED
        elif current is _MISSING or not _same(current, change.get("value")):
            return REFUSED
    return ""


def _restore_sim(sim: dict, before: list[dict]) -> None:
    for change in before:
        path = change["path"]
        # O contêiner pode ter sumido junto (ex.: a única facção): recria o caminho.
        node: Any = sim
        for depth, segment in enumerate(path[:-1]):
            if isinstance(segment, dict) or not isinstance(node, dict):
                break
            node = node.setdefault(segment, [] if isinstance(path[depth + 1], dict) else {})
        container, key, _current = _resolve(sim, path)
        if container is None:
            continue
        if isinstance(container, list):
            if change.get("missing"):
                if key is not None:
                    del container[key]
            elif key is not None:
                container[key] = change["value"]
            else:
                at = change.get("index")
                container.insert(min(at, len(container)) if isinstance(at, int) else len(container),
                                 change["value"])
        elif change.get("missing"):
            container.pop(key, None)
        else:
            container[key] = change["value"]


# --- leitura e desfazer -----------------------------------------------------

def _fields(row: sqlite3.Row) -> list[str]:
    if row["target_kind"] in _ROW_KINDS and row["target_kind"] != "card":
        return []
    before = db._loads(row["before_json"], None)
    if isinstance(before, dict):
        return [_CARD_NAMES.get(field, field) for field in before]
    names = []
    for change in before if isinstance(before, list) else []:
        parts = [str(_segment(seg)[1] if isinstance(seg, dict) else seg) for seg in change.get("path") or []]
        if parts[:1] == ["actors"] and len(parts) > 2:
            # Ficha de jogo: o nome do campo, não o caminho dentro do estado.
            name = " › ".join(_ACTOR_NAMES.get(part, part) for part in parts[2:4])
            if parts[2] == "resources" and len(parts) > 3:
                name = _ACTOR_NAMES.get(parts[3], parts[3])
        else:
            name = " › ".join(parts[:3])
        if name not in names:
            names.append(name)
    return names[:8]


def _view(conn: sqlite3.Connection, row: sqlite3.Row, sim: dict | None) -> dict:
    blocked = ""
    if not row["undone_at"]:
        if row["target_kind"] in _ROW_KINDS:
            blocked = _row_blocked(conn, row["adventure_id"], row)
        else:
            blocked = _sim_blocked(sim or {}, db._loads(row["after_json"], []))
    return {
        "id": row["id"], "actor": row["actor"] or "", "target_kind": row["target_kind"],
        "target_id": row["target_id"] or "", "label": row["label"] or "", "fields": _fields(row),
        "created_at": row["created_at"], "undone_at": row["undone_at"],
        "can_undo": not row["undone_at"] and not blocked, "blocked": blocked,
    }


def _loaded(raw: Any) -> dict:
    from app.sim import state as sim_state
    parsed = db._loads(raw, {})
    return sim_state.load({"sim_state": parsed if isinstance(parsed, dict) else {}})


def _sim_of(conn: sqlite3.Connection, adventure_id: str) -> dict:
    row = conn.execute("SELECT sim_state FROM adventures WHERE id=?", (adventure_id,)).fetchone()
    return _loaded(row["sim_state"] if row else None)


def list_edits(conn: sqlite3.Connection, adventure_id: str, limit: int = 30) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM edit_log WHERE adventure_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (adventure_id, max(1, min(100, int(limit))))).fetchall()
    sim = _sim_of(conn, adventure_id) if any(row["target_kind"] not in _ROW_KINDS for row in rows) else None
    return [_view(conn, row, sim) for row in rows]


def undo(conn: sqlite3.Connection, adventure_id: str, edit_id: str, actor: str = "") -> dict:
    """Devolve o valor de antes. 409 se o registro mudou de novo desde a edição."""
    row = conn.execute("SELECT * FROM edit_log WHERE id=? AND adventure_id=?",
                       (edit_id, adventure_id)).fetchone()
    if row is None:
        raise GameError.not_found("Edição não encontrada.")
    if row["undone_at"]:
        raise GameError(409, "already_undone", "Esta edição já foi desfeita.")
    before = db._loads(row["before_json"], None)
    after = db._loads(row["after_json"], None)
    if row["target_kind"] in _ROW_KINDS:
        from app import events
        kind, target = row["target_kind"], row["target_id"]
        blocked = _row_blocked(conn, adventure_id, row)
        if blocked:
            raise GameError(409, "edit_superseded", blocked)
        if kind == "card":
            db.update_card(conn, adventure_id, target, dict(before or {}))
            events.record(conn, adventure_id, "card_updated", {"card_id": target}, actor=actor, entity_id=target)
        elif kind == "card_created":
            # Sai como um apagar comum: fica no log e pode voltar.
            delete_card(conn, adventure_id, target, actor)
            events.record(conn, adventure_id, "card_deleted", {"card_id": target}, actor=actor, entity_id=target)
        elif kind == "card_deleted":
            from app import mods
            if not mods._restore_card(conn, adventure_id, before if isinstance(before, dict) else {}):
                raise GameError(409, "edit_superseded", "O card já existe de novo.")
            events.record(conn, adventure_id, "card_created", {"card_id": target}, actor=actor, entity_id=target)
        elif kind == "link_created":
            conn.execute("DELETE FROM location_links WHERE id=? AND adventure_id=?", (target, adventure_id))
        else:
            from app import mods
            mods._insert_row(conn, "location_links", {**(before or {}), "adventure_id": adventure_id})
    else:
        sim = _sim_of(conn, adventure_id)
        blocked = _sim_blocked(sim, after if isinstance(after, list) else [])
        if blocked:
            raise GameError(409, "edit_superseded", blocked)
        _restore_sim(sim, before if isinstance(before, list) else [])
        db.set_sim_state(conn, adventure_id, sim)
        if row["target_kind"] == "world":
            # Trocar o mundo mexe no que os mods sobrescreveram: refaz por cima do que voltou.
            from app import mods
            mods.rebuild_overrides(conn, adventure_id)
            mods.sync_adventure(conn, adventure_id)
        from app import events
        events.record(conn, adventure_id, "quest_updated", {"quests": sim.get("quests") or {}}, actor=actor)
    conn.execute("UPDATE edit_log SET undone_at=? WHERE id=?", (db.utcnow(), edit_id))
    fresh = conn.execute("SELECT * FROM edit_log WHERE id=?", (edit_id,)).fetchone()
    return _view(conn, fresh, None)
