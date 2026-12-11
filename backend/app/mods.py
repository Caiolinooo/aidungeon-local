"""Catálogo de mods, versões imutáveis e aplicação seletiva numa aventura.

O pacote JSON guarda cards, links, append (ai_instructions, plot_essentials,
authors_note), os três hooks de script, gatilhos (`triggers`), trocas de
nomes e frases (`replacements`) e, para mexer no que já existe, `patch` e
`remove`:

    patch:  [{target, set: {campo: valor}}]
    remove: [{target}]
    target: {voyage_id} | {type, title} (card) | {section, title} (linha do mundo)
            | {section} (ajustes do mundo: objeto como `death`, texto como `narrator`)

Numa seção de objeto, `set` leva caminhos de chave (`{"respawn.local": "Templo"}`)
e `remove` leva `target.path`; sem `path`, sai a seção inteira. Numa seção de
texto, `set` é `{"text": ...}` (troca) ou `{"append": ...}` (acrescenta).

Aplicar insere cards e links novos, marcados com a versão de origem, e a linha
em adventure_mods. `patch`/`remove` (e card com `replace: true`) mexem em cards
linhas e ajustes de `sim["world"]` que já existem: cada valor sobrescrito fica
em `adventure_mod_overrides`, e desligar ou remover o mod devolve o de antes.
No mesmo alvo vale o mod mais abaixo na ordem (`adventure_mods.position`).
Não mexe em action, texto da aventura nem map_state.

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
_MAX_OPS = 200
_MAX_SET_CHARS = 8_000
# Campos de um card que `patch.set` pode trocar.
CARD_SET_FIELDS = ("title", "type", "triggers", "entry", "pinned")
# O que o mundo aceita antes de recusar gatilhos (sim.world.validate).
_WORLD_TRIGGER_LIMIT = 120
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
            "O banco ainda não tem as tabelas de mods (migração 038 e schema.sql).",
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
    raise ValueError("Esperado verdadeiro ou falso.")


def _clean_text(value: Any, field: str, limit: int, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field} deve ser texto.")
    if field in ("title", "description", "key", "from_key", "to_key", "type"):
        text = value.strip()
    else:
        text = value
    if required and not str(value).strip():
        raise ValueError(f"{field} é obrigatório.")
    if len(text) > limit:
        raise ValueError(f"{field} é longo demais.")
    return text


def normalize_package(raw: Any) -> dict:
    """Pacote canônico. Chaves desconhecidas (actions, sim, map) são descartadas."""
    if not isinstance(raw, dict):
        raise ValueError("O pacote deve ser um objeto.")
    cards_in = raw.get("cards") or []
    links_in = raw.get("links") or []
    append_in = raw.get("append") or {}
    scripts_in = raw.get("scripts") or {}
    if not isinstance(cards_in, list) or not isinstance(links_in, list):
        raise ValueError("cards e links devem ser listas.")
    if not isinstance(append_in, dict) or not isinstance(scripts_in, dict):
        raise ValueError("append e scripts devem ser objetos.")
    if len(cards_in) > _MAX_CARDS:
        raise ValueError("Fichas demais no pacote.")
    if len(links_in) > _MAX_LINKS:
        raise ValueError("Links demais no pacote.")

    cards: list[dict] = []
    keys: set[str] = set()
    for index, card in enumerate(cards_in):
        if not isinstance(card, dict):
            raise ValueError(f"cards[{index}] deve ser um objeto.")
        key = _clean_text(card.get("key"), "key", 64, required=True)
        if any(ord(ch) < 32 for ch in key):
            raise ValueError("key não pode ter caracteres de controle.")
        if key in keys:
            raise ValueError(f"Chave de ficha repetida: {key}")
        keys.add(key)
        card_type = _clean_text(card.get("type") or "other", "type", 40).strip() or "other"
        cards.append({
            "key": key,
            "title": _clean_text(card.get("title") or "", "title", 200).strip(),
            "type": card_type,
            "triggers": _clean_card_triggers(card.get("triggers") or [], f"cards[{index}].triggers"),
            "entry": _clean_text(card.get("entry") or "", "entry", _MAX_TEXT),
            "pinned": _as_bool(card.get("pinned"), False),
            # Só entra quando ligado: o hash dos pacotes antigos não muda.
            **({"replace": True} if _as_bool(card.get("replace"), False) else {}),
        })

    links: list[dict] = []
    seen_pairs: set[tuple[str, str]] = set()
    for index, link in enumerate(links_in):
        if not isinstance(link, dict):
            raise ValueError(f"links[{index}] deve ser um objeto.")
        from_key = _clean_text(link.get("from_key"), "from_key", 64, required=True)
        to_key = _clean_text(link.get("to_key"), "to_key", 64, required=True)
        if from_key not in keys or to_key not in keys:
            raise ValueError("As chaves dos links devem apontar para fichas do pacote.")
        if from_key == to_key:
            raise ValueError("Um link não pode apontar para a própria ficha.")
        pair = (from_key, to_key)
        if pair in seen_pairs:
            raise ValueError("Link repetido.")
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
    patches, removals = _normalize_ops(raw.get("patch") or [], raw.get("remove") or [])

    package = {"cards": cards, "links": links, "append": append, "scripts": scripts}
    # Só entram quando existem: o hash dos pacotes antigos não muda.
    if triggers:
        package["triggers"] = triggers
    if replacements:
        package["replacements"] = replacements
    if patches:
        package["patch"] = patches
    if removals:
        package["remove"] = removals
    if raw.get("ai_tasks"):
        from app.sim import ai_tasks
        tasks, task_errors = ai_tasks.clean(raw["ai_tasks"])
        if task_errors:
            raise ValueError(task_errors[0])
        if tasks:
            package["ai_tasks"] = tasks
    if (not cards and not links and not any(append.values())
            and not any(s.strip() for s in scripts.values()) and not triggers and not replacements
            and not patches and not removals and "ai_tasks" not in package):
        raise ValueError("O pacote está vazio.")
    encoded = canonical_json(package)
    if len(encoded) > _MAX_PACKAGE_CHARS:
        raise ValueError("O pacote passou do limite de tamanho.")
    return package


def _clean_card_triggers(rows: Any, path: str) -> list[str]:
    if not isinstance(rows, list):
        raise ValueError(f"{path} deve ser uma lista.")
    if len(rows) > 32:
        raise ValueError("Gatilhos demais.")
    out: list[str] = []
    for trigger in rows:
        if not isinstance(trigger, str):
            raise ValueError("Os gatilhos devem ser texto.")
        item = trigger.strip()
        if not item:
            continue
        if len(item) > 80:
            raise ValueError("Gatilho longo demais.")
        out.append(item)
    return out


def world_sections() -> dict:
    """Seções de lista do mundo que um mod pode alterar, com o limite de cada uma."""
    from app.sim import world
    return world._LIST_SECTIONS


# Seções com chave própria no pacote (`ai_tasks`, `replacements`): não entram por `patch`.
_SETTING_SKIP = ("ai_tasks", "replacements")


def setting_shape(section: Any) -> str:
    """'dict' ou 'text' para a seção de ajustes do mundo que um mod altera; '' para o resto."""
    from app import world_edit
    shape = world_edit.shape(section)
    return shape if shape in ("dict", "text") and section not in _SETTING_SKIP else ""


def setting_sections() -> list[str]:
    from app import world_edit
    return [section for section in world_edit.sections() if setting_shape(section)]


def _is_setting(target: Any) -> bool:
    return isinstance(target, dict) and "section" in target and "title" not in target


def _key_path(value: Any, where: str) -> str:
    from app import world_edit
    try:
        return ".".join(world_edit.split_path(value))
    except ValueError:
        raise ValueError(f"{where} deve ser um caminho de chave como respawn.local.") from None


def _setting_target(raw: dict, section: str, path: str) -> dict:
    """{section} ou {section, path}: uma seção de ajustes, inteira ou numa chave."""
    if raw.get("title") not in (None, ""):
        raise ValueError(f"{path}.target.title não se aplica à seção {section}.")
    key_path = raw.get("path")
    if key_path in (None, ""):
        return {"section": section}
    if setting_shape(section) != "dict":
        raise ValueError(f"{path}.target.path não se aplica à seção de texto {section}.")
    return {"section": section, "path": _key_path(key_path, f"{path}.target.path")}


def _setting_values(target: dict, values: dict, path: str) -> dict:
    """`set` de uma seção de ajustes: {caminho: valor} no objeto; {text} ou {append} no texto."""
    section = target["section"]
    if "path" in target:
        raise ValueError(f"{path}.target não leva path em patch: ponha o caminho da chave em set.")
    if setting_shape(section) == "text":
        if len(values) != 1 or next(iter(values)) not in ("text", "append"):
            raise ValueError(f"{path}.set da seção {section} é {{text}} ou {{append}}.")
        mode, text = next(iter(values.items()))
        if not isinstance(text, str) or len(text) > _MAX_SET_CHARS or (mode == "append" and not text.strip()):
            raise ValueError(f"{path}.set.{mode} deve ser texto de até {_MAX_SET_CHARS} caracteres.")
        return {mode: text.strip() if mode == "append" else text}
    clean: dict = {}
    for key, value in values.items():
        key_path = _key_path(key, f"{path}.set key")
        if key_path in clean:
            raise ValueError(f"{path}.set repete a chave {key_path}.")
        clean[key_path] = value
    if len(json.dumps(clean, ensure_ascii=False)) > _MAX_SET_CHARS:
        raise ValueError(f"{path}.set passou do limite de tamanho.")
    return json.loads(json.dumps(clean, ensure_ascii=False))


def _normalize_target(raw: Any, path: str) -> dict:
    """{voyage_id} | {type, title} (card) | {section, title} (linha) | {section[, path]} (ajustes)."""
    if not isinstance(raw, dict):
        raise ValueError(f"{path}.target deve ser um objeto.")
    voyage_id = raw.get("voyage_id")
    if voyage_id is not None:
        if not isinstance(voyage_id, str) or not voyage_id.strip() or len(voyage_id) > 120 \
                or any(ord(ch) < 32 for ch in voyage_id):
            raise ValueError(f"{path}.target.voyage_id deve ser um texto curto.")
        return {"voyage_id": voyage_id.strip()}
    if isinstance(raw.get("section"), str) and setting_shape(raw["section"].strip()):
        return _setting_target(raw, raw["section"].strip(), path)
    title = _clean_text(raw.get("title"), "title", 200, required=True)
    section, kind = raw.get("section"), raw.get("type")
    if section is None and isinstance(kind, str) and kind.strip() in world_sections() \
            and raw.get("kind") != "card":
        section = kind.strip()
    if section is not None:
        if section not in world_sections():
            raise ValueError(f"{path}.target.section deve ser uma destas: "
                             f"{', '.join([*world_sections(), *setting_sections()])}")
        return {"section": section, "title": title}
    if not isinstance(kind, str) or not kind.strip():
        raise ValueError(f"{path}.target precisa de voyage_id, type+title ou section+title.")
    return {"type": _clean_text(kind, "type", 40), "title": title}


def _normalize_ops(patch_in: Any, remove_in: Any) -> tuple[list[dict], list[dict]]:
    if not isinstance(patch_in, list) or not isinstance(remove_in, list):
        raise ValueError("patch e remove devem ser listas.")
    if len(patch_in) + len(remove_in) > _MAX_OPS:
        raise ValueError("Entradas demais em patch/remove.")
    patches: list[dict] = []
    for index, row in enumerate(patch_in):
        path = f"patch[{index}]"
        if not isinstance(row, dict):
            raise ValueError(f"{path} deve ser um objeto.")
        target = _normalize_target(row.get("target"), path)
        values = row.get("set")
        if not isinstance(values, dict) or not values:
            raise ValueError(f"{path}.set deve ser um objeto não vazio.")
        if _is_setting(target):
            clean = _setting_values(target, values, path)
        elif "section" in target:
            if "name" in values:
                raise ValueError(f"{path}.set não pode renomear uma linha do mundo.")
            if any(not isinstance(key, str) or not key or len(key) > 60 for key in values):
                raise ValueError(f"{path}.set tem um nome de campo inválido.")
            if len(json.dumps(values, ensure_ascii=False)) > _MAX_SET_CHARS:
                raise ValueError(f"{path}.set passou do limite de tamanho.")
            clean = json.loads(json.dumps(values, ensure_ascii=False))
        else:
            unknown = sorted(set(values) - set(CARD_SET_FIELDS))
            if unknown:
                raise ValueError(f"{path}.set: os campos da ficha são {', '.join(CARD_SET_FIELDS)}.")
            clean = {}
            if "title" in values:
                clean["title"] = _clean_text(values["title"], "title", 200, required=True)
            if "type" in values:
                clean["type"] = _clean_text(values["type"], "type", 40, required=True)
            if "triggers" in values:
                clean["triggers"] = _clean_card_triggers(values["triggers"], f"{path}.set.triggers")
            if "entry" in values:
                clean["entry"] = _clean_text(values["entry"], "entry", _MAX_TEXT)
            if "pinned" in values:
                clean["pinned"] = _as_bool(values["pinned"], False)
        patches.append({"target": target, "set": clean})
    removals = []
    for index, row in enumerate(remove_in):
        if not isinstance(row, dict):
            raise ValueError(f"remove[{index}] deve ser um objeto.")
        removals.append({"target": _normalize_target(row.get("target"), f"remove[{index}]")})
    return patches, removals


def _normalize_triggers(rows: Any) -> list[dict]:
    """Gatilhos no formato do motor (`when`/`apply`), com id local estável."""
    from app.sim import quests
    if not isinstance(rows, list):
        raise ValueError("triggers deve ser uma lista.")
    if len(rows) > _MAX_TRIGGERS:
        raise ValueError("Gatilhos demais.")
    out: list[dict] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"triggers[{index}] deve ser um objeto.")
        local = str(row.get("id") or f"t{index + 1}").strip()
        if not _LOCAL_ID.fullmatch(local) or local in seen:
            raise ValueError(f"triggers[{index}].id deve ser único, com letras, dígitos, - ou _.")
        seen.add(local)
        for effect in row.get("apply") or []:
            if not isinstance(effect, dict) or effect.get("type") not in _TRIGGER_EFFECTS:
                raise ValueError(
                    f"triggers[{index}]: cada efeito deve ser um destes: {', '.join(_TRIGGER_EFFECTS)}.")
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
        raise ValueError("replacements deve ser um objeto.")
    if len(raw) > _MAX_TERMS:
        raise ValueError("Substituições demais.")
    out: dict[str, list[str]] = {}
    for term, options in raw.items():
        if not isinstance(term, str) or not term.strip() or len(term) > 80:
            raise ValueError("Os termos de replacements devem ser texto de até 80 caracteres.")
        if isinstance(options, str):
            options = [options]
        if not isinstance(options, list) or len(options) > _MAX_OPTIONS:
            raise ValueError(f"replacements[{term}] deve ser uma lista de até {_MAX_OPTIONS} opções.")
        clean: list[str] = []
        for option in options:
            if not isinstance(option, str) or len(option) > 80 or any(ord(ch) < 32 for ch in option):
                raise ValueError(f"As opções de replacements[{term}] devem ser textos curtos.")
            if option.strip() not in clean:
                clean.append(option.strip())
        out[term.strip()] = clean
    return out


def contents(package: dict | None) -> dict:
    """O que o pacote traz, em contagens, para o catálogo."""
    package = package if isinstance(package, dict) else {}
    append = package.get("append") if isinstance(package.get("append"), dict) else {}
    scripts = package.get("scripts") if isinstance(package.get("scripts"), dict) else {}
    out = {
        "cards": len(package.get("cards") or []),
        "links": len(package.get("links") or []),
        "triggers": len(package.get("triggers") or []),
        "replacements": len(package.get("replacements") or {}),
        "instructions": sum(1 for text in append.values() if str(text or "").strip()),
        "scripts": sum(1 for text in scripts.values() if str(text or "").strip()),
    }
    # Só aparecem quando o mod altera ou remove algo que já existe.
    if package.get("patch"):
        out["patches"] = len(package["patch"])
    if package.get("remove"):
        out["removals"] = len(package["remove"])
    if package.get("ai_tasks"):
        from app.sim import ai_tasks
        out["ai_tasks"] = len(ai_tasks.flat(package["ai_tasks"]))
    return out


def _clean_title(title: str) -> str:
    text = _clean_text(title, "title", _MAX_TITLE, required=True).strip()
    return text


def _clean_visibility(value: str) -> str:
    visibility = str(value or "public").strip().lower()
    if visibility not in VISIBILITIES:
        raise ValueError("visibility deve ser public ou private.")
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


def _deleted(row: sqlite3.Row | dict) -> bool:
    return "deleted_at" in row.keys() and bool(row["deleted_at"])


def _can_read(row: sqlite3.Row | dict, username: str) -> bool:
    # Mod apagado some do catálogo para todos; o que já foi aplicado continua.
    if _deleted(row):
        return False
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
        raise GameError.not_found("Mod não encontrado.")
    if not _can_edit(mod, username):
        raise GameError(403, "forbidden", "Só o dono do mod pode publicar uma versão.")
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
        raise GameError.not_found("Mod não encontrado.")
    if not _can_edit(mod, username):
        raise GameError(403, "forbidden", "Só o dono do mod pode alterá-lo.")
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
    query = "SELECT * FROM mods WHERE deleted_at IS NULL AND (visibility='public' OR owner=? OR ?=1)"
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
        raise GameError.not_found("Mod não encontrado.")
    return _mod_dict(mod, _versions_for(conn, mod_id), _latest_package(conn, mod_id))


def get_version(conn: sqlite3.Connection, username: str, mod_id: str, version_id: str) -> dict:
    require_schema(conn)
    row = conn.execute(
        "SELECT v.*, m.owner, m.visibility, m.deleted_at FROM mod_versions v "
        "JOIN mods m ON m.id=v.mod_id WHERE v.id=? AND v.mod_id=?",
        (version_id, mod_id),
    ).fetchone()
    if row is None or not _can_read(row, username):
        raise GameError.not_found("Versão do mod não encontrada.")
    return _version_detail(row)


def _load_readable_version(conn: sqlite3.Connection, version_id: str, username: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT v.*, m.owner, m.visibility, m.title, m.description, m.deleted_at "
        "FROM mod_versions v JOIN mods m ON m.id=v.mod_id WHERE v.id=?",
        (version_id,),
    ).fetchone()
    if row is None or not _can_read(row, username):
        raise GameError.not_found("Versão do mod não encontrada.")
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


def _origin_card_id(conn: sqlite3.Connection, adventure_id: str, version: sqlite3.Row,
                    key: str) -> tuple[str, str | None]:
    """(id estável desta versão, id do card que já é desta versão ou None).

    Um card que veio de outra versão do mesmo mod (atualização) guarda o id da
    versão em que nasceu: por isso a busca passa por todas as versões do mod.
    """
    own = _stable_id("card", adventure_id, version["id"], key)
    candidates = [own] + [
        _stable_id("card", adventure_id, row["id"], key)
        for row in conn.execute("SELECT id FROM mod_versions WHERE mod_id=? AND id!=?",
                                (version["mod_id"], version["id"]))
    ]
    marks = ",".join("?" for _ in candidates)
    found = conn.execute(
        f"SELECT id FROM story_cards WHERE id IN ({marks}) AND adventure_id=? "
        "AND origin_mod_version_id=? LIMIT 1",
        (*candidates, adventure_id, version["id"]),
    ).fetchone()
    return own, (found["id"] if found else None)


def _replace_target(conn: sqlite3.Connection, adventure_id: str, version_id: str,
                    card: dict) -> str | None:
    """Card da aventura que um card `replace` do mod substitui (mesmo tipo e título)."""
    from app.sim.state import fold
    for row in conn.execute(
            "SELECT id, title, type, origin_mod_version_id FROM story_cards WHERE adventure_id=? "
            "ORDER BY created_at ASC, rowid ASC", (adventure_id,)):
        if row["origin_mod_version_id"] == version_id:
            continue
        if fold(row["title"] or "") == fold(card.get("title") or "") \
                and (row["type"] or "other").casefold() == (card.get("type") or "other").casefold():
            return row["id"]
    return None


def _insert_content(conn: sqlite3.Connection, adventure_id: str, version: sqlite3.Row,
                    package: dict) -> tuple[int, int]:
    """Cards e links que o pacote traz e a aventura ainda não tem."""
    version_id = version["id"]
    key_to_id: dict[str, str | None] = {}
    inserted_cards = 0
    for card in package.get("cards") or []:
        if not isinstance(card, dict) or not card.get("key"):
            continue
        card_id, mine = _origin_card_id(conn, adventure_id, version, card["key"])
        if mine:
            key_to_id[card["key"]] = mine
            continue
        if card.get("replace"):
            # Já existe na aventura: o mod altera o que está lá (ver _run_ops).
            target = _replace_target(conn, adventure_id, version_id, card)
            if target:
                key_to_id[card["key"]] = target
                continue
        if conn.execute("SELECT 1 FROM story_cards WHERE id=?", (card_id,)).fetchone():
            key_to_id[card["key"]] = None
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
    return inserted_cards, inserted_links


def apply_version(conn: sqlite3.Connection, adventure_id: str, version_id: str,
                  username: str, *, trusted: bool = False, report: dict | None = None) -> dict:
    """Insere cards/links que ainda não existem e aplica `patch`/`remove` do pacote.

    O que o mod sobrescreve fica em adventure_mod_overrides (ver rebuild_overrides).
    `trusted` é o mod que o autor do mundo escolheu: quem joga o mundo recebe
    o mod mesmo sem poder lê-lo no catálogo. `report`, se vier, recebe os passos
    de patch/remove de cada mod (prévia).
    """
    require_schema(conn)
    if trusted:
        version = conn.execute("SELECT * FROM mod_versions WHERE id=?", (version_id,)).fetchone()
        if version is None:
            raise GameError.not_found("Versão do mod não encontrada.")
    else:
        version = _load_readable_version(conn, version_id, username)
    package = _loads_package(version["package_json"])
    if package is None:
        raise GameError.bad_request("invalid_package", "O pacote guardado está ilegível.")

    inserted_cards, inserted_links = _insert_content(conn, adventure_id, version, package)

    existing_apply = conn.execute(
        "SELECT enabled FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
        (adventure_id, version_id),
    ).fetchone()
    already = existing_apply is not None
    if existing_apply is None:
        position = conn.execute(
            "SELECT COALESCE(MAX(position), 0) + 1 FROM adventure_mods WHERE adventure_id=?",
            (adventure_id,)).fetchone()[0]
        conn.execute(
            "INSERT INTO adventure_mods(adventure_id, mod_version_id, enabled, applied_at, position) "
            "VALUES(?,?,1,?,?)",
            (adventure_id, version_id, db.utcnow(), int(position)),
        )
        enabled = True
    else:
        enabled = bool(existing_apply["enabled"])
    rebuild_overrides(conn, adventure_id, report=report)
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
        "am.position, am.previous_version_id, m.deleted_at, "
        "v.mod_id, v.version, v.content_hash, m.title, m.description, m.owner "
        "FROM adventure_mods am "
        "JOIN mod_versions v ON v.id=am.mod_version_id "
        "JOIN mods m ON m.id=v.mod_id "
        "WHERE am.adventure_id=? AND am.mod_version_id=?",
        (adventure_id, version_id),
    ).fetchone()
    if row is None:
        raise GameError.not_found("Mod aplicado não encontrado.")
    latest = conn.execute(
        "SELECT id, version FROM mod_versions WHERE mod_id=? ORDER BY version DESC LIMIT 1",
        (row["mod_id"],)).fetchone()
    previous = conn.execute(
        "SELECT id, version FROM mod_versions WHERE id=?", (row["previous_version_id"],)
    ).fetchone() if row["previous_version_id"] else None
    newer = latest is not None and int(latest["version"]) > int(row["version"]) and not row["deleted_at"]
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
        "position": int(row["position"] or 0),
        "deleted": bool(row["deleted_at"]),
        # Versão mais nova no catálogo e a que estava aqui antes de atualizar.
        "update": {"mod_version_id": latest["id"], "version": int(latest["version"])} if newer else None,
        "previous": {"mod_version_id": previous["id"], "version": int(previous["version"])}
        if previous else None,
        "overrides": conn.execute(
            "SELECT COUNT(*) FROM adventure_mod_overrides WHERE adventure_id=? AND mod_version_id=?",
            (adventure_id, version_id)).fetchone()[0],
        "contents": contents(_loads_package(conn.execute(
            "SELECT package_json FROM mod_versions WHERE id=?", (version_id,)).fetchone()[0])),
    }


def list_applied(conn: sqlite3.Connection, adventure_id: str) -> dict:
    require_schema(conn)
    rows = conn.execute(
        "SELECT am.mod_version_id FROM adventure_mods am "
        "WHERE am.adventure_id=? ORDER BY am.position ASC, am.applied_at ASC, am.rowid ASC",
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
        raise GameError.not_found("Mod aplicado não encontrado.")
    conn.execute(
        "UPDATE adventure_mods SET enabled=? WHERE adventure_id=? AND mod_version_id=?",
        (1 if enabled else 0, adventure_id, version_id),
    )
    rebuild_overrides(conn, adventure_id)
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
        raise GameError.not_found("Mod aplicado não encontrado.")
    counts = {}

    def drop() -> None:
        counts["links"] = conn.execute(
            "DELETE FROM location_links WHERE adventure_id=? AND origin_mod_version_id=?",
            (adventure_id, version_id),
        ).rowcount
        counts["cards"] = conn.execute(
            "DELETE FROM story_cards WHERE adventure_id=? AND origin_mod_version_id=?",
            (adventure_id, version_id),
        ).rowcount
        conn.execute(
            "DELETE FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
            (adventure_id, version_id),
        )

    # Devolve o que os mods sobrescreveram, tira este e reaplica os que ficam.
    rebuild_overrides(conn, adventure_id, between=drop)
    deleted_links, deleted_cards = counts["links"], counts["cards"]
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
        "ORDER BY am.position ASC, am.applied_at ASC, am.rowid ASC",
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
        entry = {
            "version_id": version_id,
            "mod_id": str(row.get("mod_id") or "")[:80],
            "title": str(row.get("title") or "").strip()[:_MAX_TITLE],
        }
        previous = row.get("previous_version_id")
        if isinstance(previous, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", previous):
            entry["previous_version_id"] = previous
        out.append(entry)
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
            "SELECT v.id, v.mod_id, v.version, v.package_json, m.title, m.description, m.owner, "
            "m.deleted_at FROM mod_versions v JOIN mods m ON m.id=v.mod_id WHERE v.id=?",
            (version_id,),
        ).fetchone() if isinstance(version_id, str) and schema_ready(conn) else None
        if found is None:
            out.append({"mod_version_id": version_id, "title": (row or {}).get("title") or "",
                        "missing": True})
            continue
        latest = conn.execute(
            "SELECT id, version FROM mod_versions WHERE mod_id=? ORDER BY version DESC LIMIT 1",
            (found["mod_id"],)).fetchone()
        previous = conn.execute(
            "SELECT id, version FROM mod_versions WHERE id=? AND mod_id=?",
            (row.get("previous_version_id"), found["mod_id"])).fetchone() \
            if row.get("previous_version_id") else None
        newer = int(latest["version"]) > int(found["version"]) and not found["deleted_at"]
        out.append({
            "mod_version_id": found["id"], "mod_id": found["mod_id"],
            "version": int(found["version"]), "title": found["title"] or "",
            "description": found["description"] or "", "owner": found["owner"] or "",
            "contents": contents(_loads_package(found["package_json"])), "missing": False,
            "deleted": bool(found["deleted_at"]),
            "update": {"mod_version_id": latest["id"], "version": int(latest["version"])} if newer else None,
            "previous": {"mod_version_id": previous["id"], "version": int(previous["version"])}
            if previous else None,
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
    """Trocas dos mods ligados. No mesmo termo, vale o mod mais abaixo na ordem
    (o último aplicado, se ninguém reordenou).
    Termos que aparecem no título de um card da aventura ficam de fora."""
    table: dict[str, list[str]] = {}
    for package in _enabled_packages(conn, adventure_id):
        block = package.get("replacements")
        if not isinstance(block, dict):
            continue
        for term, options in block.items():
            if isinstance(term, str) and term and isinstance(options, list):
                table[term] = [str(option) for option in options]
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


# --- patch / remove: o que o mod altera no que já existe --------------------

def _has_ops(package: dict) -> bool:
    return bool(package.get("patch") or package.get("remove") or package.get("ai_tasks")
                or any(isinstance(card, dict) and card.get("replace") for card in package.get("cards") or []))


def _sheet_voyage_id(sheet: Any) -> str:
    if isinstance(sheet, str) and sheet.strip().startswith("{"):
        try:
            sheet = json.loads(sheet)
        except ValueError:
            return ""
    value = sheet.get("voyage_id") if isinstance(sheet, dict) else None
    return value if isinstance(value, str) else ""


def _card_model(card_id: str, row: Any, origin: str | None = None) -> dict:
    triggers = row["triggers"] if not isinstance(row, dict) else row.get("triggers")
    if isinstance(triggers, str):
        triggers = db._loads(triggers, [])
    get = (lambda key: row.get(key)) if isinstance(row, dict) else (lambda key: row[key])
    return {
        "id": card_id, "title": get("title") or "", "type": get("type") or "other",
        "triggers": [str(item) for item in triggers] if isinstance(triggers, list) else [],
        "entry": get("entry") or "", "pinned": bool(get("pinned")),
        "voyage_id": _sheet_voyage_id(get("sheet")), "origin": origin,
    }


def _adventure_cards(conn: sqlite3.Connection, adventure_id: str) -> list[dict]:
    return [_card_model(row["id"], row, row["origin_mod_version_id"]) for row in conn.execute(
        "SELECT * FROM story_cards WHERE adventure_id=? ORDER BY created_at ASC, rowid ASC",
        (adventure_id,))]


def _target_label(target: dict) -> str:
    if "voyage_id" in target:
        return f"id {target['voyage_id']}"
    if _is_setting(target):
        return f"{target['section']}: {target['path']}" if target.get("path") else target["section"]
    if "section" in target:
        return f"{target['section']}: {target['title']}"
    return f"{target['type']}: {target['title']}"


def _match_cards(cards: list[dict], target: dict, skip_origin: str | None = None) -> list[dict]:
    from app.sim.state import fold
    if "voyage_id" in target:
        return [card for card in cards if card.get("voyage_id") == target["voyage_id"]]
    return [card for card in cards
            if fold(card["title"]) == fold(target["title"])
            and (card["type"] or "other").casefold() == target["type"].casefold()
            and not (skip_origin and card.get("origin") == skip_origin)]


def _world_row(rows: Any, title: str) -> int:
    from app.sim.state import fold
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        if isinstance(row, dict) and fold(str(row.get("name") or "")) == fold(title):
            return index
    return -1


def _valid_world_row(section: str, row: dict) -> str:
    """'' quando a linha passa no normalizador da seção; senão, o motivo."""
    import copy
    import importlib
    from app.sim import quests
    module, fn_name, _limit = world_sections()[section]
    try:
        getattr(importlib.import_module(f"app.sim.{module}"), fn_name)(copy.deepcopy(row))
    except quests.QuestError as exc:
        return exc.message
    except (TypeError, ValueError, AttributeError) as exc:
        return str(exc) or "formato inválido"
    return ""


def _same(left: Any, right: Any) -> bool:
    """Igualdade como o JSON guarda: 1 e true são valores diferentes."""
    return json.dumps(left, sort_keys=True, ensure_ascii=False) == json.dumps(right, sort_keys=True,
                                                                                 ensure_ascii=False)


def _setting_steps(op: str, row: dict, target: dict, world: dict, base: dict) -> list[dict]:
    """Passos de `patch`/`remove` numa seção de ajustes do mundo.

    Objeto: um passo por caminho de chave (`world_key`), para que cada chave
    volte sozinha. Texto: um passo (`world_text`). O resultado passa pelo
    validador que o editor de mundo usa; o que ele recusa vira `invalid`.
    """
    import copy
    from app import world_edit
    section = target["section"]
    had_section = section in world
    current = world.get(section)
    if setting_shape(section) == "text":
        step = {**base, "kind": "world_text", "section": section, "had": had_section, "before": current}
        if op == "remove":
            if not had_section:
                return [{**base, "kind": "world_text", "missing": True}]
            del world[section]
            return [step]
        values = row.get("set") or {}
        old = current if isinstance(current, str) else ""
        if "append" in values:
            if values["append"] in old:
                return []
            # O mundo guarda texto numa linha só (sim.world._text): junta com espaço.
            wanted = f"{old} {values['append']}" if old.strip() else values["append"]
        else:
            wanted = values.get("text")
        clean, errors = world_edit.check(section, wanted, world)
        if errors:
            return [{**base, "kind": "world_text", "invalid": errors[0]}]
        if had_section and clean == current:
            return []
        world[section] = clean
        return [{**step, "after": clean}]
    if had_section and not isinstance(current, dict):
        return [{**base, "kind": "world_key", "invalid": f"{section}: não é um objeto nesta aventura"}]
    if op == "remove" and "path" not in target:
        if not had_section:
            return [{**base, "kind": "world_key", "missing": True}]
        del world[section]
        return [{**base, "kind": "world_key", "section": section, "path": "", "had": True,
                 "had_section": True, "before": current}]
    pairs = [(target["path"], None)] if op == "remove" else list((row.get("set") or {}).items())
    out: list[dict] = []
    for path, value in pairs:
        key_base = {**base, "kind": "world_key", "label": f"{section}: {path}"}
        parts = world_edit.split_path(path)
        had_section = section in world
        data = copy.deepcopy(world[section]) if had_section else {}
        found, old = world_edit.get_path(data, parts)
        depth = world_edit.existing_depth(data, parts)
        if op == "remove":
            if not found:
                out.append({**key_base, "missing": True})
                continue
            world_edit.del_path(data, parts)
        else:
            if found and _same(old, value):
                continue
            try:
                world_edit.set_path(data, parts, copy.deepcopy(value))
            except ValueError as exc:
                out.append({**key_base, "invalid": str(exc)})
                continue
        _checked, errors = world_edit.check(section, data, world)
        if errors:
            out.append({**key_base, "invalid": errors[0]})
            continue
        world[section] = data
        step = {**key_base, "section": section, "path": path, "had": found, "had_section": had_section,
                "depth": depth, "before": old}
        out.append({**step, "after": value} if op == "patch" else step)
    return out


def _run_ops(package: dict, work: dict, version_id: str | None = None) -> list[dict]:
    """Resolve `replace`, `patch` e `remove` sobre `work` e devolve os passos.

    `work = {"cards": [modelo de card], "world": {seção: valor}}` é alterado no
    lugar (listas, linhas e objetos do mundo são trocados por cópias, nunca mutados).
    Passo sem alvo vem com `missing`; o que o validador do mundo recusa, com `invalid`.
    """
    steps: list[dict] = []
    cards: list[dict] = work["cards"]
    world: dict = work["world"]

    def patch_cards(targets: list[dict], values: dict, target: dict, source: str) -> None:
        for card in targets:
            changed = {key: value for key, value in values.items() if card.get(key) != value}
            if not changed:
                continue
            steps.append({"op": "patch", "kind": "card", "source": source, "target": target,
                          "id": card["id"], "label": card["title"],
                          "before": {key: card.get(key) for key in changed}, "after": changed})
            card.update(changed)

    for card in package.get("cards") or []:
        if not isinstance(card, dict) or not card.get("replace"):
            continue
        target = {"type": card.get("type") or "other", "title": card.get("title") or ""}
        found = _match_cards(cards, target, skip_origin=version_id)
        # Sem alvo o card entra como novo (_insert_content): não é pendência.
        patch_cards(found, {"entry": card.get("entry") or "", "triggers": list(card.get("triggers") or []),
                            "pinned": bool(card.get("pinned"))}, target, "replace")

    for op, rows in (("patch", package.get("patch") or []), ("remove", package.get("remove") or [])):
        for row in rows:
            target = row.get("target") if isinstance(row, dict) else None
            if not isinstance(target, dict):
                continue
            base = {"op": op, "target": target, "label": _target_label(target)}
            if _is_setting(target):
                steps.extend(_setting_steps(op, row, target, world, base))
                continue
            if "section" in target:
                section = target["section"]
                index = _world_row(world.get(section), target["title"])
                if index < 0:
                    steps.append({**base, "kind": "world", "missing": True})
                    continue
                current = world[section][index]
                step = {**base, "kind": "world", "section": section,
                        "name": str(current.get("name") or ""), "index": index, "before": current}
                if op == "patch":
                    merged = {**current, **json.loads(json.dumps(row.get("set") or {}))}
                    if merged == current:
                        continue
                    reason = _valid_world_row(section, merged)
                    if reason:
                        steps.append({**base, "kind": "world", "invalid": reason})
                        continue
                    world[section] = [merged if i == index else item for i, item in enumerate(world[section])]
                    steps.append({**step, "after": merged})
                else:
                    world[section] = [item for i, item in enumerate(world[section]) if i != index]
                    steps.append(step)
                continue
            found = _match_cards(cards, target)
            if not found:
                steps.append({**base, "kind": "card", "missing": True})
            elif op == "patch":
                patch_cards(found, row.get("set") or {}, target, "patch")
            else:
                for card in found:
                    steps.append({**base, "kind": "card", "id": card["id"], "label": card["title"],
                                  "card": dict(card)})
                    cards.remove(card)
    # Instruções por tarefa da IA: o texto do mod entra depois do que o mundo já diz.
    from app.sim import ai_tasks
    for task, text in ai_tasks.flat(package.get("ai_tasks")).items():
        tasks = work.setdefault("ai_tasks", {})
        before = ai_tasks.get(tasks, task)
        if text in before:
            continue
        ai_tasks.put(tasks, task, f"{before} {text}" if before else text)
        steps.append({"op": "patch", "kind": "ai_task", "task": task, "label": ai_tasks.HELP[task][0],
                      "before": before, "after": ai_tasks.get(tasks, task)})
    return steps


def _encode_row(row: sqlite3.Row | dict) -> dict:
    import base64
    return {key: ({"__bytes__": base64.b64encode(row[key]).decode("ascii")}
                  if isinstance(row[key], (bytes, memoryview)) else row[key])
            for key in row.keys() if key != "__rowid__"}


def _decode_value(value: Any) -> Any:
    import base64
    if isinstance(value, dict) and set(value) == {"__bytes__"}:
        return base64.b64decode(value["__bytes__"])
    return value


def _fk_children(conn: sqlite3.Connection) -> dict[str, list[tuple[str, str, str | None, str]]]:
    """{tabela pai: [(tabela filha, coluna, coluna do pai, on_delete)]}."""
    graph: dict[str, list] = {}
    tables = [row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
    for table in tables:
        for fk in conn.execute(f'PRAGMA foreign_key_list("{table}")'):
            graph.setdefault(fk["table"], []).append((table, fk["from"], fk["to"], fk["on_delete"]))
    return graph


def _card_snapshot(conn: sqlite3.Connection, adventure_id: str, card_id: str) -> dict | None:
    """O card e tudo o que some junto com ele (cascatas), para devolver depois."""
    card = conn.execute("SELECT * FROM story_cards WHERE id=? AND adventure_id=?",
                        (card_id, adventure_id)).fetchone()
    if card is None:
        return None
    graph = _fk_children(conn)
    dependents: list[dict] = []
    nulled: list[dict] = []
    seen: set[tuple[str, int]] = set()

    def walk(parent: str, parent_row: sqlite3.Row, depth: int = 0) -> None:
        if depth > 4:
            return
        for child, column, to_column, on_delete in graph.get(parent, []):
            key = to_column or "id"
            if key not in parent_row.keys():
                continue
            try:
                rows = conn.execute(f'SELECT rowid AS __rowid__, * FROM "{child}" WHERE "{column}"=?',
                                    (parent_row[key],)).fetchall()
            except sqlite3.Error:
                continue
            if on_delete == "SET NULL":
                ids = [row["__rowid__"] for row in rows]
                if ids:
                    nulled.append({"table": child, "column": column, "rowids": ids})
                continue
            for row in rows:
                if (child, row["__rowid__"]) in seen:
                    continue
                seen.add((child, row["__rowid__"]))
                dependents.append({"table": child, "row": _encode_row(row)})
                walk(child, row, depth + 1)

    walk("story_cards", card)
    # npc_memories não tem chave estrangeira: db.delete_card apaga à mão.
    try:
        for row in conn.execute("SELECT rowid AS __rowid__, * FROM npc_memories "
                                "WHERE adventure_id=? AND card_id=?", (adventure_id, card_id)):
            if ("npc_memories", row["__rowid__"]) not in seen:
                dependents.append({"table": "npc_memories", "row": _encode_row(row)})
    except sqlite3.Error:
        pass
    return {"card": _encode_row(card), "dependents": dependents, "nulled": nulled}


def _insert_row(conn: sqlite3.Connection, table: str, row: dict) -> None:
    columns = {info[1] for info in conn.execute(f'PRAGMA table_info("{table}")')}
    keep = {key: _decode_value(value) for key, value in row.items() if key in columns}
    if not keep:
        return
    names = ", ".join(f'"{key}"' for key in keep)
    marks = ", ".join("?" for _ in keep)
    conn.execute(f'INSERT OR IGNORE INTO "{table}"({names}) VALUES({marks})', tuple(keep.values()))


def _restore_card(conn: sqlite3.Connection, adventure_id: str, snapshot: dict) -> bool:
    card = snapshot.get("card") if isinstance(snapshot, dict) else None
    if not isinstance(card, dict) or not card.get("id"):
        return False
    if conn.execute("SELECT 1 FROM story_cards WHERE id=?", (card["id"],)).fetchone():
        return False
    _insert_row(conn, "story_cards", card)
    for item in snapshot.get("dependents") or []:
        try:
            _insert_row(conn, item["table"], item["row"])
        except sqlite3.Error as exc:
            log.warning("mod restore: %s row skipped on %s: %s", item.get("table"), adventure_id, exc)
    for item in snapshot.get("nulled") or []:
        marks = ",".join("?" for _ in item["rowids"])
        try:
            conn.execute(
                f'UPDATE "{item["table"]}" SET "{item["column"]}"=? '
                f'WHERE rowid IN ({marks}) AND "{item["column"]}" IS NULL',
                (card["id"], *item["rowids"]))
        except sqlite3.Error:
            pass
    return True


_CARD_COLUMNS = {"title": "title", "type": "type", "triggers": "triggers", "entry": "entry", "pinned": "pinned"}


def _write_card_fields(conn: sqlite3.Connection, card_id: str, values: dict) -> None:
    sets, params = [], []
    for field, value in values.items():
        if field not in _CARD_COLUMNS:
            continue
        sets.append(f"{_CARD_COLUMNS[field]}=?")
        params.append(json.dumps(value, ensure_ascii=False) if field == "triggers"
                      else int(bool(value)) if field == "pinned" else value)
    if sets:
        conn.execute(f"UPDATE story_cards SET {', '.join(sets)}, updated_at=? WHERE id=?",
                     (*params, db.utcnow(), card_id))


def _record_override(conn: sqlite3.Connection, adventure_id: str, version_id: str, kind: str,
                     target_id: str, before: Any, after: Any = None) -> None:
    conn.execute(
        "INSERT INTO adventure_mod_overrides(adventure_id, mod_version_id, target_kind, target_id,"
        " before_json, after_json, created_at) VALUES(?,?,?,?,?,?,?)",
        (adventure_id, version_id, kind, target_id,
         json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), db.utcnow()))


def _apply_ops(conn: sqlite3.Connection, adventure_id: str, version_id: str, package: dict,
               sim: dict) -> list[dict]:
    """Aplica os passos do pacote na aventura e grava o valor de antes de cada um."""
    world = sim.get("world") if isinstance(sim.get("world"), dict) else {}
    work = {"cards": _adventure_cards(conn, adventure_id), "world": dict(world),
            "ai_tasks": json.loads(json.dumps(world.get("ai_tasks"))) if isinstance(world.get("ai_tasks"), dict) else {}}
    steps = _run_ops(package, work, version_id)
    touched_world = False
    for step in steps:
        if step.get("missing") or step.get("invalid"):
            continue
        if step["kind"] == "ai_task":
            touched_world = True
            work["world"]["ai_tasks"] = work["ai_tasks"]
            _record_override(conn, adventure_id, version_id, "ai_task", step["task"],
                             {"text": step["before"]}, {"text": step["after"]})
        elif step["kind"] == "card" and step["op"] == "patch":
            _write_card_fields(conn, step["id"], step["after"])
            _record_override(conn, adventure_id, version_id, "card", step["id"], step["before"], step["after"])
        elif step["kind"] == "card":
            snapshot = _card_snapshot(conn, adventure_id, step["id"])
            if snapshot is None:
                continue
            db.delete_card(conn, adventure_id, step["id"])
            _record_override(conn, adventure_id, version_id, "card_removed", step["id"], snapshot)
        elif step["kind"] in ("world_key", "world_text"):
            touched_world = True
            target_id = f"{step['section']}:{step['path']}" if step["kind"] == "world_key" else step["section"]
            before = {"had": bool(step["had"]), "value": step["before"]}
            if step["kind"] == "world_key":
                before.update(had_section=bool(step["had_section"]), depth=int(step.get("depth") or 0))
            _record_override(conn, adventure_id, version_id, step["kind"], target_id, before,
                             {"value": step["after"]} if "after" in step else {"gone": True})
        else:
            touched_world = True
            target_id = f"{step['section']}:{step['name']}"
            if step["op"] == "patch":
                _record_override(conn, adventure_id, version_id, "world", target_id,
                                 step["before"], step["after"])
            else:
                _record_override(conn, adventure_id, version_id, "world_removed", target_id,
                                 {"row": step["before"], "index": step["index"]})
    if touched_world:
        sim["world"] = work["world"]
    return steps


def _revert_setting(world: dict, kind: str, target_id: str, before: dict, after: dict) -> None:
    """Devolve uma chave de objeto ou um texto do mundo, se ainda está como o mod deixou."""
    import copy
    from app import world_edit
    section, _, path = target_id.partition(":")
    if kind == "world_text" or not path:
        # Texto, ou a seção inteira que o mod tirou.
        if after.get("gone"):
            if section not in world:
                world[section] = before.get("value")
        elif section in world and world[section] == after.get("value"):
            if before.get("had"):
                world[section] = before.get("value")
            else:
                del world[section]
        return
    try:
        parts = world_edit.split_path(path)
    except ValueError:
        return
    if section in world and not isinstance(world[section], dict):
        return
    data = copy.deepcopy(world[section]) if section in world else {}
    found, current = world_edit.get_path(data, parts)
    if after.get("gone"):
        if found:
            return
        try:
            world_edit.set_path(data, parts, before.get("value"))
        except ValueError:
            return
    elif not found or not _same(current, after.get("value")):
        return
    elif before.get("had"):
        world_edit.set_path(data, parts, before.get("value"))
    else:
        depth = before.get("depth")
        world_edit.del_path(data, parts, keep=depth if isinstance(depth, int) else None)
    if not data and before.get("had_section") is False:
        world.pop(section, None)
    else:
        world[section] = data


def _revert_overrides(conn: sqlite3.Connection, adventure_id: str, sim: dict) -> int:
    """Devolve, do mais novo para o mais antigo, o que os mods sobrescreveram.

    Um valor só volta se ainda é o que o mod deixou: edição feita depois, à mão
    ou por um mundo reinstalado, fica como está.
    """
    rows = conn.execute(
        "SELECT * FROM adventure_mod_overrides WHERE adventure_id=? ORDER BY id DESC",
        (adventure_id,)).fetchall()
    world = dict(sim.get("world")) if isinstance(sim.get("world"), dict) else None
    for row in rows:
        before = db._loads(row["before_json"], None)
        after = db._loads(row["after_json"], None)
        kind = row["target_kind"]
        if kind == "card" and isinstance(before, dict):
            current = conn.execute("SELECT * FROM story_cards WHERE id=? AND adventure_id=?",
                                   (row["target_id"], adventure_id)).fetchone()
            if current is None:
                continue
            model = _card_model(current["id"], current)
            restore = {field: value for field, value in before.items()
                       if not isinstance(after, dict) or model.get(field) == after.get(field)}
            _write_card_fields(conn, row["target_id"], restore)
        elif kind == "card_removed":
            _restore_card(conn, adventure_id, before)
        elif kind == "ai_task" and world is not None:
            from app.sim import ai_tasks
            tasks = json.loads(json.dumps(world.get("ai_tasks"))) if isinstance(world.get("ai_tasks"), dict) else {}
            if isinstance(after, dict) and ai_tasks.get(tasks, row["target_id"]) == after.get("text"):
                ai_tasks.put(tasks, row["target_id"], (before or {}).get("text") or "")
                if tasks:
                    world["ai_tasks"] = tasks
                else:
                    world.pop("ai_tasks", None)
        elif kind in ("world_key", "world_text") and world is not None:
            if isinstance(before, dict) and isinstance(after, dict):
                _revert_setting(world, kind, row["target_id"], before, after)
        elif kind in ("world", "world_removed") and world is not None:
            section, _, name = row["target_id"].partition(":")
            rows_now = world.get(section)
            if not isinstance(rows_now, list):
                continue
            index = _world_row(rows_now, name)
            if kind == "world":
                if index >= 0 and rows_now[index] == after:
                    world[section] = [before if i == index else item for i, item in enumerate(rows_now)]
            elif index < 0 and isinstance(before, dict) and isinstance(before.get("row"), dict):
                at = before.get("index")
                at = min(at, len(rows_now)) if isinstance(at, int) and at >= 0 else len(rows_now)
                world[section] = rows_now[:at] + [before["row"]] + rows_now[at:]
    if rows:
        conn.execute("DELETE FROM adventure_mod_overrides WHERE adventure_id=?", (adventure_id,))
        if world is not None:
            sim["world"] = world
    return len(rows)


def rebuild_overrides(conn: sqlite3.Connection, adventure_id: str, *, between=None,
                      report: dict | None = None) -> bool:
    """Refaz o que os mods sobrescrevem: devolve tudo e reaplica os ligados, na ordem.

    É assim que "o mod mais abaixo vence" e que desligar um mod do meio devolve
    o valor certo. `between()` roda entre devolver e reaplicar (remover um mod,
    trocar de versão). Sem nada a devolver nem a aplicar, não mexe na aventura.
    """
    from app.sim import state as sim_state
    has_rows = conn.execute(
        "SELECT 1 FROM adventure_mod_overrides WHERE adventure_id=? LIMIT 1", (adventure_id,)).fetchone()
    if not has_rows and between is None \
            and not any(_has_ops(package) for _id, package in _enabled_versions(conn, adventure_id)):
        return False
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure:
        if between is not None:
            between()
        return False
    sim = sim_state.load(adventure)
    world_before = json.dumps(sim.get("world"), sort_keys=True, ensure_ascii=False)
    _revert_overrides(conn, adventure_id, sim)
    if between is not None:
        between()
    for version_id, package in _enabled_versions(conn, adventure_id):
        if _has_ops(package):
            steps = _apply_ops(conn, adventure_id, version_id, package, sim)
            if report is not None:
                report.setdefault("steps", {})[version_id] = steps
    if json.dumps(sim.get("world"), sort_keys=True, ensure_ascii=False) != world_before:
        db.set_sim_state(conn, adventure_id, sim)
    return True


def list_overrides(conn: sqlite3.Connection, adventure_id: str, version_id: str | None = None) -> list[dict]:
    query = "SELECT * FROM adventure_mod_overrides WHERE adventure_id=?"
    params: list[Any] = [adventure_id]
    if version_id:
        query += " AND mod_version_id=?"
        params.append(version_id)
    return [{
        "mod_version_id": row["mod_version_id"], "target_kind": row["target_kind"],
        "target_id": row["target_id"], "before": db._loads(row["before_json"], None),
        "after": db._loads(row["after_json"], None), "created_at": row["created_at"],
    } for row in conn.execute(query + " ORDER BY id ASC", params)]


# --- ordem, atualização e volta de versão ----------------------------------

def reorder_applied(conn: sqlite3.Connection, adventure_id: str, order: list[str]) -> dict:
    """Nova ordem dos mods da aventura. Quem fica mais abaixo vence nos conflitos."""
    require_schema(conn)
    current = [row["mod_version_id"] for row in conn.execute(
        "SELECT mod_version_id FROM adventure_mods WHERE adventure_id=? "
        "ORDER BY position ASC, applied_at ASC, rowid ASC", (adventure_id,))]
    wanted = [item for item in dict.fromkeys(order) if item in current]
    if set(wanted) != set(current):
        raise GameError.bad_request("invalid_order", "a ordem precisa listar todos os mods aplicados")
    for position, version_id in enumerate(wanted, start=1):
        conn.execute("UPDATE adventure_mods SET position=? WHERE adventure_id=? AND mod_version_id=?",
                     (position, adventure_id, version_id))
    rebuild_overrides(conn, adventure_id)
    sync_adventure(conn, adventure_id)
    return list_applied(conn, adventure_id)


def update_applied(conn: sqlite3.Connection, adventure_id: str, version_id: str, username: str,
                   target_version_id: str | None = None, *, report: dict | None = None) -> dict:
    """Troca a versão aplicada de um mod por outra do mesmo mod (a mais nova, por padrão).

    Mantém posição e ligado/desligado. Card que existe nas duas versões continua
    o mesmo registro (memórias e retrato ficam) com o conteúdo da versão nova;
    o que só a antiga tinha sai. A versão de antes fica guardada para voltar.
    """
    require_schema(conn)
    applied = conn.execute(
        "SELECT am.*, v.mod_id, v.version FROM adventure_mods am JOIN mod_versions v "
        "ON v.id=am.mod_version_id WHERE am.adventure_id=? AND am.mod_version_id=?",
        (adventure_id, version_id)).fetchone()
    if applied is None:
        raise GameError.not_found("Mod aplicado não encontrado.")
    if target_version_id:
        target = conn.execute("SELECT * FROM mod_versions WHERE id=? AND mod_id=?",
                              (target_version_id, applied["mod_id"])).fetchone()
    else:
        target = conn.execute("SELECT * FROM mod_versions WHERE mod_id=? ORDER BY version DESC LIMIT 1",
                              (applied["mod_id"],)).fetchone()
    if target is None:
        raise GameError.not_found("Versão do mod não encontrada.")
    if target["id"] == version_id:
        return _applied_view(conn, adventure_id, version_id)
    # Voltar para a versão que já esteve aqui vale mesmo se o mod saiu do catálogo.
    if target["id"] != applied["previous_version_id"]:
        _load_readable_version(conn, target["id"], username)
    if conn.execute("SELECT 1 FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
                    (adventure_id, target["id"])).fetchone():
        raise GameError(409, "already_applied", "essa versão já está aplicada nesta aventura")
    package = _loads_package(target["package_json"])
    if package is None:
        raise GameError.bad_request("invalid_package", "O pacote guardado está ilegível.")
    old_package = _loads_package(conn.execute(
        "SELECT package_json FROM mod_versions WHERE id=?", (version_id,)).fetchone()[0]) or {}
    old_version = conn.execute("SELECT * FROM mod_versions WHERE id=?", (version_id,)).fetchone()
    forward = int(target["version"]) > int(applied["version"])

    def swap() -> None:
        new_cards = {card["key"]: card for card in package.get("cards") or []
                     if isinstance(card, dict) and card.get("key")}
        for card in old_package.get("cards") or []:
            if not isinstance(card, dict) or not card.get("key"):
                continue
            _own, mine = _origin_card_id(conn, adventure_id, old_version, card["key"])
            if not mine:
                continue
            fresh = new_cards.get(card["key"])
            if fresh is None:
                db.delete_card(conn, adventure_id, mine)
                continue
            _write_card_fields(conn, mine, {field: fresh.get(field) for field in CARD_SET_FIELDS})
            conn.execute("UPDATE story_cards SET origin_mod_version_id=? WHERE id=?", (target["id"], mine))
        conn.execute("DELETE FROM location_links WHERE adventure_id=? AND origin_mod_version_id=?",
                     (adventure_id, version_id))
        conn.execute(
            "UPDATE adventure_mods SET mod_version_id=?, previous_version_id=? "
            "WHERE adventure_id=? AND mod_version_id=?",
            (target["id"], version_id if forward else None, adventure_id, version_id))
        _insert_content(conn, adventure_id, target, package)

    rebuild_overrides(conn, adventure_id, between=swap, report=report)
    sync_adventure(conn, adventure_id)
    return _applied_view(conn, adventure_id, target["id"])


# --- catálogo: duplicar e apagar -------------------------------------------

def duplicate_mod(conn: sqlite3.Connection, username: str, mod_id: str) -> dict:
    """Cópia privada da versão mais nova, de quem pediu, para editar à vontade."""
    mod = get_mod(conn, username, mod_id)
    package = _latest_package(conn, mod_id)
    if package is None:
        raise GameError.bad_request("invalid_package", "O pacote guardado está ilegível.")
    title = (mod["title"][:_MAX_TITLE - 8] + " (cópia)").strip()
    return publish_mod(conn, username, title=title, description=mod["description"],
                       visibility="private", package=package)


def delete_mod(conn: sqlite3.Connection, username: str, mod_id: str) -> dict:
    """Tira o mod do catálogo. Aventuras e mundos que já o usam continuam com ele."""
    require_schema(conn)
    mod = _mod_or_none(conn, mod_id)
    if mod is None or not _can_read(mod, username):
        raise GameError.not_found("Mod não encontrado.")
    if not _can_edit(mod, username):
        raise GameError(403, "forbidden", "Só o dono do mod pode apagá-lo.")
    conn.execute("UPDATE mods SET deleted_at=?, updated_at=? WHERE id=?", (db.utcnow(), db.utcnow(), mod_id))
    in_use = conn.execute(
        "SELECT COUNT(*) FROM adventure_mods am JOIN mod_versions v ON v.id=am.mod_version_id "
        "WHERE v.mod_id=?", (mod_id,)).fetchone()[0]
    return {"deleted": True, "id": mod_id, "applied_adventures": int(in_use)}


# --- prévia -----------------------------------------------------------------

_WORLD_REFS = (
    # (seção, caminho na linha, seção citada)
    ("traits", "powers", "powers"),
    ("traits", "items", "items"),
    ("traits", "category", "trait_categories"),
    ("premade_characters", "traits", "traits"),
    ("premade_characters", "items", "items"),
    ("powers", "cost", "resources"),
)


def _ref_names(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        name = value.get("name") or value.get("resource")
        return [name] if isinstance(name, str) else []
    if isinstance(value, list):
        return [name for item in value for name in _ref_names(item)]
    return []


def _world_names(world: dict, section: str) -> set[str]:
    from app.sim.state import fold
    out: set[str] = set()
    for row in world.get(section) if isinstance(world.get(section), list) else []:
        if isinstance(row, dict):
            out.update(fold(str(row[key])) for key in ("name", "id") if row.get(key))
    return out


def _world_dangling(before: dict, after: dict) -> list[dict]:
    """Linhas do mundo que passam a citar algo que o mod tirou."""
    from app.sim.state import fold
    out: list[dict] = []
    for section, field, cited in _WORLD_REFS:
        gone = _world_names(before, cited) - _world_names(after, cited)
        if not gone:
            continue
        for row in after.get(section) if isinstance(after.get(section), list) else []:
            if not isinstance(row, dict):
                continue
            for name in _ref_names(row.get(field)):
                if fold(name) in gone:
                    out.append({"kind": "reference", "label": f"{section}: {row.get('name') or ''}",
                                "reason": f"cita {cited}: {name}, que o mod remove"})
    return out


def _adventure_state(conn: sqlite3.Connection, adventure_id: str) -> dict:
    from app.sim import quests, state as sim_state
    adventure = db.get_adventure(conn, adventure_id) or {}
    sim = sim_state.load(adventure)
    world = sim.get("world") if isinstance(sim.get("world"), dict) else {}
    cards = {card["id"]: card for card in _adventure_cards(conn, adventure_id)}
    links = [dict(row) for row in conn.execute(
        "SELECT id, from_card_id, to_card_id FROM location_links WHERE adventure_id=?", (adventure_id,))]
    current = conn.execute("SELECT current_card_id FROM map_state WHERE adventure_id=?",
                           (adventure_id,)).fetchone()
    return {
        "cards": cards, "links": links, "current_card_id": current["current_card_id"] if current else None,
        "world": {section: list(world.get(section) or []) for section in world_sections()
                  if isinstance(world.get(section), list)},
        "settings": {section: world[section] for section in setting_sections() if section in world},
        "triggers": [row.get("id") for row in quests.triggers_of(sim) if isinstance(row, dict)],
        "ai_tasks": _flat_tasks(world.get("ai_tasks")),
        "appends": enabled_appends(conn, adventure_id),
        "replacements": {term: options for package in _enabled_packages(conn, adventure_id)
                         for term, options in (package.get("replacements") or {}).items()},
        "scripts": {hook: len(enabled_hook_scripts(conn, adventure_id, hook)) for hook in scripting.SCRIPT_HOOKS},
        "mods": conn.execute("SELECT COUNT(*) FROM adventure_mods WHERE adventure_id=?",
                             (adventure_id,)).fetchone()[0],
    }


def _scenario_state(conn: sqlite3.Connection, scenario: dict, rows: list[dict],
                    report: dict | None = None) -> dict:
    """O mesmo retrato para um mundo: os cards e o JSON do cenário com os mods da lista."""
    config = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    cards = [_card_model(f"cenario:{index}", card)
             for index, card in enumerate(scenario.get("story_cards") or []) if isinstance(card, dict)]
    work = {"cards": cards, "world": {section: list(config[section]) for section in world_sections()
                                      if isinstance(config.get(section), list)},
            "ai_tasks": json.loads(json.dumps(config.get("ai_tasks"))) if isinstance(config.get("ai_tasks"), dict) else {}}
    # Ajustes e textos do mundo (e os modos, que conferem `default_mode`): os passos trocam por cópia.
    work["world"].update({section: config[section] for section in (*setting_sections(), "game_modes")
                          if section in config})
    triggers = [row.get("id") or f"mundo:{index}" for index, row in enumerate(config.get("triggers") or [])
                if isinstance(row, dict)]
    appends: dict[str, list[str]] = {field: [] for field in APPEND_FIELDS}
    replacements: dict[str, list[str]] = {}
    scripts = {hook: 0 for hook in scripting.SCRIPT_HOOKS}
    links: list[dict] = []
    for row in rows:
        version_id = row.get("version_id")
        found = conn.execute("SELECT package_json FROM mod_versions WHERE id=?", (version_id,)).fetchone()
        package = _loads_package(found["package_json"]) if found else None
        if package is None:
            continue
        for card in package.get("cards") or []:
            if not isinstance(card, dict):
                continue
            target = {"type": card.get("type") or "other", "title": card.get("title") or ""}
            if card.get("replace") and _match_cards(work["cards"], target):
                continue
            work["cards"].append(_card_model(f"mod:{version_id}:{card.get('key')}", card, version_id))
        links.extend({"id": f"mod:{version_id}:{index}", "from_card_id": f"mod:{version_id}:{link.get('from_key')}",
                      "to_card_id": f"mod:{version_id}:{link.get('to_key')}"}
                     for index, link in enumerate(package.get("links") or []) if isinstance(link, dict))
        steps = _run_ops(package, work, version_id)
        if report is not None:
            report.setdefault("steps", {})[version_id] = steps
        triggers.extend(f"{_TRIGGER_PREFIX}{version_id}:{item['id']}" for item in package.get("triggers") or []
                        if isinstance(item, dict) and item.get("id"))
        for field in APPEND_FIELDS:
            text = (package.get("append") or {}).get(field) or ""
            if isinstance(text, str) and text.strip():
                appends[field].append(text.strip())
        replacements.update(package.get("replacements") or {})
        for hook in scripts:
            if str((package.get("scripts") or {}).get(hook) or "").strip():
                scripts[hook] += 1
    return {
        "cards": {card["id"]: card for card in work["cards"]}, "links": links, "current_card_id": None,
        "world": {section: work["world"][section] for section in world_sections() if section in work["world"]},
        "settings": {section: work["world"][section] for section in setting_sections()
                     if section in work["world"]},
        "triggers": triggers, "ai_tasks": _flat_tasks(work["ai_tasks"]),
        "appends": {field: "\n\n".join(parts) for field, parts in appends.items()},
        "replacements": replacements, "scripts": scripts, "mods": len(rows),
    }


def _flat_tasks(tasks: Any) -> dict[str, str]:
    from app.sim import ai_tasks
    return ai_tasks.flat(tasks)


def _short(value: Any, limit: int = 160) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit].rstrip() + "…"
    return value


def _setting_diff(old: Any, new: Any, as_object: bool, prefix: str = "") -> tuple[list[dict], list[str]]:
    """(campos que mudam, caminhos de chave que saem) entre dois valores de uma seção de ajustes."""
    if not as_object or not isinstance(new, dict) or not isinstance(old, dict) and prefix:
        if _same(old, new):
            return [], []
        return [{"field": prefix or "text", "before": _short(old), "after": _short(new)}], []
    old = old if isinstance(old, dict) else {}
    fields: list[dict] = []
    gone: list[str] = []
    for key in [*old, *(key for key in new if key not in old)]:
        path = f"{prefix}.{key}" if prefix else str(key)
        if key not in new:
            gone.append(path)
            continue
        more, less = _setting_diff(old.get(key), new[key], True, path)
        fields.extend(more)
        gone.extend(less)
    return fields, gone


def _diff_report(before: dict, after: dict, steps: list[dict], *, max_mods: int | None = None) -> dict:
    """O que muda entre dois retratos: entra, muda, sai, fica sem destino, passa do limite."""
    from app.sim.state import fold
    adds = {
        "cards": [card["title"] for card_id, card in after["cards"].items() if card_id not in before["cards"]],
        "links": max(0, len(after["links"]) - len(before["links"])),
        "triggers": [str(item).rsplit(":", 1)[-1] for item in after["triggers"] if item not in before["triggers"]],
        "replacements": sorted(term for term, options in after["replacements"].items()
                               if before["replacements"].get(term) != options),
        "instructions": [field for field in APPEND_FIELDS
                         if after["appends"].get(field) != before["appends"].get(field)],
        "scripts": [hook for hook, count in after["scripts"].items() if count != before["scripts"].get(hook, 0)],
        "ai_tasks": [task for task, text in (after.get("ai_tasks") or {}).items()
                     if (before.get("ai_tasks") or {}).get(task) != text],
    }
    changes: list[dict] = []
    removes: list[dict] = []
    dangling: list[dict] = []
    for card_id, card in before["cards"].items():
        now = after["cards"].get(card_id)
        if now is None:
            removes.append({"kind": "card", "label": card["title"], "type": card["type"]})
            routes = sum(1 for link in before["links"] if card_id in (link["from_card_id"], link["to_card_id"]))
            if routes:
                dangling.append({"kind": "link", "label": card["title"],
                                 "reason": f"{routes} rota(s) do mapa somem junto"})
            if before.get("current_card_id") == card_id:
                dangling.append({"kind": "location", "label": card["title"],
                                 "reason": "é o local atual da aventura"})
            continue
        fields = [{"field": field, "before": _short(card.get(field)), "after": _short(now.get(field))}
                  for field in CARD_SET_FIELDS if card.get(field) != now.get(field)]
        if fields:
            changes.append({"kind": "card", "label": card["title"], "fields": fields})
    for section in sorted(set(before["world"]) | set(after["world"])):
        old = {fold(str(row.get("name") or "")): row for row in before["world"].get(section) or []
               if isinstance(row, dict)}
        new = {fold(str(row.get("name") or "")): row for row in after["world"].get(section) or []
               if isinstance(row, dict)}
        for key, row in old.items():
            if key not in new:
                removes.append({"kind": "world", "label": f"{section}: {row.get('name') or ''}", "type": section})
            elif new[key] != row:
                fields = [{"field": field, "before": _short(row.get(field)), "after": _short(new[key].get(field))}
                          for field in sorted(set(row) | set(new[key])) if row.get(field) != new[key].get(field)]
                changes.append({"kind": "world", "label": f"{section}: {row.get('name') or ''}", "fields": fields})
    old_settings, new_settings = before.get("settings") or {}, after.get("settings") or {}
    for section in sorted(set(old_settings) | set(new_settings)):
        if section not in new_settings:
            removes.append({"kind": "world_setting", "label": section, "type": section, "section": section})
            continue
        fields, gone = _setting_diff(old_settings.get(section), new_settings[section],
                                     setting_shape(section) == "dict")
        if fields:
            changes.append({"kind": "world_setting", "label": section, "section": section, "fields": fields})
        removes.extend({"kind": "world_setting", "label": f"{section}: {path}", "type": section,
                        "section": section, "path": path} for path in gone)
    for step in steps:
        if step.get("missing"):
            dangling.append({"kind": "target", "label": step["label"],
                             "reason": "alvo não encontrado: " + ("nada a alterar" if step["op"] == "patch"
                                                                  else "nada a remover")})
        elif step.get("invalid"):
            dangling.append({"kind": "invalid", "label": step["label"], "reason": step["invalid"]})
    dangling.extend(_world_dangling(before["world"], after["world"]))
    limits: list[dict] = []
    if len(after["triggers"]) > _WORLD_TRIGGER_LIMIT and len(after["triggers"]) > len(before["triggers"]):
        limits.append({"what": "gatilhos", "count": len(after["triggers"]), "max": _WORLD_TRIGGER_LIMIT})
    for field in APPEND_FIELDS:
        size = len(after["appends"].get(field) or "")
        if size > _MAX_TEXT and size > len(before["appends"].get(field) or ""):
            limits.append({"what": f"texto de {field} somado dos mods", "count": size, "max": _MAX_TEXT})
    if max_mods is not None and after["mods"] > max_mods:
        limits.append({"what": "mods no mundo", "count": after["mods"], "max": max_mods})
    return {"adds": adds, "changes": changes, "removes": removes, "dangling": dangling, "limits": limits,
            "empty": not (any(adds.values()) or changes or removes)}


def _preview_header(conn: sqlite3.Connection, version: sqlite3.Row, replaced: sqlite3.Row | None) -> dict:
    return {
        "mod": {"mod_id": version["mod_id"], "mod_version_id": version["id"],
                "version": int(version["version"]), "title": version["title"] or ""},
        "replaces": {"mod_version_id": replaced["id"], "version": int(replaced["version"])} if replaced else None,
    }


def preview_adventure(conn: sqlite3.Connection, adventure_id: str, version_id: str, username: str) -> dict:
    """O que aplicar esta versão mudaria na aventura, sem aplicar.

    Se outra versão do mesmo mod já está aplicada, a prévia é a da atualização.
    A operação roda de verdade dentro de um savepoint, que é desfeito no fim: a
    prévia nunca diverge do que o aplicar faz.
    """
    require_schema(conn)
    version = _load_readable_version(conn, version_id, username)
    replaced = conn.execute(
        "SELECT v.id, v.version FROM adventure_mods am JOIN mod_versions v ON v.id=am.mod_version_id "
        "WHERE am.adventure_id=? AND v.mod_id=? AND v.id!=?",
        (adventure_id, version["mod_id"], version_id)).fetchone()
    already = conn.execute("SELECT 1 FROM adventure_mods WHERE adventure_id=? AND mod_version_id=?",
                           (adventure_id, version_id)).fetchone() is not None
    before = _adventure_state(conn, adventure_id)
    report: dict = {}
    conn.execute("SAVEPOINT mod_preview")
    try:
        if replaced is not None and not already:
            update_applied(conn, adventure_id, replaced["id"], username, version_id, report=report)
        else:
            apply_version(conn, adventure_id, version_id, username, report=report)
        after = _adventure_state(conn, adventure_id)
        applied_id = version_id
        steps = (report.get("steps") or {}).get(applied_id, [])
    finally:
        conn.execute("ROLLBACK TO mod_preview")
        conn.execute("RELEASE mod_preview")
    out = _diff_report(before, after, steps)
    out.update(_preview_header(conn, version, replaced if not already else None))
    out["already_applied"] = already
    return out


def preview_scenario(conn: sqlite3.Connection, scenario: dict, version_id: str, username: str) -> dict:
    """A mesma prévia para um mundo: contra os cards e o JSON de mundo do cenário."""
    require_schema(conn)
    version = _load_readable_version(conn, version_id, username)
    config = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    rows = [row for row in config.get("mods") or [] if isinstance(row, dict)]
    replaced = None
    wanted: list[dict] = []
    for row in rows:
        if row.get("mod_id") == version["mod_id"] and row.get("version_id") != version_id:
            replaced = conn.execute("SELECT id, version FROM mod_versions WHERE id=?",
                                    (row.get("version_id"),)).fetchone()
            wanted.append({**row, "version_id": version_id})
        else:
            wanted.append(row)
    already = any(row.get("version_id") == version_id for row in rows)
    if not already and replaced is None:
        wanted.append({"version_id": version_id, "mod_id": version["mod_id"]})
    report: dict = {}
    before = _scenario_state(conn, scenario, rows)
    after = _scenario_state(conn, scenario, wanted, report)
    out = _diff_report(before, after, (report.get("steps") or {}).get(version_id, []),
                       max_mods=_MAX_WORLD_MODS)
    out.update(_preview_header(conn, version, replaced))
    out["already_applied"] = already
    return out
