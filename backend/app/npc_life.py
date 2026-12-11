"""Mente do NPC: memória do turno, humor, rotina e o dia fora de cena.

`run_mind` roda depois do chronicle, num passe só, com quem aparece no trecho
recente; devolve também sentimentos (`npc_feelings`). `tick_day` inventa o que
aconteceu fora da cena e, com memória bastante, uma reflexão. Os dois são
best-effort: LLM ou JSON ruim não derruba o turno.
"""

from __future__ import annotations

import copy
import json
import logging
from typing import Any

from app import body_state, db, llm_client, npc_assets, npc_bonds, npc_feelings, settings_store
from app.sim import clock, npc_sim, state as sim_state

log = logging.getLogger("aidungeon.npc_life")

MEMORY_KINDS = ("event", "reflection")

_MIND_SYSTEM = """You update the inner life of characters after one story passage.
Output STRICT JSON (no markdown) with exactly this shape:
{"characters": [
  {"name": "canonical name",
   "memory": "what happened to them, 1-2 sentences, from the passage",
   "mood": "a word or short phrase",
   "activity": "what they are doing now",
   "expression": "short English expression for the face, compatible with the visible emotion, or empty if unchanged",
   "sentiments": "how they feel about who is in the scene, starting with the player, at most 240 characters",
   "feelings": [{"kind": "one of: <kinds>", "intensity": 1-100, "toward": "player, another character's canonical name, or empty", "cause": "short reason, at most 120 characters"}],
   "desire_update": [{"action": "new, advance or drop", "kind": "one of: <desires>", "target": "player, another character's canonical name, or empty", "amount": 0-30, "origin": "short reason, at most 120 characters"}]}
]}
Use the canonical name. Bond numbers in the user message are read-only context.
Do not output bonds, trust, fear, affinity or any relationship value.
Up to 3 feelings per character, only what the passage supports. Mixed feelings are expected (fear and desire toward the same person).
At most 1 desire_update per character, only when the passage clearly creates a wish (new),
moves it forward (advance) or ends it (drop); otherwise an empty list. amount is how strong
the new wish is or how much it advanced.
Infer mood and sentiments separately for each person from their own experience,
never from the scene's general tone or another character's emotion. Preserve
mixed signals: angry restraint is anger, relieved tears are joy, and a grieving
smile is sadness. Negated feelings are absent. Anxiety/nervousness means fear;
relief means joy; grief/remorse means sadness; affection means tenderness.
Do not change who the person is. Pain, injuries and conditions come from the
chronicle; read them and let them shape mood/expression, but do not invent or
heal a wound here. expression must be short and visual (English) and must not
contradict the visible emotion.
Output ONLY the JSON object.""".replace("<kinds>", ", ".join(npc_feelings.FEELINGS)).replace(
    "<desires>", ", ".join(npc_sim.DESIRE_KINDS))

# Sentimentos novos por personagem num passe; o trecho recente decide quem está na cena.
_MIND_FEELINGS = 3
_SCENE_CHARS = 1200
_PLAYER_NAMES = frozenset(("player", "the player", "jogador", "o jogador", "você", "voce", "you"))

_TICK_SYSTEM = """You invent one off-screen day for one character in an interactive story.
Output STRICT JSON (no markdown):
{"event": "one off-screen daily event, 1-2 sentences",
 "mood": "a word or short phrase",
 "activity": "what they are doing at the end of the day",
 "reflection": "at most 400 characters, only when they have enough memories; otherwise an empty string"}
Invent only off-screen daily events. Never change who the character is, their status, their appearance or their relationships.
Output ONLY the JSON object."""


def life_state(sheet: dict | None) -> dict:
    raw = sheet.get("life") if isinstance(sheet, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    try:
        day = int(raw.get("day") or 0)
    except (TypeError, ValueError):
        day = 0
    return {
        "mood": str(raw.get("mood") or ""),
        "activity": str(raw.get("activity") or ""),
        "day": day,
        "last_tick": str(raw.get("last_tick") or ""),
    }


def write_life(sheet: dict, state: dict) -> dict:
    updated = dict(sheet or {})
    current = life_state(updated)
    try:
        day = int(state.get("day", current["day"]))
    except (TypeError, ValueError):
        day = current["day"]
    updated["life"] = {
        "mood": str(state.get("mood", current["mood"]) or ""),
        "activity": str(state.get("activity", current["activity"]) or ""),
        "day": day,
        "last_tick": str(state.get("last_tick", current["last_tick"]) or ""),
    }
    return updated

def _can_act(card: dict) -> bool:
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    return str(sheet.get("status") or "").strip().lower() not in ("dead", "missing")


def add_memory(conn, adventure_id: str, card_id: str, kind: str, text: str,
               mood: str = "") -> dict:
    if kind not in MEMORY_KINDS:
        kind = "event"
    return db.insert_npc_memory(
        conn, adventure_id=adventure_id, card_id=card_id, kind=kind,
        text=text, mood=mood,
    )


def list_memories(conn, adventure_id: str, card_id: str, limit: int = 20) -> list[dict]:
    return db.list_npc_memories(conn, adventure_id, card_id, limit=limit)


def _pick_recent(rows: list[dict], per_card: int) -> list[dict]:
    reflections = [row for row in rows if row.get("kind") == "reflection"]
    events = [row for row in rows if row.get("kind") != "reflection"]
    return (reflections + events)[:per_card]


def recent_for_cards(conn, adventure_id: str, card_ids: list[str],
                     per_card: int = 3) -> list[dict]:
    found: list[dict] = []
    for card_id in card_ids:
        rows = db.list_npc_memories(conn, adventure_id, card_id, limit=20)
        found.extend(_pick_recent(rows, per_card))
    return found


def _memory_count(conn, adventure_id: str, card_id: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM npc_memories WHERE adventure_id=? AND card_id=?",
        (adventure_id, card_id),
    ).fetchone()
    return int(row["n"] if row else 0)


def _passage(conn, adventure_id: str) -> str:
    actions = db.list_actions(conn, adventure_id)
    text = "".join(action.get("text") or "" for action in actions if action.get("type") != "see")
    return text[-2000:]


def mind_prompt(cards: list[dict], memories: list[dict], *, reason: str,
                adventure: dict | None = None) -> list[dict]:
    by_card: dict[str, list[dict]] = {}
    for row in memories:
        by_card.setdefault(row.get("card_id") or "", []).append(row)
    blocks: list[str] = []
    from app import consequences
    for card in cards:
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        bonds = npc_bonds.read_bonds(sheet)
        own = by_card.get(card.get("id") or "", [])
        lines = [npc_assets.card_canon_text(card)]
        lines.append("Bonds: " + " ".join(f"{key} {bonds[key]}" for key in npc_bonds.BOND_KEYS))
        state = body_state.body_state_of(sheet)
        lines.append(
            f"Body: pain {state.get('pain')}/10; expression {sheet.get('expression') or '(none)'}"
        )
        condition_text = body_state.condition_context(state, limit=8)
        if condition_text:
            lines.append("Conditions:\n" + condition_text)
        if adventure:
            effects = consequences.effect_context(adventure, target=card.get("title") or "")
            if effects:
                lines.append(effects)
            private = consequences.private_facts_for(adventure, card.get("title") or "")
            if private:
                lines.append("Private knowledge: " + " | ".join(private[-4:]))
        if own:
            lines.append("Recent memories:")
            for row in own[:3]:
                lines.append(f"- ({row.get('kind') or 'event'}) {row.get('text') or ''}")
        blocks.append("\n".join(lines))
    user = f"Reason: {reason}\n\n" + "\n\n".join(blocks)
    from app.sim import world
    return [
        {"role": "system", "content": _MIND_SYSTEM + world.task_instructions(adventure, "npc_updates", block=True)},
        {"role": "user", "content": user},
    ]


def _plain_name(value) -> str:
    return " ".join(str(value or "").split()).casefold()


def _match_card(cards: list[dict], name: str) -> dict | None:
    wanted = _plain_name(name)
    if not wanted:
        return None
    for card in cards:
        title = _plain_name(card.get("title"))
        if title and title == wanted:
            return card
    return None


def _toward_resolver(cards: list[dict]):
    """Nome do alvo de um sentimento → "player", id do card ou None.

    Procura em todos os personagens, mortos inclusive: luto tem alvo."""
    players = {_plain_name(card.get("title")) for card in cards if card.get("player_username")}
    players.discard("")

    def resolve(name: str) -> str | None:
        wanted = _plain_name(name)
        if wanted in _PLAYER_NAMES or wanted in players:
            return "player"
        card = _match_card(cards, name)
        return card["id"] if card else None

    return resolve


def _game_now(adventure: dict) -> int:
    """Minuto absoluto do jogo, só lendo (o relógio nasce numa cópia)."""
    sim = copy.deepcopy(sim_state.load(adventure))
    clock.ensure(sim)
    return clock.now(sim)


def _remember_snapshot(conn, adventure_id: str, card: dict, sheet: dict) -> None:
    actions = db.list_actions(conn, adventure_id)
    latest = next((action for action in reversed(actions) if action.get("type") == "continue"), None)
    if not latest:
        return
    rules = db.get_action_rules(conn, latest["id"]) or {}
    before = rules.get("body_before") if isinstance(rules.get("body_before"), dict) else {}
    before.setdefault(card["id"], body_state.snapshot(sheet))
    db.merge_action_rules(conn, latest["id"], {"body_before": before})


def _apply_mind_item(conn, adventure_id: str, card: dict, item: dict, *,
                     day: int, now: int, resolve_toward) -> None:
    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    before = body_state.snapshot(sheet)
    memory = " ".join(str(item.get("memory") or "").split())
    mood = " ".join(str(item.get("mood") or "").split())[:80]
    activity = " ".join(str(item.get("activity") or "").split())[:160]
    if memory:
        add_memory(conn, adventure_id, card["id"], "event", memory[:500], mood)
    sheet = write_life(sheet, {
        "mood": mood,
        "activity": activity,
        "day": day,
        "last_tick": db.utcnow(),
    })
    sentiments = item.get("sentiments")
    if isinstance(sentiments, str) and sentiments.strip():
        sheet["sentiments"] = npc_assets._field_text("sentiments", sentiments)
    expression = " ".join(str(item.get("expression") or "").split())[:80]
    if expression:
        sheet["expression"] = expression
    raw_feelings = item.get("feelings") if isinstance(item.get("feelings"), list) else []
    # Tipo desconhecido sai; intensidade e causa são limitadas em normalize.
    feelings = [
        feeling for feeling in (
            npc_feelings.normalize(raw, now, resolve_toward) for raw in raw_feelings
        ) if feeling
    ][:_MIND_FEELINGS]
    if feelings:
        sheet = npc_feelings.write(
            sheet, npc_feelings.merge(npc_feelings.read(sheet), feelings, now))
    if sheet != npc_assets.parse_sheet(card.get("sheet") or ""):
        _remember_snapshot(conn, adventure_id, card, before)
    db.update_card(conn, adventure_id, card["id"], {
        "sheet": json.dumps(sheet, ensure_ascii=False),
    })
    try:
        from app import portrait_sync
        portrait_sync.sync_card(conn, adventure_id, card["id"])
    except Exception:
        log.warning("npc_life: retrato não sincronizado", exc_info=True)


_DESIRE_ACTIONS = ("new", "advance", "drop")
_DESIRE_AMOUNT = 30
_DESIRE_BASE = 50  # intensidade de um desejo novo: 50 + amount


def _desire_update(item: dict, resolve_toward) -> dict | None:
    """O 1º `desire_update` válido do personagem: ação, tipo do contrato e alvo resolvido."""
    raw = item.get("desire_update")
    rows = raw if isinstance(raw, list) else [raw]
    for row in rows:
        if not isinstance(row, dict):
            continue
        action = str(row.get("action") or "").strip().casefold()
        wish = npc_sim._desire({"kind": row.get("kind")})
        if action not in _DESIRE_ACTIONS or wish is None:
            continue
        name = " ".join(str(row.get("target") or "").split())[:80]
        target = resolve_toward(name) if name else None
        try:
            amount = max(0, min(_DESIRE_AMOUNT, int(float(row.get("amount") or 0))))
        except (TypeError, ValueError):
            amount = 0
        return {"action": action, "kind": wish["kind"], "target": target or "",
                "target_name": "" if target == "player" else name,
                "amount": amount, "origin": " ".join(str(row.get("origin") or "").split())[:120]}
    return None


def _same_wish(wish: dict, update: dict) -> bool:
    """Mesmo tipo e mesmo alvo (por id; sem id, por nome). Sem alvo, qualquer um do tipo."""
    if wish.get("kind") != update["kind"]:
        return False
    if update["target"]:
        return wish.get("target") == update["target"]
    if update["target_name"]:
        return _plain_name(wish.get("target_name")) == _plain_name(update["target_name"])
    return True


def _apply_desire(record: dict, update: dict, day: int) -> bool:
    """Novo, avanço ou abandono em `record["desires"]` (teto 3). True se mudou."""
    desires = [wish for wish in (npc_sim._desire(raw, day) for raw in record.get("desires") or ()) if wish]
    match = next((wish for wish in desires if _same_wish(wish, update)), None)
    if update["action"] == "drop":
        if match is None:
            return False
        desires.remove(match)
    elif update["action"] == "advance":
        if match is None or not update["amount"]:
            return False
        match["progress"] = round(min(100.0, match["progress"] + update["amount"]), 2)
    else:
        if match is not None:
            return False
        wish = npc_sim._desire({**update, "intensity": _DESIRE_BASE + update["amount"],
                                "progress": 0, "since_day": day}, day)
        if len(desires) >= npc_sim.MAX_DESIRES:
            weakest = min(desires, key=lambda item: item["intensity"])
            if weakest["intensity"] >= wish["intensity"]:
                return False
            desires.remove(weakest)
        desires.append(wish)
    record["desires"] = desires
    return True


def _save_desires(adventure_id: str, updates: list[tuple[str, dict]]) -> None:
    """Grava os desejos em `life.npcs` sob o lock do turno; o desfazer do último turno leva junto."""
    from app import game_engine
    from app.sim import engine
    with game_engine.appending(adventure_id) as conn:
        adventure = db.get_adventure(conn, adventure_id)
        sim = (adventure or {}).get("sim_state")
        life = sim.get("life") if isinstance(sim, dict) else None
        if not isinstance(life, dict):
            return  # mundo sem relógio: nada a simular
        try:
            day = max(1, int(life.get("day") or 1))
        except (TypeError, ValueError):
            day = 1
        npcs = life.get("npcs") if isinstance(life.get("npcs"), dict) else {}
        changed = False
        for card_id, update in updates:
            record = npcs.get(card_id) if isinstance(npcs.get(card_id), dict) else {}
            if _apply_desire(record, update, day):
                npcs[card_id] = record
                changed = True
        if changed:
            life["npcs"] = npcs
            db.set_sim_state(conn, adventure_id, sim)
            engine.touch_after(conn, adventure_id, sim, ("life",))


def run_mind(adventure_id: str, transport: Any = None, stop=None) -> dict:
    """Um passe de mente. Erro de LLM ou JSON é logado e engolido."""
    try:
        with db.session() as conn:
            adventure = db.get_adventure(conn, adventure_id)
            if not adventure:
                return {"updated": 0}
            cards = [
                card for card in db.list_cards(conn, adventure_id)
                if card.get("type") == "character" and _can_act(card)
            ]
            passage = _passage(conn, adventure_id)
            # Só quem está no trecho recente: quem não estava na cena não ganha
            # memória inventada, e o prompt fica menor.
            cards = npc_bonds.characters_in_text(cards, passage[-_SCENE_CHARS:])
            if not cards:
                return {"updated": 0}
            memories = recent_for_cards(conn, adventure_id, [card["id"] for card in cards])
            llm_cfg = settings_store.effective_llm_settings(conn)
            day = int(adventure.get("life_day") or 0)
        now = _game_now(adventure)
        present = {card["id"] for card in cards}
        messages = mind_prompt(cards, memories, reason="turn", adventure=adventure)
        if passage:
            messages[1]["content"] += f"\n\nPassage:\n{passage}"
        content = llm_client.chat_completion(
            llm_cfg, messages, role="chronicle", temperature=0.4,
            max_tokens=1000, transport=transport,
        )
        data = npc_assets._extract_json(content)
        items = data.get("characters") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError("resposta sem characters")
        updated = 0
        # Turno desfeito enquanto o LLM pensava: a mente é de um trecho que sumiu.
        if stop is not None and stop.is_set():
            return {"updated": 0}
        with db.session() as conn:
            characters = [
                card for card in db.list_cards(conn, adventure_id)
                if card.get("type") == "character"
            ]
            fresh = [card for card in characters if card["id"] in present and _can_act(card)]
            resolve_toward = _toward_resolver(characters)
            wishes: list[tuple[str, dict]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                card = _match_card(fresh, str(item.get("name") or ""))
                if card is None:
                    continue
                _apply_mind_item(conn, adventure_id, card, item, day=day, now=now,
                                 resolve_toward=resolve_toward)
                update = _desire_update(item, resolve_toward)
                if update and card["id"] not in {cid for cid, _ in wishes}:
                    wishes.append((card["id"], update))
                updated += 1
        if wishes:
            try:
                _save_desires(adventure_id, wishes)
            except Exception:  # noqa: BLE001 — desejo é extra; a mente já gravou
                log.warning("npc_life: desejos não gravados (adventure=%s)", adventure_id, exc_info=True)
        return {"updated": updated}
    except Exception:
        log.exception("npc_life: mente falhou (adventure=%s)", adventure_id)
        return {"updated": 0}


def _tick_one(adventure_id: str, card: dict, llm_cfg: dict, *, day: int,
              reflection_after: int, transport: Any) -> None:
    if not _can_act(card):
        return
    with db.session() as conn:
        count = _memory_count(conn, adventure_id, card["id"])
        memories = recent_for_cards(conn, adventure_id, [card["id"]])
        from app.sim import world
        task = world.task_instructions(db.get_adventure(conn, adventure_id), "npc_intents", block=True)
    ask_reflection = count >= reflection_after
    user = (
        npc_assets.card_canon_text(card)
        + f"\nDay: {day}\n"
        + ("This character has enough memories for a reflection.\n"
           if ask_reflection else
           "Do not write a reflection. reflection must be an empty string.\n")
    )
    if memories:
        user += "Recent memories:\n" + "\n".join(
            f"- {row.get('text') or ''}" for row in memories[:3]
        )
    content = llm_client.chat_completion(
        llm_cfg,
        [{"role": "system", "content": _TICK_SYSTEM + task},
         {"role": "user", "content": user}],
        role="chronicle", temperature=0.6, max_tokens=500, transport=transport,
    )
    data = npc_assets._extract_json(content)
    event = " ".join(str(data.get("event") or "").split())[:500]
    mood = " ".join(str(data.get("mood") or "").split())[:80]
    activity = " ".join(str(data.get("activity") or "").split())[:160]
    reflection = " ".join(str(data.get("reflection") or "").split())[:400]
    with db.session() as conn:
        current = db.get_card(conn, adventure_id, card["id"]) or card
        if not _can_act(current):
            return
        sheet = npc_assets.parse_sheet(current.get("sheet") or "")
        if event:
            add_memory(conn, adventure_id, card["id"], "event", event, mood)
        if ask_reflection and reflection:
            add_memory(conn, adventure_id, card["id"], "reflection", reflection, mood)
        sheet = write_life(sheet, {
            "mood": mood or life_state(sheet)["mood"],
            "activity": activity or life_state(sheet)["activity"],
            "day": day,
            "last_tick": db.utcnow(),
        })
        db.update_card(conn, adventure_id, card["id"], {
            "sheet": json.dumps(sheet, ensure_ascii=False),
        })


def tick_day(adventure_id: str, transport: Any = None) -> dict:
    """Avança o dia e inventa um evento fora de cena para cada personagem."""
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return {"day": 0, "updated": 0}
        actions = db.list_actions(conn, adventure_id)
        seq = max((int(action["seq"]) for action in actions), default=0)
        day = int(adventure.get("life_day") or 0) + 1
        db.update_adventure_life(conn, adventure_id, day=day, tick_seq=seq)
        cards = [
            card for card in db.list_cards(conn, adventure_id)
            if card.get("type") == "character" and _can_act(card)
        ]
        llm_cfg = settings_store.effective_llm_settings(conn)
    life_cfg = settings_store.load_file_settings().get("life") or {}
    reflection_after = int(life_cfg.get("reflection_after", 6))
    updated = 0
    for card in cards:
        try:
            _tick_one(
                adventure_id, card, llm_cfg, day=day,
                reflection_after=reflection_after, transport=transport,
            )
            updated += 1
        except Exception:
            log.exception("npc_life: tick falhou (card=%s)", card.get("id"))
    return {"day": day, "updated": updated}
