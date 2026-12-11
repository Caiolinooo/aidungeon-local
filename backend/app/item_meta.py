"""Nível e arte dos itens do inventário.

O catálogo do mundo pode trazer o nível de um item. Para o que o personagem
acha pelo caminho, a função de Estado (LLM) classifica os itens novos de uma
vez, e um job de imagem pinta o ícone de cada um. As duas coisas são ligadas
em Configurações > Qualidade do jogo e ficam na tabela `item_meta`, fora do
`sim_state`.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from app import db
from app.sim.state import fold

log = logging.getLogger("aidungeon.items")

TIERS = ("comum", "incomum", "raro", "épico", "lendário")
_ALIASES = {"common": "comum", "uncommon": "incomum", "rare": "raro", "epic": "épico",
            "epico": "épico", "legendary": "lendário", "lendario": "lendário"}
ART_BATCH = 3          # ícones enfileirados por pedido
TIER_BATCH = 24        # itens classificados por chamada
ICON_SIZE = 768

_SYSTEM = """You grade the rarity of items in a role-playing game inventory.
Tiers, from most to least frequent: comum, incomum, raro, épico, lendário.
Everyday gear, food, tools, plain weapons and coins are "comum". Well-made or specialised gear is "incomum".
Magic, masterwork or hard-to-find things are "raro". Unique artefacts with a name or a history are "épico".
Only world-shaping relics are "lendário". When unsure, choose the lower tier.
Answer with JSON only: {"items": [{"name": "<exact name given>", "tier": "<one tier>"}]}"""


def key_of(name: str) -> str:
    return fold(name or "")[:120]


def _rows(conn: sqlite3.Connection, adventure_id: str) -> dict[str, dict]:
    return {row["item_key"]: dict(row) for row in conn.execute(
        "SELECT * FROM item_meta WHERE adventure_id=?", (adventure_id,))}


def _upsert(conn: sqlite3.Connection, adventure_id: str, name: str, **fields: str) -> None:
    key = key_of(name)
    if not key:
        return
    conn.execute(
        "INSERT INTO item_meta(adventure_id, item_key, name, updated_at) VALUES(?,?,?,?)"
        " ON CONFLICT(adventure_id, item_key) DO NOTHING",
        (adventure_id, key, name[:80], db.utcnow()))
    for column in ("tier", "image_id"):
        if column in fields:
            conn.execute(
                f"UPDATE item_meta SET {column}=?, updated_at=? WHERE adventure_id=? AND item_key=?",
                (fields[column], db.utcnow(), adventure_id, key))


def clean_tier(value: Any) -> str:
    text = " ".join(str(value or "").lower().split())
    text = _ALIASES.get(text, text)
    return text if text in TIERS else ""


def decorate(conn: sqlite3.Connection, adventure_id: str, items: list[dict]) -> list[dict]:
    """Junta o nível gerado e a imagem ao que `gear.public_items` devolveu."""
    meta = _rows(conn, adventure_id)
    for item in items:
        row = meta.get(key_of(item.get("name") or "")) or {}
        if not item.get("tier") and row.get("tier"):
            item["tier"] = row["tier"]
            item["tier_generated"] = True
        image = db.get_image(conn, row["image_id"]) if row.get("image_id") else None
        item["image"] = db.image_ref(image) if image else None
    return items


def classify(llm_cfg: dict, items: list[dict], *, premise: str = "", level: int = 1,
             transport: Any = None, instructions: str = "") -> dict[str, str]:
    """{nome: nível} para os itens dados. Falha de LLM devolve {} (tenta depois)."""
    from app import llm_client, npc_assets
    if not items:
        return {}
    user = json.dumps({
        "world": " ".join((premise or "").split())[:500],
        "character_level": level,
        "items": [{"name": item["name"], "description": (item.get("description") or "")[:200]}
                  for item in items],
    }, ensure_ascii=False)
    try:
        reply = llm_client.chat_completion(
            llm_cfg, [{"role": "system", "content": _SYSTEM + instructions}, {"role": "user", "content": user}],
            role="sim_intent", temperature=0.1, max_tokens=60 + 28 * len(items),
            timeout_s=45, transport=transport)
        data = npc_assets._extract_json(reply)
    except Exception:
        log.warning("itens: classificação de nível falhou", exc_info=True)
        return {}
    wanted = {key_of(item["name"]): item["name"] for item in items}
    out: dict[str, str] = {}
    for row in (data or {}).get("items") or [] if isinstance(data, dict) else []:
        if not isinstance(row, dict):
            continue
        name = wanted.get(key_of(str(row.get("name") or "")))
        tier = clean_tier(row.get("tier"))
        if name and tier:
            out[name] = tier
    return out


def art_prompt(item: dict, style: str = "") -> str:
    """Pedido do ícone, em português; o job traduz como faz com os locais."""
    bits = [f"Ícone de item de RPG: {item['name']}"]
    if item.get("description"):
        bits.append(str(item["description"])[:240])
    bits.append("um único objeto centralizado, fundo escuro liso, luz de estúdio, sem texto, sem pessoas, sem mãos")
    if style.strip():
        bits.append(style.strip()[:200])
    return ". ".join(bits)[:900]


def _active_art_jobs(conn: sqlite3.Connection, adventure_id: str) -> set[str]:
    return {row["ref_id"] for row in conn.execute(
        "SELECT ref_id FROM jobs WHERE adventure_id=? AND type='item_image'"
        " AND status IN ('preparing','pending','running')", (adventure_id,))}


def _failed_art(conn: sqlite3.Connection, adventure_id: str) -> set[str]:
    """Itens cujo ícone já falhou duas vezes: não insistir sozinho."""
    return {row["ref_id"] for row in conn.execute(
        "SELECT ref_id FROM jobs WHERE adventure_id=? AND type='item_image' AND status='error'"
        " GROUP BY ref_id HAVING COUNT(*) >= 2", (adventure_id,))}


def untiered(conn: sqlite3.Connection, adventure_id: str, items: list[dict]) -> list[dict]:
    """Itens que nem o catálogo nem a tabela classificaram ainda."""
    meta = _rows(conn, adventure_id)
    return [item for item in items
            if not item.get("tier") and not (meta.get(key_of(item["name"])) or {}).get("tier")]


def save_tiers(conn: sqlite3.Connection, adventure_id: str, graded: dict[str, str]) -> None:
    for name, tier in graded.items():
        _upsert(conn, adventure_id, name, tier=tier)


def queue_art(conn: sqlite3.Connection, adventure: dict, items: list[dict]) -> int:
    """Enfileira os ícones que faltam, poucos por vez. Devolve quantos faltam."""
    from app import jobs
    from app.sim import world
    adventure_id = adventure["id"]
    meta = _rows(conn, adventure_id)
    active = _active_art_jobs(conn, adventure_id)
    failed = _failed_art(conn, adventure_id)
    pending = queued = 0
    for item in items:
        key = key_of(item["name"])
        if not key or (meta.get(key) or {}).get("image_id") or key in failed:
            continue
        pending += 1
        if key in active or len(active) + queued >= ART_BATCH:
            continue
        queued += 1
        _upsert(conn, adventure_id, item["name"])
        jobs.enqueue(
            conn, "item_image", adventure_id, key,
            {"name": item["name"],
             "prompt": art_prompt(item, ". ".join(part for part in (
                 adventure.get("image_style") or "", world.task_instructions(adventure, "image.item")) if part))},
            priority=jobs.PRIORITY_BULK_PORTRAIT, supersede_key=f"item:{adventure_id}:{key}")
    return pending


def attach_image(conn: sqlite3.Connection, adventure_id: str, name: str, image_id: str) -> None:
    _upsert(conn, adventure_id, name, image_id=image_id)
