"""Perguntar ao narrador, fora da ficção.

O jogador pergunta sobre as regras, o mundo ou o que já aconteceu e recebe uma
resposta direta. Não é um turno: nada é gravado (nem ação, nem memória, nem
evento) e a história não anda. A conversa fica só no navegador de quem pergunta
e volta no pedido seguinte como `history`.

O material da resposta é o que aquela pessoa já pode ver na mesa: resumo, os
últimos turnos, a própria ficha e os cards que a lista de cards mostra a ela.
Local na névoa e fatos privados de NPC ficam de fora para quem não é o dono.
"""

from __future__ import annotations

import json

from app import db, npc_assets, world_map

MAX_QUESTION = 600
MAX_ANSWER = 2400
MAX_HISTORY = 6
MAX_TOKENS = 420
_TURNS = 10
_TURN_CHARS = 1200
_CARDS = 30
_CARD_CHARS = 500
_CARDS_BUDGET = 9000

SYSTEM = (
    "Você é o narrador desta aventura respondendo, fora da ficção, a uma pergunta do jogador "
    "sobre as regras, o mundo ou o que já aconteceu. Responda direto e curto, no idioma da "
    "pergunta, usando só o material abaixo. Não narre cena nova, não avance a história, não "
    "decida ações de ninguém e não invente fatos. Se a resposta não está no material, diga "
    "que isso ainda não foi estabelecido na história."
)


def _clip(value, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def visible_cards(conn, adventure: dict, viewer: str) -> list[dict]:
    """Os cards que a rota de cards mostra a esta pessoa.

    O dono vê todos. Os outros não veem local que o mapa ainda esconde.
    """
    cards = db.list_cards(conn, adventure["id"])
    if db.is_adventure_owner(adventure, viewer):
        return cards
    return [
        card for card in cards
        if (card.get("type") or "") != "location"
        or world_map.location_visible(conn, adventure["id"], card["id"], viewer=viewer)
    ]


def _ranked(cards: list[dict], question: str, recent: str) -> list[dict]:
    """Primeiro o que a pergunta cita, depois o que a cena recente cita, depois o fixado."""
    asked, scene = question.casefold(), recent.casefold()

    def names(card: dict) -> list[str]:
        raw = [card.get("title") or "", *(card.get("triggers") or [])]
        return [str(name).strip().casefold() for name in raw if len(str(name).strip()) >= 3]

    def rank(card: dict) -> int:
        keys = names(card)
        if any(key in asked for key in keys):
            return 0
        if any(key in scene for key in keys):
            return 1
        return 2 if card.get("pinned") else 3

    return sorted(cards, key=rank)


def _rules(adventure: dict) -> dict:
    from app.sim import state as sim_state, world
    sim = sim_state.load(adventure)
    out: dict = {}
    if sim.get("pack"):
        out["sistema"] = str(sim["pack"])
    if isinstance(sim.get("mode"), str) and sim["mode"]:
        out["modo"] = world.mode(sim).get("name") or sim["mode"]
    if adventure.get("character_rules"):
        out["regras_de_personagem"] = _clip(adventure["character_rules"], 800)
    if adventure.get("turn_mode"):
        out["turnos"] = "os jogadores agem um por vez"
    return out


def world_prompt(adventure: dict) -> str:
    """`ask_narrator_prompt` do mundo: entra antes da instrução padrão."""
    from app.sim import state as sim_state, world
    value = world.section(sim_state.load(adventure), "ask_narrator_prompt")
    return value.strip()[:800] if isinstance(value, str) else ""


def build_messages(conn, adventure: dict, viewer: str, question: str,
                   history: list[dict] | None = None) -> list[dict]:
    """Mensagens do pedido. Só leitura."""
    adventure_id = adventure["id"]
    actions = [a for a in db.list_actions(conn, adventure_id) if (a.get("type") or "") != "see"]
    turns = [(a.get("text") or "").strip()[-_TURN_CHARS:] for a in actions[-_TURNS:]]
    turns = [text for text in turns if text]
    cards = []
    used = 0
    for card in _ranked(visible_cards(conn, adventure, viewer), question, "\n".join(turns))[:_CARDS]:
        row = {"nome": _clip(card.get("title"), 80), "tipo": card.get("type") or "other",
               "texto": _clip(card.get("entry"), _CARD_CHARS)}
        used += len(row["texto"]) + len(row["nome"])
        if used > _CARDS_BUDGET:
            break
        cards.append(row)
    material: dict = {
        "aventura": _clip(adventure.get("title"), 120),
        "premissa": _clip(adventure.get("plot_essentials"), 1500),
        "resumo_ate_aqui": _clip(adventure.get("story_summary"), 2500),
        "regras": _rules(adventure),
        "cards": cards,
        "ultimos_turnos": turns,
    }
    player = db.player_character(conn, adventure_id, viewer) if viewer else None
    if player:
        sheet = npc_assets.parse_sheet(player.get("sheet") or "")
        # Ficha enxuta: só o que tem valor, até caber.
        filled, size = {}, 0
        for key, value in sheet.items():
            if value in ("", None, [], {}):
                continue
            size += len(json.dumps(value, ensure_ascii=False))
            if size > 1500:
                break
            filled[key] = value
        material["personagem_de_quem_pergunta"] = {
            key: value for key, value in (
                ("nome", _clip(player.get("title"), 80)),
                ("texto", _clip(player.get("entry"), 600)),
                ("ficha", filled),
            ) if value
        }
    system = "\n\n".join(part for part in (world_prompt(adventure), SYSTEM) if part)
    messages = [{"role": "system", "content": system + "\n\nMaterial:\n"
                 + json.dumps({k: v for k, v in material.items() if v}, ensure_ascii=False)}]
    for row in (history or [])[-MAX_HISTORY:]:
        asked = _clip(row.get("question"), MAX_QUESTION)
        said = _clip(row.get("answer"), MAX_ANSWER)
        if asked and said:
            messages.append({"role": "user", "content": asked})
            messages.append({"role": "assistant", "content": said})
    messages.append({"role": "user", "content": _clip(question, MAX_QUESTION)})
    return messages
