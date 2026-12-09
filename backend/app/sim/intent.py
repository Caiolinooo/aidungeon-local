"""Uma chamada LLM `sim_intent` transforma a frase do jogador em intenção estruturada.

Falha de rede, de JSON ou de prazo devolve None: o turno segue só com narração.
"""

from __future__ import annotations

import json
import logging
import re

from app import llm_client, npc_assets

log = logging.getLogger("aidungeon.sim.intent")

INTENT_KINDS = ("attack", "skill", "save", "use_item", "equip", "buy", "sell", "take", "rest", "accept_quest", "deliver", "none")
TOUGHNESS = ("weak", "normal", "tough", "boss")
DIFFICULTY = ("trivial", "easy", "medium", "hard", "very_hard")
ACTIVITIES = ("eat", "drink", "feed", "sleep", "rest", "wash", "social", "fun", "work", "bladder", "other")
SHOCKS = ("none", "minor", "major", "severe")
_ABILITIES = ("str", "dex", "con", "int", "wis", "cha")
_ADV = ("adv", "dis", "")

_SYSTEM = """Classifique a ação do jogador em JSON estrito, sem markdown e sem texto fora do objeto.
Chaves obrigatórias:
{"kind":"attack|skill|save|use_item|equip|buy|sell|take|rest|accept_quest|deliver|none","ability":"str|dex|con|int|wis|cha|","skill":"","target":"","toughness":"weak|normal|tough|boss","hostile":false,"weapon":"","item":"","gold":0,"difficulty":"trivial|easy|medium|hard|very_hard","advantage":"adv|dis|","minutes":30,"activity":"eat|drink|feed|sleep|rest|wash|social|fun|work|bladder|other","shock":"none|minor|major|severe","heal":false,"power":"","creature":""}
Regras:
- kind "none" para fala, exploração sem risco ou ação sem resultado incerto.
- minutes é o tempo realista da ação, inteiro de 1 a 720.
- Nunca invente um alvo que a ação não citou. target vazio se não houver alvo.
- toughness só quando o ataque é contra uma criatura que ainda não está em inimigos_conhecidos.
- hostile true quando o alvo luta de volta (inimigo, guarda, fera, rival armado); false para alvo indefeso, rendido, adormecido, treino ou objeto.
- Em buy/sell, target é o nome do comerciante mencionado. Use deliver para entregar um item de missão e accept_quest para aceitar uma missão; target é o NPC destinatário.
- gold é o preço plausível em moedas quando kind é buy; 0 nos outros casos.
- shock só para horror cósmico ou trauma; nos outros casos "none".
- activity "drink" é beber; "feed" só quando o personagem se alimenta do que a natureza dele pede (sangue, almas).
- heal true só se a ação é claramente de curar.
- advantage "adv" ou "dis" só se a própria ação descreve vantagem ou desvantagem; senão "".
- ability é a habilidade d20 mais próxima (força, destreza, constituição, inteligência, sabedoria, carisma). Vazio se não couber. Se vier nomes_dos_atributos, o mundo chama a habilidade pelo nome dado; responda com a chave.
- skill é um nome curto de perícia (Atletismo, Furtividade, Luta) ou "".
- weapon e item são o texto do objeto citado, ou "".
- kind "equip" quando o jogador veste, empunha ou equipa um item do inventário (item = o item).
- power é o nome de um poder de personagem.poderes que a ação usa de forma clara, ou "".
- creature é o tipo de tipos_de_criatura que melhor descreve o alvo de um ataque novo, ou "".
- kind "sell" quando o jogador vende um item do inventário (item = o item, gold = o preço pedido ou 0).
- item é o nome curto de um objeto (até seis palavras), nunca a frase da ação. Falar, sussurrar, chamar ou tocar alguém não usa item: kind "none".
"""

# Kinds que só valem com o nome de um objeto em `item`.
_ITEM_KINDS = ("use_item", "equip", "sell", "take", "buy", "deliver")
_ITEM_MAX_WORDS = 6
_SENTENCE_BREAK = re.compile(r"[.!?]\s+[^\W\d]")


def _is_sentence(item: str, action: str) -> bool:
    """O modelo devolveu a fala do jogador no lugar do nome de um objeto."""
    words = item.split()
    if len(words) > _ITEM_MAX_WORDS:
        return True
    if len(words) < 4:
        return False
    if _SENTENCE_BREAK.search(item):
        return True
    return " ".join(action.split()).casefold().strip(" .!?") == item.casefold().strip(" .!?")


def drop_false_item(intent: dict, action: str, inventory=()) -> dict:
    """Fala classificada como uso de item vira "none": o turno segue com a narração.

    Em produção (03/12/2026) "falar no ouvido dela, vamos. Vc e minha agr" voltou
    como use_item com a frase inteira em `item`, e o turno foi recusado com
    "Você não tem '...' no inventário". O que está no inventário nunca é descartado.
    """
    item = (intent.get("item") or "").casefold()
    owned = any(isinstance(name, str) and name.strip() and name.casefold() in item
                for name in inventory or ())
    if intent.get("kind") in _ITEM_KINDS and not owned and _is_sentence(intent.get("item") or "", action or ""):
        log.info("sim intent: %s com frase no lugar do item; segue sem mecânica", intent["kind"])
        return {**intent, "kind": "none", "item": "", "gold": 0}
    return intent


def _clip(value, limit: int = 80) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _as_int(value, default: int) -> int:
    if isinstance(value, bool) or value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize(raw: dict | None) -> dict:
    """Sempre devolve todas as chaves, com valor dentro das constantes."""
    data = raw if isinstance(raw, dict) else {}
    kind = data.get("kind")
    if kind not in INTENT_KINDS:
        kind = "none"
    ability = data.get("ability") if data.get("ability") in _ABILITIES else ""
    toughness = data.get("toughness") if data.get("toughness") in TOUGHNESS else "normal"
    difficulty = data.get("difficulty") if data.get("difficulty") in DIFFICULTY else "medium"
    advantage = data.get("advantage") if data.get("advantage") in _ADV else ""
    activity = data.get("activity") if data.get("activity") in ACTIVITIES else "other"
    shock = data.get("shock") if data.get("shock") in SHOCKS else "none"
    hostile = data.get("hostile") is True
    heal = data.get("heal") is True
    minutes = _as_int(data.get("minutes"), 30)
    minutes = max(1, min(720, minutes))
    gold = _as_int(data.get("gold"), 0)
    gold = max(0, min(100000, gold))
    return {
        "kind": kind,
        "ability": ability,
        "skill": _clip(data.get("skill")),
        "target": _clip(data.get("target")),
        "toughness": toughness,
        "hostile": hostile,
        "weapon": _clip(data.get("weapon")),
        "item": _clip(data.get("item")),
        "gold": gold,
        "difficulty": difficulty,
        "advantage": advantage,
        "minutes": minutes,
        "activity": activity,
        "shock": shock,
        "heal": heal,
        "power": _clip(data.get("power"), 60),
        "creature": _clip(data.get("creature"), 60),
    }


def classify(text: str, actor_view: dict, foes: list[str], pack: dict | None,
             llm_cfg: dict, transport, cfg: dict, cancel=None,
             creature_types: list[str] | None = None,
             attribute_names: dict | None = None) -> dict | None:
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": json.dumps({
            "acao": text,
            "personagem": actor_view,
            "inimigos_conhecidos": foes,
            "habilidades": pack.get("abilities") if isinstance(pack, dict) else None,
            **({"tipos_de_criatura": creature_types} if creature_types else {}),
            **({"nomes_dos_atributos": attribute_names} if attribute_names else {}),
        }, ensure_ascii=False)},
    ]
    try:
        reply = llm_client.chat_completion(
            llm_client.role_config(llm_cfg, "sim_intent"), messages, role="sim_intent", temperature=0.1,
            max_tokens=int(cfg.get("max_tokens", 220)),
            timeout_s=cfg.get("timeout_seconds", 20),
            transport=transport, cancel=cancel,
        )
        owned = actor_view.get("inventory") if isinstance(actor_view, dict) else None
        return drop_false_item(normalize(npc_assets._extract_json(reply)), text, owned or ())
    except llm_client.LlmCancelled:
        raise
    except Exception:
        log.warning("sim intent: classificação falhou", exc_info=True)
        return None
