"""Viagem pelo mapa: distância, encontro no caminho e XP por lugar novo.

Locais com `coordinates` {x, y} (km) na ficha mostram a distância e o tempo
de viagem. Cada viagem pode trazer um encontro: da lista `encounters` do
mundo (filtrada pela região do destino) ou uma instrução genérica para o
narrador. Encontro hostil numa aventura com pack vira inimigo engajado.

Seção do mundo `location_settings`: encounter_chance (0 a 1), speed_kmh,
encounters_enabled. Encontros só acontecem com pack ou mundo configurado.
Com a vida do mundo ligada, a viagem passa as horas da estrada: corpo de quem
viaja e vida dos NPCs, como um turno (é ação do jogador: a sede pode matar).
"""

from __future__ import annotations

import math

from app.sim import world

DEFAULTS = {"encounter_chance": 0.15, "speed_kmh": 5.0, "encounters_enabled": True}
# Sem `location_settings` nem `encounters` no mundo, viagem não tem encontro:
# aventura que não pediu não ganha cena nova nem consome o RNG.
GENERIC = (
    "[Encontro na viagem] Algo cruza o caminho até {dest}: escolha, pelo cenário e pela "
    "região, uma criatura, pessoa ou obstáculo que exija uma decisão do jogador. "
    "Apresente o encontro e pare, sem resolvê-lo."
)


def settings(sim: dict | None) -> dict:
    cfg = dict(DEFAULTS)
    raw = world.section(sim, "location_settings")
    configured = isinstance(raw, dict) or isinstance(world.section(sim, "encounters"), list)
    raw = raw if isinstance(raw, dict) else {}
    if not configured:
        cfg["encounter_chance"] = 0.0
    chance = raw.get("encounter_chance")
    if isinstance(chance, (int, float)) and not isinstance(chance, bool):
        cfg["encounter_chance"] = max(0.0, min(1.0, float(chance)))
    speed = raw.get("speed_kmh")
    if isinstance(speed, (int, float)) and not isinstance(speed, bool) and speed > 0:
        cfg["speed_kmh"] = float(speed)
    if raw.get("encounters_enabled") is False:
        cfg["encounters_enabled"] = False
    return cfg


def _point(card: dict | None) -> tuple[float, float] | None:
    from app import world_map
    if not card:
        return None
    coords = world_map.location_hierarchy(card).get("coordinates") or {}
    x, y = coords.get("x"), coords.get("y")
    if isinstance(x, (int, float)) and isinstance(y, (int, float)):
        return float(x), float(y)
    return None


def distance_km(origin: dict | None, dest: dict | None) -> float | None:
    a, b = _point(origin), _point(dest)
    if a is None or b is None:
        return None
    return round(math.dist(a, b), 1)


def normalize_encounter(raw: dict) -> dict:
    from app.sim.quests import QuestError
    if not isinstance(raw, dict):
        raise QuestError("invalid_encounter", "encontro inválido")
    name = " ".join(str(raw.get("name") or "").split())[:80]
    if not name:
        raise QuestError("invalid_encounter", "encontro sem nome")
    band = raw.get("toughness") if raw.get("toughness") in ("weak", "normal", "tough", "boss") else "normal"
    try:
        weight = max(1, min(100, int(raw.get("weight") or 1)))
    except (TypeError, ValueError):
        weight = 1
    return {
        "name": name,
        "description": " ".join(str(raw.get("description") or "").split())[:400],
        "region": " ".join(str(raw.get("region") or "").split())[:80],
        "hostile": raw.get("hostile") is True,
        "toughness": band,
        "weight": weight,
        "creature": " ".join(str(raw.get("creature") or "").split())[:60],
    }


def encounters(sim: dict | None, region: str = "") -> list[dict]:
    from app.sim.state import fold
    rows = world.section(sim, "encounters")
    out = []
    for raw in rows if isinstance(rows, list) else []:
        try:
            row = normalize_encounter(raw)
        except (TypeError, ValueError, AttributeError):
            continue
        if row["region"] and fold(row["region"]) != fold(region or ""):
            continue
        out.append(row)
    return out


def _pick(rows: list[dict], rng) -> dict:
    total = sum(row["weight"] for row in rows)
    roll = rng.random() * total
    for row in rows:
        roll -= row["weight"]
        if roll < 0:
            return row
    return rows[-1]


def _road_time(conn, adventure: dict, sim: dict, dest: dict, minutes: int, user: str,
               info: dict) -> None:
    """As horas da estrada para o corpo de quem viaja e para a vida dos NPCs."""
    import random
    from app import db, npc_feelings, world_chronicle
    from app.sim import clock, environment, life, news, state
    adventure_id = adventure["id"]
    cards = db.list_cards(conn, adventure_id)
    card = db.player_character(conn, adventure_id, user) if user else None
    actor = None
    key = ""  # sem corpo: chave que não está em `actors`
    if card or not any(row.get("player_username") for row in cards):
        key = state.actor_key(user)
        actor = life.ensure_player(sim, key, (card or {}).get("title") or user)
    scene = life.scene_of(conn, {**adventure, "sim_state": sim}, sim, cards, user=user,
                          text=dest.get("title") or "", actor=actor)
    seed = (sim.get("rng") or {}).get("seed") if isinstance(sim.get("rng"), dict) else None
    seed = seed if seed is not None else adventure_id
    rng = random.Random(f"{seed}:{clock.now(sim)}:travel")
    jumped = life.advance(sim, min(int(minutes), 1440), "other", key, cards, rng,
                          locations=scene["locations"], player_nature=scene["nature"])
    life.write_out(conn, adventure_id, jumped, cards=cards, state=sim)
    info["notes"].extend(jumped["warnings"])
    if jumped["lethal"] and actor is not None and not actor.get("dead"):
        verdict = life.settle_player_death(conn, adventure_id, sim, actor, scene["card"],
                                           scene["nature"], jumped["lethal"])
        info["notes"].extend(verdict.get("notes") or [])
    place = scene["place"] or dest
    news.player_learns(sim["life"], place_id=str(place.get("id") or ""), present_ids=[],
                       place_kind=environment.place_kind_of(place)[0], seed=seed)
    if jumped["crossed_midnight"]:
        npc_feelings.refresh_all(conn, adventure_id, int(jumped["now"]))
        world_chronicle.enqueue_if_due(conn, adventure_id, state=sim)


def after_travel(conn, adventure_id: str, origin: dict | None, dest: dict, *, user: str = "",
                 instant: bool = False) -> dict:
    """Depois de mudar de local: horas da estrada, XP de descoberta e talvez um encontro.

    Devolve {distance_km, minutes, encounter, notes}. Grava o sim_state.
    `user` é quem viaja (o corpo dele anda com a vida do mundo ligada).
    `instant`: salto por ponto de viagem, sem horas de estrada nem encontro.
    """
    from app import db, world_map
    from app.sim import combat, ending, life, packs, progress, rng as sim_rng, rules, state, story
    adventure = db.get_adventure(conn, adventure_id) or {}
    sim = state.load(adventure)
    cfg = settings(sim)
    distance = distance_km(origin, dest)
    info: dict = {
        "distance_km": distance,
        "minutes": round(distance / cfg["speed_kmh"] * 60) if distance and not instant else None,
        "encounter": None,
        "notes": [],
    }
    time_on = life.world_on(sim)
    pack = packs.load_pack(sim.get("pack") or "") if sim.get("pack") else None
    # Encontro só com pacote ou mundo: a vida do mundo sozinha não inventa cena.
    encounters_on = bool(pack or story.has_world(sim))
    active = bool(encounters_on or time_on)
    actors = [row for row in (sim.get("actors") or {}).values() if isinstance(row, dict)]
    # Aventura sem motor nenhum: só a distância, nada gravado.
    if ending.ended(sim) or not (active or actors):
        return info
    place = world_map.location_hierarchy(dest)
    sim["here"] = {"card_id": dest.get("id"), "title": dest.get("title") or "",
                   "region": place.get("region") or "", "realm": place.get("world") or ""}
    sim.pop("area", None)
    visited = sim.get("visited")
    if not isinstance(visited, list):
        # Saves antigos: os lugares do diário de viagem já foram visitados.
        visited = []
        for entry in world_map.journal_for(conn, adventure_id, limit=500):
            if entry.get("kind") == "travel" and entry.get("entity_id"):
                visited.append(entry["entity_id"])
    sim["visited"] = visited
    if origin and origin.get("id") and origin["id"] not in visited:
        visited.append(origin["id"])
    if dest.get("id") not in visited:
        visited.append(dest["id"])
        amount = progress.settings(sim)["discovery_xp"]
        # XP de descoberta é do motor de regras: sem pacote, ninguém ganha nível.
        if amount and actors and pack:
            info["notes"].append(f"Lugar novo: {dest.get('title')} (+{amount} XP).")
            for actor in actors:
                info["notes"].extend(progress.gain(sim, actor, pack, amount))
    del visited[:-500]
    if time_on and info["minutes"]:
        _road_time(conn, adventure, sim, dest, info["minutes"], user, info)
    if (encounters_on and not instant and not ending.ended(sim) and cfg["encounters_enabled"]
            and cfg["encounter_chance"] > 0):
        rng = sim_rng.gameplay_rng(sim)
        if rng.random() < cfg["encounter_chance"]:
            region = world_map.location_hierarchy(dest).get("region") or ""
            rows = encounters(sim, region)
            title = dest.get("title") or "o destino"
            if rows:
                row = _pick(rows, rng)
                from app.sim import ai_tasks
                hint = ai_tasks.instructions(sim, "encounter")
                story.queue(sim, f"[Encontro na viagem até {title}] {row['name']}. {row['description']} "
                                 "Apresente o encontro e pare, sem resolvê-lo." + (f" {hint}" if hint else ""))
                info["encounter"] = {"name": row["name"], "hostile": row["hostile"]}
                if row["hostile"] and pack:
                    cards = db.list_cards(conn, adventure_id)
                    foe = rules._find_or_create_foe(
                        sim, pack, {"target": row["name"], "toughness": row["toughness"], "creature": row["creature"],
                         "_world": True},
                        cards, rng,
                    )
                    combat.engage(sim, foe)
            else:
                story.queue(sim, GENERIC.format(dest=title))
                info["encounter"] = {"name": "", "hostile": False}
            info["notes"].append("Algo acontece no caminho.")
    db.set_sim_state(conn, adventure_id, sim)
    return info
