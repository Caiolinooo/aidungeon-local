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
             transport, cancel=None, *, elapsed: int = 0) -> dict | None:
    """Duas fases. As chamadas ao modelo (intenção, táticas) usam o estado lido
    antes; a resolução relê o estado sob o lock e grava na mesma transação, para
    não apagar o que outra rota (equipar, viajar, traço) gravou nesse meio-tempo.

    `elapsed`: minutos que a rodada da mesa já andou por outro jogador; as ações
    são simultâneas, então este turno só anda o que passar disso.
    """
    settings = _sim_settings(cfg)
    if not settings["enabled"]:
        return None
    if player_action is None:
        return None
    # Aventura encerrada e já narrada recusa qualquer ação, antes do filtro do/say.
    peek = state.load(adventure)
    closed = ending.refusal(peek)
    if closed:
        return {"refusal": closed}
    if player_action.get("type") not in ("do", "say"):
        return None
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
            adventure=fresh, scene_text=recent + "\n" + text, elapsed=elapsed,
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
        causes = payload.pop("_kill_causes", {})
        spared: list[tuple[str, str]] = []
        for card_id, status in payload.pop("_card_status", {}).items():
            card = db.get_card(conn, adventure_id, card_id)
            if not card:
                continue
            sheet_now = npc_assets.parse_sheet(card.get("sheet") or "")
            previous = sheet_now.get("status")
            if status == "dead":
                # A natureza do NPC decide antes do mundo (vampiro, pena de fênix).
                note, line, foe_names = _npc_death(loaded, card, sheet_now,
                                                   causes.get(str(card_id)) or "combate")
                if line:
                    spared.append((note, line))
                    gone = {f"{foe_name} morre." for foe_name in foe_names}
                    payload["steps"] = [step for step in payload.get("steps") or ()
                                        if step.get("text") not in gone]
                    payload["block"] = "\n".join(row for row in (payload.get("block") or "").split("\n")
                                                 if row not in gone)
                    db.update_card(conn, adventure_id, card_id, {
                        "sheet": json.dumps(sheet_now, ensure_ascii=False),
                    })
                    continue
            cards_before[str(card_id)] = previous if isinstance(previous, str) else None
            sheet_now["status"] = status
            db.update_card(conn, adventure_id, card_id, {
                "sheet": json.dumps(sheet_now, ensure_ascii=False),
            })
        if spared:
            payload["notes"].extend(note for note, _line in spared)
            lines = [line for _note, line in spared]
            rows = (payload.get("block") or "").split("\n") if payload.get("block") else []
            if rows and rows[-1].startswith("Regra:"):
                rows[-1:-1] = lines
                payload["block"] = "\n".join(rows)
            else:
                payload["block"] = "\n".join(rows + lines) if rows else rules.build_block([], [], None, None, lines)
        payload["turn"] = int(loaded.get("turn") or 0)
        try:  # os efeitos só descrevem o turno: um estado estranho não pode derrubá-lo
            payload["outcome"] = effects.decorate_outcome(payload.get("outcome"))
            payload["effects"] = effects.merge(effects.compute(before, loaded, key, loaded),
                                               effects.from_verdicts(verdicts))
        except Exception:
            log.warning("efeitos do turno falharam", exc_info=True)
            payload["effects"] = []
        # Gatilho `music` deste turno: a trilha troca sem esperar outra leitura.
        if loaded.get("music") != before.get("music"):
            payload["music"] = loaded.get("music") or {"clear": True}
        db.set_sim_state(conn, adventure_id, loaded)
        if mechanics:
            db.set_action_rules(conn, int(player_action["id"]), {
                "before": _lean(before),
                "after": _lean(state.snapshot(loaded)),
                "cards": cards_before,
                "actor_key": key,
                "resolution": payload,
            })
        else:
            # Sem pacote (só gatilhos, eventos, fila): a foto do canon cobre o desfazer
            # e o bloco fica para o retry (`reuse_block`); sem antes/depois por turno.
            db.set_action_rules(conn, int(player_action["id"]), {"resolution": payload, "actor_key": key})
    return {"resolution": payload}


def _npc_death(loaded: dict, card: dict, sheet: dict, cause: str) -> tuple[str, str, list[str]]:
    """NPC a 0 PV: a natureza decide. Quando ele não morre, devolve a nota ao jogador,
    a linha do narrador e os nomes dos inimigos do motor que voltam a 1 PV (a ficha já
    fica certa); quando morre de fato, ("", "", [])."""
    from app.sim import nature as nature_mod, npc_sim
    try:
        nat = npc_sim.profile_of(card).get("nature") or {}
    except Exception:
        log.warning("natureza do NPC ilegível (card=%s)", card.get("id"), exc_info=True)
        return "", "", []
    verdict = nature_mod.resolve_death(nat, cause)
    name = " ".join(str(card.get("title") or "").split()) or "O alvo"
    if verdict["result"] == "dies":
        return "", "", []
    if verdict["result"] == "revives":
        for key in ("inventory", "items"):
            rows = ending.consume(sheet.get(key), verdict.get("used") or "")
            if rows is not None:
                sheet[key] = rows
                break
        profile = sheet.get("life_profile")
        if isinstance(profile, dict) and isinstance(profile.get("nature"), dict):
            sheet["life_profile"] = {**profile, "nature": nature_mod.after_revive(profile["nature"])}
        note = f"{name} morreu e voltou à vida: {verdict.get('used') or verdict['reason']}."
        line = f"[Volta à vida] {note} Narre a morte e a volta, com 1 de vida."
    else:
        note = f"{name} não pode morrer: {verdict['reason']}."
        line = f"[Morte evitada] {note} Narre como resiste ao golpe que o mataria."
    foe_names = []
    for foe in (loaded.get("foes") or {}).values():
        if isinstance(foe, dict) and str(foe.get("card_id") or "") == str(card.get("id")):
            foe["dead"] = False
            foe["hp"] = max(1, int(foe.get("hp") or 0))
            foe_names.append(str(foe.get("name") or ""))
    return note, line, foe_names


def closing_block(adventure_id: str) -> str:
    """Continuar depois do fim: o fim vindo do gancho (morte de sede) chega ao narrador.

    Encerrada e ainda não narrada: esvazia a fila do narrador, marca `narrated` e
    devolve o bloco. Senão, "".
    """
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return ""
        loaded = state.load(adventure)
        row = ending.ended(loaded)
        if not row or row.get("narrated"):
            return ""
        lines = story.drain(loaded)
        loaded["ended"]["narrated"] = True
        db.set_sim_state(conn, adventure_id, loaded)
    return rules.build_block([], [], None, None, lines or [ending.end_instructions(loaded, row["result"])])


def unclose(adventure_id: str, block: str) -> None:
    """O narrador falhou no turno de fechamento: o fim volta a esperar narração."""
    from app import game_engine
    with game_engine.appending(adventure_id) as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return
        loaded = state.load(adventure)
        if not ending.ended(loaded):
            return
        loaded["ended"]["narrated"] = False
        for line in block.splitlines()[1:-1]:
            story.queue(loaded, line)
        db.set_sim_state(conn, adventure_id, loaded)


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
                  adventure: dict | None = None, scene_text: str = "", elapsed: int = 0):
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
    if mechanics:
        # Mesa sem PvP: atacar ou roubar o personagem de outro jogador não passa.
        from app import coop
        blocked = coop.pvp_refusal(conn, adventure_id, classified, cards, key)
        if blocked:
            return {"refusal": blocked}, before, {}, None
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
        from app.sim import vitality
        if vitality.death_due(actor, was_down, resolution):
            # Caiu a 0 PV e a contagem acabou (ou não há contagem): a natureza decide
            # antes do mundo; o item gasto sai da ficha também.
            cause = f"queda: {resolution.player_hit_by}" if resolution.player_hit_by else "queda"
            verdict = life.settle_player_death(conn, adventure_id, loaded, actor,
                                               scene["card"] if scene else None, nat, cause)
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
        wanted = classified.get("activity") or "other"
        activity, source = life.feasibility(loaded, wanted, actor, scene)
        life.spend_food(conn, adventure or {"id": adventure_id}, loaded, actor, scene, activity, source)
        jumped = life.advance(
            loaded, max(0, int(classified.get("minutes") or 30) - int(elapsed or 0)), activity, key, cards, rng,
            settings["npc_colocation_chance"], locations=scene["locations"], pinned=scene["pinned"],
            player_nature=nat, others=others_of(loaded, cards, user),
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
        if wanted in ("eat", "drink") and activity == "other":
            # Sem comida ou água à vista agora; a narração pode confirmar (gancho do relógio).
            time_info["wanted"] = wanted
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
        "_kill_causes": dict(resolution.kill_causes),
        "_verdicts": verdicts,
    }
    return payload, before, {}, time_info


def others_of(loaded: dict, cards: list, user: str) -> dict[str, dict]:
    """Corpo dos outros jogadores da mesa para `life.advance(others=...)`: chave → natureza."""
    own = state.actor_key(user)
    out: dict[str, dict] = {}
    for card in cards or ():
        username = card.get("player_username") if isinstance(card, dict) else None
        if not username or state.actor_key(username) == own:
            continue
        key = state.actor_key(username)
        actor = life.ensure_player(loaded, key, card.get("title") or username)
        out[key] = life.player_nature(loaded, actor, card)
    return out


# A configuração do mundo não muda no turno e pesa até 120 KB: fica fora das
# fotos do turno (rules_json) e volta do estado atual no desfazer.
_STATIC_KEYS = ("world",)
# Restaurados inteiros: a fila do narrador e o relógio do turno são do turno.
_TURN_KEYS = ("story_queue", "turn", "last_outcome")
# Mudam juntos (comprar mexe no ouro e no inventário): ou voltam os dois ou nenhum.
_COUPLED = ("resources", "inventory")


# O que mais pesa na vida do mundo (NPCs, eventos, notícias) fica fora das fotos do
# turno: a foto do canon (turn_canon) guarda e o desfazer devolve de lá.
_LIFE_HEAVY = ("npcs", "events", "known")


def _lean_life(life):
    if not isinstance(life, dict):
        return life
    return {key: value for key, value in life.items() if key not in _LIFE_HEAVY}


def _lean(snapshot: dict) -> dict:
    out = {key: value for key, value in snapshot.items() if key not in _STATIC_KEYS}
    if "life" in out:
        out["life"] = _lean_life(out["life"])
    return out


def _clock_of(life) -> tuple | None:
    if not isinstance(life, dict):
        return None
    return life.get("day"), life.get("minute")


def undo_state(before: dict, after: dict | None, current: dict | None) -> dict:
    """O estado depois de desfazer um turno, guardando o que veio depois dele."""
    current = current if isinstance(current, dict) else {}
    if not isinstance(after, dict):
        out = dict(before)
    else:
        out = merge_back(_lean_lives(before), _lean_lives(after), _lean_lives(current))
        for key in _TURN_KEYS:
            if key in before:
                out[key] = before[key]
            else:
                out.pop(key, None)
        _merge_heavy(out, before, after, current)
        # O relógio nunca volta por uma mudança posterior: se ele andou depois do turno
        # (tempo automático, outro gancho), a vida inteira fica a de agora.
        now_clock = _clock_of(current.get("life"))
        if (_clock_of(before.get("life")) is not None and _clock_of(after.get("life")) is not None
                and now_clock is not None and now_clock != _clock_of(after.get("life"))):
            out["life"] = current["life"]
    for key in _STATIC_KEYS:
        if key not in before and key in current:
            out[key] = current[key]
    return out


def _lean_lives(snapshot):
    if isinstance(snapshot, dict) and isinstance(snapshot.get("life"), dict):
        return {**snapshot, "life": _lean_life(snapshot["life"])}
    return snapshot


def _merge_heavy(out: dict, before: dict, after: dict, current: dict) -> None:
    """NPCs, eventos e notícias da vida: a foto enxuta não os tem, então ficam os de agora;
    a foto completa (retry) volta ao de antes onde o agora ainda é o que o turno deixou."""
    if not isinstance(out.get("life"), dict):
        return
    then = before.get("life") if isinstance(before.get("life"), dict) else {}
    left = after.get("life") if isinstance(after.get("life"), dict) else {}
    now = current.get("life") if isinstance(current.get("life"), dict) else {}
    life_out = out["life"] = dict(out["life"])
    for key in _LIFE_HEAVY:
        value = now.get(key, _MISSING)
        if key in left and value == left[key]:
            value = then.get(key, _MISSING)
        if value is _MISSING:
            life_out.pop(key, None)
        else:
            life_out[key] = value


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
        life_now, life_then = merged.get("life"), restored.get("life")
        if (isinstance(life_now, dict) and isinstance(life_then, dict)
                and _clock_of(life_now) == _clock_of(life_then)):
            # NPCs, eventos e notícias não estão nas fotos do turno: voltam da foto do canon.
            life_now = merged["life"] = dict(life_now)
            for key in _LIFE_HEAVY:
                if key in life_then:
                    life_now[key] = life_then[key]
                else:
                    life_now.pop(key, None)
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
            after[key] = state.snapshot({key: _lean_life(sim[key]) if key == "life" else sim[key]})[key]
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
