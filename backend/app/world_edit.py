"""Mexer numa seção do mundo de uma aventura com as regras do editor de mundo.

O mundo de uma aventura é `sim["world"]`: listas de linhas com nome (itens,
lojas, encontros), objetos de ajuste (`death`, `survival`, `level_progression`)
e textos (`narrator`, `climate`). O assistente da partida (`save_assist`) e os
mods (`mods`) mudam uma seção por vez e conferem o resultado aqui, com o mesmo
validador que o editor de mundo usa ao salvar (`sim.world.validate`).

Chave dentro de um objeto se escreve como caminho com pontos: `respawn.local`.
"""

from __future__ import annotations

import copy
from typing import Any

TEXT_SECTIONS = ("narrator", "summary_focus", "ask_narrator_prompt", "quest_guidance",
                 "climate", "scarcity", "default_mode", "start_view")
# Listas de linhas que não estão em `world._LIST_SECTIONS`.
_LIST_EXTRA = ("game_modes", "relationship_stages", "faction_stages", "voices", "image_loras")
MAX_PATH_DEPTH = 6
MAX_KEY_CHARS = 60


def sections() -> tuple[str, ...]:
    """Seções que a aventura guarda em `sim["world"]`."""
    from app.sim import world
    return world._TABLE_KEYS + world._RUNTIME_KEYS


def shape(section: Any) -> str:
    """'list', 'dict' ou 'text'; '' para o que não é seção do mundo da aventura."""
    from app.sim import world
    if not isinstance(section, str) or section not in sections():
        return ""
    if section in world._LIST_SECTIONS or section in _LIST_EXTRA:
        return "list"
    return "text" if section in TEXT_SECTIONS else "dict"


def row_key(section: str) -> str:
    """Campo que identifica a linha de uma seção de lista."""
    return "id" if section == "game_modes" else "name"


def find_row(rows: Any, key: str, name: Any) -> int:
    from app.sim.state import fold
    want = fold(str(name or ""))
    for index, row in enumerate(rows if isinstance(rows, list) else []):
        if isinstance(row, dict) and want and fold(str(row.get(key) or "")) == want:
            return index
    return -1


def check(section: str, value: Any, world_now: dict | None = None) -> tuple[Any, list[str]]:
    """(valor como o mundo guarda, erros) da seção com este valor.

    Texto volta limpo (espaços e limite) como na instalação do mundo; lista e
    objeto voltam como vieram, só conferidos.
    """
    from app.sim import world
    probe = {section: copy.deepcopy(value)}
    if section in ("game_modes", "default_mode") and isinstance(world_now, dict):
        # O modo inicial e a lista de modos se conferem um contra o outro.
        other = "default_mode" if section == "game_modes" else "game_modes"
        if other in world_now:
            probe[other] = copy.deepcopy(world_now[other])
    clean, errors, _warnings = world.validate(probe)
    if section in TEXT_SECTIONS and not errors and isinstance(clean.get(section), str):
        return clean[section], []
    return value, errors


# --- caminho de chave dentro de um objeto --------------------------------------

def split_path(path: Any) -> list[str]:
    """'respawn.local' -> ['respawn', 'local']. ValueError se o caminho não serve."""
    if not isinstance(path, str) or not path.strip():
        raise ValueError("o caminho da chave precisa ser texto")
    parts = [part.strip() for part in path.strip().split(".")]
    if len(parts) > MAX_PATH_DEPTH or any(not part or len(part) > MAX_KEY_CHARS for part in parts):
        raise ValueError(f"caminho de chave inválido: {path}")
    return parts


def get_path(root: Any, parts: list[str]) -> tuple[bool, Any]:
    """(existe?, valor) do caminho."""
    node = root
    for part in parts:
        if not isinstance(node, dict) or part not in node:
            return False, None
        node = node[part]
    return True, node


def existing_depth(root: Any, parts: list[str]) -> int:
    """Quantos segmentos do começo do caminho já existem como objeto."""
    node, depth = root, 0
    for part in parts[:-1]:
        if not isinstance(node, dict) or not isinstance(node.get(part), dict):
            break
        node, depth = node[part], depth + 1
    return depth


def set_path(root: dict, parts: list[str], value: Any) -> None:
    """Grava no caminho, criando os objetos do meio. ValueError se passa por um valor."""
    node = root
    for part in parts[:-1]:
        if part not in node:
            node[part] = {}
        if not isinstance(node[part], dict):
            raise ValueError(f"{part} não é um objeto: não dá para gravar dentro dele")
        node = node[part]
    node[parts[-1]] = value


def del_path(root: dict, parts: list[str], keep: int | None = None) -> bool:
    """Apaga a chave. Com `keep`, apaga também os objetos do meio que ficaram vazios,
    até sobrar os `keep` primeiros segmentos (os que já existiam antes)."""
    chain = [root]
    for part in parts[:-1]:
        node = chain[-1].get(part) if isinstance(chain[-1], dict) else None
        if not isinstance(node, dict):
            return False
        chain.append(node)
    if parts[-1] not in chain[-1]:
        return False
    del chain[-1][parts[-1]]
    if keep is not None:
        for depth in range(len(parts) - 1, keep, -1):
            if chain[depth]:
                break
            del chain[depth - 1][parts[depth - 1]]
    return True
