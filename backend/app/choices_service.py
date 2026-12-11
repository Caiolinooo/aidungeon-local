"""Choices pré-geradas (contrato C7).

- `start(adventure_id)` logo depois do `done`: gera em background (role
  `choices`, slot 1) as opções da última ação narrativa e publica
  `choices_ready {for_seq, choices}` ou `choices_failed {for_seq, code,
  message}`.
- `get(adventure_id)` (POST /choices) devolve o cache da última ação, ou
  espera no máximo `wait_s` pela geração em curso (inicia uma se não houver);
  nunca 409.
- `cancel(adventure_id)`: ação nova do jogador cancela a geração pendente.

O cache é um por aventura, preso à ação narrativa (id e seq): `retry` troca o
id e `undo` troca a última ação, então nenhum dos dois reaproveita opções
velhas. `see` não conta como ação do turno.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Any

from app import db, events, llm_client, settings_store, world_facts

log = logging.getLogger("aidungeon.choices")

CHOICE_TYPES = ("do", "say", "story")
MAX_TEXT = 120

SYSTEM = """You suggest the next actions a player could take in an interactive fiction game.
Given the recent scene, output STRICT JSON: an array of exactly {count} options, each {{"type": "do"|"say"|"story", "text": "..."}}.
- "do": a physical action ("draw your sword")
- "say": something to speak ("ask the innkeeper about the missing caravan")
- "story": a narrative beat the player injects ("a storm rolls in")
Write every option in the same language as the scene excerpt. Keep each text concise (under 120 chars) and varied.
The three options must differ in risk: one safe, one bold, one that carries a real cost or consequence. Never offer an action the Facts block says is impossible.
Do not suggest a place, an item, or NPC compliance that the Facts block says is missing.
A do or say is an attempt. Prefer what a person in this place would actually accept.
Use the character block to make each option specific to who is present.
Output ONLY the JSON array."""


def _response_format(count: int) -> dict:
    return {"type": "json_schema", "json_schema": {
        "name": "next_action_choices", "strict": True,
        "schema": {
            "type": "array", "minItems": count, "maxItems": count,
            "items": {
                "type": "object", "additionalProperties": False,
                "required": ["type", "text"],
                "properties": {
                    "type": {"type": "string", "enum": list(CHOICE_TYPES)},
                    "text": {"type": "string", "maxLength": MAX_TEXT},
                },
            },
        },
    }}


def _language_matches(actions: list[dict], choices: list[dict]) -> bool:
    from app import output_sanitizer
    scene = "".join(a.get("text") or "" for a in actions if a.get("type") != "see")
    if not output_sanitizer.looks_portuguese(scene):
        return True
    text = " ".join(choice["text"] for choice in choices)
    return "language" not in output_sanitizer.quality_flags(text, expected_language="pt")


class ChoicesPending(Exception):
    """A geração não terminou dentro do `wait_s`."""


class ChoicesFailed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def choices_cfg() -> dict:
    cfg = settings_store.load_file_settings().get("choices", {})
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "count": int(cfg.get("count", 3)),
        "max_tokens": int(cfg.get("max_tokens", 220)),
        "temperature": float(cfg.get("temperature", 0.8)),
        "wait_s": float(cfg.get("wait_s", 8.0)),
    }


def parse_choices(content: str, count: int) -> list[dict]:
    """Extração robusta do array JSON + normalização (type válido, ≤120 chars)."""
    cleaned = re.sub(r"```(?:json)?", "", content).strip()
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("resposta sem array JSON")
    raw = json.loads(cleaned[start:end + 1])
    if not isinstance(raw, list):
        raise ValueError("resposta não é uma lista")
    choices: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()[:MAX_TEXT]
        if not text:
            continue
        type_ = str(item.get("type") or "").strip().lower()
        if type_ not in CHOICE_TYPES:
            type_ = "do"
        choices.append({"type": type_, "text": text})
        if len(choices) >= count:
            break
    return choices


def _cast_block(cards: list[dict], actions: list[dict]) -> str:
    """Quem está na cena, com voz e humor. No máximo 4 linhas e 250 tokens."""
    from app import npc_assets, npc_bonds
    from app.context_builder import estimate_tokens

    recent = "".join(a.get("text") or "" for a in actions if a.get("type") != "see")[-2000:]
    lines: list[str] = []
    for card in npc_bonds.characters_in_text(cards, recent)[:4]:
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        parts: list[str] = []
        for key in ("personality", "humor", "speech", "sentiments"):
            value = " ".join(str(sheet.get(key) or "").split())[:120]
            if value:
                parts.append(value)
        life = sheet.get("life")
        if isinstance(life, dict):
            mood = " ".join(str(life.get("mood") or "").split())[:120]
            if mood:
                parts.append(mood)
        name = " ".join(str(card.get("title") or "").split())
        if not name:
            continue
        lines.append(f"{name} — {'; '.join(parts)}" if parts else name)
    while lines and estimate_tokens("\n".join(lines)) > 250:
        lines.pop()
    return "\n".join(lines)


def messages_for(actions: list[dict], count: int, facts: str = "", cast: str = "") -> list[dict]:
    scene = "".join(a["text"] for a in actions if a["type"] != "see")[-2000:]
    chunks: list[str] = []
    if facts:
        chunks.append(facts)
    if cast:
        chunks.append("Characters present:\n" + cast)
    chunks.append(f"Recent scene:\n{scene.strip() or '(beginning of the adventure)'}")
    return [
        {"role": "system", "content": SYSTEM.replace("{count}", str(count))},
        {"role": "user", "content": "\n\n".join(chunks)},
    ]


def _turn_key(actions: list[dict]) -> tuple[int, int]:
    """(id, seq) da última ação que não é `see`; (0, -1) sem ações."""
    for action in reversed(actions):
        if action["type"] != "see":
            return int(action["id"]), int(action["seq"])
    return 0, -1


@dataclass
class _Entry:
    key: tuple[int, int]
    cancel: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    choices: list[dict] | None = None
    error: tuple[str, str] | None = None

    @property
    def for_seq(self) -> int:
        return self.key[1]

    def reusable(self) -> bool:
        if self.cancel.is_set():
            return False
        return not self.done.is_set() or self.error is None


_lock = threading.Lock()
_entries: dict[str, _Entry] = {}


def start(adventure_id: str, *, transport: Any = None) -> _Entry | None:
    """Geração das choices da última ação (reaproveita a em curso ou pronta).
    None quando choices está desligado ou a aventura não existe."""
    cfg = choices_cfg()
    if not cfg["enabled"]:
        return None
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if adventure is None:
            return None
        actions = db.list_actions(conn, adventure_id)
        cards = db.list_cards(conn, adventure_id)
        memories = db.list_memories(conn, adventure_id)
        llm_cfg = settings_store.effective_llm_settings(conn)
        facts = world_facts.assess(adventure, actions, cards, memories).facts_line
        cast = _cast_block(cards, actions)
    key = _turn_key(actions)
    with _lock:
        entry = _entries.get(adventure_id)
        if entry is not None and entry.key == key and entry.reusable():
            return entry
        if entry is not None:
            entry.cancel.set()
        entry = _entries[adventure_id] = _Entry(key)
    threading.Thread(
        target=_run,
        args=(adventure_id, entry, actions, llm_cfg, cfg, transport, facts, cast),
        name="choices-pregen", daemon=True).start()
    return entry


def _run(adventure_id: str, entry: _Entry, actions: list[dict], llm_cfg: dict,
         cfg: dict, transport: Any, facts: str = "", cast: str = "") -> None:
    try:
        messages = messages_for(actions, cfg["count"], facts, cast)
        content = llm_client.chat_completion(
            llm_cfg, messages, role="choices",
            temperature=cfg["temperature"], max_tokens=cfg["max_tokens"],
            transport=transport, cancel=entry.cancel,
            response_format=_response_format(cfg["count"]))
        entry.choices = parse_choices(content, cfg["count"])
        if not _language_matches(actions, entry.choices):
            messages.extend([
                {"role": "assistant", "content": content},
                {"role": "user", "content": "Rewrite the same choices entirely in the language of the scene."},
            ])
            content = llm_client.chat_completion(
                llm_cfg, messages, role="choices",
                temperature=cfg["temperature"], max_tokens=cfg["max_tokens"],
                transport=transport, cancel=entry.cancel,
                response_format=_response_format(cfg["count"]))
            entry.choices = parse_choices(content, cfg["count"])
            if not _language_matches(actions, entry.choices):
                raise ValueError("choices não estão no idioma da cena")
    except llm_client.LlmError as exc:
        entry.error = (exc.code, exc.message)
    except (ValueError, TypeError) as exc:
        log.warning("choices: resposta do LLM não parseável: %s", exc)
        entry.error = ("generation_failed", "A IA devolveu opções ilegíveis. Tente novamente.")
    except Exception:
        log.exception("choices: falha inesperada (adventure=%s)", adventure_id)
        entry.error = ("generation_failed", "A geração das opções falhou.")
    finally:
        entry.done.set()
    if entry.cancel.is_set():
        return
    if entry.error is None:
        events.publish(adventure_id, "choices_ready",
                       {"for_seq": entry.for_seq, "choices": entry.choices})
    else:
        code, message = entry.error
        events.publish(adventure_id, "choices_failed",
                       {"for_seq": entry.for_seq, "code": code, "message": message})


def get(adventure_id: str, *, transport: Any = None, wait_s: float | None = None) -> list[dict]:
    """Choices da última ação; [] com choices desligado. Levanta
    `ChoicesPending` depois de `wait_s` e `ChoicesFailed` com o erro da geração."""
    entry = start(adventure_id, transport=transport)
    if entry is None:
        return []
    wait = choices_cfg()["wait_s"] if wait_s is None else wait_s
    if not entry.done.wait(wait):
        raise ChoicesPending("As opções ainda estão sendo geradas.")
    if entry.error is not None:
        raise ChoicesFailed(*entry.error)
    return list(entry.choices or [])


def cancel(adventure_id: str) -> None:
    with _lock:
        entry = _entries.get(adventure_id)
    if entry is not None and not entry.done.is_set():
        entry.cancel.set()


def forget(adventure_id: str) -> None:
    with _lock:
        entry = _entries.pop(adventure_id, None)
    if entry is not None:
        entry.cancel.set()


def reset() -> None:
    """Testes: cancela e descarta o cache."""
    with _lock:
        entries = list(_entries.values())
        _entries.clear()
    for entry in entries:
        entry.cancel.set()
