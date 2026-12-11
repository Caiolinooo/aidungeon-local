"""Mundos originais que vêm com o jogo, prontos para o Catálogo.

Cada arquivo JSON tem `scenario` (campos de cenário e cards) e `world` (o JSON
de mundo do motor). `seed` cria ou atualiza o cenário do dono pelo título e
publica; republicar sem mudança não gera versão nova.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_all() -> list[dict]:
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(HERE.glob("*.json"))]


def seed(conn, owner: str, *, missing_only: bool = False, only: set[str] | None = None) -> list[dict]:
    """Cria/atualiza e publica cada mundo. Devolve [{title, scenario_id, publication_id, version, created}].

    `only` limita aos títulos dados (o boot instala só o que ainda falta)."""
    from app import db, publications
    from app.sim import world
    out = []
    mine = {row["title"]: row for row in db.list_scenarios(conn) if row.get("owner") == owner}
    for entry in load_all():
        if only is not None and entry["scenario"]["title"] not in only:
            continue
        fields = dict(entry["scenario"])
        config = entry["world"]
        _clean, errors, _warnings = world.validate(config)
        if errors:
            raise ValueError(f"{fields['title']}: mundo inválido: {'; '.join(errors[:5])}")
        current = mine.get(fields["title"])
        cover = entry.get("cover_image")
        publication = None
        if current:
            publication = conn.execute(
                "SELECT id, cover_image FROM publications "
                "WHERE owner=? AND kind='scenario' AND source_id=?", (owner, current["id"]),
            ).fetchone()
        if missing_only and not current:
            # A publicação continua jogável quando o autor apaga o rascunho.
            # Use sua versão imutável para reconhecer o mundo sem recriar a origem.
            archived = conn.execute(
                "SELECT p.id, p.cover_image, v.snapshot FROM publications p "
                "JOIN publication_versions v ON v.publication_id=p.id AND v.version=p.latest_version "
                "WHERE p.owner=? AND p.kind='scenario' AND p.title=?",
                (owner, fields["title"]),
            )
            found = False
            for row in archived:
                try:
                    snapshot = json.loads(row["snapshot"])
                except (TypeError, ValueError):
                    continue
                if isinstance(snapshot, dict) and all(
                    snapshot.get(key) == fields.get(key) for key in ("description", "ai_instructions")
                ):
                    found = True
                    if cover and not row["cover_image"]:
                        conn.execute("UPDATE publications SET cover_image=? WHERE id=?", (cover, row["id"]))
            if found:
                continue
        if publication and cover and not publication["cover_image"]:
            if not missing_only or all(
                current.get(key) == fields.get(key) for key in ("description", "ai_instructions")
            ):
                conn.execute("UPDATE publications SET cover_image=? WHERE id=?",
                             (cover, publication["id"]))
        if missing_only and current:
            # A instalação pode ter editado ou despublicado o mundo.
            continue
        if current is None:
            scenario = db.insert_scenario(conn, owner=owner, **fields)
        else:
            scenario = db.update_scenario(conn, current["id"], **fields)
        db.set_scenario_world(conn, scenario["id"], config)
        result = publications.publish(conn, actor=owner, kind="scenario", source_id=scenario["id"],
                                      cover_image=None if publication else cover)
        out.append({
            "title": fields["title"], "scenario_id": scenario["id"], "publication_id": result["id"],
            "version": result["selected_version"], "created": bool(result.get("created")),
        })
    return out


SEEDED_KEY = "starter_worlds.seeded"


def titles() -> list[str]:
    return [entry["scenario"]["title"] for entry in load_all()]


def _seeded(conn) -> set[str]:
    from app import db
    try:
        rows = json.loads(db.get_setting(conn, SEEDED_KEY) or "[]")
    except (TypeError, ValueError):
        rows = []
    return {row for row in rows if isinstance(row, str)} if isinstance(rows, list) else set()


def _present(conn, title: str) -> bool:
    """Já existe, de qualquer dono, como cenário ou como publicação."""
    return conn.execute(
        "SELECT 1 FROM scenarios WHERE title=? UNION ALL"
        " SELECT 1 FROM publications WHERE kind='scenario' AND title=? LIMIT 1",
        (title, title),
    ).fetchone() is not None


def ensure_seeded(conn, owner: str) -> list[str]:
    """No boot: cada mundo original entra uma vez na biblioteca do dono e no Catálogo.

    O título instalado fica anotado em `settings`: um mundo que o admin apagou
    de propósito não volta, e um que ele editou não é sobrescrito. Mundo que já
    está na instalação (semeado à mão, de qualquer dono) só é anotado.
    Devolve os títulos criados agora.
    """
    from app import db
    done = _seeded(conn)
    missing = [title for title in titles() if title not in done]
    if not missing:
        return []
    create = {title for title in missing if not _present(conn, title)}
    created = [row["title"] for row in seed(conn, owner, missing_only=True, only=create)] if create else []
    db.set_setting(conn, SEEDED_KEY, json.dumps(sorted(done | set(missing)), ensure_ascii=False))
    return created


def home_strip(conn, viewer: str) -> list[dict]:
    """Mundos originais que dá para começar agora, na ordem dos arquivos.

    O cenário da biblioteca tem prioridade; sem ele, a publicação no Catálogo."""
    from app import db, publications
    scenarios: dict[str, str] = {}
    for row in db.list_scenarios(conn):
        scenarios.setdefault(row["title"], row["id"])
    published: dict[str, str] = {}
    for row in publications.list_publications(conn, viewer=viewer, limit=200):
        if row.get("kind") == "scenario":
            published.setdefault(row["title"], row["id"])
    return [
        {"title": title, "scenario_id": scenarios.get(title), "publication_id": published.get(title)}
        for title in titles() if title in scenarios or title in published
    ]
