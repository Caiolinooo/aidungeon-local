"""Refazer: o último turno desfeito volta, uma vez.

O desfazer guarda aqui, por aventura, as linhas de `actions` que removeu, a
foto lógica do estado de antes de desfazer (`canon.logical_view`) e a foto do
turno que ele consumiu. Refazer regrava tudo isso. O guardado só vale enquanto
a história continua exatamente como o desfazer a deixou: qualquer ação nova,
edição de ficha, compra ou mudança de regra invalida.
"""

from __future__ import annotations

import hashlib
import json

from app import canon, db
from app.errors import GameError

# Controles de tela e leitura mudam sozinhos (ponto de leitura, cena em foco):
# não contam como mudança da história.
_VOLATILE = ("ui_state", "ui_profile")


def _mark(conn, adventure_id: str) -> str:
    """Impressão do estado da história, sem o que é só de tela."""
    view = canon.logical_view(conn, adventure_id)
    adventure = dict(view.get("adventure") or {})
    for key in _VOLATILE:
        adventure.pop(key, None)
    payload = canon._dumps({**view, "adventure": adventure})
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _tail(conn, adventure_id: str) -> list[int]:
    row = conn.execute(
        "SELECT COUNT(*) AS c, MAX(id) AS last FROM actions WHERE adventure_id=?", (adventure_id,)).fetchone()
    return [int(row["c"] or 0), int(row["last"] or 0)]


def before_undo(conn, adventure_id: str, removed: list[dict]) -> dict:
    """Chamado antes de o desfazer mexer em qualquer coisa: o que será preciso para refazer."""
    ids = [int(action["id"]) for action in removed]
    marks = ",".join("?" for _ in ids)
    rows = [dict(row) for row in conn.execute(
        f"SELECT * FROM actions WHERE adventure_id=? AND id IN ({marks}) ORDER BY seq", (adventure_id, *ids))]
    canon_row = conn.execute(
        f"SELECT * FROM turn_canon WHERE adventure_id=? AND anchor_action_id IN ({marks})"
        " ORDER BY created_at DESC LIMIT 1", (adventure_id, *ids)).fetchone()
    return {
        "actions": rows,
        "state": canon.logical_view(conn, adventure_id),
        "turn_canon": dict(canon_row) if canon_row else None,
    }


def after_undo(conn, adventure_id: str, payload: dict, *, user: str = "") -> None:
    """Grava o guardado com a impressão do estado já desfeito. Substitui o anterior."""
    payload = {**payload, "mark": _mark(conn, adventure_id), "tail": _tail(conn, adventure_id)}
    conn.execute(
        "INSERT INTO redo_stash(adventure_id, payload, created_by, created_at) VALUES(?,?,?,?)"
        " ON CONFLICT(adventure_id) DO UPDATE SET payload=excluded.payload,"
        " created_by=excluded.created_by, created_at=excluded.created_at",
        (adventure_id, json.dumps(payload, ensure_ascii=False), user or "", db.utcnow()))


def clear(conn, adventure_id: str) -> None:
    conn.execute("DELETE FROM redo_stash WHERE adventure_id=?", (adventure_id,))


def _load(conn, adventure_id: str) -> dict | None:
    row = conn.execute("SELECT payload FROM redo_stash WHERE adventure_id=?", (adventure_id,)).fetchone()
    if row is None:
        return None
    try:
        payload = json.loads(row["payload"])
    except (TypeError, ValueError):
        return None
    return payload if isinstance(payload, dict) and payload.get("actions") else None


def _valid(conn, adventure_id: str, payload: dict | None) -> bool:
    if not payload:
        return False
    return payload.get("tail") == _tail(conn, adventure_id) and payload.get("mark") == _mark(conn, adventure_id)


def may_redo(conn, adventure: dict | None, user: str) -> bool:
    """Em mesa com mais gente, só o dono refaz."""
    if not adventure:
        return False
    if len(db.adventure_participants(conn, adventure)) > 1:
        return db.is_adventure_owner(adventure, user)
    return True


def available(conn, adventure_id: str) -> bool:
    return _valid(conn, adventure_id, _load(conn, adventure_id))


def apply(conn, adventure_id: str) -> list[dict] | None:
    """Regrava o turno desfeito. Devolve as ações que voltaram, na ordem.

    None quando não há o que refazer; o guardado vencido já sai da tabela."""
    payload = _load(conn, adventure_id)
    if not _valid(conn, adventure_id, payload):
        clear(conn, adventure_id)
        return None
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(actions)")}
    restored: list[int] = []
    for row in payload["actions"]:
        keys = [key for key in row if key in columns]
        conn.execute(
            f"INSERT INTO actions({', '.join(keys)}) VALUES({', '.join('?' for _ in keys)})",
            [row[key] for key in keys])
        restored.append(int(row["id"]))
    canon._apply(conn, adventure_id, payload["state"])
    snapshot = payload.get("turn_canon")
    if isinstance(snapshot, dict) and snapshot.get("generation_id"):
        conn.execute(
            "INSERT OR IGNORE INTO turn_canon(adventure_id, generation_id, anchor_action_id,"
            " snapshot_json, created_at) VALUES(?,?,?,?,?)",
            (adventure_id, snapshot["generation_id"], snapshot.get("anchor_action_id"),
             snapshot.get("snapshot_json") or "{}", snapshot.get("created_at") or db.utcnow()))
    clear(conn, adventure_id)
    db.touch_adventure(conn, adventure_id)
    wanted = set(restored)
    return [action for action in db.list_actions(conn, adventure_id) if action["id"] in wanted]


def status(adventure_id: str, user: str) -> dict:
    """Para o botão: existe turno para refazer e este usuário pode refazê-lo?"""
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure or not db.can_access_adventure(conn, adventure, user):
            raise GameError.not_found(f"adventure {adventure_id} not found")
        allowed = may_redo(conn, adventure, user)
        ready = available(conn, adventure_id)
        if not ready:
            clear(conn, adventure_id)
        return {"available": allowed and ready, "allowed": allowed}


def handle_redo(adventure_id: str, user: str) -> dict:
    """POST /redo: devolve o turno que o último desfazer tirou."""
    from app import choices_service, events as events_bus, game_engine
    if not game_engine.acquire_generation_lock(adventure_id):
        raise GameError.conflict("generation_in_progress", "Espere a narração terminar para refazer.")
    try:
        game_engine.stop_post_turn(adventure_id)
        with game_engine.appending(adventure_id) as conn:
            adventure = db.get_adventure(conn, adventure_id)
            if not adventure or not db.can_access_adventure(conn, adventure, user):
                raise GameError.not_found(f"adventure {adventure_id} not found")
            if not may_redo(conn, adventure, user):
                raise GameError(403, "forbidden", "Só o dono da mesa pode refazer.")
            restored = apply(conn, adventure_id)
            if restored:
                from app import jobs as image_jobs
                image_jobs.cancel_adventure_jobs(conn, adventure_id, "superseded by redo")
                choices_service.cancel(adventure_id)
                remaining = db.list_actions(conn, adventure_id)
                last = restored[-1]
                events_bus.record(
                    conn, adventure_id, "redo", {}, actor=user,
                    entity_id=str(last["id"]), turn_seq=last["seq"],
                )
    finally:
        game_engine.release_generation_lock(adventure_id)
    if not restored:
        # Fora da transação: a limpeza do guardado vencido já foi gravada.
        raise GameError.conflict("nothing_to_redo", "Não há turno desfeito para refazer.")
    return {
        "restored": restored,
        "last_action": remaining[-1] if remaining else None,
        "action_count": len(remaining),
    }
