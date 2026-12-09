"""Catálogo privado da conta e escalação de uma cópia do NPC em uma aventura."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app import auth, character_catalog as catalog, db, events
from app.catalog_sources import public_url

router = APIRouter()
CardID = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


def _links(values):
    urls = [public_url(value) for value in values]
    if any(not url for url in urls):
        raise ValueError("Envie links HTTPS públicos para as referências.")
    return list(dict.fromkeys(urls))


Links = Annotated[list[str], Field(max_length=12), AfterValidator(_links)]


class CreateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1, max_length=160)
    brief: str = Field(default="", max_length=4000)
    public_figure: bool = False
    references: Links = Field(default_factory=list)
    voice: str | None = Field(default=None, max_length=160)
    prepare: bool = True
    source_adventure_id: CardID | None = None
    source_card_id: CardID | None = None

    @model_validator(mode="after")
    def _source(self):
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
def create_entry(body: CreateEntry, info: auth.AuthInfo = Depends(auth.require_auth)):
    with _write() as (conn, written):
        return catalog.create(conn, info.user, body, written)


@router.post("/character-catalog/{entry_id}/prepare")
def prepare_entry(entry_id: str, info: auth.AuthInfo = Depends(auth.require_auth)):
    with _write() as (conn, _):
        return catalog.prepare(conn, info.user, entry_id)


@router.patch("/character-catalog/{entry_id}")
def update_entry(entry_id: str, body: UpdateEntry, info: auth.AuthInfo = Depends(auth.require_auth)):
    with _write() as (conn, _):
        return catalog.update(conn, info.user, entry_id, body.model_dump(exclude_none=True))


@router.post("/adventures/{adventure_id}/character-catalog/{entry_id}/cast")
def cast_entry(adventure_id: str, entry_id: str, body: CastEntry | None = None,
               info: auth.AuthInfo = Depends(auth.require_auth)):
    with _write() as (conn, written):
        card, created = catalog.cast(conn, info.user, adventure_id, entry_id,
                                     body.memory_from_card_id if body else None, written)
    if created:
        events.publish(adventure_id, "card_changed", {"card_id": card["id"], "action": "created"})
    return card
