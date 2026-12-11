"""Catálogo de mods, versões imutáveis e aplicação seletiva numa aventura.

O pacote JSON guarda cards, links, append (ai_instructions, plot_essentials,
authors_note), os três hooks de script, gatilhos (`triggers`) e trocas de
nomes e frases (`replacements`). Aplicar só insere cards e links novos,
marcados com a versão de origem, e a linha em adventure_mods.
Não atualiza card existente, action, texto da aventura nem map_state.

Append, scripts, gatilhos e trocas valem só enquanto enabled=1. Os gatilhos
ficam em `sim["triggers"]` com id `mod:<versão>:<id>`; `sync_adventure` os
põe e tira conforme os mods ligados. Desativar não apaga conteúdo. Remover
apaga só as linhas cuja origem é aquela versão.

Um mundo lista seus mods em `world_config["mods"]`; a aventura criada dele
já nasce com eles (`apply_world_mods`).

Bancos novos marcam a migration 038 sem rodá-la (o DDL também precisa estar
no schema.sql). Este módulo não cria tabela sozinho.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from typing import Any

from app import db, scripting
from app.errors import GameError
from app.users import is_admin

log = logging.getLogger("aidungeon.mods")

APPEND_FIELDS = ("ai_instructions", "plot_essentials", "authors_note")
VISIBILITIES = ("public", "private")

_MAX_CARDS = 60
_MAX_LINKS = 120
_MAX_PACKAGE_CHARS = 200_000
_MAX_TEXT = 8_000
_MAX_SCRIPT = 20_000
_MAX_TITLE = 120
_MAX_DESCRIPTION = 2_000
_MAX_TRIGGERS = 80
_MAX_TERMS = 300
_MAX_OPTIONS = 50
_MAX_WORLD_MODS = 20
# Efeitos que não dependem de missão, arco ou facção do mundo em que o mod entra.
_TRIGGER_EFFECTS = ("story", "flag", "xp", "item", "resource")
_LOCAL_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

_GUARD_UPDATE = """
CREATE TRIGGER IF NOT EXISTS mod_versions_no_update
BEFORE UPDATE ON mod_versions
BEGIN
  SELECT RAISE(ABORT, 'mod_versions are immutable');
END
"""

_GUARD_DELETE = """
CREATE TRIGGER IF NOT EXISTS mod_versions_no_delete
BEFORE DELETE ON mod_versions
BEGIN
  SELECT RAISE(ABORT, 'mod_versions are immutable');
END
"""


def install_version_guards(conn: sqlite3.Connection) -> None:
    """Impede UPDATE e DELETE em mod_versions. Idempotente.

    CREATE TRIGGER commita a transação aberta no SQLite. Chamar no início
    do session, antes de inserir conteúdo.
    """
    conn.execute(_GUARD_UPDATE)
    conn.execute(_GUARD_DELETE)


def schema_ready(conn: sqlite3.Connection) -> bool:
    try:
        names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('mods', 'mod_versions', 'adventure_mods')"
            )
        }
        if names != {"mods", "mod_versions", "adventure_mods"}:
            return False
        card_cols = {row[1] for row in conn.execute("PRAGMA table_info(story_cards)")}
        link_cols = {row[1] for row in conn.execute("PRAGMA table_info(location_links)")}
    except sqlite3.Error:
        return False
    return "origin_mod_version_id" in card_cols and "origin_mod_version_id" in link_cols


def require_schema(conn: sqlite3.Connection) -> None:
    if not schema_ready(conn):
        raise GameError(
            500,
            "schema_missing",
            "mods schema is not installed (migration 038 and schema.sql)",
        )
    install_version_guards(conn)


def canonical_json(package: dict) -> str:
    return json.dumps(package, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(package: dict) -> str:
    return hashlib.sha256(canonical_json(package).encode("utf-8")).hexdigest()


def _stable_id(kind: str, adventure_id: str, version_id: str, key: str) -> str:
    raw = f"{kind}\0{adventure_id}\0{version_id}\0{key}".encode()
    return hashlib.sha256(raw).hexdigest()[:32]


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError("expected a boolean")


def _clean_text(value: Any, field: str, limit: int, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    if field in ("title", "description", "key", "from_key", "to_key", "type"):
        text = value.strip()
    else:
        text = value
    if required and not str(value).strip():
        raise ValueError(f"{field} is required")
    if len(text) > limit:
        raise ValueError(f"{field} is too long")
    return text


def normalize_package(raw: Any) -> dict:
    """Pacote canônico. Chaves desconhecidas (actions, sim, map) são descartadas."""
    if not isinstance(raw, dict):
        raise ValueError("package must be an object")
    cards_in = raw.get("cards") or []
    links_in = raw.get("links") or []
    append_in = raw.get("append") or {}
    scripts_in = raw.get("scripts") or {}
    if not isinstance(cards_in, list) or not isinstance(links_in, list):
        raise ValueError("cards and links must be arrays")
    if not isinstance(append_in, dict) or not isinstance(scripts_in, dict):
        raise ValueError("append and scripts must be objects")
    if len(cards_in) > _MAX_CARDS:
        raise ValueError("too many cards")
    if len(links_in) > _MAX_LINKS:
        raise ValueError("too many links")

    cards: list[dict] = []
    keys: set[str] = set()
    for index, card in enumerate(cards_in):
        if not isinstance(card, dict):
            raise ValueError(f"cards[{index}] must be an object")
        key = _clean_text(card.get("key"), "key", 64, required=True)
        if any(ord(ch) < 32 for ch in key):
            raise ValueError("key must not contain control characters")
        if key in keys:
            raise ValueError(f"duplicate card key {key}")
        keys.add(key)
        triggers_in = card.get("triggers") or []
        if not isinstance(triggers_in, list):
            raise ValueError(f"cards[{index}].triggers must be an array")
        if len(triggers_in) > 32:
            raise ValueError("too many triggers")
        triggers: list[str] = []
        for trigger in triggers_in:
            if not isinstance(trigger, str):
                raise ValueError("triggers must be strings")
            item = trigger.strip()
            if not item:
                continue
            if len(item) > 80:
                raise ValueError("trigger is too long")
            triggers.append(item)
        card_type = _clean_text(card.get("type") or "other", "type", 40).strip() or "other"
        cards.append({
            "key": key,
            "title": _clean_text(card.get("title") or "", "title", 200).strip(),
            "type": card_type,
            "triggers": triggers,
            "entry": _clean_text(card.get("entry") or "", "entry", _MAX_TEXT),
            "pinned": _as_bool(card.get("pinned"), False),
        })

    links: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for index, link in enumerate(links_in):
        if not isinstance(link, dict):
            raise ValueError(f"links[{index}] must be an object")
        from_key = _clean_text(link.get("from_key"), "from_key", 64, required=True)
        to_key = _clean_text(link.get("to_key"), "to_key", 64, required=True)
        if from_key not in keys or to_key not in keys:
            raise ValueError("link keys must reference cards in the package")
        if from_key == to_key:
            raise ValueError("link cannot point at the same card")
        pair = (from_key, to_key)
        if pair in seen_pairs:
            raise ValueError("duplicate link")
        seen_pairs.add(pair)
        links.append({
            "from_key": from_key,
            "to_key": to_key,
            "travel_text": _clean_text(link.get("travel_text") or "", "travel_text", 500),
            "travel_cost": _clean_text(link.get("travel_cost") or "", "travel_cost", 80),
            "bidirectional": _as_bool(link.get("bidirectional"), True),
            "discovered": _as_bool(link.get("discovered"), False),
        })

    append: dict[str, str] = {}
    for field in APPEND_FIELDS:
        append[field] = _clean_text(append_in.get(field) or "", field, _MAX_TEXT)

    scripts: dict[str, str] = {}
    for hook in scripting.SCRIPT_HOOKS:
        script = _clean_text(scripts_in.get(hook) or "", hook, _MAX_SCRIPT)
        if script.strip():
            scripting.validate_script_ast(script)
        scripts[hook] = script

    triggers = _normalize_triggers(raw.get("triggers") or [])
    replacements = _normalize_replacements(raw.get("replacements") or {})

    package = {"cards": cards, "links": links, "append": append, "scripts": scripts}
    # Só entram quando existem: o hash dos pacotes antigos não muda.
    if triggers:
        package["triggers"] = triggers
    if replacements:
        package["replacements"] = replacements
    if (not cards and not links and not any(append.values())
            and not any(s.strip() for s in scripts.values()) and not triggers and not replacements):
        raise ValueError("package is empty")
    encoded = canonical_json(package)
    if len(encoded) > _MAX_PACKAGE_CHARS:
        raise ValueError("package is too large")
    return package


def _normalize_triggers(rows: Any) -> list[dict]:
    """Gatilhos no formato do motor (`when`/`apply`), com id local estável."""
    from app.sim import quests
    if not isinstance(rows, list):
        raise ValueError("triggers must be an array")
    if len(rows) > _MAX_TRIGGERS:
        raise ValueError("too many triggers")
    out: list[dict] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"triggers[{index}] must be an object")
        local = str(row.get("id") or f"t{index + 1}").strip()
        if not _LOCAL_ID.fullmatch(local) or local in seen:
            raise ValueError(f"triggers[{index}].id must be unique letters, digits, - or _")
        seen.add(local)
        for effect in row.get("apply") or []:
            if not isinstance(effect, dict) or effect.get("type") not in _TRIGGER_EFFECTS:
                raise ValueError(
                    f"triggers[{index}]: effects must be one of {', '.join(_TRIGGER_EFFECTS)}")
        try:
            clean = quests.normalize_trigger({**row, "id": local}, "", set())
        except quests.QuestError as exc:
            raise ValueError(f"triggers[{index}]: {exc.message}") from exc
        out.append({"id": local, "when": clean["when"], "apply": clean["apply"],
                    "recurring": clean["recurring"]})
    return out


def _normalize_replacements(raw: Any) -> dict[str, list[str]]:
    """{termo: [opções]}. Lista vazia ou opção vazia apaga o termo do texto."""
    if not isinstance(raw, dict):
        raise ValueError("replacements must be an object")
    if len(raw) > _MAX_TERMS:
        raise ValueError("too many replacements")
    out: dict[str, list[str]] = {}
    for term, options in raw.items():
        if not isinstance(term, str) or not term.strip() or len(term) > 80:
            raise ValueError("replacement terms must be text of up to 80 characters")
        if isinstance(options, str):
            options = [options]
        if not isinstance(options, list) or len(options) > _MAX_OPTIONS:
            raise ValueError(f"replacements[{term}] must be a list of up to {_MAX_OPTIONS} options")
        clean: list[str] = []
        for option in options:
            if not isinstance(option, str) or len(option) > 80 or any(ord(ch) < 32 for ch in option):
                raise ValueError(f"replacements[{term}] options must be short text")
            if option.strip() not in clean:
                clean.append(option.strip())
        out[term.strip()] = clean
    return out


def contents(package: dict | None) -> dict:
    """O que o pacote traz, em contagens, para o catálogo."""
    package = package if isinstance(package, dict) else {}
    append = package.get("append") if isinstance(package.get("append"), dict) else {}
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    return {
        "cards": len(package.get("cards") or []),
        "links": len(package.get("links") or []),
        "triggers": len(package.get("triggers") or []),
        "replacements": len(package.get("replacements") or {}),
        "instructions": sum(1 for text in append.values() if str(text or "").strip()),
        "scripts": sum(1 for text in scripts.values() if str(text or "").strip()),
    }


def _clean_title(title: str) -> str:
    text = _clean_text(title, "title", _MAX_TITLE, required=True).strip()
    return text


def _clean_visibility(value: str) -> str:
    visibility = str(value or "public").strip().lower()
    if visibility not in VISIBILITIES:
        raise ValueError("visibility must be public or private")
    return visibility


def _clean_description(value: str) -> str:
    return _clean_text(value or "", "description", _MAX_DESCRIPTION).strip()


def _loads_package(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _can_read(row: sqlite3.Row | dict, username: str) -> bool:
    if is_admin(username):
        return True
    owner = row["owner"] or ""
    if owner == username:
        return True
    return (row["visibility"] or "") == "public"


def _can_edit(row: sqlite3.Row | dict, username: str) -> bool:
    return is_admin(username) or (row["owner"] or "") == username


def _version_summary(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "version": int(row["version"]),
        "content_hash": row["content_hash"],
        "created_at": row["created_at"],
    }


def _version_detail(row: sqlite3.Row) -> dict:
    detail = _version_summary(row)
    detail["mod_id"] = row["mod_id"]
    detail["package"] = _loads_package(row["package_json"]) or {}
    return detail


def _mod_dict(row: sqlite3.Row, versions: list[dict], latest: dict | None = None) -> dict:
    return {
        "contents": contents(latest),
        "id": row["id"],
        "owner": row["owner"] or "",
        "title": row["title"] or "",
        "description": row["description"] or "",
        "visibility": row["visibility"] or "public",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "versions": versions,
    }


def _versions_for(conn: sqlite3.Connection, mod_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT id, version, content_hash, created_at FROM mod_versions "
        "WHERE mod_id=? ORDER BY version ASC",
        (mod_id,),
    ).fetchall()
    return [_version_summary(row) for row in rows]


def _latest_package(conn: sqlite3.Connection, mod_id: str) -> dict | None:
    row = conn.execute(
        "SELECT package_json FROM mod_versions WHERE mod_id=? ORDER BY version DESC LIMIT 1",
        (mod_id,),
    ).fetchone()
    return _loads_package(row["package_json"]) if row else None


def _mod_or_none(conn: sqlite3.Connection, mod_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM mods WHERE id=?", (mod_id,)).fetchone()


def publish_mod(conn: sqlite3.Connection, owner: str, *, title: str,
                description: str = "", visibility: str = "public",
                package: Any) -> dict:
    require_schema(conn)
    normalized = normalize_package(package)
    now = db.utcnow()
    mod_id = db.new_id()
    version_id = db.new_id()
    digest = content_hash(normalized)
    conn.execute(
        "INSERT INTO mods(id, owner, title, description, visibility, created_at, updated_at) "
        "VALUES(?,?,?,?,?,?,?)",
        (mod_id, owner or "", _clean_title(title), _clean_description(description),
         _clean_visibility(visibility), now, now),
    )
    conn.execute(
        "INSERT INTO mod_versions(id, mod_id, version, content_hash, package_json, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (version_id, mod_id, 1, digest, canonical_json(normalized), now),
    )
    mod = _mod_or_none(conn, mod_id)
    version = conn.execute("SELECT * FROM mod_versions WHERE id=?", (version_id,)).fetchone()
    return {"mod": _mod_dict(mod, [_version_summary(version)], normalized),
            "version": _version_detail(version)}


def publish_version(conn: sqlite3.Connection, username: str, mod_id: str, package: Any) -> dict:
    require_schema(conn)
    mod = _mod_or_none(conn, mod_id)
    if mod is None or not _can_read(mod, username):
        raise GameError.not_found("mod not found")
    if not _can_edit(mod, username):
        raise GameError(403, "forbidden", "only the mod owner can publish a version")
    normalized = normalize_package(package)
    current = conn.execute(
        "SELECT COALESCE(MAX(version), 0) FROM mod_versions WHERE mod_id=?",
        (mod_id,),
    ).fetchone()[0]
    now = db.utcnow()
    version_id = db.new_id()
    conn.execute(
        "INSERT INTO mod_versions(id, mod_id, version, content_hash, package_json, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (version_id, mod_id, int(current) + 1, content_hash(normalized),
         canonical_json(normalized), now),
    )
    conn.execute("UPDATE mods SET updated_at=? WHERE id=?", (now, mod_id))
    version = conn.execute("SELECT * FROM mod_versions WHERE id=?", (version_id,)).fetchone()
    fresh = _mod_or_none(conn, mod_id)
    return {"mod": _mod_dict(fresh, _versions_for(conn, mod_id), _latest_package(conn, mod_id)),
            "version": _version_detail(version)}


def update_mod(conn: sqlite3.Connection, username: str, mod_id: str, *,
               title: str | None = None, description: str | None = None,
               visibility: str | None = None) -> dict:
    """Título, descrição e visibilidade. O conteúdo só muda com versão nova."""
    require_schema(conn)
    mod = _mod_or_none(conn, mod_id)
    if mod is None or not _can_read(mod, username):
        raise GameError.not_found("mod not found")
    if not _can_edit(mod, username):
        raise GameError(403, "forbidden", "only the mod owner can change it")
    conn.execute(
        "UPDATE mods SET title=?, description=?, visibility=?, updated_at=? WHERE id=?",
        (_clean_title(title) if title is not None else mod["title"],
         _clean_description(description) if description is not None else mod["description"],
         _clean_visibility(visibility) if visibility is not None else mod["visibility"],
         db.utcnow(), mod_id),
    )
    return get_mod(conn, username, mod_id)


def list_mods(conn: sqlite3.Connection, username: str, q: str = "") -> dict:
    require_schema(conn)
    query = "SELECT * FROM mods WHERE (visibility='public' OR owner=? OR ?=1)"
    params: list[Any] = [username or "", 1 if is_admin(username) else 0]
    term = (q or "").strip()[:80]
    if term:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query += " AND (title LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')"
        like = f"%{escaped}%"
        params.extend([like, like])
    query += " ORDER BY updated_at DESC, id ASC LIMIT 100"
    mods = []
    for row in conn.execute(query, params).fetchall():
        mods.append(_mod_dict(row, _versions_for(conn, row["id"]), _latest_package(conn, row["id"])))
    return {"mods": mods}


def get_mod(conn: sqlite3.Connection, username: str, mod_id: str) -> dict:
    require_schema(conn)
    mod = _mod_or_none(conn, mod_id)
    if mod is None or not _can_read(mod, username):
        raise GameError.not_found("mod not found")
    return _mod_dict(mod, _versions_for(conn, mod_id), _latest_package(conn, mod_id))


def get_version(conn: sqlite3.Connection, username: str, mod_id: str, version_id: str) -> dict:
    require_schema(conn)
    row = conn.execute(
        "SELECT v.*, m.owner, m.visibility FROM mod_versions v "
        "JOIN mods m ON m.id=v.mod_id WHERE v.id=? AND v.mod_id=?",
        (version_id, mod_id),
    ).fetchone()
    if row is None or not _can_read(row, username):
        raise GameError.not_found("mod version not found")
    return _version_detail(row)


def _load_readable_version(conn: sqlite3.Connection, version_id: str, username: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT v.*, m.owner, m.visibility, m.title, m.description "
        "FROM mod_versions v JOIN mods m ON m.id=v.mod_id WHERE v.id=?",
        (version_id,),
    ).fetchone()
    if row is None or not _can_read(row, username):
        raise GameError.not_found("mod version not found")
    return row


def _insert_origin_card(conn: sqlite3.Connection, adventure_id: str, version_id: str,
                        card: dict, card_id: str) -> None:
    now = db.utcnow()
    conn.execute(
        "INSERT INTO story_cards("
        "id, adventure_id, title, type, triggers, entry, pinned,"
        " use_for_character_creation, portrait_prompt, voice, vrm_id, sheet,"
        " player_username, created_at, updated_at, origin_mod_version_id"
        ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            card_id, adventure_id, card["title"], card["type"],
            json.dumps(card["triggers"], ensure_ascii=False), card["entry"],
            int(card["pinned"]), 0, "", "", "", "", "", now, now, version_id,
        ),
    )


def _insert_origin_link(conn: sqlite3.Connection, adventure_id: str, version_id: str,
                        link: dict, link_id: str, from_id: str, to_id: str) -> None:
    conn.execute(
        "INSERT INTO location_links("
        "id, adventure_id, from_card_id, to_card_id, travel_text, travel_cost,"
        " bidirectional, discovered, created_at, origin_mod_version_id"
        ") VALUES(?,?,?,?,?,?,?,?,?,?)",
        (
            link_id, adventure_id, from_id, to_id, link["travel_text"], link["travel_cost"],
            int(link["bidirectional"]), int(bool(link.get("discovered", False))),
            db.utcnow(), version_id,
        ),
    )


def apply_version(conn: sqlite3.Connection, adventure_id: str, version_id: str,
                  username: str, *, trusted: bool = False) -> dict:
    """Insere só cards/links que ainda não existem. Não reescreve nada do save.

    `trusted` é o mod que o autor do mundo escolheu: quem joga o mundo recebe
    o mod mesmo sem poder lê-lo no catálogo.
    """
    require_schema(conn)
    if trusted:
        version = conn.execute("SELECT * FROM mod_versions WHERE id=?", (version_id,)).fetchone()
        if version is None:
            raise GameError.not_found("mod version not found")
    else:
        version = _load_readable_version(conn, version_id, username)
    package = _loads_package(version["package_json"])
    if package is None:
        raise GameError.bad_request("invalid_package", "stored package is unreadable")

    key_to_id: dict[str, str | None] = {}
    inserted_cards = 0
    for card in package.get("cards") or []:
        if not isinstance(card, dict) or not card.get("key"):
            continue
        card_id = _stable_id("card", adventure_id, version_id, card["key"])
        existing = conn.execute(
            "SELECT id, adventure_id, origin_mod_version_id FROM story_cards WHERE id=?",
            (card_id,),
        ).fetchone()
        if existing is not None:
            same_origin = (
                existing["adventure_id"] == adventure_id
                and existing["origin_mod_version_id"] == version_id
            )
            key_to_id[card["key"]] = card_id if same_origin else None
            continue
        _insert_origin_card(conn, adventure_id, version_id, card, card_id)
        key_to_id[card["key"]] = card_id
        inserted_cards += 1

    inserted_links = 0
    for link in package.get("links") or []:
        if not isinstance(link, dict):
            continue
        from_id = key_to_id.get(link.get("from_key"))
        to_id = key_to_id.get(link.get("to_key"))
        if not from_id or not to_id:
            continue
        link_id = _stable_id(
            "link", adventure_id, version_id, f"{link['from_key']}->{link['to_key']}",
        )
        if conn.execute("SELECT 1 FROM location_links WHERE id=?", (link_id,)).fetchone():
            continue
        pair = conn.execute(
            "SELECT 1 FROM location_links WHERE adventure_id=? AND from_card_id=? AND to_card_id=?",
            (adventure_id, from_id, to_id),
        ).fetchone()
        if pair is not None:
            continue
        try:
            _insert_origin_link(conn, adventure_id, version_id, link, link_id, from_id, to_id)
        except sqlite3.IntegrityError:
            log.warning("skipped mod link %s on adventure %s", link_id, adventure_id)
            continue
        inserted_links += 1

    existing_apply = conn.execute(
        "SELECT enabled FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
        (adventure_id, version_id),
    ).fetchone()
    already = existing_apply is not None
    if existing_apply is None:
        conn.execute(
            "INSERT INTO adventure_mods(adventure_id, mod_version_id, enabled, applied_at) "
            "VALUES(?,?,1,?)",
            (adventure_id, version_id, db.utcnow()),
        )
        enabled = True
    else:
        enabled = bool(existing_apply["enabled"])
    sync_adventure(conn, adventure_id)
    view = _applied_view(conn, adventure_id, version_id)
    view.update({
        "inserted_cards": inserted_cards,
        "inserted_links": inserted_links,
        "already_applied": already,
        "enabled": enabled,
    })
    return view


def _applied_view(conn: sqlite3.Connection, adventure_id: str, version_id: str) -> dict:
    row = conn.execute(
        "SELECT am.adventure_id, am.mod_version_id, am.enabled, am.applied_at, "
        "v.mod_id, v.version, v.content_hash, m.title, m.description, m.owner "
        "FROM adventure_mods am "
        "JOIN mod_versions v ON v.id=am.mod_version_id "
        "JOIN mods m ON m.id=v.mod_id "
        "WHERE am.adventure_id=? AND am.mod_version_id=?",
        (adventure_id, version_id),
    ).fetchone()
    if row is None:
        raise GameError.not_found("applied mod not found")
    return {
        "adventure_id": row["adventure_id"],
        "mod_id": row["mod_id"],
        "mod_version_id": row["mod_version_id"],
        "version": int(row["version"]),
        "title": row["title"] or "",
        "description": row["description"] or "",
        "owner": row["owner"] or "",
        "content_hash": row["content_hash"],
        "enabled": bool(row["enabled"]),
        "applied_at": row["applied_at"],
        "contents": contents(_loads_package(conn.execute(
            "SELECT package_json FROM mod_versions WHERE id=?", (version_id,)).fetchone()[0])),
    }


def list_applied(conn: sqlite3.Connection, adventure_id: str) -> dict:
    require_schema(conn)
    rows = conn.execute(
        "SELECT am.mod_version_id FROM adventure_mods am "
        "WHERE am.adventure_id=? ORDER BY am.applied_at ASC, am.rowid ASC",
        (adventure_id,),
    ).fetchall()
    return {"mods": [_applied_view(conn, adventure_id, row["mod_version_id"]) for row in rows]}


def set_enabled(conn: sqlite3.Connection, adventure_id: str, version_id: str,
                enabled: bool) -> dict:
    require_schema(conn)
    row = conn.execute(
        "SELECT 1 FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
        (adventure_id, version_id),
    ).fetchone()
    if row is None:
        raise GameError.not_found("applied mod not found")
    conn.execute(
        "UPDATE adventure_mods SET enabled=? WHERE adventure_id=? AND mod_version_id=?",
        (1 if enabled else 0, adventure_id, version_id),
    )
    sync_adventure(conn, adventure_id)
    return _applied_view(conn, adventure_id, version_id)


def remove_applied(conn: sqlite3.Connection, adventure_id: str, version_id: str) -> dict:
    """Apaga a aplicação e só cards/links com esta origem. O catálogo fica."""
    require_schema(conn)
    row = conn.execute(
        "SELECT 1 FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
        (adventure_id, version_id),
    ).fetchone()
    if row is None:
        raise GameError.not_found("applied mod not found")
    deleted_links = conn.execute(
        "DELETE FROM location_links WHERE adventure_id=? AND origin_mod_version_id=?",
        (adventure_id, version_id),
    ).rowcount
    deleted_cards = conn.execute(
        "DELETE FROM story_cards WHERE adventure_id=? AND origin_mod_version_id=?",
        (adventure_id, version_id),
    ).rowcount
    conn.execute(
        "DELETE FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
        (adventure_id, version_id),
    )
    sync_adventure(conn, adventure_id)
    return {
        "removed": True,
        "adventure_id": adventure_id,
        "mod_version_id": version_id,
        "deleted_cards": max(int(deleted_cards), 0),
        "deleted_links": max(int(deleted_links), 0),
    }


def _enabled_versions(conn: sqlite3.Connection, adventure_id: str) -> list[tuple[str, dict]]:
    if not adventure_id or not schema_ready(conn):
        return []
    rows = conn.execute(
        "SELECT v.id, v.package_json FROM adventure_mods am "
        "JOIN mod_versions v ON v.id=am.mod_version_id "
        "WHERE am.adventure_id=? AND am.enabled=1 "
        "ORDER BY am.applied_at ASC, am.rowid ASC",
        (adventure_id,),
    ).fetchall()
    versions = []
    for row in rows:
        package = _loads_package(row["package_json"])
        if package is not None:
            versions.append((row["id"], package))
    return versions


def _enabled_packages(conn: sqlite3.Connection, adventure_id: str) -> list[dict]:
    return [package for _version_id, package in _enabled_versions(conn, adventure_id)]


_TRIGGER_PREFIX = "mod:"


def sync_adventure(conn: sqlite3.Connection, adventure_id: str) -> bool:
    """Deixa em `sim["triggers"]` só os gatilhos dos mods ligados. Devolve se mudou.

    Gatilho que já está lá fica como está (guarda o `applied`). Chamado ao
    aplicar, ligar, desligar e remover, e antes de cada adjudicação: um save
    restaurado de antes do mod volta a tê-los.
    """
    from app.sim import quests, state as sim_state
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure:
        return False
    wanted: dict[str, dict] = {}
    for version_id, package in _enabled_versions(conn, adventure_id):
        for row in package.get("triggers") or []:
            if isinstance(row, dict) and row.get("id"):
                wanted[f"{_TRIGGER_PREFIX}{version_id}:{row['id']}"] = row
    sim = sim_state.load(adventure)
    stored = quests.triggers_of(sim)
    mine = {row["id"] for row in stored
            if isinstance(row, dict) and str(row.get("id") or "").startswith(_TRIGGER_PREFIX)}
    if mine == set(wanted):
        return False
    stored[:] = [row for row in stored
                 if not (isinstance(row, dict) and row.get("id") in mine - set(wanted))]
    for trigger_id in sorted(set(wanted) - mine):
        try:
            quests.add_trigger(sim, {**wanted[trigger_id], "id": trigger_id})
        except quests.QuestError as exc:
            log.warning("mod trigger %s skipped on %s: %s", trigger_id, adventure_id, exc.message)
    db.set_sim_state(conn, adventure_id, sim)
    return True


def targets(conn: sqlite3.Connection, username: str, mod_id: str) -> dict:
    """Onde o usuário pode instalar o mod: as aventuras e os mundos dele, com o
    que já está instalado ou ligado."""
    from app import access
    get_mod(conn, username, mod_id)
    installed = {row["adventure_id"]: row for row in conn.execute(
        "SELECT am.adventure_id, am.mod_version_id, am.enabled FROM adventure_mods am "
        "JOIN mod_versions v ON v.id=am.mod_version_id WHERE v.mod_id=?", (mod_id,))}
    adventures = []
    for row in conn.execute(
            "SELECT id, title, owner, updated_at FROM adventures WHERE deleted_at IS NULL"
            " ORDER BY updated_at DESC LIMIT 300"):
        if not (is_admin(username) or (row["owner"] or "") in ("", username)):
            continue
        current = installed.get(row["id"])
        adventures.append({
            "id": row["id"], "title": row["title"] or "", "updated_at": row["updated_at"],
            "mod_version_id": current["mod_version_id"] if current else None,
            "enabled": bool(current["enabled"]) if current else False,
        })
    scenarios = []
    for scenario in db.list_scenarios(conn):
        if not access.can_manage(username, scenario.get("owner")):
            continue
        config = scenario.get("world_config")
        rows = config.get("mods") if isinstance(config, dict) else None
        linked = next((row.get("version_id") for row in rows or []
                       if isinstance(row, dict) and row.get("mod_id") == mod_id), None)
        scenarios.append({"id": scenario["id"], "title": scenario.get("title") or "",
                          "mod_version_id": linked})
    return {"adventures": adventures, "scenarios": scenarios}


def clean_world_mods(raw: Any) -> list[dict]:
    """Lista de mods de um mundo: [{version_id, mod_id, title}]. Levanta ValueError."""
    if not isinstance(raw, list) or len(raw) > _MAX_WORLD_MODS:
        raise ValueError(f"lista de até {_MAX_WORLD_MODS} mods")
    out: list[dict] = []
    seen: set[str] = set()
    for index, row in enumerate(raw):
        version_id = row.get("version_id") if isinstance(row, dict) else None
        if not isinstance(version_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", version_id):
            raise ValueError(f"[{index}]: precisa de version_id")
        if version_id in seen:
            continue
        seen.add(version_id)
        out.append({
            "version_id": version_id,
            "mod_id": str(row.get("mod_id") or "")[:80],
            "title": str(row.get("title") or "").strip()[:_MAX_TITLE],
        })
    return out


def apply_world_mods(conn: sqlite3.Connection, adventure_id: str, rows: Any) -> list[str]:
    """Aplica os mods que o mundo lista. Mod que sumiu do catálogo é pulado."""
    if not schema_ready(conn):
        return []
    applied: list[str] = []
    for row in rows if isinstance(rows, list) else []:
        version_id = row.get("version_id") if isinstance(row, dict) else None
        if not isinstance(version_id, str):
            continue
        try:
            apply_version(conn, adventure_id, version_id, "", trusted=True)
            applied.append(version_id)
        except GameError as exc:
            log.warning("world mod %s skipped on %s: %s", version_id, adventure_id, exc.message)
    return applied


def world_mods_view(conn: sqlite3.Connection, rows: Any) -> list[dict]:
    """Mods de um mundo com o título e o conteúdo atuais do catálogo."""
    out: list[dict] = []
    for row in rows if isinstance(rows, list) else []:
        version_id = row.get("version_id") if isinstance(row, dict) else None
        found = conn.execute(
            "SELECT v.id, v.mod_id, v.version, v.package_json, m.title, m.description, m.owner "
            "FROM mod_versions v JOIN mods m ON m.id=v.mod_id WHERE v.id=?",
            (version_id,),
        ).fetchone() if isinstance(version_id, str) and schema_ready(conn) else None
        if found is None:
            out.append({"mod_version_id": version_id, "title": (row or {}).get("title") or "",
                        "missing": True})
            continue
        out.append({
            "mod_version_id": found["id"], "mod_id": found["mod_id"],
            "version": int(found["version"]), "title": found["title"] or "",
            "description": found["description"] or "", "owner": found["owner"] or "",
            "contents": contents(_loads_package(found["package_json"])), "missing": False,
        })
    return out


def world_mod_entry(conn: sqlite3.Connection, version_id: str, username: str) -> dict:
    """Linha de `world_config["mods"]` para uma versão que o usuário pode ler."""
    require_schema(conn)
    version = _load_readable_version(conn, version_id, username)
    mod = _mod_or_none(conn, version["mod_id"])
    return {"version_id": version["id"], "mod_id": version["mod_id"],
            "title": (mod["title"] if mod else "") or ""}


def _replacement_pattern(terms: list[str]) -> re.Pattern:
    ordered = sorted(terms, key=len, reverse=True)
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(term) for term in ordered) + r")(?!\w)")


def replace_terms(table: dict[str, list[str]], text: str, seed: str) -> str:
    """Troca cada termo sempre pela mesma opção dentro da mesma `seed`.

    A opção sai do hash de seed+termo: um nome trocado não muda de um turno
    para o outro. Termo sem opção (ou opção vazia) some do texto.
    """
    if not table or not text:
        return text

    def pick(match: re.Match) -> str:
        term = match.group(0)
        options = table.get(term) or [""]
        digest = hashlib.sha256(f"{seed}\x00{term}".encode("utf-8")).digest()
        return options[int.from_bytes(digest[:4], "big") % len(options)]

    replaced = _replacement_pattern(list(table)).sub(pick, text)
    if replaced == text:
        return text
    # Termo apagado deixa espaço dobrado ou espaço antes de pontuação.
    replaced = re.sub(r"[ \t]{2,}", " ", replaced)
    return re.sub(r" +([,.;:!?])", r"\1", replaced)


def enabled_replacements(conn: sqlite3.Connection, adventure_id: str) -> dict[str, list[str]]:
    """Trocas dos mods ligados. No mesmo termo, vale o mod aplicado primeiro.
    Termos que aparecem no título de um card da aventura ficam de fora."""
    table: dict[str, list[str]] = {}
    for package in _enabled_packages(conn, adventure_id):
        block = package.get("replacements")
        if not isinstance(block, dict):
            continue
        for term, options in block.items():
            if isinstance(term, str) and term and isinstance(options, list):
                table.setdefault(term, [str(option) for option in options])
    # Trocas que o próprio mundo traz (filtro de nomes importado); o mod ligado vence.
    from app.sim import state as sim_state, world as sim_world
    block = sim_world.section(sim_state.load(db.get_adventure(conn, adventure_id) or {}), "replacements")
    for term, options in block.items() if isinstance(block, dict) else []:
        if isinstance(term, str) and term and isinstance(options, list):
            table.setdefault(term, [str(option) for option in options])
    if not table:
        return table
    # Nome que já é de um card da aventura fica: trocá-lo renomearia alguém
    # que a história já conhece.
    titles = "\n".join(str(row["title"] or "") for row in conn.execute(
        "SELECT title FROM story_cards WHERE adventure_id=?", (adventure_id,)))
    for match in set(_replacement_pattern(list(table)).findall(titles)):
        table.pop(match, None)
    return table


def apply_replacements(adventure_id: str, text: str) -> str:
    """Passa a narração pelas trocas dos mods ligados. Falha de leitura não barra o turno."""
    if not text:
        return text
    try:
        with db.session() as conn:
            table = enabled_replacements(conn, adventure_id)
    except Exception as exc:
        log.warning("mod replacements unavailable for %s: %s", adventure_id, exc)
        return text
    return replace_terms(table, text, adventure_id)


def enabled_appends(conn: sqlite3.Connection, adventure_id: str) -> dict[str, str]:
    """Texto de append dos mods habilitados, na ordem de aplicação. Não grava."""
    grouped = {field: [] for field in APPEND_FIELDS}
    for package in _enabled_packages(conn, adventure_id):
        append = package.get("append") or {}
        if not isinstance(append, dict):
            continue
        for field in APPEND_FIELDS:
            text = append.get(field) or ""
            if isinstance(text, str) and text.strip():
                grouped[field].append(text.strip())
    return {field: "\n\n".join(parts) for field, parts in grouped.items()}


def enabled_hook_scripts(conn: sqlite3.Connection, adventure_id: str, hook: str) -> list[str]:
    """Scripts do hook só dos mods habilitados, na ordem de aplicação."""
    if hook not in scripting.SCRIPT_HOOKS:
        return []
    scripts: list[str] = []
    for package in _enabled_packages(conn, adventure_id):
        block = package.get("scripts") or {}
        if not isinstance(block, dict):
            continue
        script = block.get(hook) or ""
        if isinstance(script, str) and script.strip():
            scripts.append(script)
    return scripts
