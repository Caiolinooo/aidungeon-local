"""Catálogo privado da conta e escalação de uma cópia do NPC em uma aventura."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app import auth, catalog_identity, character_catalog as catalog, db, events, saved_heroes
from app.catalog_sources import public_url
from app.deps import get_http_transport

router = APIRouter()
CardID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
IdentityMode = Literal["auto", "public", "private", "fictional"]


def _links(values):
    urls = [public_url(value) for value in values]
    if any(not url for url in urls):
        raise ValueError("Envie links HTTPS públicos para as referências.")
    return list(dict.fromkeys(urls))


Links = Annotated[list[str], Field(max_length=12), AfterValidator(_links)]


class CreateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(default="", max_length=160)
    brief: str = Field(default="", max_length=4000)
    public_figure: bool = False
    identity_mode: IdentityMode = "auto"
    references: Links = Field(default_factory=list)
    voice: str | None = Field(default=None, max_length=160)
    prepare: bool = True
    source_adventure_id: CardID | None = None
    source_card_id: CardID | None = None

    @model_validator(mode="after")
    def _source(self):
        if not (self.name or self.brief):
            raise ValueError("Escreva o nome ou o pedido de criação do personagem.")
        if bool(self.source_adventure_id) != bool(self.source_card_id):
            raise ValueError("Informe a aventura e o NPC de origem juntos.")
        if self.source_card_id and not self.brief:
            raise ValueError("Escreva um perfil independente da história de origem.")
        return self


class UpdateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    brief: str | None = Field(default=None, max_length=4000)
    references: Links | None = None
    voice: str | None = Field(default=None, max_length=160)
    auto_prepare: bool | None = None
    identity_mode: IdentityMode | None = None
    reference_description: str | None = Field(default=None, max_length=2000)


class CastEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    memory_from_card_id: CardID | None = None


@contextmanager
def _write():
    # SQLite serializa a escolha do estúdio e o elenco único por aventura.
    # Só as fotos enviadas têm novos arquivos, todos com o id do novo card.
    written = []
    try:
        with db.session() as conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn, written
    except Exception:
        for path in written:
            if path is not None:
                path.unlink(missing_ok=True)
        raise


@router.get("/character-catalog")
def list_entries(info: auth.AuthInfo = Depends(auth.require_auth)):
    with db.session() as conn:
        return catalog.entries(conn, info.user)


@router.post("/character-catalog", status_code=201)
def create_entry(body: CreateEntry, info: auth.AuthInfo = Depends(auth.require_auth), transport=Depends(get_http_transport)):
    mode = "public" if body.public_figure and body.identity_mode == "auto" else body.identity_mode
    identity = None
    if body.source_card_id or body.voice:
        with db.session() as conn:
            if body.source_card_id:
                catalog.source_card(conn, info.user, body)
            if body.voice:
                catalog.require_voice(conn, info.user, body.voice)
    if not body.source_card_id or mode != "auto":
        identity = catalog_identity.resolve(body.name, body.brief, hint=mode, transport=transport)
    with _write() as (conn, written):
        return catalog.create(conn, info.user, body, written, identity=identity, mode=mode)


@router.post("/character-catalog/{entry_id}/prepare")
def prepare_entry(entry_id: str, info: auth.AuthInfo = Depends(auth.require_auth)):
    with _write() as (conn, _):
        return catalog.prepare(conn, info.user, entry_id)


@router.patch("/character-catalog/{entry_id}")
def update_entry(entry_id: str, body: UpdateEntry, info: auth.AuthInfo = Depends(auth.require_auth),
                 transport=Depends(get_http_transport)):
    changes = body.model_dump(exclude_none=True)
    with db.session() as conn:
        previous = catalog.identity_inputs(conn, info.user, entry_id)
    inputs = catalog.updated_identity_inputs(previous, changes)
    identity = None
    if inputs:
        name, brief, mode = inputs
        identity = catalog_identity.resolve(name, brief, hint=mode, transport=transport)
    with _write() as (conn, _):
        return catalog.update(conn, info.user, entry_id, changes, identity=identity, previous=previous)


@router.post("/adventures/{adventure_id}/character-catalog/{entry_id}/cast")
def cast_entry(adventure_id: str, entry_id: str, body: CastEntry | None = None,
               info: auth.AuthInfo = Depends(auth.require_auth)):
    with _write() as (conn, written):
        card, created = catalog.cast(conn, info.user, adventure_id, entry_id,
                                     body.memory_from_card_id if body else None, written)
    if created:
        events.publish(adventure_id, "card_changed", {"card_id": card["id"], "action": "created"})
    return card


# ------------------------------------------------------------ heróis salvos
class SaveHero(BaseModel):
    model_config = ConfigDict(extra="forbid")

    adventure_id: CardID
    # Leva também nível e itens. Só valem em aventura cujo anfitrião permitir.
    with_progress: bool = False
    # Atualiza um herói já salvo em vez de criar outro.
    hero_id: CardID | None = None


class UpdateHero(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str | None = Field(default=None, max_length=80)
    background: str | None = Field(default=None, max_length=4000)
    voice: str | None = Field(default=None, max_length=160)
    class_role: str | None = Field(default=None, max_length=80)
    appearance: str | None = Field(default=None, max_length=4000)
    forget_progress: bool = False


@router.get("/heroes")
def list_heroes(info: auth.AuthInfo = Depends(auth.require_auth)):
    """Meus heróis: os personagens que este usuário salvou para levar a outros mundos."""
    with db.session() as conn:
        return {"heroes": saved_heroes.list_heroes(conn, info.user)}


@router.post("/heroes", status_code=201)
def save_hero(body: SaveHero, info: auth.AuthInfo = Depends(auth.require_auth)):
    """Salva o personagem do jogador numa aventura como herói da conta."""
    with db.session() as conn:
        conn.execute("BEGIN IMMEDIATE")
        adventure = db.get_adventure(conn, body.adventure_id)
        if not adventure or not db.can_access_adventure(conn, adventure, info.user):
            from app.errors import GameError
            raise GameError.not_found("Aventura não encontrada.")
        return saved_heroes.save_from_adventure(
            conn, info.user, body.adventure_id, with_progress=body.with_progress, hero_id=body.hero_id)


@router.patch("/heroes/{hero_id}")
def update_hero(hero_id: str, body: UpdateHero, info: auth.AuthInfo = Depends(auth.require_auth)):
    with db.session() as conn:
        return saved_heroes.update(conn, info.user, hero_id, body.model_dump(exclude_unset=True))


@router.delete("/heroes/{hero_id}")
def delete_hero(hero_id: str, info: auth.AuthInfo = Depends(auth.require_auth)):
    """Apaga o herói salvo. As aventuras em que ele já entrou continuam como estão."""
    with db.session() as conn:
        saved_heroes.delete(conn, info.user, hero_id)
    return {"deleted": True, "id": hero_id}


@router.get("/heroes/{hero_id}/portrait")
def hero_portrait(hero_id: str, info: auth.AuthInfo = Depends(auth.require_auth)) -> Response:
    with db.session() as conn:
        content = saved_heroes.portrait_bytes(conn, info.user, hero_id)
    return Response(content=content, media_type="image/png",
                    headers={"Cache-Control": "private, no-store"})
