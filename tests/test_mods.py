"""Mods: versões imutáveis, apply não-destrutivo, append e scripts por enabled."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from starlette.requests import Request
from starlette.responses import JSONResponse

from app import auth as auth_core
from app import context_builder as cb
from app import db, scripting, settings_store, users
from app.auth import require_auth
from app.errors import GameError
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER, add_action, make_adventure

_MIGRATION = Path(__file__).resolve().parents[1] / "backend" / "migrations" / "038_mods.sql"


def _app() -> FastAPI:
    """App mínimo. O owner monta o mesmo router em app.main."""
    from app.routes.mods import router

    app = FastAPI()

    @app.exception_handler(GameError)
    def game_error_handler(request: Request, exc: GameError) -> JSONResponse:
        error = {"code": exc.code, "message": exc.message}
        if exc.hint:
            error["hint"] = exc.hint
        return JSONResponse(status_code=exc.status, content={"error": error})

    @app.exception_handler(RequestValidationError)
    def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        messages = "; ".join(
            f"{'.'.join(str(part) for part in err.get('loc', []))}: {err.get('msg', '')}"
            for err in exc.errors()
        )
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "validation_error", "message": messages or "invalid payload"}},
        )

    app.include_router(
        router, prefix="/api", tags=["mods"], dependencies=[Depends(require_auth)],
    )
    return app


@pytest.fixture()
def client(mods_schema):
    with TestClient(_app()) as api:
        api.headers["Authorization"] = f"Bearer {_token(TEST_AUTH_USER)}"
        yield api


@pytest.fixture()
def mods_schema(tmp_db):
    with db.session() as conn:
        db._apply_migration(conn, _MIGRATION)
        from app import mods
        mods.install_version_guards(conn)
    return tmp_db


def _token(username: str) -> str:
    return auth_core.make_token(username, TEST_AUTH_SECRET, ttl_h=1)


def _as(client, username: str) -> None:
    client.headers["Authorization"] = f"Bearer {_token(username)}"


def _input(suffix: str) -> str:
    return f"action['text'] = action['text'] + '{suffix}'"


def _context(suffix: str) -> str:
    return (
        "def modifier(ctx):\n"
        "    ctx = list(ctx)\n"
        f"    ctx.append({{'role': 'system', 'content': 'CTX_{suffix}'}})\n"
        "    return ctx\n"
    )


def _output(suffix: str) -> str:
    return (
        "def modifier(t):\n"
        f"    return t + '{suffix}'\n"
    )


def _package(suffix: str = "M") -> dict:
    return {
        "actions": [{"text": "nope"}],
        "ai_instructions": "SHOULD_NOT_WRITE",
        "sim_state": {"hp": 1},
        "map_state": {"current_card_id": "nope"},
        "cards": [
            {
                "key": f"inn-{suffix}",
                "title": f"Mod Inn {suffix}",
                "type": "location",
                "triggers": ["inn"],
                "entry": f"entry {suffix}",
                "pinned": False,
            },
            {
                "key": f"road-{suffix}",
                "title": f"Mod Road {suffix}",
                "type": "location",
                "triggers": ["road"],
                "entry": "road",
                "pinned": False,
            },
        ],
        "links": [{
            "from_key": f"inn-{suffix}",
            "to_key": f"road-{suffix}",
            "travel_text": f"walk {suffix}",
            "travel_cost": "1",
            "bidirectional": True,
        }],
        "append": {
            "authors_note": f"MODAPPEND_NOTE_{suffix}",
            "ai_instructions": f"MODAPPEND_AI_{suffix}",
            "plot_essentials": f"MODAPPEND_PLOT_{suffix}",
        },
        "scripts": {
            "input_modifier": _input(suffix),
            "context_modifier": _context(suffix),
            "output_modifier": _output(suffix),
        },
    }


def _publish(client, suffix: str = "M", **fields) -> dict:
    body = {
        "title": fields.get("title", f"Pacote {suffix}"),
        "description": fields.get("description", f"desc {suffix}"),
        "visibility": fields.get("visibility", "public"),
        "package": fields.get("package", _package(suffix)),
    }
    res = client.post("/api/mods", json=body)
    assert res.status_code == 200, res.text
    return res.json()


def _snapshot(adventure_id: str) -> dict:
    with db.session() as conn:
        adv = conn.execute(
            "SELECT ai_instructions, plot_essentials, authors_note, story_summary, "
            "sim_state, character_rules FROM adventures WHERE id=?",
            (adventure_id,),
        ).fetchone()
        actions = conn.execute(
            "SELECT seq, type, text FROM actions WHERE adventure_id=? ORDER BY seq",
            (adventure_id,),
        ).fetchall()
        cards = conn.execute(
            "SELECT id, title, entry, origin_mod_version_id, updated_at "
            "FROM story_cards WHERE adventure_id=? ORDER BY id",
            (adventure_id,),
        ).fetchall()
        links = conn.execute(
            "SELECT id, from_card_id, to_card_id, travel_text, origin_mod_version_id "
            "FROM location_links WHERE adventure_id=? ORDER BY id",
            (adventure_id,),
        ).fetchall()
        map_row = conn.execute(
            "SELECT current_card_id FROM map_state WHERE adventure_id=?",
            (adventure_id,),
        ).fetchone()
    return {
        "adv": tuple(adv),
        "actions": [tuple(row) for row in actions],
        "cards": [tuple(row) for row in cards],
        "links": [tuple(row) for row in links],
        "map": None if map_row is None else map_row["current_card_id"],
    }


def _prepare_save(owner: str = TEST_AUTH_USER) -> dict:
    adv = make_adventure(
        title="Save",
        owner=owner,
        ai_instructions="BASE_AI",
        plot_essentials="BASE_PLOT",
        authors_note="BASE_NOTE",
        story_summary="BASE_SUMMARY",
    )
    add_action(adv["id"], 0, "start", "The gate stands shut.")
    with db.session() as conn:
        keep = db.insert_card(conn, adv["id"], title="User Keep", type="location", entry="keep")
        gate = db.insert_card(conn, adv["id"], title="User Gate", type="location", entry="gate")
        link_id = db.new_id()
        conn.execute(
            "INSERT INTO location_links("
            "id, adventure_id, from_card_id, to_card_id, travel_text, travel_cost, "
            "bidirectional, discovered, created_at) VALUES(?,?,?,?,?,?,?,?,?)",
            (link_id, adv["id"], keep["id"], gate["id"], "user path", "0", 1, 1, db.utcnow()),
        )
        conn.execute(
            "INSERT INTO map_state(adventure_id, current_card_id, updated_at) VALUES(?,?,?)",
            (adv["id"], keep["id"], db.utcnow()),
        )
        db.set_sim_state(conn, adv["id"], {"hp": 7, "gold": 3})
        db.set_setting(conn, f"script:{adv['id']}:input_modifier", _input("A"))
    adv["keep_id"] = keep["id"]
    adv["user_link_id"] = link_id
    return adv


def _build(adv: dict) -> cb.BuiltContext:
    with db.session() as conn:
        actions = db.list_actions(conn, adv["id"])
        fresh = db.get_adventure(conn, adv["id"])
        return cb.build_context(fresh, actions, settings_store.runtime_config(conn), conn)


def test_schema_columns_and_runner_statements(mods_schema):
    raw = _MIGRATION.read_text(encoding="utf-8")
    executable = "\n".join(
        line for line in raw.splitlines() if not line.strip().startswith("--")
    )
    assert "CREATE TRIGGER" not in executable
    with db.session() as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('mods', 'mod_versions', 'adventure_mods')"
            )
        }
        cards = {row[1] for row in conn.execute("PRAGMA table_info(story_cards)")}
        links = {row[1] for row in conn.execute("PRAGMA table_info(location_links)")}
    assert tables == {"mods", "mod_versions", "adventure_mods"}
    assert "origin_mod_version_id" in cards
    assert "origin_mod_version_id" in links


def test_publish_versions_are_immutable_and_addressable(client, mods_schema):
    from app import mods

    first = _publish(client, "M")
    version = first["version"]
    assert version["version"] == 1
    normalized = mods.normalize_package(_package("M"))
    assert version["package"] == normalized
    assert version["content_hash"] == mods.content_hash(normalized)
    assert "actions" not in version["package"]
    assert "SHOULD_NOT_WRITE" not in mods.canonical_json(version["package"])

    second = client.post(f"/api/mods/{first['mod']['id']}/versions", json={"package": _package("N")})
    assert second.status_code == 200, second.text
    assert second.json()["version"]["version"] == 2
    assert second.json()["version"]["content_hash"] != version["content_hash"]

    again = client.get(f"/api/mods/{first['mod']['id']}/versions/{version['id']}")
    assert again.status_code == 200
    assert again.json()["package"]["append"]["ai_instructions"] == "MODAPPEND_AI_M"

    listed = client.get("/api/mods", params={"q": "Pacote M"})
    assert listed.status_code == 200
    assert any(item["id"] == first["mod"]["id"] for item in listed.json()["mods"])

    with pytest.raises(sqlite3.IntegrityError):
        with db.session() as conn:
            conn.execute(
                "UPDATE mod_versions SET package_json=? WHERE id=?",
                ("{}", version["id"]),
            )
    with pytest.raises(sqlite3.IntegrityError):
        with db.session() as conn:
            conn.execute("DELETE FROM mod_versions WHERE id=?", (version["id"],))


def test_invalid_package_and_script_are_rejected(client, mods_schema):
    bad_script = client.post("/api/mods", json={
        "title": "Ruim",
        "package": {
            "cards": [],
            "links": [],
            "append": {},
            "scripts": {"input_modifier": "import os\nos.system('echo hacked')"},
        },
    })
    assert bad_script.status_code == 422
    assert bad_script.json()["error"]["code"] == "script_rejected"

    duplicate = client.post("/api/mods", json={
        "title": "Dup",
        "package": _package("M") | {"cards": [
            {"key": "inn-M", "title": "A", "entry": "a"},
            {"key": "inn-M", "title": "B", "entry": "b"},
        ]},
    })
    assert duplicate.status_code == 400
    assert duplicate.json()["error"]["code"] == "invalid_package"

    with db.session() as conn:
        count = conn.execute("SELECT COUNT(*) FROM mods").fetchone()[0]
    assert count == 0


def test_apply_does_not_touch_the_save_and_reapply_is_stable(client, mods_schema):
    adv = _prepare_save()
    before = _snapshot(adv["id"])
    published = _publish(client, "M")
    version_id = published["version"]["id"]
    applied = client.post(f"/api/adventures/{adv['id']}/mods", json={"mod_version_id": version_id})
    assert applied.status_code == 200, applied.text
    body = applied.json()
    assert body["inserted_cards"] == 2
    assert body["inserted_links"] == 1
    assert body["already_applied"] is False
    assert body["enabled"] is True

    after = _snapshot(adv["id"])
    assert after["adv"] == before["adv"]
    assert after["actions"] == before["actions"]
    assert after["map"] == before["map"] == adv["keep_id"]
    assert before["cards"][0] in after["cards"]
    assert before["links"][0] in after["links"]
    origins = [card for card in after["cards"] if card[3] == version_id]
    assert len(origins) == 2
    assert all(card[1].startswith("Mod ") for card in origins)
    origin_links = [link for link in after["links"] if link[4] == version_id]
    assert len(origin_links) == 1
    assert origin_links[0][3] == "walk M"

    with db.session() as conn:
        conn.execute(
            "UPDATE story_cards SET title=?, entry=? WHERE origin_mod_version_id=?",
            ("hacked", "changed", version_id),
        )
    again = client.post(f"/api/adventures/{adv['id']}/mods", json={"mod_version_id": version_id})
    assert again.status_code == 200, again.text
    assert again.json()["inserted_cards"] == 0
    assert again.json()["inserted_links"] == 0
    assert again.json()["already_applied"] is True
    with db.session() as conn:
        titles = [
            row[0] for row in conn.execute(
                "SELECT title FROM story_cards WHERE origin_mod_version_id=?",
                (version_id,),
            )
        ]
    assert sorted(titles) == ["hacked", "hacked"]
    assert _snapshot(adv["id"])["adv"] == before["adv"]
    assert _snapshot(adv["id"])["actions"] == before["actions"]
    assert _snapshot(adv["id"])["map"] == adv["keep_id"]


def test_append_follows_enabled_without_writing_columns(client, mods_schema):
    adv = _prepare_save()
    first = _publish(client, "M")
    second = _publish(client, "Z", title="Pacote Z")
    for published in (first, second):
        res = client.post(
            f"/api/adventures/{adv['id']}/mods",
            json={"mod_version_id": published["version"]["id"]},
        )
        assert res.status_code == 200, res.text

    built = _build(adv)
    system = built.messages[0]["content"]
    final = built.messages[-1]["content"]
    assert system.index("BASE_AI") < system.index("MODAPPEND_AI_M") < system.index("MODAPPEND_AI_Z")
    assert system.index("BASE_PLOT") < system.index("MODAPPEND_PLOT_M") < system.index("MODAPPEND_PLOT_Z")
    assert "MODAPPEND_NOTE_M" in final and "MODAPPEND_NOTE_Z" in final
    assert final.index("BASE_NOTE") < final.index("MODAPPEND_NOTE_M") < final.index("MODAPPEND_NOTE_Z")

    off = client.post(f"/api/adventures/{adv['id']}/mods/{first['version']['id']}/disable")
    assert off.status_code == 200, off.text
    assert off.json()["enabled"] is False
    disabled = _build(adv)
    disabled_system = disabled.messages[0]["content"]
    assert "BASE_AI" in disabled_system
    assert "MODAPPEND_AI_M" not in disabled_system
    assert "MODAPPEND_AI_Z" in disabled_system
    with db.session() as conn:
        still = conn.execute(
            "SELECT COUNT(*) FROM story_cards WHERE origin_mod_version_id=?",
            (first["version"]["id"],),
        ).fetchone()[0]
        column = conn.execute(
            "SELECT ai_instructions FROM adventures WHERE id=?",
            (adv["id"],),
        ).fetchone()[0]
    assert still == 2
    assert column == "BASE_AI"

    back = client.post(f"/api/adventures/{adv['id']}/mods/{first['version']['id']}/enable")
    assert back.status_code == 200
    assert "MODAPPEND_AI_M" in _build(adv).messages[0]["content"]


def test_scripts_keep_precedence_and_respect_enabled(client, mods_schema):
    adv = _prepare_save()
    published = _publish(client, "M")
    other = _publish(client, "Z", title="Pacote Z")
    assert client.post(
        f"/api/adventures/{adv['id']}/mods",
        json={"mod_version_id": published["version"]["id"]},
    ).status_code == 200
    assert client.post(
        f"/api/adventures/{adv['id']}/mods",
        json={"mod_version_id": other["version"]["id"]},
    ).status_code == 200

    with db.session() as conn:
        db.set_setting(conn, "script:global:input_modifier", _input("G"))
        own = db.get_setting(conn, f"script:{adv['id']}:input_modifier")
    assert own == _input("A")

    composed = scripting.get_adventure_script(adv["id"], "input_modifier")
    parts = scripting.chain_parts(composed)
    assert parts == [_input("A"), _input("M"), _input("Z")]
    assert scripting.run_input_modifier(composed, {"type": "do", "text": "x"})["text"] == "xAMZ"

    client.post(f"/api/adventures/{adv['id']}/mods/{published['version']['id']}/disable")
    client.post(f"/api/adventures/{adv['id']}/mods/{other['version']['id']}/disable")
    assert scripting.get_adventure_script(adv["id"], "input_modifier") == _input("A")

    client.post(f"/api/adventures/{adv['id']}/mods/{published['version']['id']}/enable")
    with db.session() as conn:
        db.set_setting(conn, f"script:{adv['id']}:input_modifier", "")
    blocked = scripting.get_adventure_script(adv["id"], "input_modifier")
    assert blocked == _input("M")
    assert "G" not in (blocked or "")
    assert scripting.run_input_modifier(blocked, {"type": "do", "text": "x"})["text"] == "xM"

    with db.session() as conn:
        conn.execute("DELETE FROM settings WHERE key=?", (f"script:{adv['id']}:input_modifier",))
    global_chain = scripting.chain_parts(scripting.get_adventure_script(adv["id"], "input_modifier"))
    assert global_chain[0] == _input("G")
    assert global_chain[1] == _input("M")


def test_remove_deletes_only_that_origin(client, mods_schema):
    adv = _prepare_save()
    before = _snapshot(adv["id"])
    first = _publish(client, "M")
    second = _publish(client, "Z", title="Pacote Z")
    for published in (first, second):
        assert client.post(
            f"/api/adventures/{adv['id']}/mods",
            json={"mod_version_id": published["version"]["id"]},
        ).status_code == 200

    removed = client.delete(f"/api/adventures/{adv['id']}/mods/{first['version']['id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["deleted_cards"] == 2
    assert removed.json()["deleted_links"] == 1

    after = _snapshot(adv["id"])
    assert after["adv"] == before["adv"]
    assert after["actions"] == before["actions"]
    assert after["map"] == adv["keep_id"]
    assert before["cards"][0] in after["cards"]
    assert before["links"][0] in after["links"]
    assert all(card[3] != first["version"]["id"] for card in after["cards"])
    assert any(card[3] == second["version"]["id"] for card in after["cards"])
    assert all(link[4] != first["version"]["id"] for link in after["links"])
    assert "MODAPPEND_AI_M" not in _build(adv).messages[0]["content"]
    assert "MODAPPEND_AI_Z" in _build(adv).messages[0]["content"]
    with db.session() as conn:
        still = conn.execute(
            "SELECT package_json FROM mod_versions WHERE id=?",
            (first["version"]["id"],),
        ).fetchone()
    assert still is not None
    assert "MODAPPEND_AI_M" in still[0]
    listed = client.get(f"/api/adventures/{adv['id']}/mods")
    assert [item["mod_version_id"] for item in listed.json()["mods"]] == [second["version"]["id"]]


def test_authorization(client, mods_schema):
    adv = _prepare_save()
    public = _publish(client, "P", title="Publico", visibility="public")

    with TestClient(_app()) as anon:
        assert anon.get("/api/mods").status_code == 401

    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass-1")
        db.share_adventure(conn, adv["id"], "Mira")
    _as(client, "Mira")
    shared = client.post(
        f"/api/adventures/{adv['id']}/mods",
        json={"mod_version_id": public["version"]["id"]},
    )
    assert shared.status_code == 403
    assert shared.json()["error"]["code"] == "forbidden"

    _as(client, "Outro")
    published = _publish(client, "M", visibility="private", title="Segredo")
    version_id = published["version"]["id"]

    _as(client, TEST_AUTH_USER)
    hidden = client.get(f"/api/mods/{published['mod']['id']}")
    assert hidden.status_code == 404
    assert client.get("/api/mods", params={"q": "Segredo"}).json()["mods"] == []
    denied_apply = client.post(
        f"/api/adventures/{adv['id']}/mods",
        json={"mod_version_id": version_id},
    )
    assert denied_apply.status_code == 404

    stranger_adv = make_adventure(title="Alheia", owner="Outro")
    missing = client.post(
        f"/api/adventures/{stranger_adv['id']}/mods",
        json={"mod_version_id": public["version"]["id"]},
    )
    assert missing.status_code == 404

    _as(client, "Caio")
    assert client.get(f"/api/mods/{published['mod']['id']}").status_code == 200
    admin_apply = client.post(
        f"/api/adventures/{adv['id']}/mods",
        json={"mod_version_id": version_id},
    )
    assert admin_apply.status_code == 200, admin_apply.text

    other = client.post("/api/mods", json={
        "title": "Do outro",
        "visibility": "public",
        "package": _package("Q"),
    })
    assert other.status_code == 200, other.text
    _as(client, TEST_AUTH_USER)
    forbidden = client.post(
        f"/api/mods/{other.json()['mod']['id']}/versions",
        json={"package": _package("R")},
    )
    assert forbidden.status_code == 403


def test_context_and_script_without_mods_tables(tmp_db):
    adv = make_adventure(title="Plain", ai_instructions="BASE_AI", owner=TEST_AUTH_USER)
    scripting.set_adventure_script(adv["id"], "input_modifier", "action['text'] = 'A'")
    assert scripting.get_adventure_script(adv["id"], "input_modifier") == "action['text'] = 'A'"
    add_action(adv["id"], 0, "start", "Hello.")
    with db.session() as conn:
        actions = db.list_actions(conn, adv["id"])
        built = cb.build_context(adv, actions, settings_store.runtime_config(conn), conn)
    assert "BASE_AI" in built.messages[0]["content"]


def test_sandbox_chains_hooks_and_skips_invalid_parts():
    assert scripting.run_input_modifier(
        "action['text'] = 'Z'",
        {"type": "do", "text": "a"},
    )["text"] == "Z"

    input_chain = scripting.compose_hook_scripts(
        "def modifier(act):\n    act = dict(act)\n    act['text'] = act['text'] + 'A'\n    return act\n",
        ["def modifier(act):\n    act = dict(act)\n    act['text'] = act['text'] + 'M'\n    return act\n"],
    )
    assert scripting.run_input_modifier(input_chain, {"type": "do", "text": "x"})["text"] == "xAM"

    skipped = scripting.compose_hook_scripts(
        "action['text'] = action['text'] + 'A'",
        ["import os\nos.system('echo hacked')", "action['text'] = action['text'] + 'B'"],
    )
    assert scripting.chain_parts(skipped) == [
        "action['text'] = action['text'] + 'A'",
        "action['text'] = action['text'] + 'B'",
    ]
    assert scripting.run_input_modifier(skipped, {"type": "do", "text": "x"})["text"] == "xAB"

    output_chain = scripting.compose_hook_scripts(_output("A"), [_output("M")])
    assert scripting.run_output_modifier(output_chain, "hello") == "helloAM"
    toplevel = scripting.compose_hook_scripts("text = text + 'A'", ["text = text + 'M'"])
    assert scripting.run_output_modifier(toplevel, "hello") == "helloAM"

    context_chain = scripting.compose_hook_scripts(_context("A"), [_context("M")])
    ctx = scripting.run_context_modifier(context_chain, [{"role": "user", "content": "hi"}])
    assert [item["content"] for item in ctx] == ["hi", "CTX_A", "CTX_M"]

    assert scripting.compose_hook_scripts("action['text'] = 'A'", []) == "action['text'] = 'A'"
    assert scripting.compose_hook_scripts(None, []) is None


def test_origin_link_honors_discovered_and_defaults_false(client, mods_schema):
    from app import mods

    raw = _package("Z")
    raw["cards"].append({
        "key": "cellar-Z",
        "title": "Cellar Z",
        "type": "location",
        "triggers": [],
        "entry": "dark",
        "pinned": False,
    })
    raw["links"] = [
        {
            "from_key": "inn-Z",
            "to_key": "road-Z",
            "travel_text": "open road",
            "travel_cost": "",
            "bidirectional": True,
            "discovered": True,
        },
        {
            "from_key": "inn-Z",
            "to_key": "cellar-Z",
            "travel_text": "SECRET-CELLAR-PATH",
            "travel_cost": "",
            "bidirectional": False,
        },
    ]
    normalized = mods.normalize_package(raw)
    by_to = {link["to_key"]: link["discovered"] for link in normalized["links"]}
    assert by_to == {"road-Z": True, "cellar-Z": False}

    published = _publish(client, "Z", package=raw)
    version_id = published["version"]["id"]
    stored = {
        link["to_key"]: link["discovered"]
        for link in published["version"]["package"]["links"]
    }
    assert stored == by_to

    adv = _prepare_save()
    applied = client.post(
        f"/api/adventures/{adv['id']}/mods",
        json={"mod_version_id": version_id},
    )
    assert applied.status_code == 200, applied.text
    with db.session() as conn:
        rows = conn.execute(
            "SELECT travel_text, discovered FROM location_links "
            "WHERE adventure_id=? AND origin_mod_version_id=?",
            (adv["id"], version_id),
        ).fetchall()
    flags = {row["travel_text"]: int(row["discovered"]) for row in rows}
    assert flags == {"open road": 1, "SECRET-CELLAR-PATH": 0}


# --- mods que alteram ou removem o que já existe ---------------------------

_WORLD = {
    "items": [
        {"name": "Amuleto da maré", "category": "accessory", "description": "Concha num cordão."},
        {"name": "Carta selada", "category": "readable", "text": "Ilsa, o sino voltou a tocar."},
    ],
    "powers": [{"name": "Chamado da maré", "bonus": 2, "cooldown": 2, "kinds": ["attack"]}],
    "traits": [{"name": "Aprendiz da maré", "narrative": "Ouve a água.", "powers": ["Chamado da maré"],
                "items": [{"name": "Amuleto da maré"}]}],
}


def _world_save() -> dict:
    """Save com cards do usuário (um importado, com voyage_id), rota, local atual e mundo."""
    from app.sim import state as sim_state, world
    adv = _prepare_save()
    with db.session() as conn:
        smith = db.insert_card(conn, adv["id"], title="Ferreiro", type="character", entry="Forja espadas.",
                               triggers=["ferreiro"], sheet='{"voyage_id": "npc-77", "stats": {"str": 12}}')
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        world.install(sim, _WORLD)
        db.set_sim_state(conn, adv["id"], sim)
    adv["smith_id"] = smith["id"]
    return adv


def _rows(adventure_id: str) -> dict:
    """Tudo o que um mod pode tocar: cards inteiros, rotas, mapa e o mundo do save."""
    with db.session() as conn:
        cards = [tuple(row)[:-1] for row in conn.execute(
            "SELECT id, title, type, triggers, entry, pinned, sheet, origin_mod_version_id, updated_at "
            "FROM story_cards WHERE adventure_id=? ORDER BY id", (adventure_id,))]
        links = [tuple(row) for row in conn.execute(
            "SELECT * FROM location_links WHERE adventure_id=? ORDER BY id", (adventure_id,))]
        current = conn.execute("SELECT current_card_id FROM map_state WHERE adventure_id=?",
                               (adventure_id,)).fetchone()
        sim = db.get_adventure(conn, adventure_id)["sim_state"]
    return {"cards": cards, "links": links, "map": current["current_card_id"] if current else None,
            "world": sim.get("world")}


def _edit_package(**extra) -> dict:
    return {
        "patch": [
            {"target": {"type": "location", "title": "user gate"}, "set": {"entry": "O portão foi arrombado."}},
            {"target": {"voyage_id": "npc-77"}, "set": {"entry": "Forja apenas ferraduras.", "pinned": True}},
            {"target": {"section": "items", "title": "Amuleto da maré"}, "set": {"description": "Rachado."}},
        ],
        "remove": [
            {"target": {"type": "location", "title": "User Keep"}},
            {"target": {"type": "items", "title": "Carta selada"}},
        ],
        **extra,
    }


def _apply(client, adventure_id: str, version_id: str) -> dict:
    res = client.post(f"/api/adventures/{adventure_id}/mods", json={"mod_version_id": version_id})
    assert res.status_code == 200, res.text
    return res.json()


def test_package_validates_patch_and_remove(mods_schema):
    from app import mods
    clean = mods.normalize_package(_edit_package())
    assert clean["remove"][1] == {"target": {"section": "items", "title": "Carta selada"}}
    assert mods.contents(clean)["patches"] == 3 and mods.contents(clean)["removals"] == 2
    # Pacote sem patch/remove mantém o hash de antes.
    assert "patch" not in mods.normalize_package(_package("M"))
    for bad in (
        {"patch": [{"target": {"title": "x"}, "set": {"entry": "y"}}]},
        {"patch": [{"target": {"type": "location", "title": "x"}, "set": {"sheet": "y"}}]},
        {"patch": [{"target": {"type": "location", "title": "x"}, "set": {}}]},
        {"patch": [{"target": {"section": "items", "title": "x"}, "set": {"name": "y"}}]},
        {"remove": [{"target": {"section": "nope", "title": "x"}}]},
        {"remove": [{"target": {"voyage_id": ""}}]},
    ):
        with pytest.raises(ValueError):
            mods.normalize_package(bad)


def test_mod_patches_and_removes_then_disable_and_remove_restore_exactly(client, mods_schema):
    adv = _world_save()
    before = _rows(adv["id"])
    version_id = _publish(client, package=_edit_package())["version"]["id"]

    applied = _apply(client, adv["id"], version_id)
    assert applied["overrides"] == 5
    now = _rows(adv["id"])
    by_title = {card[1]: card for card in now["cards"]}
    assert "User Keep" not in by_title
    assert by_title["User Gate"][4] == "O portão foi arrombado."
    assert by_title["Ferreiro"][4] == "Forja apenas ferraduras." and by_title["Ferreiro"][5] == 1
    assert by_title["Ferreiro"][6] == '{"voyage_id": "npc-77", "stats": {"str": 12}}'
    assert now["links"] == [] and now["map"] is None  # a rota e o local atual saíram com o card
    assert [row["name"] for row in now["world"]["items"]] == ["Amuleto da maré"]
    assert now["world"]["items"][0]["description"] == "Rachado."
    assert now["world"]["powers"] == before["world"]["powers"]

    shown = client.get(f"/api/adventures/{adv['id']}/mods/{version_id}/overrides").json()["overrides"]
    assert {(row["target_kind"], row["target_id"]) for row in shown} >= {
        ("card", adv["smith_id"]), ("card_removed", adv["keep_id"]),
        ("world", "items:Amuleto da maré"), ("world_removed", "items:Carta selada")}
    assert next(row for row in shown if row["target_id"] == adv["smith_id"])["before"] == {
        "entry": "Forja espadas.", "pinned": False}

    off = client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/disable")
    assert off.status_code == 200 and off.json()["overrides"] == 0
    assert _rows(adv["id"]) == before

    on = client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/enable")
    assert on.json()["overrides"] == 5
    assert _rows(adv["id"]) == now

    gone = client.delete(f"/api/adventures/{adv['id']}/mods/{version_id}")
    assert gone.status_code == 200
    assert _rows(adv["id"]) == before
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM adventure_mod_overrides").fetchone()[0] == 0


def test_removed_card_comes_back_with_its_memories(client, mods_schema):
    adv = _world_save()
    with db.session() as conn:
        db.insert_npc_memory(conn, adventure_id=adv["id"], card_id=adv["smith_id"], text="Viu o jogador roubar.", kind="event")
        memories = [tuple(row) for row in conn.execute("SELECT * FROM npc_memories")]
    version_id = _publish(client, package={"remove": [{"target": {"voyage_id": "npc-77"}}]})["version"]["id"]
    _apply(client, adv["id"], version_id)
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM npc_memories").fetchone()[0] == 0
        assert db.get_card(conn, adv["id"], adv["smith_id"]) is None
    client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/disable")
    with db.session() as conn:
        assert [tuple(row) for row in conn.execute("SELECT * FROM npc_memories")] == memories
        assert db.get_card(conn, adv["id"], adv["smith_id"])["entry"] == "Forja espadas."


def test_later_mod_wins_and_reorder_changes_the_winner(client, mods_schema):
    adv = _world_save()
    gate = {"type": "location", "title": "User Gate"}
    first = _publish(client, "A", package={
        "patch": [{"target": gate, "set": {"entry": "Versão A", "pinned": True}}],
        "replacements": {"Elara": ["Ana"]}})["version"]["id"]
    second = _publish(client, "B", package={
        "patch": [{"target": gate, "set": {"entry": "Versão B"}}],
        "replacements": {"Elara": ["Bia"]}})["version"]["id"]

    def gate_card() -> tuple:
        with db.session() as conn:
            row = conn.execute("SELECT entry, pinned FROM story_cards WHERE adventure_id=? AND title='User Gate'",
                               (adv["id"],)).fetchone()
        return row["entry"], row["pinned"]

    _apply(client, adv["id"], first)
    _apply(client, adv["id"], second)
    assert gate_card() == ("Versão B", 1)
    from app import mods
    with db.session() as conn:
        assert mods.enabled_replacements(conn, adv["id"]) == {"Elara": ["Bia"]}

    # Desligar o de baixo devolve o valor do de cima, não o original.
    client.post(f"/api/adventures/{adv['id']}/mods/{second}/disable")
    assert gate_card() == ("Versão A", 1)
    client.post(f"/api/adventures/{adv['id']}/mods/{second}/enable")
    # Desligar o de cima não mexe no que o de baixo decidiu; só o campo que era só dele volta.
    client.post(f"/api/adventures/{adv['id']}/mods/{first}/disable")
    assert gate_card() == ("Versão B", 0)
    client.post(f"/api/adventures/{adv['id']}/mods/{first}/enable")
    assert gate_card() == ("Versão B", 1)

    listed = client.get(f"/api/adventures/{adv['id']}/mods").json()["mods"]
    assert [row["mod_version_id"] for row in listed] == [first, second]
    moved = client.post(f"/api/adventures/{adv['id']}/mods/reorder", json={"order": [second, first]})
    assert moved.status_code == 200, moved.text
    assert [row["mod_version_id"] for row in moved.json()["mods"]] == [second, first]
    assert gate_card() == ("Versão A", 1)
    with db.session() as conn:
        assert mods.enabled_replacements(conn, adv["id"]) == {"Elara": ["Ana"]}
    assert client.post(f"/api/adventures/{adv['id']}/mods/reorder",
                       json={"order": [second]}).status_code == 400

    for version_id in (first, second):
        client.delete(f"/api/adventures/{adv['id']}/mods/{version_id}")
    assert gate_card() == ("gate", 0)


def test_edit_made_after_the_mod_is_kept_when_it_is_disabled(client, mods_schema):
    adv = _world_save()
    version_id = _publish(client, package={
        "patch": [{"target": {"type": "location", "title": "User Gate"},
                   "set": {"entry": "Do mod", "pinned": True}}]})["version"]["id"]
    _apply(client, adv["id"], version_id)
    with db.session() as conn:
        gate = next(card for card in db.list_cards(conn, adv["id"]) if card["title"] == "User Gate")
        db.update_card(conn, adv["id"], gate["id"], {"entry": "Escrito à mão depois"})
    client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/disable")
    with db.session() as conn:
        card = db.get_card(conn, adv["id"], gate["id"])
    assert card["entry"] == "Escrito à mão depois" and card["pinned"] is False


def test_preview_reports_effects_and_writes_nothing(client, mods_schema):
    adv = _world_save()
    before = _rows(adv["id"])
    package = _edit_package(
        cards=[{"key": "novo", "title": "Taverna Nova", "type": "location", "entry": "x"}],
        append={"ai_instructions": "Fale pouco."},
        triggers=[{"id": "t1", "when": [{"fact": "turn", "value": 2}], "apply": [{"type": "xp", "amount": 5}]}],
        replacements={"Elara": ["Ana"]},
    )
    package["patch"].append({"target": {"type": "character", "title": "Ninguém"}, "set": {"entry": "x"}})
    package["patch"].append({"target": {"section": "powers", "title": "Chamado da maré"},
                             "set": {"damage": "dois dados"}})
    package["remove"].append({"target": {"section": "items", "title": "Amuleto da maré"}})
    version_id = _publish(client, package=package)["version"]["id"]

    res = client.post(f"/api/adventures/{adv['id']}/mods/preview", json={"mod_version_id": version_id})
    assert res.status_code == 200, res.text
    preview = res.json()
    assert preview["mod"]["version"] == 1 and preview["replaces"] is None and preview["empty"] is False
    assert preview["adds"]["cards"] == ["Taverna Nova"]
    assert preview["adds"]["triggers"] == ["t1"] and preview["adds"]["replacements"] == ["Elara"]
    assert preview["adds"]["instructions"] == ["ai_instructions"]
    changed = {row["label"]: row["fields"] for row in preview["changes"]}
    assert changed["User Gate"] == [{"field": "entry", "before": "gate", "after": "O portão foi arrombado."}]
    assert {row["field"] for row in changed["Ferreiro"]} == {"entry", "pinned"}
    removed = {(row["kind"], row["label"]) for row in preview["removes"]}
    assert removed == {("card", "User Keep"), ("world", "items: Carta selada"), ("world", "items: Amuleto da maré")}
    reasons = {(row["kind"], row["label"]): row["reason"] for row in preview["dangling"]}
    assert reasons[("target", "character: Ninguém")].startswith("alvo não encontrado")
    assert ("invalid", "powers: Chamado da maré") in reasons
    assert reasons[("link", "User Keep")] == "1 rota(s) do mapa somem junto"
    assert reasons[("location", "User Keep")] == "é o local atual da aventura"
    assert "cita items: Amuleto da maré" in reasons[("reference", "traits: Aprendiz da maré")]
    assert preview["limits"] == []

    assert _rows(adv["id"]) == before
    assert client.get(f"/api/adventures/{adv['id']}/mods").json()["mods"] == []
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM adventure_mod_overrides").fetchone()[0] == 0


def test_preview_flags_limits(client, mods_schema):
    adv = _world_save()
    triggers = [{"id": f"t{n}", "when": [{"fact": "turn", "value": n + 1}],
                 "apply": [{"type": "xp", "amount": 1}]} for n in range(70)]
    for suffix in ("A", "B"):
        version_id = _publish(client, suffix, package={"triggers": triggers})["version"]["id"]
        preview = client.post(f"/api/adventures/{adv['id']}/mods/preview",
                              json={"mod_version_id": version_id}).json()
        if suffix == "A":
            assert preview["limits"] == []
            _apply(client, adv["id"], version_id)
    assert preview["limits"] == [{"what": "gatilhos", "count": 140, "max": 120}]


def test_update_to_new_version_keeps_cards_and_can_go_back(client, mods_schema):
    adv = _world_save()
    one = _package("M")
    one["patch"] = [{"target": {"type": "location", "title": "User Gate"}, "set": {"entry": "v1"}}]
    made = _publish(client, package=one)
    mod_id, v1 = made["mod"]["id"], made["version"]["id"]
    _apply(client, adv["id"], v1)
    with db.session() as conn:
        inn_id = conn.execute("SELECT id FROM story_cards WHERE title='Mod Inn M'").fetchone()["id"]
        db.insert_npc_memory(conn, adventure_id=adv["id"], card_id=inn_id, text="lembrança", kind="event")

    two = _package("M")
    two["cards"] = [dict(two["cards"][0], entry="entrada nova"),
                    {"key": "torre", "title": "Torre", "type": "location", "entry": "alta"}]
    two["links"] = []
    two["patch"] = [{"target": {"type": "location", "title": "User Gate"}, "set": {"entry": "v2"}}]
    v2 = client.post(f"/api/mods/{mod_id}/versions", json={"package": two}).json()["version"]["id"]

    listed = client.get(f"/api/adventures/{adv['id']}/mods").json()["mods"][0]
    assert listed["update"] == {"mod_version_id": v2, "version": 2} and listed["previous"] is None

    preview = client.post(f"/api/adventures/{adv['id']}/mods/preview", json={"mod_version_id": v2}).json()
    assert preview["replaces"] == {"mod_version_id": v1, "version": 1}
    assert preview["adds"]["cards"] == ["Torre"]
    assert ("card", "Mod Road M") in {(row["kind"], row["label"]) for row in preview["removes"]}
    assert {row["label"] for row in preview["changes"]} == {"Mod Inn M", "User Gate"}

    updated = client.post(f"/api/adventures/{adv['id']}/mods/{v1}/update")
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["mod_version_id"] == v2 and body["previous"] == {"mod_version_id": v1, "version": 1}
    assert body["update"] is None
    with db.session() as conn:
        titles = {row["title"]: row for row in conn.execute(
            "SELECT * FROM story_cards WHERE adventure_id=?", (adv["id"],))}
        assert titles["Mod Inn M"]["id"] == inn_id and titles["Mod Inn M"]["entry"] == "entrada nova"
        assert titles["Mod Inn M"]["origin_mod_version_id"] == v2
        assert "Mod Road M" not in titles and "Torre" in titles
        assert titles["User Gate"]["entry"] == "v2"
        assert conn.execute("SELECT COUNT(*) FROM npc_memories WHERE card_id=?", (inn_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM adventure_mods WHERE adventure_id=?",
                            (adv["id"],)).fetchone()[0] == 1
    # Aplicar de novo a versão já aplicada não duplica os cards mantidos.
    again = _apply(client, adv["id"], v2)
    assert again["already_applied"] is True and again["inserted_cards"] == 0

    back = client.post(f"/api/adventures/{adv['id']}/mods/{v2}/rollback")
    assert back.status_code == 200, back.text
    assert back.json()["mod_version_id"] == v1 and back.json()["previous"] is None
    assert back.json()["update"] == {"mod_version_id": v2, "version": 2}
    with db.session() as conn:
        titles = {row["title"]: row for row in conn.execute(
            "SELECT * FROM story_cards WHERE adventure_id=?", (adv["id"],))}
        assert titles["Mod Inn M"]["id"] == inn_id and titles["Mod Inn M"]["entry"] == "entry M"
        assert "Torre" not in titles and "Mod Road M" in titles
        assert titles["User Gate"]["entry"] == "v1"
    assert client.post(f"/api/adventures/{adv['id']}/mods/{v1}/rollback").status_code == 409

    client.delete(f"/api/adventures/{adv['id']}/mods/{v1}")
    with db.session() as conn:
        assert conn.execute("SELECT entry FROM story_cards WHERE title='User Gate'").fetchone()[0] == "gate"


def test_duplicate_and_soft_delete_keep_applied_copies_working(client, mods_schema):
    adv = _world_save()
    made = _publish(client, package=_edit_package(append={"ai_instructions": "MODAPPEND_AI_X"}))
    mod_id, version_id = made["mod"]["id"], made["version"]["id"]
    _apply(client, adv["id"], version_id)

    copy = client.post(f"/api/mods/{mod_id}/duplicate")
    assert copy.status_code == 201, copy.text
    assert copy.json()["mod"]["title"] == "Pacote M (cópia)" and copy.json()["mod"]["visibility"] == "private"
    assert copy.json()["mod"]["id"] != mod_id and copy.json()["version"]["package"] == made["version"]["package"]

    _as(client, "outra")
    assert client.delete(f"/api/mods/{mod_id}").status_code == 403
    _as(client, TEST_AUTH_USER)
    gone = client.delete(f"/api/mods/{mod_id}")
    assert gone.status_code == 200 and gone.json() == {"deleted": True, "id": mod_id, "applied_adventures": 1}
    assert client.get(f"/api/mods/{mod_id}").status_code == 404
    assert mod_id not in {row["id"] for row in client.get("/api/mods").json()["mods"]}
    other = make_adventure(title="Outra", owner=TEST_AUTH_USER)
    assert client.post(f"/api/adventures/{other['id']}/mods",
                       json={"mod_version_id": version_id}).status_code == 404

    # A cópia aplicada continua valendo, e ainda pode ser desligada e religada.
    listed = client.get(f"/api/adventures/{adv['id']}/mods").json()["mods"]
    assert listed[0]["deleted"] is True and listed[0]["enabled"] is True
    assert "MODAPPEND_AI_X" in _build(adv).messages[0]["content"]
    assert client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/disable").status_code == 200
    assert client.post(f"/api/adventures/{adv['id']}/mods/{version_id}/enable").json()["overrides"] == 5


def _scenario(owner: str = TEST_AUTH_USER) -> dict:
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Porto", owner=owner, story_cards=[
            {"title": "Cais", "type": "location", "entry": "Madeira podre.", "triggers": ["cais"]},
            {"title": "Ilsa", "type": "character", "entry": "Capitã.", "sheet": {"voyage_id": "npc-9"}},
        ])
        return db.set_scenario_world(conn, scenario["id"], dict(_WORLD))


def test_scenario_preview_order_update_and_adventures_born_with_changes(client, mods_schema):
    from app import mods
    from app.sim import state as sim_state
    scenario = _scenario()
    base = f"/api/scenarios/{scenario['id']}/mods"
    edit = _publish(client, "A", package={
        "cards": [{"key": "farol", "title": "Farol", "type": "location", "entry": "Luz fraca."}],
        "patch": [{"target": {"voyage_id": "npc-9"}, "set": {"entry": "Capitã deposta."}},
                  {"target": {"section": "items", "title": "Amuleto da maré"}, "set": {"description": "Rachado."}}],
        "remove": [{"target": {"type": "location", "title": "Cais"}},
                   {"target": {"type": "location", "title": "Não existe"}}]})
    other = _publish(client, "B", package={
        "patch": [{"target": {"voyage_id": "npc-9"}, "set": {"entry": "Capitã de volta."}}]})

    preview = client.post(f"{base}/preview", json={"mod_version_id": edit["version"]["id"]})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["adds"]["cards"] == ["Farol"]
    assert {row["label"] for row in body["changes"]} == {"Ilsa", "items: Amuleto da maré"}
    assert body["removes"] == [{"kind": "card", "label": "Cais", "type": "location"}]
    assert [row["label"] for row in body["dangling"]] == ["location: Não existe"]
    with db.session() as conn:
        assert "mods" not in (db.get_scenario(conn, scenario["id"])["world_config"])

    for made in (edit, other):
        assert client.post(base, json={"mod_version_id": made["version"]["id"]}).status_code == 200
    order = [other["version"]["id"], edit["version"]["id"]]
    moved = client.post(f"{base}/reorder", json={"order": order})
    assert [row["mod_version_id"] for row in moved.json()["mods"]] == order
    assert client.post(f"{base}/reorder", json={"order": order[:1]}).status_code == 400

    # Aventura criada do mundo: cards do cenário, mundo instalado e os mods na ordem do mundo.
    adv = make_adventure(title="Do mundo", owner=TEST_AUTH_USER, scenario_id=scenario["id"])
    with db.session() as conn:
        fresh = db.get_scenario(conn, scenario["id"])
        for card in fresh["story_cards"]:
            sheet = card.get("sheet")
            db.insert_card(conn, adv["id"], title=card["title"], type=card["type"], entry=card["entry"],
                           sheet=__import__("json").dumps(sheet) if isinstance(sheet, dict) else (sheet or ""))
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        world_mod = __import__("app.sim.world", fromlist=["x"])
        world_mod.install(sim, fresh["world_config"])
        db.set_sim_state(conn, adv["id"], sim)
        assert mods.apply_world_mods(conn, adv["id"], fresh["world_config"]["mods"]) == order
        cards = {card["title"]: card for card in db.list_cards(conn, adv["id"])}
        world_now = db.get_adventure(conn, adv["id"])["sim_state"]["world"]
    assert "Cais" not in cards and "Farol" in cards
    assert cards["Ilsa"]["entry"] == "Capitã deposta."  # o último da ordem vence
    assert world_now["items"][0]["description"] == "Rachado."

    # Versão nova do mod ligado: troca no lugar, guarda a anterior e deixa voltar.
    v2 = client.post(f"/api/mods/{edit['mod']['id']}/versions", json={"package": {
        "patch": [{"target": {"voyage_id": "npc-9"}, "set": {"entry": "Capitã exilada."}}]}}).json()["version"]["id"]
    listed = client.get(base).json()["mods"]
    assert listed[1]["update"] == {"mod_version_id": v2, "version": 2}
    updated = client.post(f"{base}/{edit['version']['id']}/update").json()["mods"]
    assert [row["mod_version_id"] for row in updated] == [other["version"]["id"], v2]
    assert updated[1]["previous"] == {"mod_version_id": edit["version"]["id"], "version": 1}
    back = client.post(f"{base}/{v2}/rollback").json()["mods"]
    assert back[1]["mod_version_id"] == edit["version"]["id"] and back[1]["previous"] is None
    assert client.post(f"{base}/{edit['version']['id']}/rollback").status_code == 409

    _as(client, "outra")
    assert client.post(f"{base}/preview", json={"mod_version_id": v2}).status_code == 403


def test_replace_card_patches_the_existing_one_or_adds_it(client, mods_schema):
    adv = _world_save()
    package = {"cards": [
        {"key": "f", "title": "ferreiro", "type": "character", "entry": "Agora é armeiro.", "replace": True},
        {"key": "n", "title": "Alquimista", "type": "character", "entry": "Vende poções.", "replace": True},
    ]}
    version_id = _publish(client, package=package)["version"]["id"]
    applied = _apply(client, adv["id"], version_id)
    assert applied["inserted_cards"] == 1 and applied["overrides"] == 1
    with db.session() as conn:
        cards = {card["title"]: card for card in db.list_cards(conn, adv["id"])}
    assert cards["Ferreiro"]["id"] == adv["smith_id"] and cards["Ferreiro"]["entry"] == "Agora é armeiro."
    assert cards["Alquimista"]["entry"] == "Vende poções."
    client.delete(f"/api/adventures/{adv['id']}/mods/{version_id}")
    with db.session() as conn:
        cards = {card["title"]: card for card in db.list_cards(conn, adv["id"])}
    assert cards["Ferreiro"]["entry"] == "Forja espadas." and "Alquimista" not in cards


def test_mod_task_instructions_enter_the_world_and_leave_exactly(client, mods_schema):
    from app.sim import state as sim_state, world
    adv = _world_save()
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        world.install(sim, {"ai_tasks": {"story": "Frases curtas.", "image": {"npc": "aquarela"}}})
        db.set_sim_state(conn, adv["id"], sim)
    before = _rows(adv["id"])["world"]
    first = _publish(client, "A", package={"ai_tasks": {"story": "Nunca fale pelo jogador.",
                                                         "dialogue": "NPCs tratam o jogador por você."}})
    second = _publish(client, "B", package={"ai_tasks": {"story": "Termine a cena numa pergunta.",
                                                          "image": {"npc": "fundo liso"}}})
    from app import mods
    assert mods.contents(mods.normalize_package({"ai_tasks": {"story": "a", "dialogue": "b"}}))["ai_tasks"] == 2
    bad = client.post("/api/mods", json={"title": "X", "description": "", "visibility": "public",
                                         "package": {"ai_tasks": {"poesia": "x"}}})
    assert bad.status_code == 400

    preview = client.post(f"/api/adventures/{adv['id']}/mods/preview",
                          json={"mod_version_id": first["version"]["id"]}).json()
    assert preview["adds"]["ai_tasks"] == ["story", "dialogue"] and preview["empty"] is False
    assert _rows(adv["id"])["world"] == before

    for made in (first, second):
        _apply(client, adv["id"], made["version"]["id"])

    def task(name: str) -> str:
        with db.session() as conn:
            return world.task_instructions(db.get_adventure(conn, adv["id"]), name)

    # O texto do mundo primeiro, depois o de cada mod na ordem em que estão ligados.
    assert task("story") == "Frases curtas. Nunca fale pelo jogador. Termine a cena numa pergunta."
    assert task("dialogue") == "NPCs tratam o jogador por você."
    assert task("image.npc") == "aquarela fundo liso"

    assert client.post(f"/api/adventures/{adv['id']}/mods/{first['version']['id']}/disable").status_code == 200
    assert task("story") == "Frases curtas. Termine a cena numa pergunta." and task("dialogue") == ""
    assert client.delete(f"/api/adventures/{adv['id']}/mods/{second['version']['id']}").status_code == 200
    assert _rows(adv["id"])["world"] == before
