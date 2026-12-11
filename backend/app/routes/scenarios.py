"""Router /api/scenarios — biblioteca de scenarios (CRUD completo v0.9.0)."""

from __future__ import annotations

import logging
import re

from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import BaseModel, Field

from app import access, auth, db, scenario_store, voyage_creator
from app.deps import get_http_transport
from app.errors import GameError
from app.routes import scenario_drafts
from app.schemas import ScenarioCreate, ScenarioUpdate

log = logging.getLogger("app.scenarios")

router = APIRouter()
# Exportar, revisões e lixeira: antes das rotas /{scenario_id} para /trash não virar id.
router.include_router(scenario_drafts.router)


class WorldBody(BaseModel):
    config: dict[str, Any]


def _public(scenario: dict) -> dict:
    """O JSON de mundo guarda segredos de arco: só sai pela rota /world, ao dono."""
    out = dict(scenario)
    world_config = out.pop("world_config", None)
    if world_config:
        from app.sim import world
        out["world_summary"] = world.summary(world_config)
    out["has_world"] = bool(world_config)
    return out


@router.get("/world/template")
def world_template() -> dict:
    from app.sim import world
    return {"config": world.TEMPLATE}


@router.post("/world/validate")
def validate_world(body: WorldBody, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    from app.sim import world
    clean, errors, warnings = world.validate(body.config)
    return {"ok": not errors, "errors": errors, "warnings": warnings}


def _managed(conn, scenario_id: str, user: str) -> dict:
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    if not access.can_manage(user, scenario["owner"]):
        raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
    return scenario


def _world_view(conn, scenario: dict, response: Response) -> dict:
    """O mundo como está gravado, com o ETag que o próximo PUT deve mandar."""
    from app.sim import world, world_ids
    config = scenario.get("world_config") or {}
    tag = world_ids.etag(config)
    response.headers["ETag"] = f'"{tag}"'
    response.headers["Cache-Control"] = "no-store"
    version = config.get("format_version") if type(config.get("format_version")) is int else 1
    return {"config": config, "etag": tag, "format_version": version if config else world_ids.FORMAT_VERSION,
            "current_format": world_ids.FORMAT_VERSION,
            # O que muda quando este mundo for salvo de novo (formato antigo).
            "migration": world.migrate(config)[1],
            "source": scenario_store.source_info(conn, scenario["id"])}


@router.get("/{scenario_id}/world")
def get_world(scenario_id: str, response: Response,
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = _managed(conn, scenario_id, info.user)
        return _world_view(conn, scenario, response)


@router.put("/{scenario_id}/world")
def put_world(scenario_id: str, body: WorldBody, response: Response,
              if_match: str | None = Header(None, alias="If-Match"),
              info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    import json
    from app.sim import world, world_ids
    if len(json.dumps(body.config, ensure_ascii=False)) > world.MAX_CHARS:
        raise GameError(422, "world_too_large", "o JSON do mundo passou do limite")
    _clean, errors, warnings = world.validate(body.config)
    if errors:
        raise GameError(422, "invalid_world", "; ".join(errors[:8]))
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        before = _managed(conn, scenario_id, info.user)
        current = before.get("world_config") or {}
        if if_match is not None and if_match.strip().removeprefix("W/").strip('"') not in ("*", world_ids.etag(current)):
            raise GameError(412, "world_conflict",
                            "Alguém salvou este mundo antes de você. Recarregue para ver a versão atual.")
        # Guarda o que o autor escreveu (já validado), no formato atual, com id
        # em cada linha e as referências acertadas: o conteúdo é instalado pelos
        # mesmos normalizadores quando a aventura nasce.
        config = world_ids.prepare_save(body.config, before["story_cards"], current, before["story_cards"])
        scenario = db.set_scenario_world(conn, scenario_id, config)
        scenario_store.record(conn, scenario_id, info.user)
        view = _world_view(conn, scenario, response)
    log.info("scenarios: %s gravou o mundo do cenário %s", info.user, scenario_id)
    return {**view, "warnings": warnings}


class Premise(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(max_length=16000)
    source: str = Field(default="", max_length=2000)


def _world_from_premise(title, description, transport):
    from app import llm_client, settings_store, world_draft
    with db.session() as conn:
        cfg = settings_store.effective_llm_settings(conn)
    try:
        return world_draft.generate(cfg, title, description, transport)
    except llm_client.LlmError as exc:
        raise GameError(503, exc.code, exc.message) from exc


@router.post("/world/generate", status_code=201)
def generate_world(body: Premise, info: auth.AuthInfo = Depends(auth.require_auth),
                   transport=Depends(get_http_transport)) -> dict:
    cards, starts, config = _world_from_premise(body.title, body.description, transport)
    with db.session() as conn:
        draft = db.insert_scenario(conn, title=body.title, owner=info.user,
                                   description="\n\n".join(filter(None, [body.description, body.source])),
                                   plot_essentials=body.description, story_cards=cards, story_starts=starts,
                                   tags=["mundo"])
        return _public(scenario_drafts.saved(conn, None, db.set_scenario_world(conn, draft["id"], config), info.user))


@router.post("", status_code=201)
def create_scenario(body: ScenarioCreate,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    log.info("scenarios: %s criou o cenário %r", info.user, body.title)
    cards = [c.model_dump(exclude_none=True) for c in body.story_cards]
    scenario_drafts.stamp_cards(cards)
    try:
        with db.session() as conn:
            return _public(scenario_drafts.saved(conn, None, db.insert_scenario(
                conn,
                title=body.title,
                description=body.description,
                ai_instructions=body.ai_instructions,
                plot_essentials=body.plot_essentials,
                authors_note=body.authors_note,
                opening_text=body.opening_text,
                story_starts=[s.model_dump() for s in body.story_starts],
                image_style=body.image_style,
                tags=body.tags,
                story_cards=cards,
                third_person=body.third_person,
                owner=info.user,
            ), info.user))
    except ValueError as exc:
        raise GameError.bad_request("invalid_story_start", str(exc)) from exc


@router.get("")
def list_scenarios(tag: str | None = None, q: str | None = None) -> list[dict]:
    with db.session() as conn:
        return [_public(row) for row in db.list_scenarios(conn, tag=tag, q=q)]


@router.get("/{scenario_id}")
def get_scenario(scenario_id: str) -> dict:
    with db.session() as conn:
        scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    return _public(scenario)


@router.patch("/{scenario_id}")
@router.put("/{scenario_id}")
def patch_scenario(scenario_id: str, body: ScenarioUpdate,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    fields = body.model_dump(exclude_unset=True)
    if "story_cards" in fields and fields["story_cards"] is not None:
        fields["story_cards"] = [
            c.model_dump(exclude_none=True) if hasattr(c, "model_dump") else c
            for c in body.story_cards
        ]
        scenario_drafts.stamp_cards(fields["story_cards"])
    if "story_starts" in fields and body.story_starts is not None:
        fields["story_starts"] = [s.model_dump() for s in body.story_starts]
    try:
        with db.session() as conn:
            scenario = db.get_scenario(conn, scenario_id)
            if not scenario:
                raise GameError.not_found(f"scenario {scenario_id} not found")
            if not access.can_manage(info.user, scenario["owner"]):
                raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
            updated = db.update_scenario(conn, scenario_id, **fields)
            return _public(scenario_drafts.saved(conn, scenario, updated, info.user))
    except ValueError as exc:
        raise GameError.bad_request("invalid_story_start", str(exc)) from exc


@router.delete("/{scenario_id}")
def delete_scenario(scenario_id: str,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario = db.get_scenario(conn, scenario_id)
        if not scenario:
            raise GameError.not_found(f"scenario {scenario_id} not found")
        if not access.can_manage(info.user, scenario["owner"]):
            raise GameError(403, "forbidden", "only the owner or admin can delete this scenario")
        # Vai para a lixeira: dá para restaurar por 30 dias (scenario_drafts).
        scenario_store.trash(conn, scenario_id)
        scenario_store.purge_trash(conn)
    return {"deleted": True, "id": scenario_id, "trash_days": scenario_store.TRASH_DAYS}



@router.get("/creator/voyage/worlds")
def list_creator_worlds(response: Response, page: int = Query(0, ge=0),
                        key: str | None = Header(None, alias="X-Voyage-Key"),
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    data = voyage_creator.fetch("", _creator_key(info.user, key), {"type": "world", "page": page})
    return {"worlds": [{"id": w["shortId"], "title": w["title"]} for w in data["worlds"]],
            "total": data["totalCount"]}


@router.get("/creator/voyage/worlds/{short_id}")
def download_creator_world(short_id: str, response: Response,
                           key: str | None = Header(None, alias="X-Voyage-Key"),
                           info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return voyage_creator.fetch("/" + _creator_id(short_id), _creator_key(info.user, key))


def _creator_key(username: str, given: str | None) -> str:
    """A chave do Studio enviada agora ou a que o usuário salvou."""
    from app import voyage_mod
    with db.session() as conn:
        return voyage_mod.resolve_key(conn, username, given)


def _creator_id(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", value):
        raise GameError.bad_request("invalid_world_id", "Identificador inválido.")
    return value


@router.post("/creator/voyage/worlds/{short_id}/import/preview")
def preview_creator_world(short_id: str, key: str | None = Header(None, alias="X-Voyage-Key"),
                          info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """A mesma prévia do arquivo local, para um rascunho lido pela Creator API."""
    from app import voyage_file
    document = voyage_creator.fetch("/" + _creator_id(short_id), _creator_key(info.user, key))
    with db.session() as conn:
        return voyage_file.public(voyage_file.build(conn, info.user, document))


@router.post("/creator/voyage/worlds/{short_id}/import", status_code=201)
def import_creator_world(short_id: str, key: str | None = Header(None, alias="X-Voyage-Key"),
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    # Mesmo caminho do arquivo local: corta o que passa do limite, guarda o
    # documento de origem e devolve o relatório.
    from app import voyage_file
    document = voyage_creator.fetch("/" + _creator_id(short_id), _creator_key(info.user, key))
    with db.session() as conn:
        return voyage_file.create(conn, info.user, document)


class WorldFileBody(BaseModel):
    document: Any


_WORLD_FILE_SCHEMA = {"requestBody": {"required": True, "content": {
    "application/json": {"schema": WorldFileBody.model_json_schema()},
}}}


async def _bounded_world_file(request: Request) -> WorldFileBody:
    from app import voyage_file
    limit = voyage_file.MAX_FILE_BYTES + len(b'{"document": }')
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > limit:
            raise GameError(413, "world_file_too_large", "Arquivo acima do limite de 16 MiB.")
        data.extend(chunk)
    try:
        return WorldFileBody.model_validate_json(data)
    except ValueError as exc:
        raise GameError(422, "invalid_world_file", "Envie um documento JSON válido.") from exc


@router.post("/world/import-file/preview", openapi_extra=_WORLD_FILE_SCHEMA)
def preview_world_file(body: WorldFileBody = Depends(_bounded_world_file), info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Resumo de um JSON V38 local: sem chave, sem rede e sem gravar nada."""
    from app import voyage_file
    with db.session() as conn:
        return voyage_file.public(voyage_file.build(conn, info.user, body.document))


@router.post("/world/import-file", status_code=201, openapi_extra=_WORLD_FILE_SCHEMA)
def import_world_file(body: WorldFileBody = Depends(_bounded_world_file), info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Cria um cenário novo do usuário a partir do mesmo arquivo, depois da prévia."""
    from app import voyage_file
    with db.session() as conn:
        return voyage_file.create(conn, info.user, body.document)


class PublicOption(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(max_length=4000)


class SetupImport(Premise):
    expand: bool = False
    starts: list[PublicOption] = Field(min_length=1, max_length=30)
    heroes: list[PublicOption] = Field(default_factory=list, max_length=20)
    modes: list[PublicOption] = Field(default_factory=list, max_length=5)


@router.post("/world/import-setup", status_code=201)
def import_public_setup(body: SetupImport, info: auth.AuthInfo = Depends(auth.require_auth),
                        transport=Depends(get_http_transport)) -> dict:
    from app.sim import world
    starts = [{"title": row.name, "text": row.description or row.name} for row in body.starts]
    cards, config = [], {"rules": "d20"}
    if body.expand:
        details = "\n".join(f"{row.name}: {row.description[:140]}" for row in body.starts + body.heroes)
        cards, _, config = _world_from_premise(body.title, f"{body.description}\n{details}", transport)
    if body.heroes:
        config["premade_characters"] = [row.model_dump() for row in body.heroes]
    modes = [{"id": row.name.lower().replace(" ", "-"), "name": row.name,
              "description": row.description, "difficulty": row.name.lower()} for row in body.modes]
    if modes:
        config["game_modes"] = modes
        if any(mode["id"] == "medium" for mode in modes):
            config["default_mode"] = "medium"
    _, errors, _ = world.validate(config)
    if errors:
        raise GameError.bad_request("invalid_setup", "; ".join(errors))
    with db.session() as conn:
        draft = db.insert_scenario(conn, title=body.title, owner=info.user, story_starts=starts, story_cards=cards,
                                   description="\n\n".join(filter(None, [body.description, body.source])),
                                   plot_essentials=body.description, tags=["Voyage"])
        return _public(scenario_drafts.saved(conn, None, db.set_scenario_world(conn, draft["id"], config), info.user))
