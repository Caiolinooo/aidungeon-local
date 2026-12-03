"""Turn a short premise into a draft using the native world format."""
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import assistant
from app.errors import GameError
from app.sim import world


class Entry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=800)


class Blueprint(BaseModel):
    locations: list[Entry] = Field(min_length=2, max_length=6)
    npcs: list[Entry] = Field(min_length=1, max_length=5)
    heroes: list[Entry] = Field(min_length=1, max_length=4)
    equipment: Entry
    faction: Entry
    openings: list[Entry] = Field(min_length=2, max_length=4)


def generate(cfg, title, premise, transport):
    prompt = """Crie um mundo original de RPG em português inspirado na premissa.
Responda em JSON com locations, npcs, heroes e openings (listas de objetos name e
description), equipment e faction (cada qual um objeto name e description).
Crie dois ou três locais vizinhos em ordem de viagem, dois NPCs com objetivos,
dois protagonistas prontos com passados diferentes, um acessório inicial e uma facção.
Use nomes distintos. Cada abertura começa no primeiro local com um dilema diferente.
Deixe a decisão com o jogador."""
    raw = assistant._chat_object(cfg, prompt, f"{title}\n{premise}", max_tokens=2200,
                                 temperature=0.75, transport=transport)
    try:
        draft = Blueprint.model_validate(raw)
    except ValidationError as exc:
        raise GameError(502, "invalid_world_draft", "A IA devolveu um mundo incompleto. Tente novamente.") from exc
    places = [loc.name for loc in draft.locations]
    if len({name.casefold() for name in places}) != len(places):
        raise GameError(502, "invalid_world_draft", "A IA repetiu um local no mapa. Tente novamente.")
    cards = [{"type": kind, "title": entity.name, "entry": entity.description,
              "triggers": [entity.name]}
             for kind, group in (("location", draft.locations), ("character", draft.npcs))
             for entity in group]
    config = {
        "rules": "d20",
        "map": {"start": places[0], "links": [{"from": a, "to": b} for a, b in zip(places, places[1:])]},
        "items": [{**draft.equipment.model_dump(), "category": "accessory", "slot": "acessório", "value": 10}],
        "premade_characters": [{**hero.model_dump(), "items": [draft.equipment.name]} for hero in draft.heroes],
        "factions": [{"id": "faccao-inicial", **draft.faction.model_dump()}],
    }
    _, errors, _ = world.validate(config)
    if errors:
        raise GameError(502, "invalid_world_draft", "; ".join(errors))
    starts = [{"title": entry.name, "text": entry.description} for entry in draft.openings]
    return cards, starts, config
