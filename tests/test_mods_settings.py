"""Mods que alteram ajustes do mundo: chave de objeto (`death`) e texto (`narrator`)."""

from __future__ import annotations

import copy

import pytest

from app import db, mods
from app.sim import state as sim_state, world
from conftest import TEST_AUTH_USER, make_adventure
from test_mods import _WORLD, _apply, _prepare_save, _publish, _rows, client, mods_schema  # noqa: F401

_SETTINGS = {
    "narrator": "Fale como um velho marinheiro.",
    "climate": "tropical",
    "death": {"permadeath": False, "respawn": {"local": "Cais", "custo": 10}},
    "survival": {"thirst": True, "hunger": False},
}


def _save() -> dict:
    adv = _prepare_save()
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        world.install(sim, {**copy.deepcopy(_WORLD), **copy.deepcopy(_SETTINGS)})
        db.set_sim_state(conn, adv["id"], sim)
    return adv


def _world_of(adventure_id: str) -> dict:
    return _rows(adventure_id)["world"]


def _package() -> dict:
    return {
        "patch": [
            {"target": {"section": "death"},
             "set": {"respawn.local": "Templo", "respawn.novo.fundo": 3, "permadeath": True}},
            {"target": {"section": "narrator"}, "set": {"append": "Sem piadas."}},
            # Seção que a aventura ainda não tem: nasce com a chave e some ao desligar.
            {"target": {"section": "item_settings"}, "set": {"weight_limit": 40}},
        ],
        "remove": [
            {"target": {"section": "survival", "path": "thirst"}},
            {"target": {"section": "climate"}},
        ],
    }


def test_package_validates_setting_targets(mods_schema):
    clean = mods.normalize_package({
        "patch": [{"target": {"section": "death"}, "set": {" respawn . local ": "Templo"}},
                  {"target": {"section": "narrator"}, "set": {"text": "Seco."}}],
        "remove": [{"target": {"section": "survival", "path": "thirst"}}, {"target": {"section": "death"}}],
    })
    assert clean["patch"][0] == {"target": {"section": "death"}, "set": {"respawn.local": "Templo"}}
    assert clean["remove"] == [{"target": {"section": "survival", "path": "thirst"}},
                               {"target": {"section": "death"}}]
    assert mods.contents(clean)["patches"] == 2 and mods.contents(clean)["removals"] == 2
    for bad in (
        {"patch": [{"target": {"section": "death", "path": "respawn"}, "set": {"local": "x"}}]},
        {"patch": [{"target": {"section": "death"}, "set": {"respawn..local": "x"}}]},
        {"patch": [{"target": {"section": "death"}, "set": {"a": 1, " a ": 2}}]},
        {"patch": [{"target": {"section": "narrator"}, "set": {"entry": "x"}}]},
        {"patch": [{"target": {"section": "narrator"}, "set": {"append": "  "}}]},
        {"patch": [{"target": {"section": "narrator"}, "set": {"text": 3}}]},
        {"remove": [{"target": {"section": "narrator", "path": "x"}}]},
        {"remove": [{"target": {"section": "death", "title": "x"}}]},
        # Têm chave própria no pacote: não entram por patch/remove.
        {"remove": [{"target": {"section": "ai_tasks"}}]},
        {"remove": [{"target": {"section": "replacements"}}]},
    ):
        with pytest.raises(ValueError):
            mods.normalize_package(bad)


def test_patch_and_remove_on_dict_key_and_text_then_disable_restores_exactly(client, mods_schema):
    adv = _save()
    before = _rows(adv["id"])
    assert "item_settings" not in before["world"]
    version_id = _publish(client, package=_package())["version"]["id"]

    assert _apply(client, adv["id"], version_id)["overrides"] == 7
    now = _world_of(adv["id"])
    assert now["death"] == {"permadeath": True, "respawn": {"local": "Templo", "custo": 10, "novo": {"fundo": 3}}}
    assert now["narrator"] == "Fale como um velho marinheiro. Sem piadas."
    assert now["item_settings"] == {"weight_limit": 40}
    assert now["survival"] == {"hunger": False} and "climate" not in now
    assert now["items"] == before["world"]["items"]

    shown = client.get(f"/api/adventures/{adv['id']}/mods/{version_id}/overrides").json()["overrides"]
    by_target = {(row["target_kind"], row["target_id"]): row for row in shown}
    assert set(by_target) == {
        ("world_key", "death:respawn.local"), ("world_key", "death:respawn.novo.fundo"),
        ("world_key", "death:permadeath"), ("world_key", "item_settings:weight_limit"),
        ("world_key", "survival:thirst"), ("world_text", "narrator"), ("world_text", "climate")}
    assert by_target[("world_key", "death:respawn.local")]["before"]["value"] == "Cais"
    assert by_target[("world_key", "death:respawn.novo.fundo")]["before"]["had"] is False
    assert by_target[("world_key", "survival:thirst")]["after"] == {"gone": True}
    assert by_target[("world_text", "climate")]["before"] == {"had": True, "value": "tropical"}

    off = client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/disable")
    assert off.status_code == 200 and off.json()["overrides"] == 0
    assert _rows(adv["id"]) == before

    assert client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/enable").json()["overrides"] == 7
    assert _world_of(adv["id"]) == now

    assert client.delete(f"/api/adventures/{adv['id']}/mods/{version_id}").status_code == 200
    assert _rows(adv["id"]) == before
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM adventure_mod_overrides").fetchone()[0] == 0


def test_whole_dict_section_removed_comes_back(client, mods_schema):
    adv = _save()
    before = _rows(adv["id"])
    version_id = _publish(client, package={"remove": [{"target": {"section": "survival"}}]})["version"]["id"]
    assert _apply(client, adv["id"], version_id)["overrides"] == 1
    assert "survival" not in _world_of(adv["id"])
    client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/disable")
    assert _rows(adv["id"]) == before


def test_two_mods_on_the_same_key_later_wins_and_disable_order(client, mods_schema):
    adv = _save()
    before = _rows(adv["id"])
    first = _publish(client, "A", package={"patch": [
        {"target": {"section": "death"}, "set": {"respawn.custo": 20, "respawn.local": "Farol"}},
        {"target": {"section": "narrator"}, "set": {"text": "Narrador A."}}]})["version"]["id"]
    second = _publish(client, "B", package={"patch": [
        {"target": {"section": "death"}, "set": {"respawn.custo": 30}},
        {"target": {"section": "narrator"}, "set": {"append": "Regra B."}}]})["version"]["id"]

    def state() -> tuple:
        now = _world_of(adv["id"])
        return now["death"]["respawn"]["custo"], now["death"]["respawn"]["local"], now["narrator"]

    _apply(client, adv["id"], first)
    _apply(client, adv["id"], second)
    assert state() == (30, "Farol", "Narrador A. Regra B.")

    # Desligar o de baixo devolve o valor do de cima, não o original.
    client.post(f"/api/adventures/{adv['id']}/mods/{second}/disable")
    assert state() == (20, "Farol", "Narrador A.")
    client.post(f"/api/adventures/{adv['id']}/mods/{second}/enable")
    # Desligar o de cima não mexe na chave que o de baixo decidiu; a que era só dele volta.
    client.post(f"/api/adventures/{adv['id']}/mods/{first}/disable")
    assert state() == (30, "Cais", "Fale como um velho marinheiro. Regra B.")
    client.post(f"/api/adventures/{adv['id']}/mods/{first}/enable")
    assert state() == (30, "Farol", "Narrador A. Regra B.")

    moved = client.post(f"/api/adventures/{adv['id']}/mods/reorder", json={"order": [second, first]})
    assert moved.status_code == 200, moved.text
    assert state() == (20, "Farol", "Narrador A.")

    for version_id in (first, second):
        client.delete(f"/api/adventures/{adv['id']}/mods/{version_id}")
    assert _rows(adv["id"]) == before


def test_key_edited_after_the_mod_is_kept_when_it_is_disabled(client, mods_schema):
    adv = _save()
    version_id = _publish(client, package={"patch": [
        {"target": {"section": "death"}, "set": {"respawn.custo": 20, "permadeath": True}},
        {"target": {"section": "narrator"}, "set": {"text": "Do mod."}}]})["version"]["id"]
    _apply(client, adv["id"], version_id)
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        sim["world"]["death"]["respawn"]["custo"] = 99
        sim["world"]["narrator"] = "Escrito à mão depois."
        db.set_sim_state(conn, adv["id"], sim)
    client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/disable")
    now = _world_of(adv["id"])
    assert now["death"] == {"permadeath": False, "respawn": {"local": "Cais", "custo": 99}}
    assert now["narrator"] == "Escrito à mão depois."


def test_value_the_world_refuses_is_reported_and_not_written(client, mods_schema):
    adv = _save()
    before = _rows(adv["id"])
    version_id = _publish(client, package={
        "patch": [{"target": {"section": "death"}, "set": {"permadeath": "sim", "respawn.local.sala": 1}},
                  {"target": {"section": "climate"}, "set": {"text": "lunar"}}],
        "remove": [{"target": {"section": "death", "path": "nao.existe"}},
                   {"target": {"section": "quest_guidance"}}]})["version"]["id"]

    preview = client.post(f"/api/adventures/{adv['id']}/mods/preview", json={"mod_version_id": version_id}).json()
    assert preview["empty"] is True and preview["changes"] == [] and preview["removes"] == []
    reasons = {(row["kind"], row["label"]): row["reason"] for row in preview["dangling"]}
    assert "permadeath" in reasons[("invalid", "death: permadeath")]
    assert ("invalid", "death: respawn.local.sala") in reasons
    assert ("invalid", "climate") in reasons
    assert reasons[("target", "death: nao.existe")] == "alvo não encontrado: nada a remover"
    assert reasons[("target", "quest_guidance")] == "alvo não encontrado: nada a remover"

    assert _apply(client, adv["id"], version_id)["overrides"] == 0
    assert _rows(adv["id"]) == before


def test_preview_lists_setting_changes_and_writes_nothing(client, mods_schema):
    adv = _save()
    before = _rows(adv["id"])
    version_id = _publish(client, package=_package())["version"]["id"]
    res = client.post(f"/api/adventures/{adv['id']}/mods/preview", json={"mod_version_id": version_id})
    assert res.status_code == 200, res.text
    preview = res.json()
    changed = {row["label"]: row for row in preview["changes"]}
    assert changed["death"]["kind"] == "world_setting" and changed["death"]["section"] == "death"
    assert changed["death"]["fields"] == [
        {"field": "permadeath", "before": False, "after": True},
        {"field": "respawn.local", "before": "Cais", "after": "Templo"},
        {"field": "respawn.novo", "before": None, "after": {"fundo": 3}}]
    assert changed["narrator"]["fields"] == [{
        "field": "text", "before": "Fale como um velho marinheiro.",
        "after": "Fale como um velho marinheiro. Sem piadas."}]
    assert changed["item_settings"]["fields"] == [{"field": "weight_limit", "before": None, "after": 40}]
    assert [(row["label"], row["section"]) for row in preview["removes"]] == [
        ("climate", "climate"), ("survival: thirst", "survival")]
    assert preview["dangling"] == [] and preview["empty"] is False
    assert _rows(adv["id"]) == before
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM adventure_mod_overrides").fetchone()[0] == 0


def test_world_with_the_mod_previews_and_gives_birth_to_changed_adventures(client, mods_schema):
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Porto", owner=TEST_AUTH_USER, story_cards=[])
        scenario = db.set_scenario_world(conn, scenario["id"], {**copy.deepcopy(_WORLD), **copy.deepcopy(_SETTINGS)})
    base = f"/api/scenarios/{scenario['id']}/mods"
    version_id = _publish(client, package=_package())["version"]["id"]

    preview = client.post(f"{base}/preview", json={"mod_version_id": version_id})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert {row["label"] for row in body["changes"]} == {"death", "narrator", "item_settings"}
    assert {row["label"] for row in body["removes"]} == {"climate", "survival: thirst"}
    with db.session() as conn:
        assert db.get_scenario(conn, scenario["id"])["world_config"]["death"] == _SETTINGS["death"]

    assert client.post(base, json={"mod_version_id": version_id}).status_code == 200
    adv = make_adventure(title="Do mundo", owner=TEST_AUTH_USER, scenario_id=scenario["id"])
    with db.session() as conn:
        fresh = db.get_scenario(conn, scenario["id"])
        assert fresh["world_config"]["death"] == _SETTINGS["death"]  # o mundo em si não muda
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        world.install(sim, fresh["world_config"])
        db.set_sim_state(conn, adv["id"], sim)
        assert mods.apply_world_mods(conn, adv["id"], fresh["world_config"]["mods"]) == [version_id]
    now = _world_of(adv["id"])
    assert now["death"]["respawn"] == {"local": "Templo", "custo": 10, "novo": {"fundo": 3}}
    assert now["narrator"].endswith("Sem piadas.") and "climate" not in now
