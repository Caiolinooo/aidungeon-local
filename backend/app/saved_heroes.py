"""Heróis salvos da conta: o personagem do jogador que viaja entre mundos.

Um herói guarda nome, história, ficha descritiva, voz e uma cópia própria do
retrato. Não depende da aventura de onde saiu: apagar o save não o apaga.
Nível e itens ficam anotados, mas só entram numa aventura nova quando o
anfitrião dela permite (`sim["hero_carry"]`); o padrão é começar no nível 1.
"""

from __future__ import annotations

import json
from pathlib import Path

from app import db, npc_assets
from app.errors import GameError

MAX_PER_OWNER = 40
# O que descreve o herói. Estado do momento (feridas, expressão, roupa do dia,
# chaves de retrato) fica na aventura de origem.
_SHEET_KEYS = ("appearance", "body", "clothing", "notes", "class", "stats")
_ITEM_LIMIT = 40
PORTRAIT_DIR = "heroes"


def _text(value, limit: int) -> str:
    return str(value or "").strip()[:limit]


def _items(rows) -> list[dict]:
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        name = _text(row.get("name"), 80)
        try:
            qty = int(row.get("qty") or 1)
        except (TypeError, ValueError):
            qty = 1
        if name:
            out.append({"name": name, "qty": max(1, min(999, qty))})
    return out[:_ITEM_LIMIT]


def _clean_sheet(sheet: dict) -> dict:
    out = {}
    for key in _SHEET_KEYS:
        value = sheet.get(key)
        if key == "stats":
            if isinstance(value, dict) and value:
                out[key] = value
        elif isinstance(value, str) and value.strip():
            out[key] = value.strip()[:4000]
    return out


def _view(row) -> dict:
    sheet = npc_assets.parse_sheet(row["sheet"])
    try:
        items = _items(json.loads(row["items"] or "[]"))
    except (TypeError, ValueError):
        items = []
    return {
        "id": row["id"], "name": row["name"], "background": row["background"],
        "class": str(sheet.get("class") or ""), "appearance": str(sheet.get("appearance") or ""),
        "sheet": sheet, "portrait_prompt": row["portrait_prompt"], "voice": row["voice"],
        "has_portrait": bool(row["portrait_path"]),
        "portrait_url": f"/api/heroes/{row['id']}/portrait" if row["portrait_path"] else "",
        "level": int(row["level"] or 1), "items": items,
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _row(conn, owner: str, hero_id: str):
    row = conn.execute("SELECT * FROM saved_heroes WHERE id=? AND owner=?", (hero_id, owner)).fetchone()
    if row is None:
        raise GameError.not_found("Herói não encontrado.")
    return row


def list_heroes(conn, owner: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM saved_heroes WHERE owner=? ORDER BY updated_at DESC, id", (owner,)).fetchall()
    return [_view(row) for row in rows]


def get(conn, owner: str, hero_id: str) -> dict:
    return _view(_row(conn, owner, hero_id))


def _portrait_file(path: str) -> Path | None:
    from app import likeness
    try:
        found = likeness.stored_image_path(path)
    except (OSError, ValueError):
        return None
    return found if found.is_file() else None


def portrait_bytes(conn, owner: str, hero_id: str) -> bytes:
    row = _row(conn, owner, hero_id)
    path = _portrait_file(row["portrait_path"]) if row["portrait_path"] else None
    if path is None:
        raise GameError.not_found("Este herói não tem retrato.")
    return path.read_bytes()


def _copy_portrait(conn, card: dict, hero_id: str) -> str:
    """Cópia própria do retrato atual do card, ou '' se não houver PNG legível."""
    from app import image_client, likeness
    image = db.get_image(conn, card.get("portrait_image_id") or "") if card.get("portrait_image_id") else None
    if not image or image.get("adventure_id") != card.get("adventure_id"):
        return ""
    try:
        content = likeness.read_stored_image_bytes(image)
    except OSError:
        return ""
    if not content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ""
    return image_client._save_png(image_client.effective_settings(conn), PORTRAIT_DIR, hero_id, content)


def save_from_adventure(conn, owner: str, adventure_id: str, *, with_progress: bool = False,
                        hero_id: str | None = None) -> dict:
    """Salva (ou atualiza, com `hero_id`) o herói a partir do personagem do jogador na aventura."""
    from app import character_catalog
    from app.sim import state as sim_state
    adventure = db.get_adventure(conn, adventure_id)
    card = db.player_character(conn, adventure_id, owner) if adventure else None
    if not card:
        raise GameError(409, "character_required", "Crie seu personagem antes de salvar o herói.")
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    sim = sim_state.load(adventure)
    actor = (sim.get("actors") or {}).get(sim_state.actor_key(owner))
    actor = actor if isinstance(actor, dict) else {}
    background = _text(card.get("entry") or actor.get("background") or sheet.get("notes"), 4000)
    level = max(1, int(actor.get("level") or 1)) if with_progress else 1
    items = _items(actor.get("inventory")) if with_progress else []
    now = db.utcnow()
    if hero_id:
        current = _row(conn, owner, hero_id)
        _unlink(current["portrait_path"])
    else:
        count = conn.execute("SELECT COUNT(*) AS c FROM saved_heroes WHERE owner=?", (owner,)).fetchone()["c"]
        if count >= MAX_PER_OWNER:
            raise GameError(409, "hero_limit", f"Você já tem {MAX_PER_OWNER} heróis salvos. Apague um para salvar outro.")
        hero_id = db.new_id()
        conn.execute(
            "INSERT INTO saved_heroes(id, owner, name, created_at, updated_at) VALUES(?,?,?,?,?)",
            (hero_id, owner, _text(card.get("title"), 80) or "Herói", now, now))
    portrait = _copy_portrait(conn, card, hero_id)
    conn.execute(
        "UPDATE saved_heroes SET name=?, background=?, sheet=?, portrait_prompt=?, voice=?,"
        " portrait_path=?, portrait_media_type=?, level=?, items=?, updated_at=? WHERE id=?",
        (_text(card.get("title"), 80) or "Herói", background,
         json.dumps(_clean_sheet(sheet), ensure_ascii=False), _text(card.get("portrait_prompt"), 2000),
         character_catalog._voice(conn, owner, card.get("voice")), portrait,
         "image/png" if portrait else "", level, json.dumps(items, ensure_ascii=False), now, hero_id))
    return get(conn, owner, hero_id)


def update(conn, owner: str, hero_id: str, changes: dict) -> dict:
    """Renomeia ou edita. Só os campos enviados mudam."""
    from app import character_catalog
    row = _row(conn, owner, hero_id)
    sets, params = [], []
    if changes.get("name") is not None:
        name = _text(changes["name"], 80)
        if not name:
            raise GameError.bad_request("invalid_name", "Dê um nome ao herói.")
        sets.append("name=?"); params.append(name)
    if changes.get("background") is not None:
        sets.append("background=?"); params.append(_text(changes["background"], 4000))
    if changes.get("voice") is not None:
        voice = _text(changes["voice"], 160)
        if voice:
            character_catalog.require_voice(conn, owner, voice)
        sets.append("voice=?"); params.append(voice)
    sheet = npc_assets.parse_sheet(row["sheet"])
    touched = False
    for key, field in (("class", "class_role"), ("appearance", "appearance")):
        if changes.get(field) is not None:
            value = _text(changes[field], 4000 if key == "appearance" else 80)
            if value:
                sheet[key] = value
            else:
                sheet.pop(key, None)
            touched = True
    if touched:
        sets.append("sheet=?"); params.append(json.dumps(sheet, ensure_ascii=False))
    if changes.get("forget_progress"):
        sets.extend(("level=?", "items=?")); params.extend((1, "[]"))
    if sets:
        sets.append("updated_at=?"); params.append(db.utcnow())
        conn.execute(f"UPDATE saved_heroes SET {', '.join(sets)} WHERE id=?", (*params, hero_id))
    return get(conn, owner, hero_id)


def _unlink(path: str) -> None:
    found = _portrait_file(path) if path else None
    if found is not None:
        found.unlink(missing_ok=True)


def delete(conn, owner: str, hero_id: str) -> None:
    row = _row(conn, owner, hero_id)
    conn.execute("DELETE FROM saved_heroes WHERE id=?", (hero_id,))
    _unlink(row["portrait_path"])


def carry_allowed(sim: dict | None) -> bool:
    return bool((sim or {}).get("hero_carry"))


def apply(conn, adventure_id: str, user: str, hero_id: str, sim: dict, pack: dict | None) -> dict:
    """Põe o herói salvo como personagem de `user` nesta aventura. Devolve o card.

    Muda `sim` (quem chama grava). Nível e itens só entram com `sim["hero_carry"]`.
    """
    from app import character_catalog, image_client, portrait_history
    from app.sim import gear, premade, progress, rules, state as sim_state
    row = _row(conn, user, hero_id)
    hero = _view(row)
    if not premade.custom_allowed(sim):
        raise GameError.bad_request("premade_required", "Este mundo só aceita os personagens prontos dele.")
    existing = (sim.get("actors") or {}).get(sim_state.actor_key(user))
    if isinstance(existing, dict) and not premade.pristine(existing):
        raise GameError(409, "character_locked", "Seu personagem já começou esta aventura.")
    (sim.get("actors") or {}).pop(sim_state.actor_key(user), None)
    stats = hero["sheet"].get("stats") if isinstance(hero["sheet"].get("stats"), dict) else {}
    actor = rules.ensure_actor(sim, pack, user, hero["name"], stats)
    actor["background"] = hero["background"]
    actor["hero_id"] = hero["id"]
    if carry_allowed(sim):
        for item in hero["items"]:
            rules._add_item(actor, item["name"], item["qty"])
        cfg = progress.settings(sim)
        level = max(1, min(hero["level"], progress.max_level(cfg, pack)))
        missing = progress.xp_for(level, cfg, pack) - int(actor.get("xp") or 0)
        if level > 1 and missing > 0:
            progress.gain(sim, actor, pack, missing)
        gear.refresh(sim, actor, pack)
    sheet = {**hero["sheet"], "stats": actor.get("abilities") or stats}
    card = db.upsert_player_character(
        conn, adventure_id, user, title=hero["name"], entry=hero["background"],
        sheet=json.dumps(sheet, ensure_ascii=False), portrait_prompt=hero["portrait_prompt"])
    voice = character_catalog._voice(conn, user, hero["voice"])
    if voice and voice != card.get("voice"):
        card = db.update_card(conn, adventure_id, card["id"], {"voice": voice}) or card
    path = _portrait_file(row["portrait_path"]) if row["portrait_path"] else None
    if path is not None:
        image_id = db.new_id()
        stored = image_client._save_png(
            image_client.effective_settings(conn), adventure_id, image_id, path.read_bytes())
        db.insert_image(conn, adventure_id=adventure_id, action_seq=-1, file_path=stored,
                        provider=portrait_history.UPLOAD_PROVIDER, image_id=image_id,
                        kind="portrait", ref_id=card["id"])
        db.set_card_portrait(conn, card["id"], image_id, anchor_id=image_id)
    return db.get_card(conn, adventure_id, card["id"]) or card


def place(conn, adventure_id: str, user: str, hero_id: str) -> dict:
    """Herói salvo vira o personagem de `user` numa aventura que já existe.

    Lê o estado do motor, aplica o herói (`apply`) e grava. Devolve o card e se
    nível e itens vieram junto (regra do anfitrião). Quem chama cuida da
    transação e de quem pode ver a aventura.
    """
    from app.sim import packs, quests, state as sim_state
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure:
        raise GameError.not_found("Aventura não encontrada.")
    sim = sim_state.load(adventure)
    pack = packs.load_pack(sim["pack"]) if sim.get("pack") else None
    try:
        card = apply(conn, adventure_id, user, hero_id, sim, pack)
    except quests.QuestError as exc:
        raise GameError.bad_request(exc.code, exc.message) from exc
    db.set_sim_state(conn, adventure_id, sim)
    return {"card": card, "carried": carry_allowed(sim)}
