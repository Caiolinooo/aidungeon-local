"""Trazer um save para a versão atual do mundo de onde ele nasceu.

O mundo de uma aventura é uma cópia tirada na criação. Quando o autor publica
uma versão nova (ou muda o rascunho do cenário), o save não muda sozinho: o dono
vê o que entra, o que muda e o que sai, e só então aplica. A atualização passa
pelo log de edições, então dá para desfazer.

A prévia roda a atualização de verdade dentro de um savepoint e o desfaz: ela
nunca diverge do que o aplicar faz, mods reaplicados inclusive.
"""

from __future__ import annotations

import copy
import json
import sqlite3

from app import db, edit_log, world_schema
from app.errors import GameError

_MARK = "installed_from"


def _name(row, fallback: str = "") -> str:
    if isinstance(row, dict):
        return str(row.get("name") or row.get("title") or row.get("id") or fallback)
    return fallback


def source(conn: sqlite3.Connection, adventure: dict, viewer: str) -> dict | None:
    """De onde vem o mundo deste save: a publicação (com versão) ou o cenário."""
    from app.sim import state, world
    sim = state.load(adventure)
    mark = world.raw(sim).get(_MARK) if isinstance(world.raw(sim).get(_MARK), dict) else {}
    publication_id = adventure.get("publication_id") or ""
    if publication_id:
        from app import publications
        try:
            publication = publications.get_publication(conn, publication_id, viewer=viewer)
        except GameError:
            return None
        config = (publication.get("snapshot") or {}).get("world_config")
        current = mark.get("version") if mark.get("id") == publication_id else None
        return {
            "kind": "publication", "id": publication_id, "title": publication.get("title") or "",
            "version": int(publication.get("latest_version") or 0) or None,
            "current_version": current or adventure.get("publication_version"),
            "config": config if isinstance(config, dict) else {},
        }
    scenario_id = adventure.get("scenario_id") or ""
    scenario = db.get_scenario(conn, scenario_id) if scenario_id else None
    if not scenario:
        return None
    config = scenario.get("world_config")
    return {
        "kind": "scenario", "id": scenario_id, "title": scenario.get("title") or "",
        "version": None, "current_version": None,
        "config": config if isinstance(config, dict) else {},
    }


def _run(conn: sqlite3.Connection, adventure_id: str, src: dict) -> tuple[dict, dict]:
    """Instala o mundo da origem e reaplica os mods. Devolve (antes, depois)."""
    from app import mods
    from app.sim import quests, state, world
    adventure = db.get_adventure(conn, adventure_id) or {}
    before = json.loads(json.dumps(state.load(adventure), ensure_ascii=False))
    sim = copy.deepcopy(before)
    try:
        world.install(sim, src["config"])
    except quests.QuestError as exc:
        raise GameError(422, exc.code, f"O mundo novo não instala: {exc.message}") from exc
    if src["kind"] == "publication" and src.get("version"):
        sim["world"] = {**world.raw(sim), _MARK: {"kind": "publication", "id": src["id"],
                                                  "version": src["version"]}}
    db.set_sim_state(conn, adventure_id, sim)
    # O que os mods ligados sobrescrevem volta a valer por cima das tabelas novas.
    mods.rebuild_overrides(conn, adventure_id)
    mods.sync_adventure(conn, adventure_id)
    after = state.load(db.get_adventure(conn, adventure_id) or {})
    return before, json.loads(json.dumps(after, ensure_ascii=False))


def _table_changes(before: dict, after: dict) -> tuple[list, list, list]:
    from app.sim import world
    added, changed, removed = [], [], []
    for key in sorted(set(before) | set(after)):
        if key == _MARK:
            continue
        old, new = before.get(key), after.get(key)
        if old == new:
            continue
        label = world_schema.label(key)
        if key in world._LIST_SECTIONS and isinstance(old or [], list) and isinstance(new or [], list):
            old_rows = {_name(row).casefold(): row for row in old or [] if _name(row)}
            new_rows = {_name(row).casefold(): row for row in new or [] if _name(row)}
            for name, row in new_rows.items():
                if name not in old_rows:
                    added.append({"section": key, "label": label, "name": _name(row)})
                elif old_rows[name] != row:
                    changed.append({"section": key, "label": label, "name": _name(row)})
            for name, row in old_rows.items():
                if name not in new_rows:
                    removed.append({"section": key, "label": label, "name": _name(row)})
        elif old is None:
            added.append({"section": key, "label": label, "name": ""})
        elif new is None:
            removed.append({"section": key, "label": label, "name": ""})
        else:
            changed.append({"section": key, "label": label, "name": ""})
    return added, changed, removed


def _content_added(before: dict, after: dict) -> list[dict]:
    out = []
    for key in ("factions", "arcs", "events", "flags"):
        old = before.get(key) if isinstance(before.get(key), dict) else {}
        new = after.get(key) if isinstance(after.get(key), dict) else {}
        for ident, row in new.items():
            if ident not in old:
                out.append({"section": key, "label": world_schema.label(key), "name": _name(row, str(ident))})
    for key in ("quests", "triggers"):
        old_ids = {row.get("id") for row in before.get(key) or [] if isinstance(row, dict)}
        for row in after.get(key) or []:
            if isinstance(row, dict) and row.get("id") not in old_ids:
                out.append({"section": key, "label": world_schema.label(key), "name": _name(row)})
    return out


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _keeps(conn: sqlite3.Connection, adventure_id: str, before: dict, src: dict) -> list[str]:
    from app.sim import world
    lines = ["Personagens, inventário, cartas e a história já jogada."]
    quests = [row for row in before.get("quests") or [] if isinstance(row, dict)]
    if quests:
        lines.append(_plural(len(quests), "missão continua", "missões continuam") + " com o progresso de agora.")
    factions = before.get("factions") if isinstance(before.get("factions"), dict) else {}
    if factions:
        lines.append("A reputação com " + _plural(len(factions), "facção", "facções") + ".")
    fired = sum(1 for row in before.get("triggers") or [] if isinstance(row, dict) and row.get("applied"))
    if fired:
        lines.append(_plural(fired, "gatilho que já disparou não dispara", "gatilhos que já dispararam não disparam")
                     + " de novo.")
    own = sorted(key for key in world.raw(before) if key != _MARK and key not in (src.get("config") or {}))
    if own:
        lines.append("Seções que a versão nova não define ficam como estão: "
                     + ", ".join(world_schema.label(key) for key in own[:8]) + ".")
    try:
        mods_on = conn.execute("SELECT COUNT(*) AS c FROM adventure_mods WHERE adventure_id=? AND enabled=1",
                               (adventure_id,)).fetchone()["c"]
    except sqlite3.OperationalError:
        mods_on = 0
    if mods_on:
        lines.append(_plural(mods_on, "mod ligado é reaplicado", "mods ligados são reaplicados") + " por cima.")
    return lines


def _report(conn: sqlite3.Connection, adventure_id: str, src: dict, before: dict, after: dict) -> dict:
    from app.sim import world
    added, changed, removed = _table_changes(world.raw(before), world.raw(after))
    added.extend(_content_added(before, after))
    newer = bool(src.get("version")) and (src.get("current_version") or 0) < src["version"]
    return {
        "source": {key: src.get(key) for key in ("kind", "id", "title", "version", "current_version")},
        "added": added, "changed": changed, "removed": removed,
        "keeps": _keeps(conn, adventure_id, before, src),
        "available": bool(added or changed or removed or newer),
    }


def preview(conn: sqlite3.Connection, adventure_id: str, viewer: str) -> dict:
    adventure = db.get_adventure(conn, adventure_id) or {}
    src = source(conn, adventure, viewer)
    if src is None or not src["config"]:
        return {"source": None, "added": [], "changed": [], "removed": [], "keeps": [], "available": False}
    conn.execute("SAVEPOINT world_update_preview")
    try:
        before, after = _run(conn, adventure_id, src)
    finally:
        conn.execute("ROLLBACK TO world_update_preview")
        conn.execute("RELEASE world_update_preview")
    return _report(conn, adventure_id, src, before, after)


def apply(conn: sqlite3.Connection, adventure_id: str, user: str) -> dict:
    """Aplica e registra no log de edições. Sem nada a mudar, 409."""
    adventure = db.get_adventure(conn, adventure_id) or {}
    src = source(conn, adventure, user)
    if src is None or not src["config"]:
        raise GameError.conflict("no_world_source", "Este save não veio de um mundo que possa ser atualizado.")
    before, after = _run(conn, adventure_id, src)
    report = _report(conn, adventure_id, src, before, after)
    if before == after:
        raise GameError.conflict("world_up_to_date", "Este save já está na versão atual do mundo.")
    label = f"Mundo atualizado para a versão {src['version']}" if src.get("version") else "Mundo atualizado"
    report["edit_id"] = edit_log.record_sim(conn, adventure_id, user, after, label=label, kind="world",
                                            before=before)
    report["available"] = False
    return report
