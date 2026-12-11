"""Nomes e descrição das seções do JSON de mundo, para as telas do Studio."""

from __future__ import annotations

# Rótulo curto de cada seção, na língua de quem edita.
LABELS = {
    "narrator": "Instruções ao narrador",
    "summary_focus": "Foco do resumo",
    "success_levels": "Níveis de sucesso",
    "relationship_stages": "Estágios de relação",
    "faction_stages": "Estágios de facção",
    "skill_settings": "Perícias",
    "game_modes": "Modos de jogo",
    "default_mode": "Modo padrão",
    "level_progression": "Progressão de nível",
    "items": "Itens",
    "item_settings": "Regras de itens",
    "resources": "Recursos",
    "traits": "Traços",
    "powers": "Poderes",
    "trait_categories": "Categorias de traço",
    "location_settings": "Regras de locais",
    "encounters": "Encontros",
    "death": "Morte",
    "end_game": "Fim de jogo",
    "premade_characters": "Personagens prontos",
    "character_creation": "Criação de personagem",
    "power_learning": "Aprendizado de poderes",
    "npc_types": "Tipos de NPC",
    "regions": "Regiões",
    "realms": "Reinos",
    "attribute_names": "Nomes dos atributos",
    "shops": "Lojas",
    "image_loras": "Estilos de imagem",
    "climate": "Clima",
    "survival": "Sobrevivência",
    "life": "Vida dos NPCs",
    "scarcity": "Fartura de comida",
    "ai_tasks": "Instruções por tarefa da IA",
    "factions": "Facções",
    "arcs": "Arcos",
    "events": "Eventos",
    "quests": "Missões",
    "triggers": "Gatilhos",
    "flags": "Marcas",
    "rules": "Regras",
    "map": "Mapa",
    "mods": "Mods",
}


def label(key: str) -> str:
    return LABELS.get(key) or key.replace("_", " ").capitalize()
