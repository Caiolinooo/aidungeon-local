"""Estado simulado da aventura: actors, inimigos e o gancho do Modo Vida."""

from __future__ import annotations

import copy
import unicodedata

_ABILITY_ORDER = ("str", "dex", "con", "int", "wis", "cha")


def empty() -> dict:
    return {
        "v": 1,
        "pack": "",
        "actors": {},
        "foes": {},
        "life": None,
        "rng": None,
        "quests": [],
        "triggers": [],
    }


def load(adventure: dict) -> dict:
    """`sim_state` da aventura por cima de `empty()`. Chaves desconhecidas permanecem."""
    base = empty()
    raw = (adventure or {}).get("sim_state")
    if not isinstance(raw, dict):
        return base
    for key, value in raw.items():
        base[key] = value
    if not isinstance(base.get("actors"), dict):
        base["actors"] = {}
    if not isinstance(base.get("foes"), dict):
        base["foes"] = {}
    if not isinstance(base.get("pack"), str):
        base["pack"] = ""
    if not isinstance(base.get("quests"), list):
        base["quests"] = []
    if not isinstance(base.get("triggers"), list):
        base["triggers"] = []
    if base.get("rng") is not None and not isinstance(base.get("rng"), dict):
        base["rng"] = None
    return base


def fold(text: str) -> str:
    """Minúsculas sem acento. Mesma regra de `stats._fold` (privado lá)."""
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def actor_key(user: str) -> str:
    return user or "_solo"


def snapshot(state: dict) -> dict:
    return copy.deepcopy(state)


def _actor_line(actor: dict, currency: str, sim: dict | None = None, pack: dict | None = None) -> str:
    from app.sim import gear, progress, traits
    name = (actor.get("name") or "Jogador").strip() or "Jogador"
    bits: list[str] = []
    if actor.get("hp") is not None and actor.get("hp_max") is not None:
        bits.append(f"PV {actor['hp']}/{actor['hp_max']}")
    armor = gear.armor_class(actor)
    if armor is not None:
        bits.append(f"CA {armor}")
    bits.append(progress.narrator_line(actor))
    resources = actor.get("resources") if isinstance(actor.get("resources"), dict) else {}
    if resources.get("gold") is not None:
        bits.append(f"{currency} {int(resources.get('gold') or 0)}")
    extra = gear.resource_line(sim, actor)
    if extra:
        bits.append(extra)
    line = f"{name}: " + ", ".join(bits) + "."
    from app.sim import world
    names = world.attribute_names(sim)
    abilities = actor.get("abilities") if isinstance(actor.get("abilities"), dict) else {}
    if names and abilities:
        line += " Atributos: " + ", ".join(
            f"{(names.get(key) or {}).get('name') or key.upper()} {value}"
            for key, value in abilities.items()
        ) + "."
    inventory = actor.get("inventory") if isinstance(actor.get("inventory"), list) else []
    if inventory:
        items = ", ".join(
            f"{row.get('name')}×{int(row.get('qty') or 1)}" + (" (equipado)" if row.get("equipped") else "")
            for row in inventory if isinstance(row, dict) and row.get("name")
        )
        if items:
            line += f" Inventário: {items}."
    traits_line = traits.narrator_line(sim, actor, pack)
    if traits_line:
        line += " " + traits_line
    from app.sim import vitality
    line += vitality.narrator_condition(actor)
    san = resources.get("san")
    if san is not None:
        line += f" SAN {int(san)}."
    return line


def render_parts(adventure: dict, conn, actions: list[dict]) -> tuple[str, str]:
    """(bloco do motor, bloco de vida) para o <lore>; cada um vazio quando não se aplica.

    O motor ("[Estado simulado]", actors, inimigos) só existe com pacote. A vida
    ("[Vida]": dia, corpo do jogador, quem está aqui, boatos) vale com o mundo vivo
    ligado, com ou sem pacote.
    """
    state = load(adventure)
    from app.sim import life as life_mod
    life_on = life_mod.world_on(state)
    pack_id = state.get("pack") or ""
    if not pack_id and not life_on:
        return "", ""
    lines: list[str] = []
    if pack_id:
        from app.sim import packs
        pack = packs.load_pack(pack_id)
        currency = (pack or {}).get("currency") or "Ouro"
        lines.append("[Estado simulado]")
        actors = state.get("actors") if isinstance(state.get("actors"), dict) else {}
        for actor in actors.values():
            if isinstance(actor, dict):
                lines.append(_actor_line(actor, currency, state, pack))
        foes = state.get("foes") if isinstance(state.get("foes"), dict) else {}
        alive = [foe for foe in foes.values() if isinstance(foe, dict) and not foe.get("dead")]
        if alive:
            from app.sim import combat
            bits = ", ".join(combat.foe_label(foe) for foe in alive)
            lines.append(f"Inimigos: {bits}.")
            fighting = [foe.get("name") for _key, foe in combat.active_foes(state)]
            if fighting:
                lines.append("Em combate agora: " + ", ".join(str(name) for name in fighting) + ".")
            from app.sim import creatures
            kinds = creatures.narrator_line(state)
            if kinds:
                lines.append(kinds)
    from app.sim import party
    group = party.narrator_line(state)
    if group:
        lines.append(group)
    life_lines: list[str] = []
    if life_on:
        from app.sim import life_narration
        try:
            life_lines = life_narration.lines(conn, adventure, state, actions)
        except Exception:  # noqa: BLE001 — o bloco de vida nunca derruba o prompt
            import logging
            logging.getLogger(__name__).warning("render: bloco de vida falhou", exc_info=True)
    return "\n".join(lines), "\n".join(life_lines)


def render_block(adventure: dict, conn, actions: list[dict]) -> str:
    """Texto pt-BR para o <lore>: motor (só com pacote) e vida (com o mundo vivo). Vazio sem os dois."""
    return "\n".join(part for part in render_parts(adventure, conn, actions) if part)


def render_world(adventure: dict) -> str:
    """Arcos, eventos, facções e modo para o <lore>. Vazio sem mundo."""
    from app.sim import gear, realms, society, story, world
    loaded = load(adventure)
    parts = [
        world.narrator_block(loaded), story.world_block(loaded), society.factions_block(loaded),
        gear.narrator_block(loaded), realms.narrator_line(loaded),
    ]
    return "\n".join(part for part in parts if part)


def abilities_of(raw: dict | None) -> dict:
    """As seis habilidades d20, na ordem do pack, sem extras."""
    source = raw if isinstance(raw, dict) else {}
    return {key: source[key] for key in _ABILITY_ORDER if key in source}
