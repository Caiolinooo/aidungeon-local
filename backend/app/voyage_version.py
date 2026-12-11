"""Versão do motor de um documento de mundo V38 e leitura de mundos antigos.

O contrato público conferido é a Creator API 1.5.0-preview: o formato atual é
o V38 revisão 4 (`heroesVersion` 38, `compatibilityRevision` 4, o esquema
`EngineVersion`). O documento traz os dois marcadores; a resposta de leitura
pode trazer também `data.savedVersion`, a versão gravada no servidor, que pode
ser mais antiga que o rascunho devolvido.

- Atual: lido como está.
- Mais antigo: o guia só descreve uma diferença, as listas no topo de
  `initialGameState` que viraram componentes (`OLD_LISTS`). `upgrade` passa
  cada lista para o armazém de entidades, só em memória.
- Mais novo ou sem versão: importado assim mesmo, com aviso. O que o leitor
  não reconhece continua no documento guardado.

Onde os marcadores ficam dentro do documento não está escrito no contrato:
são aceitos em `initialGameState`, em `world` e num objeto `engineVersion`.
"""
from __future__ import annotations

CONTRACT = "1.5.0-preview"
CURRENT = (38, 4)
MARKERS = ("heroesVersion", "compatibilityRevision")

# Lista antiga no topo de initialGameState -> componente que a substituiu.
OLD_LISTS = {
    "parties": "Party", "characters": "PlayerCharacter", "realms": "Realm", "regions": "Region",
    "locations": "Location", "unassignedAreas": "Area", "factions": "Faction", "npcs": "NPC",
    "worldLore": "WorldLore", "itemTypes": "ItemDefinition", "npcTypes": "NPCType",
    "resourceSettings": "Resource", "skills": "Skill", "abilities": "Ability",
    "storyStarts": "StoryStart", "gameModes": "GameMode", "traits": "Trait",
    "traitCategories": "TraitCategory", "premadeCharacters": "PremadeCharacter", "quests": "Quest",
    "arcs": "Arc", "questTriggers": "QuestTrigger", "triggerDefinitions": "TriggerDefinition",
    "narrativeEvents": "NarrativeEvent", "worldVoices": "WorldVoice",
}
# Componentes que o servidor mantém: não são conteúdo do autor.
SERVER_MANAGED = ("Party", "PlayerCharacter")


def _int(value) -> int | None:
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _pair(holder) -> tuple[int | None, int | None]:
    if not isinstance(holder, dict):
        return None, None
    return _int(holder.get(MARKERS[0])), _int(holder.get(MARKERS[1]))


def _nodes(raw) -> tuple[dict, dict, dict]:
    """(envelope de leitura, world, initialGameState) de qualquer embrulho aceito."""
    data = raw.get("data") if isinstance(raw, dict) and isinstance(raw.get("data"), dict) else {}
    node = data if "world" in data else raw if isinstance(raw, dict) else {}
    world = node.get("world") if isinstance(node.get("world"), dict) else node
    state = world.get("initialGameState") if isinstance(world.get("initialGameState"), dict) else \
        world if "entities" in world else {}
    return data, world, state


def read(raw) -> dict:
    """{major, revision, label, status, saved} do documento.

    `saved` é o rótulo de `data.savedVersion` quando difere do rascunho.
    """
    data, world, state = _nodes(raw)
    major = revision = None
    for holder in (state, world, state.get("engineVersion"), world.get("engineVersion")):
        major, revision = _pair(holder)
        if major is not None:
            break
    saved_major, saved_revision = _pair(data.get("savedVersion"))
    saved = label(saved_major, saved_revision)
    if major is None and saved_major is not None:
        major, revision, saved = saved_major, saved_revision, ""
    out = {"major": major, "revision": revision, "label": label(major, revision),
           "status": status(major, revision)}
    if saved and saved != out["label"]:
        out["saved"] = saved
    return out


def label(major, revision=None) -> str:
    if major is None:
        return ""
    return f"{major}.{revision}" if revision is not None else str(major)


def status(major, revision) -> str:
    """current, older, newer ou unknown (sem marcador, ou sem a revisão do V38)."""
    if major is None:
        return "unknown"
    if major != CURRENT[0]:
        return "older" if major < CURRENT[0] else "newer"
    if revision is None:
        return "unknown"
    return "current" if revision == CURRENT[1] else "older" if revision < CURRENT[1] else "newer"


def stamp(state: dict) -> None:
    """Declara no documento a versão que este exportador escreve."""
    state[MARKERS[0]], state[MARKERS[1]] = CURRENT


def upgrade(state: dict) -> tuple[dict, dict[str, tuple[str, int]]]:
    """Passa as listas antigas para `entities`. Devolve (estado novo, {lista: (componente, n)}).

    Uma lista pode vir como array de registros ou como objeto {chave: registro};
    a chave (ou o `id` do registro) vira o id da entidade, para as referências
    do próprio documento continuarem valendo. Não mexe em `state`.
    """
    entities = state.get("entities")
    entities = dict(entities) if isinstance(entities, dict) else {}
    orders = [e["components"]["Order"].get("order") for e in entities.values()
              if isinstance(e, dict) and isinstance(e.get("components"), dict)
              and isinstance(e["components"].get("Order"), dict)]
    position = max([o for o in orders if type(o) in (int, float)], default=-1) + 1
    out = dict(state)
    found: dict[str, tuple[str, int]] = {}
    for name, kind in OLD_LISTS.items():
        rows = state.get(name)
        if isinstance(rows, dict):
            pairs = list(rows.items())
        elif isinstance(rows, list):
            pairs = [(row.get("id") if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"]
                      else f"{name}-{index + 1}", row) for index, row in enumerate(rows)]
        else:
            continue
        if not pairs or not all(isinstance(row, dict) for _key, row in pairs):
            continue  # não é uma lista de registros: fica onde está
        for key, row in pairs:
            ident = str(key)
            if ident in entities:
                ident = f"{name}-{ident}"
            while ident in entities:
                ident += "-2"
            entities[ident] = {"id": ident, "components": {kind: row, "Order": {"order": position}}}
            position += 1
        del out[name]
        found[name] = (kind, len(pairs))
    if found:
        out["entities"] = entities
    return out, found


def warnings(info: dict, converted: dict[str, tuple[str, int]]) -> list[str]:
    """Avisos da importação sobre a versão. Nunca é motivo para recusar."""
    current = label(*CURRENT)
    out = []
    lists = ", ".join(f"{name} → {kind} ({n})" for name, (kind, n) in converted.items())
    if info["status"] == "older":
        out.append(f"Mundo do motor {info['label']}, mais antigo que o {current}: foi lido no formato atual. "
                   "O arquivo guardado continua como veio.")
        if lists:
            out.append(f"Listas do formato antigo viraram registros: {lists}.")
    elif info["status"] == "newer":
        out.append(f"Mundo do motor {info['label']}, mais novo que o {current} conferido aqui: foi importado "
                   "assim mesmo. O que não foi reconhecido fica só no arquivo guardado.")
    elif info["status"] == "unknown":
        missing = "a revisão (compatibilityRevision)" if info["major"] is not None \
            else "a versão do motor (heroesVersion e compatibilityRevision)"
        out.append(f"O arquivo não declara {missing}: foi lido como {current}.")
    if lists and info["status"] != "older":
        out.append(f"Listas do formato antigo num documento que não é antigo (o Voyage recusa): {lists}. "
                   "Foram lidas assim mesmo.")
    if info.get("saved"):
        out.append(f"No servidor de origem o mundo está gravado na versão {info['saved']}; "
                   f"o rascunho baixado veio na {info['label']}.")
    return out
