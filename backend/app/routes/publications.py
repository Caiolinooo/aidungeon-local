"""Router /api/publications — catálogo, versões, like e remix.

Owner, em main.py, junto dos outros routers protegidos:

    from app.routes import publications as publication_routes
    publication_routes.register(app)

Ou, no mesmo estilo de scenarios:

    app.include_router(publication_routes.router, prefix="/api/publications",
                       tags=["publications"], dependencies=_protected)

As rotas já exigem Bearer. Models ficam neste arquivo, não em schemas.py.
"""

from __future__ import annotations

import httpx
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from app import auth, community, db, publications, voyage_catalog, voyage_index

log = logging.getLogger("app.publications")

router = APIRouter()


class PublishRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=20)
    source_id: str = Field(min_length=1, max_length=80)
    cover_image: str | None = Field(default=None, max_length=2000)
    # Vitrine: sobrepõem o que vem da origem e entram no snapshot da versão.
    title: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=20)
    # Controles do autor (os mesmos do PATCH), já na primeira publicação.
    status: str | None = Field(default=None, max_length=20)
    visibility: str | None = Field(default=None, max_length=20)
    remixable: bool | None = None
    content_rating: str | None = Field(default=None, max_length=10)
    long_description: str | None = Field(default=None, max_length=8000)


class PublicationPatch(BaseModel):
    status: str | None = Field(default=None, max_length=20)
    visibility: str | None = Field(default=None, max_length=20)
    remixable: bool | None = None
    content_rating: str | None = Field(default=None, max_length=10)
    long_description: str | None = Field(default=None, max_length=8000)
    pinned: bool | None = None


class FeedbackRequest(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)
    version: int | None = Field(default=None, ge=1)
    adventure_id: str | None = Field(default=None, max_length=80)
    turn_seq: int | None = Field(default=None, ge=0)


class ReplyRequest(BaseModel):
    text: str = Field(default="", max_length=2000)


class RemixRequest(BaseModel):
    version: int | None = Field(default=None, ge=1)
    title: str | None = Field(default=None, max_length=200)


class VersionMeta(BaseModel):
    version: int
    content_hash: str
    cover_image: str = ""
    created_at: str


class PublicationSummary(BaseModel):
    id: str
    kind: str
    source_id: str
    owner: str
    title: str
    description: str = ""
    cover_image: str = ""
    tags: list[str] = []
    latest_version: int
    selected_version: int
    like_count: int = 0
    has_world: bool = False
    liked: bool = False
    content_hash: str = ""
    created_at: str
    updated_at: str
    status: str = "published"
    visibility: str = "public"
    remixable: bool = True
    content_rating: str = "livre"
    pinned: bool = False
    has_mods: bool = False
    bookmarked: bool = False
    following: bool = False
    play_count: int = 0
    remix_count: int = 0
    rating_avg: float | None = None
    rating_count: int = 0


class PublicationDetail(PublicationSummary):
    created: bool = False
    snapshot: dict[str, Any]
    versions: list[VersionMeta]
    long_description: str = ""
    played: bool = False
    can_edit: bool = False


class BookmarkResult(BaseModel):
    publication_id: str
    bookmarked: bool


class LikeResult(BaseModel):
    publication_id: str
    liked: bool
    likes: int


class RemixResult(BaseModel):
    scenario_id: str
    parent_publication_id: str
    parent_version: int
    title: str
    scenario: dict[str, Any]


class DeleteResult(BaseModel):
    deleted: bool
    id: str


def register(app) -> None:
    """Monta o router uma vez. O owner pode chamar isto em main.py."""
    for route in app.routes:
        path = getattr(route, "path", "") or ""
        if path.startswith("/api/publications"):
            return
    app.include_router(router, prefix="/api/publications", tags=["publications"])


@router.get("", response_model=list[PublicationSummary])
def list_publications(q: str | None = Query(default=None, max_length=200),
                      tag: str | None = Query(default=None, max_length=80),
                      sort: str = "new",
                      limit: int = Query(default=100, ge=1, le=200),
                      tags: str | None = Query(default=None, max_length=400),
                      author: str | None = Query(default=None, max_length=40),
                      rating: str | None = Query(default=None, max_length=40),
                      mods: bool = False, bookmarked: bool = False,
                      following: bool = False, revised: bool = False, mine: bool = False,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> list[dict]:
    """`q` aceita "frase exata"; `tags` e `rating` são listas separadas por vírgula."""
    with db.session() as conn:
        return publications.list_publications(
            conn, q=q, tag=tag, sort=sort, viewer=info.user, limit=limit,
            tags=tags, author=author, rating=rating, mods=mods, bookmarked=bookmarked,
            following=following, revised=revised, mine=mine,
        )


@router.post("", response_model=PublicationDetail)
def publish(body: PublishRequest, response: Response,
            info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    log.info("publications: %s publica %s %s", info.user, body.kind, body.source_id)
    with db.session() as conn:
        result = publications.publish(
            conn,
            actor=info.user,
            kind=body.kind,
            source_id=body.source_id,
            cover_image=body.cover_image,
            overrides=body.model_dump(include={"title", "description", "tags"},
                                      exclude_none=True),
            controls=body.model_dump(
                include={"status", "visibility", "remixable", "content_rating",
                         "long_description"}, exclude_none=True),
        )
    response.status_code = 201 if result.get("created") else 200
    return result


def _hide_world(result: dict, viewer: str) -> dict:
    """O JSON de mundo tem segredos de arco: só o dono da publicação o lê.
    Quem joga recebe o mundo instalado na aventura, sem ver o JSON."""
    from app.sim import world
    snapshot = result.get("snapshot")
    if isinstance(snapshot, dict) and isinstance(snapshot.get("world_config"), dict):
        snapshot = dict(snapshot)
        # O resumo (o que o mundo traz) é público; o JSON, só do dono.
        snapshot["world_summary"] = world.summary(snapshot["world_config"])
        snapshot["has_world"] = True
        if result.get("owner") != viewer:
            snapshot.pop("world_config", None)
        result = {**result, "snapshot": snapshot, "has_world": True}
    return result


@router.get("/voyage/search")
def voyage_search(q: str = Query("", max_length=120),
                  genre: str = Query("", max_length=40),
                  rating: str = Query("", max_length=20),
                  described: bool = True,
                  sort: str = Query("", max_length=20),
                  page: int = Query(1, ge=1, le=10000),
                  per_page: int = Query(24, ge=1, le=60),
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Busca na listagem pública do Voyage, por texto, gênero e classificação.

    O índice é lido em segundo plano na primeira busca e uma vez por dia.
    """
    voyage_index.ensure_fresh()
    return voyage_index.search(q=q, genre=genre, rating=rating, described=described,
                               sort=sort, page=page, per_page=per_page)


@router.post("/voyage/refresh", status_code=202)
def voyage_refresh(info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Pede uma leitura nova da listagem (no máximo uma por minuto)."""
    voyage_index.ensure_fresh(force=True)
    return voyage_index.search(per_page=1)["index"]


@router.get("/{publication_id}", response_model=PublicationDetail)
def get_publication(publication_id: str,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return _hide_world(
            publications.get_publication(conn, publication_id, viewer=info.user), info.user)


@router.get("/{publication_id}/versions/{version}", response_model=PublicationDetail)
def get_publication_version(publication_id: str, version: int,
                            info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return _hide_world(publications.get_publication(
            conn, publication_id, viewer=info.user, version=version,
        ), info.user)


@router.patch("/{publication_id}", response_model=PublicationDetail)
def patch_publication(publication_id: str, body: PublicationPatch,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Estado, visibilidade, remix, classificação, texto longo e destaque."""
    with db.session() as conn:
        return _hide_world(publications.update_publication(
            conn, publication_id, actor=info.user,
            changes=body.model_dump(exclude_none=True),
        ), info.user)


@router.put("/{publication_id}/bookmark", response_model=BookmarkResult)
def bookmark_publication(publication_id: str,
                         info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return publications.bookmark_publication(
            conn, publication_id, actor=info.user, saved=True)


@router.delete("/{publication_id}/bookmark", response_model=BookmarkResult)
def unbookmark_publication(publication_id: str,
                           info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return publications.bookmark_publication(
            conn, publication_id, actor=info.user, saved=False)


@router.get("/{publication_id}/feedback")
def list_feedback(publication_id: str,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return community.list_feedback(conn, publication_id, viewer=info.user)


@router.post("/{publication_id}/feedback", status_code=201)
def post_feedback(publication_id: str, body: FeedbackRequest,
                  info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Nota de 1 a 5 e comentário de quem jogou; versão e turno são opcionais."""
    with db.session() as conn:
        return community.add_feedback(
            conn, publication_id, actor=info.user, rating=body.rating,
            comment=body.comment, version=body.version,
            adventure_id=body.adventure_id, turn_seq=body.turn_seq,
        )


@router.put("/{publication_id}/feedback/{feedback_id}/reply")
def reply_feedback(publication_id: str, feedback_id: str, body: ReplyRequest,
                   info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return community.reply_feedback(
            conn, publication_id, feedback_id, actor=info.user, text=body.text)


@router.delete("/{publication_id}/feedback/{feedback_id}")
def delete_feedback(publication_id: str, feedback_id: str,
                    info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        community.delete_feedback(conn, publication_id, feedback_id, actor=info.user)
    return {"deleted": True, "id": feedback_id}


@router.get("/{publication_id}/analytics")
def publication_analytics(publication_id: str,
                          info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    """Números do autor: partidas, turnos, finais e nota por versão."""
    with db.session() as conn:
        return community.analytics(conn, publication_id, actor=info.user)


@router.delete("/{publication_id}", response_model=DeleteResult)
def delete_publication(publication_id: str,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        publications.delete_publication(conn, publication_id, actor=info.user)
    return {"deleted": True, "id": publication_id}


@router.post("/{publication_id}/like", response_model=LikeResult)
def like_publication(publication_id: str,
                     info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return publications.like_publication(conn, publication_id, actor=info.user)


@router.delete("/{publication_id}/like", response_model=LikeResult)
def unlike_publication(publication_id: str,
                       info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    with db.session() as conn:
        return publications.unlike_publication(conn, publication_id, actor=info.user)


@router.post("/{publication_id}/remix", response_model=RemixResult, status_code=201)
def remix_publication(publication_id: str, body: RemixRequest | None = None,
                      info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    payload = body or RemixRequest()
    with db.session() as conn:
        return publications.remix(
            conn,
            publication_id,
            actor=info.user,
            version=payload.version,
            title=payload.title,
        )


@router.post("/voyage/setup/{world_id}")
def voyage_setup(world_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> dict:
    import re
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", world_id):
        raise HTTPException(422, "Identificador de mundo inválido.")
    try:
        return voyage_catalog.read_setup(world_id)
    except httpx.HTTPError as exc:
        raise HTTPException(502, "O Atlas do Voyage está indisponível.") from exc
