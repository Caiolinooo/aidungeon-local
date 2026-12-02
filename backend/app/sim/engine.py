"""Um turno do motor: classifica, resolve, grava. Único módulo que fala com o db."""

from __future__ import annotations

import json
import logging
import re

from app import db, npc_assets
from app.sim import (
    combat, ending, gear, intent, life, outcomes, packs, progress, rng as sim_rng, rules, society,
    state, story, traits, triggers,
)

log = logging.getLogger("aidungeon.sim.engine")


def _sim_settings(cfg: dict | None) -> dict:
    raw = None
    if isinstance(cfg, dict) and isinstance(cfg.get("sim"), dict):
        raw = cfg["sim"]
    if raw is None:
        try:
            from app import settings_store
            loaded = settings_store.load_file_settings().get("sim") or {}
            raw = loaded if isinstance(loaded, dict) else {}
        except Exception:
            log.warning("sim: configuração indisponível", exc_info=True)
            raw = {}
    return {
        "enabled": raw.get("enabled", True) is not False,
        "max_tokens": raw.get("max_tokens", 220),
        "timeout_seconds": raw.get("timeout_seconds", 20),
        "min_words": int(raw.get("min_words", 3) or 3),
        "npc_colocation_chance": float(raw.get("npc_colocation_chance", 0.25) or 0),
        # Uma chamada a mais por turno de luta: desligado por padrão.
        "npc_tactics_llm": raw.get("npc_tactics_llm") is True,
    }


def _plain(action: dict) -> str:
    text = (action.get("text") or "").strip()
    say = re.match(r'^>\s*You\s+say\s+"(.*)"\s*$', text, re.IGNORECASE | re.DOTALL)
    if say:
        return say.group(1).strip()
    do = re.match(r"^>\s*You\s+(.*)$", text, re.IGNORECASE | re.DOTALL)
    if do:
        return do.group(1).strip()
    return text


def _actor_view(actor: dict, sim: dict | None = None, pack: dict | None = None) -> dict:
    inventory = actor.get("inventory") if isinstance(actor.get("inventory"), list) else []
    return {
        "poderes": [power["name"] for power in traits.powers(sim, actor, pack)],
        "equipado": [row.get("name") for row in gear.equipped(actor)],
        "name": actor.get("name"),
        "hp": actor.get("hp"),
        "hp_max": actor.get("hp_max"),
        "ac": actor.get("ac"),
        "abilities": actor.get("abilities") or {},
        "skills": actor.get("skills") or {},
        "inventory": [row.get("name") for row in inventory if isinstance(row, dict)],
        "down": bool(actor.get("down")),
    }


def run_turn(adventure_id: str, adventure: dict, player_action: dict,
             actions: list[dict], user: str, llm_cfg: dict, cfg: dict,
             transport, cancel=None) -> dict | None:
    """Duas fases. As chamadas ao modelo (intenção, táticas) usam o estado lido
    antes; a resolução relê o estado sob o lock e grava na mesma transação, para
    não apagar o que outra rota (equipar, viajar, traço) gravou nesse meio-tempo.
    """
    settings = _sim_settings(cfg)
    if not settings["enabled"]:
        return None
    if player_action is None or player_action.get("type") not in ("do", "say"):
        return None
    peek = state.load(adventure)
    closed = ending.refusal(peek)
    if closed:
        return {"refusal": closed}
    # Encerrada e ainda não narrada: um último turno, sem mecânica, para fechar a história.
    closing = ending.ended(peek) is not None
    life_on = isinstance(peek.get("life"), dict) and peek["life"].get("enabled")
    pack_id = peek.get("pack") or ""
    # Sem pack e sem Modo Vida, o turno só passa pelo motor se o mundo tem
    # gatilhos, eventos, arcos ou facções — e aí não há chamada ao modelo.
    mechanics = bool(pack_id or life_on) and not closing
    if not mechanics and not closing and not story.has_world(peek):
        return None
    pack = packs.load_pack(pack_id) if pack_id else None
    with db.session() as conn:
        character = db.player_character(conn, adventure_id, user) if user else None
    sheet = npc_assets.parse_sheet((character or {}).get("sheet") or "")
    name = ((character or {}).get("title") or "").strip() or user or "Jogador"
    stats_raw = sheet.get("stats") if isinstance(sheet.get("stats"), dict) else None
    key = state.actor_key(user)
    text = _plain(player_action)
    recent = "\n".join((row.get("text") or "") for row in (actions or [])[-2:])

    # Fase 1: modelo, sem lock, sobre uma cópia.
    if not mechanics:
        classified = intent.normalize({})
    elif player_action.get("type") == "say":
        classified = intent.normalize({"kind": "none", "activity": "social", "minutes": 5})
    elif len(text.split()) >= settings["min_words"]:
        scratch = state.snapshot(peek)
        view_actor = rules.ensure_actor(scratch, pack, user, name, stats_raw)
        foes = [
            foe.get("name") for foe in (peek.get("foes") or {}).values()
            if isinstance(foe, dict) and not foe.get("dead") and foe.get("name")
        ]
        classified = intent.classify(
            text, _actor_view(view_actor, scratch, pack), foes, pack, llm_cfg, transport, settings,
            cancel=cancel,
        )
        if classified is None:
            classified = intent.normalize({})
    else:
        classified = intent.normalize({})
    plans = None
    if pack and mechanics:
        own = peek.get("npc_tactics_llm")
        tactics = own if isinstance(own, bool) else settings["npc_tactics_llm"]
        if tactics and combat.active_foes(peek):
            plans = combat.llm_plans(
                peek, recent + "\n" + text, llm_cfg, transport, settings, cancel=cancel,
            )

    # Fase 2: estado fresco, resolução e gravação sob o lock.
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        fresh = db.get_adventure(conn, adventure_id) or adventure
        loaded = state.load(fresh)
        closed = ending.refusal(loaded)
        if closed:
            return {"refusal": closed}
        cards = db.list_cards(conn, adventure_id)
        payload, before, cards_before, time_info = _resolve_turn(
            conn, adventure_id, loaded, pack, pack_id, classified, plans, user, key, name,
            stats_raw, sheet, cards, recent, mechanics, life_on, settings,
        )
        if payload.get("refusal"):
            return {"refusal": payload["refusal"]}
        for card_id, status in payload.pop("_card_status", {}).items():
            card = db.get_card(conn, adventure_id, card_id)
            if not card:
                continue
            sheet_now = npc_assets.parse_sheet(card.get("sheet") or "")
            previous = sheet_now.get("status")
            cards_before[str(card_id)] = previous if isinstance(previous, str) else None
            sheet_now["status"] = status
            db.update_card(conn, adventure_id, card_id, {
                "sheet": json.dumps(sheet_now, ensure_ascii=False),
            })
        if time_info and time_info.get("crossed_midnight"):
            from app import jobs
            jobs.enqueue_day_tick(conn, adventure_id, reason="clock")
        db.set_sim_state(conn, adventure_id, loaded)
        db.set_action_rules(conn, int(player_action["id"]), {
            "before": before,
            "cards": cards_before,
            "resolution": payload,
        })
    return {"resolution": payload}


def _resolve_turn(conn, adventure_id: str, loaded: dict, pack, pack_id: str, classified: dict,
                  plans, user: str, key: str, name: str, stats_raw, sheet: dict, cards: list,
                  recent: str, mechanics: bool, life_on: bool, settings: dict):
    """Tudo que muda o estado num turno. Sem chamada ao modelo."""
    sim_rng.ensure(loaded)
    before = state.snapshot(loaded)
    loaded["turn"] = int(loaded.get("turn") or 0) + 1
    actor = rules.ensure_actor(loaded, pack, user, name, stats_raw) if mechanics else {}
    if actor:
        progress.seed_from_sheet(loaded, actor, pack, sheet)
    penalty = life.penalty(actor, pack) if life_on and mechanics else 0
    rng = sim_rng.gameplay_rng(loaded)
    pre_notes: list[str] = []
    if pack and mechanics:
        for foe_name in combat.stance_aggressors(loaded, pack, cards, recent):
            pre_notes.append(f"{foe_name} parte para a briga.")
        if plans:
            loaded["npc_plans"] = plans
    was_down = bool(actor.get("down")) if actor else False
    resolution = (
        rules.resolve(loaded, pack, classified, key, cards, penalty, rng)
        if mechanics else rules.Resolution()
    )
    loaded.pop("npc_plans", None)
    if resolution.refusal:
        return {"refusal": resolution.refusal}, before, {}, None
    pre_notes.extend(resolution.notes)
    if actor:
        gear.tick(loaded, actor)
        pre_notes.extend(ending.on_down(loaded, actor, was_down))
    extra: list[str] = []
    outcome = None
    if resolution.outcome:
        outcome = outcomes.record(loaded, resolution.outcome, resolution.outcome_kind)
        extra.append(outcomes.narrator_line(loaded, resolution.outcome))
    else:
        loaded["last_outcome"] = None
    if outcome and outcome["kind"] == "skill" and actor:
        learned, char_xp = society.train(
            loaded, actor, classified.get("skill") or "", outcome["tier"], rng,
        )
        pre_notes.extend(learned)
        if char_xp:
            pre_notes.extend(progress.gain(loaded, actor, pack, char_xp, resolution))
    pre_notes.extend(society.on_kills(loaded, before))
    time_info = None
    if life_on and mechanics:
        for hit in triggers.refresh(conn, adventure_id, loaded, user=user or "", cards=cards):
            pre_notes.extend(hit.get("notes") or [])
        time_info = life.advance(
            loaded, int(classified.get("minutes") or 30), classified.get("activity") or "other",
            key, cards, rng, settings["npc_colocation_chance"],
        )
    world_lines, notes = triggers.advance_world(conn, adventure_id, loaded, user=user or "", cards=cards)
    extra.extend(world_lines)
    notes.extend(progress.on_quests(loaded, before, pack))
    notes = pre_notes + notes
    # O fim (de agora ou de antes) chegou ao narrador neste turno: daqui em diante, recusa.
    if ending.ended(loaded):
        loaded["ended"]["narrated"] = True
    block = rules.build_block(resolution.steps, resolution.changes, time_info, None, extra)
    payload = {
        "pack": pack_id,
        "intent": classified,
        "outcome": outcome,
        "notes": notes,
        "steps": resolution.steps,
        "changes": resolution.changes,
        "time": time_info,
        "block": block,
        "_card_status": dict(resolution.card_status),
    }
    return payload, before, {}, time_info


def revert(conn, adventure_id: str, action_id: int) -> bool:
    payload = db.get_action_rules(conn, action_id)
    if not isinstance(payload, dict) or "before" not in payload:
        return False
    before = payload.get("before")
    if isinstance(before, dict):
        db.set_sim_state(conn, adventure_id, before)
    for card_id, previous in (payload.get("cards") or {}).items():
        card = db.get_card(conn, adventure_id, str(card_id))
        if not card:
            continue
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        if previous is None:
            sheet.pop("status", None)
        else:
            sheet["status"] = previous
        db.update_card(conn, adventure_id, str(card_id), {
            "sheet": json.dumps(sheet, ensure_ascii=False),
        })
    db.clear_action_rules(conn, action_id)
    return True


def reuse_block(actions: list[dict], retry_of: dict) -> str | None:
    limit = int(retry_of.get("seq") or 0)
    prior = [
        action for action in actions
        if action.get("type") in db.PLAYER_TYPES and int(action.get("seq") or 0) < limit
    ]
    if not prior:
        return None
    last = max(prior, key=lambda action: int(action.get("seq") or 0))
    if last.get("id") is None:
        return None
    # O bloco não sai na API (db._action_resolution): lê direto do banco.
    with db.session() as conn:
        stored = db.get_action_rules(conn, int(last["id"])) or {}
    rules_payload = stored.get("resolution") if isinstance(stored.get("resolution"), dict) else None
    if not rules_payload:
        return None
    block = rules_payload.get("block")
    return block if isinstance(block, str) and block else None
