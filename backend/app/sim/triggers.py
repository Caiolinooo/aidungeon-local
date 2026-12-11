"""Gatilhos declarativos. Avaliam o estado depois de resolve, viagem e relação."""

from __future__ import annotations

import copy
import logging

from app.sim import outcomes, quests, society, state as sim_state, story

log = logging.getLogger("app.sim.triggers")

# Chaves que um gatilho pode mudar; voltam ao que eram se um efeito falha.
_TOUCHED = ("quests", "flags", "story_queue", "events", "arcs", "factions", "actors", "party", "ended",
            "realms_known")

_OPS = {
    "eq": lambda left, right: left == right,
    "ne": lambda left, right: left != right,
    "lt": lambda left, right: left < right,
    "lte": lambda left, right: left <= right,
    "gt": lambda left, right: left > right,
    "gte": lambda left, right: left >= right,
}


def _cmp(op: str | None, left, right) -> bool:
    if left is None or right is None:
        return False
    fn = _OPS.get(op or "eq")
    if fn is None:
        return False
    try:
        return bool(fn(left, right))
    except TypeError:
        return False


def _actor(sim: dict, user: str) -> dict | None:
    actors = sim.get("actors") if isinstance(sim.get("actors"), dict) else {}
    if user:
        actor = actors.get(sim_state.actor_key(user))
        if isinstance(actor, dict):
            return actor
    for actor in actors.values():
        if isinstance(actor, dict):
            return actor
    return None


def _sheet(card: dict) -> dict:
    raw = card.get("sheet") if isinstance(card, dict) else None
    if isinstance(raw, dict):
        return raw
    from app import npc_assets
    return npc_assets.parse_sheet(raw or "")


def _int_map(raw: dict) -> dict[str, int]:
    out: dict[str, int] = {}
    for key, value in raw.items():
        if isinstance(value, bool):
            continue
        try:
            out[str(key)] = int(value)
        except (TypeError, ValueError):
            continue
    return out


TRAIT_FLAG = "traço:"


def _flags(sim: dict, actor: dict | None) -> dict:
    """Flags do mundo, mais uma marca por traço que o personagem tem na ficha.

    Mods trazidos do Voyage perguntam "o jogador tem o traço X?" e dão ou
    tiram traços; aqui isso é a flag `traço:X`. O que um gatilho escreveu vale
    mais que a ficha.
    """
    out = {}
    for name in (actor or {}).get("traits") or []:
        if isinstance(name, str) and name.strip():
            out[(TRAIT_FLAG + name.strip())[:60]] = True
    if isinstance(sim.get("flags"), dict):
        out.update(sim["flags"])
    return out


def build_facts(sim: dict, *, user: str = "", cards: list | None = None,
                location: dict | None = None) -> dict:
    actor = _actor(sim, user)
    resources = actor.get("resources") if isinstance((actor or {}).get("resources"), dict) else {}
    life = sim.get("life") if isinstance(sim.get("life"), dict) else {}
    npcs = life.get("npcs") if isinstance(life.get("npcs"), dict) else {}
    places = []
    for card_id, npc in npcs.items():
        if isinstance(npc, dict):
            # A vida dos NPCs grava o id do lugar em `place` e o nome em `place_name`.
            places.append({"card_id": str(card_id), "place": npc.get("place_name") or npc.get("place") or ""})
    relations = life.get("relations") if isinstance(life.get("relations"), dict) else {}
    card_facts: dict[str, dict] = {}
    for card in cards or []:
        if not isinstance(card, dict) or not card.get("id"):
            continue
        sheet = _sheet(card)
        bonds = sheet.get("bonds") if isinstance(sheet.get("bonds"), dict) else {}
        raw_relations = sheet.get("relations") if isinstance(sheet.get("relations"), dict) else {}
        cleaned_relations: dict[str, dict] = {}
        for other_id, rel in raw_relations.items():
            if isinstance(rel, dict):
                cleaned_relations[str(other_id)] = _int_map(rel)
            elif isinstance(rel, int) and not isinstance(rel, bool):
                cleaned_relations[str(other_id)] = {"value": rel}
        card_facts[str(card["id"])] = {
            "id": str(card["id"]),
            # Id estável do registro no mundo (world_ids): sobrevive a renomes.
            "world_id": sheet.get("voyage_id") if isinstance(sheet.get("voyage_id"), str) else "",
            "title": card.get("title") or "",
            "bonds": _int_map(bonds),
            "relations": cleaned_relations,
        }
    loc = None
    if isinstance(location, dict) and location.get("id"):
        loc = {"id": str(location["id"]), "title": location.get("title") or "",
               "world_id": _sheet(location).get("voyage_id") or ""}
    hp = actor.get("hp") if isinstance((actor or {}).get("hp"), int) else None
    gold = resources.get("gold")
    san = resources.get("san")
    turn = int(sim.get("turn") or 0)
    last = sim.get("last_outcome") if isinstance(sim.get("last_outcome"), dict) else {}
    outcome = last if last.get("turn") == turn and last.get("tier") else None
    from app.sim import party
    party_rows = party.members(sim)
    ended = sim.get("ended") if isinstance(sim.get("ended"), dict) else None
    return {
        "actor_key": sim_state.actor_key(user) if user else "",
        "level": int((actor or {}).get("level") or 1) if actor else None,
        "party": {
            "cards": {str(row.get("card_id")) for row in party_rows.values() if isinstance(row, dict) and row.get("card_id")},
            "names": {sim_state.fold(row.get("name") or "") for row in party_rows.values() if isinstance(row, dict)},
        },
        "ended": (ended or {}).get("result"),
        "turn": turn,
        "outcome": outcome,
        "flags": _flags(sim, actor),
        "quest_status": {
            row.get("id"): row.get("status")
            for row in quests.quests_of(sim) if isinstance(row, dict) and row.get("id")
        },
        "event_status": {
            key: row.get("status") for key, row in story.events_of(sim).items()
            if isinstance(row, dict)
        },
        "arc_status": {
            key: row.get("status") for key, row in story.arcs_of(sim).items()
            if isinstance(row, dict)
        },
        "faction_rep": {
            key: int(row.get("rep") or 0) for key, row in society.factions_of(sim).items()
            if isinstance(row, dict)
        },
        "hp": hp if isinstance(hp, int) else None,
        "gold": int(gold) if isinstance(gold, int) and not isinstance(gold, bool) else None,
        "san": int(san) if isinstance(san, int) and not isinstance(san, bool) else None,
        "resources": {
            key: int(value)
            for key, value in resources.items()
            if isinstance(value, int) and not isinstance(value, bool)
        },
        "items": quests.folded_items(actor),
        "location": loc,
        "places": places,
        "life_relations": relations,
        "cards": card_facts,
    }


def _card(facts: dict, ident: str) -> dict | None:
    cards = facts.get("cards") or {}
    if ident in cards:
        return cards[ident]
    # Id primeiro, título depois: dois homônimos continuam distintos.
    by_world = [card for card in cards.values() if ident and card.get("world_id") == ident]
    if by_world:
        return by_world[0]
    folded = sim_state.fold(ident)
    hits = [card for card in cards.values() if sim_state.fold(card.get("title") or "") == folded]
    if len(hits) == 1:
        return hits[0]
    return None


def _relation_value(facts: dict, clause: dict):
    if clause.get("a") and clause.get("b"):
        left, right = clause["a"], clause["b"]
        # As fichas mandam: média da afinidade dos lados que têm relação, de −100 a 100.
        first, second = _card(facts, left), _card(facts, right)
        if first and second:
            values = []
            for card, other in ((first, second), (second, first)):
                rel = (card.get("relations") or {}).get(other["id"]) or {}
                if isinstance(rel.get("affinity"), int):
                    values.append(rel["affinity"])
            if values:
                return round(sum(values) / len(values) * 2 - 100)
        raw = facts.get("life_relations") or {}
        for key in (f"{left}|{right}", f"{right}|{left}"):
            if key in raw:
                try:
                    return int(raw[key])
                except (TypeError, ValueError):
                    return None
        return None
    card = _card(facts, clause.get("card_id") or "")
    if not card:
        return None
    other = clause.get("other_id") or ""
    stat = clause.get("stat") or "trust"
    if other:
        rel = (card.get("relations") or {}).get(other) or {}
        if stat not in rel:
            return None
        return rel[stat]
    bonds = card.get("bonds") or {}
    if stat not in bonds:
        return None
    return bonds[stat]


def _outcome_ok(clause: dict, facts: dict, sim: dict | None) -> bool:
    current = facts.get("outcome")
    if not current:
        return False
    if clause.get("kind") and clause["kind"] != current.get("kind"):
        return False
    want = outcomes.resolve_name(sim, clause.get("value") or "")
    if not want:
        return False
    return _cmp(clause.get("op") or "eq", outcomes.rank(current["tier"]), outcomes.rank(want))


def _stage_ok(clause: dict, facts: dict, sim: dict | None) -> bool:
    card = _card(facts, clause.get("card_id") or "")
    if not card:
        return False
    value = (card.get("bonds") or {}).get("relationship")
    if value is None:
        from app import npc_bonds
        value = npc_bonds.DEFAULTS["relationship"]
    stages = society.relationship_stages(sim)
    want = society.stage_rank(stages, clause.get("value") or "")
    if want < 0:
        return False
    return _cmp(clause.get("op") or "gte", society.stage_index(stages, int(value)), want)


def _flag_ok(clause: dict, facts: dict) -> bool:
    flags = facts.get("flags") or {}
    name = clause.get("name") or ""
    if "value" not in clause:
        return bool(flags.get(name))
    want = clause.get("value")
    have = flags.get(name)
    # Flag que ainda não foi escrita vale falso, zero ou texto vazio: um
    # contador começa em 0 e "não tem a marca" precisa dar verdadeiro.
    if isinstance(want, bool):
        have = bool(have)
    elif have is None:
        have = "" if isinstance(want, str) else 0
    return _cmp(clause.get("op") or "eq", have, want)


def _clause_ok(clause: dict, facts: dict, sim: dict | None = None) -> bool:
    if not isinstance(clause, dict):
        return False
    fact = clause.get("fact")
    op = clause.get("op")
    if fact == "outcome":
        return _outcome_ok(clause, facts, sim)
    if fact == "turn":
        return _cmp(op or "gte", facts.get("turn"), clause.get("value"))
    if fact == "flag":
        return _flag_ok(clause, facts)
    if fact == "quest":
        return _cmp(op or "eq", (facts.get("quest_status") or {}).get(clause.get("quest_id")), clause.get("value"))
    if fact == "event":
        status = (facts.get("event_status") or {}).get(clause.get("event_id"))
        return _cmp(op or "eq", status, clause.get("value"))
    if fact == "arc":
        return _cmp(op or "eq", (facts.get("arc_status") or {}).get(clause.get("arc_id")), clause.get("value"))
    if fact == "faction":
        return _cmp(op or "gte", (facts.get("faction_rep") or {}).get(clause.get("faction_id")), clause.get("value"))
    if fact == "stage":
        return _stage_ok(clause, facts, sim)
    if fact == "level":
        return _cmp(op or "gte", facts.get("level"), clause.get("value"))
    if fact == "party":
        group = facts.get("party") or {}
        inside = (
            (clause.get("card_id") and clause["card_id"] in (group.get("cards") or set()))
            or (clause.get("name") and sim_state.fold(clause["name"]) in (group.get("names") or set()))
        )
        return bool(inside) == (clause.get("value") is not False)
    if fact == "ended":
        result = facts.get("ended")
        return bool(result) and (not clause.get("value") or result == clause["value"])
    if fact == "hp":
        return _cmp(op or "lte", facts.get("hp"), clause.get("value"))
    if fact == "gold":
        return _cmp(op or "gte", facts.get("gold"), clause.get("value"))
    if fact == "san":
        return _cmp(op or "lte", facts.get("san"), clause.get("value"))
    if fact == "resource":
        want = sim_state.fold(clause.get("name") or "")
        have = next((value for key, value in (facts.get("resources") or {}).items()
                     if sim_state.fold(key) == want), None)
        return _cmp(op or "gte", have, clause.get("value"))
    if fact == "item":
        have = (facts.get("items") or {}).get(sim_state.fold(clause.get("name") or ""), 0)
        return _cmp(op or "gte", have, int(clause.get("qty") if clause.get("qty") is not None else 1))
    if fact == "location":
        loc = facts.get("location") or {}
        if clause.get("location_id") and clause["location_id"] not in (loc.get("id"), loc.get("world_id") or None):
            return False
        if clause.get("title") and sim_state.fold(loc.get("title") or "") != sim_state.fold(clause["title"]):
            return False
        if clause.get("place"):
            want = sim_state.fold(clause["place"])
            card_id = clause.get("card_id") or ""
            places = facts.get("places") or []
            if not any(
                sim_state.fold(place.get("place") or "") == want and (not card_id or place.get("card_id") == card_id)
                for place in places
            ):
                return False
        return bool(clause.get("location_id") or clause.get("title") or clause.get("place"))
    if fact == "relation":
        return _cmp(op or "gte", _relation_value(facts, clause), clause.get("value"))
    return False


def _when_ok(trigger: dict, facts: dict, sim: dict | None = None) -> bool:
    clauses = trigger.get("when")
    if not isinstance(clauses, list) or not clauses:
        return False
    return all(_clause_ok(clause, facts, sim) for clause in clauses)


def _effect_actor(sim: dict, actor_key: str) -> dict | None:
    actors = sim.get("actors") if isinstance(sim.get("actors"), dict) else {}
    actor = actors.get(actor_key) if actor_key else None
    if isinstance(actor, dict):
        return actor
    rows = [row for row in actors.values() if isinstance(row, dict)]
    # Sem quem disparou: só quando não há dúvida (um personagem só).
    return rows[0] if not actor_key and len(rows) == 1 else None


def _pack(sim: dict):
    from app.sim import packs
    return packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None


def apply_effect(sim: dict, effect: dict, actor_key: str = "") -> str:
    """Aplica um efeito. Devolve a nota ao jogador, ou vazio.

    Efeitos de personagem (xp, item, recurso) valem para o actor de quem
    disparou o gatilho; sem actor ainda, não fazem nada.
    """
    kind = effect.get("type") or "quest"
    if kind in ("xp", "item", "resource"):
        from app.sim import gear, progress, rules
        actor = _effect_actor(sim, actor_key)
        if actor is None:
            return ""
        if kind == "xp":
            amount = int(effect.get("amount") or 0)
            return " ".join([f"+{amount} XP."] + progress.gain(sim, actor, _pack(sim), amount))
        if kind == "item":
            qty = int(effect.get("qty") or 1)
            name = effect.get("name") or ""
            if qty > 0:
                rules._add_item(actor, name, qty)
                return f"Recebeu {name}" + (f" ×{qty}" if qty > 1 else "") + "."
            row = rules._find_item(actor.get("inventory") or [], name)
            if row is None:
                return ""
            row["qty"] = int(row.get("qty") or 1) + qty
            if row["qty"] <= 0:
                actor["inventory"].remove(row)
            gear.refresh(sim, actor, _pack(sim))
            return f"Perdeu {row.get('name')}."
        return gear.adjust(sim, actor, effect.get("name") or "", int(effect.get("delta") or 0))
    if kind == "party_add":
        from app.sim import party
        return party.join(sim, _pack(sim), card_id=effect.get("card_id") or "",
                          name=effect.get("name") or effect.get("card_id") or "",
                          band=effect.get("band") or "normal")
    if kind == "party_remove":
        from app.sim import party
        ident = effect.get("card_id") or effect.get("name") or ""
        return party.leave(sim, ident) if party.find(sim, ident) else ""
    if kind == "realm_reveal":
        from app.sim import realms
        return realms.reveal(sim, effect.get("name") or "")
    if kind == "end_game":
        from app.sim import ending
        return ending.finish(sim, effect.get("result") or "end", effect.get("text") or "")
    if kind == "story":
        story.queue(sim, effect.get("text") or "")
        return ""
    if kind == "flag":
        name = effect.get("name") or ""
        if effect.get("delta") is not None:
            current = story.flags_of(sim).get(name)
            if type(current) not in (int, float):
                current = 0
            story.set_flag(sim, name, current + effect["delta"])
        else:
            story.set_flag(sim, name, effect.get("value"))
        return ""
    if kind == "event_start":
        return story.start_event(sim, effect.get("event_id") or "")
    if kind == "arc_reveal":
        return story.reveal(sim, effect.get("arc_id") or "", effect.get("index"))
    if kind == "arc_status":
        return story.set_arc_status(sim, effect.get("arc_id") or "", effect.get("status") or "")
    if kind == "quest_add":
        title = sim_state.fold(effect.get("title") or "")
        if any(
            isinstance(row, dict) and sim_state.fold(row.get("title") or "") == title
            for row in quests.quests_of(sim)
        ):
            return ""
        quest = quests.create(sim, {
            key: effect[key] for key in ("title", "description", "status", "stages", "arc_id")
            if key in effect
        })
        return f"Nova missão: {quest['title']}." if quest.get("status") != "hidden" else ""
    if kind == "faction":
        return society.adjust(sim, effect.get("faction_id") or "", int(effect.get("delta") or 0))
    _apply_quest_effect(sim, effect)
    return ""


def _apply_quest_effect(sim: dict, effect: dict) -> None:
    quest = quests.find_quest(sim, effect.get("quest_id") or "")
    quests.apply_update(
        quest,
        status=effect.get("status"),
        stage_id=effect.get("stage_id"),
        done=effect.get("done"),
        progress=effect.get("progress"),
        progress_delta=effect.get("progress_delta"),
    )


def apply_effects(sim: dict, effects: list, actor_key: str = "", *, exact_items: bool = False) -> list[str]:
    """Todos ou nenhum: se um efeito falha, o estado tocado volta ao que era."""
    saved = {key: copy.deepcopy(sim.get(key)) for key in _TOUCHED}
    notes = []
    try:
        for effect in effects or []:
            if isinstance(effect, dict):
                if exact_items and effect.get("type") == "item":
                    from app.sim import gear
                    actor = _effect_actor(sim, actor_key)
                    if actor is None:
                        raise quests.QuestError("item_not_found", "Personagem ausente.")
                    inventory = actor.setdefault("inventory", [])
                    name, qty = effect["name"], effect["qty"]
                    row = next((r for r in inventory if sim_state.fold(r["name"]) == sim_state.fold(name)), None)
                    total = (row["qty"] if row else 0) + qty
                    if not 0 <= total <= 999:
                        raise quests.QuestError("invalid_quantity", "Quantidade indisponível.")
                    if row and total == 0:
                        inventory.remove(row)
                    elif row:
                        row["qty"] = total
                    else:
                        inventory.append({"name": name, "qty": total})
                    gear.refresh(sim, actor, _pack(sim))
                    note = f"{name}: {qty:+d}"
                else:
                    note = apply_effect(sim, effect, actor_key)
                if note:
                    notes.append(note)
    except quests.QuestError:
        for key, value in saved.items():
            _restore(sim, key, value)
        raise
    return notes


def _restore(sim: dict, key: str, value) -> None:
    """Volta a chave ao que era sem trocar os dicts de quem ainda os segura
    (o turno guarda uma referência ao actor)."""
    current = sim.get(key)
    if value is None:
        sim.pop(key, None)
        return
    if not (isinstance(current, dict) and isinstance(value, dict)):
        sim[key] = value
        return
    for inner in list(current):
        if inner not in value:
            del current[inner]
    for inner, saved in value.items():
        row = current.get(inner)
        if isinstance(row, dict) and isinstance(saved, dict):
            row.clear()
            row.update(saved)
        else:
            current[inner] = saved


def evaluate(sim: dict, facts: dict) -> list[dict]:
    """Aplica gatilhos em ordem de id. Segunda passagem no mesmo turno não muda nada.

    Gatilho comum dispara uma vez na aventura; `recurring` dispara no máximo
    uma vez por turno enquanto as condições valem.
    """
    hits = []
    turn = int(sim.get("turn") or 0)
    rows = [row for row in quests.triggers_of(sim) if isinstance(row, dict)]
    for trigger in sorted(rows, key=lambda row: row.get("id") or ""):
        if trigger.get("recurring"):
            if trigger.get("last_turn") == turn:
                continue
        elif trigger.get("applied"):
            continue
        if not _when_ok(trigger, facts, sim):
            continue
        try:
            notes = apply_effects(sim, trigger.get("apply") or [], facts.get("actor_key") or "")
        except quests.QuestError:
            continue
        trigger["applied"] = True
        trigger["last_turn"] = turn
        hits.append({
            "id": trigger.get("id"),
            "apply": list(trigger.get("apply") or []),
            "notes": notes,
        })
    return hits


def advance_world(conn, adventure_id: str, sim: dict, *, user: str = "",
                  cards: list | None = None) -> tuple[list[str], list[str]]:
    """Fim do turno: gatilhos, eventos, arcos e de novo gatilhos.

    Devolve (linhas para o bloco do narrador, notas ao jogador). As instruções
    de uma vez saem da fila aqui, junto com o beat de cada evento ativo.
    """
    notes: list[str] = []
    for hit in refresh(conn, adventure_id, sim, user=user, cards=cards):
        notes.extend(hit.get("notes") or [])
    lines, batches, event_notes = story.tick_events(sim)
    notes.extend(event_notes)
    for batch in batches:
        try:
            notes.extend(apply_effects(sim, batch, sim_state.actor_key(user) if user else ""))
        except quests.QuestError as exc:
            log.warning("sim: efeito de evento recusado em %s: %s", adventure_id, exc.message)
    notes.extend(story.check_arcs(sim))
    for hit in refresh(conn, adventure_id, sim, user=user, cards=cards):
        notes.extend(hit.get("notes") or [])
    return story.drain(sim) + lines, notes


def _location(conn, adventure_id: str):
    from app import world_map
    return world_map.current_location(conn, adventure_id)


def refresh(conn, adventure_id: str, sim: dict, *, user: str = "", cards: list | None = None) -> list[dict]:
    if cards is None and conn is not None:
        from app import db
        cards = db.list_cards(conn, adventure_id)
    location = _location(conn, adventure_id) if conn is not None else None
    facts = build_facts(sim, user=user, cards=cards or [], location=location)
    return evaluate(sim, facts)


def _refresh_saved(conn, adventure_id: str, user: str = "") -> list[dict]:
    from app import db
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure:
        return []
    sim = sim_state.load(adventure)
    before = sim_state.snapshot(sim)
    applied = refresh(conn, adventure_id, sim, user=user or (adventure.get("owner") or ""))
    if applied:
        from app.sim import progress
        progress.on_quests(sim, before, _pack(sim))
        db.set_sim_state(conn, adventure_id, sim)
    return applied


def install_hooks() -> None:
    """Viagem e mudança de vínculo passam pelo avaliador sem o chamador saber."""
    from app import npc_bonds, world_map

    if not getattr(world_map.travel, "_sim_quest_hook", False):
        original_travel = world_map.travel

        def travel(conn, adventure_id: str, to_card_id: str, user: str = ""):
            result = original_travel(conn, adventure_id, to_card_id, user=user)
            if isinstance(result, dict) and result.get("travelled"):
                _refresh_saved(conn, adventure_id, user=user)
            return result

        travel._sim_quest_hook = True
        world_map.travel = travel

    if not getattr(npc_bonds.apply_adjudication, "_sim_quest_hook", False):
        original_apply = npc_bonds.apply_adjudication

        def apply_adjudication(session, adventure_id: str, adjudication: dict, seq: int,
                               player_text: str = "", actor_name: str = "") -> list[dict]:
            changed = original_apply(
                session, adventure_id, adjudication, seq,
                player_text=player_text, actor_name=actor_name,
            )
            if changed:
                _refresh_saved(session, adventure_id)
            return changed

        apply_adjudication._sim_quest_hook = True
        npc_bonds.apply_adjudication = apply_adjudication


def _is_semantic(clause) -> bool:
    return isinstance(clause, dict) and clause.get("fact") == "semantic"


def narrative_candidates(sim, facts=None):
    """Gatilhos que o juiz do turno precisa ler: os que têm condição narrativa.

    Um gatilho pode misturar condição narrativa com condição de estado
    (contador, marca, recurso, nível). As de estado são conferidas aqui, com
    `facts`; sem `facts` só entram os gatilhos puramente narrativos.
    """
    out = {}
    for row in quests.triggers_of(sim):
        if not isinstance(row, dict) or not row.get("when"):
            continue
        if not (row.get("recurring") or not row.get("applied")):
            continue
        state = [c for c in row["when"] if not _is_semantic(c)]
        if len(state) == len(row["when"]):
            continue
        if state and (facts is None or not all(_clause_ok(c, facts, sim) for c in state)):
            continue
        out[row["id"]] = row
    return out


def narrative_facts(conn, adventure_id, sim, user):
    """Fatos para conferir as condições de estado dos gatilhos narrativos."""
    from app import db
    return build_facts(sim, user=user or "", cards=db.list_cards(conn, adventure_id),
                       location=_location(conn, adventure_id))


def commit_narrative(conn, adventure_id, user, matched, seq):
    if not matched:
        return
    from app import db
    sim = sim_state.load(db.get_adventure(conn, adventure_id))
    before = sim_state.snapshot(sim)
    eligible = narrative_candidates(sim, narrative_facts(conn, adventure_id, sim, user))
    for key in dict.fromkeys(matched):
        row = eligible.get(key)
        if not row or row.get("last_seq") == seq:
            continue
        effects = [e for e in row["apply"] if e.get("type") != "story"]
        # Finishing a quest and its payout form one operation, including on recurring rules.
        finished = {q["id"] for q in quests.quests_of(sim) if q.get("status") == "completed"}
        if any(e.get("status") == "completed" and e.get("quest_id") in finished for e in effects):
            continue
        try:
            apply_effects(sim, effects, sim_state.actor_key(user), exact_items=True)
        except quests.QuestError:
            continue
        row["applied"] = True
        row["last_seq"] = seq
    from app.sim import progress
    progress.on_quests(sim, before, _pack(sim))
    db.set_sim_state(conn, adventure_id, sim)
