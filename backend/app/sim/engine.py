"""Um turno do motor: classifica, resolve, grava. Único módulo que fala com o db."""

from __future__ import annotations

import json
import logging
import re

from app import db, npc_assets
from app.sim import (
    combat, creatures, effects, ending, gear, intent, learning, life, outcomes, packs, progress, rng as sim_rng, rules, society,
    state, story, traits, triggers, world,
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
    pack_id = peek.get("pack") or ""
    # Sem pack, o turno só passa pelo motor se o mundo tem gatilhos, eventos,
    # arcos, facções ou fila do narrador — e aí não há chamada ao modelo. O corpo
    # e a vida dos NPCs andam no gancho do relógio (game_engine).
    mechanics = bool(pack_id) and not closing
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
            cancel=cancel, creature_types=creatures.type_names(peek),
            attribute_names={k: v["name"] for k, v in world.attribute_names(peek).items()},
        )
        if classified is None:
            classified = intent.normalize({})
    else:
        classified = intent.normalize({})
    # Façanha do turno anterior: o modelo cria o poder aqui, fora do lock.
    learned = None
    me = (peek.get("actors") or {}).get(key)
    pending = me.get("power_pending") if isinstance(me, dict) else None
    if pack and mechanics and isinstance(pending, dict):
        scratch = state.snapshot(peek)
        view_actor = rules.ensure_actor(scratch, pack, user, name, stats_raw)
        learned = learning.generate(
            pending, _actor_view(view_actor, scratch, pack), llm_cfg, transport, settings, cancel=cancel,
        )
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
        world_live = mechanics and life.world_on(loaded)
        payload, before, cards_before, time_info = _resolve_turn(
            conn, adventure_id, loaded, pack, pack_id, classified, plans, user, key, name,
            stats_raw, sheet, cards, recent, mechanics, world_live, settings,
            adventure=fresh, scene_text=recent + "\n" + text,
        )
        if payload.get("refusal"):
            return {"refusal": payload["refusal"]}
        actor = (loaded.get("actors") or {}).get(key) if pack and mechanics else None
        if isinstance(actor, dict):
            if isinstance(actor.get("power_pending"), dict):
                note = learning.apply(loaded, actor, key, learned, pack)
                if note:
                    payload["notes"].append(note)
            if player_action.get("type") == "do":
                learning.mark(loaded, actor, key, payload.get("outcome"), text, classified.get("skill") or "")
        verdicts = payload.pop("_verdicts", [])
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
        payload["turn"] = int(loaded.get("turn") or 0)
        try:  # os efeitos só descrevem o turno: um estado estranho não pode derrubá-lo
            payload["outcome"] = effects.decorate_outcome(payload.get("outcome"))
            payload["effects"] = effects.merge(effects.compute(before, loaded, key, loaded),
                                               effects.from_verdicts(verdicts))
        except Exception:
            log.warning("efeitos do turno falharam", exc_info=True)
            payload["effects"] = []
        db.set_sim_state(conn, adventure_id, loaded)
        db.set_action_rules(conn, int(player_action["id"]), {
            "before": _lean(before),
            "after": _lean(state.snapshot(loaded)),
            "cards": cards_before,
            "actor_key": key,
            "resolution": payload,
        })
    return {"resolution": payload}


_BODY = ("needs", "deprivation", "nature", "dead")


def _full_actor(loaded: dict, pack, user: str, name: str, stats_raw) -> dict:
    """`rules.ensure_actor`, trocando o actor mínimo (só corpo, sem regras) por um completo."""
    key = state.actor_key(user)
    old = (loaded.get("actors") or {}).get(key)
    if pack and isinstance(old, dict) and "abilities" not in old:
        del loaded["actors"][key]
        actor = rules.ensure_actor(loaded, pack, user, name, stats_raw)
        actor.update({field: old[field] for field in _BODY if field in old})
        return actor
    return rules.ensure_actor(loaded, pack, user, name, stats_raw)


def _resolve_turn(conn, adventure_id: str, loaded: dict, pack, pack_id: str, classified: dict,
                  plans, user: str, key: str, name: str, stats_raw, sheet: dict, cards: list,
                  recent: str, mechanics: bool, life_on: bool, settings: dict, *,
                  adventure: dict | None = None, scene_text: str = ""):
    """Tudo que muda o estado num turno. Sem chamada ao modelo.

    `life_on`: a vida do mundo está ligada (`life.world_on`); o corpo do jogador e os
    NPCs andam com o tempo do turno, e a morte passa pela natureza do personagem.
    """
    sim_rng.ensure(loaded)
    before = state.snapshot(loaded)
    loaded["turn"] = int(loaded.get("turn") or 0) + 1
    actor = _full_actor(loaded, pack, user, name, stats_raw) if mechanics else {}
    if actor:
        progress.seed_from_sheet(loaded, actor, pack, sheet)
    world_live = bool(life_on and mechanics and actor)
    scene = None
    if actor:
        # A natureza (imortal, pena de fênix) vale para a queda mesmo sem o relógio do mundo.
        if world_live:
            life.migrate(loaded)
        scene = life.scene_of(conn, adventure or {"id": adventure_id, "sim_state": loaded}, loaded, cards,
                              user=user, text=scene_text or recent, actor=actor)
        actor["nature"] = scene["nature"]
    nat = scene["nature"] if scene else None
    verdicts: list[dict] = []
    penalty = life.penalty(actor, pack) if world_live else 0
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
        if actor.get("down") and not was_down:
            # Caiu a 0 PV: a natureza decide antes do mundo; o item gasto sai da ficha também.
            verdict = life.settle_player_death(conn, adventure_id, loaded, actor,
                                               scene["card"] if scene else None, nat, "queda")
            verdicts.append(verdict)
            pre_notes.extend(verdict["notes"])
            nat = actor.get("nature") or nat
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
    if world_live:
        for hit in triggers.refresh(conn, adventure_id, loaded, user=user or "", cards=cards):
            pre_notes.extend(hit.get("notes") or [])
        activity = life.feasible(loaded, classified.get("activity") or "other", actor, scene)
        jumped = life.advance(
            loaded, int(classified.get("minutes") or 30), activity, key, cards, rng,
            settings["npc_colocation_chance"], locations=scene["locations"], pinned=scene["pinned"],
            player_nature=nat,
        )
        life.pin_to_scene(loaded, scene["pinned"], scene["place"], jumped["now"])
        cards[:] = life.write_out(conn, adventure_id, jumped, cards=cards, state=loaded)
        if jumped["lethal"] and not actor.get("dead"):
            verdict = life.settle_player_death(conn, adventure_id, loaded, actor, scene["card"], nat,
                                               jumped["lethal"])
            verdicts.append(verdict)
            pre_notes.extend(verdict["notes"])
        if jumped["warnings"]:
            extra.append("[Corpo do jogador] " + " ".join(jumped["warnings"]))
        time_info = {field: jumped[field] for field in (
            "minutes", "from", "to", "day", "crossed_midnight", "reactions", "warnings")}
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
        "_verdicts": verdicts,
    }
    return payload, before, {}, time_info


# A configuração do mundo não muda no turno e pesa até 120 KB: fica fora das
# fotos do turno (rules_json) e volta do estado atual no desfazer.
_STATIC_KEYS = ("world",)
# Restaurados inteiros: a fila do narrador e o relógio do turno são do turno.
_TURN_KEYS = ("story_queue", "turn", "last_outcome")
# Mudam juntos (comprar mexe no ouro e no inventário): ou voltam os dois ou nenhum.
_COUPLED = ("resources", "inventory")


def _lean(snapshot: dict) -> dict:
    return {key: value for key, value in snapshot.items() if key not in _STATIC_KEYS}


def undo_state(before: dict, after: dict | None, current: dict | None) -> dict:
    """O estado depois de desfazer um turno, guardando o que veio depois dele."""
    current = current if isinstance(current, dict) else {}
    if not isinstance(after, dict):
        out = dict(before)
    else:
        out = merge_back(before, after, current)
        for key in _TURN_KEYS:
            if key in before:
                out[key] = before[key]
            else:
                out.pop(key, None)
    for key in _STATIC_KEYS:
        if key not in before and key in current:
            out[key] = current[key]
    return out


def revert(conn, adventure_id: str, action_id: int) -> bool:
    payload = db.get_action_rules(conn, action_id)
    if not isinstance(payload, dict) or "before" not in payload:
        return False
    before = payload.get("before")
    after = payload.get("after")
    if isinstance(before, dict):
        adventure = db.get_adventure(conn, adventure_id) or {}
        current = adventure.get("sim_state") if isinstance(adventure.get("sim_state"), dict) else {}
        db.set_sim_state(conn, adventure_id, undo_state(before, after, current))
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


_MISSING = object()


def merge_back(before, after, current, depth: int = 3):
    """Desfaz só o que o turno mudou. O que mudou depois dele (viagem, item
    equipado, traço escolhido) fica: onde o estado atual ainda é o que o turno
    deixou, volta ao de antes; onde já é outro, fica como está."""
    if depth > 0 and all(isinstance(v, dict) for v in (before, after, current)):
        out = {}
        coupled = [key for key in _COUPLED if key in current or key in after]
        if len(coupled) > 1 and any(current.get(k, _MISSING) != after.get(k, _MISSING) for k in coupled):
            # Um dos dois mudou depois do turno: os dois ficam como estão.
            out.update({k: current[k] for k in coupled if k in current})
            skip = set(coupled)
        else:
            skip = set()
        for key in (set(before) | set(after) | set(current)) - skip:
            value = merge_back(
                before.get(key, _MISSING), after.get(key, _MISSING), current.get(key, _MISSING), depth - 1,
            )
            if value is not _MISSING:
                out[key] = value
        return out
    return before if current == after else current


def undo_after_restore(conn, adventure_id: str, action_ids: list[int], pre_restore: dict | None) -> None:
    """O desfazer restaurou a foto inteira do turno (canon). Devolve o que
    mudou depois do turno (equipar, viajar, traço) usando before/after do turno."""
    if not isinstance(pre_restore, dict):
        return
    for action_id in action_ids:
        payload = db.get_action_rules(conn, int(action_id)) or {}
        after = payload.get("after")
        if not isinstance(after, dict):
            continue
        adventure = db.get_adventure(conn, adventure_id) or {}
        restored = adventure.get("sim_state") if isinstance(adventure.get("sim_state"), dict) else {}
        before = payload.get("before") if isinstance(payload.get("before"), dict) else _lean(restored)
        merged = undo_state(before, after, pre_restore)
        # A foto do canon é a fonte do mundo e do que não estava no turno.
        for key in _STATIC_KEYS:
            if key in restored:
                merged[key] = restored[key]
        db.set_sim_state(conn, adventure_id, merged)
        return


def touch_after(conn, adventure_id: str, sim: dict, keys: tuple[str, ...]) -> None:
    """Uma mudança que pertence ao último turno (a crônica dele pôs alguém no
    grupo) entra no `after` desse turno, para o desfazer levá-la junto."""
    row = conn.execute(
        f"SELECT id FROM actions WHERE adventure_id=? AND type IN ({','.join('?' for _ in db.PLAYER_TYPES)}) "
        "ORDER BY seq DESC LIMIT 1",
        (adventure_id, *db.PLAYER_TYPES),
    ).fetchone()
    if row is None:
        return
    payload = db.get_action_rules(conn, int(row["id"])) or {}
    if not isinstance(payload.get("after"), dict):
        return
    after = dict(payload["after"])
    for key in keys:
        if key in sim:
            after[key] = state.snapshot({key: sim[key]})[key]
    db.merge_action_rules(conn, int(row["id"]), {"after": after})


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
