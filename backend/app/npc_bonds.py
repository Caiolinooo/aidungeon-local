"""Vínculo vivo do NPC: emoção, intenção e relação com o jogador e outros NPCs.

O commit do turno chama `apply_adjudication`: deltas pequenos, teto por campo,
clamp 0–100 e log de seq/evidência. O turno seguinte mostra o resultado só na
user final — o prefixo cacheado da janela não se mexe.

Pesos: relationship, trust, distrust, fear, desire, boldness.
Postura: help, resist, negotiate, flirt, avoid, flee, attack, por pontuação
(vínculos, sentimentos com alvo no jogador e ambiente da cena).
"""

from __future__ import annotations

import copy
import json
import logging
import random
import re

from app import db, npc_assets, npc_feelings, progression, voice_emotion
from app.voice_emotion import canonical_emotion, emotion_from_text

log = logging.getLogger(__name__)

BOND_KEYS = ("relationship", "trust", "distrust", "fear", "desire", "boldness")
DEFAULTS = {
    "relationship": 40,
    "trust": 40,
    "distrust": 30,
    "fear": 15,
    "desire": 15,
    "boldness": 40,
}
BOND_MIN = 0
BOND_MAX = 100

STANCES = ("help", "resist", "negotiate", "flirt", "avoid", "flee", "attack")

_WANTS = {
    "help": "help the player right now",
    "resist": "resist the player",
    "negotiate": "bargain with the player for something in return",
    "flirt": "move closer to the player",
    "avoid": "keep their distance from the player without fleeing",
    "flee": "leave this scene",
    "attack": "attack the player",
}

# Pontuação da postura. A postura antiga ganha um bônus fixo; o termo de
# vínculo entra com metade do peso, limitado a ±0.5. Com entradas neutras a
# antiga fica com ≥ 0.7 e as outras com ≤ 0.5: o resultado é o de antes.
LEGACY_BONUS = 1.2
BOND_WEIGHT = 0.5
BOND_LIMIT = 0.5
# Ruído de `stance_of` com rng. Nunca entra em `attack_intent`.
NOISE = 0.15
# Combate só começa com `attack` à frente da segunda postura por esta margem.
ATTACK_MARGIN = 0.3
# Raiva ou ressentimento contra o jogador que, sozinhos, autorizam a briga.
ATTACK_FEELINGS = ("raiva", "ressentimento")
ATTACK_FEELING_MIN = 60
# Afinidade de outro presente que conta como aliado.
ALLY_AFFINITY = 60

# Sentimento (com alvo no jogador) → peso por postura, × intensidade/100.
FEELING_WEIGHTS: dict[str, dict[str, float]] = {
    "gratidao": {"help": 1.5},
    "admiracao": {"help": 1.0, "flirt": 0.3},
    "ternura": {"help": 1.2, "flirt": 0.5},
    "paixao": {"flirt": 2.0},
    "alegria": {"help": 0.5},
    "esperanca": {"negotiate": 0.6, "help": 0.4},
    "medo": {"flee": 1.4, "avoid": 1.0, "attack": -0.8},
    "ansiedade": {"avoid": 1.0},
    "desconfianca": {"resist": 0.8, "negotiate": 0.6, "avoid": 0.4},
    "raiva": {"attack": 1.8, "resist": 0.3},
    "ressentimento": {"resist": 0.8, "attack": 1.0, "help": -0.8},
    "ciume": {"resist": 0.8, "attack": 0.6},
    "inveja": {"negotiate": 0.6, "resist": 0.6},
    "desprezo": {"resist": 1.0, "avoid": 0.6},
    "nojo": {"avoid": 1.2},
    "culpa": {"help": 0.8, "avoid": 0.6},
    "vergonha": {"avoid": 1.4},
    "curiosidade": {"negotiate": 0.6, "help": 0.3},
}

# Flag do ambiente (`environment.scene_env()["flags"]` + allies_present) → peso.
ENV_WEIGHTS: dict[str, dict[str, float]] = {
    "public": {"attack": -0.8, "negotiate": 0.3},
    "guards": {"attack": -1.0, "resist": 0.3, "flee": -0.2},
    "allies_present": {"attack": 0.4, "resist": 0.3, "flee": -0.5},
    "night": {"flee": 0.2, "attack": 0.2},
    "wild": {"attack": 0.3, "flee": 0.3},
    # Em casa ou no trabalho (`life.npcs`): defende o lugar, não foge dele.
    "at_home": {"attack": 0.3, "resist": 0.3, "flee": -0.3},
    "at_work": {"attack": 0.3, "resist": 0.3, "flee": -0.3},
}

# Traço do perfil (0-100, 50 neutro) → peso por postura, × (traço − 50) / 50.
TRAIT_WEIGHTS: dict[str, dict[str, float]] = {
    "corajoso": {"flee": -0.8, "avoid": -0.8},
    "ambicioso": {"negotiate": 0.6},
    "empatico": {"help": 0.6},
}
# O ruído cresce com a impulsividade (× 1 + impulsivo/100) e à noite ou no ermo.
NOISE_RISKY = 1.5


MOMENT_MARKER = "[NPC moment]"
_SCENE_LIMIT = 4
_MOMENT_CUE = (
    "Private cue: follow it, do not quote it. "
    "Each living person takes one visible action this beat "
    "(a step, a hand, a refusal, a demand) besides any spoken line. "
    "stance resist, avoid, negotiate, flee or attack: an attempt to grab, move, undress, kiss "
    "or command them fails, and they stop it with their body. "
    "stance negotiate: they ask for something in return before giving anything. "
    "stance avoid: they keep their distance and answer short, without leaving. "
    "stance flirt: they choose the next move and do not instantly undress, leave or submit. "
    "stance help: they help the task, not surrender. "
    "Narrate the cost and the consequence. The scene must change."
)


def clamp(value: int) -> int:
    return max(BOND_MIN, min(BOND_MAX, int(value)))


def read_bonds(sheet: dict | None) -> dict[str, int]:
    """Lê os pesos. Ficha sem `bonds` usa o ponto de partida, sem gravar."""
    raw = sheet.get("bonds") if isinstance(sheet, dict) else None
    bonds = dict(DEFAULTS)
    if isinstance(raw, dict):
        for key in BOND_KEYS:
            if key not in raw:
                continue
            try:
                bonds[key] = clamp(int(raw[key]))
            except (TypeError, ValueError):
                continue
    return bonds


def write_bonds(sheet: dict, bonds: dict[str, int]) -> dict:
    """Devolve a ficha com os cinco pesos. O resto do JSON fica."""
    updated = dict(sheet or {})
    updated["bonds"] = {key: clamp(bonds[key]) for key in BOND_KEYS}
    return updated


# Mesmos tetos do histórico NPC↔NPC em progression.update_relation.
PLAYER_TARGET = "player"
NPC_RELATION_KEYS = ("trust", "fear", "affinity")
MAX_DELTA_PER_FIELD = 20
MAX_RELATION_UPDATES = 12
BOND_LOG_CAP = 8
EVIDENCE_CAP = 240
PUBLIC_CHANGE_KEYS = ("card_id", "name", "target", "delta", "reason", "evidence")

_EXPRESSION_FOR = {
    "joy": "smiling",
    "anger": "angry",
    "fear": "afraid",
    "sadness": "sad",
    "tenderness": "tender",
    "surprise": "surprised",
    "disgust": "disgusted",
    "neutral": "neutral",
}
_MATERIAL = re.compile(
    r"(?i)(?<!\w)(soco\w*|golpe\w*|ferid\w*|sangr\w*|ataqu\w*|attack\w*|threat\w*|"
    r"amea[cç]\w*|matar|mato|kill\w*|punch\w*|presente\w*|gift\w*|beij\w*|kiss\w*|"
    r"recus\w*|refus\w*|trai\w*|salv\w*|proteg\w*|protect\w*|insult\w*|"
    r"empurr\w*|faca|facada|cusp\w*|ajud\w*|thank\w*|obrigad\w*|heal\w*|"
    r"roub\w*|steal\w*|mentir\w*|lied|betray\w*|agress\w*|wound\w*|"
    r"esfaque\w*|estrangul\w*|chute\w*|chutar|apanh\w*|hurt\w*)(?!\w)"
)
_SMALL_TALK = re.compile(
    r"(?i)(?<!\w)(oi|ol[aá]|hey|hi|hello|tudo bem|como vai|bom dia|boa tarde|"
    r"boa noite|how are you|nice weather|small talk|conversa fiada|cumpriment\w*|"
    r"acena\w*|waves?|looks at|olha para|fica perto|standing near|stands near|"
    r"aproxim\w*|por perto)(?!\w)"
)
_RECIPROCAL = re.compile(
    r"(?i)(?<!\w)(retribu\w*|correspond\w*|beija de volta|kisses back|"
    r"aceita o beijo|accepts the kiss|reciproc\w*|devolve o beijo|"
    r"ambos querem|beija tamb[eé]m|kisses too)(?!\w)"
)
_HIDDEN = re.compile(
    r"(?i)(motiva[cç][aã]o oculta|hidden motive|private knowledge|"
    r"segredo\s*:|secret\s*:|\[npc moment\]|\[adjudica)"
)


def alignment_from_bonds(bonds: dict[str, int]) -> str:
    """Lado diante do jogador, só a partir dos pesos. Não lê o rótulo antigo."""
    trust = int(bonds.get("trust", 0))
    relationship = int(bonds.get("relationship", 0))
    distrust = int(bonds.get("distrust", 0))
    fear = int(bonds.get("fear", 0))
    if relationship <= 25 and distrust >= 55 and trust <= 30:
        return "oposto"
    if distrust >= 55 or (trust <= 30 and distrust >= 40) or (fear >= 55 and trust <= 35):
        return "desconfiado"
    if trust >= 60 and relationship >= 55 and distrust <= 40 and fear < 60:
        return "aliado"
    return "neutro"


def _expression_for(emotion: str, current: str) -> str:
    mapped = _EXPRESSION_FOR.get(emotion or "")
    if not mapped:
        return current
    if emotion == "neutral" and current.strip():
        return current
    return mapped


def _limit_delta(raw, allowed: tuple[str, ...]) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    limited: dict[str, int] = {}
    for key in allowed:
        if key not in raw or isinstance(raw[key], bool):
            continue
        try:
            value = int(raw[key])
        except (TypeError, ValueError):
            continue
        if value == 0:
            continue
        limited[key] = max(-MAX_DELTA_PER_FIELD, min(MAX_DELTA_PER_FIELD, value))
    return limited


def _public_text(text: str, hidden: str = "") -> str:
    cleaned = " ".join(str(text or "").split())
    secret = " ".join(str(hidden or "").split())
    if secret and len(secret) >= 12 and secret.casefold() in cleaned.casefold():
        cleaned = re.sub(re.escape(secret), " ", cleaned, flags=re.IGNORECASE)
        cleaned = " ".join(cleaned.split())
    if _HIDDEN.search(cleaned):
        return ""
    return cleaned[:EVIDENCE_CAP]


def _immaterial(own: str, evidence: str, action: str = "") -> bool:
    """Small talk e proximidade não movem vínculo. Fato material no próprio update, sim."""
    if _MATERIAL.search(own or ""):
        return False
    if _SMALL_TALK.search(own or ""):
        return True
    if _SMALL_TALK.search(action or "") and not _MATERIAL.search(action or ""):
        return True
    if not " ".join(str(evidence or "").split()) and not _MATERIAL.search(action or ""):
        return True
    return False


def normalize_relation_updates(raw, roster_ids: set[str], player_ids: set[str], *,
                               player_text: str = "", hidden: str = "") -> list[dict]:
    """Valida alvos contra o roster e limita o delta por par no turno.

    Alvo inexistente, o card do jogador e auto-alvo saem. Small talk e
    proximidade sem fato material saem. Desejo só sobe com reciprocidade
    explícita. O resultado só tem campos públicos.
    """
    if not isinstance(raw, list):
        return []
    roster = {str(item) for item in roster_ids if item}
    players = {str(item) for item in player_ids if item}
    merged: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    for item in raw[: MAX_RELATION_UPDATES * 2]:
        if not isinstance(item, dict):
            continue
        card_id = str(item.get("card_id") or "").strip()
        target = str(item.get("target") or "").strip()
        if card_id not in roster or card_id in players:
            continue
        if target.casefold() == PLAYER_TARGET:
            target = PLAYER_TARGET
        elif target in players or target not in roster or target == card_id:
            continue
        allowed = BOND_KEYS if target == PLAYER_TARGET else NPC_RELATION_KEYS
        delta = _limit_delta(item.get("delta"), allowed)
        reason = _public_text(item.get("reason"), hidden)
        evidence = _public_text(item.get("evidence"), hidden)
        action = player_text if target == PLAYER_TARGET else ""
        if delta.get("desire", 0) > 0 and not _RECIPROCAL.search(
            " ".join((action, reason, evidence))
        ):
            delta.pop("desire", None)
        if _immaterial(f"{reason} {evidence}", evidence, action) or not delta:
            continue
        key = (card_id, target)
        slot = merged.get(key)
        if slot is None:
            slot = {
                "card_id": card_id,
                "target": target,
                "delta": {},
                "reason": reason,
                "evidence": evidence,
            }
            merged[key] = slot
            order.append(key)
        elif reason and not slot["reason"]:
            slot["reason"] = reason
        if evidence and slot["evidence"] == "":
            slot["evidence"] = evidence
        for field, value in delta.items():
            total = slot["delta"].get(field, 0) + value
            total = max(-MAX_DELTA_PER_FIELD, min(MAX_DELTA_PER_FIELD, total))
            if total:
                slot["delta"][field] = total
            else:
                slot["delta"].pop(field, None)
    found = []
    for key in order:
        item = merged[key]
        if not item["delta"]:
            continue
        found.append({field: item[field] for field in PUBLIC_CHANGE_KEYS if field != "name"})
        if len(found) >= MAX_RELATION_UPDATES:
            break
    return found


def _seq_of(seq: int) -> int:
    try:
        return int(seq)
    except (TypeError, ValueError):
        return 0


def _already_logged(log, seq: int, target: str) -> bool:
    for entry in log or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("seq") == seq and entry.get("target") == target:
            return True
    return False


def _applied_move(before: dict[str, int], delta: dict[str, int],
                  keys: tuple[str, ...]) -> dict[str, int]:
    applied: dict[str, int] = {}
    for key in keys:
        if key not in delta:
            continue
        after = clamp(int(before.get(key, 0)) + int(delta[key]))
        moved = after - int(before.get(key, 0))
        if moved:
            applied[key] = moved
    return applied


def _public_change(card: dict, target: str, delta: dict[str, int],
                   reason: str, evidence: str) -> dict:
    return {
        "card_id": card.get("id"),
        "name": " ".join(str(card.get("title") or "Alguém").split()) or "Alguém",
        "target": target,
        "delta": dict(delta),
        "reason": reason,
        "evidence": evidence,
    }


def _reaction_action(raw: dict) -> str:
    action = " ".join(str(raw.get("reaction") or "").split())
    line = " ".join(str(raw.get("line") or "").split())
    if line and line not in action:
        action = (action + " " + line).strip()
    return action[:EVIDENCE_CAP]


def _player_pose(adjudication: dict) -> str:
    actor = adjudication.get("actor")
    if isinstance(actor, dict):
        pose = " ".join(str(actor.get("pose") or "").split())
        if pose:
            return pose[:120]
    return " ".join(str(adjudication.get("actor_pose") or "").split())[:120]


def _action_text(player_text: str) -> str:
    from app.npc_gate import plain
    return plain(player_text)[:EVIDENCE_CAP]


def apply_adjudication(session, adventure_id: str, adjudication: dict, seq: int,
                       player_text: str = "", actor_name: str = "") -> list[dict]:
    """Único escritor dos deltas e de `sheet.visual_state` no commit.

    Devolve só `{card_id, name, target, delta, reason, evidence}`.
    O mesmo `seq` não soma outra vez. O card do jogador não entra como NPC.
    """
    adjudication = adjudication if isinstance(adjudication, dict) else {}
    seq_i = _seq_of(seq)
    cards = db.list_cards(session, adventure_id)
    player_ids = {
        card.get("id") for card in cards
        if card.get("player_username") and card.get("id")
    }
    by_id: dict[str, dict] = {}
    for card in cards:
        if (card.get("type") or "") != "character" or card.get("id") in player_ids:
            continue
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        if _living(sheet):
            by_id[card["id"]] = card
    updates = normalize_relation_updates(
        adjudication.get("relation_updates"),
        set(by_id),
        player_ids,
        player_text=player_text,
        hidden=str(adjudication.get("cue") or ""),
    )
    dirty: dict[str, dict] = {}

    def sheet_of(card: dict) -> dict:
        current = dirty.get(card["id"])
        if current is None:
            current = npc_assets.parse_sheet(card.get("sheet") or "")
            dirty[card["id"]] = current
        return current

    public: list[dict] = []
    for update in updates:
        card = by_id.get(update["card_id"])
        if card is None:
            continue
        sheet = sheet_of(card)
        target = update["target"]
        if target == PLAYER_TARGET:
            log = sheet.get("bond_log") if isinstance(sheet.get("bond_log"), list) else []
            if _already_logged(log, seq_i, target):
                continue
            before = read_bonds(sheet)
            applied = _applied_move(before, update["delta"], BOND_KEYS)
            if not applied:
                continue
            bonds = dict(before)
            for key, value in applied.items():
                bonds[key] = clamp(before[key] + value)
            sheet = write_bonds(sheet, bonds)
            sheet["alignment"] = alignment_from_bonds(read_bonds(sheet))
            entry = {
                "seq": seq_i,
                "target": target,
                "delta": applied,
                "evidence": (update.get("evidence") or "")[:EVIDENCE_CAP],
            }
            sheet["bond_log"] = [
                item for item in log if isinstance(item, dict)
            ][-BOND_LOG_CAP + 1:] + [entry]
            dirty[card["id"]] = sheet
        else:
            if target not in by_id:
                continue
            relation = progression.relation_with(sheet, target)
            if any(str(item).startswith(f"seq {seq_i} ") for item in relation["history"]):
                continue
            before = {key: relation[key] for key in NPC_RELATION_KEYS}
            applied = _applied_move(before, update["delta"], NPC_RELATION_KEYS)
            if not applied:
                continue
            evidence = update.get("evidence") or ""
            event = (
                f"seq {seq_i} | {json.dumps(applied, ensure_ascii=False)} | {evidence}"
            )[:EVIDENCE_CAP]
            sheet = progression.update_relation(
                sheet, target,
                trust=applied.get("trust", 0),
                fear=applied.get("fear", 0),
                affinity=applied.get("affinity", 0),
                event=event,
            )
            dirty[card["id"]] = sheet
        public.append(_public_change(
            card, target, applied,
            update.get("reason") or "",
            update.get("evidence") or "",
        ))

    visuals: dict[str, dict[str, str]] = {}
    for reaction in adjudication.get("reactions") or []:
        if not isinstance(reaction, dict):
            continue
        card_id = str(reaction.get("card_id") or "")
        if card_id not in by_id:
            continue
        visuals[card_id] = {
            "action": _reaction_action(reaction),
            "emotion": canonical_emotion(str(reaction.get("emotion") or "")) or "",
            "pose": " ".join(str(reaction.get("pose") or "").split())[:120],
        }
    beat = adjudication.get("initiative")
    if isinstance(beat, dict):
        card_id = str(beat.get("card_id") or "")
        if card_id in by_id:
            current = visuals.get(card_id, {"action": "", "emotion": "", "pose": ""})
            line = " ".join(str(beat.get("line") or "").split())[:EVIDENCE_CAP]
            if line:
                current["action"] = line
            emotion = canonical_emotion(str(beat.get("emotion") or ""))
            if emotion:
                current["emotion"] = emotion
            pose = " ".join(str(beat.get("pose") or "").split())[:120]
            if pose:
                current["pose"] = pose
            visuals[card_id] = current
    for card_id, visual in visuals.items():
        if not (visual["action"] or visual["emotion"] or visual["pose"]):
            continue
        sheet = sheet_of(by_id[card_id])
        sheet["visual_state"] = {
            "action": visual["action"],
            "emotion": visual["emotion"],
            "pose": visual["pose"],
            "seq": seq_i,
        }
        if visual["emotion"]:
            sheet["expression"] = _expression_for(
                visual["emotion"], str(sheet.get("expression") or ""),
            )

    action = _action_text(player_text) if player_text else ""
    actor = adjudication.get("actor") if isinstance(adjudication.get("actor"), dict) else {}
    if not action:
        action = " ".join(str(actor.get("action") or "").split())[:EVIDENCE_CAP]
    pose = _player_pose(adjudication)
    if action or pose:
        candidates = [card for card in cards if card.get("id") in player_ids]
        player = None
        if actor_name:
            wanted = " ".join(actor_name.split()).casefold()
            player = next((
                card for card in candidates
                if " ".join(str(card.get("title") or "").split()).casefold() == wanted
            ), None)
        if player is None and candidates:
            player = candidates[0]
        if player is not None:
            sheet = npc_assets.parse_sheet(player.get("sheet") or "")
            sheet["visual_state"] = {
                "action": action,
                "emotion": "",
                "pose": pose,
                "seq": seq_i,
            }
            db.update_card(session, adventure_id, player["id"], {
                "sheet": json.dumps(sheet, ensure_ascii=False),
            })

    for card_id, sheet in dirty.items():
        db.update_card(session, adventure_id, card_id, {
            "sheet": json.dumps(sheet, ensure_ascii=False),
        })
    return public




def _legacy_stance(bonds: dict[str, int], *, obedience: str = "") -> str:
    """Postura antiga por cortes fixos. Vira o bônus da pontuação."""
    trust = bonds["trust"]
    fear = bonds["fear"]
    desire = bonds["desire"]
    boldness = bonds["boldness"]
    relationship = bonds["relationship"]
    if obedience == "obedient_compelled":
        # Controle mental ou lealdade absoluta: medo muda a forma de obedecer,
        # não transforma o lacaio em rebelde sem uma ruptura explícita.
        return "help"
    if fear >= 70 and boldness < 55:
        return "flee"
    if fear >= 60 and trust <= 25:
        return "flee"
    if trust <= 25 and boldness >= 60 and relationship <= 35:
        return "attack"
    if bonds.get("distrust", 0) >= 60:
        return "resist"
    if desire >= 65 and trust >= 35 and fear < 50:
        return "flirt"
    if trust >= 55 and relationship >= 50 and fear < 45:
        return "help"
    return "resist"


def _full_bonds(bonds: dict) -> dict[str, int]:
    """Os seis pesos como int; o que faltar ou não for número vem do padrão."""
    full = dict(DEFAULTS)
    for key in BOND_KEYS:
        value = (bonds or {}).get(key)
        if isinstance(value, bool):
            continue
        try:
            full[key] = int(value)
        except (TypeError, ValueError):
            continue
    return full


def _bond_terms(bonds: dict[str, int]) -> dict[str, float]:
    """A intuição dos cortes antigos como termos contínuos, um por postura."""
    trust, fear, desire = bonds["trust"], bonds["fear"], bonds["desire"]
    boldness, relationship, distrust = bonds["boldness"], bonds["relationship"], bonds["distrust"]
    return {
        "help": (trust + relationship - 100) / 100,
        "resist": (distrust - 50) / 100,
        "negotiate": 0.2 + (trust - 40) / 200,
        "flirt": (desire - 50) / 100,
        "avoid": (fear - 40) / 100,
        "flee": (fear - boldness) / 100,
        "attack": (boldness - trust - 30) / 150 if relationship <= 50 else -0.5,
    }


def _player_feelings(feelings) -> list[tuple[str, float]]:
    """(tipo, intensidade 0-100) dos sentimentos com alvo no jogador."""
    out: list[tuple[str, float]] = []
    for item in feelings or ():
        if not isinstance(item, dict) or (item.get("toward") or None) != PLAYER_TARGET:
            continue
        value = item.get("intensity")
        if isinstance(value, bool):
            continue
        try:
            intensity = float(value)
        except (TypeError, ValueError):
            continue
        out.append((str(item.get("kind") or ""), max(0.0, min(100.0, intensity))))
    return out


def _trait(traits, key: str, default: float = 50.0) -> float:
    value = traits.get(key) if isinstance(traits, dict) else None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return max(0.0, min(100.0, float(value)))


def stance_scores(bonds: dict[str, int], *, feelings=(), env: dict | None = None,
                  traits: dict | None = None) -> dict[str, float]:
    """Pontuação de cada postura: bônus da antiga + vínculo + sentimentos + ambiente + traços.

    `feelings` já passou por `npc_feelings.current`; só conta o que mira o
    jogador. `env` são os flags de `environment.scene_env` mais
    `allies_present`, `at_home` e `at_work`. `traits`: os do perfil
    (`npc_sim.profile_of(card)["traits"]`); 50 ou ausente não mexe.
    Sem ruído: quem quiser ruído usa `stance_of(rng=...)`.
    """
    full = _full_bonds(bonds)
    legacy = _legacy_stance(full)
    terms = _bond_terms(full)
    scores: dict[str, float] = {}
    for stance in STANCES:
        bond = max(-BOND_LIMIT, min(BOND_LIMIT, BOND_WEIGHT * terms[stance]))
        scores[stance] = (LEGACY_BONUS if stance == legacy else 0.0) + bond
    for kind, intensity in _player_feelings(feelings):
        for stance, weight in FEELING_WEIGHTS.get(kind, {}).items():
            scores[stance] += weight * intensity / 100
    flags = env if isinstance(env, dict) else {}
    for flag, weights in ENV_WEIGHTS.items():
        if flags.get(flag):
            for stance, weight in weights.items():
                scores[stance] += weight
    if isinstance(traits, dict):
        for trait, weights in TRAIT_WEIGHTS.items():
            pull = (_trait(traits, trait) - 50) / 50
            for stance, weight in weights.items():
                scores[stance] += weight * pull
    # Arredonda para o empate seguir a ordem de STANCES, sem ruído de float.
    return {stance: round(score, 6) for stance, score in scores.items()}


def noise_amplitude(traits: dict | None = None, env: dict | None = None) -> float:
    """Amplitude do ruído: NOISE × (1 + impulsivo/100), × 1,5 à noite ou no ermo.

    Sem traços, impulsivo conta 0 (o ruído de antes)."""
    impulse = _trait(traits, "impulsivo") if isinstance(traits, dict) else 0.0
    amplitude = NOISE * (1 + impulse / 100)
    flags = env if isinstance(env, dict) else {}
    if flags.get("night") or flags.get("wild"):
        amplitude *= NOISE_RISKY
    return round(amplitude, 6)


def stance_of(bonds: dict[str, int], *, obedience: str = "", feelings=(),
              env: dict | None = None, rng=None, traits: dict | None = None) -> str:
    """Postura diante do jogador: a maior pontuação; no empate, a ordem de STANCES."""
    if obedience == "obedient_compelled":
        # Controle mental ou lealdade absoluta: medo muda a forma de obedecer,
        # não transforma o lacaio em rebelde sem uma ruptura explícita.
        return "help"
    scores = stance_scores(bonds, feelings=feelings, env=env, traits=traits)
    if rng is not None:
        amplitude = noise_amplitude(traits, env)
        for stance in STANCES:
            scores[stance] += rng.uniform(-amplitude, amplitude)
    return max(STANCES, key=lambda stance: scores[stance])


def stance_context(adventure: dict | None) -> tuple[dict, str]:
    """(`life.npcs`, semente) do estado salvo, para `stance_extras`. Só lê."""
    from app.sim import state as sim_state
    sim = sim_state.load(adventure or {})
    life = sim.get("life") if isinstance(sim.get("life"), dict) else {}
    records = life.get("npcs") if isinstance(life.get("npcs"), dict) else {}
    rng_state = sim.get("rng") if isinstance(sim.get("rng"), dict) else {}
    seed = rng_state.get("seed")
    return records, str(seed if seed is not None else (adventure or {}).get("id") or "")


def stance_extras(card: dict, env: dict | None, now: int | None, records: dict, seed: str) -> dict:
    """`env` (flags + at_home/at_work), `traits` e `rng` da postura deste NPC nesta cena.

    Casa, trabalho e ruído só para quem a simulação conhece (registro em
    `life.npcs`) e com relógio: a semente `{seed}:{now}:{id}` dá a mesma postura
    na barra da cena e no momento do narrador. Os outros ficam com a postura de sempre.
    """
    cid = str((card or {}).get("id") or "")
    flags = dict((env or {}).get("flags") or {}) if isinstance(env, dict) else {}
    record = records.get(cid) if cid and isinstance(records, dict) else None
    record = record if isinstance(record, dict) else None
    place_id = str((env or {}).get("place_id") or "") if isinstance(env, dict) else ""
    if record is not None and place_id:
        flags["at_home"] = bool(record.get("home")) and record.get("home") == place_id
        flags["at_work"] = bool(record.get("work")) and record.get("work") == place_id
    traits = None
    try:
        from app.sim import npc_sim
        traits = npc_sim.profile_of(card).get("traits")
    except Exception:  # noqa: BLE001 — ficha estranha: sem traços, a postura de sempre
        log.warning("npc_bonds: traços ilegíveis (card=%s)", cid, exc_info=True)
    rng = random.Random(f"{seed}:{now}:{cid}") if record is not None and now is not None else None
    return {"env": flags, "traits": traits if isinstance(traits, dict) else None, "rng": rng}


def attack_intent(bonds: dict[str, int], *, feelings=(), obedience: str = "") -> bool:
    """Combate começa sozinho? Sem ambiente e sem ruído: eles nunca puxam briga.

    `attack` tem que vencer a segunda postura por `ATTACK_MARGIN` e o NPC tem
    que já estar nos cortes antigos de ataque ou sentir raiva/ressentimento
    forte (≥ 60) contra o jogador.
    """
    if obedience == "obedient_compelled":
        return False
    scores = stance_scores(bonds, feelings=feelings)
    second = max(score for stance, score in scores.items() if stance != "attack")
    if round(scores["attack"] - second, 6) < ATTACK_MARGIN:
        return False
    if _legacy_stance(_full_bonds(bonds)) == "attack":
        return True
    return any(kind in ATTACK_FEELINGS and intensity >= ATTACK_FEELING_MIN
               for kind, intensity in _player_feelings(feelings))


def _sheet_of(card: dict) -> dict:
    raw = (card or {}).get("sheet") or ""
    if isinstance(raw, dict):
        return raw
    return npc_assets.parse_sheet(raw if isinstance(raw, str) else "")


def allies_present(card: dict, present: list[dict]) -> bool:
    """Alguém na cena por quem este NPC tem afinidade ≥ 60 (na ficha dele)."""
    sheet = _sheet_of(card)
    relations = sheet.get("relations")
    if not isinstance(relations, dict):
        return False
    own = str((card or {}).get("id") or "")
    for other in present or ():
        other_id = str((other or {}).get("id") or "") if isinstance(other, dict) else ""
        if not other_id or other_id == own or not isinstance(relations.get(other_id), dict):
            continue
        if progression.relation_with(sheet, other_id)["affinity"] >= ALLY_AFFINITY:
            return True
    return False


def emotion_from_bonds(bonds: dict[str, int]) -> str:
    """Emoção quando a prosa da cena não declara uma."""
    if bonds["fear"] >= 60:
        return "fear"
    if bonds["desire"] >= 70 and bonds["trust"] >= 40:
        return "tenderness"
    if bonds["relationship"] <= 25 and bonds["boldness"] >= 55:
        return "anger"
    if bonds["trust"] <= 25 and bonds["relationship"] <= 35:
        return "sadness"
    if bonds["relationship"] >= 70 and bonds["trust"] >= 60:
        return "joy"
    return "neutral"


def _names(card: dict) -> list[str]:
    title = " ".join(str(card.get("title") or "").split())
    raw = [title, *(card.get("triggers") or [])]
    if len(title.split()) > 1:
        raw.append(title.split()[0])
    names: list[str] = []
    for item in raw:
        name = " ".join(str(item).split()).strip()
        if len(name) >= 3 and name not in names:
            names.append(name)
    return names


def _mention_at(text: str, name: str) -> int:
    match = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE)
    if match is None:
        return -1
    return match.start()


def _last_mention(text: str, name: str) -> int:
    found = -1
    for match in re.finditer(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE):
        found = match.start()
    return found


def characters_in_text(cards: list[dict], text: str) -> list[dict]:
    """Cards type=character citados no texto, do mais recente para trás não:
    ordem de primeira menção, no máximo `_SCENE_LIMIT` no momento."""
    if not text:
        return []
    found: list[tuple[int, dict]] = []
    for card in cards:
        if (card.get("type") or "") != "character":
            continue
        positions = [_mention_at(text, name) for name in _names(card)]
        positions = [pos for pos in positions if pos >= 0]
        if positions:
            found.append((min(positions), card))
    found.sort(key=lambda item: item[0])
    return [card for _pos, card in found]


# Sentimento que já aparece no rosto quando a prosa não diz a emoção.
FEELING_VISIBLE = 35


def _stamp(items: list[dict]) -> int:
    """Marca mais recente dos itens: sem relógio, nada decai além dela."""
    stamps = [item.get("updated") for item in items if isinstance(item, dict)]
    stamps = [int(value) for value in stamps
              if isinstance(value, (int, float)) and not isinstance(value, bool)]
    return max(stamps, default=0)


def feelings_now(sheet: dict, now: int | None) -> list[dict]:
    """Sentimentos da ficha já com decaimento. `now` None: sem relógio."""
    items = npc_feelings.read(sheet)
    return npc_feelings.current(items, _stamp(items) if now is None else int(now))


def strongest(feelings) -> dict | None:
    """O mais forte de uma lista que já passou por `current`, sem decair de novo."""
    items = [item for item in feelings or () if isinstance(item, dict)]
    return npc_feelings.dominant(items, _stamp(items)) if items else None


def feeling_emotion(feelings) -> str:
    """Emoção base do sentimento mais forte, se ele chega a FEELING_VISIBLE."""
    top = strongest(feelings)
    if top is None or int(top.get("intensity") or 0) < FEELING_VISIBLE:
        return ""
    return npc_feelings.base_emotion(top["kind"])


def emotions_for_cards(cards: list[dict], text: str, *, now: int | None = None) -> dict[str, str]:
    """Humor persistente, atribuição na cena, sentimento forte e bonds, nessa ordem.

    `now`: minuto absoluto do jogo, para o decaimento; None usa a última marca.
    """
    attributed = voice_emotion.emotions_for_subjects(
        text,
        {
            str(card.get("id") or card.get("title")): _names(card)
            for card in cards
            if (card.get("type") or "character") == "character"
        },
    )
    resolved: dict[str, str] = {}
    for card in cards:
        key = str(card.get("id") or card.get("title"))
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        life = sheet.get("life") if isinstance(sheet.get("life"), dict) else {}
        mood = str(life.get("mood") or "").strip()
        bonds = read_bonds(sheet)
        emotion = canonical_emotion(mood) or emotion_from_text(mood)
        resolved[key] = (emotion or attributed.get(key)
                         or feeling_emotion(feelings_now(sheet, now))
                         or emotion_from_bonds(bonds))
    return resolved


def npc_emotion_for_line(cards: list[dict], text: str, *, now: int | None = None) -> str | None:
    """Emoção resolvida do NPC citado por último, inclusive neutral. `now` como em `emotions_for_cards`."""
    emotions = emotions_for_cards(cards, text, now=now)
    best_at = -1
    best: str | None = None
    npc_cards = [card for card in cards if not card.get("player_username")]
    for card in characters_in_text(npc_cards, text):
        key = str(card.get("id") or card.get("title"))
        for name in _names(card):
            at = _last_mention(text, name)
            if at >= best_at:
                best_at = at
                best = emotions.get(key) or "neutral"
    return best


def _living(sheet: dict) -> bool:
    return sheet.get("status") not in ("dead", "missing")




def _moment_line(card: dict, emotion: str, stages: list[dict] | None = None, *,
                 feelings=(), env: dict | None = None, names: dict[str, str] | None = None,
                 traits: dict | None = None, rng=None) -> str:
    """Uma linha por NPC. `feelings` já passou por `current`; `env` são os flags da cena."""
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    bonds = read_bonds(sheet)
    name = " ".join(str(card.get("title") or "NPC").split())[:40] or "NPC"
    status = str(sheet.get("status") or "").strip().lower()
    feels = ""
    if status == "dead":
        emotion, want, stance = "sadness", "stay dead and not act", "resist"
    elif status == "missing":
        if emotion == "neutral":
            emotion = "sadness"
        want, stance = "stay out of the scene", "flee"
    else:
        stance = stance_of(bonds, obedience=_obedience_of(card), feelings=feelings, env=env,
                           traits=traits, rng=rng)
        want = _WANTS[stance]
        top = strongest(feelings)
        if top is not None:
            feels = f"; feels {npc_feelings.describe(top, names or {PLAYER_TARGET: 'você'})}"
    numbers = " ".join(f"{key} {bonds[key]}" for key in BOND_KEYS)
    alignment = str(sheet.get("alignment") or "").strip()
    align = f"; alignment {alignment}" if alignment in ("aliado", "neutro", "desconfiado", "oposto") else ""
    from app.sim import society
    stage = society.stage_name(stages or society.relationship_stages(None), bonds["relationship"])
    return (f"{name}: emotion {emotion}{feels}; wants {want}; stance {stance}; "
            f"bond {stage}{align}; {numbers}")


def names_by_id(cards: list[dict]) -> dict[str, str]:
    """Alvos legíveis: "player" é "você"; os outros, o título do card."""
    names = {PLAYER_TARGET: "você"}
    for card in cards:
        title = " ".join(str(card.get("title") or "").split())
        if card.get("id") and title:
            names[str(card["id"])] = title
    return names


def format_moment(cards: list[dict], scene_text: str, stages: list[dict] | None = None, *,
                  now: int | None = None, env: dict | None = None,
                  scene: dict | None = None, records: dict | None = None, seed: str = "") -> str:
    """Bloco curto. Vazio se ninguém da ficha está na cena.

    `stages`: estágios de relação do mundo (padrão do motor se None).
    `now`: minuto absoluto do jogo (decaimento dos sentimentos); `env`: flags
    de `environment.scene_env`. Sem eles, sem decaimento e sem ambiente.
    `scene` (o `scene_env` inteiro), `records` (`life.npcs`) e `seed` ligam
    casa/trabalho, traços e ruído (`stance_extras`).
    """
    present = characters_in_text(cards, scene_text)[:_SCENE_LIMIT]
    if not present:
        return ""
    lines = [f"{MOMENT_MARKER} {_MOMENT_CUE}"]
    emotions = emotions_for_cards(present, scene_text, now=now)
    names = names_by_id(cards)
    flags = dict(env) if isinstance(env, dict) else {}
    for card in present:
        feelings = feelings_now(npc_assets.parse_sheet(card.get("sheet") or ""), now)
        extras = stance_extras(card, {**(scene or {}), "flags": flags}, now, records or {}, seed)
        lines.append(_moment_line(
            card, emotions.get(str(card.get("id") or card.get("title")), "neutral"), stages,
            feelings=feelings, env={**extras["env"], "allies_present": allies_present(card, present)},
            names=names, traits=extras["traits"], rng=extras["rng"],
        ))
    return "\n".join(lines)

def _obedience_of(card: dict) -> str:
    from app import world_facts
    return world_facts.obedience_of(card)


def moment_for(conn, adventure_id: str, scene_text: str) -> str:
    cards = db.list_cards(conn, adventure_id)
    from app.sim import society, state as sim_state
    adventure = db.get_adventure(conn, adventure_id) or {}
    sim = sim_state.load(adventure)
    present = [card["id"] for card in characters_in_text(cards, scene_text)[:_SCENE_LIMIT] if card.get("id")]
    now, env = scene_clock(conn, adventure, scene_text, present)
    records, seed = stance_context(adventure)
    return format_moment(cards, scene_text, society.relationship_stages(sim),
                         now=now, env=(env or {}).get("flags"), scene=env, records=records, seed=seed)


def scene_clock(conn, adventure: dict, scene_text: str,
                present) -> tuple[int | None, dict | None]:
    """(minuto absoluto do jogo, `environment.scene_env`), lidos numa cópia do estado.

    Nada é gravado. Sem aventura ou com erro, (None, None): a cena segue sem
    decaimento e sem ambiente.
    """
    if not (adventure or {}).get("id"):
        return None, None
    from app.sim import clock, environment, state as sim_state
    try:
        sim = copy.deepcopy(sim_state.load(adventure))
        clock.ensure(sim, scene_text)
        return clock.now(sim), environment.scene_env(conn, adventure, scene_text, present)
    except Exception:
        log.warning("npc_bonds: ambiente da cena indisponível", exc_info=True)
        return None, None


def insert_into_final(content: str, block: str) -> str:
    """O bloco entra na user final. Se houver </lore>, fica dentro dele."""
    if not block:
        return content
    close = "</lore>"
    if close in content:
        at = content.index(close)
        return content[:at] + block + "\n" + content[at:]
    return block + "\n" + content


def strip_leaked(text: str) -> str:
    """Tira um [NPC moment] que o narrador tenha copiado para a prosa."""
    idx = text.find(MOMENT_MARKER)
    if idx < 0:
        return text
    prefix = text[:idx].rstrip()
    rest = text[idx + len(MOMENT_MARKER):]
    blank = rest.find("\n\n")
    if blank >= 0:
        tail = rest[blank + 2:].lstrip()
        if prefix and tail:
            return f"{prefix}\n\n{tail}"
        return prefix or tail
    return prefix
