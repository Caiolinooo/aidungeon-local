"""Aviso de manutenção pelo canal de eventos e mesas abertas na Home."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import auth as auth_core
from app import coop, db, events, open_tables, users
from app.routes import community as community_routes

from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER


def _as(client, name: str | None):
    if name is None:
        client.headers.pop("Authorization", None)
    else:
        token = auth_core.make_token(name, TEST_AUTH_SECRET, ttl_h=1)
        client.headers["Authorization"] = f"Bearer {token}"
    return client


# -------------------------------------------------------------- manutenção
def test_admin_broadcasts_maintenance_to_every_open_stream(client):
    assert client.get("/api/maintenance").json() == {"active": False}
    assert client.post("/api/admin/maintenance", json={"minutes": 10}).status_code == 403

    first = events.subscribe("adv-one")
    second = events.subscribe("adv-two")
    _as(client, "Caio")
    assert client.post("/api/admin/maintenance", json={"minutes": 0}).status_code == 422
    res = client.post("/api/admin/maintenance",
                      json={"minutes": 12, "message": "  Troca   de modelo "})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["active"] is True and body["minutes"] == 12
    assert body["message"] == "Troca de modelo"
    assert body["channels"] == 2
    for subscription in (first, second):
        event = subscription.get(timeout=1)
        assert event.type == "maintenance"
        assert event.data["minutes"] == 12 and event.data["message"] == "Troca de modelo"
        assert event.durable is False  # não entra no replay nem no log da aventura

    # Quem não está numa partida (e a tela de login) lê o aviso sem token.
    _as(client, None)
    seen = client.get("/api/maintenance").json()
    assert seen["active"] is True and seen["minutes"] == 12
    assert "by" not in seen

    _as(client, TEST_AUTH_USER)
    assert client.delete("/api/admin/maintenance").status_code == 403
    _as(client, "Caio")
    assert client.delete("/api/admin/maintenance").json() == {"active": False}
    assert first.get(timeout=1).data == {"active": False}
    assert client.get("/api/maintenance").json() == {"active": False}


def test_maintenance_notice_expires_on_its_own(client):
    _as(client, "Caio")
    client.post("/api/admin/maintenance", json={"minutes": 5})
    now = datetime.now(timezone.utc)
    with db.session() as conn:
        assert community_routes.maintenance_state(conn, now + timedelta(minutes=3))["minutes"] == 2
        assert community_routes.maintenance_state(conn, now + timedelta(minutes=6)) == {
            "active": False}


def test_deploy_script_warns_only_behind_the_flag(tmp_path):
    """deploy.sh chama o aviso só com DEPLOY_MAINTENANCE_MINUTES; a função é
    extraída e executada com um python falso, sem rodar o deploy."""
    import json
    import re
    import subprocess
    import sys
    from pathlib import Path

    tools = Path(__file__).resolve().parents[1] / "tools"
    script = (tools / "deploy.sh").read_text("utf-8")
    body = re.search(r"^maintenance\(\) \{\n.*?^\}\n", script, re.S | re.M).group(0)
    assert script.count("maintenance --clear") == 2  # deploy ok e deploy revertido
    log = tmp_path / "calls.txt"
    fake = tmp_path / "py"
    fake.write_text(f'#!/bin/sh\necho "$@" >> {log}\n')
    fake.chmod(0o755)
    harness = (f'set -euo pipefail\nPY={fake}\nCHECKOUT=/co\nPORT=2122\nENV_FILE=/e\n'
               f'{body}maintenance --minutes 7\n')
    subprocess.run(["bash", "-c", harness], check=True, env={"PATH": "/usr/bin:/bin"})
    assert not log.exists()  # sem a variável, nada é chamado
    subprocess.run(["bash", "-c", harness], check=True,
                   env={"PATH": "/usr/bin:/bin", "DEPLOY_MAINTENANCE_MINUTES": "7"})
    assert log.read_text().split() == [
        "/co/tools/maintenance_notice.py", "--base", "http://127.0.0.1:2122",
        "--env-file", "/e", "--minutes", "7"]

    sys.path.insert(0, str(tools))
    try:
        import maintenance_notice
    finally:
        sys.path.remove(str(tools))
    post = maintenance_notice.build_request("http://h:1/", "tok", minutes=7, message=" Modelo novo ")
    assert (post.get_method(), post.full_url) == ("POST", "http://h:1/api/admin/maintenance")
    assert json.loads(post.data) == {"minutes": 7, "message": "Modelo novo"}
    assert post.get_header("Authorization") == "Bearer tok"
    clear = maintenance_notice.build_request("http://h:1", "tok", minutes=None, clear=True)
    assert clear.get_method() == "DELETE" and clear.data is None


# ------------------------------------------------------------ mesas abertas
def test_open_table_is_listed_and_joined_without_code(client):
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass-1")
        adv = db.insert_adventure(conn, title="Mesa do Farol", description="Terror leve.",
                                  owner=TEST_AUTH_USER, story_summary="RESUMO-SECRETO")
        closed = db.insert_adventure(conn, title="Mesa Fechada", owner=TEST_AUTH_USER)
        coop.set_config(conn, adv["id"], by=TEST_AUTH_USER, enabled_=True)
    aid = adv["id"]
    assert client.get(f"/api/coop/open/{aid}").json() == {"open": False, "note": ""}
    opened = client.put(f"/api/coop/open/{aid}",
                        json={"open": True, "note": " Sextas   à noite. "})
    assert opened.status_code == 200, opened.text
    assert opened.json() == {"open": True, "note": "Sextas à noite."}
    with db.session() as conn:
        assert coop.enabled(conn, aid) is True  # a rodada simultânea não é tocada

    _as(client, "Mira")
    listing = client.get("/api/coop/open").json()
    assert listing["orientation"] == list(open_tables.ORIENTATION)
    assert listing["tables"] == [{
        "adventure_id": aid, "title": "Mesa do Farol", "description": "Terror leve.",
        "owner": TEST_AUTH_USER, "note": "Sextas à noite.", "players": 1, "joined": False,
        "tags": [], "updated_at": listing["tables"][0]["updated_at"],
    }]
    assert "RESUMO-SECRETO" not in str(listing)
    # Só o dono abre ou fecha a mesa; mesa fechada não aceita entrada.
    assert client.put(f"/api/coop/open/{aid}", json={"open": False}).status_code == 404
    assert client.post(f"/api/coop/open/{closed['id']}/join").status_code == 404
    assert client.get(f"/api/adventures/{aid}").status_code == 404

    joined = client.post(f"/api/coop/open/{aid}/join")
    assert joined.status_code == 200, joined.text
    assert joined.json() == {"adventure_id": aid, "joined": True, "needs_character": True}
    assert client.post(f"/api/coop/open/{aid}/join").json()["joined"] is False
    assert client.get(f"/api/adventures/{aid}").status_code == 200
    assert client.get("/api/coop/open").json()["tables"][0]["joined"] is True
    assert client.put(f"/api/coop/open/{aid}", json={"open": False}).status_code == 403

    _as(client, TEST_AUTH_USER)
    assert client.put(f"/api/coop/open/{aid}", json={"open": False}).json() == {
        "open": False, "note": "Sextas à noite."}
    assert client.get("/api/coop/open").json()["tables"] == []
    # Quem já entrou continua na mesa depois de ela sair da lista.
    _as(client, "Mira")
    assert client.get(f"/api/adventures/{aid}").status_code == 200


def test_open_flag_works_before_any_coop_config(client):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Mesa Nova", owner=TEST_AUTH_USER)
    assert client.put(f"/api/coop/open/{adv['id']}", json={"open": True}).json()["open"] is True
    with db.session() as conn:
        assert coop.enabled(conn, adv["id"]) is False
        assert coop.table_config(conn, adv["id"])["absence_policy"] == "wait"
