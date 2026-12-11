"""Esquema do editor visual: campos estruturados de missões, gatilhos e eventos."""

from __future__ import annotations

import copy

import pytest

from app import world_schema
from app.sim import quests, state, world


def _fields(section: str) -> dict:
    return {field["key"]: field for field in world_schema.section(section)["fields"]}


def _sample(field: dict):
    """Um valor que o formulário deixaria o autor pôr neste campo."""
    if field.get("options"):
        return next(option for option in field["options"] if option != "")
    return {"number": 1, "bool": True, "rows": [], "refs": [], "tags": []}.get(field["type"], "x")


def _example(rows_field: dict, variant: dict) -> dict:
    return {rows_field["variant_key"]: variant["value"],
            **{field["key"]: _sample(field) for field in variant["fields"]}}


def test_every_fact_and_effect_of_the_engine_has_a_form():
    when, apply = _fields("triggers")["when"], _fields("triggers")["apply"]
    assert when["type"] == "rows" and when["variant_key"] == "fact" and when["max_rows"] == 12
    assert apply["type"] == "rows" and apply["variant_key"] == "type" and apply["max_rows"] == 8
    # Efeito sem `type` é o de missão: o formulário abre nessa variante.
    assert apply["default_variant"] == "quest"
    assert [row["value"] for row in when["variants"]] == list(quests.FACTS)
    assert [row["value"] for row in apply["variants"]] == list(quests.EFFECT_TYPES)
    for row in when["variants"] + apply["variants"]:
        # Rótulo em português e pelo menos um campo: nada cai no JSON cru.
        assert row["label"] != row["value"] and row["fields"], row["value"]
        assert all(field.get("label") or field["key"] in ("title", "description", "status") for field in row["fields"])


@pytest.mark.parametrize("fact", quests.FACTS)
def test_what_the_condition_form_writes_passes_the_engine(fact):
    when = _fields("triggers")["when"]
    variant = next(row for row in when["variants"] if row["value"] == fact)
    clause = quests._normalize_clause(_example(when, variant))
    # Tudo o que o motor guarda da condição tem campo no formulário.
    assert set(clause) <= {"fact"} | {field["key"] for field in variant["fields"]}


@pytest.mark.parametrize("kind", quests.EFFECT_TYPES)
def test_what_the_effect_form_writes_passes_the_engine(kind):
    apply = _fields("triggers")["apply"]
    variant = next(row for row in apply["variants"] if row["value"] == kind)
    effect = quests.normalize_effect(_example(apply, variant), "q1")
    assert set(effect) <= {"type"} | {field["key"] for field in variant["fields"]}


def test_choices_come_from_the_engine_tables_and_references_name_their_section():
    when = {row["value"]: {f["key"]: f for f in row["fields"]} for row in _fields("triggers")["when"]["variants"]}
    assert when["hp"]["op"]["options"] == ["", *quests.OPS]
    assert when["hp"]["op"]["option_labels"]["gte"] == "a partir de"
    assert when["quest"]["op"]["options"] == ["", "eq", "ne"]
    assert when["quest"]["value"]["options"] == list(quests.STATUSES)
    assert when["quest"]["quest_id"]["ref"] == "quests" and when["faction"]["faction_id"]["ref"] == "factions"
    assert when["npc_state"]["value"]["options"] == list(quests.NPC_STATES)
    # Marca guarda texto, número ou verdadeiro/falso: o campo não vira tudo texto.
    assert when["flag"]["value"]["type"] == "scalar"
    apply = {row["value"]: {f["key"]: f for f in row["fields"]} for row in _fields("triggers")["apply"]["variants"]}
    assert apply["story"]["text"]["max_chars"] == quests.STORY_EFFECT_CHARS
    assert apply["event_start"]["event_id"]["ref"] == "events" and apply["arc_reveal"]["arc_id"]["ref"] == "arcs"
    assert apply["quest_add"]["stages"]["type"] == "rows"
    assert [f["key"] for f in apply["quest_add"]["stages"]["fields"]] == ["title", "description", "done"]


def test_quest_fields_are_structured_instead_of_raw_json():
    quest = _fields("quests")
    assert quest["stages"]["type"] == "rows" and quest["stages"]["max_rows"] == 20
    assert quest["reward"]["type"] == "object"
    reward = {field["key"]: field for field in quest["reward"]["fields"]}
    assert reward["gold"]["type"] == "number"
    assert reward["items"]["type"] == "rows" and reward["items"]["max_rows"] == 8
    assert [f["key"] for f in reward["items"]["fields"]] == ["name", "qty"]
    assert quest["requires"]["type"] == "refs" and quest["requires"]["ref"] == "quests"
    assert quest["requires"]["max_rows"] == 8
    assert quest["arc_id"]["ref"] == "arcs"
    own = quest["triggers"]
    assert own["type"] == "rows" and own["max_rows"] == 12
    inner = {field["key"]: field for field in own["fields"]}
    assert list(inner) == ["when", "apply", "recurring"]
    # As condições e os efeitos de dentro da missão são os mesmos dos gatilhos do mundo.
    triggers = _fields("triggers")
    assert inner["when"]["variants"] == triggers["when"]["variants"]
    assert inner["apply"]["variants"] == triggers["apply"]["variants"]
    assert _fields("events")["on_complete"]["variants"] == triggers["apply"]["variants"]
    # Nenhum campo de missão, gatilho ou evento sobra como JSON cru.
    for key in ("quests", "triggers", "events"):
        assert [f["key"] for f in world_schema.section(key)["fields"] if f["type"] == "json"] == [], key


def test_a_world_written_through_the_forms_validates_and_installs():
    quest = _fields("quests")
    when, apply = _fields("triggers")["when"], _fields("triggers")["apply"]
    clause = lambda fact, **over: {**_example(when, next(r for r in when["variants"] if r["value"] == fact)), **over}
    effect = lambda kind, **over: {**_example(apply, next(r for r in apply["variants"] if r["value"] == kind)), **over}
    config = {
        "quests": [
            {"id": "chave", "title": "Achar a chave", "status": "available",
             "stages": [{"title": "Falar com o ferreiro", "description": "", "done": False}]},
            {"id": "porta", "title": "Abrir a porta", "status": "available",
             "requires": ["chave"],
             "reward": {"gold": 30, "items": [{"name": "Lanterna", "qty": 1}]},
             "triggers": [{"when": [clause("turn", value=3)],
                           "apply": [{"type": "quest", "status": "accepted"}], "recurring": False}]},
        ],
        "triggers": [{"id": "fim", "when": [clause("quest", quest_id="porta", value="completed")],
                      "apply": [effect("xp", amount=50), effect("end_game", result="win")]}],
        "death": {"dying_turns": 2},
    }
    assert {"requires", "reward", "triggers", "stages"} <= set(quest)
    clean, errors, _warnings = world.validate(copy.deepcopy(config))
    assert errors == []
    sim = state.empty()
    world.install(sim, clean)
    door = quests.find_quest(sim, "porta")
    # Falta concluir "chave": a missão não nasce disponível.
    assert door["requires"] == ["chave"] and door["status"] == "planned"
    assert door["reward"] == {"gold": 30, "items": [{"name": "Lanterna", "qty": 1}]}
    assert {row["id"] for row in quests.triggers_of(sim)} >= {"fim"}


def test_death_section_offers_the_rescue_countdown():
    death = {field["key"]: field for field in world_schema.section("death")["fields"]}
    assert death["dying_turns"]["type"] == "number" and death["dying_turns"]["label"]
    assert list(death)[:2] == ["permadeath", "instructions"]


@pytest.mark.parametrize("turns", [0, 3, 10])
def test_dying_turns_accepts_a_whole_number_from_zero_to_ten(turns):
    clean, errors, _warnings = world.validate({"death": {"dying_turns": turns}})
    assert errors == [] and clean["death"]["dying_turns"] == turns


@pytest.mark.parametrize("turns", [-1, 11, 2.5, "3", True, None, [3]])
def test_dying_turns_outside_the_range_or_not_a_whole_number_is_refused(turns):
    _clean, errors, _warnings = world.validate({"death": {"dying_turns": turns}})
    assert errors == ["death.dying_turns: número inteiro de 0 a 10"]
