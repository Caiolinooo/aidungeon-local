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


def seed(conn, owner: str) -> list[dict]:
    """Cria/atualiza e publica cada mundo. Devolve [{title, scenario_id, publication_id, version, created}]."""
    from app import db, publications
    from app.sim import world
    out = []
    mine = {row["title"]: row for row in db.list_scenarios(conn) if row.get("owner") == owner}
    for entry in load_all():
        fields = dict(entry["scenario"])
        config = entry["world"]
        _clean, errors, _warnings = world.validate(config)
        if errors:
            raise ValueError(f"{fields['title']}: mundo inválido: {'; '.join(errors[:5])}")
        current = mine.get(fields["title"])
        if current is None:
            scenario = db.insert_scenario(conn, owner=owner, **fields)
        else:
            scenario = db.update_scenario(conn, current["id"], **fields)
        db.set_scenario_world(conn, scenario["id"], config)
        result = publications.publish(conn, actor=owner, kind="scenario", source_id=scenario["id"])
        out.append({
            "title": fields["title"], "scenario_id": scenario["id"], "publication_id": result["id"],
            "version": result["selected_version"], "created": bool(result.get("created")),
        })
    return out
