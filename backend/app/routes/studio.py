"""Ferramentas do autor e do dono da aventura (Studio).

Montado em `app.main` com prefixo `/api`:

    GET    /api/adventures/{adventure_id}/edits
    POST   /api/adventures/{adventure_id}/edits/{edit_id}/undo
    POST   /api/adventures/{adventure_id}/sim/world/preview
    POST   /api/adventures/{adventure_id}/sim/world/update
    POST   /api/adventures/{adventure_id}/assistant
    POST   /api/adventures/{adventure_id}/assistant/apply
    GET    /api/scenarios/world/schema
    POST   /api/scenarios/{scenario_id}/world/assist
    POST   /api/scenarios/{scenario_id}/world/assist/apply
    GET    /api/scenarios/{scenario_id}/world/assist/log
    POST   /api/scenarios/{scenario_id}/world/assist/log/{entry_id}/undo
    GET    /api/scenarios/{scenario_id}/notes
    PUT    /api/scenarios/{scenario_id}/notes
    POST   /api/scenarios/{scenario_id}/check
    GET    /api/keys
    POST   /api/keys
    DELETE /api/keys/{key_id}
    POST   /api/scenarios/{scenario_id}/playtest
    GET    /api/scenarios/{scenario_id}/playtests
    DELETE /api/scenarios/{scenario_id}/playtests/{adventure_id}
    POST   /api/scenarios/{scenario_id}/playtests/{adventure_id}/run

Só o dono da aventura (ou admin) vê e desfaz edições; só o dono do cenário (ou
admin) mexe nas ferramentas do mundo.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app import access, auth, db, edit_log, playtest, save_assist, world_assist, world_schema, world_update
from app.deps import get_http_transport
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
    _publish(adventure_id, edit["target_id"] if edit["target_kind"].startswith("card") else None)
    return {"edit": edit, "edits": edits, "sim": sim}


# --- partida de teste ---------------------------------------------------------

class PlaytestBody(BaseModel):
    from_adventure_id: str | None = Field(default=None, max_length=64)
    level: int | None = Field(default=None, ge=1, le=100)
    quest_id: str | None = Field(default=None, max_length=80)


class PlaytestRunBody(BaseModel):
    turns: int | None = Field(default=None, ge=1, le=playtest.MAX_TURNS)
    script: list[str] = Field(default_factory=list, max_length=playtest.MAX_TURNS)


def _playtest_of(conn, scenario_id: str, adventure_id: str, username: str) -> dict:
    """A partida precisa ser de teste e deste cenário; campanha de verdade dá 404."""
    _managed_scenario(conn, scenario_id, username)
    adventure = db.get_adventure(conn, adventure_id)
    if not playtest.is_playtest(adventure) or (adventure.get("scenario_id") or "") != scenario_id:
        raise GameError.not_found(f"playtest {adventure_id} not found")
    if not (is_admin(username) or (adventure.get("owner") or "") in ("", username)):
        raise GameError.not_found(f"playtest {adventure_id} not found")
    return adventure


@router.post("/scenarios/{scenario_id}/playtest", status_code=201)
def post_playtest(scenario_id: str, body: PlaytestBody | None = None,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Partida de teste do rascunho, ou de uma cópia de um save com o mundo do rascunho."""
    body = body or PlaytestBody()
    source = (body.from_adventure_id or "").strip() or None
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        if source:
            _managed_adventure(conn, source, info.user)
    return playtest.create(scenario, info.user, from_adventure_id=source,
                           level=body.level, quest_id=(body.quest_id or "").strip() or None)


@router.get("/scenarios/{scenario_id}/playtests")
def get_playtests(scenario_id: str,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        return {"playtests": playtest.list_for_scenario(
            conn, scenario_id, info.user, admin=is_admin(info.user))}


@router.delete("/scenarios/{scenario_id}/playtests/{adventure_id}")
def delete_playtest(scenario_id: str, adventure_id: str,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _playtest_of(conn, scenario_id, adventure_id, info.user)
    return {"deleted": playtest.discard(adventure_id), "id": adventure_id}


@router.post("/scenarios/{scenario_id}/playtests/{adventure_id}/run", status_code=202)
def post_playtest_run(scenario_id: str, adventure_id: str, body: PlaytestRunBody | None = None,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Enfileira o testador automático; o relatório fica no resultado do job."""
    from app import jobs
    body = body or PlaytestRunBody()
    script = playtest.clean_script(body.script)
    with db.session() as conn:
        _playtest_of(conn, scenario_id, adventure_id, info.user)
        running = conn.execute(
            "SELECT 1 FROM jobs WHERE adventure_id=? AND type=? AND status IN ('pending','running')",
            (adventure_id, playtest.JOB_TYPE)).fetchone()
        if running:
            raise GameError.conflict("playtest_running", "Já há um teste automático rodando nesta partida.")
        job = jobs.enqueue(conn, playtest.JOB_TYPE, adventure_id, payload={
            "user": info.user, "turns": playtest.clean_turns(body.turns, script), "script": script,
        })
        return {"job": job, "playtest": playtest.view(conn, db.get_adventure(conn, adventure_id))}


# --- versão nova do mundo num save ---------------------------------------------

@router.post("/adventures/{adventure_id}/sim/world/preview")
def post_world_preview(adventure_id: str,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O que a versão atual do mundo de origem mudaria neste save. Não grava nada."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return world_update.preview(conn, adventure_id, info.user)


@router.post("/adventures/{adventure_id}/sim/world/update")
def post_world_update(adventure_id: str,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Aplica a versão atual do mundo; fica nas edições recentes e pode ser desfeita."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        _managed_adventure(conn, adventure_id, info.user)
        report = world_update.apply(conn, adventure_id, info.user)
        sim = _sim_view(conn, adventure_id, info.user)
    _publish(adventure_id)
    return {"update": report, "sim": sim}


# --- assistente que edita o mundo do cenário -------------------------------------

class WorldAssistBody(BaseModel):
    request: str = Field(min_length=1, max_length=world_assist.MAX_REQUEST_CHARS)
    history: list[dict] = Field(default_factory=list, max_length=40)


class WorldAssistApplyBody(BaseModel):
    patch: list[dict] = Field(min_length=1, max_length=world_assist.MAX_OPS)
    request: str = Field(default="", max_length=world_assist.MAX_REQUEST_CHARS)


def _llm_settings(conn) -> dict:
    from app import settings_store
    return settings_store.effective_llm_settings(conn)


@router.get("/scenarios/world/schema")
def get_world_schema(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Seções do JSON de mundo com campos, tipos, limites e ajuda, para o editor visual."""
    return world_schema.schema()


@router.post("/scenarios/{scenario_id}/world/assist")
def post_world_assist(scenario_id: str, body: WorldAssistBody,
                      info: auth.AuthInfo = Depends(auth.require_auth),
                      transport=Depends(get_http_transport)) -> dict:
    """Proposta de mudança no mundo: patch, resumo e validação. Não grava nada."""
    from app import llm_client
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        cfg = _llm_settings(conn)
    config = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    try:
        return world_assist.propose(cfg, config, body.request, body.history, transport)
    except llm_client.LlmError as exc:
        raise GameError(503, exc.code, exc.message) from exc


@router.post("/scenarios/{scenario_id}/world/assist/apply")
def post_world_assist_apply(scenario_id: str, body: WorldAssistApplyBody,
                            info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Aplica o patch que o autor confirmou e guarda o mundo de antes."""
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        out = world_assist.apply(conn, scenario, body.patch, info.user, body.request)
        out["entries"] = world_assist.entries(conn, db.get_scenario(conn, scenario_id))
        return out


@router.get("/scenarios/{scenario_id}/world/assist/log")
def get_world_assist_log(scenario_id: str,
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        return {"entries": world_assist.entries(conn, scenario)}


@router.post("/scenarios/{scenario_id}/world/assist/log/{entry_id}/undo")
def post_world_assist_undo(scenario_id: str, entry_id: str,
                           info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        out = world_assist.undo(conn, scenario, entry_id, info.user)
        out["entries"] = world_assist.entries(conn, db.get_scenario(conn, scenario_id))
        return out


# --- assistente do dono dentro da partida ------------------------------------------

class SaveAssistBody(BaseModel):
    request: str = Field(min_length=1, max_length=save_assist.MAX_REQUEST_CHARS)


class SaveAssistApplyBody(BaseModel):
    changes: list[dict] = Field(min_length=1, max_length=save_assist.MAX_CHANGES)


@router.post("/adventures/{adventure_id}/assistant")
def post_save_assist(adventure_id: str, body: SaveAssistBody,
                     info: auth.AuthInfo = Depends(auth.require_auth),
                     transport=Depends(get_http_transport)) -> dict:
    """O que o pedido mudaria em cards e fichas, com antes e depois. Não grava nada."""
    from app import llm_client
    with db.session() as conn:
        adventure = _managed_adventure(conn, adventure_id, info.user)
        cfg = _llm_settings(conn)
        try:
            return save_assist.propose(conn, adventure, body.request, cfg, transport)
        except llm_client.LlmError as exc:
            raise GameError(503, exc.code, exc.message) from exc


@router.post("/adventures/{adventure_id}/assistant/apply")
def post_save_assist_apply(adventure_id: str, body: SaveAssistApplyBody,
                           info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Aplica o que o dono confirmou; cada mudança fica nas edições recentes."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = _managed_adventure(conn, adventure_id, info.user)
        out = save_assist.apply(conn, adventure, body.changes, info.user)
        out["edits"] = edit_log.list_edits(conn, adventure_id)
        out["sim"] = _sim_view(conn, adventure_id, info.user)
    for card_id in out.pop("card_ids"):
        _publish(adventure_id, card_id)
    _publish(adventure_id)
    return out


# --- bloco de notas do autor -----------------------------------------------------
# Fica só nesta tabela: não entra no cenário devolvido pela API, na exportação,
# na publicação nem no que o narrador lê.

NOTES_MAX_CHARS = 20000


class NotesBody(BaseModel):
    notes: str = Field(default="", max_length=NOTES_MAX_CHARS)


def _notes(conn, scenario_id: str) -> dict:
    row = conn.execute("SELECT notes FROM scenarios WHERE id=?", (scenario_id,)).fetchone()
    return {"notes": (row["notes"] if row else "") or "", "max_chars": NOTES_MAX_CHARS}


@router.get("/scenarios/{scenario_id}/notes")
def get_scenario_notes(scenario_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        return _notes(conn, scenario_id)


@router.put("/scenarios/{scenario_id}/notes")
def put_scenario_notes(scenario_id: str, body: NotesBody,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        # Nota não é conteúdo: a data de alteração do cenário fica como está.
        conn.execute("UPDATE scenarios SET notes=? WHERE id=?", (body.notes, scenario_id))
        return _notes(conn, scenario_id)


# --- conferência por etapa -----------------------------------------------------------

class CheckBody(BaseModel):
    stage: str = "draft"


@router.post("/scenarios/{scenario_id}/check")
def post_scenario_check(scenario_id: str, body: CheckBody,
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Erros que bloqueiam nesta etapa (draft ou publish) e avisos."""
    from app import studio_checks
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
    return studio_checks.check_scenario(scenario, body.stage)


# --- chaves de API para ferramentas de autor ---------------------------------------
# Estas rotas ficam fora do alcance das próprias chaves: só a sessão cria e revoga.

class KeyBody(BaseModel):
    label: str = Field(default="", max_length=60)


@router.get("/keys")
def get_api_keys(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import api_keys
    with db.session() as conn:
        return {"keys": api_keys.list_for(conn, info.user), "paths": list(api_keys._PATHS)}


@router.post("/keys", status_code=201)
def post_api_key(body: KeyBody, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import api_keys
    with db.session() as conn:
        return api_keys.create(conn, info.user, body.label)


@router.delete("/keys/{key_id}")
def delete_api_key(key_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app import api_keys
    with db.session() as conn:
        api_keys.revoke(conn, info.user, key_id)
        return {"keys": api_keys.list_for(conn, info.user)}
