"""Configuração do mundo: padrões do motor por baixo do JSON do cenário.

Única porta de configuração das frentes do motor de mundo. Cada frente lê sua
seção com `section(sim, nome)`; o JSON do cenário fica copiado em
`sim_state["world"]` quando a aventura nasce.
"""

from __future__ import annotations


def raw(sim: dict | None) -> dict:
    world = (sim or {}).get("world")
    return world if isinstance(world, dict) else {}


def section(sim: dict | None, name: str):
    """A seção crua do mundo, ou None. Quem lê aplica os próprios padrões."""
    return raw(sim).get(name)
