"""Rascunho do cenário: exportar (V38 e pacote nativo), revisões e lixeira.

Montado dentro do router /api/scenarios (routes/scenarios.py), antes das
rotas `/{scenario_id}`. Tudo aqui é do dono do cenário ou do admin.
"""
from __future__ import annotations

import copy
import json
import logging
import shutil
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Query, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from app import access, auth, db, scenario_package, scenario_store
from app.errors import GameError
from app.schemas import ScenarioUpdate
from app.sim import world_ids

log = logging.getLogger("app.scenarios")
router = APIRouter()

PACKAGE_FORMAT = "aidl-scenario"
PACKAGE_VERSION = 1
MAX_PACKAGE_CHARS = 40 * 1024 * 1024


def managed(conn, scenario_id: str, user: str, *, include_deleted: bool = False) -> dict:
    scenario = db.get_scenario(conn, scenario_id, include_deleted=include_deleted)
    if not scenario:
        raise GameError.not_found("Cenário não encontrado.")
    if not access.can_manage(user, scenario["owner"]):
        raise GameError(403, "forbidden", "Só o dono ou um administrador pode alterar este cenário.")
    return scenario


# --- ganchos das rotas de gravação -----------------------------------------------

def stamp_cards(cards: list | None) -> None:
    """Card novo ganha id estável (`sheet.voyage_id`) antes de ser gravado."""
    if isinstance(cards, list):
        world_ids.ensure_card_ids(cards)


def saved(conn, before: dict | None, after: dict, user: str) -> dict:
    """Depois de gravar o cenário: referências do mundo acompanham os cards e
    a revisão entra no histórico. Devolve o cenário como ficou."""
    config = after.get("world_config") or {}
    if before and config and json.dumps(before.get("story_cards"), sort_keys=True) != \
            json.dumps(after.get("story_cards"), sort_keys=True):
        synced = copy.deepcopy(config)
        if world_ids.sync_refs(synced, after.get("story_cards"), config, before.get("story_cards")):
            after = db.set_scenario_world(conn, after["id"], synced) or after
    scenario_store.record(conn, after["id"], user)
    return after


# --- lixeira ---------------------------------------------------------------------

@router.get("/trash")
def list_trash(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        scenario_store.purge_trash(conn)
        rows = scenario_store.list_trash(conn, None if access.is_admin(info.user) else info.user)
    return {"scenarios": rows, "days": scenario_store.TRASH_DAYS}


@router.post("/{scenario_id}/restore")
def restore_scenario(scenario_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        managed(conn, scenario_id, info.user, include_deleted=True)
        scenario_store.untrash(conn, scenario_id)
    log.info("scenarios: %s tirou o cenário %s da lixeira", info.user, scenario_id)
    return {"restored": True, "id": scenario_id}


@router.delete("/{scenario_id}/purge")
def purge_scenario(scenario_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Apaga de vez um cenário que já está na lixeira."""
    with db.session() as conn:
        scenario = managed(conn, scenario_id, info.user, include_deleted=True)
        row = conn.execute("SELECT deleted_at FROM scenarios WHERE id=?", (scenario["id"],)).fetchone()
        if not row or not row["deleted_at"]:
            raise GameError(409, "not_in_trash", "Mande o cenário para a lixeira antes de apagar de vez.")
        scenario_store.purge(conn, scenario_id)
    return {"purged": True, "id": scenario_id}


# --- revisões ----------------------------------------------------------------------

def _revision(conn, scenario_id: str, revision_id: str) -> dict:
    revision = scenario_store.get_revision(conn, scenario_id, revision_id)
    if not revision:
        raise GameError.not_found("Revisão não encontrada.")
    return revision


@router.get("/{scenario_id}/revisions")
def list_revisions(scenario_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        managed(conn, scenario_id, info.user)
        # Toda tela grava a revisão na hora da mudança (scenario_store.recorded).
        # Isto fica só de rede: mundos gravados antes disso entram no histórico ao abrir.
        scenario_store.record(conn, scenario_id, "")
        rows = scenario_store.list_revisions(conn, scenario_id)
    return {"revisions": rows, "keep": scenario_store.KEEP_REVISIONS}


@router.get("/{scenario_id}/revisions/{revision_id}")
def download_revision(scenario_id: str, revision_id: str,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        managed(conn, scenario_id, info.user)
        return _revision(conn, scenario_id, revision_id)


@router.get("/{scenario_id}/revisions/{revision_id}/diff")
def diff_revision(scenario_id: str, revision_id: str, against: str = Query("previous", max_length=64),
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """`previous`: o que esta revisão mudou. `current`: o que mudou desde ela.
    Outro valor é o id de uma revisão para comparar."""
    with db.session() as conn:
        scenario = managed(conn, scenario_id, info.user)
        revision = _revision(conn, scenario_id, revision_id)
        if against == "current":
            before, after = revision["snapshot"], scenario_store.snapshot(scenario)
        elif against == "previous":
            row = conn.execute(
                "SELECT id FROM scenario_revisions WHERE scenario_id=? AND seq<? ORDER BY seq DESC LIMIT 1",
                (scenario_id, revision["seq"])).fetchone()
            before = _revision(conn, scenario_id, row["id"])["snapshot"] if row else {}
            after = revision["snapshot"]
        else:
            before, after = _revision(conn, scenario_id, against)["snapshot"], revision["snapshot"]
    return {"revision": revision_id, "against": against, **scenario_store.diff(before, after)}


@router.post("/{scenario_id}/revisions/{revision_id}/restore")
def restore_revision(scenario_id: str, revision_id: str,
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Restaura para a frente: nada é apagado, a revisão antiga vira a mais nova."""
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        managed(conn, scenario_id, info.user)
        _revision(conn, scenario_id, revision_id)
        try:
            head = scenario_store.restore(conn, scenario_id, revision_id, info.user)
        except ValueError as exc:
            raise GameError.bad_request("invalid_revision", str(exc)) from exc
        config = (db.get_scenario(conn, scenario_id) or {}).get("world_config") or {}
    log.info("scenarios: %s restaurou a revisão %s do cenário %s", info.user, revision_id, scenario_id)
    return {"restored_from": revision_id, "revision": head, "etag": world_ids.etag(config)}


# --- exportar ------------------------------------------------------------------------

@router.get("/{scenario_id}/world/export-v38")
def export_v38(scenario_id: str, extension: bool = Query(True),
               info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Documento de mundo V38. Para um mundo importado, as edições nativas vão
    por cima do documento de origem; para um nativo, sai um documento completo.
    `extension=false` deixa de fora o bloco com as seções que só existem aqui."""
    from app import voyage_export
    with db.session() as conn:
        scenario = managed(conn, scenario_id, info.user)
        source = scenario_store.source_document(conn, scenario_id)
    document, report = voyage_export.to_v38(scenario, source, extension=extension)
    return {"document": document, "report": report}


def build_package(conn, scenario: dict) -> dict:
    from app import publications
    packed = publications._snapshot_scenario(scenario)
    # A fotografia de publicação resume as fichas; o pacote leva as originais.
    packed["story_cards"] = scenario.get("story_cards") or []
    packed["story_starts"] = scenario.get("story_starts") or []
    packed["world_config"] = scenario.get("world_config") or {}
    info = scenario_store.source_info(conn, scenario["id"])
    package = {
        "format": PACKAGE_FORMAT, "version": PACKAGE_VERSION, "exported_at": db.utcnow(),
        "scenario": packed, "content_hash": scenario_store._sha(scenario_store._canonical(packed)),
        # O pacote JSON não leva arquivos: arte, capa, trilha e vozes vão no zip (/package/file).
        "images": {},
        "source": None,
    }
    if info:
        package["source"] = {"format": info["format"], "engine_version": info["engine_version"],
                             "sha256": info["sha256"], "imported_at": info["imported_at"],
                             "document": scenario_store.source_document(conn, scenario["id"])}
    return package


@router.get("/{scenario_id}/package")
def export_package(scenario_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Pacote nativo: fichas, inícios, mundo e o documento de origem, reimportável."""
    with db.session() as conn:
        return build_package(conn, managed(conn, scenario_id, info.user))


class PackageBody(BaseModel):
    package: dict[str, Any]


@router.get("/{scenario_id}/package/file")
def export_package_file(scenario_id: str, media: bool = Query(True), voices: bool = Query(True),
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> FileResponse:
    """Pacote completo (.zip): o cenário mais a arte das fichas, a capa, a trilha
    do mundo e as vozes clonadas do dono. `media` e `voices` deixam cada parte de fora."""
    with db.session() as conn:
        scenario = managed(conn, scenario_id, info.user)
        bundle = scenario_package.collect(conn, scenario, recipient=info.user, media=media, voices=voices)
    path = scenario_package.export_file(bundle)
    quoted = urllib.parse.quote(f"{scenario['title']}.aidl-cenario.zip")
    return FileResponse(
        path, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename=\"cenario.aidl-cenario.zip\"; filename*=UTF-8''{quoted}"},
        background=BackgroundTask(path.unlink, missing_ok=True))


@router.post("/import-package", status_code=201)
def import_package(body: PackageBody, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Cria um cenário novo do usuário a partir de um pacote JSON. Nunca sobrescreve."""
    package = body.package
    if package.get("format") != PACKAGE_FORMAT or not isinstance(package.get("scenario"), dict):
        raise GameError(422, "invalid_package", "Este arquivo não é um pacote de cenário.")
    if len(json.dumps(package, ensure_ascii=False)) > MAX_PACKAGE_CHARS:
        raise GameError(413, "package_too_large", "Pacote acima do limite.")
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        made = scenario_package.restore(conn, package, None, user=info.user)
    log.info("scenarios: %s importou o pacote %r", info.user, made["title"])
    return made


@router.post("/import-package/file", status_code=201)
def import_package_file(file: UploadFile = File(...),
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Restaura um pacote .zip: cenário novo, com arte, capa, trilha e vozes próprias."""
    tmp = tempfile.mkdtemp(prefix="aidl_cenario_")
    try:
        path = Path(tmp) / "pacote.zip"
        scenario_package.copy_upload(file.file, path)
        with db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            made = scenario_package.restore_zip(conn, path, user=info.user)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    log.info("scenarios: %s restaurou o pacote %r", info.user, made["title"])
    return made


class DuplicateBody(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    # Campos do formulário ainda não salvos: a cópia sai como o autor está vendo.
    fields: ScenarioUpdate | None = None


@router.post("/{scenario_id}/duplicate", status_code=201)
def duplicate_scenario(scenario_id: str, body: DuplicateBody | None = None,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Cópia independente: mundo, documento de origem, arte, capa e trilha.
    O original não muda; a cópia é de quem duplicou."""
    fields: dict = {}
    if body and body.fields:
        fields = body.fields.model_dump(exclude_unset=True)
        if body.fields.story_cards is not None:
            fields["story_cards"] = [card.model_dump(exclude_none=True) for card in body.fields.story_cards]
            stamp_cards(fields["story_cards"])
        if body.fields.story_starts is not None:
            fields["story_starts"] = [start.model_dump() for start in body.fields.story_starts]
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        scenario = managed(conn, scenario_id, info.user)
        made = scenario_package.duplicate(conn, scenario, user=info.user,
                                          title=body.title if body else None, fields=fields)
    log.info("scenarios: %s duplicou o cenário %s em %s", info.user, scenario_id, made["id"])
    return made
