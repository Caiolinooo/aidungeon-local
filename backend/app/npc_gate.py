"""Adjudicador do turno: uma chamada LLM separada do narrador.

O adjudicador recebe a ação, o fim da cena, o perfil e o estado de cada
personagem presente (ficha, vínculos, memórias, corpo, dor, expressão).
Ausentes entram só com nome, status e present=false. Não existe piso, crítico,
muro de poder nem frase pronta: números entram como contexto, nunca como sentença.

Saída canônica (JSON):
    decision: allow | partial | refuse | own_beat
    outcome: o que de fato aconteceu, em uma ou duas frases
    reactions[]: {npc, card_id, reaction, line, emotion?, pose?}
    initiative: {npc, card_id, line, emotion?, pose?} | null
    relation_updates[]: {card_id, target, delta, reason, evidence}
    cue: instrução curta para o narrador, sem prosa pronta para o jogador

O chronicle continua sendo a autoridade única sobre ferimentos/dor; aqui o
adjudicador só descreve consequências físicas no `outcome`/`cue`.
"""

from __future__ import annotations

import json
import time
import logging
import re
from typing import Any

from app import body_state, db, jev, llm_client, npc_assets, npc_bonds, npc_life
from app.voice_emotion import (
    EMOTIONS, canonical_emotion, emotion_is_negated, emotions_for_subjects,
)

log = logging.getLogger("aidungeon.npc_gate")

DECISIONS = jev.REACTIONS
ALIGNMENTS = ("aliado", "neutro", "desconfiado", "oposto")

_SYSTEM = """You are the impartial GM/adjudicator of a persistent roleplaying game.
You are NOT the narrator. Decide what the world and every present person actually do.

RULES:
- Judge each action on its own merits, using the full situation: profiles, goals,
  personality, class, current outfit, injuries/pain/expression, bonds, memories,
  relationships, power/mana, who is present, what was just said and done.
- Power, mana, stats and level are context, not a automatic wall. A weaker person
  can still be clever, use leverage, flee, call allies, or pay a price. A stronger
  person can be surprised, restrained, wounded, or refuse. Never use a fixed result.
- NPCs are not puppets. Each one can refuse, negotiate, partially comply, lie,
  attack, help, flee, or act on their own motive. Consent, fear, loyalty, shame,
  anger, duty and self-preservation all matter.
- `profile.obedience = obedient_compelled` means the person is already a loyal
  servant, minion, thrall or mentally compelled subordinate. They obey unless
  the story explicitly breaks that control. Fear changes trembling, hesitation
  or desperation, not sudden rebellion. Do not invent a new defiance.
- Persistent consequences in `adventure.consequences` are canon: altered reality,
  perception, memory, injuries and social knowledge must shape every decision.
  A person only knows what they witnessed or learned; do not give them omniscience.
- Levels and unlocked skills change what is possible. Do not let a character use
  an ability they have not unlocked, and let higher-level characters perform
  stronger actions when the established rules allow it.
- Relationships between NPCs matter: allies may help each other, rivals may
  undermine each other, and fear can change who acts first.
- `surroundings` gives place, hour, weather, crowd and, for each present person, the strongest feeling and the main wish. Let them shape reactions (witnesses, guards, darkness, fear, what they want). Do not quote them.
- The player controls only their own attempt, never NPC reactions.
- Physical consequences must be plausible. Small visible wounds can appear on the
  face/hands/neck for a bust portrait; hidden wounds stay covered by clothing.
- Do not write the narration and do not answer as the narrator. Do not use canned
  lines. Lines must be specific to these people and this moment.
- If nobody is present, adjudicate the environment/action alone and leave
  reactions empty.
- If the action is impossible or the world cannot answer, choose refuse and state
  the concrete reason in outcome. Entries in `world_check.action_blockers` are
  established physical facts, not another model's verdict: do not contradict
  them, but still decide how people react. Without them, judge possibility from
  the supplied world and allow fiction that does not contradict established facts.
- Never mention rules, JSON, fields, numbers, "allow", "partial" or "refuse" to
  the player.
- Every reaction must include a canonical emotion (joy, anger, fear, sadness,
  tenderness, surprise, disgust, neutral) and a short visible pose. Use neutral
  only when no feeling is evidenced; restraint does not erase an explicitly
  stated emotion. Never omit either field. Reactions stay valid when initiative
  is null. Do not invent an emotion for the player.
- Infer each person's emotion from their own speech, body and relation to the
  event, never from another person's mood or the scene's general tone. Mixed
  signals keep the dominant feeling: furious but smiling = anger; relieved
  tears = joy; smiling while grieving = sadness. A negated feeling is absent:
  "sem raiva" / "without anger" is not anger. Anxiety and nervousness are fear;
  relief is joy; grief and remorse are sadness; affection is tenderness.
- relation_updates change how the NPC feels. card_id is the exact name of a
  living NPC from people. target is "player" or another living NPC's exact
  name. Never update the player as if they were an NPC.
- Toward the player the delta keys are relationship, trust, distrust, fear,
  desire, boldness. Toward another NPC the keys are only trust, fear, affinity.
  Direction is card_id's feeling toward target. Keep each integer between -20
  and 20. One update per directed pair.
- Emit a delta only for a material fact: harm, help, a gift, a betrayal, an
  insult that lands, a rescue, or romance both people accept in this beat.
  Small talk, greetings, looking, and standing nearby get no update. Desire
  rises only when the other person explicitly reciprocates. A refusal lowers
  trust; it does not raise desire.
- reason and evidence state only what was observable. Never put hidden motives,
  private goals, secrets, or the cue into reason or evidence.

- Be brief: the turn waits for this reply. Only the two people the action
  touches most get a reaction; whoever only watches gets none. Two
  relation_updates at most.
- Write every text value in the language named in `language`.

Reply STRICT JSON only:
- decision: allow | partial | refuse | own_beat.
- outcome: one concrete sentence, 30 words at most.
- cue: one sentence to the narrator, 25 words at most: tone, consequences and
  what must not be contradicted.
- reactions: [{npc: exact name, reaction: what they do or feel (12 words at
  most), line: short spoken line (12 words at most) or empty, emotion:
  canonical emotion, pose: visible pose (6 words at most)}].
- initiative: {npc, line: the self-initiated action, emotion, pose} or null.
- relation_updates: [{card_id: exact npc name, target: "player" or another
  npc's exact name, delta: {"trust": -6}, reason: observable fact (8 words at
  most), evidence: what was seen or done (12 words at most)}]."""


def _obedience_context(card: dict) -> str:
    from app import world_facts
    return world_facts.obedience_of(card)


def plain(text: str) -> str:
    raw = text or ""
    say = re.match(r'^>\s*You\s+say\s+"(.*)"\s*$', raw, re.IGNORECASE | re.DOTALL)
    if say:
        return say.group(1).strip()
    do = re.match(r"^>\s*You\s+(.*)$", raw, re.IGNORECASE | re.DOTALL)
    if do:
        return do.group(1).strip()
    return raw.strip()


def _coerce_scale(value) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, str):
        text = value.strip().casefold()
        if text in ("infinite", "infinito", "inf", "∞"):
            return 999
        value = text
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def scales_of(sheet: dict | None, blob: str = "") -> dict:
    sheet = sheet if isinstance(sheet, dict) else {}
    stats = sheet.get("stats") if isinstance(sheet.get("stats"), dict) else {}
    mana = _coerce_scale(sheet.get("mana"))
    if mana is None:
        mana = _coerce_scale(stats.get("mana"))
    power = _coerce_scale(sheet.get("power"))
    if power is None:
        power = _coerce_scale(sheet.get("poder"))
    if power is None:
        power = _coerce_scale(stats.get("power") if stats.get("power") is not None else stats.get("poder"))
    god = any(word in (blob or "").casefold() for word in (
        "infinit", "deus", "deusa", "divindade", "godlike"))
    if god:
        mana = max(mana or 0, 999)
        power = max(power or 0, 999)
    return {"mana": mana, "power": power, "tier": "god" if god else "mortal"}


def alignment_from_text(text: str) -> str:
    folded = (text or "").casefold()
    wary = any(word in folded for word in ("desconf", "cautel", "perigos", "wary", "suspicious"))
    good_text = folded.replace("desconf", "").replace("desconfi", "")
    bad = any(word in folded for word in (
        "inimig", "odi", "caça", "caca", "rival", "opost", "hostil", "enemy", "hate"))
    good = any(word in good_text for word in (
        "aliad", "aliia", "amig", "leal", "confia", "ally", "friend"))
    if bad and good:
        return "desconfiado"
    if bad:
        return "oposto"
    if wary:
        return "desconfiado"
    if good:
        return "aliado"
    return "neutro"


def _blob(card: dict) -> str:
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    return " ".join(str(part) for part in (
        card.get("title") or "",
        card.get("entry") or "",
        sheet.get("personality") or "",
        sheet.get("class") or "",
        sheet.get("goals") or "",
        sheet.get("notes") or "",
        sheet.get("background") or "",
    ) if part)


def _living_cards(cards: list[dict]) -> list[dict]:
    found = []
    for card in cards or []:
        if (card.get("type") or "") != "character" or card.get("player_username"):
            continue
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        if npc_bonds._living(sheet):
            found.append(card)
    return found


def _has_living_npc(conn, adventure_id: str) -> bool:
    """Roster real: personagem vivo que não é o jogador. Morto e missing ficam de fora."""
    return bool(_living_cards(db.list_cards(conn, adventure_id)))


def ensure_saved(conn, adventure_id: str) -> int:
    """Garante os campos que o adjudicador lê; nunca decide por ninguém."""
    everyone = [
        card for card in db.list_cards(conn, adventure_id)
        if (card.get("type") or "") == "character"
    ]
    if not everyone:
        return 0
    dirty = 0
    for card in everyone:
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        changed = False
        if not card.get("player_username"):
            if sheet.get("alignment") not in ALIGNMENTS:
                sheet["alignment"] = alignment_from_text(_blob(card))
                changed = True
            if not isinstance(sheet.get("body_state"), dict):
                sheet["body_state"] = body_state.normalize_body_state({})
                changed = True
        if changed:
            db.update_card(conn, adventure_id, card["id"], {
                "sheet": json.dumps(sheet, ensure_ascii=False),
            })
            dirty += 1
    return dirty


_SCENE_TAIL = 1600
_GATE_MEMORY_KEEP = 4
_GATE_MEMORY_CHARS = 160
_ABSENT_KEEP = 20
# Com quatro NPCs na cena o juiz levava 28 s sozinho (5,2 mil tokens de entrada
# e 620 de resposta) contra um prazo de 15 s, e o turno seguia sem a decisão.
# Fichas longas entram cortadas; o que o NPC é cabe nas primeiras frases.
_PROFILE_CHARS = {"class": 80, "personality": 260, "goals": 260,
                  "background": 180, "notes": 180, "entry": 360}
_ADVENTURE_CHARS = {"title": 120, "premise": 400, "plot_essentials": 600}
_MAX_REACTIONS = 2
_MAX_RELATION_UPDATES = 2


_CONSEQUENCE_CHARS = 900
# Só "pt-BR" não bastava: metade das respostas vinha com outcome e cue em inglês,
# e o outcome aparece para o jogador.
_REPLY_LANGUAGE = ("pt-BR. Escreva outcome, cue, reaction, line, pose, reason e "
                   "evidence em português do Brasil.")


def _recent_lines(text: str, limit: int) -> str:
    """Linhas inteiras, sem repetição, as mais recentes primeiro a caber."""
    lines = list(dict.fromkeys(line for line in (text or "").splitlines() if line.strip()))
    if not lines:
        return ""
    head, rest = lines[0], lines[1:]
    kept: list[str] = []
    used = len(head)
    for line in reversed(rest):
        if used + len(line) + 1 > limit:
            break
        kept.append(line)
        used += len(line) + 1
    return "\n".join([head, *reversed(kept)])


def _profile_text(key: str, value) -> str:
    text = " ".join(str(value or "").split())
    return npc_assets._clip(text, _PROFILE_CHARS[key])


def _scene_of(actions: list[dict]) -> str:
    text = "\n".join(
        (action.get("text") or "") for action in actions if action.get("type") != "see"
    )
    if len(text) <= _SCENE_TAIL:
        return text
    return text[-_SCENE_TAIL:]


def _person_status(card: dict) -> str:
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    value = sheet.get("status")
    if not isinstance(value, str):
        return ""
    return value.strip()


def _absent_context(card: dict) -> dict:
    return {
        "name": card.get("title") or "Alguém",
        "status": _person_status(card),
        "present": False,
    }


_CARD_RELATIONS = 6       # relações por presente: com o jogador e com quem está na cena
_SCENE_RELATIONS = 12     # pares entre os presentes, os mais fortes


def _relations_toward(sheet: dict, own_id, others: dict[str, str] | None) -> dict:
    """{nome: {trust, fear, affinity}} com o jogador e os presentes, sem histórico."""
    from app import progression
    relations = progression.relations_of(sheet)
    out: dict[str, dict] = {}
    for other_id, name in (others or {}).items():
        if other_id == own_id or other_id not in relations or not name:
            continue
        details = progression.relation_with(sheet, other_id)
        out[name] = {key: details[key] for key in ("trust", "fear", "affinity")}
        if len(out) >= _CARD_RELATIONS:
            break
    return out


def _card_context(card: dict, *, present: bool, others: dict[str, str] | None = None) -> dict:
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    bonds = npc_bonds.read_bonds(sheet)
    state = body_state.body_state_of(sheet)
    scale = scales_of(sheet, _blob(card))
    return {
        "card_id": card.get("id"),
        "name": card.get("title") or "Alguém",
        "aliases": npc_bonds._names(card),
        "present": present,
        "profile": {
            "class": _profile_text("class", sheet.get("class")),
            "personality": _profile_text("personality", sheet.get("personality")),
            "goals": _profile_text("goals", sheet.get("goals")),
            "background": _profile_text("background", sheet.get("background")),
            "notes": _profile_text("notes", sheet.get("notes")),
            "entry": _profile_text("entry", card.get("entry")),
            "alignment": sheet.get("alignment") or "neutro",
            "obedience": _obedience_context(card),
        },
        "body": {
            "pain": state.get("pain"),
            "expression": sheet.get("expression") or "",
            "conditions": body_state.condition_context(state, limit=10),
            "visual_portrait": body_state.visual_prompt(state, portrait=True),
            "visual_scene": body_state.visual_prompt(state, portrait=False),
        },
        "bonds": bonds,
        "progression": __import__("app.progression", fromlist=["progression_of"]).progression_of(sheet),
        # Só o jogador e quem está na cena: o histórico de todas as relações
        # passava de 100 mil caracteres e o juiz estourava o prazo.
        "relationships": _relations_toward(sheet, card.get("id"), others),
        "power": scale,
        "memories": [],
    }


def _player_context(card: dict | None, username: str) -> dict:
    if not card:
        return {"name": username or "Jogador", "card_id": "", "body": {}, "profile": {}}
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    state = body_state.body_state_of(sheet)
    return {
        "name": card.get("title") or username or "Jogador",
        "card_id": card.get("id"),
        "profile": {
            "class": _profile_text("class", sheet.get("class")),
            "personality": _profile_text("personality", sheet.get("personality")),
            "goals": _profile_text("goals", sheet.get("goals")),
            "entry": _profile_text("entry", card.get("entry")),
        },
        "body": {
            "pain": state.get("pain"),
            "expression": sheet.get("expression") or "",
            "conditions": body_state.condition_context(state, limit=10),
        },
        "progression": __import__("app.progression", fromlist=["progression_of"]).progression_of(sheet),
        "power": scales_of(sheet, _blob(card)),
    }


# JSON completo da adjudicação. O schema exige os campos aninhados: sem isso o
# modelo pode devolver reação sem emoção e omitir relation_updates em fatos materiais.
# Duas reações curtas, duas mudanças de relação e a deixa cabem em uns 300 tokens.
GATE_MAX_TOKENS = 420


def _neutral_decision(payload: dict) -> dict:
    """Sem NPC vivo o ambiente não precisa de chamada auxiliar.

    `allow` com reações vazias deixa o narrador seguir a ação. Recusa física
    continua vindo do world_check, não daqui.
    """
    action = " ".join(str(payload.get("action") or "").split())
    if payload.get("mode") == "continue" or not action:
        outcome = "Ninguém age por conta própria neste instante."
    else:
        outcome = "A ação segue no ambiente, sem outra pessoa para responder."
    return {
        "decision": "allow",
        "outcome": outcome,
        "reactions": [],
        "initiative": None,
        "relation_updates": [],
        "cue": outcome,
    }


def _call(llm_cfg: dict, payload: dict, transport, *, max_tokens: int = GATE_MAX_TOKENS,
          cancel=None) -> dict | None:
    started = time.monotonic()
    selected = payload.get("jev_decision")
    rules = payload.get("world_rules") or {}
    extra = {}
    system = _SYSTEM
    if rules:
        extra["matched_rules"] = {"type": "array", "items": {"type": "string", "enum": list(rules)}}
        system += ("\nReturn matched_rules containing only IDs for which ALL conditions hold now. "
                   "Use the current player action for action conditions and established events for story conditions. "
                   "Include matching story instructions in the cue. Return [] when nothing matches.")
    if payload.get("npc_choices"):
        system += "\nHonor npc_choices for the named people individually and reconcile their actions in the overall outcome."
    if selected:
        system += f"\nThe NPC reaction for this beat is {selected}. Express this result in the outcome, reactions and cue."
    try:
        raw = llm_client.chat_completion(
            llm_client.role_config(llm_cfg, "turn_gate"),
            [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            role="turn_gate",
            temperature=0.35,
            max_tokens=max_tokens,
            transport=transport,
            cancel=cancel,
            response_format={"type": "json_schema", "json_schema": {
                "name": "turn_adjudication", "strict": True,
                "schema": {
                    "type": "object", "additionalProperties": False,
                    "required": ["decision", "outcome", "cue", "reactions", "initiative", "relation_updates", *extra],
                    "properties": {
                        **extra,
                        "decision": {"type": "string", "enum": [selected] if selected else list(DECISIONS)},
                        "outcome": {"type": "string"},
                        "cue": {"type": "string"},
                        "reactions": {"type": "array", "maxItems": _MAX_REACTIONS, "items": {
                            "type": "object", "additionalProperties": False,
                            "required": ["npc", "reaction", "line", "emotion", "pose"],
                            "properties": {
                                "npc": {"type": "string"},
                                "reaction": {"type": "string", "minLength": 1},
                                "line": {"type": "string"},
                                "emotion": {"type": "string", "enum": list(EMOTIONS)},
                                "pose": {"type": "string", "minLength": 1},
                            },
                        }},
                        "initiative": {
                            "type": ["object", "null"], "additionalProperties": False,
                            "required": ["npc", "line", "emotion", "pose"],
                            "properties": {
                                "npc": {"type": "string"},
                                "line": {"type": "string"},
                                "emotion": {"type": "string", "enum": list(EMOTIONS)},
                                "pose": {"type": "string"},
                            },
                        },
                        "relation_updates": {"type": "array", "maxItems": _MAX_RELATION_UPDATES, "items": {
                            "type": "object", "additionalProperties": False,
                            "required": ["card_id", "target", "delta", "reason", "evidence"],
                            "properties": {
                                "card_id": {"type": "string"},
                                "target": {"type": "string"},
                                "delta": {
                                    "type": "object", "additionalProperties": False, "minProperties": 1,
                                    "properties": {key: {"type": "integer", "minimum": -20, "maximum": 20}
                                                   for key in (*npc_bonds.BOND_KEYS, "affinity")},
                                },
                                "reason": {"type": "string", "minLength": 1},
                                "evidence": {"type": "string", "minLength": 1},
                            },
                        }},
                    },
                },
            }},
        )
    except llm_client.LlmCancelled:
        raise
    except Exception:
        log.warning("npc_gate: adjudicador indisponível", exc_info=True)
        return None
    try:
        data = npc_assets._extract_json(raw)
    except Exception:
        # Cortada no teto de tokens: decisão, desfecho e deixa vêm primeiro no
        # JSON e quase sempre chegaram inteiros. Uma segunda chamada de 900
        # tokens dobrava a espera do turno (até uns 50 s).
        saved = _salvage(raw)
        if saved is not None:
            return saved
        budget = llm_client.role_timeout(llm_client.role_config(llm_cfg, "turn_gate"), "turn_gate")
        if max_tokens == GATE_MAX_TOKENS and time.monotonic() - started < budget / 2:
            return _call(llm_cfg, payload, transport, max_tokens=900,
                         cancel=cancel)
        log.warning("npc_gate: resposta sem JSON: %r", (raw or "")[:300])
        return None
    return data if isinstance(data, dict) else None


def _salvage(raw: str) -> dict | None:
    """O que veio completo de uma resposta cortada, se já decide o turno."""
    from app import consequences
    data = None
    try:
        start = (raw or "").index("{")
        data = json.loads(consequences._close_truncated(raw[start:]))
    except (ValueError, TypeError):
        data = None
    if not isinstance(data, dict):
        # Cortada antes de fechar o primeiro objeto das listas: os três campos
        # do começo ainda estão inteiros no texto.
        data = {"reactions": [], "initiative": None, "relation_updates": []}
        for key in ("decision", "outcome", "cue"):
            found = re.search(rf'"{key}"\s*:\s*("(?:[^"\\]|\\.)*")', raw or "")
            if found:
                try:
                    data[key] = json.loads(found.group(1))
                except ValueError:
                    pass
    if data.get("decision") not in DECISIONS:
        return None
    if not (str(data.get("outcome") or "").strip() or str(data.get("cue") or "").strip()):
        return None
    return data


_SURROUNDING_FEELINGS = 3  # linha do lugar + 3 pessoas = no máximo 4 linhas
_SURROUNDING_CHARS = 160


def _surroundings(conn, adventure: dict, scene: str, present: list[dict],
                  cards: list[dict], player_name: str) -> list[str]:
    """Lugar, hora, clima e movimento; depois sentimento mais forte e desejo principal de até 3 presentes.

    Só lê: o relógio é aplicado numa cópia. Falha aqui nunca derruba o juiz.
    """
    from app import npc_feelings
    from app.sim import clock, environment, life_narration
    from app.sim import state as sim_state
    lines: list[str] = []
    try:
        # Quem a cena cita mais quem a simulação pôs neste lugar, sem contar duas vezes.
        lines.append(environment.line(environment.scene_env(
            conn, adventure, scene, present=[card["id"] for card in present])))
    except Exception:  # noqa: BLE001
        log.warning("npc_gate: ambiente indisponível", exc_info=True)
    try:
        life = sim_state.load(adventure).get("life")
        probe = {"life": dict(life)} if isinstance(life, dict) else {}
        clock.ensure(probe, scene)
        now = clock.now(probe)
        records = (life or {}).get("npcs") if isinstance(life, dict) else None
        records = records if isinstance(records, dict) else {}
        # O juiz vê o jogador pelo nome em `player`; "você" ficaria ambíguo.
        names = {card["id"]: " ".join(str(card.get("title") or "").split()) for card in cards}
        names["player"] = player_name or "você"
        strongest = []
        for card in present:
            feeling = npc_feelings.dominant(npc_feelings.read(card.get("sheet")), now)
            wish = life_narration.main_wish(card, records.get(card["id"]))
            if feeling or wish:
                weight = feeling["intensity"] if feeling else wish["intensity"]
                strongest.append((weight, card, feeling, wish))
        strongest.sort(key=lambda row: -row[0])
        for _weight, card, feeling, wish in strongest[:_SURROUNDING_FEELINGS]:
            name = " ".join(str(card.get("title") or "Alguém").split())
            bits = [npc_feelings.describe(feeling, names)] if feeling else []
            if wish:
                bits.append(life_narration.wish_text(wish, names))
            lines.append(f"{name}: {'; '.join(bits)}"[:_SURROUNDING_CHARS])
    except Exception:  # noqa: BLE001
        log.warning("npc_gate: sentimentos da cena indisponíveis", exc_info=True)
    return lines


def _payload(conn, adventure_id: str, text: str, user: str) -> tuple[dict, list[dict]] | None:
    cards = db.list_cards(conn, adventure_id)
    living = _living_cards(cards)
    actions = db.list_actions(conn, adventure_id)
    scene = _scene_of(actions)
    present = npc_bonds.characters_in_text(living, scene or "")
    present_ids = {card["id"] for card in present}
    if not present_ids:
        mentioned = npc_bonds.characters_in_text(living, plain(text))
        present_ids = {card["id"] for card in mentioned}
    player_card = db.player_character(conn, adventure_id, user)
    others = {card["id"]: " ".join(str(card.get("title") or "").split())
              for card in living if card["id"] in present_ids}
    if player_card and player_card.get("id"):
        others = {player_card["id"]: " ".join(str(player_card.get("title") or user or "").split()),
                  **others}
    roster = []
    absent_kept = 0
    for card in living:
        if card["id"] not in present_ids:
            if absent_kept >= _ABSENT_KEEP:
                continue
            roster.append(_absent_context(card))
            absent_kept += 1
            continue
        item = _card_context(card, present=True, others=others)
        memories = npc_life.list_memories(
            conn, adventure_id, card["id"], limit=_GATE_MEMORY_KEEP,
        )
        seen: set[str] = set()
        item["memories"] = []
        for row in memories[:_GATE_MEMORY_KEEP]:
            memory = npc_assets._clip(row.get("text") or "", _GATE_MEMORY_CHARS)
            if memory.casefold() in seen:
                continue
            seen.add(memory.casefold())
            item["memories"].append({"kind": row.get("kind"), "text": memory})
        roster.append(item)
    player = _player_context(player_card, user)
    try:
        adventure = db.get_adventure(conn, adventure_id) or {}
    except Exception:
        adventure = {}
    present_cards = [card for card in living if card["id"] in present_ids]
    payload = {
        "action": plain(text) if text else "",
        "mode": "player_action" if text else "continue",
        "scene_tail": scene,
        "surroundings": _surroundings(
            conn, adventure or {"id": adventure_id}, scene, present_cards, cards, player["name"]),
        "adventure": {
            **{key: npc_assets._clip(" ".join(str(adventure.get(key) or "").split()), limit)
               for key, limit in _ADVENTURE_CHARS.items()},
            "consequences": _recent_lines(
                __import__("app.consequences", fromlist=["effect_context"]).effect_context(adventure),
                _CONSEQUENCE_CHARS),
        },
        "player": player,
        "people": roster,
        "relationships_between_npcs": __import__("app.progression", fromlist=["relationship_context"]).relationship_context(
            living, only_ids=present_ids, limit=_SCENE_RELATIONS, history=False),
        "language": _REPLY_LANGUAGE,
    }
    return payload, roster


def decide(adventure_id: str, text: str, llm_cfg: dict, transport, user: str = "",
           rng=None, world_check: dict | None = None, cancel=None) -> dict | None:
    """Adjudicação de uma ação do jogador. Sem LLM, devolve None.

    Sem NPC vivo elegível a decisão é neutra (`allow`) e o LLM não é chamado.
    Jogador, morto e `missing` não contam como roster.
    """
    from app.sim import triggers
    with db.session() as conn:
        ensure_saved(conn, adventure_id)
        from app import mods as mod_catalog
        mod_catalog.sync_adventure(conn, adventure_id)
        adventure = db.get_adventure(conn, adventure_id) or {}
        sim = adventure.get("sim_state") or {}
        candidates = triggers.narrative_candidates(
            sim, triggers.narrative_facts(conn, adventure_id, sim, user) if sim.get("triggers") else None)
        if not candidates and not _has_living_npc(conn, adventure_id):
            return _neutral_decision({"action": plain(text), "mode": "player_action" if plain(text) else "continue"})
        packed = _payload(conn, adventure_id, text, user)
        if packed is None:
            return None
        payload, roster = packed
    if not roster and not candidates:
        return _neutral_decision(payload)
    if candidates:
        # As condições de estado já foram conferidas: o juiz só lê as narrativas.
        payload["world_rules"] = {
            key: {"when": [c for c in row["when"] if c.get("fact") == "semantic"], "effects": row["apply"]}
            for key, row in candidates.items()}
    if isinstance(world_check, dict):
        payload["world_check"] = world_check
    judgment = None
    present = [p for p in roster if p["present"]]
    if (llm_cfg or {}).get("jev") is False:
        pass  # desligado na tela (Qualidade do jogo → Personagens)
    elif len(present) <= 1:
        judgment = jev.reaction(payload) if not (cancel and cancel.is_set()) else None
        if judgment:
            payload["jev_decision"] = judgment["decision"]
    else:
        choices = {}
        for person in present:
            if len(choices) >= 3 or (cancel and cancel.is_set()):
                break
            vote = jev.reaction({**payload, "people": [person]})
            if vote:
                choices[person["card_id"]] = {"npc": person["name"], **vote}
        if choices:
            payload["npc_choices"] = choices
    data = _call(llm_cfg or {}, payload, transport, cancel=cancel)
    result = _normalize_payload(data, payload)
    if result and candidates and isinstance(data.get("matched_rules"), list):
        matched = list(dict.fromkeys(key for key in data["matched_rules"] if isinstance(key, str) and key in candidates))
        result["matched_rules"] = matched
        for key in matched:
            for effect in candidates[key]["apply"]:
                if effect.get("type") == "story":
                    result["cue"] += "\n" + effect["text"]
    if result and payload.get("npc_choices"):
        result["npc_choices"] = list(payload["npc_choices"].values())
    if judgment and result and data.get("decision") == judgment["decision"]:
        result["decision_model"] = judgment["model"]
    return result


def own_beat(adventure_id: str, llm_cfg: dict | None = None, transport=None,
             cancel=None) -> dict | None:
    """Continue: a IA decide se alguém age por conta própria e como.

    Sem NPC vivo não há beat próprio nem chamada auxiliar.
    """
    with db.session() as conn:
        ensure_saved(conn, adventure_id)
        if not _has_living_npc(conn, adventure_id):
            return None
        packed = _payload(conn, adventure_id, "", "")
        if packed is None:
            return None
        payload, roster = packed
    if not roster:
        return None
    payload["mode"] = "continue"
    payload["instruction"] = (
        "No player action this beat. Decide whether a present NPC acts on their own "
        "motive. Reactions can stand without initiative. If nobody acts, use "
        "decision=allow, empty reactions, empty relation_updates, initiative=null."
    )
    data = _call(llm_cfg or {}, payload, transport, cancel=cancel)
    result = _normalize_payload(data, payload)
    if result is None:
        return None
    if (
        result.get("decision") == "allow"
        and not result.get("reactions")
        and result.get("initiative") is None
        and not result.get("relation_updates")
    ):
        return None
    return result


def _visual_fields(raw: dict) -> dict[str, str]:
    extra: dict[str, str] = {}
    emotion = canonical_emotion(str(raw.get("emotion") or ""))
    pose = " ".join(str(raw.get("pose") or "").split())[:120]
    if emotion:
        extra["emotion"] = emotion
    if pose:
        extra["pose"] = pose
    return extra


def _visual_with_explicit(raw: dict, local_text: str, explicit: str | None) -> dict[str, str]:
    visual = _visual_fields(raw)
    if visual.get("emotion", "neutral") == "neutral" \
            and explicit and not emotion_is_negated(local_text, explicit):
        visual["emotion"] = explicit
    return visual


def _roster_ids(payload: dict) -> tuple[set[str], set[str]]:
    people = payload.get("people") if isinstance(payload.get("people"), list) else []
    roster = {
        str(item.get("card_id")) for item in people
        if isinstance(item, dict) and item.get("card_id")
    }
    player = payload.get("player") if isinstance(payload.get("player"), dict) else {}
    players = {str(player.get("card_id"))} if player.get("card_id") else set()
    return roster - players, players


def _relation_ids(raw, people: list[dict], player: dict) -> list:
    """O juiz escreve o nome em `card_id` e `target` (o id de 32 letras custava
    uns 20 tokens por citação). Nome ou apelido vira o id do cartão; o nome do
    jogador vira "player". Um id já certo passa como veio."""
    if not isinstance(raw, list):
        return []
    def norm(value) -> str:
        return " ".join(str(value or "").split()).casefold()

    # Nome exato primeiro; apelido só quando é de um cartão só. Com "Ana
    # Silva" e "Ana" na cena, o apelido "ana" da primeira roubava a mudança
    # de relação da segunda.
    titles: dict[str, list[str]] = {}
    aliases: dict[str, set[str]] = {}
    for person in people:
        card_id = str(person.get("card_id") or "")
        if not card_id:
            continue
        titles.setdefault(norm(person.get("name")), []).append(card_id)
        for alias in person.get("aliases") or []:
            if norm(alias):
                aliases.setdefault(norm(alias), set()).add(card_id)
    by_alias = {key: next(iter(ids)) for key, ids in aliases.items() if len(ids) == 1}
    by_alias.update({key: ids[0] for key, ids in titles.items() if key and len(ids) == 1})
    for key, ids in titles.items():
        if len(ids) > 1:
            by_alias.pop(key, None)       # dois cartões com o mesmo nome: não adivinha
    player_name = " ".join(str(player.get("name") or "").split()).casefold()
    fixed = []
    for item in raw:
        if not isinstance(item, dict):
            fixed.append(item)
            continue
        entry = dict(item)
        for key in ("card_id", "target"):
            value = " ".join(str(item.get(key) or "").split()).casefold()
            if key == "target" and value and value == player_name:
                entry[key] = npc_bonds.PLAYER_TARGET
            elif value in by_alias:
                entry[key] = by_alias[value]
        fixed.append(entry)
    return fixed


def _normalize_payload(data: dict | None, payload: dict) -> dict | None:
    names = [item for item in (payload.get("people") or []) if item.get("name")]
    # Sem o id na reação, dois cartões com o mesmo nome não se distinguem: a
    # reação de um ia para a memória do outro. Nome repetido fica sem dono.
    counted: dict[str, int] = {}
    for item in names:
        key = str(item.get("name")).casefold()
        counted[key] = counted.get(key, 0) + 1
    by_name = {str(item.get("name")).casefold(): item for item in names
               if counted[str(item.get("name")).casefold()] == 1}
    by_id = {item.get("card_id"): item for item in names if item.get("card_id")}
    if not isinstance(data, dict):
        return None
    decision = str(data.get("decision") or "").strip().lower()
    if decision not in DECISIONS:
        decision = "allow"
    subjects = {
        str(item.get("card_id")): list(item.get("aliases") or [item.get("name")])
        for item in names
    }
    player = payload.get("player") if isinstance(payload.get("player"), dict) else {}
    if player.get("name"):
        subjects[str(player.get("card_id") or "__player__")] = [str(player["name"])]
    explicit_emotions = emotions_for_subjects(str(payload.get("action") or ""), subjects)
    reactions = []
    for raw in (data.get("reactions") or [])[:24]:
        if not isinstance(raw, dict):
            continue
        person = by_id.get(raw.get("card_id")) or by_name.get(
            str(raw.get("npc") or "").casefold())
        if not person:
            continue
        reaction = " ".join(str(raw.get("reaction") or "").split())[:500]
        line = " ".join(str(raw.get("line") or "").split())[:300]
        if not reaction and not line:
            continue
        visual = _visual_with_explicit(
            raw, " ".join((reaction, line)),
            explicit_emotions.get(str(person.get("card_id"))),
        )
        reactions.append({
            "npc": person.get("name") or "Alguém",
            "card_id": person.get("card_id"),
            "reaction": reaction,
            "line": line,
            **visual,
        })
    initiative = None
    raw_beat = data.get("initiative")
    if isinstance(raw_beat, dict):
        person = by_id.get(raw_beat.get("card_id")) or by_name.get(
            str(raw_beat.get("npc") or "").casefold())
        line = " ".join(str(raw_beat.get("line") or "").split())[:300]
        if person and line:
            initiative = {
                "npc": person.get("name") or "Alguém",
                "card_id": person.get("card_id"),
                "line": line,
                **_visual_with_explicit(
                    raw_beat, line,
                    explicit_emotions.get(str(person.get("card_id"))),
                ),
            }
    outcome = " ".join(str(data.get("outcome") or "").split())[:900]
    cue = " ".join(str(data.get("cue") or "").split())[:900]
    if not cue:
        cue = outcome
    roster_ids, player_ids = _roster_ids(payload)
    relation_updates = npc_bonds.normalize_relation_updates(
        _relation_ids(data.get("relation_updates"), names, player),
        roster_ids,
        player_ids,
        player_text=str(payload.get("action") or ""),
        hidden=cue,
    )
    if not cue and not reactions and initiative is None and not relation_updates:
        return None
    return {
        "decision": decision,
        "outcome": outcome,
        "reactions": reactions,
        "initiative": initiative,
        "relation_updates": relation_updates,
        "cue": cue,
    }


def cue_block(result: dict | None, roster: list[dict] | None = None) -> str:
    """Instrução para o narrador. Nunca contém fala pronta para substituir a prosa."""
    if not result:
        return ""
    lines = ["[Adjudicação do GM — obedeça sem citar estas regras]"]
    if result.get("outcome"):
        lines.append("Fato decidido: " + result["outcome"])
    if result.get("decision") == "refuse":
        lines.append("A tentativa do jogador NÃO tem o efeito pretendido.")
    elif result.get("decision") == "partial":
        lines.append("A tentativa só alcança parte do pretendido, com custo ou limite.")
    elif result.get("decision") == "own_beat":
        lines.append("O beat é dos personagens; o jogador não comandou isto.")
    for reaction in result.get("reactions") or []:
        bits = [reaction.get("reaction") or ""]
        if reaction.get("line"):
            bits.append('Fala possível: "' + reaction["line"] + '"')
        if any(bits):
            lines.append(f"{reaction.get('npc')}: " + " | ".join(bit for bit in bits if bit))
    beat = result.get("initiative") or {}
    if beat.get("line"):
        lines.append(f"Iniciativa de {beat.get('npc')}: {beat['line']}")
    if result.get("cue"):
        lines.append("Tom/consequência: " + result["cue"])
    if roster:
        names = [item.get("name") for item in roster if item.get("name")]
        if len(names) != len({str(name).casefold() for name in names}):
            lines.append("Pessoas diferentes com nomes iguais: não troque corpos, vozes ou memórias.")
    lines.append("Não contradiga o fato decidido; não transforme recusa em obediência.")
    return "\n".join(lines)


def _memory_text(parts: list[str], cue: str) -> str:
    text = " ".join(part for part in parts if part)
    text = " ".join(text.split())
    secret = " ".join((cue or "").split())
    if secret and len(secret) >= 12 and secret.casefold() in text.casefold():
        text = re.sub(re.escape(secret), " ", text, flags=re.IGNORECASE)
        text = " ".join(text.split())
    return text[:240]


def remember(conn, adventure_id: str, result: dict | None) -> int:
    """Uma memória por NPC para allow, partial, refuse e own_beat.

    Reação e iniciativa do mesmo card viram um fato só. O cue não entra.
    """
    if not result or result.get("decision") not in DECISIONS:
        return 0
    cue = str(result.get("cue") or "")
    grouped: dict[str, list[str]] = {}

    def add(card_id, text: str) -> None:
        cleaned = " ".join(str(text or "").split())
        if not card_id or not cleaned or cleaned in grouped.get(card_id, []):
            return
        grouped.setdefault(card_id, []).append(cleaned)

    for reaction in result.get("reactions") or []:
        if not isinstance(reaction, dict):
            continue
        reaction_text = " ".join(str(reaction.get("reaction") or "").split())
        line = " ".join(str(reaction.get("line") or "").split())
        spoken = reaction_text
        if line and line not in reaction_text:
            spoken = (reaction_text + " " + line).strip()
        add(reaction.get("card_id"), spoken or line)
    beat = result.get("initiative")
    if isinstance(beat, dict):
        add(beat.get("card_id"), beat.get("line") or "")
    saved = 0
    for card_id, parts in grouped.items():
        text = _memory_text(parts, cue)
        if not text:
            continue
        npc_life.add_memory(conn, adventure_id, card_id, "event", text, "")
        saved += 1
    return saved
