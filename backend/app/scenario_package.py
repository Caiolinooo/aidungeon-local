"""Pacote do cenário com mídia, e duplicação de cenário.

O pacote é um zip:

- `manifest.json`: o cenário (fichas, inícios, mundo) e as listas de mídia;
- `source.json`: o documento de origem, quando o cenário foi importado;
- `assets/images/<sha256>.png`: capa, retratos e ilustrações de local;
- `assets/tracks/<sha256>.<ext>`: faixas da trilha do mundo.

Vozes clonadas vão dentro do manifest. Restaurar cria sempre um cenário novo,
com arquivos e ids próprios: apagar a cópia nunca derruba o original.

Privacidade, como no pacote de aventura (`portability.py`):

- imagem e voz de ficha marcada como pessoa real ou identidade privada não
  entram no arquivo; na duplicação local, só seguem se quem duplica é o dono;
- voz clonada só viaja quando o clone é do dono do cenário e é ele quem baixa.

O pacote JSON antigo (versão 1, sem mídia) continua sendo lido.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import logging
import re
import tempfile
import zipfile
from pathlib import Path
from typing import Callable

from app import db, likeness, media_store, scenario_store, soundtrack
from app.errors import GameError

log = logging.getLogger("app.scenarios")

FORMAT = "aidl-scenario"
VERSION = 2
LIMITS = {
    "package_bytes": 768 * 1024 * 1024,     # o zip enviado
    "total_bytes": 1024 * 1024 * 1024,      # soma descomprimida
    "json_bytes": 48 * 1024 * 1024,         # manifest.json e source.json
    "members": 2000,
    "tracks": 200,
    "voices": 60,
}
_ASSET = re.compile(r"^assets/(images|tracks)/([0-9a-f]{64})\.([a-z0-9]{2,5})$")
_COVER_URL = re.compile(r"^/api/media/covers/([0-9a-f]{32})$")
_TEXT_FIELDS = ("description", "ai_instructions", "plot_essentials", "authors_note", "image_style")


def _invalid(message: str = "Este arquivo não é um pacote de cenário.") -> GameError:
    return GameError(422, "invalid_package", message)


def _too_large(message: str = "Pacote acima do limite.") -> GameError:
    return GameError(413, "package_too_large", message)


def _file_sha(path: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def private_identity(card: dict) -> bool:
    """Ficha de pessoa real ou de identidade privada (mesma regra das aventuras)."""
    sheet = card.get("sheet")
    text = json.dumps(sheet) if isinstance(sheet, dict) else sheet if isinstance(sheet, str) else ""
    view = {"type": "character", "sheet": text}
    try:
        return likeness.is_real_person(view) or likeness.uses_personal_references(view)
    except Exception:  # noqa: BLE001 - ficha corrompida: tratar como privada
        return True


def remap_tracks(config, mapping: dict[str, str]):
    """Cópia do mundo com as citações de faixa trocadas (`music` e efeitos `music`)."""
    if not mapping or not isinstance(config, dict):
        return config
    out = copy.deepcopy(config)

    def swap(value):
        return mapping.get(value, value) if isinstance(value, str) else value

    music = out.get("music")
    if isinstance(music, dict):
        for key in ("default", "character_creation"):
            if key in music:
                music[key] = swap(music[key])
        places = music.get("by_location")
        if isinstance(places, dict):
            for place in list(places):
                places[place] = swap(places[place])

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "music" and "track" in node:
                node["track"] = swap(node["track"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(out)
    return out


# --- ler o cenário para dentro de um pacote ----------------------------------------

def _publication_cover(conn, scenario: dict) -> str:
    """Capa da publicação que o dono fez deste cenário, quando ele não tem a própria."""
    try:
        row = conn.execute(
            "SELECT cover_image FROM publications WHERE kind='scenario' AND source_id=? AND owner=? "
            "AND cover_image != '' ORDER BY updated_at DESC LIMIT 1",
            (scenario["id"], scenario.get("owner") or "")).fetchone()
    except Exception:  # noqa: BLE001 - instalação sem a tabela de publicações
        return ""
    return (row["cover_image"] or "") if row else ""


def collect(conn, scenario: dict, *, recipient: str, media: bool = True, voices: bool = True,
            local: bool = False) -> dict:
    """Lê o cenário e a mídia dele. Devolve `{manifest, source, files}`;
    `files[nome_no_pacote]` é o caminho do arquivo no disco.

    `local=True` é a duplicação na mesma instalação: o dono conserva a arte e a
    voz das fichas de identidade privada."""
    from app import publications
    owner = scenario.get("owner") or ""
    keep_private = local and bool(owner) and recipient == owner
    omitted: list[dict] = []
    files: dict[str, Path] = {}

    def asset(path: Path, folder: str, ext: str) -> tuple[str, str, int]:
        sha, size = _file_sha(path)
        name = f"assets/{folder}/{sha}{ext}"
        files.setdefault(name, path)
        return name, sha, size

    packed = publications._snapshot_scenario(scenario)
    # A fotografia de publicação resume as fichas; o pacote leva as originais.
    cards = [copy.deepcopy(card) for card in scenario.get("story_cards") or [] if isinstance(card, dict)]
    config = copy.deepcopy(scenario.get("world_config") or {})

    images: list[dict] = []
    for card in cards:
        image_id = str(card.get("image_id") or "")
        if not image_id:
            continue
        title = str(card.get("title") or "")
        image = media_store.get_media_image(conn, image_id)
        reason = ("media_off" if not media
                  else "private_identity" if private_identity(card) and not keep_private
                  else "missing" if not image or image["scope"] != "scenario" else "")
        path = None
        if not reason:
            try:
                path = media_store.media_image_path(image)
            except GameError:
                reason = "missing_file"
        if reason:
            card.pop("image_id", None)
            omitted.append({"kind": "image", "card": title, "reason": reason})
            continue
        if not any(row["id"] == image_id for row in images):
            name, sha, size = asset(path, "images", ".png")
            images.append({"id": image_id, "asset": name, "sha256": sha, "bytes": size,
                           "kind": image["kind"], "title": image["title"], "prompt": image["prompt"],
                           "provider": image["provider"], "width": image["width"], "height": image["height"]})

    cover = None
    cover_value = str(scenario.get("cover_image") or "") or _publication_cover(conn, scenario)
    match = _COVER_URL.match(cover_value)
    if match:
        image = media_store.get_media_image(conn, match.group(1))
        try:
            path = media_store.media_image_path(image) if media and image and image["scope"] == "cover" else None
        except GameError:
            path = None
        if path:
            name, sha, size = asset(path, "images", ".png")
            cover = {"asset": name, "sha256": sha, "bytes": size,
                     "width": image["width"], "height": image["height"]}
        else:
            omitted.append({"kind": "cover", "reason": "media_off" if not media else "missing_file"})
    elif cover_value:
        cover = {"url": cover_value}

    tracks: list[dict] = []
    for track in soundtrack.list_tracks(conn, scenario_id=scenario["id"]):
        if not media:
            omitted.append({"kind": "track", "name": track["name"], "reason": "media_off"})
            continue
        try:
            path = soundtrack.track_path(track)
        except GameError:
            omitted.append({"kind": "track", "name": track["name"], "reason": "missing_file"})
            continue
        name, sha, size = asset(path, "tracks", path.suffix.lower() or ".mp3")
        tracks.append({"id": track["id"], "asset": name, "sha256": sha, "bytes": size,
                       "name": track["name"], "use": track["use"], "mime": track["mime"],
                       "duration": track["duration"], "source": track["source"],
                       "created_at": track["created_at"]})

    clones: dict[str, dict] = {}

    def clone_reason(voice: str, card: dict | None) -> str:
        """'' quando o clone pode ir; 'missing' deixa a citação como está."""
        if voice not in clones:
            clones[voice] = db.get_cloned_voice(conn, voice) or {}
        clone = clones[voice]
        if not clone:
            return "missing"
        if not voices:
            return "voices_off"
        if card is not None and private_identity(card) and not keep_private:
            return "private_identity"
        return "" if clone["owner"] == owner and clone["owner"] == recipient else "foreign_owner"

    wanted: list[str] = []
    for card in cards:
        voice = str(card.get("voice") or "")
        if not voice.startswith("cv_"):
            continue
        reason = clone_reason(voice, card)
        if not reason:
            wanted.append(voice)
        elif reason != "missing":
            card.pop("voice", None)
            omitted.append({"kind": "voice", "card": str(card.get("title") or ""), "reason": reason})
    cast = config.get("voices") if isinstance(config.get("voices"), list) else []
    kept = []
    for row in cast:
        voice = str(row.get("voice") or "") if isinstance(row, dict) else ""
        reason = clone_reason(voice, None) if voice.startswith("cv_") else ""
        if reason and reason != "missing":
            # Sem a voz, a linha do elenco não vale: sai, e o autor escolhe outra.
            omitted.append({"kind": "voice", "name": str(row.get("name") or row.get("id") or ""),
                            "reason": reason})
            continue
        if voice.startswith("cv_") and not reason:
            wanted.append(voice)
        kept.append(row)
    if len(kept) != len(cast):
        config["voices"] = kept
    voice_rows = [{"id": voice, "name": clones[voice]["name"], "ref_text": clones[voice]["ref_text"],
                   "sample_seconds": clones[voice]["sample_seconds"],
                   "rvq": base64.b64encode(clones[voice]["rvq"]).decode("ascii")}
                  for voice in dict.fromkeys(wanted)]

    packed["story_cards"] = cards
    packed["story_starts"] = scenario.get("story_starts") or []
    packed["world_config"] = config
    info = scenario_store.source_info(conn, scenario["id"])
    manifest = {
        "format": FORMAT, "version": VERSION, "exported_at": db.utcnow(),
        "scenario": packed, "content_hash": scenario_store._sha(scenario_store._canonical(packed)),
        "cover": cover, "images": images, "tracks": tracks, "voices": voice_rows, "omitted": omitted,
        "source": ({"format": info["format"], "engine_version": info["engine_version"],
                    "sha256": info["sha256"], "imported_at": info["imported_at"]} if info else None),
    }
    return {"manifest": manifest, "files": files,
            "source": scenario_store.source_document(conn, scenario["id"]) if info else None}


def write_zip(bundle: dict, dest: Path) -> None:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("manifest.json", json.dumps(bundle["manifest"], ensure_ascii=False, indent=2))
        if bundle.get("source") is not None:
            zf.writestr("source.json", json.dumps(bundle["source"], ensure_ascii=False))
        for name, path in bundle["files"].items():
            # Imagem e áudio já são comprimidos: guardar sem deflate.
            zf.write(path, name, compress_type=zipfile.ZIP_STORED)


def export_file(bundle: dict) -> Path:
    """Grava o pacote num arquivo temporário. O chamador apaga o arquivo."""
    with tempfile.NamedTemporaryFile(prefix="aidl_cenario_", suffix=".zip", delete=False) as tmp:
        path = Path(tmp.name)
    try:
        write_zip(bundle, path)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


# --- ler um pacote enviado ------------------------------------------------------------

class ZipSource:
    """Lê o zip enviado conferindo limites. Nada é extraído pelo nome que vem no zip."""

    def __init__(self, path: Path):
        try:
            self.zf = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, OSError):
            raise _invalid() from None
        infos = self.zf.infolist()
        if len(infos) > LIMITS["members"] or sum(info.file_size for info in infos) > LIMITS["total_bytes"]:
            self.zf.close()
            raise _too_large()
        self.infos = {info.filename: info for info in infos}

    def has(self, name: str) -> bool:
        return name in self.infos

    def read(self, name: str, limit: int) -> bytes:
        info = self.infos.get(name)
        if info is None:
            raise KeyError(name)
        if info.file_size > limit:
            raise _too_large(f"{name} passa do limite.")
        try:
            with self.zf.open(info) as fh:
                data = fh.read(limit + 1)
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError):
            raise _invalid("O pacote está corrompido.") from None
        if len(data) > limit:
            raise _too_large(f"{name} passa do limite.")
        return data

    def read_json(self, name: str):
        try:
            return json.loads(self.read(name, LIMITS["json_bytes"]).decode("utf-8"))
        except KeyError:
            raise _invalid() from None
        except (ValueError, UnicodeDecodeError):
            raise _invalid(f"{name} não é JSON válido.") from None

    def close(self) -> None:
        self.zf.close()


def copy_upload(stream, dest: Path) -> int:
    size = 0
    with dest.open("wb") as out:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            if size > LIMITS["package_bytes"]:
                raise _too_large()
            out.write(chunk)
    return size


def restore_zip(conn, path: Path, *, user: str) -> dict:
    source = ZipSource(path)
    try:
        manifest = source.read_json("manifest.json")
        if not isinstance(manifest, dict):
            raise _invalid()
        document = source.read_json("source.json") if source.has("source.json") else None

        def opener(name: str, limit: int) -> bytes:
            return source.read(name, limit)

        return restore(conn, manifest, opener, user=user,
                       source_document=document if isinstance(document, dict) else None)
    finally:
        source.close()


# --- criar o cenário a partir de um pacote ------------------------------------------------

def _new_voice_id(conn) -> str:
    for _ in range(20):
        candidate = "cv_" + db.new_id()[:8]
        if conn.execute("SELECT 1 FROM cloned_voices WHERE id=?", (candidate,)).fetchone() is None:
            return candidate
    raise GameError(500, "error", "Não foi possível reservar um id de voz.")


def _voice_name(conn, owner: str, name: str) -> str:
    base = " ".join(str(name or "").split())[:60] or "Voz"
    candidate, n = base, 2
    while conn.execute("SELECT 1 FROM cloned_voices WHERE owner=? AND name=? COLLATE NOCASE",
                       (owner, candidate)).fetchone():
        candidate = f"{base} ({n})"
        n += 1
    return candidate


def _rows(value, limit: int) -> list[dict]:
    return [row for row in (value if isinstance(value, list) else []) if isinstance(row, dict)][:limit]


def _checked(entry: dict, folder: str, opener: Callable[[str, int], bytes], limit: int,
             trusted: bool) -> bytes | None:
    """Bytes do asset citado, ou None se o nome, o tamanho ou o sha256 não conferem."""
    name = entry.get("asset")
    match = _ASSET.match(name) if isinstance(name, str) else None
    if not match or match.group(1) != folder:
        return None
    try:
        data = opener(name, limit)
    except (KeyError, OSError):
        return None
    except GameError as exc:
        if exc.status == 413:
            return None
        raise
    if not trusted and hashlib.sha256(data).hexdigest() != match.group(2):
        return None
    return data


def restore(conn, manifest: dict, opener: Callable[[str, int], bytes] | None, *, user: str,
            source_document: dict | None = None, title: str | None = None,
            trusted: bool = False, extra: dict | None = None) -> dict:
    """Cria um cenário novo de `user` a partir do pacote. Nunca sobrescreve.

    `trusted` é a duplicação local: o mundo é copiado como está e os arquivos
    vêm do disco. `extra` são colunas que só a duplicação conserva."""
    from app import voyage_file
    from app.sim import world, world_ids
    packed = manifest.get("scenario")
    if manifest.get("format") != FORMAT or not isinstance(packed, dict):
        raise _invalid()
    if type(manifest.get("version")) is not int or manifest["version"] > VERSION:
        raise _invalid("Pacote de uma versão mais nova que este servidor.")
    source_info = manifest.get("source") if isinstance(manifest.get("source"), dict) else {}
    if source_document is None and isinstance(source_info.get("document"), dict):
        source_document = source_info["document"]  # pacote JSON da versão 1

    name = " ".join(str(title if title is not None else packed.get("title") or "").split())[:200]
    name = name or "Cenário importado"
    cards = [copy.deepcopy(card) for card in packed.get("story_cards") or [] if isinstance(card, dict)]
    raw_config = packed.get("world_config") if isinstance(packed.get("world_config"), dict) else {}
    warnings: list[str] = []
    notes: list[str] = []
    if trusted:
        config = copy.deepcopy(raw_config)
    else:
        config, notes = world.migrate(raw_config)
        if len(json.dumps(config, ensure_ascii=False)) > world.MAX_CHARS:
            raise GameError(422, "world_too_large", "o JSON do mundo passou do limite")
        _clean, errors, warnings = world.validate(config)
        if errors:
            raise GameError(422, "invalid_world", "; ".join(errors[:8]))
        config = world_ids.prepare_save(config, cards)

    # A arte entra depois, com ids novos: até lá as fichas ficam sem imagem.
    wanted_images: dict[int, str] = {}
    for index, card in enumerate(cards):
        image_id = str(card.get("image_id") or "")
        if opener is None:
            # Pacote JSON (sem arquivos): a ficha só conserva arte que existe aqui.
            local_art = media_store.get_media_image(conn, image_id) if image_id else None
            if not local_art or local_art["scope"] != "scenario":
                card.pop("image_id", None)
        elif "image_id" in card:
            del card["image_id"]
            if image_id:
                wanted_images[index] = image_id
    created: list[Path] = []
    counts = {"images": 0, "tracks": 0, "voices": 0, "cover": 0}
    final = voyage_file._unique_title(conn, user, name)
    try:
        try:
            scenario = db.insert_scenario(
                conn, owner=user, title=final,
                **{key: str(packed.get(key) or "") for key in _TEXT_FIELDS},
                opening_text=str(packed.get("opening_text") or ""),
                story_starts=[s for s in packed.get("story_starts") or [] if isinstance(s, dict)],
                tags=[str(t) for t in packed.get("tags") or [] if isinstance(t, str)][:20],
                story_cards=cards, third_person=bool(packed.get("third_person")))
        except ValueError as exc:
            raise _invalid(str(exc)) from exc
        sid = scenario["id"]
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(scenarios)")}
        if "character_rules" in columns:  # coluna que nem toda instalação tem
            conn.execute("UPDATE scenarios SET character_rules=? WHERE id=?",
                         (str(packed.get("character_rules") or ""), sid))
        for column, value in (extra or {}).items():
            conn.execute(f"UPDATE scenarios SET {column}=? WHERE id=?", (value, sid))

        # Imagens das fichas.
        image_map: dict[str, str] = {}
        for entry in _rows(manifest.get("images"), len(cards)) if opener else []:
            old = str(entry.get("id") or "")
            if not old or old in image_map or old not in wanted_images.values():
                continue
            data = _checked(entry, "images", opener, media_store.MAX_UPLOAD_BYTES, trusted)
            try:
                if data is None:
                    raise GameError(422, "invalid_image", "missing")
                png, width, height = ((data, entry.get("width"), entry.get("height"))
                                      if trusted and data.startswith(b"\x89PNG\r\n\x1a\n")
                                      else media_store.png_from_upload(data))
            except GameError:
                warnings.append(f"Imagem de \"{str(entry.get('title') or '')[:80]}\" não pôde ser lida e ficou de fora.")
                continue
            kind = "location" if entry.get("kind") == "location" else "portrait"
            image = media_store.save_media_image(
                conn, png, owner=user, scope="scenario", scenario_id=sid, kind=kind,
                title=str(entry.get("title") or ""), prompt=str(entry.get("prompt") or ""),
                provider=str(entry.get("provider") or "package")[:40],
                width=width if isinstance(width, int) else None,
                height=height if isinstance(height, int) else None)
            created.append(media_store.media_image_path(image))
            image_map[old] = image["id"]
        linked = False
        for index, old in wanted_images.items():
            if old in image_map:
                cards[index]["image_id"] = image_map[old]
                linked = True
        counts["images"] = len(image_map)
        if linked:
            db.update_scenario(conn, sid, story_cards=cards)

        # Capa.
        cover = manifest.get("cover") if isinstance(manifest.get("cover"), dict) else {}
        cover_value = ""
        if cover.get("asset") and opener:
            data = _checked(cover, "images", opener, media_store.MAX_UPLOAD_BYTES, trusted)
            try:
                if data is None:
                    raise GameError(422, "invalid_image", "missing")
                png, width, height = media_store.png_from_upload(data)
                image = media_store.save_media_image(
                    conn, png, owner=user, scope="cover", kind="cover", provider="package",
                    width=width, height=height)
                created.append(media_store.media_image_path(image))
                cover_value = image["url"]
            except GameError:
                warnings.append("A capa do pacote não pôde ser lida e ficou de fora.")
        elif isinstance(cover.get("url"), str):
            from app import publications
            try:
                cover_value = publications._clean_cover(cover["url"])
            except GameError:
                cover_value = ""
        if cover_value:
            conn.execute("UPDATE scenarios SET cover_image=? WHERE id=?", (cover_value, sid))
            counts["cover"] = 1

        # Trilha. Da mais antiga para a mais nova, para a ordem ficar igual.
        track_map: dict[str, str] = {}
        for entry in reversed(_rows(manifest.get("tracks"), LIMITS["tracks"])) if opener else []:
            old = str(entry.get("id") or "")
            data = _checked(entry, "tracks", opener, soundtrack.MAX_BYTES, trusted)
            label = soundtrack.clean_name(entry.get("name"))
            try:
                if data is None:
                    raise GameError(422, "invalid_audio", "missing")
                try:
                    use = soundtrack.clean_use(entry.get("use") if isinstance(entry.get("use"), str) else "")
                except GameError:
                    use = ""
                duration = entry.get("duration")
                track = soundtrack.save_track(
                    conn, owner=user, content=data, filename=f"faixa.{str(entry.get('asset')).rsplit('.', 1)[-1]}",
                    name=label, use=use, scenario_id=sid,
                    duration=duration if isinstance(duration, (int, float)) and not isinstance(duration, bool) else None,
                    source=str(entry.get("source") or "upload")[:40])
            except GameError:
                warnings.append(f"A faixa \"{label}\" não pôde ser lida e ficou de fora.")
                continue
            created.append(soundtrack.track_path(track))
            when = entry.get("created_at")
            if isinstance(when, str) and 0 < len(when) <= 40:
                conn.execute("UPDATE soundtrack_tracks SET created_at=? WHERE id=?", (when, track["id"]))
            if old:
                track_map[old] = track["id"]
            counts["tracks"] += 1
        config = remap_tracks(config, track_map)

        # Vozes: reaproveita um clone igual que já é de quem restaura; senão cria um novo.
        voice_map: dict[str, str] = {}
        for entry in _rows(manifest.get("voices"), LIMITS["voices"]):
            old = str(entry.get("id") or "")
            try:
                rvq = base64.b64decode(entry.get("rvq") or "", validate=True)
            except (ValueError, TypeError):
                rvq = b""
            if not old.startswith("cv_") or not rvq:
                warnings.append("Voz clonada inválida ignorada.")
                continue
            same = conn.execute("SELECT id FROM cloned_voices WHERE owner=? AND rvq=? ORDER BY id=? DESC LIMIT 1",
                                (user, rvq, old)).fetchone()
            if same is not None:
                voice_map[old] = same["id"]
                continue
            seconds = entry.get("sample_seconds")
            new_voice = _new_voice_id(conn)
            db.insert_cloned_voice(
                conn, voice_id=new_voice, name=_voice_name(conn, user, entry.get("name")),
                ref_text=str(entry.get("ref_text") or ""), rvq=rvq, owner=user,
                sample_seconds=float(seconds) if isinstance(seconds, (int, float)) else 0.0)
            voice_map[old] = new_voice
        counts["voices"] = len(voice_map)
        if any(old != new for old, new in voice_map.items()):
            for row in config.get("voices") if isinstance(config.get("voices"), list) else []:
                if isinstance(row, dict) and row.get("voice") in voice_map:
                    row["voice"] = voice_map[row["voice"]]
            for card in cards:
                if card.get("voice") in voice_map:
                    card["voice"] = voice_map[card["voice"]]
            db.update_scenario(conn, sid, story_cards=cards)

        if config:
            db.set_scenario_world(conn, sid, config)
        if isinstance(source_document, dict):
            scenario_store.save_source(conn, sid, source_document,
                                       format=str(source_info.get("format") or "voyage-v38")[:40])
        scenario_store.record(conn, sid, user)
    except OSError as exc:
        _discard(created)
        raise GameError(507, "insufficient_disk", "Não deu para gravar os arquivos do pacote.") from exc
    except Exception:
        _discard(created)
        raise
    omitted = [{key: str(row.get(key) or "")[:200] for key in ("kind", "card", "name", "reason") if row.get(key)}
               for row in _rows(manifest.get("omitted"), 500)]
    return {"id": sid, "title": final, "warnings": notes + warnings, "counts": counts, "omitted": omitted,
            "has_source": isinstance(source_document, dict)}


def _discard(paths: list[Path]) -> None:
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


# --- duplicar -------------------------------------------------------------------------------

def duplicate(conn, scenario: dict, *, user: str, title: str | None = None,
              fields: dict | None = None) -> dict:
    """Cópia independente do cenário: mundo, documento de origem, arte, capa e trilha.

    `fields` são os campos do formulário que ainda não foram salvos: a cópia
    sai como o autor está vendo, e o original não muda."""
    merged = dict(scenario)
    for key, value in (fields or {}).items():
        if value is not None and key in scenario_store._FIELDS + ("opening_text",):
            merged[key] = value
    bundle = collect(conn, merged, recipient=user, local=True)
    files = bundle["files"]

    def opener(name: str, limit: int) -> bytes:
        return files[name].read_bytes()

    extra: dict = {}
    if merged.get("parent_publication_id"):
        extra = {"parent_publication_id": merged["parent_publication_id"],
                 "parent_version": merged.get("parent_version")}
    if (scenario.get("owner") or "") == user:
        # O bloco de notas é do autor: só ele leva para a própria cópia.
        row = conn.execute("SELECT notes FROM scenarios WHERE id=?", (scenario["id"],)).fetchone()
        if row and row["notes"]:
            extra["notes"] = row["notes"]
    name = title if title is not None and title.strip() else f"{str(merged.get('title') or '').strip()} (cópia)"
    return restore(conn, bundle["manifest"], opener, user=user, source_document=bundle["source"],
                   title=name, trusted=True, extra=extra)
