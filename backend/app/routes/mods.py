"""Catálogo de mods e aplicação por aventura.

O owner monta este router em `app.main`:

    app.include_router(mods_routes.router, prefix="/api", tags=["mods"],
                       dependencies=_protected)

Rotas:

    POST   /api/mods
    POST   /api/mods/generate
    GET    /api/mods/voyage/search
    POST   /api/mods/voyage/refresh
    POST   /api/mods/voyage/import
    GET    /api/voyage/key
    PUT    /api/voyage/key
    GET    /api/mods?q=
    GET    /api/mods/{mod_id}/targets
    PATCH  /api/mods/{mod_id}
    GET    /api/mods/{mod_id}
    DELETE /api/mods/{mod_id}
    POST   /api/mods/{mod_id}/duplicate
    POST   /api/mods/{mod_id}/versions
    GET    /api/mods/{mod_id}/versions/{version_id}
    GET    /api/adventures/{adventure_id}/mods
    POST   /api/adventures/{adventure_id}/mods
    POST   /api/adventures/{adventure_id}/mods/{version_id}/enable
    POST   /api/adventures/{adventure_id}/mods/{version_id}/disable
    DELETE /api/adventures/{adventure_id}/mods/{version_id}
    POST   /api/adventures/{adventure_id}/mods/preview
    POST   /api/adventures/{adventure_id}/mods/reorder
    POST   /api/adventures/{adventure_id}/mods/{version_id}/update
    POST   /api/adventures/{adventure_id}/mods/{version_id}/rollback
    GET    /api/adventures/{adventure_id}/mods/{version_id}/overrides
    GET    /api/scenarios/{scenario_id}/mods
    POST   /api/scenarios/{scenario_id}/mods
    DELETE /api/scenarios/{scenario_id}/mods/{version_id}
    POST   /api/scenarios/{scenario_id}/mods/preview
    POST   /api/scenarios/{scenario_id}/mods/reorder
    POST   /api/scenarios/{scenario_id}/mods/{version_id}/update
    POST   /api/scenarios/{scenario_id}/mods/{version_id}/rollback

Aplicar, ativar, desativar e remover exigem aventura gerenciada (dono ou admin).
Os mods de um cenário ficam em `world_config["mods"]` e entram nas aventuras
criadas a partir dele.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field

from app import access, auth, db, mods as mod_catalog, scripting, voyage_index
from app.deps import get_http_transport
from app.errors import GameError
from app.mods import (
    apply_version,
    get_mod,
    get_version,
    list_applied,
    list_mods,
    publish_mod,
    publish_version,
    remove_applied,
    set_enabled,
)
from app.users import is_admin

router = APIRouter()


def _managed_adventure(conn, adventure_id: str, username: str) -> dict:
    """Dono ou admin. Aventura legada sem dono continua editável por quem a vê."""
    adv = db.get_adventure(conn, adventure_id)
    if not adv or not db.can_access_adventure(conn, adv, username):
        raise GameError.not_found("Aventura não encontrada.")
    owner = adv.get("owner") or ""
    if not (is_admin(username) or owner in ("", username)):
        raise GameError(403, "forbidden", "Só o dono pode alterar esta aventura.")
    return adv


class ModPublishBody(BaseModel):
    title: str
    description: str = ""
    visibility: str = "public"
    package: dict


class ModVersionBody(BaseModel):
    package: dict


class ModUpdateBody(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    visibility: str | None = Field(default=None, max_length=20)


class ModGenerateBody(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=20, max_length=12000)
    source: str = Field(default="", max_length=300)


class VoyageImportBody(BaseModel):
    url: str = Field(min_length=1, max_length=300)
    title: str = Field(default="", max_length=120)
    description: str = Field(default="", max_length=12000)


class VoyageKeyBody(BaseModel):
    key: str = Field(default="", max_length=256)


class ModApplyBody(BaseModel):
    mod_version_id: str


class ModOrderBody(BaseModel):
    order: list[str] = Field(max_length=200)


class ModUpdateVersionBody(BaseModel):
    mod_version_id: str | None = Field(default=None, max_length=80)


def _reject_package(exc: Exception) -> GameError:
    if isinstance(exc, scripting.SecurityViolation):
        return GameError(422, "script_rejected", str(exc))
    if isinstance(exc, SyntaxError):
        detail = exc.msg or "sintaxe inválida"
        return GameError(422, "script_rejected", f"Erro de sintaxe: {detail}")
    if isinstance(exc, ValueError):
        return GameError.bad_request("invalid_package", str(exc))
    return GameError.bad_request("invalid_package", str(exc))


@router.post("/mods")
def post_mod(body: ModPublishBody,
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    try:
        with db.session() as conn:
            return publish_mod(
                conn, info.user, title=body.title, description=body.description,
                visibility=body.visibility, package=body.package,
            )
    except GameError:
        raise
    except (scripting.SecurityViolation, SyntaxError, ValueError) as exc:
        raise _reject_package(exc) from exc


@router.post("/mods/generate", status_code=201)
def post_generate(body: ModGenerateBody,
                  info: auth.AuthInfo = Depends(auth.require_auth),
                  transport=Depends(get_http_transport)) -> dict:
    """Cria um mod privado a partir de uma descrição, com a IA do jogo."""
    from app import llm_client, mod_draft, settings_store
    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
    try:
        package = mod_draft.generate(cfg, body.title, body.description, transport)
    except llm_client.LlmError as exc:
        raise GameError(503, exc.code, exc.message) from exc
    description = "\n\n".join(filter(None, [body.description[:1800], body.source]))
    with db.session() as conn:
        return publish_mod(conn, info.user, title=body.title, description=description,
                           visibility="private", package=package)


@router.get("/mods/voyage/search")
def voyage_mods(q: str = Query("", max_length=120),
                genre: str = Query("", max_length=40),
                rating: str = Query("", max_length=20),
                described: bool = True,
                sort: str = Query("", max_length=20),
                page: int = Query(1, ge=1, le=10000),
                per_page: int = Query(24, ge=1, le=60),
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Busca na listagem pública de mods do Voyage (título, sinopse, classificação)."""
    voyage_index.ensure_fresh(kind="mods")
    return voyage_index.search(kind="mods", q=q, genre=genre, rating=rating, described=described,
                               sort=sort, page=page, per_page=per_page)


@router.post("/mods/voyage/refresh", status_code=202)
def voyage_mods_refresh(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    voyage_index.ensure_fresh(kind="mods", force=True)
    return voyage_index.search(kind="mods", per_page=1)["index"]


@router.get("/voyage/key")
def get_voyage_key(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Diz se o usuário já salvou a chave do Voyage Studio. Nunca devolve a chave."""
    from app import voyage_mod
    with db.session() as conn:
        return voyage_mod.key_view(conn, info.user)


@router.put("/voyage/key")
def put_voyage_key(body: VoyageKeyBody,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Salva a chave do Studio deste usuário; chave vazia apaga."""
    from app import voyage_mod
    with db.session() as conn:
        voyage_mod.save_key(conn, info.user, body.key)
        return voyage_mod.key_view(conn, info.user)


@router.post("/mods/voyage/import", status_code=201)
def post_voyage_import(body: VoyageImportBody,
                       key: str | None = Header(None, alias="X-Voyage-Key"),
                       info: auth.AuthInfo = Depends(auth.require_auth),
                       transport=Depends(get_http_transport)) -> dict:
    """Traz um mod publicado no Voyage pela API oficial e o guarda como mod privado."""
    from app import voyage_mod
    ident = voyage_mod.short_id(body.url)
    with db.session() as conn:
        secret = voyage_mod.resolve_key(conn, info.user, key)
    version, sections = voyage_mod.fetch(ident, secret, transport)
    package, skipped = voyage_mod.adapt(sections)
    if voyage_mod.is_empty(package):
        raise GameError(422, "unsupported_mod",
                        "Este mod só mexe em partes que o jogo daqui não tem. "
                        + voyage_mod.summary(skipped))
    source = body.url.strip() if body.url.strip().startswith("https://voyage.io/") \
        else f"https://voyage.io/mod/{ident}"
    note = " ".join(filter(None, [
        f"Importado do Voyage pela API oficial (versão {version}).", voyage_mod.summary(skipped)]))
    room = 1990 - len(note) - len(source) - 4
    description = "\n\n".join(filter(None, [body.description.strip()[:max(0, room)], note, source]))
    try:
        with db.session() as conn:
            made = publish_mod(conn, info.user, title=body.title.strip() or f"Mod do Voyage {ident}",
                               description=description, visibility="private", package=package)
    except (scripting.SecurityViolation, SyntaxError, ValueError) as exc:
        raise _reject_package(exc) from exc
    return {**made, "skipped": skipped, "voyage_version": version}


@router.get("/mods")
def get_mods(q: str = "",
             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return list_mods(conn, info.user, q)


@router.get("/mods/{mod_id}")
def get_one_mod(mod_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return get_mod(conn, info.user, mod_id)


@router.get("/mods/{mod_id}/targets")
def get_targets(mod_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Aventuras e mundos do usuário, com o estado deste mod em cada um."""
    with db.session() as conn:
        return mod_catalog.targets(conn, info.user, mod_id)


@router.patch("/mods/{mod_id}")
def patch_mod(mod_id: str, body: ModUpdateBody,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    try:
        with db.session() as conn:
            return mod_catalog.update_mod(
                conn, info.user, mod_id, title=body.title, description=body.description,
                visibility=body.visibility)
    except ValueError as exc:
        raise GameError.bad_request("invalid_mod", str(exc)) from exc


@router.delete("/mods/{mod_id}")
def delete_mod(mod_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Tira o mod do catálogo; aventuras e mundos que já o usam seguem com ele."""
    with db.session() as conn:
        return mod_catalog.delete_mod(conn, info.user, mod_id)


@router.post("/mods/{mod_id}/duplicate", status_code=201)
def duplicate_mod(mod_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Cópia privada do mod, para editar sem mexer no original."""
    try:
        with db.session() as conn:
            return mod_catalog.duplicate_mod(conn, info.user, mod_id)
    except (scripting.SecurityViolation, SyntaxError, ValueError) as exc:
        raise _reject_package(exc) from exc


@router.post("/mods/{mod_id}/versions")
def post_version(mod_id: str, body: ModVersionBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    try:
        with db.session() as conn:
            return publish_version(conn, info.user, mod_id, body.package)
    except GameError:
        raise
    except (scripting.SecurityViolation, SyntaxError, ValueError) as exc:
        raise _reject_package(exc) from exc


@router.get("/mods/{mod_id}/versions/{version_id}")
def get_one_version(mod_id: str, version_id: str,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return get_version(conn, info.user, mod_id, version_id)


@router.get("/adventures/{adventure_id}/mods")
def get_applied(adventure_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return list_applied(conn, adventure_id)


@router.post("/adventures/{adventure_id}/mods")
def post_apply(adventure_id: str, body: ModApplyBody,
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    version_id = (body.mod_version_id or "").strip()
    if not version_id:
        raise GameError.bad_request("invalid_package", "mod_version_id é obrigatório.")
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return apply_version(conn, adventure_id, version_id, info.user)


@router.post("/adventures/{adventure_id}/mods/{version_id}/enable")
def post_enable(adventure_id: str, version_id: str,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return set_enabled(conn, adventure_id, version_id, True)


@router.post("/adventures/{adventure_id}/mods/{version_id}/disable")
def post_disable(adventure_id: str, version_id: str,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return set_enabled(conn, adventure_id, version_id, False)


@router.delete("/adventures/{adventure_id}/mods/{version_id}")
def delete_applied(adventure_id: str, version_id: str,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return remove_applied(conn, adventure_id, version_id)


@router.post("/adventures/{adventure_id}/mods/preview")
def post_preview(adventure_id: str, body: ModApplyBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O que o mod (ou a versão nova de um mod aplicado) entra, muda e tira. Não grava."""
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return mod_catalog.preview_adventure(conn, adventure_id, body.mod_version_id.strip(), info.user)


@router.post("/adventures/{adventure_id}/mods/reorder")
def post_reorder(adventure_id: str, body: ModOrderBody,
                 info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return mod_catalog.reorder_applied(conn, adventure_id, body.order)


@router.post("/adventures/{adventure_id}/mods/{version_id}/update")
def post_update(adventure_id: str, version_id: str, body: ModUpdateVersionBody | None = None,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Troca a versão aplicada pela mais nova do mesmo mod (ou pela indicada)."""
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return mod_catalog.update_applied(conn, adventure_id, version_id, info.user,
                                          body.mod_version_id if body else None)


@router.post("/adventures/{adventure_id}/mods/{version_id}/rollback")
def post_rollback(adventure_id: str, version_id: str,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Volta à versão que estava aplicada antes da última atualização."""
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        row = conn.execute(
            "SELECT previous_version_id FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
            (adventure_id, version_id)).fetchone()
        if row is None:
            raise GameError.not_found("Mod aplicado não encontrado.")
        if not row["previous_version_id"]:
            raise GameError(409, "no_previous_version", "este mod não tem versão anterior para voltar")
        return mod_catalog.update_applied(conn, adventure_id, version_id, info.user,
                                          row["previous_version_id"])


@router.get("/adventures/{adventure_id}/mods/{version_id}/overrides")
def get_overrides(adventure_id: str, version_id: str,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O que este mod sobrescreveu ou removeu nesta aventura, com o valor de antes."""
    with db.session() as conn:
        _managed_adventure(conn, adventure_id, info.user)
        return {"overrides": mod_catalog.list_overrides(conn, adventure_id, version_id)}


def _managed_scenario(conn, scenario_id: str, username: str) -> dict:
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found("Cenário não encontrado.")
    if not access.can_manage(username, scenario.get("owner")):
        raise GameError(403, "forbidden", "Só o dono pode alterar este cenário.")
    return scenario


def _scenario_mods(scenario: dict) -> list[dict]:
    config = scenario.get("world_config")
    rows = config.get("mods") if isinstance(config, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _save_scenario_mods(conn, scenario: dict, rows: list[dict], author: str = "") -> dict:
    config = dict(scenario.get("world_config") or {})
    if rows:
        config["mods"] = mod_catalog.clean_world_mods(rows)
    else:
        config.pop("mods", None)
    from app import scenario_store
    with scenario_store.recorded(conn, scenario["id"], author):
        db.set_scenario_world(conn, scenario["id"], config)
    return {"mods": mod_catalog.world_mods_view(conn, config.get("mods"))}


@router.get("/scenarios/{scenario_id}/mods")
def get_scenario_mods(scenario_id: str,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        return {"mods": mod_catalog.world_mods_view(conn, _scenario_mods(scenario))}


@router.post("/scenarios/{scenario_id}/mods")
def post_scenario_mod(scenario_id: str, body: ModApplyBody,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Liga o mod ao mundo: toda aventura criada dele já nasce com o mod."""
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        entry = mod_catalog.world_mod_entry(conn, body.mod_version_id, info.user)
        try:
            return _save_scenario_mods(conn, scenario, _with_entry(conn, _scenario_mods(scenario), entry), info.user)
        except ValueError as exc:
            raise GameError.bad_request("too_many_mods", str(exc)) from exc


def _version_number(conn, version_id) -> int:
    row = conn.execute("SELECT version FROM mod_versions WHERE id=?", (version_id,)).fetchone()
    return int(row["version"]) if row else 0


def _with_entry(conn, rows: list[dict], entry: dict) -> list[dict]:
    """Outra versão do mesmo mod é trocada no lugar; a anterior fica guardada para voltar."""
    out, placed = [], False
    for row in rows:
        if row.get("version_id") == entry["version_id"]:
            out.append(row)
            placed = True
        elif row.get("mod_id") == entry["mod_id"]:
            fresh = dict(entry)
            if _version_number(conn, entry["version_id"]) > _version_number(conn, row.get("version_id")):
                fresh["previous_version_id"] = row.get("version_id")
            out.append(fresh)
            placed = True
        else:
            out.append(row)
    return out if placed else out + [entry]


@router.post("/scenarios/{scenario_id}/mods/preview")
def post_scenario_preview(scenario_id: str, body: ModApplyBody,
                          info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """O que o mod muda nos cards e no JSON deste mundo. Não grava."""
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        return mod_catalog.preview_scenario(conn, scenario, body.mod_version_id.strip(), info.user)


@router.post("/scenarios/{scenario_id}/mods/reorder")
def post_scenario_reorder(scenario_id: str, body: ModOrderBody,
                          info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        rows = {row.get("version_id"): row for row in _scenario_mods(scenario)}
        wanted = [item for item in dict.fromkeys(body.order) if item in rows]
        if set(wanted) != set(rows):
            raise GameError.bad_request("invalid_order", "a ordem precisa listar todos os mods do mundo")
        return _save_scenario_mods(conn, scenario, [rows[item] for item in wanted], info.user)


def _swap_scenario_version(conn, scenario: dict, version_id: str, target_id: str | None, username: str) -> dict:
    rows = _scenario_mods(scenario)
    current = next((row for row in rows if row.get("version_id") == version_id), None)
    if current is None:
        raise GameError.not_found("Este mod não está ligado a este cenário.")
    if target_id is None:
        latest = conn.execute(
            "SELECT v2.id FROM mod_versions v JOIN mod_versions v2 ON v2.mod_id=v.mod_id "
            "WHERE v.id=? ORDER BY v2.version DESC LIMIT 1", (version_id,)).fetchone()
        if latest is None:
            raise GameError.not_found("Versão do mod não encontrada.")
        target_id = latest["id"]
    if target_id == version_id:
        return {"mods": mod_catalog.world_mods_view(conn, rows)}
    if target_id == current.get("previous_version_id"):
        found = conn.execute("SELECT v.id, v.mod_id, m.title FROM mod_versions v JOIN mods m ON m.id=v.mod_id "
                             "WHERE v.id=?", (target_id,)).fetchone()
        if found is None:
            raise GameError.not_found("Versão do mod não encontrada.")
        entry = {"version_id": found["id"], "mod_id": found["mod_id"], "title": found["title"] or ""}
    else:
        entry = mod_catalog.world_mod_entry(conn, target_id, username)
    if entry["mod_id"] != (current.get("mod_id") or entry["mod_id"]):
        raise GameError.bad_request("invalid_package", "a versão é de outro mod")
    current["mod_id"] = entry["mod_id"]
    return _save_scenario_mods(conn, scenario, _with_entry(conn, rows, entry), username)


@router.post("/scenarios/{scenario_id}/mods/{version_id}/update")
def post_scenario_update(scenario_id: str, version_id: str, body: ModUpdateVersionBody | None = None,
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        return _swap_scenario_version(conn, scenario, version_id,
                                      body.mod_version_id if body else None, info.user)


@router.post("/scenarios/{scenario_id}/mods/{version_id}/rollback")
def post_scenario_rollback(scenario_id: str, version_id: str,
                           info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        current = next((row for row in _scenario_mods(scenario) if row.get("version_id") == version_id), None)
        if current is None:
            raise GameError.not_found("Este mod não está ligado a este cenário.")
        if not current.get("previous_version_id"):
            raise GameError(409, "no_previous_version", "este mod não tem versão anterior para voltar")
        return _swap_scenario_version(conn, scenario, version_id, current["previous_version_id"], info.user)


@router.delete("/scenarios/{scenario_id}/mods/{version_id}")
def delete_scenario_mod(scenario_id: str, version_id: str,
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed_scenario(conn, scenario_id, info.user)
        rows = [row for row in _scenario_mods(scenario) if row.get("version_id") != version_id]
        return _save_scenario_mods(conn, scenario, rows, info.user)
