"""Tarefas do boot que não são do banco nem dos workers: limpar a lixeira
vencida e garantir os mundos originais na biblioteca."""

from __future__ import annotations

import logging
import os

from app import db, trash

log = logging.getLogger("app.startup")


def starter_worlds_enabled() -> bool:
    """AIDUNGEON_STARTER_WORLDS=0 desliga a instalação automática (testes, instalações sem os mundos)."""
    return os.environ.get("AIDUNGEON_STARTER_WORLDS", "1").strip().lower() not in ("0", "false", "no", "off")


def seed_starter_worlds(owner: str) -> list[str]:
    """Instala os mundos originais que ainda faltam. Falha aqui não derruba o boot."""
    if not owner or not starter_worlds_enabled():
        return []
    from app import starter_worlds
    try:
        with db.session() as conn:
            created = starter_worlds.ensure_seeded(conn, owner)
    except Exception as exc:  # noqa: BLE001 - o jogo sobe mesmo sem os mundos originais
        log.warning("startup: mundos originais não instalados: %s", exc)
        return []
    if created:
        log.info("startup: mundos originais instalados para %s: %s", owner, ", ".join(created))
    return created


def run(auth_cfg: dict | None) -> None:
    trash.purge_expired_at_startup()
    if auth_cfg is not None:
        seed_starter_worlds(auth_cfg["user"])
