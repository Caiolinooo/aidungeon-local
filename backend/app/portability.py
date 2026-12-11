"""Pacote nativo de aventura: salvar, restaurar e duplicar com o estado inteiro.

O ZIP do AI Dungeon (exporter/importer) continua igual. Este formato leva o
que aquele perde: estado do motor, memórias dos NPCs, eventos do mundo, mapa,
diário, imagens, fotos de referência e vozes clonadas quando permitido.

Arquivo (.zip):
    manifest.json   formato, versão, contagens, assets com sha256, omissões
    state.json      linhas das tabelas da aventura (colunas como no banco)
    assets/images/<sha256>.<ext>       imagens e clipes
    assets/references/<sha256>.<ext>   fotos de referência de NPC fictício
    assets/audio/<sha256>.<ext>        faixas da trilha própria da campanha

`state["extras"]` (opcional, ver app/package_extras.py) leva as versões de mod
instaladas, o que os mods sobrescreveram, o log de edições e a trilha própria:
a campanha restaurada ainda desliga um mod e desfaz uma edição.

Privacidade. Nunca entram: contas, senhas, chaves, settings, shares, jobs,
intenções pendentes e o histórico de desfazer (turn_canon e world_undo, que
guardam rowids desta instalação). No pacote o dono vira `_dono` e os outros
jogadores `_jogadorN` nos campos conhecidos. Fotos e vozes de cartas marcadas
como pessoa real ou identidade privada ficam de fora do pacote. Voz clonada só
entra se o clone for do dono da aventura. Caminhos do disco (imagens e fotos de
referência) não entram: a ficha passa a citar o asset do pacote.

Duplicar na mesma instalação: se quem duplica é o próprio dono, a foto validada
da carta (nome `<card_id>-<sha12>` conferido com o conteúdo) e a voz dele seguem
mesmo em identidade privada. Admin duplicando aventura alheia não leva essas
mídias nem vozes clonadas do dono.

Restaurar gera IDs novos para tudo, então o mesmo pacote pode ser restaurado
várias vezes e a duplicata nunca compartilha linha ou arquivo com a original.
Referências do arquivo são conferidas contra o grafo importado: vínculo para
carta, imagem ou aventura que não veio no pacote é desfeito; cenário e mod só
ficam se quem restaura pode vê-los; caminho de foto que não é asset listado
é apagado da ficha. A duplicação usa o mesmo caminho, lendo do disco.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any, Callable

from app import access, db, likeness, package_extras, settings_store
from app.errors import GameError
from app.users import is_admin

FORMAT = "aidungeon-local.adventure"
FORMAT_VERSION = 1

# Limites (bytes). O upload é contado ao copiar; o zip é conferido membro a membro.
LIMITS = {
    "max_package_bytes": 1024 * 1024 * 1024,      # arquivo enviado
    "max_state_bytes": 256 * 1024 * 1024,         # state.json descomprimido
    "max_asset_bytes": 256 * 1024 * 1024,         # um asset
    "max_total_bytes": 4 * 1024 * 1024 * 1024,    # soma descomprimida
    "max_members": 50_000,
    "free_disk_margin_bytes": 64 * 1024 * 1024,
}

OWNER_ALIAS = "_dono"
_PLAYER_ALIAS = "_jogador{}"

_HEX_ID = re.compile(r"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
_ASSET_PATH = re.compile(r"^assets/(images|references)/([0-9a-f]{64})\.(png|jpg|jpeg|webp|mp4)$")
_MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".mp4": "video/mp4"}

# Tabelas por aventura, na ordem de inserção (chaves estrangeiras).
# (tabela, ORDER BY) — ordem preserva rowid relativo (memórias de NPC, ticks).
TABLES: tuple[tuple[str, str], ...] = (
    ("story_cards", "rowid"),
    ("actions", "seq"),
    ("images", "rowid"),
    ("memories", "id"),
    ("npc_memories", "rowid"),
    ("location_links", "rowid"),
    ("map_state", "rowid"),
    ("map_positions", "rowid"),
    ("journal_entries", "rowid"),
    ("location_images", "rowid"),
    ("item_meta", "rowid"),
    ("world_events", "event_id"),
    ("world_event_counters", "rowid"),
    ("sim_runtime", "rowid"),
    ("sim_ticks", "rowid"),
    ("adventure_mods", "rowid"),
    ("character_catalog_instances", "rowid"),
)
# Ficam de fora de propósito (ver docstring).
EXCLUDED_TABLES = ("adventure_shares", "jobs", "pending_intents", "turn_canon")
# Colunas que guardam JSON com usernames, ids de action ou caminhos.
JSON_COLUMNS = {
    "adventures": ("sim_state", "ui_state", "ui_profile"),
    "story_cards": ("sheet",),
    "actions": ("rules_json",),
    "world_events": ("payload_json",),
    "sim_ticks": ("payload",),
    "journal_entries": ("related_json",),
}
# Chaves JSON cujo valor string é um username; chaves cujo int é um actions.id.
_USER_KEYS = frozenset({"actor", "actor_key", "user", "username", "player",
                        "player_username", "turn_user", "owner", "by", "resolved_by"})
_ACTION_KEYS = frozenset({"action_id", "anchor_action_id", "source_action_id", "continue_id"})


class PackageError(Exception):
    """Pacote inválido (→ 400) com código estável."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def app_schema_number() -> int:
    numbers = [number for number, _ in db._migration_files()]
    return max(numbers) if numbers else 0


# ------------------------------------------------------------ JSON helpers
def _encode(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"$b64": base64.b64encode(bytes(value)).decode("ascii")}
    return value


def _decode(value: Any) -> Any:
    if isinstance(value, dict) and set(value) == {"$b64"} and isinstance(value["$b64"], str):
        try:
            return base64.b64decode(value["$b64"], validate=True)
        except ValueError as exc:
            raise PackageError("invalid_package", "blob base64 inválido") from exc
    return value


def _sub_hex(text: str, ids: dict[str, str]) -> str:
    if not ids or not text:
        return text
    return _HEX_ID.sub(lambda m: ids.get(m.group(0), m.group(0)), text)


def _walk(value: Any, *, ids: dict[str, str], users: dict[str, str],
          actions: dict[int, int], key: str = "") -> Any:
    """Remapeia ids hex (strings e chaves), usernames (chaves conhecidas e o
    dicionário `actors`) e ids de action (ints sob chaves conhecidas)."""
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            nk = _sub_hex(k, ids) if isinstance(k, str) else k
            if key == "actors" and isinstance(k, str):
                nk = users.get(k, nk)
            out[nk] = _walk(v, ids=ids, users=users, actions=actions, key=str(k))
        return out
    if isinstance(value, list):
        return [_walk(v, ids=ids, users=users, actions=actions,
                      key=key if key == "actors" else "") for v in value]
    if isinstance(value, str):
        if (key in _USER_KEYS or key == "actors") and value in users:
            return users[value]
        return _sub_hex(value, ids)
    if isinstance(value, int) and not isinstance(value, bool) and key in _ACTION_KEYS:
        return actions.get(value, value)
    return value


def _remap_json_text(text: Any, **maps) -> Any:
    if not isinstance(text, str) or not text.strip():
        return text
    try:
        parsed = json.loads(text)
    except ValueError:
        return _sub_hex(text, maps["ids"])
    return json.dumps(_walk(parsed, **maps), ensure_ascii=False)


def _drop_undo(text: Any) -> Any:
    """Tira `world_undo` (rowids desta instalação) do rules_json de uma ação."""
    if not isinstance(text, str) or "world_undo" not in text:
        return text
    try:
        parsed = json.loads(text)
    except ValueError:
        return ""
    if not isinstance(parsed, dict):
        return ""
    parsed.pop("world_undo", None)
    return json.dumps(parsed, ensure_ascii=False)


# --------------------------------------------------------------- export
def _rows(conn, table: str, order: str, adventure_id: str) -> list[dict]:
    sql = f"SELECT * FROM {table} WHERE adventure_id=? ORDER BY {order}"
    return [dict(row) for row in conn.execute(sql, (adventure_id,)).fetchall()]


def _sheet(card: dict) -> dict:
    try:
        sheet = json.loads(card.get("sheet") or "{}")
    except ValueError:
        return {}
    return sheet if isinstance(sheet, dict) else {}


def _private_identity(card: dict) -> bool:
    view = {**card, "sheet": card.get("sheet") or ""}
    try:
        return likeness.is_real_person(view) or likeness.uses_personal_references(view)
    except Exception:  # noqa: BLE001 - ficha corrompida: tratar como privada
        return True


def _reference_paths(sheet: dict) -> list[str]:
    paths: list[str] = []
    ref = sheet.get("reference") if isinstance(sheet.get("reference"), dict) else {}
    if isinstance(ref.get("image_path"), str):
        paths.append(ref["image_path"])
    for item in ref.get("images") or []:
        if isinstance(item, dict) and isinstance(item.get("image_path"), str):
            paths.append(item["image_path"])
        elif isinstance(item, str):
            paths.append(item)
    like = sheet.get("likeness") if isinstance(sheet.get("likeness"), dict) else {}
    if isinstance(like.get("reference_image_path"), str):
        paths.append(like["reference_image_path"])
    return [p for p in dict.fromkeys(paths) if p.strip()]


def _replace_paths(sheet: dict, mapping: dict[str, str]) -> dict:
    """Troca caminhos de referência (string exata). Valor "" apaga."""
    def fix(value):
        return mapping.get(value, value) if isinstance(value, str) else value
    ref = sheet.get("reference")
    if isinstance(ref, dict):
        if "image_path" in ref:
            ref["image_path"] = fix(ref["image_path"])
        images = []
        for item in ref.get("images") or []:
            if isinstance(item, dict) and "image_path" in item:
                item = {**item, "image_path": fix(item["image_path"])}
                if item["image_path"]:
                    images.append(item)
            elif isinstance(item, str):
                if fix(item):
                    images.append(fix(item))
            else:
                images.append(item)
        if "images" in ref:
            ref["images"] = images
    like = sheet.get("likeness")
    if isinstance(like, dict) and "reference_image_path" in like:
        like["reference_image_path"] = fix(like["reference_image_path"])
    return sheet


def _reference_file(card_id: str, value: str) -> Path | None:
    """Foto validada desta carta: nome `<card_id>-<sha12>.<ext>` na pasta de
    referências e conteúdo com esse sha (como no catálogo). Caminho de outra
    carta, outro jogador ou arquivo trocado depois do upload não serve."""
    try:
        path = likeness.absolute_reference(value)
    except (ValueError, RuntimeError, OSError):
        return None
    if path is None or path.parent != likeness.references_dir().resolve():
        return None
    match = re.fullmatch(re.escape(card_id) + r"-([0-9a-f]{12})\.(png|jpg|jpeg|webp)", path.name)
    if not match:
        return None
    try:
        sha, _size = _file_sha(path)
    except OSError:
        return None
    return path if sha[:12] == match.group(1) else None


def _file_sha(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def build_bundle(adventure_id: str, *, media: bool = True, voices: bool = True,
                 recipient: str, pseudonymize: bool = True) -> dict:
    """Lê a aventura num retrato consistente. Assets ficam como caminhos no disco
    (`bundle["files"][path_no_pacote] = Path`).

    Na duplicação local o próprio dono conserva as referências privadas.
    Em qualquer formato, somente o dono do clone recebe a voz."""
    with db.session() as conn:
        conn.execute("BEGIN")  # leitura consistente com um turno em andamento
        row = conn.execute("SELECT * FROM adventures WHERE id=?", (adventure_id,)).fetchone()
        if row is None:
            raise GameError.not_found("Aventura não encontrada.")
        adventure = dict(row)
        if adventure.get("source") == "character_studio":
            raise GameError.bad_request("not_portable", "O estúdio de personagens não é uma aventura.")
        tables = {table: _rows(conn, table, order, adventure_id) for table, order in TABLES}
        shares = [r["username"] for r in conn.execute(
            "SELECT username FROM adventure_shares WHERE adventure_id=? ORDER BY created_at, username",
            (adventure_id,))]
        mods = [dict(r) for r in conn.execute(
            "SELECT mv.id, mv.mod_id, mv.version, mv.content_hash, m.title FROM adventure_mods am"
            " JOIN mod_versions mv ON mv.id=am.mod_version_id JOIN mods m ON m.id=mv.mod_id"
            " WHERE am.adventure_id=?", (adventure_id,))]
        clones = {}
        for card in tables["story_cards"]:
            voice = str(card.get("voice") or "")
            if voice.startswith("cv_") and voice not in clones:
                found = conn.execute("SELECT * FROM cloned_voices WHERE id=?", (voice,)).fetchone()
                clones[voice] = dict(found) if found else None
        extra_rows = package_extras.read(conn, adventure_id)
        conn.rollback()

    owner = adventure.get("owner") or ""
    keep_private = not pseudonymize and bool(owner) and recipient == owner
    omitted: list[dict] = []
    warnings: list[str] = []

    # Usernames → apelidos. O dono vira _dono sempre; os outros só no pacote.
    seen: list[str] = []

    def note(name):
        if isinstance(name, str) and name and name != owner and name != "_solo" and name not in seen:
            seen.append(name)
    for name in shares:
        note(name)
    note(adventure.get("turn_user"))
    for a in tables["actions"]:
        note(a.get("actor"))
    for c in tables["story_cards"]:
        note(c.get("player_username"))
    for e in tables["world_events"]:
        note(e.get("actor"))
        if e.get("entity_id") in shares:
            note(e.get("entity_id"))
    try:
        actors = (json.loads(adventure.get("sim_state") or "{}") or {}).get("actors") or {}
        for name in actors:
            note(name)
    except (ValueError, AttributeError):
        pass
    users = {owner: OWNER_ALIAS} if owner else {}
    if pseudonymize:
        users.update({name: _PLAYER_ALIAS.format(i) for i, name in enumerate(seen, 2)})
    maps = {"ids": {}, "users": users, "actions": {}}

    def map_user(value):
        return users.get(value, value) if isinstance(value, str) else value

    adventure["owner"] = ""
    adventure["turn_user"] = map_user(adventure.get("turn_user") or "")
    for col in JSON_COLUMNS["adventures"]:
        adventure[col] = _remap_json_text(adventure.get(col), **maps)
    for table, cols in JSON_COLUMNS.items():
        if table == "adventures":
            continue
        for r in tables[table]:
            for col in cols:
                r[col] = _remap_json_text(r.get(col), **maps)
    for a in tables["actions"]:
        a["actor"] = map_user(a.get("actor") or "")
        a["rules_json"] = _drop_undo(a.get("rules_json"))
    for e in tables["world_events"]:
        e["actor"] = map_user(e.get("actor") or "")
        e["entity_id"] = map_user(e.get("entity_id") or "")

    files: dict[str, Path] = {}
    assets: list[dict] = []
    image_assets: dict[str, str] = {}
    reference_assets: dict[str, dict[str, str]] = {}

    def add_asset(path: Path, folder: str, kind: str) -> str | None:
        ext = path.suffix.lower()
        if ext not in _MEDIA_TYPES:
            return None
        sha, size = _file_sha(path)
        if size > LIMITS["max_asset_bytes"]:
            omitted.append({"kind": kind, "reason": "too_large", "bytes": size})
            return None
        name = f"assets/{folder}/{sha}{'.jpg' if ext == '.jpeg' else ext}"
        if name not in files:
            files[name] = path
            assets.append({"path": name, "sha256": sha, "bytes": size,
                           "media_type": _MEDIA_TYPES[ext], "kind": kind})
        return name

    for card in tables["story_cards"]:
        card["player_username"] = map_user(card.get("player_username") or "")
        sheet = _sheet(card)
        paths = _reference_paths(sheet)
        blocked = _private_identity(card) and not keep_private
        if paths:
            # A ficha passa a citar o asset do pacote, nunca o caminho do disco.
            mapping: dict[str, str] = {}
            for value in paths:
                path = None if blocked or not media else _reference_file(card["id"], value)
                asset = add_asset(path, "references", "reference") if path else None
                if asset:
                    reference_assets.setdefault(card["id"], {})[asset] = asset
                    mapping[value] = asset
                else:
                    mapping[value] = ""
                    omitted.append({"kind": "reference", "card": card.get("title") or "",
                                    "reason": "private_identity" if blocked else
                                    ("media_off" if not media else "missing_or_foreign")})
            card["sheet"] = json.dumps(_replace_paths(sheet, mapping), ensure_ascii=False)

    voice_rows: list[dict] = []
    for card in tables["story_cards"]:
        voice = str(card.get("voice") or "")
        if not voice.startswith("cv_"):
            continue
        clone = clones.get(voice)
        clone_owner = (clone or {}).get("owner") or ""
        reason = ("voices_off" if not voices else "missing" if clone is None
                  else "private_identity" if _private_identity(card) and not keep_private
                  else "foreign_owner" if clone_owner != owner
                  or clone_owner != recipient else "")
        if reason:
            card["voice"] = ""
            omitted.append({"kind": "voice", "card": card.get("title") or "", "reason": reason})
            continue
        if not any(v["id"] == voice for v in voice_rows):
            voice_rows.append({"id": voice, "name": clone["name"], "ref_text": clone["ref_text"],
                               "rvq": _encode(clone["rvq"]),
                               "sample_seconds": clone["sample_seconds"],
                               "created_at": clone["created_at"]})

    for image in tables["images"]:
        stored = image.get("file_path") or ""
        image["file_path"] = ""  # o restore grava o caminho novo
        if not media:
            omitted.append({"kind": "image", "reason": "media_off"})
            continue
        try:
            path = likeness.stored_image_path(stored)
        except (FileNotFoundError, OSError):
            path = None
        if path is None or not path.is_file():
            omitted.append({"kind": "image", "id": image["id"], "reason": "missing_file"})
            continue
        asset = add_asset(path, "images", "image")
        if asset:
            image_assets[image["id"]] = asset
        else:
            omitted.append({"kind": "image", "id": image["id"], "reason": "unsupported_type"})

    extras_state, extras_manifest = package_extras.pack(
        extra_rows, users=users, pseudonymize=pseudonymize, recipient=recipient, media=media,
        voices={v["id"] for v in voice_rows}, files=files, omitted=omitted)
    state = {
        "adventure": {k: _encode(v) for k, v in adventure.items()},
        "tables": {t: [{k: _encode(v) for k, v in r.items()} for r in rows]
                   for t, rows in tables.items()},
        "voices": voice_rows,
        "image_assets": image_assets,
        "reference_assets": reference_assets,
        "extras": extras_state,
    }
    manifest = {
        "format": FORMAT,
        "format_version": FORMAT_VERSION,
        "app_schema": app_schema_number(),
        "exported_at": db.utcnow(),
        "source": {"adventure_id": adventure_id, "title": adventure.get("title") or "",
                   "scenario_id": adventure.get("scenario_id") or "",
                   "publication_id": adventure.get("publication_id") or "",
                   "publication_version": adventure.get("publication_version")},
        "counts": {t: len(rows) for t, rows in tables.items()} | {"voices": len(voice_rows)},
        "assets": assets,
        "extras": extras_manifest,
        "omitted": omitted,
        "requires": {"mods": mods},
        "privacy": {
            "usernames": "pseudonymized" if pseudonymize else "owner_only",
            "excluded": ["accounts", "passwords", "settings", "api_keys", "shares",
                         "jobs", "pending_intents", "undo_history"],
        },
        "limits": dict(LIMITS),
    }
    return {"manifest": manifest, "state": state, "files": files, "warnings": warnings}


def write_package(bundle: dict, dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(bundle["manifest"], ensure_ascii=False, indent=2))
        zf.writestr("state.json", json.dumps(bundle["state"], ensure_ascii=False))
        for name, path in bundle["files"].items():
            # Mídia já é comprimida: guardar sem deflate.
            zf.write(path, name, compress_type=zipfile.ZIP_STORED)


def export_package(adventure_id: str, *, user: str, media: bool = True, voices: bool = True) -> tuple[Path, str, dict]:
    """Grava o pacote num arquivo temporário. O chamador apaga o arquivo."""
    bundle = build_bundle(adventure_id, media=media, voices=voices, recipient=user, pseudonymize=True)
    fd, name = tempfile.mkstemp(prefix="aidl_pkg_", suffix=".zip")
    os.close(fd)
    path = Path(name)
    try:
        write_package(bundle, path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path, bundle["manifest"]["source"]["title"], bundle["manifest"]


# --------------------------------------------------------------- import
_MIGRATIONS: dict[int, Callable[[dict, dict], tuple[dict, dict]]] = {
    # versão N → N+1. Vazio enquanto só existe a versão 1.
}


def _migrate(manifest: dict, state: dict) -> tuple[dict, dict, list[str]]:
    version = manifest.get("format_version")
    if not isinstance(version, int) or version < 1:
        raise PackageError("invalid_package", "format_version ausente ou inválida")
    if version > FORMAT_VERSION:
        raise PackageError("package_too_new",
                           f"Pacote na versão {version}; esta instalação lê até a {FORMAT_VERSION}. "
                           "Atualize o jogo para restaurar.")
    notes = []
    while version < FORMAT_VERSION:
        manifest, state = _MIGRATIONS[version](manifest, state)
        version += 1
        notes.append(f"pacote migrado para a versão {version}")
    if int(manifest.get("app_schema") or 0) > app_schema_number():
        notes.append("pacote de uma instalação mais nova: colunas desconhecidas foram ignoradas")
    return manifest, state, notes


class _ZipSource:
    """Lê manifest/state/assets de um zip, conferindo limites antes de extrair."""

    def __init__(self, path: Path):
        try:
            self.zf = zipfile.ZipFile(path)
        except zipfile.BadZipFile as exc:
            raise PackageError("invalid_package", "arquivo não é um zip válido") from exc
        infos = self.zf.infolist()
        if len(infos) > LIMITS["max_members"]:
            raise PackageError("package_limit", f"mais de {LIMITS['max_members']} arquivos no pacote")
        total = 0
        self.infos = {}
        for info in infos:
            name = info.filename
            p = Path(name)
            if p.is_absolute() or ".." in p.parts or "\\" in name:
                raise PackageError("invalid_package", f"caminho inseguro no pacote: {name!r}")
            total += info.file_size
            self.infos[name] = info
        if total > LIMITS["max_total_bytes"]:
            raise PackageError("package_limit", "conteúdo descomprimido acima do limite")

    def read_json(self, name: str, limit: int) -> Any:
        info = self.infos.get(name)
        if info is None:
            raise PackageError("invalid_package", f"{name} ausente no pacote")
        if info.file_size > limit:
            raise PackageError("package_limit", f"{name} acima do limite de {limit} bytes")
        with self.zf.open(info) as fh:
            raw = fh.read(limit + 1)
        if len(raw) > limit:
            raise PackageError("package_limit", f"{name} acima do limite")
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise PackageError("invalid_package", f"{name} não é JSON válido") from exc

    def open_asset(self, name: str):
        info = self.infos.get(name)
        if info is None:
            raise PackageError("invalid_package", f"asset ausente: {name}")
        return self.zf.open(info)

    def asset_size(self, name: str) -> int:
        info = self.infos.get(name)
        return info.file_size if info else -1

    def close(self):
        self.zf.close()


class _DiskSource:
    """Duplicação: os assets vêm do disco, sem zip intermediário."""

    def __init__(self, files: dict[str, Path]):
        self.files = files

    def open_asset(self, name: str):
        path = self.files.get(name)
        if path is None:
            raise PackageError("invalid_package", f"asset ausente: {name}")
        return path.open("rb")

    def asset_size(self, name: str) -> int:
        path = self.files.get(name)
        return path.stat().st_size if path else -1

    def close(self):
        pass


def _columns(conn, table: str) -> list[str]:
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]


def _insert(conn, table: str, row: dict, columns: list[str], unknown: set[str]) -> int:
    keep = {k: v for k, v in row.items() if k in columns}
    for k in row:
        if k not in columns:
            unknown.add(f"{table}.{k}")
    cols = ", ".join(keep)
    marks = ", ".join("?" for _ in keep)
    cur = conn.execute(f"INSERT INTO {table}({cols}) VALUES({marks})", tuple(keep.values()))
    return cur.lastrowid


def _new_voice_id(conn) -> str:
    for _ in range(20):
        candidate = "cv_" + uuid.uuid4().hex[:8]
        if conn.execute("SELECT 1 FROM cloned_voices WHERE id=?", (candidate,)).fetchone() is None:
            return candidate
    raise GameError(500, "error", "Não foi possível reservar um id de voz.")


def _voice_name(conn, owner: str, name: str) -> str:
    base = (name or "Voz").strip()[:60] or "Voz"
    candidate, n = base, 2
    while conn.execute("SELECT 1 FROM cloned_voices WHERE owner=? AND name=? COLLATE NOCASE",
                       (owner, candidate)).fetchone():
        candidate = f"{base} ({n})"
        n += 1
    return candidate


def _copy_verified(stream, dest: Path, sha: str, size_limit: int) -> int:
    digest = hashlib.sha256()
    size = 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    try:
        with partial.open("wb") as out:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(chunk)
                if size > size_limit:
                    raise PackageError("package_limit", "asset acima do limite")
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != sha:
            raise PackageError("invalid_package", "asset corrompido (sha256 não confere)")
        partial.replace(dest)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    return size


def _relative(path: Path) -> str:
    try:
        return path.relative_to(db.REPO_ROOT).as_posix()
    except ValueError:
        return str(path)


def restore(manifest: dict, state: dict, source, *, user: str,
            title: str | None = None, keep_users: bool = False) -> dict:
    """Cria uma aventura nova a partir do pacote. Tudo ou nada."""
    try:
        return _restore(manifest, state, source, user=user, title=title, keep_users=keep_users)
    except (sqlite3.IntegrityError, sqlite3.InterfaceError, sqlite3.ProgrammingError) as exc:
        # Linhas repetidas ou vínculos impossíveis no arquivo: 400, não 500.
        raise PackageError("invalid_package", f"pacote inconsistente: {exc}") from exc


def _foreign_ids(conn, tokens: set[str], user: str) -> set[str]:
    """Ids hex do pacote que, nesta instalação, são carta, imagem ou aventura de
    fora do pacote. Cartas do estúdio do próprio usuário (catálogo) não contam."""
    found: set[str] = set()
    items = sorted(tokens)
    for i in range(0, len(items), 500):
        chunk = items[i:i + 500]
        marks = ",".join("?" for _ in chunk)
        found.update(r[0] for r in conn.execute(f"SELECT id FROM images WHERE id IN ({marks})", chunk))
        found.update(r[0] for r in conn.execute(f"SELECT id FROM adventures WHERE id IN ({marks})", chunk))
        found.update(r[0] for r in conn.execute(
            f"SELECT c.id FROM story_cards c JOIN adventures a ON a.id=c.adventure_id"
            f" WHERE c.id IN ({marks}) AND NOT (a.source='character_studio' AND a.owner=?)",
            (*chunk, user)))
    return found


def _hex_tokens(value: Any, out: set[str]) -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _hex_tokens(k, out)
            _hex_tokens(v, out)
    elif isinstance(value, list):
        for v in value:
            _hex_tokens(v, out)
    elif isinstance(value, str) and len(value) >= 32:
        out.update(_HEX_ID.findall(value))  # cobre JSON guardado como texto


def _restore(manifest: dict, state: dict, source, *, user: str,
             title: str | None, keep_users: bool) -> dict:
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise PackageError("invalid_package", "manifest.json não é de um pacote nativo")
    manifest, state, notes = _migrate(manifest, state)
    if not isinstance(state, dict) or not isinstance(state.get("adventure"), dict):
        raise PackageError("invalid_package", "state.json sem aventura")
    if state["adventure"].get("source") == "character_studio":
        raise PackageError("not_portable", "o estúdio de personagens não é uma aventura")
    tables_in = state.get("tables") if isinstance(state.get("tables"), dict) else {}
    known = {t for t, _ in TABLES}
    warnings = list(notes)
    for extra in sorted(set(tables_in) - known):
        warnings.append(f"tabela desconhecida ignorada: {extra}")

    # Assets declarados: caminho, tamanho e espaço livre antes de escrever.
    assets = {}
    for entry in manifest.get("assets") or []:
        if not isinstance(entry, dict):
            raise PackageError("invalid_package", "asset inválido no manifest")
        name = str(entry.get("path") or "")
        match = _ASSET_PATH.match(name)
        if not match or match.group(2) != entry.get("sha256"):
            raise PackageError("invalid_package", f"asset com caminho inválido: {name!r}")
        if match.group(1) == "references" and match.group(3) == "mp4":
            raise PackageError("invalid_package", f"foto de referência inválida: {name!r}")
        size = source.asset_size(name)
        if size < 0:
            raise PackageError("invalid_package", f"asset ausente: {name}")
        if size > LIMITS["max_asset_bytes"]:
            raise PackageError("package_limit", f"asset acima do limite: {name}")
        assets[name] = entry
    need = sum(source.asset_size(n) for n in assets) + LIMITS["free_disk_margin_bytes"]
    with db.session() as conn:
        storage_dir = settings_store.effective_image_settings(conn)["storage_dir"]
    image_root = db.REPO_ROOT / storage_dir
    probe = image_root if image_root.exists() else db.REPO_ROOT
    if shutil.disk_usage(probe).free < need:
        raise PackageError("insufficient_disk", f"espaço livre insuficiente: precisa de {need} bytes")

    def decoded(row):
        return {k: _decode(v) for k, v in row.items()} if isinstance(row, dict) else None

    adventure = decoded(state["adventure"])
    rows = {t: [d for d in (decoded(r) for r in (tables_in.get(t) or [])) if d is not None]
            for t, _ in TABLES}

    # Ids novos para tudo que tem id hex de linha. Id fora do formato ou
    # repetido no arquivo recusa o pacote (não há como saber a quem liga).
    old_adv = str(adventure.get("id") or "")
    ids: dict[str, str] = {}
    if _HEX_ID.fullmatch(old_adv):
        ids[old_adv] = db.new_id()
    new_adv = ids.get(old_adv) or db.new_id()
    for table in ("story_cards", "images", "npc_memories", "location_links",
                  "journal_entries", "location_images"):
        for r in rows[table]:
            rid = r.get("id")
            if not isinstance(rid, str) or not _HEX_ID.fullmatch(rid):
                raise PackageError("invalid_package", f"{table} com id inválido")
            if rid in ids:
                raise PackageError("invalid_package", f"{table} com id repetido no pacote")
            ids[rid] = db.new_id()
    package_extras.claim_ids(state, ids)
    card_ids = {ids[r["id"]] for r in rows["story_cards"]}
    image_ids = {ids[r["id"]] for r in rows["images"]}
    # Id hex citado no arquivo que não veio nele e existe aqui (carta, imagem ou
    # aventura de outra campanha) é desfeito em todo texto e JSON.
    tokens: set[str] = set()
    _hex_tokens(state, tokens)
    tokens -= set(ids)
    if tokens:
        with db.session() as conn:
            for token in _foreign_ids(conn, tokens, user):
                ids[token] = ""
    users = {OWNER_ALIAS: user}
    maps = {"ids": ids, "users": users, "actions": {}}

    def local(value, allowed):
        return value if isinstance(value, str) and value in allowed else ""

    def in_graph(value, allowed):
        """Id hex (já remapeado) só fica se for linha do pacote; texto livre fica."""
        if isinstance(value, str) and _HEX_ID.fullmatch(value):
            return value if value in allowed else ""
        return value

    written: list[Path] = []
    unknown: set[str] = set()
    counts: dict[str, int] = {}
    try:
        with db.session() as conn:
            cols = {t: _columns(conn, t) for t in ["adventures", *[t for t, _ in TABLES], "cloned_voices"]}

            # Vozes: reaproveita o mesmo clone do mesmo dono; senão cria um novo.
            voice_map: dict[str, str] = {}
            for v in state.get("voices") or []:
                v = decoded(v) or {}
                rvq = v.get("rvq")
                if not isinstance(rvq, bytes) or not rvq or not str(v.get("id") or "").startswith("cv_"):
                    warnings.append("voz clonada inválida ignorada")
                    continue
                same = conn.execute("SELECT id, rvq FROM cloned_voices WHERE id=? AND owner=?",
                                    (v["id"], user)).fetchone()
                if same is not None and bytes(same["rvq"]) == rvq:
                    voice_map[v["id"]] = v["id"]
                    continue
                new_voice = _new_voice_id(conn)
                db.insert_cloned_voice(conn, voice_id=new_voice,
                                       name=_voice_name(conn, user, str(v.get("name") or "")),
                                       ref_text=str(v.get("ref_text") or ""), rvq=rvq,
                                       sample_seconds=float(v.get("sample_seconds") or 0), owner=user)
                voice_map[v["id"]] = new_voice
            counts["voices"] = len(voice_map)
            # Versões de mod que vieram no pacote: `ids` passa a apontar para as daqui.
            counts["mod_versions"] = package_extras.restore_mods(conn, state, user=user, ids=ids, warnings=warnings)

            # Aventura.
            adv = dict(adventure)
            adv["id"] = new_adv
            adv["owner"] = user
            if title:
                adv["title"] = title
            adv["title"] = str(adv.get("title") or "Aventura restaurada")[:200]
            turn_user = adv.get("turn_user") or ""
            adv["turn_user"] = users.get(turn_user, turn_user if keep_users else user)
            # Fonte: cenário só se quem restaura pode vê-lo; publicação (pública)
            # só se existe e a versão também.
            scenario_id = adv.get("scenario_id")
            if scenario_id:
                found = conn.execute("SELECT owner FROM scenarios WHERE id=?", (str(scenario_id),)).fetchone()
                if found is None or not access.can_see(user, found["owner"]):
                    adv["scenario_id"] = None
            pub = adv.get("publication_id")
            if pub:
                version = adv.get("publication_version")
                found = conn.execute(
                    "SELECT 1 FROM publication_versions WHERE publication_id=? AND version=?",
                    (str(pub), version if isinstance(version, int) else -1)).fetchone()
                if found is None:
                    adv["publication_id"] = None
                    adv["publication_version"] = None
            for col in JSON_COLUMNS["adventures"]:
                adv[col] = _remap_json_text(adv.get(col), **maps)
            for col, value in list(adv.items()):
                if col not in JSON_COLUMNS["adventures"] and col != "id" and isinstance(value, str):
                    adv[col] = _sub_hex(value, ids)
            adv["updated_at"] = db.utcnow()
            adv["created_at"] = adv.get("created_at") or adv["updated_at"]
            _insert(conn, "adventures", adv, cols["adventures"], unknown)

            def mod_ok(value):
                # Só versão de mod que quem restaura pode ler (público, dele ou admin):
                # mod privado de terceiro não roda nem deixa rastro aqui.
                if not value or not isinstance(value, str):
                    return False
                value = ids.get(value, value)
                found = conn.execute(
                    "SELECT m.owner, m.visibility FROM mod_versions v JOIN mods m ON m.id=v.mod_id"
                    " WHERE v.id=?", (value,)).fetchone()
                return found is not None and (is_admin(user) or (found["owner"] or "") == user
                                              or (found["visibility"] or "") == "public")

            def user_of(value):
                # Apelido (_jogadorN) fica; nome real vindo de fora não vira conta local.
                value = value or ""
                if value in users:
                    return users[value]
                return value if keep_users or value.startswith("_") else ""

            # Cartas: referências, vozes, jogador, mod de origem.
            ref_assets = state.get("reference_assets") if isinstance(state.get("reference_assets"), dict) else {}
            for card in rows["story_cards"]:
                old_card = card["id"]
                sheet_text = card.get("sheet") or ""
                refs = ref_assets.get(old_card) if isinstance(ref_assets.get(old_card), dict) else {}
                try:
                    sheet = json.loads(sheet_text) if sheet_text else {}
                except ValueError:
                    sheet = None
                if isinstance(sheet, dict):
                    # Caminho de foto que não é asset listado desta carta é apagado:
                    # a ficha não pode apontar para arquivo de outro jogador.
                    mapping = {p: "" for p in _reference_paths(sheet)}
                    for old_path, asset in refs.items():
                        entry = assets.get(asset) if isinstance(asset, str) else None
                        if entry is not None and not asset.startswith("assets/references/"):
                            entry = None
                        if entry is None:
                            mapping[old_path] = ""
                            warnings.append("foto de referência ausente no pacote")
                            continue
                        ext = Path(asset).suffix
                        dest = likeness.references_dir() / f"{ids[old_card]}-{entry['sha256'][:12]}{ext}"
                        if not dest.exists():
                            with source.open_asset(asset) as stream:
                                _copy_verified(stream, dest, entry["sha256"], LIMITS["max_asset_bytes"])
                            written.append(dest)
                        override = os.environ.get("AIDUNGEON_REFERENCES_DIR")
                        mapping[old_path] = str(dest) if override else f"data/references/{dest.name}"
                    sheet_text = json.dumps(_replace_paths(sheet, mapping), ensure_ascii=False)
                card["sheet"] = _remap_json_text(sheet_text, **maps)
                card["id"] = ids[old_card]
                card["adventure_id"] = new_adv
                for col in ("portrait_image_id", "portrait_anchor_id"):
                    if card.get(col):
                        card[col] = local(ids.get(card[col]), image_ids)
                voice = str(card.get("voice") or "")
                if voice.startswith("cv_"):
                    card["voice"] = voice_map.get(voice, "")
                card["player_username"] = user_of(card.get("player_username"))
                if not mod_ok(card.get("origin_mod_version_id")):
                    card["origin_mod_version_id"] = None
                for col, value in list(card.items()):
                    if col not in ("sheet", "id") and isinstance(value, str):
                        card[col] = _sub_hex(value, ids)
                _insert(conn, "story_cards", card, cols["story_cards"], unknown)
            counts["story_cards"] = len(rows["story_cards"])

            # Ações: ids novos em ordem de seq; rules_json depois do mapa pronto.
            action_map: dict[int, int] = {}
            inserted_actions: list[tuple[int, Any]] = []
            for action in sorted(rows["actions"], key=lambda r: int(r.get("seq") or 0)):
                old = action.pop("id", None)
                action["adventure_id"] = new_adv
                action["actor"] = user_of(action.get("actor"))
                rules = action.get("rules_json")
                action["rules_json"] = ""
                new_id = _insert(conn, "actions", action, cols["actions"], unknown)
                if isinstance(old, int):
                    action_map[old] = new_id
                inserted_actions.append((new_id, rules))
            maps["actions"] = action_map
            for new_id, rules in inserted_actions:
                if not rules:
                    continue
                try:
                    parsed = json.loads(rules)
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict):
                    parsed.pop("world_undo", None)  # rowids da instalação de origem
                    text = json.dumps(_walk(parsed, **maps), ensure_ascii=False)
                else:
                    text = _sub_hex(str(rules), ids)
                conn.execute("UPDATE actions SET rules_json=? WHERE id=?", (text, new_id))
            counts["actions"] = len(inserted_actions)

            # Imagens: arquivo novo por linha (ramos nunca dividem arquivo).
            image_assets = state.get("image_assets") if isinstance(state.get("image_assets"), dict) else {}
            restored_files = 0
            for image in rows["images"]:
                old_image = image["id"]
                image["id"] = ids[old_image]
                image["adventure_id"] = new_adv
                for col in ("ref_id", "source_image_id", "reused_from", "cache_key"):
                    if isinstance(image.get(col), str):
                        image[col] = _sub_hex(image[col], ids)
                for col in ("source_image_id", "reused_from"):
                    image[col] = in_graph(image.get(col), image_ids)
                asset = image_assets.get(old_image)
                entry = assets.get(asset) if isinstance(asset, str) and asset.startswith("assets/images/") else None
                if entry is not None:
                    ext = Path(asset).suffix
                    dest = image_root / new_adv / f"{image['id']}{ext}"
                    with source.open_asset(asset) as stream:
                        _copy_verified(stream, dest, entry["sha256"], LIMITS["max_asset_bytes"])
                    written.append(dest)
                    image["file_path"] = _relative(dest)
                    restored_files += 1
                else:
                    image["file_path"] = ""
                _insert(conn, "images", image, cols["images"], unknown)
            counts["images"] = len(rows["images"])
            counts["image_files"] = restored_files

            for memory in rows["memories"]:
                memory.pop("id", None)
                memory["adventure_id"] = new_adv
                _insert(conn, "memories", memory, cols["memories"], unknown)
            counts["memories"] = len(rows["memories"])

            generic = ("npc_memories", "location_links", "map_state", "map_positions", "journal_entries",
                       "location_images", "item_meta", "world_events", "world_event_counters",
                       "sim_runtime", "sim_ticks")
            # Vínculo obrigatório fora do pacote → linha descartada; opcional → vazio.
            required = {"npc_memories": {"card_id": card_ids},
                        "location_links": {"from_card_id": card_ids, "to_card_id": card_ids},
                        "map_positions": {"card_id": card_ids},
                        "location_images": {"card_id": card_ids, "image_id": image_ids}}
            optional = {"map_state": {"current_card_id": card_ids},
                        "item_meta": {"image_id": image_ids}}
            dropped = 0
            for table in generic:
                n = 0
                for r in rows[table]:
                    r["adventure_id"] = new_adv
                    for col, value in list(r.items()):
                        if col in JSON_COLUMNS.get(table, ()):
                            r[col] = _remap_json_text(value, **maps)
                        elif isinstance(value, str) and col != "adventure_id":
                            r[col] = _sub_hex(value, ids)
                    if any(local(r.get(col), allowed) == "" for col, allowed in required.get(table, {}).items()):
                        dropped += 1
                        continue
                    for col, allowed in optional.get(table, {}).items():
                        if col in r:
                            r[col] = in_graph(r[col], allowed) or (None if col == "current_card_id" else "")
                    if table == "journal_entries":
                        old = r.get("action_id")
                        r["action_id"] = action_map.get(old) if isinstance(old, int) else None
                    if table == "world_events":
                        r["actor"] = user_of(r.get("actor"))
                        if r.get("entity_id") in users or str(r.get("entity_id") or "").startswith("_"):
                            r["entity_id"] = user_of(r.get("entity_id"))
                    if table == "location_links" and not mod_ok(r.get("origin_mod_version_id")):
                        r["origin_mod_version_id"] = None
                    if table == "sim_runtime":
                        r.update(running=0, active_tick_id="", lease_owner="", lease_until=0)
                    _insert(conn, table, r, cols[table], unknown)
                    n += 1
                counts[table] = n
            if dropped:
                warnings.append(f"{dropped} linha(s) apontavam para fora do pacote e foram ignoradas")

            n = 0
            seen_mods: set[str] = set()
            for r in rows["adventure_mods"]:
                package_extras.remap_applied(conn, r, ids)
                version_id = r.get("mod_version_id")
                if mod_ok(version_id) and version_id not in seen_mods:
                    seen_mods.add(version_id)
                    r["adventure_id"] = new_adv
                    _insert(conn, "adventure_mods", r, cols["adventure_mods"], unknown)
                    n += 1
            missing_mods = len(rows["adventure_mods"]) - n
            if missing_mods:
                warnings.append(f"{missing_mods} mod(s) não existem ou não estão liberados para você"
                                " nesta instalação: as cartas ficaram, os scripts desses mods não rodam")
            counts["adventure_mods"] = n

            n = 0
            linked: set[str] = set()
            for r in rows["character_catalog_instances"]:
                # Só personagem do catálogo (estúdio) de quem restaura, ligado a uma
                # carta deste pacote; uma ligação por personagem e por carta.
                catalog_id = r.get("catalog_id")
                catalog = conn.execute(
                    "SELECT 1 FROM character_catalog k JOIN story_cards c ON c.id=k.card_id"
                    " JOIN adventures a ON a.id=c.adventure_id"
                    " WHERE k.card_id=? AND a.source='character_studio' AND a.owner=?",
                    (catalog_id if isinstance(catalog_id, str) else "", user)).fetchone()
                card_id = local(ids.get(str(r.get("card_id") or "")), card_ids)
                if catalog is not None and card_id and catalog_id not in linked and card_id not in linked:
                    linked.update((catalog_id, card_id))
                    conn.execute("INSERT INTO character_catalog_instances(catalog_id, adventure_id, card_id)"
                                 " VALUES(?,?,?)", (catalog_id, new_adv, card_id))
                    n += 1
            counts["character_catalog_instances"] = n

            package_extras.restore_rows(
                conn, manifest, state, source, adventure_id=new_adv, user=user, maps=maps, user_of=user_of,
                mod_ok=mod_ok, card_ids=card_ids, image_ids=image_ids, voice_map=voice_map,
                image_root=image_root, written=written, counts=counts, warnings=warnings)
    except Exception:
        for path in written:
            path.unlink(missing_ok=True)
        folder = image_root / new_adv
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
        raise
    if unknown:
        warnings.append("colunas desconhecidas ignoradas: " + ", ".join(sorted(unknown)))
    return {
        "native": True,
        "id": new_adv,
        "title": adv["title"],
        "format_version": manifest.get("format_version"),
        "counts": counts,
        "omitted": manifest.get("omitted") or [],
        "warnings": warnings,
    }


def restore_package(path: Path, *, user: str) -> dict:
    source = _ZipSource(path)
    try:
        manifest = source.read_json("manifest.json", 4 * 1024 * 1024)
        state = source.read_json("state.json", LIMITS["max_state_bytes"])
        return restore(manifest, state, source, user=user)
    finally:
        source.close()


def duplicate(adventure_id: str, *, user: str, title: str | None = None) -> dict:
    """Ramo independente na mesma instalação: mesmos jogadores, ids e arquivos novos.
    Foto e voz de identidade privada só seguem se quem duplica é o dono."""
    bundle = build_bundle(adventure_id, media=True, voices=True, pseudonymize=False, recipient=user)
    # Ida e volta por JSON: a cópia não compartilha objeto mutável com a leitura.
    state = json.loads(json.dumps(bundle["state"], ensure_ascii=False))
    name = title or f"{bundle['manifest']['source']['title']} (cópia)"
    return restore(bundle["manifest"], state, _DiskSource(bundle["files"]),
                   user=user, title=name[:200], keep_users=True)


def copy_upload(stream, dest: Path) -> int:
    """Copia o upload contando bytes; acima do limite aborta."""
    size = 0
    with dest.open("wb") as out:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            if size > LIMITS["max_package_bytes"]:
                raise PackageError("package_limit",
                                   f"pacote acima de {LIMITS['max_package_bytes'] // (1024 * 1024)} MiB")
            out.write(chunk)
    return size


def sniff_native(path: Path) -> bool:
    """True para zip com manifest.json deste formato (o ZIP do AI Dungeon não tem)."""
    try:
        with zipfile.ZipFile(path) as zf:
            info = zf.getinfo("manifest.json")
            if info.file_size > 4 * 1024 * 1024:
                return False
            manifest = json.loads(zf.read(info).decode("utf-8"))
    except (zipfile.BadZipFile, KeyError, ValueError, UnicodeDecodeError):
        return False
    return isinstance(manifest, dict) and manifest.get("format") == FORMAT


__all__ = ["FORMAT", "FORMAT_VERSION", "LIMITS", "PackageError", "build_bundle",
           "copy_upload", "duplicate", "export_package", "restore", "restore_package",
           "sniff_native", "write_package"]
