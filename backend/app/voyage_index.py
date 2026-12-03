"""Índice local da listagem pública de mundos do Voyage: busca e gêneros.

A listagem pública é alfabética, sem busca nem gênero. Este módulo lê as
páginas uma por vez, com pausa, guarda título, sinopse, classificação e link
num arquivo ao lado do banco e responde a busca em cima dele. Os gêneros são
deduzidos do título e da sinopse: o Voyage não os publica.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from app import db, voyage_catalog

log = logging.getLogger("app.voyage_index")

STALE_S = 24 * 3600
RETRY_S = 600          # depois de uma leitura que falhou, espera antes de tentar de novo
PAUSE_S = 0.4          # entre uma página e a seguinte
MAX_PAGES = 400
OTHER = "outros"

# (id, rótulo, palavras). Um mundo pode cair em vários gêneros.
_GENRE_WORDS = (
    ("fantasia", "Fantasia",
     r"fantasy|magic\w*|mage|mages|wizard\w*|sorcer\w*|dragon\w*|elf|elves|elven|dwar(?:f|ves)\w*|"
     r"kingdom\w*|knight\w*|sword\w*|guild\w*|dungeon\w*|orcs?|goblin\w*|fae|fairy|witch\w*|arcane|"
     r"spell\w*|demon\w*|mythic\w*|paladin\w*|necromanc\w*|fantasia|magia|reino"),
    ("ficcao-cientifica", "Ficção científica",
     r"sci-?fi|science fiction|space|starship\w*|spaceship\w*|galax\w*|galactic|alien\w*|planet\w*|"
     r"android\w*|robot\w*|mecha?s?|interstellar|futuristic|space station|colony|colonies|"
     r"time travel\w*|cyborg\w*|ficção científica|espaço"),
    ("cyberpunk", "Cyberpunk",
     r"cyberpunk|neon|megacorp\w*|hacker\w*|netrunner\w*|dystopi\w*|augment\w*|corpo(?:rate)? wars?"),
    ("terror", "Terror",
     r"horror|haunt\w*|ghost\w*|eldritch|lovecraft\w*|nightmare\w*|cult|cults|creepy|vampir\w*|"
     r"werewol\w*|undead|occult|slasher|terror|scp"),
    ("pos-apocaliptico", "Pós-apocalíptico",
     r"apocaly\w*|post-?apoc\w*|wasteland\w*|zombie\w*|fallout|outbreak|survivors|infected|"
     r"end of the world|nuclear winter|apocalipse"),
    ("romance", "Romance",
     r"romance|romantic|love|lover\w*|dating|harem|boyfriend|girlfriend|courtship|regency|"
     r"marriage|betrothed|otome|amor"),
    ("misterio", "Mistério e crime",
     r"myster\w*|detective\w*|murder\w*|noir|investigat\w*|crime|criminal\w*|heist\w*|mafia|"
     r"gangs?|gangster\w*|spy|spies|espionage|thriller|conspirac\w*|mistério"),
    ("historico", "Histórico",
     r"historical|history|ancient|rome|roman|vikings?|samurai|feudal|victorian|regency|"
     r"renaissance|crusade\w*|world war|ww[12i]+|napoleon\w*|pharaoh\w*|medieval|"
     r"1[1-8][0-9]{2}s?|histórico"),
    ("anime", "Anime e isekai",
     r"anime|isekai|reincarnat\w*|shonen|manga|naruto|one piece|pok[eé]mon|ninjas?|shinobi|"
     r"cultivat\w*|xianxia|murim|jujutsu|dragon ball|summoned|bleach|hero academia|waifu"),
    ("super-herois", "Super-heróis",
     r"super-?hero\w*|super hero\w*|marvel|mutants?|superpower\w*|vigilante\w*|supervillain\w*|"
     r"metahuman\w*|dc universe"),
    ("sobrevivencia", "Sobrevivência",
     r"survival|survive\w*|stranded|wilderness|crafting|primal|stone-?age|shipwreck\w*|"
     r"hunger|scaveng\w*|sobrevivência"),
    ("vida", "Vida e simulação",
     r"slice of life|life sim\w*|simulator|simulation|sandbox|free-?roam|open-?world|school|"
     r"college|academy|cozy|farm\w*|business\w*|tycoon|career|everyday|ordinary day"),
    ("guerra", "Guerra e estratégia",
     r"war|wars|warfare|military|soldier\w*|army|armies|battle\w*|mercenar\w*|conquest|"
     r"strateg\w*|commander\w*|warlord\w*|legion\w*|guerra"),
    ("intriga", "Intriga e política",
     r"intrigue\w*|politic\w*|court|throne\w*|nobles?|nobility|dynast\w*|crown|succession|"
     r"emperor\w*|empire\w*|council|rebellion"),
    ("faroeste", "Faroeste",
     r"wild west|western|cowboy\w*|frontier|outlaw\w*|sheriff\w*|gunslinger\w*|saloon"),
    ("piratas", "Piratas e mar",
     r"pirate\w*|naval|sail\w*|seas|high seas|ocean\w*|buccaneer\w*|corsair\w*|kraken"),
    ("comedia", "Comédia",
     r"comedy|comedic|parody|funny|silly|absurd\w*|meme\w*|humor\w*|satir\w*|comédia"),
)
GENRES = tuple(
    (gid, label, re.compile(rf"(?<![\w-])(?:{words})(?![\w-])", re.IGNORECASE))
    for gid, label, words in _GENRE_WORDS
)
GENRE_LABELS = {gid: label for gid, label, _pattern in GENRES} | {OTHER: "Outros"}

_lock = threading.Lock()
_mem: dict = {}


def genres_of(title: str, description: str) -> list[str]:
    text = f"{title}\n{description}"
    found = [gid for gid, _label, pattern in GENRES if pattern.search(text)]
    return found or [OTHER]


def _norm(text: str) -> str:
    flat = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(ch for ch in flat if not unicodedata.combining(ch)).casefold()


def _path() -> Path:
    return Path(db.db_path()).parent / "voyage_index.json"


def _prepare(rows: list[dict]) -> list[dict]:
    """Campos públicos mais o que a busca usa (`_title`, `_text`)."""
    out, seen = [], set()
    for row in rows:
        url = str(row.get("url") or "")
        match = re.search(r"/world/([\w-]+)/", url)
        if not match or url in seen:
            continue
        seen.add(url)
        title = str(row.get("title") or "").strip()
        description = str(row.get("description") or "").strip()
        out.append({
            "id": match.group(1), "title": title, "description": description,
            "rating": str(row.get("rating") or "").strip(), "url": url,
            "genres": genres_of(title, description),
            "_title": _norm(title), "_text": _norm(f"{title}\n{description}"),
        })
    return out


def _state() -> dict:
    """Estado em memória do índice deste banco; lê o arquivo na primeira vez."""
    path = _path()
    with _lock:
        if _mem.get("path") == path:
            return _mem
        _mem.clear()
        _mem.update({"path": path, "worlds": [], "updated_at": None, "building": [],
                     "running": False, "page": 0, "error": "", "tried_at": 0.0})
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            _mem["worlds"] = _prepare(saved["worlds"])
            _mem["updated_at"] = saved.get("updated_at")
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return _mem


def _age_s(stamp: str | None) -> float:
    try:
        seen = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return float("inf")
    return (datetime.now(timezone.utc) - seen).total_seconds()


def build(*, pause: float = PAUSE_S) -> int:
    """Lê a listagem inteira e troca o índice. Devolve quantos mundos entraram.

    Uma página que falha encerra a leitura sem trocar o índice que já existe.
    """
    state = _state()
    with _lock:
        if state["running"]:
            return 0
        state.update({"running": True, "page": 0, "error": "", "building": [],
                      "tried_at": time.monotonic()})
    rows: list[dict] = []
    try:
        for page in range(1, MAX_PAGES + 1):
            with _lock:
                state["page"] = page
            data = voyage_catalog.read_page(page)
            rows.extend(data["worlds"])
            prepared = _prepare(rows)
            with _lock:
                state["building"] = prepared
            if not data.get("next"):
                break
            if pause:
                time.sleep(pause)
        stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        public = [{key: row[key] for key in ("title", "description", "rating", "url")}
                  for row in prepared]
        path = state["path"]
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"updated_at": stamp, "worlds": public}, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, path)
        with _lock:
            state.update({"worlds": prepared, "updated_at": stamp})
        return len(prepared)
    except Exception as exc:  # rede, HTML que mudou, disco: o índice antigo fica
        log.warning("leitura do catálogo do Voyage parou na página %s: %s", state["page"], exc)
        with _lock:
            state["error"] = "Não foi possível ler o catálogo do Voyage agora."
        return 0
    finally:
        with _lock:
            state["running"] = False
            if state["worlds"]:
                state["building"] = []


def ensure_fresh(*, force: bool = False) -> None:
    """Dispara a leitura em segundo plano quando o índice falta ou envelheceu."""
    state = _state()
    with _lock:
        if state["running"]:
            return
        waited = time.monotonic() - state["tried_at"] if state["tried_at"] else float("inf")
        if waited < (60 if force else RETRY_S):
            return
        if not force and state["worlds"] and _age_s(state["updated_at"]) < STALE_S:
            return
    threading.Thread(target=build, name="voyage-index", daemon=True).start()


def search(*, q: str = "", genre: str = "", rating: str = "", described: bool = True,
           sort: str = "", page: int = 1, per_page: int = 24) -> dict:
    """Busca no índice. Sem índice pronto, usa o que a leitura em curso já trouxe."""
    state = _state()
    with _lock:
        worlds = state["worlds"] or state["building"]
        index = {
            "count": len(worlds), "updated_at": state["updated_at"],
            "refreshing": state["running"], "page": state["page"], "error": state["error"],
        }
    tokens = _norm(q).split()
    rating = rating.strip().casefold()

    def score(row: dict) -> int:
        return sum(3 if token in row["_title"] else 1 for token in tokens)

    base = [row for row in worlds
            if (row["description"] or not described)
            and all(token in row["_text"] for token in tokens)]
    by_genre = [row for row in base if not genre or genre in row["genres"]]
    by_rating = [row for row in base if not rating or row["rating"].casefold() == rating]
    found = [row for row in by_genre if not rating or row["rating"].casefold() == rating]
    if tokens and sort != "title":
        found.sort(key=lambda row: (-score(row), row["_title"]))
    else:
        found.sort(key=lambda row: row["_title"])

    genre_counts: dict[str, int] = {}
    for row in by_rating:
        for gid in row["genres"]:
            genre_counts[gid] = genre_counts.get(gid, 0) + 1
    rating_counts: dict[str, int] = {}
    for row in by_genre:
        if row["rating"]:
            rating_counts[row["rating"]] = rating_counts.get(row["rating"], 0) + 1

    pages = max(1, -(-len(found) // per_page))
    page = min(max(1, page), pages)
    shown = found[(page - 1) * per_page: page * per_page]
    return {
        "worlds": [{key: value for key, value in row.items() if not key.startswith("_")}
                   for row in shown],
        "total": len(found), "page": page, "pages": pages,
        "genres": [{"id": gid, "label": GENRE_LABELS[gid], "count": genre_counts[gid]}
                   for gid in GENRE_LABELS if genre_counts.get(gid)],
        "genres_total": len(by_rating),
        "ratings": [{"id": name, "count": count} for name, count in sorted(rating_counts.items())],
        "index": index,
    }
