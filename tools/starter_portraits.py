#!/usr/bin/env python3
"""Rostos dos NPCs dos mundos originais (backend/app/starter_portraits.py).

Na pasta backend:
  PYTHONPATH=. python ../tools/starter_portraits.py generate --out DIR
      Pinta no ComfyUI local configurado no jogo, uma imagem por vez e só com
      a fila vazia e nenhum job do jogo ativo; se aparecer trabalho de
      jogador, espera e desiste depois de --wait segundos. Pula o que já existe.
  PYTHONPATH=. python ../tools/starter_portraits.py backfill [--db CAMINHO]
      Dá o rosto original às aventuras já existentes (só NPCs intocados).
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from urllib.parse import urlsplit
from pathlib import Path


def _busy(conn, base_url: str) -> str:
    import httpx
    with httpx.Client(trust_env=False, timeout=5) as client:
        queue = client.get(base_url.rstrip("/") + "/queue").json()
    if queue.get("queue_running") or queue.get("queue_pending"):
        return "fila do ComfyUI ocupada"
    row = conn.execute("SELECT COUNT(*) FROM jobs WHERE status IN"
                       " ('pending','preparing','running')").fetchone()
    return f"{row[0]} job(s) do jogo ativos" if row[0] else ""


def _wait_idle(base_url: str, limit: float) -> bool:
    from app import db
    deadline = time.monotonic() + limit
    while True:
        with db.session() as conn:
            reason = _busy(conn, base_url)
        if not reason:
            return True
        if time.monotonic() >= deadline:
            print(f"suspenso: {reason}", flush=True)
            return False
        time.sleep(10)


def generate(out: Path, wait: float, only: set[str]) -> int:
    from PIL import Image
    from app import db, image_client, starter_portraits as sp
    with db.session() as conn:
        cfg = image_client.effective_settings(conn)
    url = urlsplit(str(cfg.get("comfyui_base_url", "")))
    if cfg.get("provider") != "comfyui" or url.scheme not in ("http", "https") or url.hostname not in (
            "127.0.0.1", "::1", "localhost"):
        print("recusado: só gera no ComfyUI local", file=sys.stderr)
        return 2
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        cfg = {**cfg, "storage_dir": tmp}
        for (world, title), (slug, _text) in sp.PORTRAITS.items():
            target = out / f"{slug}.webp"
            if target.is_file() or (only and slug not in only):
                continue
            if not _wait_idle(cfg["comfyui_base_url"], wait):
                return 3
            started = time.monotonic()
            meta = image_client.generate_image(
                cfg, sp.prompt_for(world, title), adventure_id="retratos",
                image_id=slug, width=832, height=1216)
            with Image.open(meta["file_path"]) as im:
                im.convert("RGB").save(target, format="WEBP", quality=82, method=6)
            print(f"{slug} {meta['width']}x{meta['height']} "
                  f"{time.monotonic() - started:.0f}s", flush=True)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("generate", "backfill"))
    parser.add_argument("--db", help="banco SQLite (padrão: AIDUNGEON_DB_PATH ou data/aidungeon.db)")
    parser.add_argument("--out", help="pasta dos WebP (padrão: a do módulo)")
    parser.add_argument("--wait", type=float, default=600, help="segundos esperando a GPU livre")
    parser.add_argument("--only", default="", help="slugs separados por vírgula")
    args = parser.parse_args()
    if args.db:
        os.environ["AIDUNGEON_DB_PATH"] = args.db
    from app import db, starter_portraits as sp
    if args.command == "generate":
        only = {s.strip() for s in args.only.split(",") if s.strip()}
        return generate(Path(args.out) if args.out else sp.HERE, args.wait, only)
    with db.session() as conn:
        print(f"{sp.backfill(conn)} rosto(s) instalados")
    return 0


if __name__ == "__main__":
    sys.exit(main())
