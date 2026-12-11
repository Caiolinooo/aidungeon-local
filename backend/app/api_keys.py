"""Chaves de API para ferramentas de autor.

Uma chave vale como o usuário que a criou, mas só nas rotas de cenário, mundo
e mods: não joga, não lê partidas, não mexe em configurações e não cria outras
chaves. O banco guarda só o hash; o texto da chave aparece uma vez, na criação.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3

from app import db
from app.errors import GameError

PREFIX = "aidl_"
SCOPE = "author"
MAX_ACTIVE = 10
# Rotas que uma chave alcança: cenários (com o mundo de cada um) e mods.
_PATHS = ("/api/scenarios", "/api/mods")


def is_key(token: str) -> bool:
    return (token or "").startswith(PREFIX)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def path_allowed(path: str) -> bool:
    return any(path == base or path.startswith(base + "/") for base in _PATHS)


def _view(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "label": row["label"] or "", "prefix": row["prefix"] or "", "scope": row["scope"],
            "created_at": row["created_at"], "last_used_at": row["last_used_at"], "revoked_at": row["revoked_at"]}


def list_for(conn: sqlite3.Connection, user: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM api_keys WHERE user=? ORDER BY created_at DESC, id DESC LIMIT 50", (user,)).fetchall()
    return [_view(row) for row in rows]


def create(conn: sqlite3.Connection, user: str, label: str = "") -> dict:
    """Cria a chave e devolve o texto dela em `key`: é a única vez que ele aparece."""
    active = conn.execute(
        "SELECT COUNT(*) AS n FROM api_keys WHERE user=? AND revoked_at IS NULL", (user,)).fetchone()["n"]
    if active >= MAX_ACTIVE:
        raise GameError(409, "too_many_keys", f"Você já tem {MAX_ACTIVE} chaves ativas. Revogue uma antes de criar outra.")
    key = PREFIX + secrets.token_urlsafe(30)
    key_id = db.new_id()
    conn.execute(
        "INSERT INTO api_keys(id, user, key_hash, label, prefix, scope, created_at) VALUES(?,?,?,?,?,?,?)",
        (key_id, user, _hash(key), " ".join((label or "").split())[:60], key[:len(PREFIX) + 4], SCOPE, db.utcnow()))
    row = conn.execute("SELECT * FROM api_keys WHERE id=?", (key_id,)).fetchone()
    return {**_view(row), "key": key}


def revoke(conn: sqlite3.Connection, user: str, key_id: str) -> dict:
    row = conn.execute("SELECT * FROM api_keys WHERE id=? AND user=?", (key_id, user)).fetchone()
    if not row:
        raise GameError.not_found("chave não encontrada")
    if not row["revoked_at"]:
        conn.execute("UPDATE api_keys SET revoked_at=? WHERE id=?", (db.utcnow(), key_id))
    return _view(conn.execute("SELECT * FROM api_keys WHERE id=?", (key_id,)).fetchone())


def resolve(token: str, path: str, admin_user: str = "") -> str | None:
    """Usuário dono da chave, ou None se ela não vale para este caminho."""
    from app import users
    if not is_key(token) or not path_allowed(path):
        return None
    with db.session() as conn:
        row = conn.execute(
            "SELECT id, user FROM api_keys WHERE key_hash=? AND revoked_at IS NULL", (_hash(token),)).fetchone()
        if not row:
            return None
        # Conta apagada leva as chaves junto.
        if row["user"] != admin_user and users.get_user(conn, row["user"]) is None:
            return None
        conn.execute("UPDATE api_keys SET last_used_at=? WHERE id=?", (db.utcnow(), row["id"]))
        return row["user"]
