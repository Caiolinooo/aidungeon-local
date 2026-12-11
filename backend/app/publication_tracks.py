"""Trilha do mundo dentro de uma publicação.

Publicar um cenário guarda uma cópia das faixas do mundo, endereçada pelo
conteúdo (`soundtrack/published/<sha256>.<ext>`), e lista as faixas na
fotografia (`snapshot["tracks"]`). A versão publicada não depende mais do
cenário de origem: o autor pode trocar ou apagar a faixa dele depois.

Quem começa uma aventura pela publicação, ou faz um remix dela, recebe as
faixas como linhas próprias (`install`). O arquivo é um hardlink da cópia
publicada quando o disco deixa, então não ocupa espaço de novo.

Na fotografia, o mundo cita as faixas pelo nome, nunca pelo id do cenário de
origem. Faixas com o mesmo nome ganham um número para a citação não trocar.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
from pathlib import Path

from app import db, soundtrack
from app.errors import GameError

log = logging.getLogger("aidungeon.soundtrack")

_SHA = re.compile(r"^[0-9a-f]{64}$")
MAX_TRACKS = 200


def _published_dir(conn) -> Path:
    return soundtrack._storage_dir(conn) / "published"


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _place(source: Path, dest: Path) -> None:
    """`dest` passa a ter o conteúdo de `source`: hardlink, ou cópia se não der."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, dest)
    except OSError:
        partial = dest.with_name(dest.name + ".partial")
        shutil.copyfile(source, partial)
        partial.replace(dest)


def attach(conn, kind: str, source: dict, snapshot: dict) -> dict:
    """Fotografia com as faixas do mundo. Sem faixa, devolve a mesma fotografia
    (e o mesmo hash de antes)."""
    if kind != "scenario":
        return snapshot
    from app import scenario_package
    rows: list[dict] = []
    names: dict[str, str] = {}
    taken: set[str] = set()
    # A mais nova primeiro, como `_by_reference` procura: ela fica com o nome puro.
    for track in soundtrack.list_tracks(conn, scenario_id=source["id"])[:MAX_TRACKS]:
        try:
            path = soundtrack.track_path(track)
        except GameError:
            continue
        ext = path.suffix.lower()
        if ext not in soundtrack._EXT_MIME:
            continue
        digest = _sha(path)
        published = _published_dir(conn) / f"{digest}{ext}"
        if not published.is_file():
            _place(path, published)
        name, n = track["name"], 2
        while soundtrack._key(name) in taken:
            suffix = f" ({n})"
            name = track["name"][:soundtrack.NAME_CHARS - len(suffix)] + suffix
            n += 1
        taken.add(soundtrack._key(name))
        names[track["id"]] = name
        rows.append({"name": name, "use": track["use"], "mime": track["mime"],
                     "duration": track["duration"], "size": track["size"],
                     "sha256": digest, "ext": ext})
    if not rows:
        return snapshot
    out = dict(snapshot)
    out["tracks"] = rows
    if isinstance(out.get("world_config"), dict):
        out["world_config"] = scenario_package.remap_tracks(out["world_config"], names)
    return out


def install(conn, snapshot: dict, *, owner: str = "", adventure_id: str | None = None,
            scenario_id: str | None = None) -> int:
    """Cria as faixas da fotografia na aventura ou no cenário. Devolve quantas.

    Arquivo publicado que sumiu do disco não impede a aventura de nascer: a
    faixa fica de fora."""
    rows = snapshot.get("tracks") if isinstance(snapshot, dict) else None
    if not isinstance(rows, list) or not (adventure_id or scenario_id):
        return 0
    if adventure_id and not owner:
        found = conn.execute("SELECT owner FROM adventures WHERE id=?", (adventure_id,)).fetchone()
        owner = (found["owner"] or "") if found else ""
    scope = f"world-{scenario_id}" if scenario_id else f"adventure-{adventure_id}"
    done = 0
    for row in rows[:MAX_TRACKS]:
        if not isinstance(row, dict):
            continue
        digest, ext = str(row.get("sha256") or ""), str(row.get("ext") or "")
        if not _SHA.match(digest) or ext not in soundtrack._EXT_MIME:
            continue
        published = _published_dir(conn) / f"{digest}{ext}"
        try:
            if not published.is_file():
                raise FileNotFoundError(published)
            track_id = db.new_id()
            path = soundtrack._storage_dir(conn) / scope / f"{track_id}{ext}"
            _place(published, path)
            use = soundtrack.clean_use(row.get("use") if isinstance(row.get("use"), str) else "")
        except (OSError, GameError):
            log.warning("trilha publicada: faixa %r ficou de fora", row.get("name"), exc_info=True)
            continue
        try:
            file_path = path.relative_to(db.REPO_ROOT).as_posix()
        except ValueError:
            file_path = str(path)
        duration = row.get("duration")
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not 0 < duration < 24 * 3600:
            duration = None
        soundtrack._release_use(conn, use, scenario_id=scenario_id, adventure_id=adventure_id)
        conn.execute(
            "INSERT INTO soundtrack_tracks(id, scenario_id, adventure_id, owner, name, use, file_path,"
            " mime, duration, size, source, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (track_id, scenario_id, None if scenario_id else adventure_id, owner or "",
             soundtrack.clean_name(row.get("name")), use, file_path, soundtrack._EXT_MIME[ext],
             duration, path.stat().st_size, "publication", db.utcnow()))
        done += 1
    return done
