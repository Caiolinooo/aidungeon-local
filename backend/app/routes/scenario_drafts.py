"""Rascunho do cenário: exportar (V38 e pacote nativo), revisões e lixeira.

Montado dentro do router /api/scenarios (routes/scenarios.py), antes das
rotas `/{scenario_id}`. Tudo aqui é do dono do cenário ou do admin.
"""
from __future__ import annotations

import copy
import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app import access, auth, db, scenario_store
from app.errors import GameError
from app.sim import world_ids

log = logging.getLogger("app.scenarios")
router = APIRouter()

PACKAGE_FORMAT = "aidl-scenario"
PACKAGE_VERSION = 1
MAX_PACKAGE_CHARS = 40 * 1024 * 1024


def managed(conn, scenario_id: str, user: str, *, include_deleted: bool = False) -> dict:
    scenario = db.get_scenario(conn, scenario_id, include_deleted=include_deleted)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    if not access.can_manage(user, scenario["owner"]):
        raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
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
        raise GameError.not_found("revision not found")
    return revision


@router.get("/{scenario_id}/revisions")
def list_revisions(scenario_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        managed(conn, scenario_id, info.user)
        # Gravações feitas por outras telas (mods, LoRAs) entram no histórico aqui.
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
        # Fichas de cenário não apontam para arquivos de imagem: as imagens são da aventura.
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


@router.post("/import-package", status_code=201)
def import_package(body: PackageBody, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Cria um cenário novo do usuário a partir de um pacote. Nunca sobrescreve."""
    from app import voyage_file
    from app.sim import world
    package = body.package
    packed = package.get("scenario")
    if package.get("format") != PACKAGE_FORMAT or not isinstance(packed, dict):
        raise GameError(422, "invalid_package", "Este arquivo não é um pacote de cenário.")
    if type(package.get("version")) is not int or package["version"] > PACKAGE_VERSION:
        raise GameError(422, "invalid_package", "Pacote de uma versão mais nova que este servidor.")
    if len(json.dumps(package, ensure_ascii=False)) > MAX_PACKAGE_CHARS:
        raise GameError(413, "package_too_large", "Pacote acima do limite.")
    title = " ".join(str(packed.get("title") or "").split())[:200] or "Cenário importado"
    cards = [card for card in packed.get("story_cards") or [] if isinstance(card, dict)]
    config, notes = world.migrate(packed.get("world_config") if isinstance(packed.get("world_config"), dict) else {})
    if len(json.dumps(config, ensure_ascii=False)) > world.MAX_CHARS:
        raise GameError(422, "world_too_large", "o JSON do mundo passou do limite")
    clean, errors, warnings = world.validate(config)
    if errors:
        raise GameError(422, "invalid_world", "; ".join(errors[:8]))
    config = world_ids.prepare_save(config, cards)
    source = package.get("source") if isinstance(package.get("source"), dict) else None
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        final = voyage_file._unique_title(conn, info.user, title)
        try:
            scenario = db.insert_scenario(
                conn, owner=info.user, title=final,
                **{key: str(packed.get(key) or "") for key in
                   ("description", "ai_instructions", "plot_essentials", "authors_note", "image_style")},
                opening_text=str(packed.get("opening_text") or ""),
                story_starts=[s for s in packed.get("story_starts") or [] if isinstance(s, dict)],
                tags=[str(t) for t in packed.get("tags") or [] if isinstance(t, str)][:20],
                story_cards=cards, third_person=bool(packed.get("third_person")))
        except ValueError as exc:
            raise GameError(422, "invalid_package", str(exc)) from exc
        if config:
            db.set_scenario_world(conn, scenario["id"], config)
        if source and isinstance(source.get("document"), dict):
            scenario_store.save_source(conn, scenario["id"], source["document"],
                                       format=str(source.get("format") or "voyage-v38")[:40])
        scenario_store.record(conn, scenario["id"], info.user)
    log.info("scenarios: %s importou o pacote %r", info.user, final)
    return {"id": scenario["id"], "title": final, "warnings": notes + warnings,
            "has_source": bool(source and isinstance(source.get("document"), dict))}
