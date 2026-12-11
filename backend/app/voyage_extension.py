"""Bloco de extensão deste jogo dentro de um documento de mundo V38.

O V38 não tem lugar para lojas, clima, sobrevivência, vida dos NPCs, fartura,
rotas do mapa, mods, LoRAs, regras, flags e outras seções nativas. Para elas
não se perderem em exportar e importar de volta aqui, a exportação grava um
bloco só, `initialGameState.aidungeonLocal` (o contrato declara
`initialGameState` com `additionalProperties: true`):

    {"format": "aidungeon-local.world-extension", "version": 1, "origin": "native" | "overlay",
     "world":    {seção sem lugar no V38: valor (null = a seção foi apagada)},
     "mapped":   {seção que o V38 representa com perda: {"value": …, "seen": sha256}},
     "scenario": {ai_instructions, authors_note, image_style, third_person},
     "cards":    {id da ficha: {"card": ficha nativa, "seen": sha256}},
     "extra_cards": [fichas de tipo que o V38 não tem]}

`seen` é o resumo do que a importação lê da parte V38 no momento da
exportação. Se alguém editar o arquivo fora daqui (no Studio do Voyage), o
resumo não bate e vale o que está no V38: a cópia nativa daquela seção é
descartada com aviso, nunca sobrescreve a edição.

Imagens não viajam neste arquivo (`image_id` sai das fichas): quem leva mídia
é o pacote do cenário.
"""
from __future__ import annotations

import hashlib
import json

from app.sim import world, world_ids
from app.voyage_creator import EXTENSION_KEY as KEY

FORMAT = "aidungeon-local.world-extension"
VERSION = 1
# Seções nativas que a exportação V38 escreve em entidades ou seções do documento.
MAPPED = (
    "narrator", "success_levels", "relationship_stages", "skill_settings", "game_modes", "default_mode",
    "level_progression", "items", "item_settings", "resources", "traits", "powers", "trait_categories",
    "location_settings", "encounters", "death", "end_game", "premade_characters", "character_creation",
    "npc_types", "regions", "realms", "attribute_names", "voices", "ai_tasks", "factions", "arcs", "events",
    "quests", "triggers", "quest_guidance", "replacements", "start_setups", "random_names", "archetypes",
    "author_seeds", "tips",
)
# Campos do cenário sem lugar no V38: (campo, limite de caracteres).
SCENARIO_TEXT = (("ai_instructions", 60000), ("authors_note", 20000), ("image_style", 4000))
_EXPORTED_CARD_TYPES = ("character", "location", "other", "skill")
_MAX_EXTRA_CARDS = 400


def native_only() -> tuple[str, ...]:
    """Chaves do mundo que só existem aqui: tudo que o motor conhece e o V38 não leva."""
    return tuple(key for key in world.KNOWN_KEYS if key not in MAPPED and key != "format_version")


def _canon(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value) -> str:
    return hashlib.sha256(_canon(value).encode("utf-8")).hexdigest()


def _plain_card(card: dict) -> dict:
    """A ficha sem o que é desta instalação (a imagem fica no banco daqui)."""
    out = {key: value for key, value in card.items() if key != "image_id"}
    out["sheet"] = world_ids._sheet(card)
    return out


def _empty(value) -> bool:
    return value in (None, "", [], {})


# --- exportar ------------------------------------------------------------------

def build(scenario: dict, config: dict, trial: tuple[dict, dict], origin: str) -> dict | None:
    """O bloco para este cenário, dado o que a importação lê do documento sem bloco.

    `trial` é (cenário, mundo) da leitura do documento já exportado. Só entra
    o que essa leitura não devolve igual. Sem nada a levar, devolve None.
    """
    seen_scenario, seen_config = trial
    block: dict = {"format": FORMAT, "version": VERSION, "origin": origin}
    native = native_only()
    carried, mapped = {}, {}
    for key in world.KNOWN_KEYS:
        if key == "format_version":
            continue
        now, seen = config.get(key), seen_config.get(key)
        if _canon(now) == _canon(seen) or (_empty(now) and _empty(seen)):
            continue
        if key in native:
            carried[key] = now
        else:
            mapped[key] = {"value": now, "seen": digest(seen)}
    if carried:
        block["world"] = carried
    if mapped:
        block["mapped"] = mapped

    extra = {}
    for field, _limit in SCENARIO_TEXT:
        if isinstance(scenario.get(field), str) and scenario[field].strip():
            extra[field] = scenario[field]
    if scenario.get("third_person"):
        extra["third_person"] = True
    if extra:
        block["scenario"] = extra

    seen_cards = {world_ids.card_id(card): card for card in seen_scenario.get("story_cards") or []}
    cards, extra_cards = {}, []
    for card in scenario.get("story_cards") or []:
        if not isinstance(card, dict):
            continue
        plain = _plain_card(card)
        ident = world_ids.card_id(card)
        if card.get("type") not in _EXPORTED_CARD_TYPES:
            extra_cards.append(plain)
        elif ident in seen_cards and _canon(plain) != _canon(_plain_card(seen_cards[ident])):
            cards[ident] = {"card": plain, "seen": digest(_plain_card(seen_cards[ident]))}
    if cards:
        block["cards"] = cards
    if extra_cards:
        block["extra_cards"] = extra_cards
    return block if len(block) > 3 else None


def summary(block: dict | None) -> dict | None:
    """O que o relatório de exportação diz que foi no bloco."""
    if not block:
        return None
    return {"key": KEY, "world": sorted(block.get("world") or {}), "mapped": sorted(block.get("mapped") or {}),
            "scenario": sorted(block.get("scenario") or {}),
            "cards": len(block.get("cards") or {}) + len(block.get("extra_cards") or [])}


# --- importar ------------------------------------------------------------------

def _card(raw) -> dict | None:
    """Ficha vinda do arquivo, pela mesma validação das rotas de cenário."""
    from app.schemas import StoryCardUpsert
    if not isinstance(raw, dict):
        return None
    try:
        card = StoryCardUpsert.model_validate(raw).model_dump(exclude_none=True)
    except ValueError:
        return None
    card.pop("image_id", None)
    if not all(isinstance(card.get(key), str) and card[key].strip() for key in ("title", "type")):
        return None
    card.setdefault("entry", "")
    card.setdefault("triggers", [])
    card.setdefault("sheet", {})
    return card


def apply(block, scenario: dict, clean: dict, warnings: list[str]) -> tuple[dict, dict] | None:
    """Sobrepõe o bloco à leitura do V38. Devolve (mundo, resumo) ou None se não há o que aplicar.

    `scenario` é alterado no lugar (campos e fichas); `clean` não. O mundo
    devolvido ainda precisa passar pela validação: o bloco vem de um arquivo.
    """
    if not isinstance(block, dict) or block.get("format") != FORMAT:
        warnings.append(f"{KEY}: bloco de extensão de formato desconhecido, ignorado.")
        return None
    if type(block.get("version")) is not int or block["version"] > VERSION:
        warnings.append(f"{KEY}: bloco de extensão de uma versão mais nova que este servidor, ignorado.")
        return None
    merged = dict(clean)
    applied = {"world": [], "mapped": [], "stale": [], "scenario": [], "cards": 0,
               "origin": "native" if block.get("origin") == "native" else "overlay"}
    native = native_only()
    carried = block.get("world") if isinstance(block.get("world"), dict) else {}
    for key in native:
        if key not in carried:
            continue
        if carried[key] is None:
            merged.pop(key, None)
        else:
            merged[key] = carried[key]
        applied["world"].append(key)
    mapped = block.get("mapped") if isinstance(block.get("mapped"), dict) else {}
    for key in MAPPED:
        spec = mapped.get(key)
        if not isinstance(spec, dict) or "value" not in spec:
            continue
        if spec.get("seen") != digest(clean.get(key)):
            # O arquivo V38 mudou depois da exportação: a edição feita fora vale.
            applied["stale"].append(key)
            continue
        if spec["value"] is None:
            merged.pop(key, None)
        else:
            merged[key] = spec["value"]
        applied["mapped"].append(key)
    if applied["stale"]:
        warnings.append("Seções editadas no arquivo V38 depois da exportação; vale o que está no arquivo: "
                        + ", ".join(applied["stale"]) + ".")

    extra = block.get("scenario") if isinstance(block.get("scenario"), dict) else {}
    for field, limit in SCENARIO_TEXT:
        if isinstance(extra.get(field), str) and extra[field].strip():
            scenario[field] = extra[field][:limit]
            applied["scenario"].append(field)
    if extra.get("third_person") is True:
        scenario["third_person"] = True
        applied["scenario"].append("third_person")

    cards = block.get("cards") if isinstance(block.get("cards"), dict) else {}
    out = []
    for card in scenario.get("story_cards") or []:
        spec = cards.get(world_ids.card_id(card))
        native_card = _card(spec.get("card")) if isinstance(spec, dict) else None
        if native_card is not None and spec.get("seen") == digest(_plain_card(card)) \
                and world_ids.card_id(native_card) == world_ids.card_id(card):
            out.append(native_card)
            applied["cards"] += 1
        else:
            out.append(card)
    taken = {world_ids.card_id(card) for card in out}
    extra_cards = block.get("extra_cards") if isinstance(block.get("extra_cards"), list) else []
    for raw in extra_cards[:_MAX_EXTRA_CARDS]:
        card = _card(raw)
        # Só tipos que o V38 não tem: os outros entram pelas entidades do documento.
        ident = world_ids.card_id(card) if card else ""
        if card is None or card.get("type") in _EXPORTED_CARD_TYPES or (ident and ident in taken):
            continue
        taken.add(ident)
        out.append(card)
        applied["cards"] += 1
    scenario["story_cards"] = out
    return merged, applied
