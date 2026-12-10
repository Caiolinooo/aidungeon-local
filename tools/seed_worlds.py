#!/usr/bin/env python3
"""Publica os mundos originais (backend/app/starter_worlds) no Catálogo.

Uso, na pasta backend:  PYTHONPATH=. python ../tools/seed_worlds.py --owner Caio [--db CAMINHO]
Idempotente: o cenário é achado pelo título e dono; publicar sem mudança não
cria versão nova.
"""

from __future__ import annotations

import argparse
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True, help="usuário dono dos cenários e publicações")
    parser.add_argument("--db", help="banco SQLite (padrão: AIDUNGEON_DB_PATH ou data/aidungeon.db)")
    parser.add_argument("--missing-only", action="store_true",
                        help="instala mundos ausentes e capas oficiais que faltam, preservando rascunhos existentes")
    args = parser.parse_args()
    if args.db:
        os.environ["AIDUNGEON_DB_PATH"] = args.db
    from app import db, starter_worlds
    with db.session() as conn:
        rows = starter_worlds.seed(conn, args.owner, missing_only=args.missing_only)
    for row in rows:
        state = "nova versão" if row["created"] else "sem mudança"
        print(f"{row['title']}: publicação {row['publication_id']} v{row['version']} ({state})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
