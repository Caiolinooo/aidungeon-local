"""O que o pacote de campanha leva além das tabelas: mods, edições e trilha.

`portability` chama este módulo para que a campanha restaurada ainda consiga
desligar um mod (e ter de volta o que ele sobrescreveu) e desfazer uma edição:

    state["extras"] = {
      "mod_versions":      [{id, mod_id, version, title, description, package}],
      "mod_overrides":     [{mod_version_id, target_kind, target_id, before, after, created_at}],
      "edit_log":          [{actor, target_kind, target_id, label, before, after, created_at, undone_at}],
      "soundtrack_tracks": [{id, name, use, mime, duration, size, source, created_at}],
      "track_assets":      {id da faixa: "assets/audio/<sha256>.<ext>"},
    }
    manifest["extras"] = {"audio": [{path, sha256, bytes, media_type}], "counts": {...}}

Tudo aqui é opcional: pacote antigo não tem `extras`, e uma instalação antiga
que lê um pacote novo ignora a chave.

Versão de mod. Só entra o conteúdo que quem exporta pode ler (mod público,
dele, ou ele é admin). Ao restaurar, a versão que já existe igual aqui e que
quem restaura pode ler é reaproveitada; senão o conteúdo passa pelo mesmo
validador de quem publica um mod e vira um mod privado de quem restaura.

O arquivo não é confiável. O valor guardado para "devolver depois" é escrito no
banco quando o dono desliga o mod ou desfaz a edição, então ao restaurar: card
apagado ganha id novo e a aventura nova; do que sumia junto com ele só voltam
linhas de tabelas da aventura (`_SNAPSHOT_TABLES`); rowids da instalação de
origem são descartados; foto de referência e voz clonada não viajam dentro
desses valores; nomes de conta viram os mesmos apelidos do resto do pacote.
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from pathlib import Path
from typing import Any, Callable

from app import db, mods, scripting
from app.users import is_admin

AUDIO_PATH = re.compile(r"^assets/audio/([0-9a-f]{64})\.(mp3|ogg|oga|opus|wav|m4a|aac|flac|webm)$")
_HEX = re.compile(r"[0-9a-f]{32}")
# Linhas que somem junto com um card e podem voltar com ele numa aventura restaurada.
_SNAPSHOT_TABLES = ("npc_memories", "location_links", "map_positions", "location_images")
_OVERRIDE_KINDS = ("card", "card_removed", "world", "world_removed", "world_key", "world_text", "ai_task")
_EDIT_ROW_KINDS = ("card", "card_created", "card_deleted", "link_created", "link_deleted")
_EDIT_SIM_KINDS = ("quest", "trigger", "faction", "arc", "event", "world", "sim", "actor")
_MAX_VERSIONS = 40
_MAX_OVERRIDES = 5000
_MAX_EDITS = 400
_MAX_TRACKS = 200


def _loads(text: Any) -> Any:
    try:
        return json.loads(text) if isinstance(text, str) and text else None
    except ValueError:
        return None


def _is_id(value: Any) -> bool:
    return isinstance(value, str) and _HEX.fullmatch(value) is not None


def _rows(value: Any, limit: int) -> list[dict]:
    return [row for row in (value if isinstance(value, list) else [])[:limit] if isinstance(row, dict)]


def _extras(state: Any) -> dict:
    found = state.get("extras") if isinstance(state, dict) else None
    return found if isinstance(found, dict) else {}


# --- o que viaja dentro de um valor guardado -----------------------------------

def _strip_sheet(sheet: Any) -> Any:
    """A ficha sem caminho de foto de referência (texto JSON ou objeto, como veio)."""
    from app import portability
    as_text = isinstance(sheet, str)
    parsed = _loads(sheet) if as_text else sheet
    if not isinstance(parsed, dict):
        return sheet
    paths = portability._reference_paths(parsed)
    if not paths:
        return sheet
    clean = portability._replace_paths(json.loads(json.dumps(parsed)), {path: "" for path in paths})
    return json.dumps(clean, ensure_ascii=False) if as_text else clean


def _card_fields(row: dict, *, alias: Callable[[Any], str], voice: Callable[[str], str]) -> dict:
    """Campos de um card (linha inteira ou só os que uma edição mudou) sem mídia privada."""
    out = dict(row)
    if "sheet" in out:
        out["sheet"] = _strip_sheet(out["sheet"])
    if isinstance(out.get("voice"), str) and out["voice"].startswith("cv_"):
        out["voice"] = voice(out["voice"])
    if "player_username" in out:
        out["player_username"] = alias(out["player_username"])
    return out


def _snapshot(value: Any, **how) -> dict | None:
    """Card apagado e o que sumiu com ele (`mods._card_snapshot`), só com o que pode voltar."""
    card = value.get("card") if isinstance(value, dict) else None
    if not isinstance(card, dict) or not _is_id(card.get("id")):
        return None
    dependents = []
    for item in value.get("dependents") if isinstance(value.get("dependents"), list) else []:
        if isinstance(item, dict) and item.get("table") in _SNAPSHOT_TABLES and isinstance(item.get("row"), dict):
            dependents.append({"table": item["table"], "row": dict(item["row"])})
    # `nulled` guarda rowids da instalação de origem: não valem em outro banco.
    return {"card": _card_fields(card, **how), "dependents": dependents, "nulled": []}


def _sim_changes(value: Any, walk: Callable[[Any, str], Any], alias: Callable[[Any], str]) -> list[dict] | None:
    """Mudanças do estado do motor (`edit_log.record_sim`) com contas trocadas por apelidos."""
    if not isinstance(value, list):
        return None
    out = []
    for change in value:
        path = change.get("path") if isinstance(change, dict) else None
        if not isinstance(path, list) or not path:
            return None
        path = list(path)
        if path[0] == "actors" and len(path) > 1 and isinstance(path[1], str):
            path[1] = alias(path[1])
            if not path[1]:
                return None
        last = next((part for part in reversed(path) if isinstance(part, str)), "")
        out.append({**change, "path": walk(path, ""), "value": walk(change.get("value"), last)})
    return out


# --- exportar --------------------------------------------------------------------

def read(conn: sqlite3.Connection, adventure_id: str) -> dict:
    """Linhas do banco, lidas na mesma transação do resto do pacote."""
    applied = conn.execute(
        "SELECT mod_version_id, previous_version_id FROM adventure_mods WHERE adventure_id=?"
        " ORDER BY position ASC, applied_at ASC, rowid ASC", (adventure_id,)).fetchall()
    wanted = list(dict.fromkeys(
        [row["mod_version_id"] for row in applied]
        + [row["previous_version_id"] for row in applied if row["previous_version_id"]]))
    versions = []
    for version_id in wanted[:_MAX_VERSIONS]:
        row = conn.execute(
            "SELECT v.id, v.mod_id, v.version, v.package_json, m.owner, m.title, m.description,"
            " m.visibility FROM mod_versions v JOIN mods m ON m.id=v.mod_id WHERE v.id=?",
            (version_id,)).fetchone()
        if row is not None:
            versions.append(dict(row))
    return {
        "versions": versions,
        "overrides": [dict(row) for row in conn.execute(
            "SELECT * FROM adventure_mod_overrides WHERE adventure_id=? ORDER BY id ASC", (adventure_id,))],
        "edits": [dict(row) for row in conn.execute(
            "SELECT * FROM edit_log WHERE adventure_id=? ORDER BY created_at ASC, rowid ASC", (adventure_id,))],
        "tracks": [dict(row) for row in conn.execute(
            "SELECT * FROM soundtrack_tracks WHERE adventure_id=? ORDER BY created_at ASC, id ASC",
            (adventure_id,))],
    }


def pack(raw: dict, *, users: dict[str, str], pseudonymize: bool, recipient: str, media: bool,
         voices: set[str], files: dict[str, Path], omitted: list[dict]) -> tuple[dict, dict]:
    """(state["extras"], manifest["extras"]). Faixas entram em `files` como assets de áudio."""
    from app import likeness, portability, soundtrack

    def alias(name: Any) -> str:
        if not isinstance(name, str) or not name:
            return ""
        if name in users:
            return users[name]
        # Conta que não é jogador desta aventura não sai no arquivo.
        return "" if pseudonymize and not name.startswith("_") else name

    def walk(value: Any, key: str = "") -> Any:
        return portability._walk(value, ids={}, users=users, actions={}, key=key)

    def scrub(label: str) -> str:
        # A frase da edição pode citar a conta (ficha sem nome de personagem).
        for name in users if pseudonymize else ():
            if name and not name.startswith("_"):
                label = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "jogador", label)
        return label

    how = {"alias": alias, "voice": lambda voice: voice if voice in voices else ""}

    versions = []
    for row in raw["versions"]:
        package = mods._loads_package(row["package_json"])
        readable = is_admin(recipient) or (row["owner"] or "") == recipient \
            or (row["visibility"] or "") == "public"
        if package is None or not readable:
            omitted.append({"kind": "mod", "title": row["title"] or "", "reason": "private_mod"})
            continue
        versions.append({"id": row["id"], "mod_id": row["mod_id"], "version": int(row["version"]),
                         "title": row["title"] or "", "description": row["description"] or "",
                         "package": package})

    overrides = []
    for row in raw["overrides"]:
        before, after = _loads(row["before_json"]), _loads(row["after_json"])
        if row["target_kind"] == "card_removed":
            before = _snapshot(before, **how)
            if before is None:
                continue
        overrides.append({"mod_version_id": row["mod_version_id"], "target_kind": row["target_kind"],
                          "target_id": row["target_id"], "before": walk(before), "after": walk(after),
                          "created_at": row["created_at"]})

    edits = []
    for row in raw["edits"]:
        kind, target = row["target_kind"], row["target_id"] or ""
        before, after = _loads(row["before_json"]), _loads(row["after_json"])
        if kind in ("card", "card_created"):
            before = _card_fields(before, **how) if isinstance(before, dict) else before
            after = _card_fields(after, **how) if isinstance(after, dict) else after
        elif kind == "card_deleted":
            before = _snapshot(before, **how)
            if before is None:
                continue
        elif kind not in _EDIT_ROW_KINDS:
            before, after = _sim_changes(before, walk, alias), _sim_changes(after, walk, alias)
            if before is None or after is None:
                continue
            if kind == "actor":
                target = alias(target)
        edits.append({"actor": alias(row["actor"]), "target_kind": kind, "target_id": target,
                      "label": scrub(row["label"] or ""), "before": walk(before) if kind in _EDIT_ROW_KINDS else before,
                      "after": walk(after) if kind in _EDIT_ROW_KINDS else after,
                      "created_at": row["created_at"], "undone_at": row["undone_at"]})

    tracks, track_assets, audio = [], {}, []
    for row in raw["tracks"]:
        if not media:
            omitted.append({"kind": "track", "name": row["name"], "reason": "media_off"})
            continue
        try:
            path = likeness.stored_image_path(row["file_path"])
        except (FileNotFoundError, OSError):
            path = None
        ext = path.suffix.lower() if path is not None else ""
        if path is None or not path.is_file() or ext not in soundtrack._EXT_MIME:
            omitted.append({"kind": "track", "name": row["name"], "reason": "missing_file"})
            continue
        sha, size = portability._file_sha(path)
        if size > soundtrack.MAX_BYTES:
            omitted.append({"kind": "track", "name": row["name"], "reason": "too_large", "bytes": size})
            continue
        name = f"assets/audio/{sha}{ext}"
        if name not in files:
            files[name] = path
            audio.append({"path": name, "sha256": sha, "bytes": size, "media_type": soundtrack._EXT_MIME[ext]})
        track_assets[row["id"]] = name
        tracks.append({"id": row["id"], "name": row["name"], "use": row["use"] or "", "mime": row["mime"],
                       "duration": row["duration"], "size": row["size"], "source": row["source"] or "upload",
                       "created_at": row["created_at"]})

    state = {"mod_versions": versions, "mod_overrides": overrides, "edit_log": edits,
             "soundtrack_tracks": tracks, "track_assets": track_assets}
    manifest = {"audio": audio, "counts": {
        "mod_versions": len(versions), "mod_overrides": len(overrides), "edit_log": len(edits),
        "soundtrack_tracks": len(tracks)}}
    return state, manifest


# --- restaurar -------------------------------------------------------------------

def _stored_cards(extras: dict):
    """Cada card guardado num valor de "devolver depois" (mod que removeu, edição que apagou)."""
    for row in _rows(extras.get("mod_overrides"), _MAX_OVERRIDES):
        if row.get("target_kind") == "card_removed":
            yield row.get("before")
    for row in _rows(extras.get("edit_log"), _MAX_EDITS):
        if row.get("target_kind") == "card_deleted":
            yield row.get("before")


def claim_ids(state: dict, ids: dict[str, str]) -> None:
    """Ids novos para o que só existe dentro dos extras: faixa, card apagado, rota apagada.

    Roda antes de o pacote conferir ids de fora: um card guardado para voltar nunca
    reusa o id da instalação de origem (que aqui pode ser de outra campanha).
    """
    extras = _extras(state)

    def claim(value: Any) -> None:
        if _is_id(value) and value not in ids:
            ids[value] = db.new_id()

    for track in _rows(extras.get("soundtrack_tracks"), _MAX_TRACKS):
        claim(track.get("id"))
    for snapshot in _stored_cards(extras):
        if not isinstance(snapshot, dict):
            continue
        claim((snapshot.get("card") or {}).get("id") if isinstance(snapshot.get("card"), dict) else None)
        for item in snapshot.get("dependents") if isinstance(snapshot.get("dependents"), list) else []:
            if isinstance(item, dict) and isinstance(item.get("row"), dict):
                claim(item["row"].get("id"))
    for row in _rows(extras.get("edit_log"), _MAX_EDITS):
        if row.get("target_kind") == "link_deleted" and isinstance(row.get("before"), dict):
            claim(row["before"].get("id"))


def restore_mods(conn: sqlite3.Connection, state: dict, *, user: str, ids: dict[str, str],
                 warnings: list[str]) -> int:
    """Garante aqui as versões de mod que vieram no pacote e aponta `ids` para elas.

    Devolve quantas versões foram criadas. Versão igual que quem restaura já pode
    ler é reaproveitada; restaurar o mesmo pacote de novo não duplica o mod.
    """
    if not mods.schema_ready(conn):
        return 0
    groups: dict[str, list[dict]] = {}
    for row in _rows(_extras(state).get("mod_versions"), _MAX_VERSIONS):
        if not _is_id(row.get("id")) or not _is_id(row.get("mod_id")) or row["id"] in ids:
            continue
        try:
            package = mods.normalize_package(row.get("package"))
        except (ValueError, TypeError, SyntaxError, scripting.SecurityViolation) as exc:
            warnings.append(f"mod do pacote ignorado ({str(row.get('title') or '')[:60]}): {exc}")
            continue
        version = row.get("version") if isinstance(row.get("version"), int) else 0
        groups.setdefault(row["mod_id"], []).append(
            {**row, "package": package, "hash": mods.content_hash(package), "version": version})
    created = 0
    for rows in groups.values():
        rows.sort(key=lambda row: row["version"])
        if all(_same_here(conn, row, user) for row in rows):
            continue
        copy = _own_copy(conn, rows, user)
        if copy is None:
            copy = {}
            first = mods.publish_mod(conn, user, title=str(rows[0].get("title") or "Mod restaurado"),
                                     description=str(rows[0].get("description") or ""),
                                     visibility="private", package=rows[0]["package"])
            copy[rows[0]["id"]] = first["version"]["id"]
            for row in rows[1:]:
                copy[row["id"]] = mods.publish_version(conn, user, first["mod"]["id"],
                                                       row["package"])["version"]["id"]
            created += len(rows)
        ids.update(copy)
    return created


def _same_here(conn: sqlite3.Connection, row: dict, user: str) -> bool:
    found = conn.execute(
        "SELECT v.content_hash, m.owner, m.visibility FROM mod_versions v JOIN mods m ON m.id=v.mod_id"
        " WHERE v.id=?", (row["id"],)).fetchone()
    return found is not None and found["content_hash"] == row["hash"] and (
        is_admin(user) or (found["owner"] or "") == user or (found["visibility"] or "") == "public")


def _own_copy(conn: sqlite3.Connection, rows: list[dict], user: str) -> dict[str, str] | None:
    """{id no pacote: id aqui} de um mod de quem restaura que já tem todas estas versões."""
    for candidate in conn.execute(
            "SELECT DISTINCT v.mod_id FROM mod_versions v JOIN mods m ON m.id=v.mod_id"
            " WHERE v.content_hash=? AND m.owner=? AND m.deleted_at IS NULL", (rows[0]["hash"], user)).fetchall():
        local = {found["content_hash"]: found["id"] for found in conn.execute(
            "SELECT id, content_hash FROM mod_versions WHERE mod_id=? ORDER BY version DESC",
            (candidate["mod_id"],))}
        if all(row["hash"] in local for row in rows):
            return {row["id"]: local[row["hash"]] for row in rows}
    return None


def remap_applied(conn: sqlite3.Connection, row: dict, ids: dict[str, str]) -> None:
    """Linha de `adventure_mods` apontando para as versões que existem nesta instalação."""
    for column in ("mod_version_id", "previous_version_id"):
        value = row.get(column)
        if isinstance(value, str) and value:
            row[column] = ids.get(value, value)
    previous = row.get("previous_version_id")
    if previous and conn.execute("SELECT 1 FROM mod_versions WHERE id=?", (previous,)).fetchone() is None:
        row["previous_version_id"] = None


def restore_rows(conn: sqlite3.Connection, manifest: dict, state: dict, source, *, adventure_id: str,
                 user: str, maps: dict, user_of: Callable[[Any], str], mod_ok: Callable[[Any], bool],
                 card_ids: set[str], image_ids: set[str], voice_map: dict[str, str], image_root: Path,
                 written: list[Path], counts: dict, warnings: list[str]) -> None:
    """Grava o que os mods sobrescreveram, o log de edições e as faixas da campanha."""
    from app import portability
    extras = _extras(state)
    if not extras:
        return
    ids: dict[str, str] = maps["ids"]

    def walk(value: Any, key: str = "") -> Any:
        return portability._walk(value, key=key, **maps)

    def new_id(value: Any) -> str:
        return ids.get(value, "") if isinstance(value, str) else ""

    how = {"alias": user_of, "voice": lambda voice: voice_map.get(voice, "")}

    def card_fields(value: Any) -> Any:
        # Só os campos que uma edição de card guarda (edit_log.CARD_FIELDS).
        from app import edit_log
        if not isinstance(value, dict):
            return None
        return walk(_card_fields({field: value[field] for field in edit_log.CARD_FIELDS if field in value}, **how))

    def snapshot(value: Any) -> dict | None:
        """Card guardado para voltar: nesta aventura, com id novo e só vínculos do pacote."""
        clean = _snapshot(value, **how)
        if clean is None or not new_id(clean["card"]["id"]) or new_id(clean["card"]["id"]) in card_ids:
            # Sem id novo não há como devolver; id de card que está na aventura é pacote incoerente.
            return None
        card = walk(clean["card"])
        card["adventure_id"] = adventure_id
        for column in ("portrait_image_id", "portrait_anchor_id"):
            if card.get(column) not in image_ids:
                card[column] = None
        if not mod_ok(card.get("origin_mod_version_id")):
            card["origin_mod_version_id"] = None
        dependents = []
        for item in clean["dependents"]:
            row = walk(item["row"])
            # Chave inteira é do banco de origem; a daqui nasce ao inserir.
            row = {key: value for key, value in row.items()
                   if not (key in ("id", "rowid") and not isinstance(value, str))}
            if "adventure_id" in row:
                row["adventure_id"] = adventure_id
            links = {"npc_memories": ("card_id",), "map_positions": ("card_id",),
                     "location_images": ("card_id",), "location_links": ("from_card_id", "to_card_id")}[item["table"]]
            if any(row.get(column) != card["id"] and row.get(column) not in card_ids for column in links):
                continue
            if item["table"] == "location_images" and row.get("image_id") not in image_ids:
                continue
            if "origin_mod_version_id" in row and not mod_ok(row.get("origin_mod_version_id")):
                row["origin_mod_version_id"] = None
            dependents.append({"table": item["table"], "row": row})
        return {"card": card, "dependents": dependents, "nulled": []}

    applied = {row["mod_version_id"] for row in conn.execute(
        "SELECT mod_version_id FROM adventure_mods WHERE adventure_id=?", (adventure_id,))}
    kept = 0
    for row in _rows(extras.get("mod_overrides"), _MAX_OVERRIDES):
        kind = row.get("target_kind")
        version_id = ids.get(row.get("mod_version_id"), row.get("mod_version_id"))
        if kind not in _OVERRIDE_KINDS or version_id not in applied:
            continue
        target = portability._sub_hex(str(row.get("target_id") or ""), ids)
        before, after = walk(row.get("before")), walk(row.get("after"))
        if kind == "card":
            if target not in card_ids or not isinstance(before, dict):
                continue
            before = {field: before[field] for field in mods.CARD_SET_FIELDS if field in before}
            after = {field: after[field] for field in mods.CARD_SET_FIELDS
                     if field in after} if isinstance(after, dict) else None
        elif kind == "card_removed":
            before, after = snapshot(row.get("before")), None
            if before is None:
                continue
            target = before["card"]["id"]
        conn.execute(
            "INSERT INTO adventure_mod_overrides(adventure_id, mod_version_id, target_kind, target_id,"
            " before_json, after_json, created_at) VALUES(?,?,?,?,?,?,?)",
            (adventure_id, version_id, kind, target, json.dumps(before, ensure_ascii=False),
             json.dumps(after, ensure_ascii=False), str(row.get("created_at") or db.utcnow())))
        kept += 1
    counts["mod_overrides"] = kept

    kept = 0
    for row in _rows(extras.get("edit_log"), _MAX_EDITS):
        kind = row.get("target_kind")
        target = portability._sub_hex(str(row.get("target_id") or ""), ids)
        before, after = row.get("before"), row.get("after")
        if kind in ("card", "card_created"):
            if target not in card_ids and kind == "card":
                continue
            before, after = card_fields(before), card_fields(after)
        elif kind == "card_deleted":
            before, after = snapshot(before), None
            if before is None:
                continue
            target = before["card"]["id"]
        elif kind in ("link_created", "link_deleted"):
            link = walk(after if kind == "link_created" else before)
            if not isinstance(link, dict) or not _is_id(link.get("id")):
                continue
            # Desfazer só regrava a rota se as duas pontas forem locais desta aventura
            # (edit_log._link_blocked) e só nas colunas que a tabela tem.
            if not mod_ok(link.get("origin_mod_version_id")):
                link["origin_mod_version_id"] = None
            link["adventure_id"] = adventure_id
            target = link["id"]
            before, after = (None, link) if kind == "link_created" else (link, None)
        elif kind in _EDIT_SIM_KINDS:
            before = _sim_changes(before, walk, user_of)
            after = _sim_changes(after, walk, user_of)
            if before is None or after is None:
                continue
            if kind == "actor":
                target = user_of(row.get("target_id"))
        else:
            continue
        conn.execute(
            "INSERT INTO edit_log(id, adventure_id, actor, target_kind, target_id, label, before_json,"
            " after_json, created_at, undone_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (db.new_id(), adventure_id, user_of(row.get("actor")), kind, target,
             str(row.get("label") or "")[:300], json.dumps(before, ensure_ascii=False),
             json.dumps(after, ensure_ascii=False), str(row.get("created_at") or db.utcnow()),
             row.get("undone_at") if isinstance(row.get("undone_at"), str) else None))
        kept += 1
    counts["edit_log"] = kept

    counts["soundtrack_tracks"] = _restore_tracks(conn, manifest, extras, source, adventure_id=adventure_id,
                                                  user=user, ids=ids, image_root=image_root, written=written,
                                                  warnings=warnings)


def _restore_tracks(conn: sqlite3.Connection, manifest: dict, extras: dict, source, *, adventure_id: str,
                    user: str, ids: dict[str, str], image_root: Path, written: list[Path],
                    warnings: list[str]) -> int:
    from app import portability, soundtrack
    listed = manifest.get("extras") if isinstance(manifest.get("extras"), dict) else {}
    audio = {}
    for entry in listed.get("audio") if isinstance(listed.get("audio"), list) else []:
        name = str(entry.get("path") or "") if isinstance(entry, dict) else ""
        match = AUDIO_PATH.match(name)
        if not match or match.group(1) != entry.get("sha256"):
            raise portability.PackageError("invalid_package", f"faixa com caminho inválido: {name!r}")
        size = source.asset_size(name)
        if size < 0:
            raise portability.PackageError("invalid_package", f"asset ausente: {name}")
        if size > soundtrack.MAX_BYTES:
            raise portability.PackageError("package_limit", f"faixa acima do limite: {name}")
        audio[name] = entry
    assets = extras.get("track_assets") if isinstance(extras.get("track_assets"), dict) else {}
    tracks = [row for row in _rows(extras.get("soundtrack_tracks"), _MAX_TRACKS)
              if ids.get(row.get("id")) and assets.get(row["id"]) in audio]
    if not tracks:
        return 0
    probe = image_root if image_root.exists() else db.REPO_ROOT
    need = sum(source.asset_size(assets[row["id"]]) for row in tracks)
    if shutil.disk_usage(probe).free < need + portability.LIMITS["free_disk_margin_bytes"]:
        raise portability.PackageError("insufficient_disk", f"espaço livre insuficiente: precisa de {need} bytes")
    from app.errors import GameError
    folder = image_root / "soundtrack" / f"adventure-{adventure_id}"
    uses: set[str] = set()
    kept = 0
    for row in tracks:
        asset = assets[row["id"]]
        entry = audio[asset]
        track_id = ids[row["id"]]
        dest = folder / f"{track_id}{Path(asset).suffix}"
        with source.open_asset(asset) as stream:
            size = portability._copy_verified(stream, dest, entry["sha256"], soundtrack.MAX_BYTES)
        written.append(dest)
        try:
            with dest.open("rb") as handle:
                _ext, mime = soundtrack.sniff(handle.read(4096), dest.name)
        except GameError:
            dest.unlink(missing_ok=True)
            warnings.append("faixa do pacote ignorada: o arquivo não é áudio")
            continue
        try:
            use = soundtrack.clean_use(str(row.get("use") or ""))
        except GameError:
            use = ""
        # Um uso, uma faixa por campanha: a segunda fica guardada sem uso.
        if use and soundtrack._key(use) in uses:
            use = ""
        uses.add(soundtrack._key(use))
        duration = row.get("duration")
        duration = float(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) \
            and 0 < duration < 24 * 3600 else None
        source_name = str(row.get("source") or "upload")[:40]
        conn.execute(
            "INSERT INTO soundtrack_tracks(id, scenario_id, adventure_id, owner, name, use, file_path,"
            " mime, duration, size, source, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (track_id, None, adventure_id, user, soundtrack.clean_name(str(row.get("name") or "")), use,
             portability._relative(dest), mime, duration, size,
             source_name, str(row.get("created_at") or db.utcnow())))
        kept += 1
    return kept
