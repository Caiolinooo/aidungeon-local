"""Mídia de mundo antes de existir aventura: arte das fichas do cenário.

O autor pede a arte de um NPC ou de um local no editor de cenário. O pedido
entra na fila de mídia (`media_jobs`), o arquivo fica em `media_images` e o id
é gravado na ficha (`image_id`). Ao criar uma aventura desse mundo,
`install_card_art` copia a arte para a aventura: o retrato já é o do card e a
ilustração já é a do local, então a primeira cena abre com arte pronta.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from app import db, media_jobs, media_store
from app.errors import GameError
from app.sim.state import fold

log = logging.getLogger("aidungeon.world_media")

_LOCATION_TYPES = {"location", "lugar", "local", "place", "locais", "lugares", "cidade", "regiao"}
_CHARACTER_TYPES = {"character", "personagem", "npc", "pessoa", "char", "personagens"}
LOCATION_SIZE = (1344, 768)


def card_media_kind(card_type: str | None) -> str:
    """'portrait' para personagem, 'location' para lugar, '' para o resto."""
    key = fold(card_type or "")
    if key in _LOCATION_TYPES:
        return "location"
    if key in _CHARACTER_TYPES:
        return "portrait"
    return ""


def card_key(title: str | None) -> str:
    return " ".join(fold(title or "").split())[:120]


def art_prompt(kind: str, title: str, entry: str = "", style: str = "", custom: str = "") -> str:
    """Pedido em português; o executor traduz, como nos outros jobs de imagem."""
    if custom.strip():
        bits = [custom.strip()[:900]]
    elif kind == "location":
        bits = [f"Ilustração do lugar: {title}", " ".join((entry or "").split())[:500],
                "paisagem ampla, sem pessoas, sem texto"]
    else:
        bits = [f"Retrato de personagem: {title}", " ".join((entry or "").split())[:500],
                "busto, olhando para a câmera, fundo neutro, sem texto"]
    if style.strip():
        bits.append(style.strip()[:200])
    return ". ".join(bit for bit in bits if bit)[:1400]


def set_card_image(conn, scenario_id: str, title: str, image_id: str, author: str = "") -> bool:
    """Grava `image_id` na ficha do cenário que tem este título, se ela existe.
    A troca de arte entra no histórico do cenário na hora."""
    scenario = db.get_scenario(conn, scenario_id)
    if not scenario:
        return False
    key = card_key(title)
    cards = [dict(card) if isinstance(card, dict) else card for card in scenario["story_cards"]]
    hit = False
    for card in cards:
        if isinstance(card, dict) and key and card_key(card.get("title")) == key:
            card["image_id"] = image_id
            hit = True
    if hit:
        from app import scenario_store
        with scenario_store.recorded(conn, scenario_id, author):
            conn.execute("UPDATE scenarios SET story_cards=?, updated_at=? WHERE id=?",
                         (json.dumps(cards, ensure_ascii=False), db.utcnow(), scenario_id))
    return hit


def request_generation(conn, scenario: dict, *, owner: str, title: str, card_type: str,
                       entry: str = "", prompt: str = "") -> dict:
    kind = card_media_kind(card_type)
    if not kind:
        raise GameError(422, "card_has_no_art",
                        "Só fichas de personagem ou de lugar recebem imagem.")
    if not title.strip():
        raise GameError.bad_request("validation_error", "Dê um título à ficha antes de gerar a imagem.")
    payload = {
        "title": title.strip()[:200], "kind": kind,
        "prompt": art_prompt(kind, title.strip(), entry, scenario.get("image_style") or "", prompt),
    }
    return media_jobs.enqueue(conn, "card_image", owner=owner, scenario_id=scenario["id"],
                              ref=card_key(title), payload=payload)


def scenario_image_settings(conn, scenario: dict | None) -> dict:
    """Config de imagem com os LoRAs de estilo do mundo do cenário na frente
    dos LoRAs do modelo, como a arte dentro do jogo (image_client.effective_settings
    com aventura). LoRA que este ComfyUI não tem fica de fora."""
    from app import image_client
    from app.sim import world
    cfg = image_client.effective_settings(conn)
    if (cfg.get("provider") or "") != "comfyui":
        return cfg
    config = (scenario or {}).get("world_config")
    try:
        wanted = world.clean_loras((config or {}).get("image_loras") or []) if isinstance(config, dict) else []
    except ValueError:
        wanted = []
    if not wanted:
        return cfg
    have = image_client.installed_loras(cfg)
    extra = wanted if have is None else [item for item in wanted if item["name"] in have]
    if extra:
        names = {item["name"] for item in extra}
        cfg["comfyui_loras"] = extra + [
            item for item in cfg.get("comfyui_loras") or [] if item.get("name") not in names]
        triggers = [item["trigger"] for item in extra if item.get("trigger")]
        if triggers:
            cfg["lora_trigger"] = ", ".join(triggers)
    return cfg


@media_jobs.executor("card_image")
def _execute_card_image(job: dict, transport: Any) -> dict:
    from app import image_client, image_english, settings_store
    payload = job.get("payload") or {}
    prompt = str(payload.get("prompt") or "").strip()
    kind = payload.get("kind") or "portrait"
    scenario_id = job.get("scenario_id") or ""
    if not prompt or not scenario_id:
        raise GameError(500, "generation_failed", "A tarefa de imagem da ficha ficou sem prompt.")
    with db.session() as conn:
        # Com os LoRAs de estilo do mundo, como a arte dentro do jogo.
        img_cfg = scenario_image_settings(conn, db.get_scenario(conn, scenario_id))
        llm_cfg = settings_store.effective_llm_settings(conn)
    if not img_cfg["enabled"]:
        raise GameError(503, "image_generation_disabled",
                        "A geração de imagens está desligada nas Configurações.")
    english = image_english.render_english(prompt, transport=transport, llm_cfg=llm_cfg)
    width, height = LOCATION_SIZE if kind == "location" else (None, None)
    image_id = db.new_id()
    meta = image_client.generate_image(
        img_cfg, english, adventure_id=f"world-{scenario_id}", image_id=image_id,
        transport=transport, width=width, height=height,
        negative_extra="person, people, human, face, text" if kind == "location" else "")
    with db.session() as conn:
        if not media_jobs.still_running(conn, job["id"]) or not db.get_scenario(conn, scenario_id):
            # Cancelado ou cenário apagado no meio: o arquivo não fica.
            try:
                media_store.likeness.stored_image_path(meta["file_path"]).unlink(missing_ok=True)
            except OSError:
                pass
            raise media_jobs.Canceled()
        conn.execute(
            "INSERT INTO media_images(id, owner, scope, scenario_id, kind, title, prompt,"
            " file_path, provider, width, height, media_type, created_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (image_id, job.get("owner") or "", "scenario", scenario_id, kind,
             str(payload.get("title") or "")[:200], english[:2000], meta["file_path"],
             meta["provider"], meta["width"], meta["height"], "image/png", db.utcnow()))
        linked = set_card_image(conn, scenario_id, payload.get("title") or "", image_id,
                                job.get("owner") or "")
        image = media_store.get_media_image(conn, image_id)
    return {"image": media_store.public_media_image(image), "title": payload.get("title") or "",
            "kind": kind, "linked": linked}


def store_card_image(conn, scenario: dict, *, owner: str, title: str, card_type: str,
                     png: bytes, width: int | None, height: int | None,
                     provider: str, prompt: str = "") -> dict:
    """Upload ou imagem da galeria: fica pronta na hora, sem fila."""
    kind = card_media_kind(card_type)
    if not kind:
        raise GameError(422, "card_has_no_art",
                        "Só fichas de personagem ou de lugar recebem imagem.")
    image = media_store.save_media_image(
        conn, png, owner=owner, scope="scenario", scenario_id=scenario["id"], kind=kind,
        title=title.strip(), prompt=prompt, provider=provider, width=width, height=height)
    set_card_image(conn, scenario["id"], title, image["id"], owner)
    return image


def install_card_art(conn, adventure_id: str, created: dict, source: dict) -> None:
    """Copia a arte da ficha do mundo para o card recém-criado da aventura.

    Falha aqui (arquivo sumido, disco) não impede a aventura de nascer: o
    card fica sem arte e os jobs de criação pintam como antes.
    """
    image_id = str((source or {}).get("image_id") or "")
    if not image_id:
        return
    kind = "location" if (created.get("type") or "") == "location" else (
        "portrait" if (created.get("type") or "") == "character" else "")
    if not kind:
        return
    try:
        image = media_store.copy_media_into_adventure(
            conn, image_id, adventure_id, kind=kind, ref_id=created["id"])
        if not image:
            return
        if kind == "location":
            from app import world_map
            world_map.attach_location_image(conn, adventure_id, created["id"], image["id"],
                                            state_key=f"world:{image_id}")
        else:
            db.set_card_portrait(conn, created["id"], image["id"], anchor_id=image["id"])
    except Exception:
        log.warning("mídia de mundo: arte da ficha %r não foi copiada", created.get("title"),
                    exc_info=True)
