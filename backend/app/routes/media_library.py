"""Ponto único de registro das rotas de mídia (galeria, mídia de mundo, trilha).

`main.py` inclui `router` (com Bearer) e `public_router` (capas publicadas,
servidas a <img> sem cabeçalho). Rotas novas de mídia entram aqui.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.routes import gallery, soundtrack, world_media, world_voices

router = APIRouter()
public_router = APIRouter()

router.include_router(gallery.router)
router.include_router(world_media.router)
router.include_router(soundtrack.router)
router.include_router(world_voices.router)
public_router.include_router(world_media.public_router)
