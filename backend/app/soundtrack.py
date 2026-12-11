"""Trilha no servidor: faixas por mundo e por campanha, e o que toca agora.

Cada faixa (`soundtrack_tracks`) pertence a um cenário (vale para toda
aventura criada dele) ou a uma aventura. O `use` diz quando ela toca:
`exploracao`, `combate`, `cidade`, `tensao`, `criacao` (criação de
personagem) ou `local:<nome do lugar>`. Em cada escopo, um uso tem no máximo
uma faixa.

O mundo também pode declarar `music` no JSON de mundo:
`{default, character_creation, by_location: {lugar: faixa}}`, onde a faixa é
o nome ou o id de uma faixa enviada, ou um tema embutido do navegador
(`lareira`, `estrada`, `cripta`). O efeito de gatilho `music` fixa uma faixa
(`{"type": "music", "track": "..."}`) ou solta (`{"type": "music", "clear": true}`).

`resolve` junta tudo: gatilho > combate > lugar > criação > tipo de lugar >
exploração > padrão do mundo. O cliente decide o resto (tema embutido).
"""

from __future__ import annotations

import io
import logging
import wave
from pathlib import Path

from app import db
from app.errors import GameError
from app.sim.state import fold

log = logging.getLogger("aidungeon.soundtrack")

USES = ("exploracao", "combate", "cidade", "tensao", "criacao")
USE_LABEL = {
    "exploracao": "Exploração", "combate": "Combate", "cidade": "Cidade",
    "tensao": "Tensão", "criacao": "Criação de personagem",
}
BUILTIN_THEMES = ("lareira", "estrada", "cripta")
MAX_BYTES = 40 * 1024 * 1024
NAME_CHARS = 80
PLACE_PREFIX = "local:"
# Tipos de lugar do mundo vivo (sim/environment.py) que soam como cidade.
_TOWN_KINDS = {"comida_bebida", "moradia", "culto", "seguranca", "poder", "trabalho",
               "comercio", "encontro", "transporte"}
_EXT_MIME = {
    ".mp3": "audio/mpeg", ".ogg": "audio/ogg", ".oga": "audio/ogg", ".opus": "audio/ogg",
    ".wav": "audio/wav", ".m4a": "audio/mp4", ".aac": "audio/aac", ".flac": "audio/flac",
    ".webm": "audio/webm",
}


def _key(text: str | None) -> str:
    return " ".join(fold(text or "").split())


def clean_name(name: str | None, fallback: str = "Faixa") -> str:
    text = " ".join(str(name or "").split())[:NAME_CHARS]
    return text or fallback


def clean_use(value: str | None) -> str:
    """Uso válido, ou '' (faixa guardada sem uso). Valor estranho levanta."""
    text = " ".join(str(value or "").split())
    if not text:
        return ""
    if text.lower().startswith(PLACE_PREFIX):
        place = " ".join(text[len(PLACE_PREFIX):].split())[:NAME_CHARS]
        if not place:
            raise GameError.bad_request("invalid_use", "Diga o nome do lugar desta faixa.")
        return f"{PLACE_PREFIX}{place}"
    key = _key(text)
    aliases = {_key(label): use for use, label in USE_LABEL.items()}
    use = key if key in USES else aliases.get(key)
    if not use:
        raise GameError.bad_request(
            "invalid_use", "Uso desconhecido. Use exploracao, combate, cidade, tensao, criacao ou local:<lugar>.")
    return use


def use_label(use: str) -> str:
    if use.startswith(PLACE_PREFIX):
        return f"Lugar: {use[len(PLACE_PREFIX):]}"
    return USE_LABEL.get(use, "Sem uso")


# ----------------------------------------------------------------- arquivo
def sniff(content: bytes, filename: str = "") -> tuple[str, str]:
    """(extensão, mime) pelo conteúdo. Arquivo que não é áudio conhecido levanta."""
    head = content[:16]
    ext = ""
    if head.startswith(b"ID3") or (len(head) > 1 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0
                                   and head[1] & 0x06 != 0):
        ext = ".mp3"
    elif len(head) > 1 and head[0] == 0xFF and head[1] & 0xF6 == 0xF0:
        ext = ".aac"
    elif head.startswith(b"OggS"):
        ext = ".ogg"
    elif head.startswith(b"RIFF") and content[8:12] == b"WAVE":
        ext = ".wav"
    elif head.startswith(b"fLaC"):
        ext = ".flac"
    elif content[4:8] == b"ftyp":
        ext = ".m4a"
    elif head.startswith(b"\x1a\x45\xdf\xa3"):
        ext = ".webm"
    if not ext:
        raise GameError(422, "invalid_audio",
                        "Esse arquivo não é um áudio que o jogo toca (mp3, ogg, wav, m4a, flac, webm).")
    wanted = Path(filename or "").suffix.lower()
    if ext == ".ogg" and wanted in (".oga", ".opus"):
        ext = wanted
    return ext, _EXT_MIME[ext]


def wav_duration(content: bytes) -> float | None:
    try:
        with wave.open(io.BytesIO(content), "rb") as audio:
            rate = audio.getframerate()
            return round(audio.getnframes() / rate, 2) if rate else None
    except (wave.Error, EOFError, OSError):
        return None


def _storage_dir(conn) -> Path:
    from app import image_client
    return db.REPO_ROOT / image_client.effective_settings(conn)["storage_dir"] / "soundtrack"


def track_path(track: dict) -> Path:
    from app import likeness
    try:
        path = likeness.stored_image_path(track["file_path"])
    except (OSError, FileNotFoundError):
        raise GameError.not_found(f"track file for {track['id']} not found") from None
    if not path.is_file():
        raise GameError.not_found(f"track file for {track['id']} not found")
    return path


# ------------------------------------------------------------------ faixas
def track_to_dict(row) -> dict:
    return {
        "id": row["id"], "scenario_id": row["scenario_id"], "adventure_id": row["adventure_id"],
        "scope": "adventure" if row["adventure_id"] else "world",
        "owner": row["owner"] or "", "name": row["name"], "use": row["use"] or "",
        "use_label": use_label(row["use"] or ""), "file_path": row["file_path"],
        "mime": row["mime"], "duration": row["duration"], "size": row["size"],
        "source": row["source"] or "upload", "created_at": row["created_at"],
        "url": f"/api/soundtrack/tracks/{row['id']}/file",
    }


def public_track(track: dict) -> dict:
    return {key: value for key, value in track.items() if key not in ("file_path", "owner")}


def get_track(conn, track_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM soundtrack_tracks WHERE id=?", (track_id,)).fetchone()
    return track_to_dict(row) if row else None


def list_tracks(conn, *, scenario_id: str | None = None,
                adventure_id: str | None = None) -> list[dict]:
    column, value = ("scenario_id", scenario_id) if scenario_id else ("adventure_id", adventure_id)
    if not value:
        return []
    rows = conn.execute(
        f"SELECT * FROM soundtrack_tracks WHERE {column}=? ORDER BY created_at DESC, id", (value,))
    return [track_to_dict(row) for row in rows]


def _release_use(conn, use: str, *, scenario_id: str | None, adventure_id: str | None,
                 keep: str = "") -> None:
    """Um uso, uma faixa por escopo: a que tinha o uso fica guardada sem ele."""
    if not use:
        return
    column, value = ("scenario_id", scenario_id) if scenario_id else ("adventure_id", adventure_id)
    rows = conn.execute(
        f"SELECT id, use FROM soundtrack_tracks WHERE {column}=? AND id != ?", (value, keep)).fetchall()
    for row in rows:
        if _key(row["use"]) == _key(use):
            conn.execute("UPDATE soundtrack_tracks SET use='' WHERE id=?", (row["id"],))


def save_track(conn, *, owner: str, content: bytes, filename: str = "", name: str = "",
               use: str = "", scenario_id: str | None = None, adventure_id: str | None = None,
               duration: float | None = None, source: str = "upload") -> dict:
    if not content:
        raise GameError.bad_request("invalid_audio", "Envie um arquivo de áudio.")
    if len(content) > MAX_BYTES:
        raise GameError(413, "audio_too_large", "O arquivo passa de 40 MB.")
    ext, mime = sniff(content, filename)
    use = clean_use(use)
    track_id = db.new_id()
    scope = f"world-{scenario_id}" if scenario_id else f"adventure-{adventure_id}"
    directory = _storage_dir(conn) / scope
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{track_id}{ext}"
    path.write_bytes(content)
    try:
        file_path = path.relative_to(db.REPO_ROOT).as_posix()
    except ValueError:
        file_path = str(path)
    if duration is None and ext == ".wav":
        duration = wav_duration(content)
    if duration is not None and not 0 < float(duration) < 24 * 3600:
        duration = None
    _release_use(conn, use, scenario_id=scenario_id, adventure_id=adventure_id)
    conn.execute(
        "INSERT INTO soundtrack_tracks(id, scenario_id, adventure_id, owner, name, use, file_path,"
        " mime, duration, size, source, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (track_id, scenario_id, adventure_id, owner or "",
         clean_name(name, Path(filename or "").stem or "Faixa"), use, file_path, mime,
         duration, len(content), source, db.utcnow()))
    return get_track(conn, track_id)


def update_track(conn, track_id: str, *, name: str | None = None,
                 use: str | None = None) -> dict:
    track = get_track(conn, track_id)
    if not track:
        raise GameError.not_found(f"track {track_id} not found")
    if name is not None:
        conn.execute("UPDATE soundtrack_tracks SET name=? WHERE id=?",
                     (clean_name(name, track["name"]), track_id))
    if use is not None:
        cleaned = clean_use(use)
        _release_use(conn, cleaned, scenario_id=track["scenario_id"],
                     adventure_id=track["adventure_id"], keep=track_id)
        conn.execute("UPDATE soundtrack_tracks SET use=? WHERE id=?", (cleaned, track_id))
    return get_track(conn, track_id)


def delete_track(conn, track_id: str) -> bool:
    """Tira a faixa da biblioteca. O arquivo sai do disco quando nenhuma outra
    linha o guarda; faixa que uma publicação, um pacote ou outro cenário ainda
    cita fica guardada, solta do cenário (ver app/media_refs.py)."""
    from app import media_refs
    if media_refs.remove(conn, "soundtrack_tracks", track_id) == "missing":
        return False
    media_refs.sweep_detached(conn)
    return True


# ------------------------------------------------------- JSON de mundo: music
def clean_world_music(raw) -> tuple[dict, list[str]]:
    """Normaliza `music` do JSON de mundo. Devolve (limpo, erros)."""
    errors: list[str] = []
    if not isinstance(raw, dict):
        return {}, ["music: objeto {default, character_creation, by_location}"]
    clean: dict = {}
    for key in ("default", "character_creation"):
        if key in raw and raw[key] not in (None, ""):
            if not isinstance(raw[key], str):
                errors.append(f"music.{key}: nome ou id de uma faixa")
            else:
                clean[key] = " ".join(raw[key].split())[:NAME_CHARS]
    places = raw.get("by_location")
    if places is not None:
        if not isinstance(places, dict):
            errors.append("music.by_location: objeto {lugar: faixa}")
        else:
            rows = {}
            for place, track in list(places.items())[:100]:
                if isinstance(place, str) and isinstance(track, str) and place.strip() and track.strip():
                    rows[" ".join(place.split())[:NAME_CHARS]] = " ".join(track.split())[:NAME_CHARS]
                else:
                    errors.append(f"music.by_location.{place}: nome ou id de uma faixa")
            if rows:
                clean["by_location"] = rows
    return clean, errors


# ---------------------------------------------------------------- gatilho
def normalize_effect(raw: dict) -> dict:
    """Efeito `music` de gatilho: fixa uma faixa ou solta a que estava fixa."""
    if raw.get("clear") is True:
        return {"type": "music", "clear": True}
    track = raw.get("track") if isinstance(raw.get("track"), str) else ""
    track = " ".join(track.split())[:NAME_CHARS]
    if not track:
        raise ValueError("music precisa de track (nome ou id da faixa) ou clear: true")
    return {"type": "music", "track": track}


def apply_effect(sim: dict, effect: dict) -> str:
    if effect.get("clear"):
        sim.pop("music", None)
    else:
        sim["music"] = {"track": effect.get("track") or "", "turn": int(sim.get("turn") or 0)}
    return ""


# -------------------------------------------------------- o que toca agora
def tracks_for_adventure(conn, adventure: dict) -> list[dict]:
    """Faixas da campanha primeiro, depois as do mundo de onde ela veio."""
    tracks = list_tracks(conn, adventure_id=adventure["id"])
    if adventure.get("scenario_id"):
        tracks += list_tracks(conn, scenario_id=adventure["scenario_id"])
    return tracks


def _by_reference(tracks: list[dict], reference: str) -> dict | None:
    """Faixa pelo id ou pelo nome; tema embutido devolve {'theme': id}."""
    ref = " ".join(str(reference or "").split())
    if not ref:
        return None
    for track in tracks:
        if track["id"] == ref:
            return {"track": track}
    for track in tracks:
        if _key(track["name"]) == _key(ref):
            return {"track": track}
    if _key(ref) in BUILTIN_THEMES:
        return {"theme": _key(ref)}
    return None


def _by_use(tracks: list[dict], use: str) -> dict | None:
    for track in tracks:
        if track["use"] and _key(track["use"]) == _key(use):
            return {"track": track}
    return None


def scene_state(conn, adventure: dict, username: str = "") -> dict:
    """Fatos da cena que escolhem a música: combate, lugar, criação."""
    from app import world_map
    from app.sim import combat, environment, state as sim_state
    sim = sim_state.load(adventure)
    try:
        card = world_map.current_location(conn, adventure["id"])
    except Exception:
        card = None
    place_kind = environment.place_kind_of(card)[0] if card else "outro"
    actors = sim.get("actors") if isinstance(sim.get("actors"), dict) else {}
    creating = bool(sim.get("pack")) and not isinstance(
        actors.get(sim_state.actor_key(username)), dict) and not sim.get("ended")
    if combat.active_foes(sim):
        use = "combate"
    elif creating:
        use = "criacao"
    elif place_kind == "perigo":
        use = "tensao"
    elif place_kind in _TOWN_KINDS:
        use = "cidade"
    else:
        use = "exploracao"
    fixed = sim.get("music") if isinstance(sim.get("music"), dict) else {}
    world = sim.get("world") if isinstance(sim.get("world"), dict) else {}
    return {
        "use": use, "combat": use == "combate", "creating": creating,
        "location": (card or {}).get("title") or "", "place_kind": place_kind,
        "fixed": str(fixed.get("track") or ""),
        "world_music": world.get("music") if isinstance(world.get("music"), dict) else {},
    }


def pick(tracks: list[dict], scene: dict) -> dict:
    """Escolhe a faixa para a cena. Função pura: `tracks` e `scene` já lidos."""
    music = scene.get("world_music") or {}
    place = scene.get("location") or ""
    by_location = music.get("by_location") if isinstance(music.get("by_location"), dict) else {}

    def place_choice() -> dict | None:
        if not place:
            return None
        found = _by_use(tracks, f"{PLACE_PREFIX}{place}")
        if found:
            return found
        for name, reference in by_location.items():
            if _key(name) == _key(place):
                return _by_reference(tracks, reference)
        return None

    steps = [("gatilho", lambda: _by_reference(tracks, scene.get("fixed") or ""))]
    if scene.get("combat"):
        steps.append(("combate", lambda: _by_use(tracks, "combate") or _by_use(tracks, "tensao")))
    steps.append(("local", place_choice))
    if scene.get("creating"):
        steps.append(("criacao", lambda: _by_use(tracks, "criacao")
                      or _by_reference(tracks, music.get("character_creation") or "")))
    if scene.get("use") in ("tensao", "cidade"):
        steps.append((scene["use"], lambda: _by_use(tracks, scene["use"])))
    steps.append(("exploracao", lambda: _by_use(tracks, "exploracao")))
    steps.append(("padrao", lambda: _by_reference(tracks, music.get("default") or "")))
    for reason, find in steps:
        found = find()
        if found:
            return {"reason": reason, "track": found.get("track"), "theme": found.get("theme")}
    return {"reason": "", "track": None, "theme": None}


def resolve(conn, adventure: dict, username: str = "") -> dict:
    scene = scene_state(conn, adventure, username)
    choice = pick(tracks_for_adventure(conn, adventure), scene)
    return {
        "use": scene["use"], "location": scene["location"], "place_kind": scene["place_kind"],
        "reason": choice["reason"], "theme": choice["theme"],
        "track": public_track(choice["track"]) if choice["track"] else None,
    }
