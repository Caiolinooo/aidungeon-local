"""Segurança do rascunho: versão do formato, ETag, revisões, lixeira e pacote nativo."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

from app import auth, db, scenario_store
from app.sim import world, world_ids
from conftest import TEST_AUTH_SECRET
from voyage_samples import rich_world

IMPORT = "/api/scenarios/world/import-file"


def new_scenario(client, title="Rascunho"):
    r = client.post("/api/scenarios", json={"title": title, "story_cards": [
        {"title": "Ana", "type": "character", "entry": "Guia.", "triggers": ["Ana"]}]})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def as_other(client):
    client.headers["Authorization"] = "Bearer " + auth.make_token("other", TEST_AUTH_SECRET, ttl_h=1)


# --- versão do formato ---------------------------------------------------------

def test_old_format_world_is_migrated_on_save_and_still_installs(client):
    sid = new_scenario(client)
    old = {"rules": "d20", "items": [{"name": "Faca"}], "coisa_antiga": {"x": 1}}
    with db.session() as conn:
        db.set_scenario_world(conn, sid, old)
    view = client.get(f"/api/scenarios/{sid}/world").json()
    # Ler não muda nada: o mundo volta como está gravado, com o aviso do que vai mudar.
    assert view["config"] == old and view["format_version"] == 1 and view["current_format"] == world_ids.FORMAT_VERSION
    assert "formato 1" in view["migration"][0] and "coisa_antiga" in view["migration"][1]
    saved = client.put(f"/api/scenarios/{sid}/world", json={"config": view["config"]}, headers={"If-Match": view["etag"]})
    assert saved.status_code == 200, saved.text
    config = saved.json()["config"]
    assert config["format_version"] == world_ids.FORMAT_VERSION and config["_unknown"] == {"coisa_antiga": {"x": 1}}
    assert "coisa_antiga" not in config and config["items"][0]["voyage_id"]
    assert saved.json()["migration"] == []
    # Um mundo antigo que nunca foi salvo de novo continua abrindo aventura.
    other = new_scenario(client, "Antigo")
    with db.session() as conn:
        db.set_scenario_world(conn, other, old)
    aid = client.post("/api/adventures", json={"scenario_id": other}).json()["id"]
    with db.session() as conn:
        sim = db.get_adventure(conn, aid)["sim_state"]
    assert world.section(sim, "items")[0]["name"] == "Faca" and "coisa_antiga" not in world.raw(sim)


def test_migrate_is_pure_and_idempotent():
    old = {"rules": "d20", "solta": 1}
    new, notes = world.migrate(old)
    assert old == {"rules": "d20", "solta": 1} and notes
    assert new == {"rules": "d20", "_unknown": {"solta": 1}, "format_version": world_ids.FORMAT_VERSION}
    assert world.migrate(new) == (new, [])


# --- ETag -----------------------------------------------------------------------

def test_stale_save_is_refused_with_a_friendly_message(client):
    sid = new_scenario(client)
    path = f"/api/scenarios/{sid}/world"
    first = client.get(path)
    tag = first.json()["etag"]
    assert first.headers["ETag"] == f'"{tag}"'
    one = client.put(path, json={"config": {"rules": "d20", "narrator": "A"}}, headers={"If-Match": f'"{tag}"'})
    assert one.status_code == 200 and one.json()["etag"] != tag
    # A segunda aba ainda tem o ETag antigo.
    two = client.put(path, json={"config": {"rules": "d20", "narrator": "B"}}, headers={"If-Match": tag})
    assert two.status_code == 412
    assert two.json()["error"]["code"] == "world_conflict" and "antes de você" in two.json()["error"]["message"]
    assert client.get(path).json()["config"]["narrator"] == "A"
    # Com o ETag atual, salva.
    three = client.put(path, json={"config": {"rules": "d20", "narrator": "B"}}, headers={"If-Match": one.json()["etag"]})
    assert three.status_code == 200 and client.get(path).json()["etag"] == three.json()["etag"]
    # Cliente antigo, sem If-Match, continua salvando.
    assert client.put(path, json={"config": {"rules": "d20", "narrator": "C"}}).status_code == 200


# --- revisões -------------------------------------------------------------------

def revisions(client, sid):
    r = client.get(f"/api/scenarios/{sid}/revisions")
    assert r.status_code == 200, r.text
    return r.json()["revisions"]


def test_every_save_with_new_content_is_an_immutable_revision(client):
    sid = new_scenario(client)
    path = f"/api/scenarios/{sid}/world"
    assert [r["seq"] for r in revisions(client, sid)] == [1]
    config = {"rules": "d20", "items": [{"name": "Faca"}]}
    saved = client.put(path, json={"config": config}).json()["config"]
    # Mesmo conteúdo de novo: nenhuma revisão nova.
    client.put(path, json={"config": saved})
    client.put(f"/api/scenarios/{sid}", json={"title": "Rascunho 2"})
    rows = revisions(client, sid)
    assert [r["seq"] for r in rows] == [3, 2, 1] and all(r["author"] == "tester" for r in rows)
    third, second, first = rows

    diff = client.get(f"/api/scenarios/{sid}/revisions/{second['id']}/diff").json()
    assert diff["fields"] == [] and diff["sections"]["world.items"]["added"] == ["Faca"]
    assert client.get(f"/api/scenarios/{sid}/revisions/{third['id']}/diff").json()["fields"] == ["title"]
    since = client.get(f"/api/scenarios/{sid}/revisions/{first['id']}/diff", params={"against": "current"}).json()
    assert since["fields"] == ["title"] and "world.items" in since["sections"] and not since["same"]

    snap = client.get(f"/api/scenarios/{sid}/revisions/{first['id']}").json()["snapshot"]
    assert snap["title"] == "Rascunho" and snap["world_config"] == {} and snap["story_cards"][0]["title"] == "Ana"

    # Restaurar anda para a frente: a revisão antiga vira a mais nova e nada some.
    restored = client.post(f"/api/scenarios/{sid}/revisions/{first['id']}/restore")
    assert restored.status_code == 200, restored.text
    assert client.get(f"/api/scenarios/{sid}").json()["title"] == "Rascunho"
    world_now = client.get(path).json()
    assert world_now["config"] == {} and restored.json()["etag"] == world_now["etag"]
    rows = revisions(client, sid)
    assert [r["seq"] for r in rows] == [4, 3, 2, 1] and rows[0]["restored_from"] == first["id"]
    assert rows[0]["content_hash"] == first["content_hash"]
    assert client.get(f"/api/scenarios/{sid}/revisions/{second['id']}").json()["snapshot"]["world_config"]["items"]


def test_only_the_last_revisions_are_kept(client, monkeypatch):
    monkeypatch.setattr(scenario_store, "KEEP_REVISIONS", 3)
    sid = new_scenario(client)
    for index in range(5):
        assert client.put(f"/api/scenarios/{sid}", json={"description": f"v{index}"}).status_code == 200
    assert [r["seq"] for r in revisions(client, sid)] == [6, 5, 4]


def test_drafts_belong_to_the_owner(client):
    sid = new_scenario(client)
    rev = revisions(client, sid)[0]["id"]
    as_other(client)
    for method, path in (("get", f"/api/scenarios/{sid}/revisions"), ("get", f"/api/scenarios/{sid}/revisions/{rev}"),
                         ("post", f"/api/scenarios/{sid}/revisions/{rev}/restore"),
                         ("get", f"/api/scenarios/{sid}/world/export-v38"), ("get", f"/api/scenarios/{sid}/package"),
                         ("post", f"/api/scenarios/{sid}/restore"), ("delete", f"/api/scenarios/{sid}/purge")):
        assert getattr(client, method)(path).status_code == 403, path
    assert client.get("/api/scenarios/trash").json()["scenarios"] == []


# --- lixeira --------------------------------------------------------------------

def test_delete_goes_to_trash_and_can_be_restored(client):
    sid = new_scenario(client, "Vai e volta")
    assert client.delete(f"/api/scenarios/{sid}/purge").status_code == 409  # só o que está na lixeira
    gone = client.delete(f"/api/scenarios/{sid}")
    assert gone.status_code == 200 and gone.json()["trash_days"] == 30
    assert client.get(f"/api/scenarios/{sid}").status_code == 404
    assert sid not in [s["id"] for s in client.get("/api/scenarios").json()]
    assert client.post("/api/adventures", json={"scenario_id": sid}).status_code == 404
    trash = client.get("/api/scenarios/trash").json()
    assert [(s["id"], s["title"]) for s in trash["scenarios"]] == [(sid, "Vai e volta")] and trash["days"] == 30
    assert trash["scenarios"][0]["purge_at"] > trash["scenarios"][0]["deleted_at"]
    assert client.post(f"/api/scenarios/{sid}/restore").status_code == 200
    assert client.get(f"/api/scenarios/{sid}").json()["title"] == "Vai e volta"
    assert client.get("/api/scenarios/trash").json()["scenarios"] == []
    # As revisões voltam junto.
    assert revisions(client, sid)


def test_trash_is_emptied_after_thirty_days(client):
    old, fresh = new_scenario(client, "Velho"), new_scenario(client, "Recente")
    client.delete(f"/api/scenarios/{old}")
    client.delete(f"/api/scenarios/{fresh}")
    long_ago = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat(timespec="seconds").replace("+00:00", "Z")
    with db.session() as conn:
        conn.execute("UPDATE scenarios SET deleted_at=? WHERE id=?", (long_ago, old))
    assert [s["id"] for s in client.get("/api/scenarios/trash").json()["scenarios"]] == [fresh]
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM scenarios WHERE id=?", (old,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM scenario_revisions WHERE scenario_id=?", (old,)).fetchone()[0] == 0
    assert client.delete(f"/api/scenarios/{fresh}/purge").status_code == 200
    assert client.post(f"/api/scenarios/{fresh}/restore").status_code == 404


# --- pacote nativo ---------------------------------------------------------------

def test_package_round_trip_keeps_cards_starts_world_and_source(client):
    source = rich_world()
    sid = client.post(IMPORT, json={"document": copy.deepcopy(source)}).json()["id"]
    package = client.get(f"/api/scenarios/{sid}/package").json()
    assert package["format"] == "aidl-scenario" and package["version"] == 1 and package["images"] == {}
    assert package["source"]["document"] == source and package["source"]["format"] == "voyage-v38"
    original = client.get(f"/api/scenarios/{sid}").json()
    assert package["scenario"]["story_cards"] == original["story_cards"]

    as_other(client)  # o pacote é um arquivo: quem importa vira o dono da cópia
    made = client.post("/api/scenarios/import-package", json={"package": package})
    assert made.status_code == 201, made.text
    assert made.json()["has_source"] is True and made.json()["title"] == "Costa do Farol"
    twin_id = made.json()["id"]
    twin = client.get(f"/api/scenarios/{twin_id}").json()
    assert twin["owner"] == "other" and twin["id"] != sid
    for key in ("title", "description", "plot_essentials", "tags", "story_cards", "story_starts"):
        assert twin[key] == original[key], key
    again = client.get(f"/api/scenarios/{twin_id}/package").json()
    assert again["scenario"] == package["scenario"] and again["content_hash"] == package["content_hash"]
    assert again["source"]["sha256"] == package["source"]["sha256"]
    # Com a origem junto, a cópia também exporta de volta sem perda.
    assert client.get(f"/api/scenarios/{twin_id}/world/export-v38").json()["document"] == source
    # Importar de novo nunca sobrescreve.
    assert client.post("/api/scenarios/import-package", json={"package": package}).json()["title"] == "Costa do Farol (2)"


def test_package_of_a_native_scenario_and_bad_files(client):
    sid = new_scenario(client, "Só daqui")
    client.put(f"/api/scenarios/{sid}/world", json={"config": {"rules": "d20", "items": [{"name": "Faca"}]}})
    package = client.get(f"/api/scenarios/{sid}/package").json()
    assert package["source"] is None
    made = client.post("/api/scenarios/import-package", json={"package": package})
    assert made.status_code == 201 and made.json()["title"] == "Só daqui (2)" and made.json()["has_source"] is False
    assert client.get(f"/api/scenarios/{made.json()['id']}/world").json()["config"] == \
        client.get(f"/api/scenarios/{sid}/world").json()["config"]
    assert client.post("/api/scenarios/import-package", json={"package": {"format": "outra-coisa"}}).status_code == 422
    newer = dict(package, version=99)
    assert client.post("/api/scenarios/import-package", json={"package": newer}).status_code == 422
    broken = copy.deepcopy(package)
    broken["scenario"]["world_config"]["items"] = "não é lista"
    assert client.post("/api/scenarios/import-package", json={"package": broken}).status_code == 422
