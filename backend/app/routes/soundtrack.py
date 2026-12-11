"""Trilha no servidor: biblioteca por mundo e por campanha.

- GET    /scenarios/{sid}/soundtrack              faixas do mundo (dono ou admin)
- POST   /scenarios/{sid}/soundtrack/tracks       enviar faixa
- POST   /scenarios/{sid}/soundtrack/generate     pedir uma tomada ao modelo de música
- GET    /adventures/{aid}/soundtrack             faixas da campanha, do mundo e o que toca agora
- POST   /adventures/{aid}/soundtrack/tracks      enviar faixa (dono da aventura)
- POST   /adventures/{aid}/soundtrack/generate    pedir uma tomada
- PATCH  /soundtrack/tracks/{tid}                 renomear, escolher o uso
- DELETE /soundtrack/tracks/{tid}
- GET    /soundtrack/tracks/{tid}/file            ouvir; ?download=1 baixa
- GET|PUT /settings/music                         endpoint do modelo de música (PUT só admin)

Ouve quem joga a aventura (ou uma aventura criada daquele mundo); mexe só o
dono da aventura ou do cenário, ou o admin.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, Form, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import access, auth, db, media_jobs, music_gen, soundtrack
from app.errors import GameError
from app.users import is_admin

router = APIRouter()


def _managed_scenario(conn, scenario_id: str, username: str) -> dict:
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        raise GameError.not_found(f"scenario {scenario_id} not found")
    if not access.can_manage(username, scenario["owner"]):
        raise GameError(403, "forbidden", "only the owner or admin can change this scenario")
    return scenario


def _adventure(conn, adventure_id: str, username: str, *, owner: bool = False) -> dict:
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure or not db.can_access_adventure(conn, adventure, username):
        raise GameError.not_found(f"adventure {adventure_id} not found")
    if owner and not db.is_adventure_owner(adventure, username):
        raise GameError(403, "forbidden", "only the adventure owner can change its soundtrack")
    return adventure


def _can_edit(conn, track: dict, username: str) -> bool:
    if track["adventure_id"]:
        return db.is_adventure_owner(db.get_adventure(conn, track["adventure_id"]), username)
    scenario = db.get_scenario(conn, track["scenario_id"] or "")
    return bool(scenario) and access.can_manage(username, scenario["owner"])


def _can_hear(conn, track: dict, username: str) -> bool:
    if track["adventure_id"]:
        return db.can_access_adventure(conn, db.get_adventure(conn, track["adventure_id"]), username)
    if _can_edit(conn, track, username):
        return True
    rows = conn.execute("SELECT id FROM adventures WHERE scenario_id=?", (track["scenario_id"],))
    return any(db.can_access_adventure(conn, db.get_adventure(conn, row["id"]), username)
               for row in rows.fetchall())


def _track(conn, track_id: str, username: str, *, edit: bool = False) -> dict:
    track = soundtrack.get_track(conn, track_id)
    if not track or not _can_hear(conn, track, username):
        raise GameError.not_found(f"track {track_id} not found")
    if edit and not _can_edit(conn, track, username):
        raise GameError(403, "forbidden", "only the owner or admin can change this track")
    return track


def _jobs(conn, **scope) -> list[dict]:
    return [
        {"id": job["id"], "status": job["status"], "error": job["error"],
         "name": (job["payload"] or {}).get("name") or "", "created_at": job["created_at"],
         "track_id": ((job["result"] or {}).get("track") or {}).get("id")}
        for job in media_jobs.list_jobs(conn, type_="music", limit=12, **scope)
    ]


def _library(conn, tracks: list[dict], **scope) -> dict:
    return {
        "tracks": [soundtrack.public_track(track) for track in tracks],
        "uses": [{"id": use, "label": soundtrack.USE_LABEL[use]} for use in soundtrack.USES],
        "generation": bool(music_gen.endpoint(conn)),
        "jobs": _jobs(conn, **scope),
        "max_bytes": soundtrack.MAX_BYTES,
    }


def _read(file: UploadFile | None) -> bytes:
    return file.file.read(soundtrack.MAX_BYTES + 1) if file else b""


class GenerateBody(BaseModel):
    prompt: str = Field(min_length=1, max_length=600)
    name: str = Field(default="", max_length=80)
    seconds: int | None = Field(default=None, ge=1, le=3600)


class TrackPatch(BaseModel):
    name: str | None = Field(default=None, max_length=80)
    use: str | None = Field(default=None, max_length=120)


class MusicSettings(BaseModel):
    endpoint: str = Field(default="", max_length=400)


# ------------------------------------------------------------------- mundo
@router.get("/scenarios/{scenario_id}/soundtrack")
def get_world_soundtrack(scenario_id: str,
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        return _library(conn, soundtrack.list_tracks(conn, scenario_id=scenario_id),
                        scenario_id=scenario_id)


@router.post("/scenarios/{scenario_id}/soundtrack/tracks", status_code=201)
def post_world_track(scenario_id: str, file: UploadFile = File(...),
                     name: str = Form(default="", max_length=80),
                     use: str = Form(default="", max_length=120),
                     duration: float | None = Form(default=None),
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    content = _read(file)
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        track = soundtrack.save_track(
            conn, owner=info.user, content=content, filename=file.filename or "", name=name,
            use=use, scenario_id=scenario_id, duration=duration)
        return soundtrack.public_track(track)


@router.post("/scenarios/{scenario_id}/soundtrack/generate", status_code=202)
def post_world_generate(scenario_id: str, body: GenerateBody,
                        info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _managed_scenario(conn, scenario_id, info.user)
        job = music_gen.request(conn, owner=info.user, prompt=body.prompt, name=body.name,
                                seconds=body.seconds, scenario_id=scenario_id)
        return {"job_id": job["id"], "status": job["status"]}


# ---------------------------------------------------------------- campanha
@router.get("/adventures/{adventure_id}/soundtrack")
def get_adventure_soundtrack(adventure_id: str,
                             info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        adventure = _adventure(conn, adventure_id, info.user)
        library = _library(conn, soundtrack.list_tracks(conn, adventure_id=adventure_id),
                           adventure_id=adventure_id)
        world = (soundtrack.list_tracks(conn, scenario_id=adventure["scenario_id"])
                 if adventure.get("scenario_id") else [])
        library["world_tracks"] = [soundtrack.public_track(track) for track in world]
        library["can_edit"] = db.is_adventure_owner(adventure, info.user)
        library["now"] = soundtrack.resolve(conn, adventure, info.user)
        return library


@router.post("/adventures/{adventure_id}/soundtrack/tracks", status_code=201)
def post_adventure_track(adventure_id: str, file: UploadFile = File(...),
                         name: str = Form(default="", max_length=80),
                         use: str = Form(default="", max_length=120),
                         duration: float | None = Form(default=None),
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    content = _read(file)
    with db.session() as conn:
        _adventure(conn, adventure_id, info.user, owner=True)
        track = soundtrack.save_track(
            conn, owner=info.user, content=content, filename=file.filename or "", name=name,
            use=use, adventure_id=adventure_id, duration=duration)
        return soundtrack.public_track(track)


@router.post("/adventures/{adventure_id}/soundtrack/generate", status_code=202)
def post_adventure_generate(adventure_id: str, body: GenerateBody,
                            info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _adventure(conn, adventure_id, info.user, owner=True)
        job = music_gen.request(conn, owner=info.user, prompt=body.prompt, name=body.name,
                                seconds=body.seconds, adventure_id=adventure_id)
        return {"job_id": job["id"], "status": job["status"]}


# ------------------------------------------------------------------ faixas
@router.patch("/soundtrack/tracks/{track_id}")
def patch_track(track_id: str, body: TrackPatch,
                info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        _track(conn, track_id, info.user, edit=True)
        return soundtrack.public_track(
            soundtrack.update_track(conn, track_id, name=body.name, use=body.use))


@router.delete("/soundtrack/tracks/{track_id}", status_code=204)
def delete_track(track_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> Response:
    with db.session() as conn:
        _track(conn, track_id, info.user, edit=True)
        soundtrack.delete_track(conn, track_id)
    return Response(status_code=204)


@router.get("/soundtrack/tracks/{track_id}/file")
def get_track_file(track_id: str, download: bool = Query(default=False),
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> FileResponse:
    with db.session() as conn:
        track = _track(conn, track_id, info.user)
    path = soundtrack.track_path(track)
    safe = "".join(ch for ch in track["name"] if ch.isalnum() or ch in " -_").strip() or "faixa"
    return FileResponse(
        path, media_type=track["mime"],
        filename=f"{safe}{path.suffix}" if download else None)


# ------------------------------------------------------------ configuração
@router.get("/settings/music")
def get_music_settings(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        endpoint = music_gen.endpoint(conn)
    admin = is_admin(info.user)
    return {"enabled": bool(endpoint), "endpoint": endpoint if admin else "", "can_configure": admin}


@router.put("/settings/music")
def put_music_settings(body: MusicSettings,
                       info: auth.AuthInfo = Depends(access.require_admin)) -> dict:
    with db.session() as conn:
        endpoint = music_gen.set_endpoint(conn, body.endpoint)
    return {"enabled": bool(endpoint), "endpoint": endpoint, "can_configure": True}
