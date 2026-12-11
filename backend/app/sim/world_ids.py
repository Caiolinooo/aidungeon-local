"""Identidade e forma do JSON de mundo: id estável por registro, referências
por id, versão do formato, corte nos limites e ETag.

Cada linha das seções em `ID_SECTIONS` carrega `voyage_id`: num mundo
importado é o id da entidade V38; num mundo nativo é gerado ao salvar (8
caracteres). Cards guardam o mesmo id em `sheet.voyage_id`.

Referências guardam o id ao lado do nome (`item_id`, `from_id`, `trait_ids`…).
O id manda: `sync_refs` reescreve o nome quando o registro citado foi
renomeado, e troca o id quando o autor apontou a referência para outro nome.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import secrets
import string

from app.sim.state import fold

ID_KEY = "voyage_id"
FORMAT_VERSION = 2
# Seções em lista cujas linhas têm id estável.
ID_SECTIONS = (
    "items", "resources", "traits", "powers", "trait_categories", "encounters",
    "premade_characters", "npc_types", "regions", "realms", "shops", "factions",
    "arcs", "events", "quests", "triggers", "game_modes", "voices",
)
_ALPHABET = string.ascii_letters + string.digits
_VALID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
# Limites de lista que validate() não tira de _LIST_SECTIONS.
_EXTRA_CAPS = {"factions": 20, "arcs": 12, "events": 40, "quests": 60, "triggers": 120,
               "game_modes": 8, "voices": 40, "relationship_stages": 12, "faction_stages": 12}
_ROW_ERROR = re.compile(r"^([a-z_]+(?:\.[a-z_]+)?)\[(\d+)\]")
_SECTION_ERROR = re.compile(r"^([a-z_]+)[.:\[]")


def new_id(taken: set[str]) -> str:
    while True:
        candidate = "".join(secrets.choice(_ALPHABET) for _ in range(8))
        if candidate not in taken:
            taken.add(candidate)
            return candidate


# --- cards -------------------------------------------------------------------

def _sheet(card: dict) -> dict:
    sheet = card.get("sheet") if isinstance(card, dict) else None
    if isinstance(sheet, str) and sheet.strip():
        try:
            sheet = json.loads(sheet)
        except ValueError:
            return {}
    return sheet if isinstance(sheet, dict) else {}


def card_id(card: dict) -> str:
    value = _sheet(card).get(ID_KEY)
    return value if isinstance(value, str) else ""


def ensure_card_ids(cards: list, taken: set[str] | None = None) -> int:
    """Dá `sheet.voyage_id` a cada card que ainda não tem. Muda a lista."""
    taken = taken if taken is not None else set()
    taken.update(card_id(card) for card in cards if isinstance(card, dict))
    seen: set[str] = set()
    changed = 0
    for card in cards:
        if not isinstance(card, dict):
            continue
        current = card_id(card)
        if current and _VALID.match(current) and current not in seen:
            seen.add(current)
            continue
        sheet = dict(_sheet(card))
        sheet[ID_KEY] = new_id(taken)
        seen.add(sheet[ID_KEY])
        card["sheet"] = json.dumps(sheet, ensure_ascii=False) if isinstance(card.get("sheet"), str) else sheet
        changed += 1
    return changed


# --- linhas do mundo ---------------------------------------------------------

def _rows(config: dict, section: str) -> list[dict]:
    rows = config.get(section)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def ensure_ids(config: dict, cards: list | None = None) -> int:
    """Dá `voyage_id` a cada linha sem id, único no mundo inteiro. Muda `config`."""
    if not isinstance(config, dict):
        return 0
    taken = {card_id(card) for card in cards or [] if isinstance(card, dict)}
    for section in ID_SECTIONS:
        taken.update(row[ID_KEY] for row in _rows(config, section) if isinstance(row.get(ID_KEY), str))
    seen: set[str] = set()
    changed = 0
    for section in ID_SECTIONS:
        for row in _rows(config, section):
            current = row.get(ID_KEY)
            if isinstance(current, str) and _VALID.match(current) and (section, current) not in seen:
                seen.add((section, current))
                continue
            row[ID_KEY] = new_id(taken)
            seen.add((section, row[ID_KEY]))
            changed += 1
    for card in cards or []:
        for area in _sheet(card).get("areas") or [] if isinstance(card, dict) else []:
            if isinstance(area, dict) and not isinstance(area.get(ID_KEY), str):
                area[ID_KEY] = new_id(taken)
    return changed


def _label(row: dict) -> str:
    for key in ("title", "name", "label"):
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split()).casefold()
    return ""


def inherit_ids(config: dict, old_config: dict | None) -> int:
    """Linha que chegou sem id herda o da linha salva que ela continua sendo.

    Um editor que não devolve os ids (o editor visual salva o que tem na tela, um
    JSON colado de fora) não pode trocar a identidade do mundo a cada gravação: a
    linha igual à salva, ou a única com o mesmo nome, fica com o id que já tinha.
    """
    if not isinstance(config, dict) or not isinstance(old_config, dict):
        return 0
    changed = 0
    for section in ID_SECTIONS:
        rows = _rows(config, section)
        old_rows = [row for row in _rows(old_config, section)
                    if isinstance(row.get(ID_KEY), str) and _VALID.match(row[ID_KEY])]
        if not rows or not old_rows:
            continue
        used = {row[ID_KEY] for row in rows if isinstance(row.get(ID_KEY), str)}
        free = [row for row in old_rows if row[ID_KEY] not in used]

        def bare(row: dict) -> str:
            return json.dumps({k: v for k, v in row.items() if k != ID_KEY}, sort_keys=True, ensure_ascii=False)

        for row in rows:
            if isinstance(row.get(ID_KEY), str) and _VALID.match(row[ID_KEY]):
                continue
            same = bare(row)
            match = next((old for old in free if bare(old) == same), None)
            if match is None and _label(row):
                named = [old for old in free if _label(old) == _label(row)]
                pending = [other for other in rows if other is not row and _label(other) == _label(row)
                           and not isinstance(other.get(ID_KEY), str)]
                match = named[0] if len(named) == 1 and not pending else None
            if match is not None:
                row[ID_KEY] = match[ID_KEY]
                free.remove(match)
                changed += 1
    return changed


# --- versão do formato ---------------------------------------------------------

def migrate(config) -> tuple[dict, list[str]]:
    """(mundo no formato atual, o que mudou). Não mexe no original."""
    from app.sim import world
    if not isinstance(config, dict) or not config:
        return (config if isinstance(config, dict) else {}), []
    version = config.get("format_version")
    version = version if type(version) is int else 1
    if version >= FORMAT_VERSION:
        return config, []
    out = copy.deepcopy(config)
    notes = []
    # v1 -> v2: chave que o motor não conhece vai para `_unknown` em vez de
    # ficar solta (e some em instalar ou importar); linhas ganham id ao salvar.
    stray = [key for key in out if key not in world.KNOWN_KEYS]
    if stray:
        bag = out.get("_unknown") if isinstance(out.get("_unknown"), dict) else {}
        for key in stray:
            bag[key] = out.pop(key)
        out["_unknown"] = bag
        notes.append("Chaves que o motor não conhece foram guardadas em _unknown: " + ", ".join(sorted(stray)) + ".")
    out["format_version"] = FORMAT_VERSION
    notes.insert(0, f"Mundo no formato {version}: atualizado para o formato {FORMAT_VERSION}.")
    return out, notes


def canonical(config) -> str:
    return json.dumps(config if isinstance(config, dict) else {}, ensure_ascii=False,
                      sort_keys=True, separators=(",", ":"))


def etag(config) -> str:
    return hashlib.sha256(canonical(config).encode("utf-8")).hexdigest()


# --- corte nos limites -----------------------------------------------------------

def caps() -> dict[str, int]:
    from app.sim import world
    return {**{key: spec[2] for key, spec in world._LIST_SECTIONS.items()}, **_EXTRA_CAPS}


def fit_lists(config: dict) -> tuple[dict, list[str]]:
    """Corta listas nos limites e tira as linhas (ou seções) que não validam.

    Um aviso por seção. O que sobra de erro depois disso é erro de verdade.
    """
    from app.sim import world
    config = dict(config)
    warnings: list[str] = []
    for key, cap in caps().items():
        rows = config.get(key)
        if isinstance(rows, list) and len(rows) > cap:
            warnings.append(f"{key}: {len(rows)} no arquivo, só os {cap} primeiros entram.")
            config[key] = rows[:cap]
    links = (config.get("map") or {}).get("links") if isinstance(config.get("map"), dict) else None
    if isinstance(links, list) and len(links) > 200:
        warnings.append(f"map.links: {len(links)} rotas, só as 200 primeiras entram.")
        config["map"] = {**config["map"], "links": links[:200]}
    for _ in range(6):
        errors = world.validate(config)[1]
        bad_rows: dict[str, dict[int, str]] = {}
        bad_sections: dict[str, str] = {}
        for error in errors:
            row = _ROW_ERROR.match(error)
            if row and _section(config, row.group(1)) is not None:
                bad_rows.setdefault(row.group(1), {})[int(row.group(2))] = error
                continue
            section = _SECTION_ERROR.match(error)
            if section and section.group(1) in config:
                bad_sections.setdefault(section.group(1), error)
        if not bad_rows and not bad_sections:
            break
        for path, hits in bad_rows.items():
            rows = _section(config, path)
            kept = [row for index, row in enumerate(rows) if index not in hits]
            _set_section(config, path, kept)
            first = hits[min(hits)]
            warnings.append(f"{path}: {len(hits)} registro(s) com erro ficaram de fora ({first.split(': ', 1)[-1]}).")
        for key, error in bad_sections.items():
            if key in bad_rows:
                continue
            config.pop(key, None)
            warnings.append(f"{key}: a seção ficou de fora ({error.split(': ', 1)[-1]}).")
    return config, warnings


def _section(config: dict, path: str):
    node = config
    for part in path.split("."):
        node = node.get(part) if isinstance(node, dict) else None
    return node if isinstance(node, list) else None


def _set_section(config: dict, path: str, rows: list) -> None:
    head, _, tail = path.partition(".")
    if tail:
        config[head] = {**config[head], tail: rows}
    else:
        config[head] = rows


# --- referências -------------------------------------------------------------------

class _Target:
    """Registros que podem ser citados: por id e por nome dobrado."""

    def __init__(self, pairs, old_pairs=None):
        self.by_id: dict[str, str] = {}
        self.by_name: dict[str, str] = {}
        for ident, name in pairs:
            if ident:
                self.by_id.setdefault(ident, name)
            if name:
                self.by_name.setdefault(fold(name), ident)
        self.old = {ident: name for ident, name in old_pairs or [] if ident}

    def resolve(self, name, ident) -> tuple[str, str]:
        name = name if isinstance(name, str) else ""
        ident = ident if isinstance(ident, str) else ""
        current = self.by_id.get(ident) if ident else None
        if current is None:
            # Sem id (ou registro apagado): o nome acha o registro, se existir.
            found = self.by_name.get(fold(name)) if name else None
            return name, (found or "") if found is not None else ident
        if fold(name) == fold(current):
            return name, ident
        before = self.old.get(ident)
        if before is not None and fold(before) == fold(current) and name:
            # O registro não foi renomeado neste save: quem mudou foi a referência.
            found = self.by_name.get(fold(name))
            return name, found or ""
        return current, ident


def _config_pairs(config, section: str, name_key: str = "name"):
    return [(row.get(ID_KEY) or "", row.get(name_key) or "") for row in _rows(config or {}, section)]


def _card_pairs(cards, kind: str):
    return [(card_id(card), card.get("title") or "") for card in cards or []
            if isinstance(card, dict) and (card.get("type") or "") == kind]


def sync_refs(config: dict, cards: list | None = None, old_config: dict | None = None,
              old_cards: list | None = None) -> int:
    """Acerta nome e id de cada referência. Muda `config`; devolve quantas mudaram.

    `old_*` é o que estava gravado antes: diz se o registro citado foi
    renomeado (o nome da referência acompanha) ou se o autor trocou o nome
    da referência (o id acompanha).
    """
    if not isinstance(config, dict):
        return 0
    targets = {
        "item": _Target(_config_pairs(config, "items"), _config_pairs(old_config, "items")),
        "trait": _Target(_config_pairs(config, "traits"), _config_pairs(old_config, "traits")),
        "power": _Target(_config_pairs(config, "powers"), _config_pairs(old_config, "powers")),
        "npc": _Target(_card_pairs(cards, "character"), _card_pairs(old_cards, "character")),
        "location": _Target(_card_pairs(cards, "location"), _card_pairs(old_cards, "location")),
    }
    changed = 0

    def one(holder, name_key: str, id_key: str, kind: str) -> None:
        nonlocal changed
        if not isinstance(holder, dict) or not (holder.get(name_key) or holder.get(id_key)):
            return
        name, ident = targets[kind].resolve(holder.get(name_key), holder.get(id_key))
        if name != (holder.get(name_key) or ""):
            holder[name_key] = name
            changed += 1
        if ident != (holder.get(id_key) or ""):
            changed += 1
            if ident:
                holder[id_key] = ident
            else:
                holder.pop(id_key, None)

    def many(holder, names_key: str, ids_key: str, kind: str) -> None:
        nonlocal changed
        names = holder.get(names_key) if isinstance(holder, dict) else None
        if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
            return
        ids = holder.get(ids_key)
        if not isinstance(ids, list) or len(ids) != len(names):
            ids = [""] * len(names)  # o autor mexeu na lista: cada nome acha o seu registro
        pairs = [targets[kind].resolve(name, ident) for name, ident in zip(names, ids)]
        new_names, new_ids = [p[0] for p in pairs], [p[1] for p in pairs]
        if new_names != names:
            holder[names_key] = new_names
            changed += 1
        if any(new_ids) and new_ids != holder.get(ids_key):
            holder[ids_key] = new_ids
            changed += 1
        elif not any(new_ids) and ids_key in holder:
            del holder[ids_key]
            changed += 1

    for trigger in _rows(config, "triggers"):
        for clause in trigger.get("when") if isinstance(trigger.get("when"), list) else []:
            if isinstance(clause, dict) and clause.get("fact") == "item":
                one(clause, "name", "item_id", "item")
            elif isinstance(clause, dict) and clause.get("fact") == "party" and clause.get("card_id"):
                one(clause, "name", "card_id", "npc")
        for effect in trigger.get("apply") if isinstance(trigger.get("apply"), list) else []:
            if isinstance(effect, dict) and effect.get("type") == "item":
                one(effect, "name", "item_id", "item")
            elif isinstance(effect, dict) and effect.get("type") in ("party_add", "party_remove") \
                    and effect.get("card_id"):
                one(effect, "name", "card_id", "npc")
    for quest in _rows(config, "quests"):
        if isinstance(quest.get("delivery"), dict):
            one(quest["delivery"], "item", "item_id", "item")
            one(quest["delivery"], "npc", "npc_id", "npc")
    holders = [*_rows(config, "premade_characters"), *_rows(config, "traits")]
    settings = config.get("item_settings")
    if isinstance(settings, dict):
        holders.append({"items": settings.get("starting_items")})
    setups = config.get("start_setups")
    for setup in setups.values() if isinstance(setups, dict) else []:
        if isinstance(setup, dict):
            holders.append(setup)
            one(setup, "location", "location_id", "location")
    for holder in holders:
        for item in holder.get("items") if isinstance(holder.get("items"), list) else []:
            one(item, "name", "id", "item")
    for premade in _rows(config, "premade_characters"):
        many(premade, "traits", "trait_ids", "trait")
    for trait in _rows(config, "traits"):
        many(trait, "powers", "power_ids", "power")
    for faction in _rows(config, "factions"):
        many(faction, "members", "member_ids", "npc")
    plan = config.get("map")
    if isinstance(plan, dict):
        one(plan, "start", "start_id", "location")
        for link in plan.get("links") if isinstance(plan.get("links"), list) else []:
            one(link, "from", "from_id", "location")
            one(link, "to", "to_id", "location")
    return changed


def prepare_save(config: dict, cards: list | None = None, old_config: dict | None = None,
                 old_cards: list | None = None) -> dict:
    """O que vai para o banco: formato atual, ids em toda linha, referências certas."""
    out, _notes = migrate(config)
    out = copy.deepcopy(out) if out is config else out
    if not out:
        return out
    from app.sim import world
    stray = [key for key in out if key not in world.KNOWN_KEYS]
    if stray:
        bag = out.get("_unknown") if isinstance(out.get("_unknown"), dict) else {}
        for key in stray:
            bag[key] = out.pop(key)
        out["_unknown"] = bag
    out["format_version"] = FORMAT_VERSION
    inherit_ids(out, old_config)
    ensure_ids(out, cards)
    sync_refs(out, cards, old_config, old_cards)
    return out


# --- aventura ----------------------------------------------------------------------

def bind(sim: dict, cards: list) -> int:
    """Troca, nos gatilhos já instalados, o id do mundo pelo id do card da aventura."""
    by_world = {card_id(card): str(card["id"]) for card in cards or []
                if isinstance(card, dict) and card.get("id") and card_id(card)}
    if not by_world:
        return 0
    changed = 0
    effects = []
    for trigger in sim.get("triggers") if isinstance(sim.get("triggers"), list) else []:
        if not isinstance(trigger, dict):
            continue
        for clause in trigger.get("when") or []:
            for key in ("card_id", "other_id", "location_id") if isinstance(clause, dict) else ():
                if clause.get(key) in by_world:
                    clause[key] = by_world[clause[key]]
                    changed += 1
        effects.extend(trigger.get("apply") or [])
    for event in (sim.get("events") or {}).values() if isinstance(sim.get("events"), dict) else []:
        effects.extend(event.get("on_complete") or [] if isinstance(event, dict) else [])
    for effect in effects:
        if isinstance(effect, dict) and effect.get("card_id") in by_world:
            effect["card_id"] = by_world[effect["card_id"]]
            changed += 1
    return changed
