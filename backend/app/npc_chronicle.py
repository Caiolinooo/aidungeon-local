"""Registro vivo dos NPCs.

Depois de cada resposta da IA, um passe lê o trecho e os cards que já existem.
Quem entrou na história ganha um card. Lugar, facção e item também, só com o
que o texto já estabeleceu. Morte, parentesco, decisão ou ferimento vão para
a ficha, e um delta pequeno mexe no atributo quando o texto justifica.

A aparência já gravada não muda, a menos que o passe marque look_changed
(cicatriz, transformação). Roupa pode mudar. O protagonista do Plot não vira card.
Aventura sem plot ganha plot_essentials neste passe, a partir da abertura.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from typing import Any

from app import (body_state, canon, db, events, jobs, likeness, llm_client, npc_assets,
                 settings_store, text_facts, ui_runtime, world_facts)

log = logging.getLogger("aidungeon.npc_chronicle")

_STATUSES = ("alive", "dead", "missing", "injured", "imprisoned")

_SYSTEM = """You keep the registry of an interactive fiction game.
Read the recent passage and the existing cards. Return STRICT JSON only:
{
  "plot_essentials": "only when the protagonist block is empty: who the player is, where they are, and the tone, using only the passage. Otherwise an empty string",
  "characters": [
    {
      "name": "canonical name",
      "aliases": ["short name"],
      "existing_title": "exact title of a card already listed, or empty if this person is new",
      "summary": "who they are, 1-2 sentences, only facts the story has established",
      "facts": ["one new fact from THIS passage"],
      "status": "alive, dead, missing, injured, imprisoned, or unknown",
      "appearance": "face, hair, eyes, marks — empty if neither the passage nor the card describes them",
      "clothing": "what they wear now, empty if unknown",
      "personality": "traits actually shown, empty if unknown",
      "look_changed": false,
      "real": false,
      "party": "joins, leaves, or empty",
      "stat_delta": {"str": 0, "dex": 0, "con": 0, "int": 0, "wis": 0, "cha": 0}
    }
  ],
  "bodies": [
    {
      "target": "player or exact character name",
      "card_id": "exact id when known, else empty",
      "pain": 0,
      "expression": "short English expression, or empty",
      "current_outfit": "what they are wearing now, in English, or empty",
      "conditions": [
        {"op": "add|update|heal|remove", "id": "existing condition id, or empty for new",
         "kind": "wound|cut|bruise|burn|fracture|scar|amputation|tattoo|mark|illness|other",
         "location": "left cheek", "severity": 1,
         "description": "one short sentence in the language of the story",
         "visual_en": "short English visual phrase for image prompts",
         "permanent": false, "visibility": "portrait|scene|hidden",
         "portrait_visible": false, "scene_visible": true}
      ]
    }
  ],
  "ui": {
    "hud": [{"label": "Local", "value": "short fact", "tone": "neutral|info|good|warn|danger"}],
    "actions": [{"label": "short button", "type": "do|say|story",
                 "text": "full action in the player's voice"}],
    "stats": [{"widget": "widget id", "name": "exact stat name", "value": 0}],
    "inventory": [{"widget": "widget id", "op": "add|remove|set", "name": "item", "qty": 1}],
    "fields": [{"widget": "widget id", "name": "exact field name", "value": "new value"}]
  },
  "scene": {"spot_en": "", "indoors": false, "left_spot": false},
  "places": [{"name": "place", "aliases": ["short name"], "existing_title": "", "summary": "what the passage established", "facts": ["one new fact"]}],
  "factions": [{"name": "group", "aliases": [], "existing_title": "", "summary": "what the passage established", "facts": []}],
  "items": [{"name": "item", "aliases": [], "existing_title": "", "summary": "what the passage established", "facts": []}]
}
Rules:
- Include someone only if they act, speak, or are discussed in the passage.
- Include a place, faction, or item only when the canon passage establishes it. Do not invent a sheet for them.
- The player attempt is not canon. Do not create a place, item, or person that appears only there.
- Do not record that an NPC complied, left, undressed, or changed location unless the canon passage shows it.
- If the Facts block says a place was not established, do not record that place.
- Never include the protagonist as a character.
- Never group multiple distinct individuals into a single plural character card (e.g. "Elves", "Guards"); create a separate character entry for each distinct individual who acts or speaks.
- Never invent appearance, relatives, death, or numbers.
- look_changed is true only when the body or face itself changes (scar, curse, aging), not when clothes change.
- If the card already has an appearance or a portrait, leave appearance and clothing empty unless look_changed is true.
- status is dead, missing, injured or imprisoned only when the passage says so. Otherwise repeat the card's status, or "alive".
- Do not set status back to alive after dead or missing unless the passage clearly brings that person back.
- A death, a relative's death, a wound, a new title, allegiance, or a decision that changes their life is a fact and must be recorded.
- stat_delta is an integer from -2 to 2 and only for a clear consequence in the passage (a wound, training, a hard choice). Otherwise every value is 0.
- facts are short and new. Do not repeat a fact already on the card.
- party is "joins" only when the canon passage shows this character agreeing to travel or fight
  alongside the protagonist from now on; "leaves" only when they clearly part ways or stop
  following. A request, an offer or a plan is not enough. Otherwise "".
- real is true only when the passage treats them as a living public figure who is themselves, never for a fictional character.
- If nobody qualifies, return empty arrays.
- bodies is the ONLY authority on injuries, pain and expression. Read the canon
  passage and decide whether each person's body changed. Do not add pain or a
  wound only because someone was attacked; only if the passage shows it landed.
- `target` may be "player" or the exact card title. The player card is not in
  `characters`; use `bodies` for the player.
- pain is 0-10. Keep old pain unless the passage changes it; no automatic decay.
- conditions are persistent: add a new one, update an existing id, or heal/remove.
  Never duplicate a wound that already exists in the roster. Use the roster's
  condition ids when updating/healing.
- portrait_visible is true only when the injury/change is visible in a bust or
  upper-body portrait (face, neck, hands, exposed chest/arms). A wound under
  armor stays scene_visible=true and portrait_visible=false.
- scene_visible is true when a full-body/scene image would show it.
- visibility hidden means neither image shows it.
- visual_en must be a concise English phrase for the image model, e.g.
  "small fresh cut on the left cheek", "bruised knuckles", "bandaged right forearm".
- expression is a short English phrase for the face, e.g. "guarded", "furious",
  "relieved"; use it only when the passage justifies it.
- current_outfit is what they are wearing NOW after the passage, only if it
  changed. Write it in English as a short clothing phrase for the image model
  (e.g. "long yellow hooded raincoat over her clothes"). Otherwise empty; the
  sheet keeps the previous outfit.
- If nobody's body/expression/outfit changed, return an empty bodies array.
- ui is the live game panel. Use the "Game UI" block to get exact widget ids,
  stat/field names, limits and current values. Never invent a widget.
- hud: 2-5 short facts the player must always see now (place, time, goal,
  danger, weather). Use the language of the story. Only facts this passage or
  the established setup supports; omit a label instead of guessing.
- actions: 2-4 things the player could do right now, grounded in the scene.
  Short labels and full first-person text. They are options, never outcomes:
  do not narrate the result and do not decide how an NPC reacts.
- stats: absolute new values, only when the passage shows a clear consequence
  for that exact stat. Respect min/max from the Game UI block.
- inventory: only items actually gained, lost, used up, broken or given.
- fields: only values the passage established (objective, title, rank...).
  Use exact field names from the Game UI block; do not add new fields.
- If the UI did not change, return empty arrays. Always include the ui object.
- scene.spot_en is where the people physically are at the END of the canon
  passage, only when the passage moved them to a specific spot that is not just
  the known place: a short English noun phrase for the image model, e.g.
  "the interior of a small wooden cabin lit by a fireplace", "a rowing boat on
  a lake", "the interior of a narrow cave". Empty when the passage does not
  move them. scene.indoors is true when that spot has walls and a roof.
  scene.left_spot is true only when the passage shows them leaving such a spot
  and returning to the open. Always include the scene object.
Output ONLY the JSON object."""

_WORLD_KEYS = (
    ("location", "places"),
    ("faction", "factions"),
    ("item", "items"),
)


def protagonist_names(plot: str) -> set[str]:
    """Nomes do protagonista no Plot Essentials. Não viram NPC."""
    found: set[str] = set()
    for match in re.finditer(r"(?i)\bname:\s*([^\]\n;]+)", plot or ""):
        name = " ".join(match.group(1).split()).strip()
        if name:
            found.add(name.casefold())
    return found


def _is_player(name: str, protagonists: set[str]) -> bool:
    folded = " ".join((name or "").split()).casefold()
    if not folded or folded in {"you", "player", "the player"}:
        return True
    return folded in protagonists


def _match_card(cards: list[dict], item: dict) -> dict | None:
    names = []
    for raw in (item.get("existing_title"), item.get("name"), *(item.get("aliases") or [])):
        folded = " ".join(str(raw or "").split()).casefold()
        if len(folded) >= 3:
            names.append(folded)
    if not names:
        return None
    for card in cards:
        title = " ".join((card.get("title") or "").split()).casefold()
        triggers = [" ".join(str(t).split()).casefold() for t in (card.get("triggers") or [])]
        if title and title in names:
            return card
        if any(name in triggers for name in names):
            return card
    return None


def _facts(item: dict) -> list[str]:
    raw = item.get("facts") or []
    if isinstance(raw, str):
        raw = [raw]
    out = []
    for fact in raw:
        text = " ".join(str(fact).split()).strip()
        if len(text) >= 8:
            out.append(text[:400])
    return out


def _append_unique(base: str, facts: list[str], limit: int = 1600, *,
                   keep: str = "head", skip_transient: bool = False) -> str:
    """Fato novo no fim do texto, sem repetir e sem cortar no meio da frase.
    `head` preserva o começo (o que o jogador escreveu no card)."""
    return text_facts.append(base, facts, limit, keep=keep, skip_transient=skip_transient)


_RETURN_WORDS = (
    "return", "returned", "returns", "alive again", "wakes", "woke", "awake",
    "revived", "resurrect", "brought back", "not dead", "ressuscit", "voltou",
)


def _look_locked(card: dict, sheet: dict) -> bool:
    """Rosto já gravado não aceita o visual que a prosa inventou neste turno."""
    if any(sheet.get(key) for key in ("appearance", "body", "clothing")):
        return True
    if " ".join(str(card.get("portrait_prompt") or "").split()):
        return True
    return bool(card.get("portrait_image_id"))


# Prisão só quando o trecho diz; sair dela também (texto sem acento).
_PRISON = re.compile(r"\bpres[oa]s?\b|\bprisao\b|\bprisioneir|\bcela\b|\bcadeia\b|\bmasmorra"
                     r"|\bcalabouco|\bacorrentad|\balgemad|\bencarcerad|\bcativ[oa]|\bcapturad"
                     r"|\bprison|\bjail|\bimprisoned\b|\bcaptive|\bcaptured\b|\bdungeon|\bshackled")
_RELEASE = re.compile(r"\bsolt[oa]s?\b|\bsoltou\b|\blibert|\blivre\b|\bfug|\bescap|\breleas"
                      r"|\bfreed\b|\bescaped\b")
# Fato que conta a morte: só ele vira a causa ("teme a luz do sol" não é como morreu).
_DEATH_FACT = re.compile(r"\bmorre|\bmorte\b|\bmort[oa]s?\b|\bmat(?:a|ou|aram|am)\b|\bdecapit"
                         r"|\bkill|\bdies\b|\bdied\b")


def _status_allowed(previous: str, status: str, facts: list[str]) -> bool:
    """Um 'alive' solto não ressuscita. Voltar à vida precisa estar no fato.

    Prisão entra e sai só quando o fato diz.
    """
    blob = text_facts.fold(" ".join(facts))
    if previous in ("dead", "missing") and status == "alive":
        return any(word in blob.casefold() or word in " ".join(facts).casefold()
                   for word in _RETURN_WORDS)
    if status == "imprisoned" and previous != "imprisoned":
        return bool(_PRISON.search(blob))
    if previous == "imprisoned" and status in ("alive", "injured"):
        return bool(_RELEASE.search(blob))
    return True


def _death_cause(facts: list[str]) -> str:
    """O primeiro fato que conta a morte; "" quando nenhum conta."""
    return next((fact for fact in facts if _DEATH_FACT.search(text_facts.fold(fact))), "")


def _stat_delta(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    delta = {}
    for key in npc_assets.STATS_KEYS:
        try:
            value = int(raw.get(key) or 0)
        except (TypeError, ValueError):
            continue
        value = max(-2, min(2, value))
        if value:
            delta[key] = value
    return delta


def _apply_stats(existing: dict, delta: dict[str, int]) -> dict | None:
    if not delta:
        return existing or None
    stats = dict(existing or {})
    for key, value in delta.items():
        try:
            current = int(stats.get(key, 10))
        except (TypeError, ValueError):
            current = 10
        stats[key] = max(1, min(20, current + value))
    return stats


def _stamp_identity(sheet: dict, item: dict) -> None:
    """Copia pessoa real ou menor já confirmados. Não apaga uma marca antiga."""
    if item.get("minor") is True:
        sheet["minor"] = True
        return
    if item.get("real_person") is not True or sheet.get("catalog_identity_kind") in ("private", "unknown"):
        return
    sheet["real_person"] = True
    name = " ".join(str(item.get("real_name") or item.get("name") or "").split())
    wiki = " ".join(str(item.get("wiki_title") or "").split())
    if name:
        sheet["real_name"] = name[:120]
    if wiki:
        sheet["wiki_title"] = wiki[:160]


def _confirm_real_people(payload: dict, transport: Any, cards=()) -> None:
    """Wikipedia confirma `real` antes de gravar. Falha de rede não marca."""
    items = payload.get("characters")
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict) or item.get("real") is not True:
            continue
        name = " ".join(str(item.get("name") or "").split())
        known = _match_card(cards, item)
        if len(name) < 2 or (known and likeness.uses_personal_references(known)):
            continue
        try:
            page = likeness.lookup_person(name, transport=transport)
        except Exception:
            log.warning("likeness: wikipedia falhou para %s", name, exc_info=True)
            continue
        if page is None or page.fictional or page.disambiguation:
            continue
        if page.minor:
            item["minor"] = True
            continue
        if page.is_real_adult:
            item["real_person"] = True
            item["real_name"] = page.title
            item["wiki_title"] = page.title


def apply_character(conn, adventure_id: str, cards: list[dict], item: dict,
                    protagonists: set[str]) -> str | None:
    """Grava um item do passe. Devolve 'created', 'updated' ou None."""
    if not isinstance(item, dict):
        return None
    name = " ".join(str(item.get("name") or "").split()).strip()
    if len(name) < 2 or _is_player(name, protagonists):
        return None
    card = _match_card(cards, item)
    if card is not None:
        npc_assets.ensure_portrait_prompt(conn, card)

    facts = _facts(item)
    summary = " ".join(str(item.get("summary") or "").split()).strip()
    appearance = " ".join(str(item.get("appearance") or "").split()).strip()
    clothing = " ".join(str(item.get("clothing") or "").split()).strip()
    personality = " ".join(str(item.get("personality") or "").split()).strip()
    status = str(item.get("status") or "").strip().lower()
    if status not in _STATUSES:
        status = ""
    look_changed = bool(item.get("look_changed"))
    delta = _stat_delta(item.get("stat_delta"))

    if card is None:
        if not (summary or facts or appearance):
            return None
        sheet: dict[str, Any] = {}
        if appearance:
            sheet["appearance"] = appearance[:500]
        if clothing:
            sheet["clothing"] = clothing[:300]
        if personality:
            sheet["personality"] = personality[:300]
        if status and _status_allowed("", status, [summary, *facts]):
            sheet["status"] = status
        notes = _append_unique("", facts)
        if notes:
            sheet["notes"] = notes
        stats = _apply_stats({}, delta)
        if stats:
            sheet["stats"] = stats
        _stamp_identity(sheet, item)
        triggers = []
        for raw in (name, *(item.get("aliases") or [])):
            trigger = " ".join(str(raw).split()).strip()
            if len(trigger) >= 3 and trigger not in triggers and not _is_player(trigger, protagonists):
                triggers.append(trigger)
        created = db.insert_card(
            conn, adventure_id, title=name[:80], type="character",
            triggers=triggers[:8], entry=_append_unique(summary, facts)[:1600],
            sheet=json.dumps(sheet, ensure_ascii=False) if sheet else "",
        )
        cards.append(created)
        if npc_assets.has_visual(created):
            # Lote da crônica fica atrás do fundo. Quem está no quadro sobe
            # para a prioridade da cena quando o sync pede o retrato.
            jobs.enqueue_portrait(conn, adventure_id, created["id"],
                                  priority=jobs.PRIORITY_BULK_PORTRAIT)
        return "created"

    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    # Roupa e rosto já gravados vencem a prosa. O modelo descreve a princesa
    # de vestido mesmo com a ficha em armadura; isso não reescreve o cânone.
    # Retrato existente também trava: a prosa não inventa outra cara.
    # look_changed cobre cicatriz, maldição ou uma troca de visual explícita.
    locked = _look_locked(card, sheet)
    if appearance and (look_changed or not locked):
        sheet["appearance"] = appearance[:500]
    if clothing and (look_changed or not locked):
        sheet["current_outfit"] = clothing[:240]
        sheet["clothing"] = clothing[:300]
    portrait_prompt = ""
    if look_changed and (sheet.get("appearance") or sheet.get("clothing")):
        portrait_prompt = ", ".join(
            part for part in (sheet.get("appearance"), sheet.get("body"), sheet.get("clothing"))
            if part
        )[:500]
    if personality and personality.casefold() not in (sheet.get("personality") or "").casefold():
        sheet["personality"] = _append_unique(sheet.get("personality") or "", [personality], 400)
    if status and _status_allowed(sheet.get("status") or "", status, [summary, *facts]):
        sheet["status"] = status
    if facts:
        # Roupa e postura do momento não são fato da ficha: a roupa tem o campo
        # dela e a ficha ficava com "He is wearing…" de cinco turnos atrás.
        sheet["notes"] = _append_unique(sheet.get("notes") or "", facts, 800,
                                        keep="recent", skip_transient=True)
    stats = _apply_stats(sheet.get("stats") or {}, delta)
    if stats:
        sheet["stats"] = stats
    _stamp_identity(sheet, item)
    entry = card.get("entry") or ""
    if not entry and summary:
        entry = summary
    entry = _append_unique(entry, facts, skip_transient=True)
    triggers = list(card.get("triggers") or [])
    for raw in (name, *(item.get("aliases") or [])):
        trigger = " ".join(str(raw).split()).strip()
        if len(trigger) >= 3 and trigger not in triggers:
            triggers.append(trigger)
    fields: dict[str, Any] = {
        "entry": entry,
        "triggers": triggers[:8],
        "sheet": json.dumps(sheet, ensure_ascii=False),
    }
    if portrait_prompt:
        fields["portrait_prompt"] = portrait_prompt
    updated = db.update_card(conn, adventure_id, card["id"], fields)
    if updated:
        card.update(updated)
    if not card.get("portrait_image_id") and npc_assets.has_visual(updated or card):
        jobs.enqueue_portrait(conn, adventure_id, card["id"],
                              priority=jobs.PRIORITY_BULK_PORTRAIT)
    elif updated:
        try:
            from app import portrait_sync
            portrait_sync.sync_card(conn, adventure_id, card["id"])
        except Exception:
            log.warning("npc_chronicle: variante de retrato falhou", exc_info=True)
    return "updated"


def _world_triggers(item: dict, protagonists: set[str]) -> list[str]:
    triggers = []
    for raw in (item.get("name"), *(item.get("aliases") or [])):
        trigger = " ".join(str(raw or "").split()).strip()
        if len(trigger) >= 3 and trigger not in triggers and not _is_player(trigger, protagonists):
            triggers.append(trigger)
    return triggers[:8]


def _character_names(conn, adventure_id: str) -> set[str]:
    names: set[str] = set()
    for card in db.list_cards(conn, adventure_id):
        if (card.get("type") or "character") != "character":
            continue
        title = str(card.get("title") or "")
        names |= {text_facts.fold(title), text_facts.fold(card.get("player_username") or "")}
        # O primeiro nome sozinho só conta com 4+ letras ("Ana" bate em muita coisa).
        names |= {text_facts.fold(alias) for alias in npc_assets.title_aliases(title)
                  if len(alias) >= 4}
    names.discard("")
    return names


def apply_world(conn, adventure_id: str, cards: list[dict], item: dict,
                type_: str, protagonists: set[str]) -> str | None:
    """Card de lugar, facção ou item. Só título, gatilhos e entry — sem ficha inventada."""
    if not isinstance(item, dict) or type_ not in ("location", "faction", "item"):
        return None
    name = " ".join(str(item.get("name") or "").split()).strip()
    if len(name) < 2 or _is_player(name, protagonists):
        return None
    facts = _facts(item)
    summary = " ".join(str(item.get("summary") or "").split()).strip()
    card = _match_card(cards, item)
    if card is None:
        if not (summary or facts):
            return None
        # O registro já criou uma facção com o nome de um personagem: lugar,
        # facção ou item novo não pode ter nome ou apelido de gente da história.
        # Só o nome barra: "Taverna da Marina" com o apelido "Marina" é um lugar
        # de verdade e entra sem esse apelido nos gatilhos.
        people = _character_names(conn, adventure_id)
        if text_facts.fold(name) in people:
            return None
        created = db.insert_card(
            conn, adventure_id, title=name[:80], type=type_,
            triggers=[trigger for trigger in _world_triggers(item, protagonists)
                      if text_facts.fold(trigger) not in people],
            entry=_append_unique(summary, facts)[:1600],
        )
        cards.append(created)
        return "created"
    entry = _append_unique(card.get("entry") or summary, facts)
    triggers = list(card.get("triggers") or [])
    people = _character_names(conn, adventure_id)
    for trigger in _world_triggers(item, protagonists):
        # Apelido de gente não vira gatilho de lugar (nem no card que já existe).
        if trigger not in triggers and text_facts.fold(trigger) not in people:
            triggers.append(trigger)
    updated = db.update_card(conn, adventure_id, card["id"], {
        "entry": entry[:1600],
        "triggers": triggers[:8],
    })
    if updated:
        card.update(updated)
    return "updated"


def _incoming_plot(payload: dict, plot: str) -> str:
    """Frase de plot só quando a aventura ainda não tem um."""
    if (plot or "").strip() or not isinstance(payload, dict):
        return ""
    line = " ".join(str(payload.get("plot_essentials") or "").split())
    return line[:800] if len(line) >= 12 else ""


def _snapshot_for_undo(conn, source_action_id: int | None, snapshots: dict[str, dict]) -> None:
    if not source_action_id or not snapshots:
        return
    current = db.get_action_rules(conn, source_action_id) or {}
    merged = current.get("body_before") if isinstance(current.get("body_before"), dict) else {}
    for card_id, snap in snapshots.items():
        merged.setdefault(card_id, snap)
    db.merge_action_rules(conn, source_action_id, {"body_before": merged})


def _without_people_as_marks(body: dict, others: list[str]) -> dict:
    """Tira das marcas novas as que citam outro personagem: "fairy on shoulder"
    foi gravado como marca no ombro do protagonista e da própria fada."""
    conditions = body.get("conditions")
    if not isinstance(conditions, list):
        return body
    kept = []
    for item in conditions:
        op = str((item or {}).get("op") or "add").casefold() if isinstance(item, dict) else ""
        text = " ".join(str(item.get(key) or "") for key in ("visual_en", "description")) \
            if isinstance(item, dict) else ""
        if op in ("add", "update") and npc_assets.names_someone(text, others):
            continue
        kept.append(item)
    return {**body, "conditions": kept}


def _apply_bodies(conn, adventure_id: str, payload: dict, *, source_action_id, source_seq) -> int:
    items = payload.get("bodies")
    if not isinstance(items, list):
        return 0
    cards = db.list_cards(conn, adventure_id)
    by_id = {card.get("id"): card for card in cards}
    by_name = {(card.get("title") or "").casefold(): card for card in cards if card.get("title")}
    # "Thalita" para "Thalita Massoto", "Sandra" para "Sandra, A Salamandra",
    # sem acento também: o registro escrevia o nome curto e a roupa e o
    # ferimento do turno se perdiam. Apelido de mais de um cartão não vale.
    owners: dict[str, set[str]] = {}
    for card in cards:
        if (card.get("type") or "character") != "character" or not card.get("title"):
            continue
        labels = {text_facts.fold(card["title"])}
        labels |= {text_facts.fold(alias) for alias in npc_assets.title_aliases(card["title"])}
        labels |= {text_facts.fold(trigger) for trigger in card.get("triggers") or []}
        for label in labels - {""}:
            owners.setdefault(label, set()).add(card["id"])
    by_alias = {label: by_id[next(iter(ids))] for label, ids in owners.items() if len(ids) == 1}
    player_cards = [card for card in cards if card.get("player_username")]
    snapshots: dict[str, dict] = {}
    changed = 0
    for raw in items[:24]:
        if not isinstance(raw, dict):
            continue
        target = " ".join(str(raw.get("target") or "").split())
        card = (by_id.get(raw.get("card_id")) or by_name.get(target.casefold())
                or by_alias.get(text_facts.fold(target)))
        if card is None and target.casefold() in ("player", "jogador", "you"):
            card = player_cards[0] if len(player_cards) == 1 else None
        if card is None:
            continue
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        before = body_state.snapshot(sheet)
        raw = _without_people_as_marks(raw, npc_assets.other_names(card, cards))
        updated = body_state.apply_to_sheet(
            sheet, raw, source_action_id=source_action_id, source_seq=source_seq)
        if updated == sheet:
            continue
        if card["id"] not in snapshots:
            snapshots[card["id"]] = before
        db.update_card(conn, adventure_id, card["id"], {
            "sheet": json.dumps(updated, ensure_ascii=False),
        })
        changed += 1
        try:
            from app import portrait_sync
            portrait_sync.sync_card(conn, adventure_id, card["id"])
        except Exception:
            log.warning("npc_chronicle: retrato não sincronizado", exc_info=True)
    _snapshot_for_undo(conn, source_action_id, snapshots)
    return changed


def _apply_ui(conn, adventure_id: str, payload: dict, *,
              source_action_id: int | None,
              source_seq: int | None) -> bool:
    """Aplica HUD/ações/valores do painel. Guarda o antes para o undo."""
    update = payload.get("ui")
    if not isinstance(update, dict):
        return False
    adventure = db.get_adventure(conn, adventure_id) or {}
    profile = adventure.get("ui_profile") if isinstance(adventure.get("ui_profile"), dict) else None
    state = adventure.get("ui_state") if isinstance(adventure.get("ui_state"), dict) else {}
    if profile is None and not state:
        return False
    updated = ui_runtime.apply(profile, state, update, seq=source_seq)
    if updated == state:
        return False
    if source_action_id:
        rules = db.get_action_rules(conn, source_action_id) or {}
        if "ui_before" not in rules:
            db.merge_action_rules(conn, source_action_id,
                                  {"ui_before": copy.deepcopy(state)})
    db.update_adventure_ui_state(conn, adventure_id, updated)
    return True


def apply_chronicle(conn, adventure_id: str, payload: dict, plot: str, *,
                    source_action_id: int | None = None,
                    source_seq: int | None = None) -> dict:
    """Aplica o JSON do passe. Não chama o LLM."""
    if not isinstance(payload, dict):
        return {"created": 0, "updated": 0, "bodies": 0}
    if canon.chronicle_gate(conn, adventure_id, source_action_id) == "duplicate":
        return {"created": 0, "updated": 0, "bodies": 0, "idempotent": True}
    incoming = _incoming_plot(payload, plot)
    protagonists = protagonist_names(plot) | protagonist_names(incoming)
    all_cards = db.list_cards(conn, adventure_id)
    created = updated = 0

    characters = [card for card in all_cards if card.get("type") == "character"]
    # Personagem de jogador que a crônica marcar como morto passa pela natureza dele
    # (`settle_player_deaths`), depois desta sessão.
    alive_players = {str(card.get("id")): _status_of(card) for card in characters
                     if card.get("player_username") and _status_of(card) != "dead"}
    # NPC que a crônica matar vira notícia e luto (`settle_npc_deaths`), depois desta sessão.
    alive_npcs = [str(card.get("id")) for card in characters
                  if not card.get("player_username") and _status_of(card) != "dead"]
    items = payload.get("characters")
    party_moves: list[dict] = []
    if isinstance(items, list):
        for item in items[:8]:
            kind = apply_character(conn, adventure_id, characters, item, protagonists)
            if kind == "created":
                created += 1
            elif kind == "updated":
                updated += 1
            move = _party_move(characters, item) if kind else None
            if move:
                party_moves.append(move)

    for type_, key in _WORLD_KEYS:
        pool = [card for card in all_cards if card.get("type") == type_]
        world_items = payload.get(key)
        if not isinstance(world_items, list):
            continue
        for item in world_items[:8]:
            kind = apply_world(conn, adventure_id, pool, item, type_, protagonists)
            if kind == "created":
                created += 1
            elif kind == "updated":
                updated += 1

    body_count = _apply_bodies(
        conn, adventure_id, payload,
        source_action_id=source_action_id, source_seq=source_seq,
    )
    _apply_ui(
        conn, adventure_id, payload,
        source_action_id=source_action_id, source_seq=source_seq,
    )
    if incoming:
        db.update_adventure_memory(conn, adventure_id, plot_essentials=incoming)
    if source_action_id and db.get_action(conn, int(source_action_id)) is not None:
        db.merge_action_rules(conn, int(source_action_id), {"chronicle_applied": True})
    result = {"created": created, "updated": updated, "bodies": body_count}
    if party_moves:
        result["party"] = party_moves
    deaths = []
    for card_id, previous in alive_players.items():
        card = db.get_card(conn, adventure_id, card_id)
        if card and _status_of(card) == "dead":
            item = next((row for row in items or () if isinstance(row, dict)
                         and _match_card([card], row) is not None), {})
            # Só o fato da morte: o resumo ("teme a luz do sol") casava a fraqueza do vampiro.
            cause = _death_cause(_facts(item) if item else [])
            deaths.append({"card_id": card_id, "previous": previous, "cause": cause[:300]})
    if deaths:
        result["player_deaths"] = deaths
    npc_deaths = []
    for card_id in alive_npcs:
        card = db.get_card(conn, adventure_id, card_id)
        if card and _status_of(card) == "dead":
            npc_deaths.append(card_id)
    if npc_deaths:
        result["npc_deaths"] = npc_deaths
    return result


def _status_of(card: dict) -> str:
    return str(npc_assets.parse_sheet(card.get("sheet") or "").get("status") or "").strip().lower()


def settle_player_deaths(adventure_id: str, deaths: list[dict], source_action_id) -> None:
    """Morte narrada do personagem do jogador: a natureza decide (imortal escapa, a pena de
    fênix traz de volta) e só a morte de verdade com `permadeath` encerra a aventura."""
    from app import game_engine
    from app.sim import engine as sim_engine
    from app.sim import life as sim_life
    from app.sim import state as sim_state
    with game_engine.appending(adventure_id) as conn:
        if source_action_id and db.get_action(conn, int(source_action_id)) is None:
            return  # o turno foi desfeito
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return
        sim = sim_state.load(adventure)
        cards = db.list_cards(conn, adventure_id)
        changed = False
        for row in deaths:
            card = db.get_card(conn, adventure_id, str(row.get("card_id") or ""))
            user = (card or {}).get("player_username") or ""
            if not user or _status_of(card) != "dead":
                continue
            key = sim_state.actor_key(user)
            actor = (sim.get("actors") or {}).get(key)
            if not isinstance(actor, dict):
                actor = sim_life.ensure_player(sim, key, card.get("title") or user)
            if actor.get("dead"):
                continue
            scene = sim_life.scene_of(conn, adventure, sim, cards, user=user, text="", actor=actor)
            cause = "morte narrada" + (f": {row['cause']}" if row.get("cause") else "")
            sim_life.settle_player_death(conn, adventure_id, sim, actor, card, scene["nature"], cause,
                                         marked_dead=True)
            changed = True
        if changed:
            db.set_sim_state(conn, adventure_id, sim)
            sim_engine.touch_after(conn, adventure_id, sim, ("actors", "ended", "story_queue"))


_GRIEF = 60          # luto de quem era próximo
_CLOSE_AFFINITY = 60  # afinidade da ficha que faz alguém "próximo"
_DEATH_TAIL = 3       # ações recentes que dizem quem estava na cena


def settle_npc_deaths(adventure_id: str, card_ids: list[str], source_action_id) -> None:
    """Morte narrada de NPC: notícia pública no mundo vivo e luto em quem viu ou era próximo.

    A notícia (`news.record`) só existe com o mundo vivo; memória e sentimento de luto, sempre.
    Notícia já gravada para o morto não se repete.
    """
    from app import game_engine, npc_bonds, npc_feelings, progression
    from app.sim import clock, environment, news
    from app.sim import engine as sim_engine
    from app.sim import life as sim_life
    from app.sim import state as sim_state
    with game_engine.appending(adventure_id) as conn:
        if source_action_id and db.get_action(conn, int(source_action_id)) is None:
            return  # o turno foi desfeito
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return
        sim = sim_state.load(adventure)
        cards = db.list_cards(conn, adventure_id)
        by_id = {str(card.get("id")): card for card in cards}
        actions = db.list_actions(conn, adventure_id)
        recent = "\n".join(str(action.get("text") or "") for action in actions[-_DEATH_TAIL:]
                           if action.get("type") != "see")
        people = [card for card in cards if (card.get("type") or "") == "character"]
        cast = [str(card["id"]) for card in npc_bonds.characters_in_text(people, recent)
                if card.get("id") and not card.get("player_username")]
        place = environment.current_place(conn, adventure, recent)
        life = sim.get("life") if sim_life.world_on(sim) else None
        probe = copy.deepcopy(sim)
        clock.ensure(probe)
        now = clock.now(probe)
        names = {cid: " ".join(str(card.get("title") or "").split()) for cid, card in by_id.items()}
        news_changed = False
        for dead in dict.fromkeys(str(cid) for cid in card_ids or ()):
            card = by_id.get(dead)
            if card is None or _status_of(card) != "dead":
                continue
            witnesses = [cid for cid in cast if cid != dead and _status_of(by_id[cid]) != "dead"]
            event = {"kind": "morte", "actors": [dead], "place": str((place or {}).get("id") or ""),
                     "place_name": " ".join(str((place or {}).get("title") or "").split())}
            if isinstance(life, dict):
                known = any(isinstance(row, dict) and row.get("kind") == "morte"
                            and dead in (row.get("actors") or ()) for row in life.get("events") or ())
                if known:
                    continue
                event = news.record(life, {**event, "importance": 4, "public": True,
                                           "witnesses": witnesses})
                news_changed = True
            text = news.template(event, names)
            close = []
            for cid, other in by_id.items():
                if cid == dead or (other.get("type") or "") != "character" or other.get("player_username"):
                    continue
                sheet = npc_assets.parse_sheet(other.get("sheet") or "")
                if _status_of(other) == "dead":
                    continue
                if (dead in progression.relations_of(sheet)
                        and progression.relation_with(sheet, dead)["affinity"] >= _CLOSE_AFFINITY):
                    close.append(cid)
            for cid in dict.fromkeys(witnesses + close):
                db.insert_npc_memory(conn, adventure_id=adventure_id, card_id=cid, kind="event",
                                     text=text, mood="luto")
            for cid in close:
                other = by_id[cid]
                sheet = npc_assets.parse_sheet(other.get("sheet") or "")
                feeling = npc_feelings.normalize({"kind": "luto", "intensity": _GRIEF, "toward": dead,
                                                  "cause": f"morte de {names.get(dead) or 'alguém'}"}, now)
                if feeling:
                    sheet = npc_feelings.write(sheet, npc_feelings.merge(npc_feelings.read(sheet),
                                                                         [feeling], now))
                    db.update_card(conn, adventure_id, cid, {"sheet": json.dumps(sheet, ensure_ascii=False)})
        if news_changed:
            db.set_sim_state(conn, adventure_id, sim)
            sim_engine.touch_after(conn, adventure_id, sim, ("life",))


def _party_move(cards: list[dict], item: dict) -> dict | None:
    """joins/leaves do passe, ligado ao card (já criado ou atualizado)."""
    move = str((item or {}).get("party") or "").strip().lower()
    if move not in ("joins", "leaves"):
        return None
    card = _match_card(cards, item)
    if card is None or card.get("player_username"):
        return None
    return {"card_id": str(card.get("id") or ""), "name": card.get("title") or item.get("name") or "", "move": move}


def _turn_has_entity_signal(recent_text: str, cards: list[dict], plot: str) -> bool:
    """Evita gastar chamada LLM quando o trecho recente não cita nenhum card
    existente, não tem diálogo nem nomes próprios novos, e o plot já existe."""
    if not (plot or "").strip():
        return True
    folded = recent_text.casefold()
    for card in cards:
        title = (card.get("title") or "").strip().casefold()
        if title and len(title) >= 3 and title in folded:
            return True
        for trig in card.get("triggers") or []:
            t = str(trig or "").strip().casefold()
            if len(t) >= 3 and t in folded:
                return True
    # Diálogo (travessão ou aspas) ou nome próprio capitalizado no meio de frase
    if any(ch in recent_text for ch in ("—", "–", '"', "“", "«")):
        return True
    if re.search(r"(?<!^)(?<![.!?]\s)\b[A-ZÀ-Ý][a-zà-ÿ]{2,}\b", recent_text):
        return True
    return False


def _store_scene_spot(conn, adventure_id: str, payload: dict, cards: list[dict],
                      canon_text: str, seq: int | None, *, ban_room: bool = False) -> None:
    """Ponto da cena que o trecho estabeleceu (cabana, caverna, barco) ou a
    saída dele. O See e o fundo leem em `scene_spot.current`."""
    info = payload.get("scene") if isinstance(payload, dict) else None
    if not isinstance(info, dict):
        return
    from app import scene, scene_spot
    try:
        location, _entry = scene._location(cards, canon_text)
        if info.get("left_spot") is True:
            scene_spot.store(conn, adventure_id, None, seq=seq, location=location)
            return
        spot = scene_spot.clean(info.get("spot_en"), info.get("indoors"))
        if spot and ban_room and scene_spot._PRIVATE_ROOM.search(spot["en"]):
            return
        if spot:
            scene_spot.store(conn, adventure_id, spot, seq=seq, location=location)
    except Exception:
        log.warning("npc_chronicle: ponto da cena não gravado", exc_info=True)


def update_from_turn(adventure_id: str, transport: Any = None) -> dict:
    """Lê o trecho recente, pede o JSON e grava. Falha de JSON não propaga."""
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return {"created": 0, "updated": 0}
        actions = db.list_actions(conn, adventure_id)
        all_cards = db.list_cards(conn, adventure_id)
        memories = db.list_memories(conn, adventure_id)
        cards = [card for card in all_cards if card.get("type") == "character"]
        llm_cfg = settings_store.effective_llm_settings(conn)
        plot = adventure.get("plot_essentials") or ""
        ui_profile = adventure.get("ui_profile") if isinstance(adventure.get("ui_profile"), dict) else None
        ui_state = adventure.get("ui_state") if isinstance(adventure.get("ui_state"), dict) else {}
        assessment = world_facts.assess(adventure, actions, all_cards, memories)
    non_see = [action["text"] for action in actions if action["type"] != "see" and action.get("text")]
    _canon, attempt = world_facts.chronicle_passage(actions)
    text = (assessment.canon_blob or _canon).strip()
    if not text and not attempt:
        return {"created": 0, "updated": 0}
    # Gate barato: turno sem sinal de entidade não chama o LLM. Com painel
    # dinâmico o passe roda sempre, porque o HUD e as ações mudam com a cena.
    latest_turn = "\n".join(non_see[-2:]).strip()
    ui_active = bool(
        (ui_profile or {}).get("widgets")
        or (ui_profile or {}).get("hud")
        or (ui_profile or {}).get("actions")
        or ui_state.get(ui_runtime.HUD_KEY)
        or ui_state.get(ui_runtime.ACTIONS_KEY)
    )
    if not ui_active and not _turn_has_entity_signal(latest_turn, cards, plot):
        return {"created": 0, "updated": 0}
    roster = []
    for card in cards:
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        state = body_state.body_state_of(sheet)
        roster.append({
            "card_id": card.get("id") or "",
            "title": card.get("title") or "",
            "entry": (card.get("entry") or "")[:300],
            "status": sheet.get("status") or "",
            "appearance": (sheet.get("appearance") or "")[:200],
            "current_outfit": (sheet.get("current_outfit") or sheet.get("clothing") or "")[:160],
            "expression": (sheet.get("expression") or "")[:80],
            "pain": state.get("pain"),
            "conditions": state.get("conditions") or [],
            "notes": (sheet.get("notes") or "")[:240],
            "stats": sheet.get("stats") or {},
        })
    players = []
    for card in all_cards:
        if not card.get("player_username"):
            continue
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        state = body_state.body_state_of(sheet)
        players.append({
            "card_id": card.get("id") or "",
            "title": card.get("title") or card.get("player_username") or "Jogador",
            "player_username": card.get("player_username") or "",
            "current_outfit": (sheet.get("current_outfit") or sheet.get("clothing") or "")[:160],
            "expression": (sheet.get("expression") or "")[:80],
            "pain": state.get("pain"),
            "conditions": state.get("conditions") or [],
        })
    user = (
        f"{assessment.facts_line}\n\n"
        f"Protagonist (do not create a card): {plot[:800]}\n\n"
        f"Existing characters (roster — use these exact card ids/condition ids):\n"
        f"{json.dumps(roster, ensure_ascii=False)[:7000]}\n\n"
        f"Player characters (use bodies target='player' or exact title):\n"
        f"{json.dumps(players, ensure_ascii=False)[:2500]}\n\n"
        f"Canon passage (only this establishes facts):\n{text or '(none)'}\n\n"
        f"Player attempt (NOT canon):\n{attempt or '(none)'}"
    )
    ui_context = ui_runtime.prompt_context(ui_profile, ui_state)
    if ui_context:
        user += (
            "\n\nGame UI (exact widget ids, names, limits and current values; "
            "only report changes the passage supports):\n" + ui_context
        )
    content = llm_client.chat_completion(
        llm_cfg,
        [{"role": "system", "content": _SYSTEM}, {"role": "user", "content": user}],
        role="chronicle", temperature=0.2, max_tokens=2100, transport=transport,
        response_format={"type": "json_schema", "json_schema": {
            "name": "npc_chronicle", "strict": True,
            "schema": {
                "type": "object",
                "required": ["plot_essentials", "characters", "bodies", "ui", "scene", "places", "factions", "items"],
                "properties": {
                    "plot_essentials": {"type": "string"},
                    "characters": {"type": "array", "items": {"type": "object"}},
                    "bodies": {"type": "array", "items": {"type": "object"}},
                    "ui": {"type": "object"},
                    "scene": {
                        "type": "object", "required": ["spot_en", "indoors", "left_spot"],
                        "properties": {"spot_en": {"type": "string"},
                                       "indoors": {"type": "boolean"},
                                       "left_spot": {"type": "boolean"}},
                    },
                    "places": {"type": "array", "items": {"type": "object"}},
                    "factions": {"type": "array", "items": {"type": "object"}},
                    "items": {"type": "array", "items": {"type": "object"}},
                },
            },
        }},
    )
    try:
        payload = npc_assets._extract_json(content)
    except (ValueError, TypeError) as exc:
        log.warning("npc_chronicle: JSON ilegível (%s)", exc)
        return {"created": 0, "updated": 0}
    payload = world_facts.filter_chronicle_payload(payload, assessment)
    _confirm_real_people(payload, transport, cards)
    latest = next((action for action in reversed(actions) if action.get("type") == "continue"), None)
    source_action_id = (latest or {}).get("id")
    with db.session() as conn:
        gate = canon.chronicle_gate(conn, adventure_id, source_action_id)
        if gate == "stale":
            events.record(
                conn, adventure_id, "stale_work_dropped",
                {"source_action_id": source_action_id, "worker": "chronicle"},
                entity_id=str(source_action_id or ""),
                idempotency_key=f"chronicle:{source_action_id}:stale",
            )
            return {"created": 0, "updated": 0, "stale": True}
        if gate == "duplicate":
            return {"created": 0, "updated": 0, "idempotent": True}
        result = apply_chronicle(
            conn, adventure_id, payload, plot,
            source_action_id=source_action_id,
            source_seq=(latest or {}).get("seq"),
        )
        if not result.get("idempotent"):
            _store_scene_spot(conn, adventure_id, payload, all_cards, text,
                              (latest or {}).get("seq"), ban_room=assessment.ban_room)
        updated = db.get_adventure(conn, adventure_id) or {}
        ui_after = updated.get("ui_state") or {}
        if ui_profile is not None or ui_after:
            events.record(
                conn, adventure_id, "ui_changed",
                {"ui_state": ui_after, "seq": (latest or {}).get("seq")},
                entity_id=str(source_action_id or ""),
                turn_seq=(latest or {}).get("seq"),
                idempotency_key=f"chronicle:{source_action_id}:ui",
            )
    if result.get("party"):
        try:
            from app.sim import party as sim_party
            sim_party.apply_moves(adventure_id, result["party"], source_action_id)
        except Exception:
            log.warning("npc_chronicle: grupo não atualizado", exc_info=True)
    if result.get("player_deaths"):
        try:
            settle_player_deaths(adventure_id, result["player_deaths"], source_action_id)
        except Exception:
            log.warning("npc_chronicle: morte do jogador não resolvida", exc_info=True)
    if result.get("npc_deaths"):
        try:
            settle_npc_deaths(adventure_id, result["npc_deaths"], source_action_id)
        except Exception:
            log.warning("npc_chronicle: morte de NPC sem notícia nem luto", exc_info=True)
    log.info("npc_chronicle: aventura %s → %s", adventure_id, result)
    return result

