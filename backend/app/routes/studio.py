"""Ferramentas do autor e do dono da aventura (Studio).

Montado em `app.main` com prefixo `/api`:

    GET    /api/adventures/{adventure_id}/edits
    POST   /api/adventures/{adventure_id}/edits/{edit_id}/undo

Só o dono da aventura (ou admin) vê e desfaz edições; só o dono do cenário (ou
admin) mexe nas ferramentas do mundo.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app import access, auth, db, edit_log
from app.errors import GameError
from app.users import is_admin

router = APIRouter()


def _managed_adventure(conn, adventure_id: str, username: str) -> dict:
    """Dono ou admin. Aventura legada sem dono continua editável por quem a vê."""
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure or adventure.get("source") == "character_studio" \
            or not db.can_access_adventure(conn, adventure, username):
        raise GameError.not_found(f"adventure {adventure_id} not found")
    if not (is_admin(username) or (adventure.get("owner") or "") in ("", username)):
        raise GameError(403, "forbidden", "only the owner can change this adventure")
    return adventure


def _managed_scenario(conn, scenario_id: str, username: str) -> dict:
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    if not access.can_manage(username, scenario.get("owner")):
        raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
    return scenario


def _publish(adventure_id: str, card_id: str | None = None) -> None:
    """Avisa a mesa depois do commit, como as rotas de card e do motor fazem."""
    from app import events
    if card_id:
        events.publish(adventure_id, "card_changed", {"card_id": card_id, "action": "updated"})
    else:
        events.publish(adventure_id, "sim_changed", {})


def _sim_view(conn, adventure_id: str, username: str) -> dict:
    """A mesma visão do motor que as rotas /sim devolvem, para o painel se atualizar."""
    from app.routes import sim as sim_routes
    return sim_routes._view(db.get_adventure(conn, adventure_id) or {}, username, conn)


# --- edições recentes --------------------------------------------------------

@router.get("/adventures/{adventure_id}/edits")
def get_edits(adventure_id: str, limit: int = Query(30, ge=1, le=100),
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Edições feitas pelos painéis do dono, da mais nova para a mais antiga."""
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return {"edits": edit_log.list_edits(conn, adventure_id, limit)}


@router.post("/adventures/{adventure_id}/edits/{edit_id}/undo")
def post_undo_edit(adventure_id: str, edit_id: str,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Desfaz uma edição sem desfazer turnos. 409 se o registro mudou de novo."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        _managed_adventure(conn, adventure_id, info.user)
        edit = edit_log.undo(conn, adventure_id, edit_id, info.user)
        edits = edit_log.list_edits(conn, adventure_id)
        sim = _sim_view(conn, adventure_id, info.user)
    _publish(adventure_id, edit["target_id"] if edit["target_kind"] == "card" else None)
    return {"edit": edit, "edits": edits, "sim": sim}
