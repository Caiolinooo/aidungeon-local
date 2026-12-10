"""Router import/export — backup do AI Dungeon (.zip) com round-trip."""

from __future__ import annotations

import json
import shutil
import tempfile
import urllib.parse
from pathlib import Path

from fastapi import APIRouter, Depends, File, Response, UploadFile

import exporter
import importer
from app import auth
from app.errors import GameError

router = APIRouter()


@router.post("/import/aidungeon", status_code=201)
def import_aidungeon(file: UploadFile = File(...),
                     cards_file: UploadFile | None = File(default=None),
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Importa o .zip do backup oficial (metadata.json + actions-*.json).

    Um JSON solto de story cards pode acompanhar o zip (`cards_file`,
    opcional) para merge/validação.
    """
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise GameError.bad_request("invalid_backup", "expected a .zip backup file")

    tmp = tempfile.mkdtemp(prefix="aidungeon_upload_")
    try:
        zip_path = Path(tmp) / "backup.zip"
        with open(zip_path, "wb") as fh:
            shutil.copyfileobj(file.file, fh)

        cards_payload = None
        if cards_file is not None and cards_file.filename:
            try:
                cards_payload = json.loads(cards_file.file.read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                raise GameError.bad_request("invalid_backup",
                                            "cards_file is not valid JSON") from exc
        try:
            return importer.import_zip(zip_path, cards_payload=cards_payload,
                                        owner=info.user)
        except importer.BackupFormatError as exc:
            raise GameError.bad_request("invalid_backup", str(exc)) from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.get("/adventures/{adventure_id}/export")
def export_adventure(adventure_id: str) -> Response:
    """Exporta a aventura NO MESMO FORMATO do backup (metadata + actions-001)."""
    data, title = exporter.export_zip(adventure_id)
    quoted = urllib.parse.quote(f"{title}-backup.zip")
    headers = {
        "Content-Disposition": (
            f"attachment; filename=\"adventure-backup.zip\"; filename*=UTF-8''{quoted}"
        )
    }
    return Response(content=data, media_type="application/zip", headers=headers)


# ------------------------------------------------------------ pacote nativo
# Estado inteiro (motor, memórias de NPC, mapa, diário, imagens, referências e
# vozes permitidas). Formato e limites: app/portability.py.
from fastapi import Query  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402
from starlette.background import BackgroundTask  # noqa: E402

from app import db, portability  # noqa: E402


def _owned_adventure(adventure_id: str, user: str) -> dict:
    with db.session() as conn:
        adv = db.get_adventure(conn, adventure_id)
    if not adv:
        raise GameError.not_found(f"adventure {adventure_id} not found")
    if not db.is_adventure_owner(adv, user):
        raise GameError(403, "forbidden", "só o dono pode salvar ou duplicar esta aventura")
    return adv


def _package_error(exc: portability.PackageError) -> GameError:
    status = 413 if exc.code == "package_limit" else 507 if exc.code == "insufficient_disk" else 400
    return GameError(status, exc.code, exc.message)


@router.get("/adventures/{adventure_id}/package")
def export_native_package(adventure_id: str,
                          media: bool = Query(default=True),
                          voices: bool = Query(default=True),
                          info: auth.AuthInfo = Depends(auth.require_auth)) -> FileResponse:
    """Pacote nativo versionado (.zip com manifest.json + state.json + assets)."""
    _owned_adventure(adventure_id, info.user)
    path, title, _manifest = portability.export_package(adventure_id, user=info.user, media=media, voices=voices)
    quoted = urllib.parse.quote(f"{title}.aidl.zip")
    return FileResponse(
        path, media_type="application/zip",
        headers={"Content-Disposition":
                 f"attachment; filename=\"adventure.aidl.zip\"; filename*=UTF-8''{quoted}"},
        background=BackgroundTask(path.unlink, missing_ok=True),
    )


class DuplicateBody(BaseModel):
    title: str | None = Field(default=None, max_length=200)


@router.post("/adventures/{adventure_id}/duplicate", status_code=201)
def duplicate_adventure(adventure_id: str, body: DuplicateBody | None = None,
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Ramo independente: ids, arquivos e estado próprios; a original não muda."""
    _owned_adventure(adventure_id, info.user)
    title = (body.title or "").strip() if body else ""
    try:
        return portability.duplicate(adventure_id, user=info.user, title=title or None)
    except portability.PackageError as exc:
        raise _package_error(exc) from exc


@router.post("/import/package", status_code=201)
def import_package(file: UploadFile = File(...),
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Restaura um pacote nativo. Um ZIP do AI Dungeon cai no importador legado."""
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise GameError.bad_request("invalid_backup", "expected a .zip file")
    tmp = tempfile.mkdtemp(prefix="aidl_restore_")
    try:
        zip_path = Path(tmp) / "package.zip"
        try:
            portability.copy_upload(file.file, zip_path)
            if portability.sniff_native(zip_path):
                return portability.restore_package(zip_path, user=info.user)
        except portability.PackageError as exc:
            raise _package_error(exc) from exc
        try:
            return importer.import_zip(zip_path, owner=info.user)
        except importer.BackupFormatError as exc:
            raise GameError.bad_request("invalid_backup", str(exc)) from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
