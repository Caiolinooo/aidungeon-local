"""Camada de dados — SQLite (stdlib sqlite3) em data/aidungeon.db.

- Aplica `backend/schema.sql` (PLANO.md §4.1) na primeira execução.
- `row_factory = sqlite3.Row` e helpers de serialização que convertem:
  - `tags`/`triggers` (TEXT JSON no banco) → arrays;
  - booleans (INTEGER 0/1) → `true/false`.
- Caminho do banco: env `AIDUNGEON_DB_PATH` (testes) ou `<repo>/data/aidungeon.db`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = Path(__file__).resolve().parents[1] / "schema.sql"
MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "migrations"
DEFAULT_DB_PATH = REPO_ROOT / "data" / "aidungeon.db"

PLAYER_TYPES = ("do", "say", "story")
ACTION_TYPES = ("start", "continue", "do", "say", "story", "see")


# --------------------------------------------------------------------- base
def db_path() -> str:
    return os.environ.get("AIDUNGEON_DB_PATH") or str(DEFAULT_DB_PATH)


def utcnow() -> str:
    """ISO-8601 UTC com milissegundos (mesmo estilo do backup: '...Z')."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id() -> str:
    return uuid.uuid4().hex


def connect() -> sqlite3.Connection:
    path = db_path()
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    """Contexto de escrita/leitura: commit no sucesso, rollback na exceção.

    Fatos gravados com events.record são entregues ao SSE somente depois do
    commit; uma exceção também descarta as publicações pendentes.
    """
    conn = connect()
    from app import events
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        events.rolled_back(conn)
        raise
    else:
        events.committed(conn)
    finally:
        events.rolled_back(conn)
        conn.close()


# ------------------------------------------------------------- migrations
def _migration_files() -> list[tuple[int, Path]]:
    """Arquivos backend/migrations/00X_*.sql ordenados pelo número X."""
    out: list[tuple[int, Path]] = []
    if MIGRATIONS_DIR.is_dir():
        for path in MIGRATIONS_DIR.glob("*.sql"):
            match = re.match(r"(\d+)_.*\.sql$", path.name)
            if match:
                out.append((int(match.group(1)), path))
    return sorted(out)


def _apply_migration(conn: sqlite3.Connection, path: Path) -> None:
    """Aplica um arquivo de migração statement a statement.

    `ALTER TABLE ... ADD COLUMN` não tem IF NOT EXISTS no SQLite: statements
    desse tipo são pulados quando a coluna já existe (pragma table_info).
    Linhas de comentário `--` são removidas antes do split por ';'.
    """
    sql = path.read_text(encoding="utf-8")
    sql = "\n".join(line for line in sql.splitlines()
                    if not line.strip().startswith("--"))
    for stmt in sql.split(";"):
        stmt = stmt.strip()
        if not stmt:
            continue
        match = re.search(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)",
                          stmt, re.IGNORECASE)
        if match:
            table, column = match.group(1), match.group(2)
            cols = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
            if column in cols:
                continue
        conn.execute(stmt)


def _mark_applied(conn: sqlite3.Connection, numbers: list[int]) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations("
                 "number INTEGER PRIMARY KEY, applied_at TEXT)")
    conn.executemany("INSERT OR IGNORE INTO schema_migrations(number, applied_at)"
                     " VALUES(?, ?)", [(number, utcnow()) for number in numbers])


def _applied_migrations(conn: sqlite3.Connection, migrations: list[tuple[int, Path]]) -> set[int]:
    """Números já aplicados. Banco de antes da tabela ganha os números até o
    user_version, menos a faixa 010–019: o runner antigo aplicava em sequência
    e essa faixa (Kimi) só nasceu depois da 020, então nunca rodou."""
    exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchone()
    if not exists:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        _mark_applied(conn, [number for number, _ in migrations
                             if number <= version and not 10 <= number <= 19])
    return {row[0] for row in conn.execute("SELECT number FROM schema_migrations")}


def init_db() -> None:
    """Aplica schema.sql na primeira execução (idempotente — schema é contrato,
    sem IF NOT EXISTS, então verificamos se já foi aplicado) e depois roda as
    migrations: cada 0XX_*.sql roda uma vez, em ordem, registrada pelo número
    em `schema_migrations` — uma 010 nova entra mesmo num banco que já passou
    da 020. Bancos frescos já recebem tudo pelo schema.sql e só registram os
    números. user_version fica com o maior número aplicado.

    Os triggers de publications e mods não cabem no runner (ele parte o arquivo
    em ';'). São instalados aqui, depois das migrations, em banco novo e já
    existente. Não recriam linhas."""
    with connect() as conn:
        applied = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='scenarios'"
        ).fetchone()
        migrations = _migration_files()
        latest = migrations[-1][0] if migrations else 0
        if not applied:
            conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
            _mark_applied(conn, [number for number, _ in migrations])
            conn.execute(f"PRAGMA user_version = {latest}")
        else:
            done = _applied_migrations(conn, migrations)
            for number, path in migrations:
                if number not in done:
                    _apply_migration(conn, path)
                    _mark_applied(conn, [number])
            version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            if latest > version:
                conn.execute(f"PRAGMA user_version = {latest}")
        _backfill_story_starts(conn)
        from app import mods, publications
        publications.ensure_schema(conn)
        mods.install_version_guards(conn)


# ----------------------------------------------------------- serialização
def _loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (list, dict)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any, default: Any) -> str:
    if value is None:
        value = default
    return json.dumps(value, ensure_ascii=False)


_MAX_STORY_STARTS = 30
_MAX_START_TITLE = 200
_MAX_START_TEXT = 50000
_MAX_START_ID = 80
_DEFAULT_START_TITLE = "Abertura"


def _parse_story_starts(raw: Any) -> list[dict]:
    data = _loads(raw, [])
    if not isinstance(data, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for item in data:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        text = str(item.get("text") or "").strip()
        sid = str(item.get("id") or "").strip()
        if not title or not text or not sid or sid in seen:
            continue
        if len(title) > _MAX_START_TITLE or len(text) > _MAX_START_TEXT or len(sid) > _MAX_START_ID:
            continue
        seen.add(sid)
        out.append({"id": sid, "title": title, "text": text})
    return out


def _normalize_story_starts(story_starts: list | None, opening_text: str) -> tuple[list[dict], str]:
    """Lista explícita vence. Lista vazia com opening vira o início padrão.
    None recria o padrão a partir de opening_text (cenário legado)."""
    if story_starts is None:
        text = str(opening_text or "").strip()
        if not text:
            return [], str(opening_text or "")
        return [{"id": new_id(), "title": _DEFAULT_START_TITLE, "text": text}], text
    if not isinstance(story_starts, list):
        raise ValueError("Os começos da história devem vir em uma lista.")
    if len(story_starts) > _MAX_STORY_STARTS:
        raise ValueError("Começos da história demais.")
    cleaned: list[dict] = []
    seen: set[str] = set()
    for item in story_starts:
        if not isinstance(item, dict):
            raise ValueError("Cada começo da história deve ser um objeto.")
        title = str(item.get("title") or "").strip()
        text = str(item.get("text") or "").strip()
        sid = str(item.get("id") or "").strip() or new_id()
        if not title or not text:
            raise ValueError("O começo da história precisa de título e texto.")
        if len(title) > _MAX_START_TITLE or len(text) > _MAX_START_TEXT or len(sid) > _MAX_START_ID:
            raise ValueError("O começo da história é longo demais.")
        if sid in seen:
            raise ValueError("Começo da história com id repetido.")
        seen.add(sid)
        cleaned.append({"id": sid, "title": title, "text": text})
    if cleaned:
        return cleaned, cleaned[0]["text"]
    text = str(opening_text or "").strip()
    if text:
        return [{"id": new_id(), "title": _DEFAULT_START_TITLE, "text": text}], text
    return [], ""


def _with_legacy_start(conn: sqlite3.Connection, data: dict) -> dict:
    """Cenário antigo sem inícios ganha um padrão persistido a partir de opening_text."""
    if data.get("story_starts"):
        return data
    text = str(data.get("opening_text") or "").strip()
    if not text:
        return data
    start = {"id": new_id(), "title": _DEFAULT_START_TITLE, "text": text}
    conn.execute(
        "UPDATE scenarios SET story_starts=?, opening_text=? "
        "WHERE id=? AND (story_starts IS NULL OR story_starts='' OR story_starts='[]')",
        (_dumps([start], []), text, data["id"]),
    )
    row = conn.execute(
        "SELECT story_starts FROM scenarios WHERE id=?", (data["id"],),
    ).fetchone()
    parsed = _parse_story_starts(row["story_starts"]) if row else []
    data["story_starts"] = parsed or [start]
    data["opening_text"] = data["story_starts"][0]["text"]
    return data


def _backfill_story_starts(conn: sqlite3.Connection) -> None:
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(scenarios)")]
    if "story_starts" not in cols:
        conn.execute("ALTER TABLE scenarios ADD COLUMN story_starts TEXT DEFAULT '[]'")
    rows = conn.execute(
        "SELECT id FROM scenarios "
        "WHERE story_starts IS NULL OR story_starts='' OR story_starts='[]'"
    ).fetchall()
    for row in rows:
        full = conn.execute("SELECT * FROM scenarios WHERE id=?", (row["id"],)).fetchone()
        if full:
            _with_legacy_start(conn, scenario_to_dict(full))


def resolve_start_text(scenario: dict, start_id: str | None) -> str:
    """Texto exato do início escolhido. Sem id, usa o padrão (primeiro)."""
    starts = scenario.get("story_starts") or []
    if not isinstance(starts, list):
        starts = []
    wanted = str(start_id or "").strip()
    if wanted:
        for start in starts:
            if isinstance(start, dict) and start.get("id") == wanted:
                return str(start.get("text") or "")
        raise ValueError("Começo da história não encontrado.")
    if starts and isinstance(starts[0], dict):
        return str(starts[0].get("text") or "")
    return str(scenario.get("opening_text") or "")


def scenario_to_dict(row: sqlite3.Row) -> dict:
    keys = row.keys() if hasattr(row, "keys") else ()
    data = {
        "id": row["id"],
        "title": row["title"],
        "description": row["description"] or "",
        "ai_instructions": row["ai_instructions"] or "",
        "plot_essentials": row["plot_essentials"] or "",
        "authors_note": row["authors_note"] or "",
        "opening_text": row["opening_text"] or "",
        "story_starts": _parse_story_starts(row["story_starts"]) if "story_starts" in keys else [],
        "image_style": (row["image_style"] if "image_style" in keys else "") or "",
        "tags": _loads(row["tags"], []),
        "story_cards": _loads(row["story_cards"], []),
        "character_rules": (row["character_rules"] if "character_rules" in keys else "") or "",
        "world_config": _loads(row["world_config"], {}) if "world_config" in keys else {},
        "third_person": bool(row["third_person"]),
        "owner": (row["owner"] if "owner" in keys else "") or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if "parent_publication_id" in keys:
        data["parent_publication_id"] = row["parent_publication_id"] or None
    if "parent_version" in keys:
        version = row["parent_version"]
        data["parent_version"] = int(version) if version is not None else None
    if "cover_image" in keys:
        data["cover_image"] = row["cover_image"] or ""
    return data


def adventure_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "scenario_id": row["scenario_id"],
        "title": row["title"],
        "description": row["description"] or "",
        "ai_instructions": row["ai_instructions"] or "",
        "plot_essentials": row["plot_essentials"] or "",
        "authors_note": row["authors_note"] or "",
        "story_summary": row["story_summary"] or "",
        "image_style": row["image_style"] or "",
        # v0.7.0 — controles dinâmicos: manifesto gerado pela IA + estado dos
        # widgets ('' no banco → None/{} na API).
        "ui_profile": _loads(row["ui_profile"], None) if row["ui_profile"] else None,
        "ui_state": _loads(row["ui_state"], {}) if row["ui_state"] else {},
        "tags": _loads(row["tags"], []),
        "third_person": bool(row["third_person"]),
        "source": row["source"] or "new",
        "owner": (row["owner"] if "owner" in row.keys() else "") or "",
        "turn_mode": bool(row["turn_mode"]) if "turn_mode" in row.keys() else False,
        "turn_user": (row["turn_user"] if "turn_user" in row.keys() else "") or "",
        "dm_mode": bool(row["dm_mode"]) if "dm_mode" in row.keys() else False,
        "character_rules": (row["character_rules"] if "character_rules" in row.keys() else "") or "",
        "publication_id": (row["publication_id"] if "publication_id" in row.keys() else None) or None,
        "publication_version": (int(row["publication_version"]) if "publication_version" in row.keys() and row["publication_version"] is not None else None),
        "life_day": int(row["life_day"]) if "life_day" in row.keys() and row["life_day"] is not None else 0,
        "life_tick_seq": int(row["life_tick_seq"]) if "life_tick_seq" in row.keys() and row["life_tick_seq"] is not None else 0,
        "sim_state": _sim_state(row),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _sim_state(row: sqlite3.Row) -> dict:
    if "sim_state" not in row.keys():
        return {}
    parsed = _loads(row["sim_state"], {})
    return parsed if isinstance(parsed, dict) else {}


def set_sim_state(conn: sqlite3.Connection, adventure_id: str, state: dict) -> None:
    conn.execute(
        "UPDATE adventures SET sim_state=?, updated_at=? WHERE id=?",
        (_dumps(state if isinstance(state, dict) else {}, {}), utcnow(), adventure_id),
    )


def set_action_rules(conn: sqlite3.Connection, action_id: int, payload: dict) -> None:
    conn.execute(
        "UPDATE actions SET rules_json=? WHERE id=?",
        (_dumps(payload if isinstance(payload, dict) else {}, {}), action_id),
    )


def merge_action_rules(conn: sqlite3.Connection, action_id: int, extra: dict) -> None:
    """Soma chaves em rules_json sem apagar before/cards/resolution (o undo lê before)."""
    payload = get_action_rules(conn, action_id)
    if not isinstance(payload, dict):
        payload = {}
    payload.update(extra or {})
    set_action_rules(conn, action_id, payload)


def clear_action_rules(conn: sqlite3.Connection, action_id: int) -> None:
    conn.execute("UPDATE actions SET rules_json='' WHERE id=?", (action_id,))


def get_action_rules(conn: sqlite3.Connection, action_id: int) -> dict | None:
    row = conn.execute("SELECT rules_json FROM actions WHERE id=?", (action_id,)).fetchone()
    if row is None or "rules_json" not in row.keys():
        return None
    payload = _loads(row["rules_json"], None)
    if not isinstance(payload, dict) or not payload:
        return None
    return payload


def _action_quality_flags(row: sqlite3.Row) -> list:
    if "rules_json" not in row.keys():
        return []
    payload = _loads(row["rules_json"], None)
    if not isinstance(payload, dict):
        return []
    flags = payload.get("quality_flags")
    return list(flags) if isinstance(flags, list) else []


def _action_resolution(row: sqlite3.Row) -> dict | None:
    """Só o desfecho. `before` fica no banco para o undo e não sai na API."""
    if "rules_json" not in row.keys():
        return None
    payload = _loads(row["rules_json"], None)
    if not isinstance(payload, dict):
        return None
    resolution = payload.get("resolution")
    if not isinstance(resolution, dict) or not resolution:
        return None
    # `block` é texto do narrador (beats de evento, segredo sendo revelado):
    # fica no banco para o retry e não vai para quem lê o histórico.
    public = {key: value for key, value in resolution.items() if key != "block"}
    if "effects" not in public:
        # Turnos de antes dos efeitos: recalcula das fotos, que continuam fora da API.
        before, after = payload.get("before"), payload.get("after")
        if isinstance(before, dict) and isinstance(after, dict):
            from app.sim import effects
            try:
                key = payload.get("actor_key") or ""
                if not key and "actor" in row.keys():
                    # Multijogador: quem agiu, não "o único actor que mudou".
                    from app.sim import state as sim_state
                    own = sim_state.actor_key(row["actor"] or "")
                    key = own if own in (after.get("actors") or {}) else ""
                key = key or effects.actor_key_of(before, after)
                rows = effects.compute(before, after, key)
                if not isinstance(after.get("world"), dict):
                    # A foto antiga não guarda o mundo: nomes de estágio próprios se perderam.
                    for item in rows:
                        if item.get("kind") == "faction":
                            item.pop("detail", None)
                public["effects"] = rows
                public["outcome"] = effects.decorate_outcome(public.get("outcome"))
                if "turn" not in public and after.get("turn") is not None:
                    public["turn"] = int(after.get("turn") or 0)
            except Exception:  # foto antiga com formato inesperado: segue sem efeitos
                logging.getLogger(__name__).warning("efeitos do histórico falharam", exc_info=True)
    return public

def _action_adjudication(row: sqlite3.Row) -> dict | None:
    """Resultado público do turno; snapshots privados continuam fora da API."""
    if "rules_json" not in row.keys():
        return None
    payload = _loads(row["rules_json"], None)
    if not isinstance(payload, dict):
        return None
    adjudication = payload.get("adjudication")
    return adjudication if isinstance(adjudication, dict) and adjudication else None



def action_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "adventure_id": row["adventure_id"],
        "seq": row["seq"],
        "type": row["type"],
        "text": row["text"],
        "created_at": row["created_at"],
        "edited_at": row["edited_at"],
        "actor": (row["actor"] if "actor" in row.keys() else "") or "",
        "adjudication": _action_adjudication(row),
        "rules": _action_resolution(row),
        "quality_flags": _action_quality_flags(row),
        # imagem vinculada (actions type=see) — preenchido por list/get_action
        "image": None,
    }


def card_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "adventure_id": row["adventure_id"],
        "title": row["title"] or "",
        "type": row["type"] or "other",
        "triggers": _loads(row["triggers"], []),
        "entry": row["entry"] or "",
        "pinned": bool(row["pinned"]),
        "use_for_character_creation": bool(row["use_for_character_creation"]),
        # v0.3.0: assets do NPC
        "portrait_image_id": row["portrait_image_id"],
        "portrait_anchor_id": row["portrait_anchor_id"],
        "portrait_prompt": row["portrait_prompt"] or "",
        "voice": row["voice"] or "",
        "world_voice_id": (row["world_voice_id"] if "world_voice_id" in row.keys() else "") or "",
        "vrm_id": row["vrm_id"] or "",
        # v0.5.0: ficha estruturada do NPC (JSON ou '')
        "sheet": row["sheet"] or "",
        "player_username": (row["player_username"] if "player_username" in row.keys() else "") or "",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def attach_portrait(conn: sqlite3.Connection, card: dict) -> dict:
    """Embute card['portrait'] = image_ref do retrato atual (None se ausente)."""
    card["portrait"] = None
    if card.get("portrait_image_id"):
        card["portrait"] = image_ref(get_image(conn, card["portrait_image_id"]))
    return card


def memory_to_dict(row: sqlite3.Row, include_vector: bool = False, *,
                   include_embedding: bool = False) -> dict:
    inc = include_vector or include_embedding
    d = {
        "id": row["id"],
        "adventure_id": row["adventure_id"],
        "text": row["text"],
        "seq_start": row["seq_start"],
        "seq_end": row["seq_end"],
        "created_at": row["created_at"],
    }
    if inc:
        keys = row.keys() if hasattr(row, "keys") else ()
        d["embedding"] = row["embedding"] if "embedding" in keys else None
        d["embedding_model"] = row["embedding_model"] if "embedding_model" in keys else None
        d["embedding_dim"] = row["embedding_dim"] if "embedding_dim" in keys else None
    return d


# --------------------------------------------------------------- scenarios
def insert_scenario(conn: sqlite3.Connection, *, title: str, description: str = "",
                    ai_instructions: str = "", plot_essentials: str = "",
                    authors_note: str = "", opening_text: str = "",
                    story_starts: list | None = None,
                    image_style: str = "",
                    tags: list | None = None, story_cards: list | None = None,
                    third_person: bool = False, owner: str = "",
                    created_at: str | None = None, updated_at: str | None = None) -> dict:
    now = utcnow()
    sid = new_id()
    starts, opening_text = _normalize_story_starts(story_starts, opening_text)
    conn.execute(
        "INSERT INTO scenarios(id, title, description, ai_instructions, plot_essentials,"
        " authors_note, opening_text, image_style, tags, story_cards, story_starts,"
        " third_person, owner, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (sid, title, description, ai_instructions, plot_essentials, authors_note,
         opening_text, image_style, _dumps(tags, []), _dumps(story_cards, []),
         _dumps(starts, []), int(third_person),
         owner or "", created_at or now, updated_at or now),
    )
    return scenario_to_dict(conn.execute("SELECT * FROM scenarios WHERE id=?", (sid,)).fetchone())


def set_scenario_world(conn: sqlite3.Connection, scenario_id: str, config: dict) -> dict | None:
    """Grava o JSON de mundo já validado (sim.world.validate)."""
    conn.execute(
        "UPDATE scenarios SET world_config=?, updated_at=? WHERE id=?",
        (_dumps(config, {}), utcnow(), scenario_id),
    )
    return get_scenario(conn, scenario_id)


def get_scenario(conn: sqlite3.Connection, scenario_id: str, *,
                 include_deleted: bool = False) -> dict | None:
    row = conn.execute("SELECT * FROM scenarios WHERE id=?", (scenario_id,)).fetchone()
    if not row or (not include_deleted and _in_trash(row)):
        # Na lixeira (scenario_store): só some de vez depois de 30 dias.
        return None
    return _with_legacy_start(conn, scenario_to_dict(row))


def _in_trash(row: sqlite3.Row) -> bool:
    return "deleted_at" in row.keys() and bool(row["deleted_at"])


def list_scenarios(conn: sqlite3.Connection, tag: str | None = None,
                   q: str | None = None) -> list[dict]:
    rows = conn.execute("SELECT * FROM scenarios ORDER BY created_at DESC").fetchall()
    out = [_with_legacy_start(conn, scenario_to_dict(r)) for r in rows if not _in_trash(r)]
    if tag:
        out = [s for s in out if tag in s["tags"]]
    if q:
        needle = q.casefold()
        out = [s for s in out if needle in s["title"].casefold()
               or needle in s["description"].casefold()]
    return out


def update_scenario(conn: sqlite3.Connection, scenario_id: str, **fields: Any) -> dict | None:
    """Edita um scenario existente (campos omitidos/None permanecem)."""
    current = get_scenario(conn, scenario_id)
    if not current:
        return None
    if "story_starts" in fields and fields.get("story_starts") is not None:
        hint = fields["opening_text"] if fields.get("opening_text") is not None else ""
        starts, opening = _normalize_story_starts(fields["story_starts"], hint or "")
    elif fields.get("opening_text") is not None:
        new_opening = str(fields["opening_text"] or "")
        if current["story_starts"]:
            if not new_opening.strip():
                raise ValueError("O começo da história precisa de título e texto.")
            starts = [dict(item) for item in current["story_starts"]]
            starts[0]["text"] = new_opening.strip()
            opening = starts[0]["text"]
        else:
            starts, opening = _normalize_story_starts(None, new_opening)
    else:
        starts = current["story_starts"]
        opening = current["opening_text"]
    merged = {
        "title": current["title"] if fields.get("title") is None else fields["title"],
        "description": current["description"] if fields.get("description") is None else fields["description"],
        "ai_instructions": current["ai_instructions"] if fields.get("ai_instructions") is None else fields["ai_instructions"],
        "plot_essentials": current["plot_essentials"] if fields.get("plot_essentials") is None else fields["plot_essentials"],
        "authors_note": current["authors_note"] if fields.get("authors_note") is None else fields["authors_note"],
        "opening_text": opening,
        "story_starts": starts,
        "image_style": current["image_style"] if fields.get("image_style") is None else fields["image_style"],
        "tags": current["tags"] if fields.get("tags") is None else fields["tags"],
        "story_cards": current["story_cards"] if fields.get("story_cards") is None else fields["story_cards"],
        "third_person": current["third_person"] if fields.get("third_person") is None else bool(fields["third_person"]),
    }
    conn.execute(
        "UPDATE scenarios SET title=?, description=?, ai_instructions=?, plot_essentials=?,"
        " authors_note=?, opening_text=?, image_style=?, tags=?, story_cards=?, story_starts=?,"
        " third_person=?, updated_at=? WHERE id=?",
        (
            merged["title"], merged["description"], merged["ai_instructions"],
            merged["plot_essentials"], merged["authors_note"], merged["opening_text"],
            merged["image_style"], _dumps(merged["tags"], []),
            _dumps(merged["story_cards"], []), _dumps(merged["story_starts"], []),
            int(merged["third_person"]),
            utcnow(), scenario_id,
        ),
    )
    return get_scenario(conn, scenario_id)


def delete_scenario(conn: sqlite3.Connection, scenario_id: str) -> bool:
    """Remove o scenario e desvincula aventuras existentes (SET scenario_id=NULL)."""
    conn.execute("UPDATE adventures SET scenario_id=NULL WHERE scenario_id=?", (scenario_id,))
    cur = conn.execute("DELETE FROM scenarios WHERE id=?", (scenario_id,))
    return cur.rowcount > 0


# ---------------------------------------------------------------- rulesets
def ruleset_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"] or "",
        "rules": row["rules"] or "",
        "builtin": bool(row["builtin"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def insert_ruleset(conn: sqlite3.Connection, *, name: str, rules: str,
                   description: str = "", builtin: bool = False,
                   ruleset_id: str | None = None) -> dict:
    now = utcnow()
    rid = ruleset_id or new_id()
    conn.execute(
        "INSERT INTO rulesets(id, name, description, rules, builtin, created_at, updated_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (rid, name, description or "", rules, int(bool(builtin)), now, now),
    )
    row = conn.execute("SELECT * FROM rulesets WHERE id=?", (rid,)).fetchone()
    return ruleset_to_dict(row)


def list_rulesets(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM rulesets ORDER BY name COLLATE NOCASE"
    ).fetchall()
    return [ruleset_to_dict(row) for row in rows]


def get_ruleset(conn: sqlite3.Connection, ruleset_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM rulesets WHERE id=?", (ruleset_id,)).fetchone()
    return ruleset_to_dict(row) if row else None


_RULESET_PATCH_FIELDS = ("name", "description", "rules")


def update_ruleset(conn: sqlite3.Connection, ruleset_id: str, **fields: Any) -> dict | None:
    """Edita nome, descrição ou regras. None = não altera. Builtin permanece."""
    if get_ruleset(conn, ruleset_id) is None:
        return None
    sets: list[str] = []
    params: list[Any] = []
    for key in _RULESET_PATCH_FIELDS:
        if key not in fields or fields[key] is None:
            continue
        sets.append(f"{key}=?")
        params.append(fields[key])
    if not sets:
        return get_ruleset(conn, ruleset_id)
    sets.append("updated_at=?")
    params.append(utcnow())
    params.append(ruleset_id)
    conn.execute(f"UPDATE rulesets SET {', '.join(sets)} WHERE id=?", params)
    return get_ruleset(conn, ruleset_id)


def delete_ruleset(conn: sqlite3.Connection, ruleset_id: str) -> bool:
    """Apaga o ruleset. Builtin também pode — cópias já aplicadas são independentes."""
    cur = conn.execute("DELETE FROM rulesets WHERE id=?", (ruleset_id,))
    return cur.rowcount > 0


# -------------------------------------------------------------- adventures
def insert_adventure(conn: sqlite3.Connection, *, title: str, scenario_id: str | None = None,
                     description: str = "", ai_instructions: str = "",
                     plot_essentials: str = "", authors_note: str = "",
                     story_summary: str = "", image_style: str = "",
                     tags: list | None = None,
                     third_person: bool = False, source: str = "new",
                     owner: str = "", character_rules: str = "",
                     publication_id: str | None = None, publication_version: int | None = None,
                     created_at: str | None = None, updated_at: str | None = None) -> dict:
    now = utcnow()
    aid = new_id()
    conn.execute(
        "INSERT INTO adventures(id, scenario_id, title, description, ai_instructions,"
        " plot_essentials, authors_note, story_summary, image_style, tags, third_person,"
        " source, owner, character_rules, publication_id, publication_version,"
        " created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (aid, scenario_id, title, description, ai_instructions, plot_essentials,
         authors_note, story_summary, image_style, _dumps(tags, []), int(third_person),
         source, owner or "", character_rules or "", publication_id or None,
         publication_version, created_at or now, updated_at or now),
    )
    return adventure_to_dict(conn.execute("SELECT * FROM adventures WHERE id=?", (aid,)).fetchone())


def get_adventure(conn: sqlite3.Connection, adventure_id: str, *,
                  include_deleted: bool = False) -> dict | None:
    """Aventura na lixeira (deleted_at) não existe para o jogo: só app.trash a lê."""
    row = conn.execute("SELECT * FROM adventures WHERE id=?", (adventure_id,)).fetchone()
    if row is not None and not include_deleted and row["deleted_at"]:
        return None
    return adventure_to_dict(row) if row else None


def touch_adventure(conn: sqlite3.Connection, adventure_id: str) -> None:
    conn.execute("UPDATE adventures SET updated_at=? WHERE id=?", (utcnow(), adventure_id))


_ADVENTURE_PATCH_FIELDS = (
    "title", "description", "tags", "ai_instructions", "plot_essentials",
    "authors_note", "story_summary", "image_style", "third_person",
    "character_rules",
)


def update_adventure(conn: sqlite3.Connection, adventure_id: str, **fields: Any) -> dict | None:
    """Edita metadados e configurações da aventura. None = não altera.

    O UPDATE lista só as colunas passadas com valor não-None. Um PATCH só com
    `title` não regrava `story_summary` lido no início — o summarizer pode
    tê-lo gravado nesse meio tempo. Quem passa o objeto inteiro continua
    atualizando cada campo enviado.
    """
    current = get_adventure(conn, adventure_id)
    if not current:
        return None
    sets: list[str] = []
    params: list[Any] = []
    for key in _ADVENTURE_PATCH_FIELDS:
        if key not in fields or fields[key] is None:
            continue
        value = fields[key]
        if key == "tags":
            value = _dumps(value, [])
        elif key == "third_person":
            value = int(bool(value))
        sets.append(f"{key}=?")
        params.append(value)
    if not sets:
        return current
    sets.append("updated_at=?")
    params.append(utcnow())
    params.append(adventure_id)
    conn.execute(
        f"UPDATE adventures SET {', '.join(sets)} WHERE id=?",
        params,
    )
    return get_adventure(conn, adventure_id)


def delete_adventure(conn: sqlite3.Connection, adventure_id: str) -> bool:
    """Remove a aventura e todos os dependentes (schema não tem ON DELETE CASCADE)."""
    from app import community
    community.freeze_play(conn, adventure_id)  # a partida do catálogo guarda os números
    for table in ("pending_intents", "jobs", "images", "memories", "npc_memories",
                  "story_cards", "actions", "adventure_shares", "turn_canon"):
        conn.execute(f"DELETE FROM {table} WHERE adventure_id=?", (adventure_id,))
    cur = conn.execute("DELETE FROM adventures WHERE id=?", (adventure_id,))
    return cur.rowcount > 0


def list_shares(conn: sqlite3.Connection, adventure_id: str) -> list[str]:
    """Usernames com acesso compartilhado, na ordem de entrada."""
    rows = conn.execute(
        "SELECT username FROM adventure_shares WHERE adventure_id=?"
        " ORDER BY created_at, username",
        (adventure_id,),
    ).fetchall()
    return [row["username"] for row in rows]


def adventure_participants(conn: sqlite3.Connection, adv: dict | None) -> list[str]:
    """Dono primeiro, depois os shares. Dono vazio (legado) → só os shares."""
    if not adv:
        return []
    owner = adv.get("owner") or ""
    shares = [name for name in list_shares(conn, adv["id"]) if name != owner]
    if not owner:
        return shares
    return [owner, *shares]


def share_adventure(conn: sqlite3.Connection, adventure_id: str, username: str) -> list[str]:
    """Inclui o jogador. Não é idempotente: username repetido levanta IntegrityError."""
    conn.execute(
        "INSERT INTO adventure_shares(adventure_id, username, created_at) VALUES(?,?,?)",
        (adventure_id, username, utcnow()),
    )
    return adventure_participants(conn, get_adventure(conn, adventure_id))


def unshare_adventure(conn: sqlite3.Connection, adventure_id: str, username: str) -> list[str]:
    """Tira o jogador. Se a vez era dele, a vez volta para o dono."""
    conn.execute(
        "DELETE FROM adventure_shares WHERE adventure_id=? AND username=?",
        (adventure_id, username),
    )
    adv = get_adventure(conn, adventure_id)
    if adv and (adv.get("turn_user") or "") == username:
        conn.execute(
            "UPDATE adventures SET turn_user=? WHERE id=?",
            (adv.get("owner") or "", adventure_id),
        )
        adv = get_adventure(conn, adventure_id)
    return adventure_participants(conn, adv)


def is_adventure_owner(adv: dict | None, username: str) -> bool:
    """Dono, admin, ou aventura legada sem dono. Share não entra."""
    if not adv or not username:
        return False
    if adv.get("source") == "character_studio":
        return username == adv.get("owner")
    from app.users import is_admin
    if is_admin(username):
        return True
    owner = adv.get("owner") or ""
    return owner in ("", username)


def can_access_adventure(conn: sqlite3.Connection, adv: dict | None, username: str) -> bool:
    """Admin, dono (ou legado sem dono), ou alguém na lista de shares."""
    if not adv or not username:
        return False
    if adv.get("source") == "character_studio":
        return username == adv.get("owner")
    from app.users import is_admin
    if is_admin(username):
        return True
    owner = adv.get("owner") or ""
    if owner in ("", username):
        return True
    return username in list_shares(conn, adv["id"])


def set_dm_mode(conn: sqlite3.Connection, adventure_id: str, enabled: bool) -> None:
    """Liga ou desliga a fila do mestre. Não mexe na roda de turnos."""
    conn.execute(
        "UPDATE adventures SET dm_mode=? WHERE id=?",
        (1 if enabled else 0, adventure_id),
    )


def set_turn_mode(conn: sqlite3.Connection, adventure_id: str, enabled: bool,
                  current_owner: str) -> None:
    """Liga ou desliga o turno. Ao ligar, a vez é do dono (ou do primeiro share)."""
    if not enabled:
        conn.execute("UPDATE adventures SET turn_mode=0 WHERE id=?", (adventure_id,))
        return
    owner = current_owner or ""
    if owner:
        turn_user = owner
    else:
        shares = list_shares(conn, adventure_id)
        turn_user = shares[0] if shares else ""
    conn.execute(
        "UPDATE adventures SET turn_mode=1, turn_user=? WHERE id=?",
        (turn_user, adventure_id),
    )


def player_character(conn: sqlite3.Connection, adventure_id: str,
                     username: str) -> dict | None:
    """Story card do personagem deste jogador (player_username), ou None."""
    if not username:
        return None
    row = conn.execute(
        "SELECT * FROM story_cards WHERE adventure_id=? AND player_username=?"
        " ORDER BY updated_at DESC LIMIT 1",
        (adventure_id, username),
    ).fetchone()
    return card_to_dict(row) if row else None


def list_player_characters(conn: sqlite3.Connection, adventure_id: str) -> list[dict]:
    """Cards com dono de jogador, um por username (o mais recente)."""
    rows = conn.execute(
        "SELECT * FROM story_cards WHERE adventure_id=? AND player_username!=''"
        " ORDER BY player_username COLLATE NOCASE, updated_at DESC",
        (adventure_id,),
    ).fetchall()
    seen: set[str] = set()
    out: list[dict] = []
    for row in rows:
        card = card_to_dict(row)
        name = card["player_username"]
        if name in seen:
            continue
        seen.add(name)
        out.append(card)
    return out


def _merge_player_sheet(current_raw: str, incoming_raw: str) -> str:
    """Preserva corpo/expressão/retrato quando o formulário não os reenvia."""
    try:
        current = json.loads(current_raw) if current_raw else {}
    except (TypeError, ValueError):
        current = {}
    try:
        incoming = json.loads(incoming_raw) if incoming_raw else {}
    except (TypeError, ValueError):
        incoming = {}
    if not isinstance(current, dict):
        current = {}
    if not isinstance(incoming, dict):
        incoming = {}
    for key in ("body_state", "expression", "current_outfit", "portrait_state_key",
                "portrait_job_id", "portrait_prompt", "portrait_history", "portrait_own"):
        if key not in incoming and key in current:
            incoming[key] = current[key]
    return _dumps(incoming, {})


def upsert_player_character(conn: sqlite3.Connection, adventure_id: str, username: str,
                            *, title: str, sheet: str, entry: str = "",
                            portrait_prompt: str | None = None) -> dict:
    """Cria ou atualiza o card do jogador. Id e retrato já gravados ficam."""
    current = player_character(conn, adventure_id, username)
    if current is None:
        return insert_card(
            conn, adventure_id, title=title, type="character",
            entry=entry, use_for_character_creation=True, sheet=sheet,
            portrait_prompt=portrait_prompt or "", player_username=username,
        )
    fields: dict[str, Any] = {
        "title": title,
        "type": "character",
        "sheet": _merge_player_sheet(current.get("sheet") or "", sheet),
        "use_for_character_creation": True,
        "player_username": username,
    }
    if entry:
        fields["entry"] = entry
    if portrait_prompt is not None:
        fields["portrait_prompt"] = portrait_prompt
    updated = update_card(conn, adventure_id, current["id"], fields)
    return updated or current


def advance_turn(conn: sqlite3.Connection, adv: dict | None) -> str:
    """Próximo da roda (dono, depois shares). Sem turno ou com menos de 2, fica."""
    if not adv:
        return ""
    current = adv.get("turn_user") or ""
    if not adv.get("turn_mode"):
        return current
    participants = adventure_participants(conn, adv)
    if len(participants) < 2:
        return current
    try:
        index = participants.index(current)
    except ValueError:
        index = -1
    new_user = participants[(index + 1) % len(participants)]
    conn.execute(
        "UPDATE adventures SET turn_user=? WHERE id=?",
        (new_user, adv["id"]),
    )
    return new_user


def update_adventure_memory(conn: sqlite3.Connection, adventure_id: str, *,
                            plot_essentials: str | None = None,
                            authors_note: str | None = None,
                            story_summary: str | None = None,
                            ai_instructions: str | None = None,
                            image_style: str | None = None,
                            third_person: bool | None = None) -> None:
    if plot_essentials is not None:
        conn.execute("UPDATE adventures SET plot_essentials=? WHERE id=?",
                     (plot_essentials, adventure_id))
    if authors_note is not None:
        conn.execute("UPDATE adventures SET authors_note=? WHERE id=?",
                     (authors_note, adventure_id))
    if story_summary is not None:
        conn.execute("UPDATE adventures SET story_summary=? WHERE id=?",
                     (story_summary, adventure_id))
    if ai_instructions is not None:
        conn.execute("UPDATE adventures SET ai_instructions=? WHERE id=?",
                     (ai_instructions, adventure_id))
    if image_style is not None:
        conn.execute("UPDATE adventures SET image_style=? WHERE id=?",
                     (image_style, adventure_id))
    if third_person is not None:
        conn.execute("UPDATE adventures SET third_person=? WHERE id=?",
                     (int(bool(third_person)), adventure_id))
    touch_adventure(conn, adventure_id)


def update_adventure_summary(conn: sqlite3.Connection, adventure_id: str, story_summary: str) -> None:
    conn.execute("UPDATE adventures SET story_summary=?, updated_at=? WHERE id=?",
                 (story_summary, utcnow(), adventure_id))


def update_adventure_ui_profile(conn: sqlite3.Connection, adventure_id: str,
                                profile: dict | None) -> None:
    """v0.7.0 — grava o manifesto de controles gerado pela IA ('' = ausente)."""
    conn.execute("UPDATE adventures SET ui_profile=?, updated_at=? WHERE id=?",
                 ("" if profile is None else _dumps(profile, {}), utcnow(), adventure_id))


def update_adventure_ui_state(conn: sqlite3.Connection, adventure_id: str,
                              state: dict) -> None:
    """v0.7.0 — grava o estado dos widgets do painel (HP, inventário, ficha)."""
    conn.execute("UPDATE adventures SET ui_state=?, updated_at=? WHERE id=?",
                 (_dumps(state, {}), utcnow(), adventure_id))


def list_adventure_summaries(conn: sqlite3.Connection, *, deleted: bool = False) -> list[dict]:
    """`deleted=True` lista só a lixeira (app.trash); o padrão nunca a mostra."""
    rows = conn.execute(
        "SELECT * FROM adventures WHERE source IS NOT 'character_studio'"
        f" AND deleted_at IS {'NOT ' if deleted else ''}NULL ORDER BY updated_at DESC"
    ).fetchall()
    out = []
    for r in rows:
        adv = adventure_to_dict(r)
        count = conn.execute("SELECT COUNT(*) AS c FROM actions WHERE adventure_id=?",
                             (adv["id"],)).fetchone()["c"]
        last = conn.execute(
            "SELECT text FROM actions WHERE adventure_id=? ORDER BY seq DESC LIMIT 1",
            (adv["id"],)).fetchone()
        excerpt = ""
        if last and last["text"]:
            excerpt = " ".join(last["text"].split())[:160]
        out.append({
            "id": adv["id"], "title": adv["title"], "description": adv["description"],
            "tags": adv["tags"], "source": adv["source"], "owner": adv.get("owner") or "",
            "turn_mode": bool(adv.get("turn_mode")),
            "turn_user": adv.get("turn_user") or "",
            "dm_mode": bool(adv.get("dm_mode")),
            "action_count": count,
            "scenario_id": adv["scenario_id"], "publication_id": adv["publication_id"],
            "last_excerpt": excerpt, "updated_at": adv["updated_at"],
            **({"deleted_at": r["deleted_at"]} if deleted else {}),
        })
    return out


def adventure_state(conn: sqlite3.Connection, adventure_id: str, *,
                    viewer: str | None = None) -> dict | None:
    adv = get_adventure(conn, adventure_id)
    if not adv:
        return None
    adv["owner"] = adv.get("owner") or ""
    adv["turn_mode"] = bool(adv.get("turn_mode"))
    adv["turn_user"] = adv.get("turn_user") or ""
    adv["dm_mode"] = bool(adv.get("dm_mode"))
    adv["shares"] = list_shares(conn, adventure_id)
    restricted = viewer is not None and not is_adventure_owner(adv, viewer)
    if restricted:
        from app.consequences import without_private_facts
        adv["ui_state"] = without_private_facts(adv.get("ui_state") or {})
    adv["actions"] = list_actions(conn, adventure_id)
    adv["story_cards"] = list_cards(conn, adventure_id)
    adv["memories"] = list_memories(conn, adventure_id)
    if restricted:
        from app import world_map
        from app.sim import quests as sim_quests
        hidden = world_map._hidden_ids(conn, adventure_id)
        adv["story_cards"] = [
            card for card in adv["story_cards"] if card.get("id") not in hidden
        ]
        adv["sim_state"] = sim_quests.public_sim(adv.get("sim_state") or {})
    return adv


# ----------------------------------------------------------------- actions
def intent_to_dict(row: sqlite3.Row) -> dict:
    action_id = row["action_id"]
    return {
        "id": row["id"],
        "adventure_id": row["adventure_id"],
        "username": row["username"],
        "type": row["type"],
        "text": row["text"],
        "status": row["status"],
        "action_id": int(action_id) if action_id is not None else None,
        "created_at": row["created_at"],
        "resolved_at": row["resolved_at"],
        "resolved_by": row["resolved_by"] or "",
    }


def insert_intent(conn: sqlite3.Connection, adventure_id: str, username: str,
                  type_: str, text: str) -> dict:
    """Intenção ainda fora de `actions`. O seq nasce só na aprovação."""
    if type_ not in PLAYER_TYPES:
        raise ValueError(f"Tipo de pedido inválido: {type_}")
    intent_id = new_id()
    conn.execute(
        "INSERT INTO pending_intents("
        "id, adventure_id, username, type, text, status, created_at, resolved_by)"
        " VALUES(?,?,?,?,?,'pending',?,?)",
        (intent_id, adventure_id, username, type_, text, utcnow(), ""),
    )
    row = conn.execute(
        "SELECT * FROM pending_intents WHERE id=?", (intent_id,)).fetchone()
    return intent_to_dict(row)


def get_intent(conn: sqlite3.Connection, intent_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM pending_intents WHERE id=?", (intent_id,)).fetchone()
    return intent_to_dict(row) if row else None


def list_intents(conn: sqlite3.Connection, adventure_id: str, *,
                 status: str | None = None, username: str | None = None) -> list[dict]:
    clauses = ["adventure_id=?"]
    params: list[Any] = [adventure_id]
    if status:
        clauses.append("status=?")
        params.append(status)
    if username is not None:
        clauses.append("username=?")
        params.append(username)
    rows = conn.execute(
        "SELECT * FROM pending_intents WHERE " + " AND ".join(clauses)
        + " ORDER BY created_at ASC, id ASC",
        params,
    ).fetchall()
    return [intent_to_dict(row) for row in rows]


def resolve_intent(conn: sqlite3.Connection, intent_id: str, *, status: str,
                   resolved_by: str, action_id: int | None = None) -> dict | None:
    """Fecha uma intenção pending. Não mexe se outra transação já resolveu."""
    if status not in ("approved", "rejected"):
        raise ValueError(f"Status de pedido inválido: {status}")
    cur = conn.execute(
        "UPDATE pending_intents SET status=?, resolved_at=?, resolved_by=?, action_id=?"
        " WHERE id=? AND status='pending'",
        (status, utcnow(), resolved_by or "", action_id, intent_id),
    )
    if cur.rowcount == 0:
        return None
    return get_intent(conn, intent_id)


def newest_action_id_after(conn: sqlite3.Connection, adventure_id: str, actor: str,
                           seq_after: int) -> int | None:
    """Ação do ator criada depois de `seq_after` (-1 se a mesa ainda não tinha ação)."""
    row = conn.execute(
        "SELECT id FROM actions WHERE adventure_id=? AND actor=? AND seq>?"
        " ORDER BY seq DESC LIMIT 1",
        (adventure_id, actor, seq_after),
    ).fetchone()
    return int(row["id"]) if row else None


def insert_action(conn: sqlite3.Connection, adventure_id: str, seq: int, type: str,
                  text: str, created_at: str | None = None, *,
                  actor: str = "") -> dict:
    if type not in ACTION_TYPES:
        raise ValueError(f"Tipo de ação inválido: {type}")
    cur = conn.execute(
        "INSERT INTO actions(adventure_id, seq, type, text, created_at, actor)"
        " VALUES(?,?,?,?,?,?)",
        (adventure_id, seq, type, text, created_at or utcnow(), actor or ""),
    )
    row = conn.execute("SELECT * FROM actions WHERE id=?", (cur.lastrowid,)).fetchone()
    return action_to_dict(row)


def get_action(conn: sqlite3.Connection, action_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM actions WHERE id=?", (action_id,)).fetchone()
    if not row:
        return None
    action = action_to_dict(row)
    img = conn.execute(
        "SELECT * FROM images WHERE adventure_id=? AND action_seq=?",
        (action["adventure_id"], action["seq"])).fetchone()
    if img:
        action["image"] = image_ref(image_to_dict(img))
    return action


def list_actions(conn: sqlite3.Connection, adventure_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM actions WHERE adventure_id=? ORDER BY seq ASC", (adventure_id,)
    ).fetchall()
    images = _images_by_seq(conn, adventure_id)
    out = []
    for r in rows:
        action = action_to_dict(r)
        img = images.get(action["seq"])
        if img:
            action["image"] = image_ref(img)
        out.append(action)
    return out


def delete_action(conn: sqlite3.Connection, action_id: int) -> None:
    conn.execute("DELETE FROM actions WHERE id=?", (action_id,))


def update_action_text(conn: sqlite3.Connection, action_id: int, text: str) -> None:
    conn.execute("UPDATE actions SET text=?, edited_at=? WHERE id=?",
                 (text, utcnow(), action_id))


def max_seq(conn: sqlite3.Connection, adventure_id: str) -> int | None:
    row = conn.execute("SELECT MAX(seq) AS m FROM actions WHERE adventure_id=?",
                       (adventure_id,)).fetchone()
    return row["m"]


# ------------------------------------------------------------------ images
def image_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "adventure_id": row["adventure_id"],
        "action_seq": row["action_seq"],
        "prompt": row["prompt"] or "",
        "negative_prompt": row["negative_prompt"] or "",
        "file_path": row["file_path"],
        "provider": row["provider"] or "",
        "width": row["width"],
        "height": row["height"],
        "kind": row["kind"] or "scene",
        "ref_id": row["ref_id"] or "",
        "cache_key": (row["cache_key"] if "cache_key" in row.keys() else "") or "",
        "reused_from": (row["reused_from"] if "reused_from" in row.keys() else "") or "",
        "media_type": (row["media_type"] if "media_type" in row.keys() else None) or "image/png",
        "duration_ms": row["duration_ms"] if "duration_ms" in row.keys() else None,
        "source_image_id": (
            (row["source_image_id"] if "source_image_id" in row.keys() else "") or ""
        ),
        "created_at": row["created_at"],
        "url": f"/api/images/{row['id']}",
    }


def image_ref(image: dict | None) -> dict | None:
    """Recorte público embutido na Action (schema Action.image do openapi)."""
    if not image:
        return None
    return {"id": image["id"], "url": image["url"], "prompt": image["prompt"]}


def _images_by_seq(conn: sqlite3.Connection, adventure_id: str) -> dict[int, dict]:
    rows = conn.execute("SELECT * FROM images WHERE adventure_id=?",
                        (adventure_id,)).fetchall()
    return {r["action_seq"]: image_to_dict(r) for r in rows}


def insert_image(conn: sqlite3.Connection, *, adventure_id: str, action_seq: int,
                 file_path: str, prompt: str = "", negative_prompt: str = "",
                 provider: str = "", width: int | None = None,
                 height: int | None = None, image_id: str | None = None,
                 kind: str = "scene", ref_id: str = "",
                 cache_key: str = "", reused_from: str = "",
                 created_at: str | None = None, job_id: str | None = None,
                 media_type: str = "image/png",
                 duration_ms: int | None = None,
                 source_image_id: str = "") -> dict:
    iid = image_id or new_id()
    values = (iid, adventure_id, action_seq, prompt, negative_prompt, file_path,
              provider, width, height, kind, ref_id, cache_key or "",
              reused_from or "", created_at or utcnow(),
              media_type or "image/png", duration_ms, source_image_id or "")
    columns = ("id, adventure_id, action_seq, prompt, negative_prompt,"
               " file_path, provider, width, height, kind, ref_id, cache_key,"
               " reused_from, created_at, media_type, duration_ms, source_image_id")
    if job_id is None:
        conn.execute(
            f"INSERT INTO images({columns}) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            values,
        )
    else:
        # A publicação e a checagem do status são uma única operação atômica:
        # se o cancelamento comitar primeiro, action/retrato fazem rollback.
        cur = conn.execute(
            f"INSERT INTO images({columns}) SELECT ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?"
            " WHERE EXISTS (SELECT 1 FROM jobs WHERE id=? AND status='running')",
            (*values, job_id),
        )
        if cur.rowcount != 1:
            raise JobCanceled(job_id)
    return image_to_dict(conn.execute("SELECT * FROM images WHERE id=?", (iid,)).fetchone())


def find_cached_image(conn: sqlite3.Connection, adventure_id: str, *,
                      kind: str, ref_id: str, cache_key: str) -> dict | None:
    """Imagem já produzida para a mesma chave de conteúdo nesta aventura."""
    if not cache_key:
        return None
    row = conn.execute(
        "SELECT * FROM images WHERE adventure_id=? AND kind=? AND ref_id=?"
        " AND cache_key=? ORDER BY created_at DESC LIMIT 1",
        (adventure_id, kind, ref_id or "", cache_key),
    ).fetchone()
    return image_to_dict(row) if row else None


def list_portrait_images(conn: sqlite3.Connection, adventure_id: str,
                         card_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM images WHERE adventure_id=? AND kind='portrait' AND ref_id=?"
        " ORDER BY created_at DESC",
        (adventure_id, card_id),
    ).fetchall()
    return [image_to_dict(row) for row in rows]


def get_image(conn: sqlite3.Connection, image_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
    return image_to_dict(row) if row else None


# ------------------------------------------------------------------- cards
def insert_card(conn: sqlite3.Connection, adventure_id: str, *, title: str = "",
                type: str = "other", triggers: list | None = None, entry: str = "",
                pinned: bool = False, use_for_character_creation: bool = False,
                portrait_prompt: str = "", voice: str = "", vrm_id: str = "",
                sheet: str = "", player_username: str = "",
                created_at: str | None = None, updated_at: str | None = None) -> dict:
    now = utcnow()
    cid = new_id()
    conn.execute(
        "INSERT INTO story_cards(id, adventure_id, title, type, triggers, entry, pinned,"
        " use_for_character_creation, portrait_prompt, voice, vrm_id, sheet,"
        " player_username, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (cid, adventure_id, title, type or "other", _dumps(triggers, []), entry,
         int(pinned), int(use_for_character_creation), portrait_prompt, voice, vrm_id,
         sheet, player_username or "", created_at or now, updated_at or now),
    )
    return card_to_dict(conn.execute("SELECT * FROM story_cards WHERE id=?", (cid,)).fetchone())


def get_card(conn: sqlite3.Connection, adventure_id: str, card_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM story_cards WHERE id=? AND adventure_id=?",
                       (card_id, adventure_id)).fetchone()
    return card_to_dict(row) if row else None


def list_cards(conn: sqlite3.Connection, adventure_id: str,
               q: str | None = None, card_type: str | None = None,
               pinned: bool | None = None) -> list[dict]:
    query = "SELECT * FROM story_cards WHERE adventure_id=?"
    params: list[Any] = [adventure_id]
    if q and q.strip():
        term = f"%{q.strip()}%"
        query += " AND (title LIKE ? OR triggers LIKE ? OR entry LIKE ?)"
        params.extend([term, term, term])
    if card_type and card_type.strip():
        query += " AND type = ?"
        params.append(card_type.strip())
    if pinned is not None:
        query += " AND pinned = ?"
        params.append(1 if pinned else 0)
    query += " ORDER BY pinned DESC, created_at ASC"
    rows = conn.execute(query, params).fetchall()
    return [card_to_dict(r) for r in rows]


def bulk_cards_action(conn: sqlite3.Connection, adventure_id: str, action: str,
                      card_ids: list[str], new_type: str | None = None) -> int:
    if not card_ids:
        return 0
    placeholders = ",".join("?" for _ in card_ids)
    now = utcnow()
    if action == "delete":
        cur = conn.execute(
            f"DELETE FROM story_cards WHERE adventure_id=? AND id IN ({placeholders})",
            [adventure_id, *card_ids],
        )
        return cur.rowcount
    if action == "pin":
        cur = conn.execute(
            f"UPDATE story_cards SET pinned=1, updated_at=? WHERE adventure_id=? AND id IN ({placeholders})",
            [now, adventure_id, *card_ids],
        )
        return cur.rowcount
    if action == "unpin":
        cur = conn.execute(
            f"UPDATE story_cards SET pinned=0, updated_at=? WHERE adventure_id=? AND id IN ({placeholders})",
            [now, adventure_id, *card_ids],
        )
        return cur.rowcount
    if action == "retype":
        cur = conn.execute(
            f"UPDATE story_cards SET type=?, updated_at=? WHERE adventure_id=? AND id IN ({placeholders})",
            [new_type, now, adventure_id, *card_ids],
        )
        return cur.rowcount
    raise ValueError(f"Ação em lote desconhecida: {action}")


def update_card(conn: sqlite3.Connection, adventure_id: str, card_id: str,
                fields: dict) -> dict | None:
    current = get_card(conn, adventure_id, card_id)
    if not current:
        return None
    merged = {**current, **{k: v for k, v in fields.items() if v is not None}}
    conn.execute(
        "UPDATE story_cards SET title=?, type=?, triggers=?, entry=?, pinned=?,"
        " use_for_character_creation=?, portrait_prompt=?, voice=?, vrm_id=?, sheet=?,"
        " player_username=?, updated_at=? WHERE id=?",
        (merged["title"], merged["type"] or "other", _dumps(merged["triggers"], []),
         merged["entry"], int(merged["pinned"]), int(merged["use_for_character_creation"]),
         merged["portrait_prompt"], merged["voice"], merged["vrm_id"],
         merged["sheet"], merged.get("player_username") or "", utcnow(), card_id),
    )
    return get_card(conn, adventure_id, card_id)


def delete_image(conn: sqlite3.Connection, image_id: str) -> bool:
    """Apaga a linha e o PNG, se o arquivo resolvido continuar dentro do repo."""
    image = get_image(conn, image_id)
    if not image:
        return False
    raw = str(image.get("file_path") or "")
    path = Path(raw)
    if raw and not path.is_absolute():
        path = REPO_ROOT / path
    shared = conn.execute(
        "SELECT 1 FROM images WHERE file_path=? AND id<>? LIMIT 1",
        (image.get("file_path") or "", image_id),
    ).fetchone()
    if raw and shared is None:
        try:
            resolved = path.resolve()
            root = REPO_ROOT.resolve()
        except OSError:
            resolved = None
            root = REPO_ROOT.resolve()
        if resolved is not None and (resolved == root or root in resolved.parents):
            resolved.unlink(missing_ok=True)
    cur = conn.execute("DELETE FROM images WHERE id=?", (image_id,))
    return cur.rowcount > 0


def clear_card_portrait(conn: sqlite3.Connection, card_id: str) -> bool:
    """Zera o retrato exibido e a âncora. O card continua."""
    cur = conn.execute(
        "UPDATE story_cards SET portrait_image_id='', portrait_anchor_id='', updated_at=? WHERE id=?",
        (utcnow(), card_id),
    )
    return cur.rowcount > 0


def set_card_portrait(conn: sqlite3.Connection, card_id: str, image_id: str | None,
                      *, anchor_id: str | None = None,
                      job_id: str | None = None) -> None:
    """Grava a foto exibida. anchor_id só preenche a âncora se ela ainda está vazia."""
    from app import portrait_history
    previous = portrait_history.current(conn, card_id)
    if anchor_id:
        sql = ("UPDATE story_cards SET portrait_image_id=?,"
               " portrait_anchor_id=COALESCE(NULLIF(portrait_anchor_id, ''), ?),"
               " updated_at=? WHERE id=?")
        params: tuple = (image_id, anchor_id, utcnow(), card_id)
    else:
        sql = "UPDATE story_cards SET portrait_image_id=?, updated_at=? WHERE id=?"
        params = (image_id, utcnow(), card_id)
    if job_id is not None:
        sql += " AND EXISTS (SELECT 1 FROM jobs WHERE id=? AND status='running')"
        params = (*params, job_id)
    cur = conn.execute(sql, params)
    if job_id is not None and cur.rowcount == 0:
        job = get_job(conn, job_id)
        if job is None or job["status"] != "running":
            raise JobCanceled(job_id)
    if cur.rowcount:
        portrait_history.remember(conn, card_id, previous, image_id)


def delete_card(conn: sqlite3.Connection, adventure_id: str, card_id: str) -> bool:
    conn.execute("DELETE FROM npc_memories WHERE adventure_id=? AND card_id=?",
                 (adventure_id, card_id))
    cur = conn.execute("DELETE FROM story_cards WHERE id=? AND adventure_id=?",
                       (card_id, adventure_id))
    return cur.rowcount > 0


def insert_npc_memory(conn: sqlite3.Connection, *, adventure_id: str, card_id: str,
                      kind: str, text: str, mood: str = "",
                      memory_id: str | None = None) -> dict:
    mid = memory_id or new_id()
    created = utcnow()
    conn.execute(
        "INSERT INTO npc_memories(id, adventure_id, card_id, kind, text, mood, created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (mid, adventure_id, card_id, kind or "event", text, mood or "", created),
    )
    row = conn.execute("SELECT * FROM npc_memories WHERE id=?", (mid,)).fetchone()
    return _npc_memory_to_dict(row)


def list_npc_memories(conn: sqlite3.Connection, adventure_id: str,
                      card_id: str | None = None, limit: int = 50) -> list[dict]:
    if card_id:
        rows = conn.execute(
            "SELECT * FROM npc_memories WHERE adventure_id=? AND card_id=?"
            " ORDER BY created_at DESC LIMIT ?",
            (adventure_id, card_id, int(limit)),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM npc_memories WHERE adventure_id=?"
            " ORDER BY created_at DESC LIMIT ?",
            (adventure_id, int(limit)),
        ).fetchall()
    return [_npc_memory_to_dict(row) for row in rows]


def update_adventure_life(conn: sqlite3.Connection, adventure_id: str, *,
                          day: int | None = None, tick_seq: int | None = None) -> bool:
    sets: list[str] = []
    params: list[Any] = []
    if day is not None:
        sets.append("life_day=?")
        params.append(int(day))
    if tick_seq is not None:
        sets.append("life_tick_seq=?")
        params.append(int(tick_seq))
    if not sets:
        return False
    params.append(adventure_id)
    cur = conn.execute(
        f"UPDATE adventures SET {', '.join(sets)} WHERE id=?", params,
    )
    return cur.rowcount > 0


def _npc_memory_to_dict(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "adventure_id": row["adventure_id"],
        "card_id": row["card_id"],
        "kind": row["kind"] or "event",
        "text": row["text"] or "",
        "mood": row["mood"] or "",
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------- memories
def insert_memory(conn: sqlite3.Connection, adventure_id: str, text: str,
                  seq_start: int | None = None, seq_end: int | None = None,
                  created_at: str | None = None,
                  embedding: bytes | None = None,
                  embedding_model: str | None = None,
                  embedding_dim: int | None = None,
                  *,
                  include_vector: bool = False,
                  include_embedding: bool = False) -> dict:
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(memories)")]
    if "embedding_model" in cols:
        cur = conn.execute(
            "INSERT INTO memories(adventure_id, text, seq_start, seq_end, "
            "embedding, embedding_model, embedding_dim, created_at)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (adventure_id, text, seq_start, seq_end, embedding,
             embedding_model, embedding_dim, created_at or utcnow()),
        )
    else:
        cur = conn.execute(
            "INSERT INTO memories(adventure_id, text, seq_start, seq_end, created_at, embedding)"
            " VALUES(?,?,?,?,?,?)",
            (adventure_id, text, seq_start, seq_end, created_at or utcnow(), embedding),
        )
    row = conn.execute("SELECT * FROM memories WHERE id=?", (cur.lastrowid,)).fetchone()
    inc = include_vector or include_embedding
    return memory_to_dict(row, inc)


def get_memory(conn: sqlite3.Connection, memory_id: int,
               adventure_id: str | None = None,
               include_vector: bool = False,
               *,
               include_embedding: bool = False) -> dict | None:
    inc = include_vector or include_embedding
    if adventure_id is not None:
        row = conn.execute("SELECT * FROM memories WHERE id=? AND adventure_id=?",
                           (memory_id, adventure_id)).fetchone()
    else:
        row = conn.execute("SELECT * FROM memories WHERE id=?", (memory_id,)).fetchone()
    return memory_to_dict(row, inc) if row else None


def list_memories(conn: sqlite3.Connection, adventure_id: str,
                  include_vector: bool = False,
                  *,
                  include_embedding: bool = False) -> list[dict]:
    rows = conn.execute("SELECT * FROM memories WHERE adventure_id=? ORDER BY id ASC",
                        (adventure_id,)).fetchall()
    inc = include_vector or include_embedding
    return [memory_to_dict(r, inc) for r in rows]


def update_memory(conn: sqlite3.Connection, memory_id: int,
                  text: str | None = None,
                  seq_start: int | None = None,
                  seq_end: int | None = None,
                  embedding: bytes | None = None,
                  embedding_model: str | None = None,
                  embedding_dim: int | None = None,
                  *,
                  model: str | None = None,
                  dim: int | None = None,
                  clear_embedding: bool = False,
                  adventure_id: str | None = None,
                  include_vector: bool = False,
                  include_embedding: bool = False) -> dict | None:
    model_name = embedding_model if embedding_model is not None else model
    dimension = embedding_dim if embedding_dim is not None else dim

    updates: list[str] = []
    params: list[Any] = []

    if text is not None:
        updates.append("text = ?")
        params.append(text)
    if seq_start is not None:
        updates.append("seq_start = ?")
        params.append(seq_start)
    if seq_end is not None:
        updates.append("seq_end = ?")
        params.append(seq_end)

    if clear_embedding:
        updates.append("embedding = NULL")
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(memories)")]
        if "embedding_model" in cols:
            updates.append("embedding_model = NULL")
        if "embedding_dim" in cols:
            updates.append("embedding_dim = NULL")
    else:
        if embedding is not None:
            updates.append("embedding = ?")
            params.append(embedding)
        if model_name is not None:
            updates.append("embedding_model = ?")
            params.append(model_name)
        if dimension is not None:
            updates.append("embedding_dim = ?")
            params.append(dimension)

    inc = include_vector or include_embedding
    if not updates:
        return get_memory(conn, memory_id, adventure_id=adventure_id, include_vector=inc)

    where = "WHERE id = ?"
    params.append(memory_id)
    if adventure_id is not None:
        where += " AND adventure_id = ?"
        params.append(adventure_id)

    cur = conn.execute(f"UPDATE memories SET {', '.join(updates)} {where}", params)
    if cur.rowcount == 0:
        return None
    return get_memory(conn, memory_id, adventure_id=adventure_id, include_vector=inc)


def delete_memory(conn: sqlite3.Connection, memory_id: int,
                  adventure_id: str | None = None) -> bool:
    if adventure_id is not None:
        cur = conn.execute("DELETE FROM memories WHERE id=? AND adventure_id=?",
                           (memory_id, adventure_id))
    else:
        cur = conn.execute("DELETE FROM memories WHERE id=?", (memory_id,))
    return cur.rowcount > 0


def clear_memories(conn: sqlite3.Connection, adventure_id: str) -> int:
    cur = conn.execute("DELETE FROM memories WHERE adventure_id=?", (adventure_id,))
    return cur.rowcount


def list_unembedded_memories(conn: sqlite3.Connection,
                            model: str | None = None,
                            dim: int | None = None,
                            *,
                            adventure_id: str | None = None) -> list[dict]:
    """Finds memories that lack embeddings or have mismatched model/dimension."""
    cols = [r["name"] for r in conn.execute("PRAGMA table_info(memories)")]
    conditions: list[str] = []
    params: list[Any] = []

    if "embedding_model" in cols and "embedding_dim" in cols:
        if model is not None and dim is not None:
            conditions.append(
                "(embedding IS NULL OR embedding_model IS NULL OR embedding_model != ? "
                "OR embedding_dim IS NULL OR embedding_dim != ?)"
            )
            params.extend([model, dim])
        elif model is not None:
            conditions.append("(embedding IS NULL OR embedding_model IS NULL OR embedding_model != ?)")
            params.append(model)
        elif dim is not None:
            conditions.append("(embedding IS NULL OR embedding_dim IS NULL OR embedding_dim != ?)")
            params.append(dim)
        else:
            conditions.append("embedding IS NULL")
    else:
        conditions.append("embedding IS NULL")

    if adventure_id is not None:
        conditions.append("adventure_id = ?")
        params.append(adventure_id)

    where_clause = " WHERE " + " AND ".join(conditions) if conditions else ""
    sql = f"SELECT * FROM memories{where_clause} ORDER BY id ASC"
    rows = conn.execute(sql, params).fetchall()
    return [memory_to_dict(r, include_vector=True) for r in rows]


# ---------------------------------------------------------------- settings
def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO settings(key, value) VALUES(?,?)"
                 " ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def delete_setting(conn: sqlite3.Connection, key: str) -> None:
    conn.execute("DELETE FROM settings WHERE key=?", (key,))



class JobCanceled(Exception):
    """A publicação foi recusada porque o job já não estava running."""

    def __init__(self, job_id: str):
        self.job_id = job_id
        super().__init__(f"job {job_id} was canceled")

# -------------------------------------------------------------------- jobs
JOB_TYPES = ("character_portrait", "scene_backdrop", "see_image", "npc_day_tick",
             "card_assets", "location_image", "scene_clip", "character_turnaround",
             "turnaround_clip", "item_image", "catalog_prepare",
             "npc_profile", "world_chronicle", "playtest_run")
JOB_ACTIVE = ("preparing", "pending", "running")


def job_to_dict(row: sqlite3.Row) -> dict:
    payload = _loads(row["payload"], {})
    if not isinstance(payload, dict):
        payload = {}
    status = row["status"]
    heartbeat = payload.get("heartbeat_at")
    if status not in JOB_ACTIVE or not isinstance(heartbeat, str) or not heartbeat:
        heartbeat = None
        if "heartbeat_at" in payload:
            payload = {
                key: value for key, value in payload.items() if key != "heartbeat_at"
            }
    data = {
        "id": row["id"],
        "adventure_id": row["adventure_id"],
        "type": row["type"],
        "status": status,
        "ref_id": row["ref_id"] or "",
        "payload": payload,
        "result": _loads(row["result"], None),
        "error": row["error"],
        "priority": row["priority"],
        "supersede_key": row["supersede_key"] or "",
        "source_revision": row["source_revision"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }
    if heartbeat is not None:
        data["heartbeat_at"] = heartbeat
    return data


def insert_job(conn: sqlite3.Connection, *, adventure_id: str, type: str,
               ref_id: str = "", payload: dict | None = None,
               job_id: str | None = None, priority: int = 2,
               supersede_key: str = "", status: str = "pending") -> dict:
    if type not in JOB_TYPES:
        raise ValueError(f"Tipo de tarefa inválido: {type}")
    if status not in ("preparing", "pending"):
        raise ValueError(f"Status inicial de tarefa inválido: {status}")
    jid = job_id or new_id()
    conn.execute(
        "INSERT INTO jobs(id, adventure_id, type, status, ref_id, payload, priority,"
        " supersede_key, created_at, source_revision)"
        " VALUES(?,?,?,?,?,?,?,?,?,COALESCE((SELECT state_revision FROM world_event_counters"
        " WHERE adventure_id=?),0))",
        (jid, adventure_id, type, status, ref_id, _dumps(payload, {}), int(priority),
         supersede_key, utcnow(), adventure_id),
    )
    return job_to_dict(conn.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone())


def get_job(conn: sqlite3.Connection, job_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
    return job_to_dict(row) if row else None


def list_jobs(conn: sqlite3.Connection, adventure_id: str,
              status: str | None = None) -> list[dict]:
    sql = "SELECT * FROM jobs WHERE adventure_id=?"
    params: list = [adventure_id]
    if status:
        sql += " AND status=?"
        params.append(status)
    rows = conn.execute(sql + " ORDER BY created_at ASC", params).fetchall()
    return [job_to_dict(r) for r in rows]


def latest_job(conn: sqlite3.Connection, type: str, ref_id: str) -> dict | None:
    """Job mais recente (qualquer status) para o mesmo alvo."""
    row = conn.execute(
        "SELECT * FROM jobs WHERE type=? AND ref_id=? ORDER BY created_at DESC LIMIT 1",
        (type, ref_id),
    ).fetchone()
    return job_to_dict(row) if row else None


def latest_image(conn: sqlite3.Connection, adventure_id: str, kind: str,
                 ref_id: str | None = None) -> dict | None:
    """Imagem mais recente de um kind. ref_id=None devolve qualquer uma do kind."""
    if ref_id is None:
        row = conn.execute(
            "SELECT * FROM images WHERE adventure_id=? AND kind=?"
            " ORDER BY created_at DESC LIMIT 1",
            (adventure_id, kind),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM images WHERE adventure_id=? AND kind=? AND ref_id=?"
            " ORDER BY created_at DESC LIMIT 1",
            (adventure_id, kind, ref_id),
        ).fetchone()
    return image_to_dict(row) if row else None


def find_active_job(conn: sqlite3.Connection, type: str, ref_id: str) -> dict | None:
    """Job ativo (preparando, pendente ou rodando) para o mesmo alvo (dedupe)."""
    row = conn.execute(
        "SELECT * FROM jobs WHERE type=? AND ref_id=?"
        " AND status IN ('preparing','pending','running') ORDER BY created_at DESC LIMIT 1",
        (type, ref_id),
    ).fetchone()
    return job_to_dict(row) if row else None


TURNAROUND_IDLE_S = 300.0


def turnaround_idle_s() -> float:
    """Segundos de jogo parado antes de um giro 360° rodar.
    `AIDUNGEON_TURNAROUND_IDLE_S` troca o padrão (os testes usam 0)."""
    try:
        return max(0.0, float(os.environ.get("AIDUNGEON_TURNAROUND_IDLE_S", TURNAROUND_IDLE_S)))
    except ValueError:
        return TURNAROUND_IDLE_S


def _utc_offset(seconds: float) -> str:
    """`utcnow()` deslocado, no mesmo formato das colunas de data."""
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds)
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


# Menos urgente que o fundo da cena: retrato em lote, tick, assets, clipe de retrato.
HOLD_FROM_PRIORITY = 4


def catalog_idle(conn: sqlite3.Connection) -> bool:
    """Catálogo cede a uma pessoa conectada, à narrativa e à fila do jogo."""
    from app import events, game_engine, post_turn_state
    seconds = turnaround_idle_s()
    if events.player_present(seconds) or game_engine.is_any_generation_active() or post_turn_state.busy():
        return False
    since = _utc_offset(-seconds)
    return conn.execute(
        "SELECT 1 WHERE EXISTS (SELECT 1 FROM actions WHERE created_at > ?)"
        " OR EXISTS (SELECT 1 FROM jobs WHERE COALESCE(json_extract(payload,'$.idle_only'),0)=0"
        " AND ((status IN ('pending','preparing','running')"
        " AND COALESCE(json_extract(payload,'$.not_before'),'') <= ?)"
        " OR (created_at > ? AND type IN ('see_image','location_image','scene_backdrop','scene_clip'))))",
        (since, utcnow(), since),
    ).fetchone() is None


def claim_next_job(conn: sqlite3.Connection, *,
                   max_priority: int | None = None,
                   hold_adventures: list[str] | tuple[str, ...] = ()) -> dict | None:
    """pending → running do job de menor prioridade e, nela, do mais antigo.

    O worker é único por processo. `max_priority` deixa de fora os menos
    urgentes. Clipe com `payload.automatic` espera enquanto existir outro job
    pending ou preparing que não seja clipe automático nem giro 360°. Se só
    restarem clipes automáticos, eles seguem a ordem normal. Clipe manual não
    entra no gate.

    `hold_adventures`: aventuras com o pós-turno em curso. Delas esperam o
    clipe automático, o retrato refeito por mudança de estado e tudo que é
    menos urgente que o fundo; See, fundo e retrato pedido passam.
    """
    sql = (
        "SELECT id, COALESCE(json_extract(payload,'$.idle_only'),0) AS idle_only"
        " FROM jobs WHERE status='pending'"
        # `payload.not_before`: rodada adiada (giro 360° recusado); só depois.
        " AND COALESCE(json_extract(payload, '$.not_before'), '') <= ?"
        # O giro 360° ocupa a placa por minutos e derruba o narrador de 60
        # para 8 tok/s; as auxiliares estouram o prazo e a crônica do turno
        # se perde. Só roda com o jogo parado: nenhuma ação e nenhuma imagem
        # pedida nos últimos `TURNAROUND_IDLE_S` segundos, em aventura alguma.
        " AND NOT (type='turnaround_clip' AND ("
        " EXISTS (SELECT 1 FROM actions WHERE created_at > ?)"
        " OR EXISTS (SELECT 1 FROM jobs AS busy WHERE busy.created_at > ?"
        " AND busy.type IN ('see_image','scene_backdrop','scene_clip','location_image'))))"
        " AND NOT ("
        " type='scene_clip'"
        " AND COALESCE(json_extract(payload, '$.automatic'), 0) = 1"
        " AND EXISTS ("
        " SELECT 1 FROM jobs AS other"
        " WHERE other.status IN ('pending', 'preparing')"
        # O giro 360° é o job menos urgente da fila e pode ficar pendente por
        # 10 a 30 min (rodadas adiadas): não segura o clipe da cena. Em
        # produção um clipe automático esperou 15 min atrás de dois giros.
        " AND other.type != 'turnaround_clip'"
        " AND COALESCE(json_extract(other.payload,'$.idle_only'),0)=0"
        " AND NOT (other.type='scene_clip'"
        " AND COALESCE(json_extract(other.payload, '$.automatic'), 0) = 1)"
        " )"
        " )"
    )
    idle_since = _utc_offset(-turnaround_idle_s())
    params: list = [utcnow(), idle_since, idle_since]
    held = [str(item) for item in hold_adventures if item]
    if held:
        sql += (
            " AND NOT (adventure_id IN (" + ",".join("?" for _ in held) + ") AND ("
            " priority >= ?"
            " OR (type='scene_clip' AND COALESCE(json_extract(payload, '$.automatic'), 0) = 1)"
            " OR (type='character_portrait'"
            " AND COALESCE(json_extract(payload, '$.state_key'), '') != '')))"
        )
        params.extend([*held, HOLD_FROM_PRIORITY])
    if max_priority is not None:
        sql += " AND priority<=?"
        params.append(int(max_priority))
    row = conn.execute(
        sql + " ORDER BY idle_only ASC, priority ASC, created_at ASC, rowid ASC LIMIT 1",
        params,
    ).fetchone()
    if not row or (row["idle_only"] and not catalog_idle(conn)):
        return None
    cur = conn.execute(
        "UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='pending'",
        (utcnow(), row["id"]),
    )
    if cur.rowcount == 0:  # outro processo pegou antes
        return None
    return get_job(conn, row["id"])


def finish_job(conn: sqlite3.Connection, job_id: str, status: str,
               result: dict | None = None, error: str | None = None) -> bool:
    """Fecha preparing, pending ou running. Timeout, cancelamento e done ficam."""
    cur = conn.execute(
        "UPDATE jobs SET status=?, result=?, error=?, finished_at=? WHERE id=?"
        " AND status IN ('preparing', 'pending', 'running')",
        (status, _dumps(result, None) if result is not None else None,
         error, utcnow(), job_id),
    )
    return cur.rowcount == 1


def touch_job(conn: sqlite3.Connection, job_id: str, heartbeat_at: str) -> bool:
    """Grava `payload.heartbeat_at`. Só um job running aceita o toque."""
    cur = conn.execute(
        "UPDATE jobs SET payload=json_set(COALESCE(payload, '{}'), '$.heartbeat_at', ?)"
        " WHERE id=? AND status='running'",
        (heartbeat_at, job_id),
    )
    return cur.rowcount == 1


def cancel_job(conn: sqlite3.Connection, job_id: str, *,
                reason: str | None = None) -> dict | None:
    """Cancela um job ativo; running passa a impedir publicações tardias."""
    cur = conn.execute(
        "UPDATE jobs SET status='canceled', finished_at=?,"
        " error=COALESCE(?, error) WHERE id=?"
        " AND status IN ('preparing','pending','running')",
        (utcnow(), reason, job_id),
    )
    if cur.rowcount == 0:
        return None
    return get_job(conn, job_id)


def supersede_jobs(conn: sqlite3.Connection, supersede_key: str,
                   keep_id: str) -> list[dict]:
    """Cancela os pendentes com a mesma chave, menos `keep_id`; devolve os cancelados."""
    rows = conn.execute(
        "SELECT id FROM jobs WHERE supersede_key=? AND id<>?"
        " AND status IN ('preparing','pending')",
        (supersede_key, keep_id),
    ).fetchall()
    canceled = []
    for row in rows:
        conn.execute(
            "UPDATE jobs SET status='canceled', error='superseded', finished_at=?"
            " WHERE id=? AND status IN ('preparing','pending')",
            (utcnow(), row["id"]),
        )
        canceled.append(get_job(conn, row["id"]))
    return canceled


def raise_job_priority(conn: sqlite3.Connection, job_id: str, priority: int) -> dict | None:
    """Job pendente passa à frente (nunca para trás)."""
    conn.execute(
        "UPDATE jobs SET priority=? WHERE id=? AND status IN ('preparing','pending')"
        " AND priority>?",
        (int(priority), job_id, int(priority)),
    )
    return get_job(conn, job_id)


def promote_job(conn: sqlite3.Connection, job_id: str, payload: dict) -> dict | None:
    """preparing → pending com o payload completo; None se foi cancelado antes."""
    cur = conn.execute(
        "UPDATE jobs SET status='pending', payload=? WHERE id=? AND status='preparing'",
        (_dumps(payload, {}), job_id),
    )
    if cur.rowcount == 0:
        return None
    return get_job(conn, job_id)


def requeue_interrupted_jobs(conn: sqlite3.Connection) -> tuple[int, int]:
    """Depois de um reinício: retrato e fundo que rodavam voltam para a fila; o
    See interrompido vira erro (o jogador já seguiu). Devolve (refilados, falhos)."""
    failed = conn.execute(
        "UPDATE jobs SET status='error', error='Interrompida por um reinício do servidor.', result=?,"
        " finished_at=? WHERE type='see_image' AND status IN ('preparing','pending','running')",
        (_dumps({"code": "interrupted"}, None), utcnow()),
    ).rowcount
    requeued = conn.execute(
        "UPDATE jobs SET status='pending', started_at=NULL"
        " WHERE type<>'see_image' AND status='running'"
    ).rowcount
    return requeued, failed


def job_queue_summary(conn: sqlite3.Connection) -> dict:
    """Jobs ativos por status e tipo, mais o created_at do pendente mais velho
    (/api/health/llm)."""
    summary: dict = {status: {} for status in JOB_ACTIVE}
    oldest = None
    rows = conn.execute(
        "SELECT status, type, COUNT(*) AS n, MIN(created_at) AS oldest FROM jobs"
        f" WHERE status IN ({','.join('?' * len(JOB_ACTIVE))}) GROUP BY status, type",
        JOB_ACTIVE,
    ).fetchall()
    for row in rows:
        summary[row["status"]][row["type"]] = row["n"]
        if row["status"] == "pending" and (oldest is None or row["oldest"] < oldest):
            oldest = row["oldest"]
    summary["oldest_pending_at"] = oldest
    return summary


# ------------------------------------------------------------- cloned voices
def insert_cloned_voice(conn: sqlite3.Connection, *, voice_id: str, name: str,
                        ref_text: str, rvq: bytes, sample_seconds: float,
                        owner: str = "") -> dict:
    created = utcnow()
    conn.execute(
        "INSERT INTO cloned_voices(id, name, ref_text, rvq, sample_seconds, owner, created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (voice_id, name, ref_text, rvq, float(sample_seconds), owner or "", created),
    )
    row = get_cloned_voice(conn, voice_id)
    assert row is not None
    return row


def list_cloned_voices(conn: sqlite3.Connection, *, owner: str | None = None) -> list[dict]:
    if owner is None:
        rows = conn.execute(
            "SELECT id, name FROM cloned_voices ORDER BY created_at, name"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, name FROM cloned_voices WHERE owner=? ORDER BY created_at, name",
            (owner,),
        ).fetchall()
    return [{"id": row["id"], "name": row["name"]} for row in rows]


def get_cloned_voice(conn: sqlite3.Connection, voice_id: str) -> dict | None:
    row = conn.execute(
        "SELECT * FROM cloned_voices WHERE id=?", (voice_id,)
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "name": row["name"],
        "ref_text": row["ref_text"],
        "rvq": bytes(row["rvq"]),
        "sample_seconds": row["sample_seconds"],
        "owner": (row["owner"] if "owner" in row.keys() else "") or "",
        "created_at": row["created_at"],
    }


def delete_cloned_voice(conn: sqlite3.Connection, voice_id: str) -> bool:
    cur = conn.execute("DELETE FROM cloned_voices WHERE id=?", (voice_id,))
    return cur.rowcount > 0


def clear_card_voice(conn: sqlite3.Connection, voice_id: str) -> int:
    cur = conn.execute(
        "UPDATE story_cards SET voice='' WHERE voice=?", (voice_id,)
    )
    return cur.rowcount
