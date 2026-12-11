"""JSON de mundo e modos de jogo: validação, instalação, multiplicadores e rotas."""

from __future__ import annotations

import pytest

from app import db, users
from app.sim import quests, rules, state, world

from conftest import TEST_AUTH_USER, make_adventure
from test_sim_routes import _login
from test_sim_rules import Script, _actor, _intent


def test_template_is_valid_and_has_no_dangling_references():
    _clean, errors, warnings = world.validate(world.TEMPLATE)
    assert errors == []
    assert warnings == []


def test_validation_reports_each_problem_by_path():
    _clean, errors, warnings = world.validate({
        "success_levels": {"epic": {"name": "Épico"}},
        "game_modes": [{"id": "x", "name": "X", "difficulty": "insano"}],
        "default_mode": "nada",
        "arcs": [{"title": ""}],
        "triggers": [{"when": [{"fact": "turn", "value": 2}],
                      "apply": [{"type": "event_start", "event_id": "fantasma"}]}],
        "surpresa": 1,
    })
    assert any(e.startswith("success_levels.epic") for e in errors)
    assert any(e.startswith("game_modes[0].difficulty") for e in errors)
    assert any(e.startswith("default_mode") for e in errors)
    assert any(e.startswith("arcs[0]") for e in errors)
    # Chave desconhecida não some mais: fica em _unknown, que o motor não lê.
    assert "surpresa: chave desconhecida, guardada em _unknown e ignorada pelo motor" in warnings
    assert _clean["_unknown"] == {"surpresa": 1}
    assert "evento citado e não definido: fantasma" in warnings
    assert world.validate([])[1] == ["o JSON do mundo precisa ser um objeto"]


def test_install_creates_content_once_and_keeps_authored_ids():
    sim = state.empty()
    config = dict(world.TEMPLATE)
    config["quests"] = [{"id": "carta", "title": "Ler a carta", "status": "available"}]
    config["flags"] = {"porto_aberto": True}
    world.install(sim, config)
    assert set(sim["factions"]) == {"guarda"}
    assert set(sim["arcs"]) == {"sino"}
    assert set(sim["events"]) == {"mensageiro"}
    assert {t["id"] for t in sim["triggers"]} == {"abertura", "pista", "final"}
    assert sim["quests"][0]["id"] == "carta"
    assert sim["flags"] == {"porto_aberto": True}
    assert sim["mode"] == "padrao"
    assert sim["world"]["success_levels"]["mixed"]["name"] == "Sucesso com preço"
    world.install(sim, config)
    assert len(sim["triggers"]) == 3 and len(sim["quests"]) == 1
    with pytest.raises(quests.QuestError):
        world.install(sim, {"arcs": "não"})


def test_mode_scales_new_foes_and_their_damage():
    sim, pack, key = _actor()
    world.set_mode(sim, "brutal")
    rules.resolve(sim, pack, _intent(
        kind="attack", target="Orc", toughness="normal", weapon="espada", hostile=True,
    ), key, [], 0, Script([2, 15, 4]))
    foe = sim["foes"]["orc"]
    assert foe["hp_max"] == round(18 * 1.25)
    # 1d6+2 com 4 = 6, ×1,15 = 7
    assert sim["actors"][key]["hp"] == sim["actors"][key]["hp_max"] - 7
    with pytest.raises(quests.QuestError):
        world.set_mode(sim, "impossivel")


def test_narrator_block_carries_mode_and_world_rules():
    sim = state.empty()
    sim["world"] = {"narrator": "A magia cobra memórias."}
    sim["mode"] = "brutal"
    block = world.narrator_block(sim)
    assert "[Modo de jogo: Brutal]" in block
    assert "[Regras deste mundo] A magia cobra memórias." in block
    adventure = {"sim_state": sim}
    assert "A magia cobra memórias." in state.render_world(adventure)


def test_custom_modes_replace_the_defaults():
    sim = state.empty()
    sim["world"] = {"game_modes": [{"id": "sombrio", "name": "Sombrio", "difficulty": "very hard"}]}
    assert [row["id"] for row in world.modes(sim)] == ["sombrio"]
    assert world.multipliers(sim) == {"hp": 1.5, "dmg": 1.3}


def test_scenario_world_routes_and_adventure_install(client):
    created = client.post("/api/scenarios", json={"title": "Porto", "opening_text": "A maré baixou."})
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    assert created.json()["has_world"] is False
    bad = client.put(f"/api/scenarios/{sid}/world", json={"config": {"default_mode": "nada"}})
    assert bad.status_code == 422
    ok = client.put(f"/api/scenarios/{sid}/world", json={"config": world.TEMPLATE})
    assert ok.status_code == 200, ok.text
    shown = client.get(f"/api/scenarios/{sid}").json()
    assert shown["has_world"] is True and "world_config" not in shown
    assert client.get(f"/api/scenarios/{sid}/world").json()["config"]["arcs"][0]["id"] == "sino"
    check = client.post("/api/scenarios/world/validate", json={"config": {"arcs": [{}]}}).json()
    assert check["ok"] is False and check["errors"]

    made = client.post("/api/adventures", json={"scenario_id": sid})
    assert made.status_code == 201, made.text
    view = client.get(f"/api/adventures/{made.json()['id']}/sim").json()
    assert view["mode"] == "padrao"
    assert [row["id"] for row in view["factions"]] == ["guarda"]
    res = client.put(f"/api/adventures/{made.json()['id']}/sim/options", json={"mode": "brutal"})
    assert res.status_code == 200 and res.json()["mode"] == "brutal"
    assert client.put(f"/api/adventures/{made.json()['id']}/sim/options",
                      json={"mode": "x"}).status_code == 422

    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    _login(client, "Mira", "mira-pass")
    assert client.get(f"/api/scenarios/{sid}/world").status_code == 403


def test_apply_world_to_a_running_adventure(client):
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    res = client.post(f"/api/adventures/{adv['id']}/sim/world", json={"config": world.TEMPLATE})
    assert res.status_code == 200, res.text
    assert [row["id"] for row in res.json()["arcs"]] == ["sino"]
    bad = client.post(f"/api/adventures/{adv['id']}/sim/world", json={"config": {"arcs": 3}})
    assert bad.status_code == 422


def test_reinstall_merges_tables_and_skips_same_trigger_without_id():
    sim = state.empty()
    world.install(sim, {"narrator": "Chove sempre.",
                        "triggers": [{"when": [{"fact": "turn", "value": 2}],
                                      "apply": [{"type": "flag", "name": "chuva", "value": True}]}]})
    world.install(sim, {"summary_focus": "As dívidas.",
                        "triggers": [{"when": [{"fact": "turn", "value": 2}],
                                      "apply": [{"type": "flag", "name": "chuva", "value": True}]}]})
    assert sim["world"]["narrator"] == "Chove sempre."
    assert sim["world"]["summary_focus"] == "As dívidas."
    assert len(sim["triggers"]) == 1


def test_validate_warns_on_unknown_outcome_and_bad_default_mode():
    _clean, errors, warnings = world.validate({
        "triggers": [{"when": [{"fact": "outcome", "op": "gte", "value": "épico"}],
                      "apply": [{"type": "flag", "name": "x", "value": True}]}],
    })
    assert "triggers[0]: desfecho desconhecido: épico" in warnings
    _clean, errors, _w = world.validate({"default_mode": ["padrao"]})
    assert errors and errors[0].startswith("default_mode")


def test_public_sim_hides_world_text():
    sim = state.empty()
    world.install(sim, world.TEMPLATE)
    assert "world" not in quests.public_sim(sim)
    # A visão em que a aventura abre chega ao convidado; o resto do mundo, não.
    assert "start_view" not in quests.public_sim(sim)
    sim["world"]["start_view"] = "cena"
    shown = quests.public_sim(sim)
    assert shown["start_view"] == "cena" and "world" not in shown
