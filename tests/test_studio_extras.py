"""Bloco de notas do autor, conferência por etapa e chaves de API de autor."""

from __future__ import annotations

import json

from app import api_keys, db, users

from conftest import TEST_AUTH_USER

_BROKEN = {"triggers": [{"id": "t1", "when": [{"fact": "turn", "value": 3}], "apply": [{"type": "event_start", "event_id": "sumiu"}]}]}


def _scenario(owner: str = TEST_AUTH_USER, world: dict | None = None, **fields) -> dict:
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title=fields.pop("title", "Porto"), owner=owner, **fields)
        if world is not None:
            scenario = db.set_scenario_world(conn, scenario["id"], world)
        return scenario


def _as_other(client, name: str = "Bia") -> None:
    with db.session() as conn:
        users.create_user(conn, name, "senha-da-bia")
    login = client.post("/api/auth/login", json={"username": name, "password": "senha-da-bia"})
    client.headers["Authorization"] = f"Bearer {login.json()['token']}"


def test_notes_stay_private_to_the_author_and_out_of_everything_shared(client):
    scenario = _scenario(opening_text="O navio atraca.", description="Um porto.")
    base = f"/api/scenarios/{scenario['id']}"
    assert client.get(f"{base}/notes").json() == {"notes": "", "max_chars": 20000}
    secret = "SEGREDO-DO-AUTOR: o capitão é o traidor."
    saved = client.put(f"{base}/notes", json={"notes": secret})
    assert saved.status_code == 200 and saved.json()["notes"] == secret
    assert client.get(f"{base}/notes").json()["notes"] == secret
    assert client.put(f"{base}/notes", json={"notes": "x" * 20001}).status_code == 422
    # Guardar nota não mexe na data de alteração do cenário.
    with db.session() as conn:
        assert db.get_scenario(conn, scenario["id"])["updated_at"] == scenario["updated_at"]

    # Não sai no cenário, na lista, na publicação nem na aventura criada dele.
    assert secret not in client.get(base).text
    assert secret not in client.get("/api/scenarios").text
    published = client.post("/api/publications", json={"kind": "scenario", "source_id": scenario["id"]})
    assert published.status_code == 201, published.text
    assert "SEGREDO" not in published.text
    with db.session() as conn:
        snapshots = [row["snapshot"] for row in conn.execute("SELECT snapshot FROM publication_versions").fetchall()]
    assert snapshots and all("SEGREDO" not in text for text in snapshots)
    created = client.post("/api/adventures", json={"title": "Mesa", "scenario_id": scenario["id"]})
    assert created.status_code == 201, created.text
    adventure_id = created.json()["id"]
    assert "SEGREDO" not in client.get(f"/api/adventures/{adventure_id}").text
    with db.session() as conn:
        row = conn.execute("SELECT * FROM adventures WHERE id=?", (adventure_id,)).fetchone()
        assert all("SEGREDO" not in str(row[key]) for key in row.keys())
        cards = conn.execute("SELECT * FROM story_cards WHERE adventure_id=?", (adventure_id,)).fetchall()
        assert all("SEGREDO" not in json.dumps(dict(card), default=str) for card in cards)

    _as_other(client)
    assert client.get(f"{base}/notes").status_code == 403
    assert client.put(f"{base}/notes", json={"notes": "invasão"}).status_code == 403
    assert client.get("/api/scenarios/nao-existe/notes").status_code == 404


def test_check_by_stage_warns_in_draft_and_blocks_at_publish(client):
    scenario = _scenario(world=_BROKEN)
    base = f"/api/scenarios/{scenario['id']}"
    draft = client.post(f"{base}/check", json={"stage": "draft"}).json()
    assert draft["ok"] is True and draft["stage"] == "draft" and draft["errors"] == []
    assert draft["warnings"] == [
        "Antes de publicar: Mundo: evento citado e não definido: sumiu",
        "Sem texto de abertura: a história começa em branco.",
        "Sem descrição: o catálogo mostra o cenário sem resumo.",
    ]
    assert client.post(f"{base}/check", json={}).json()["stage"] == "draft"

    publish = client.post(f"{base}/check", json={"stage": "publish"}).json()
    assert publish["ok"] is False
    assert publish["errors"] == ["Mundo: evento citado e não definido: sumiu"]
    assert "Sem descrição: o catálogo mostra o cenário sem resumo." in publish["warnings"]
    assert client.post(f"{base}/check", json={"stage": "final"}).status_code == 400

    # Publicar recusa o bloqueio e nada é publicado.
    refused = client.post("/api/publications", json={"kind": "scenario", "source_id": scenario["id"]})
    assert refused.status_code == 422
    assert refused.json()["error"]["code"] == "not_publishable"
    assert "(1) Mundo: evento citado e não definido: sumiu" in refused.json()["error"]["message"]
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) AS n FROM publications").fetchone()["n"] == 0

    # Corrigido o mundo, a mesma publicação passa.
    fixed = {**_BROKEN, "events": [{"id": "sumiu", "title": "O sumiço", "beats": "O farol apaga.", "target_turns": 3}]}
    assert client.put(f"{base}/world", json={"config": fixed}).status_code == 200
    assert client.post(f"{base}/check", json={"stage": "publish"}).json()["ok"] is True
    assert client.post("/api/publications", json={"kind": "scenario", "source_id": scenario["id"]}).status_code == 201

    _as_other(client)
    assert client.post(f"{base}/check", json={"stage": "draft"}).status_code == 403


def test_api_key_reaches_author_routes_only_and_acts_as_its_owner(client):
    mine = _scenario(title="Meu porto")
    foreign = _scenario(owner="outra-pessoa", title="Porto alheio")
    created = client.post("/api/keys", json={"label": "  editor   de linha de comando "})
    assert created.status_code == 201, created.text
    body = created.json()
    key = body["key"]
    assert key.startswith("aidl_") and len(key) > 40
    assert body["label"] == "editor de linha de comando" and body["prefix"] == key[:9] and body["scope"] == "author"
    listed = client.get("/api/keys").json()
    assert listed["paths"] == ["/api/scenarios", "/api/mods"]
    assert [row["id"] for row in listed["keys"]] == [body["id"]]
    # O texto da chave não fica guardado nem volta na lista.
    assert key not in json.dumps(listed) and "key_hash" not in json.dumps(listed)
    with db.session() as conn:
        stored = conn.execute("SELECT * FROM api_keys").fetchone()
        assert key not in json.dumps(dict(stored)) and stored["last_used_at"] is None

    session = client.headers["Authorization"]
    client.headers["Authorization"] = f"Bearer {key}"
    # Rotas de cenário, mundo e mods: valem, como o dono da chave.
    assert client.get("/api/scenarios").status_code == 200
    made = client.post("/api/scenarios", json={"title": "Criado pela ferramenta", "opening_text": "Começa."})
    assert made.status_code == 201, made.text
    with db.session() as conn:
        assert db.get_scenario(conn, made.json()["id"])["owner"] == TEST_AUTH_USER
    world = client.put(f"/api/scenarios/{mine['id']}/world", json={"config": {"narrator": "Chove."}})
    assert world.status_code == 200, world.text
    assert client.get(f"/api/scenarios/{mine['id']}/notes").status_code == 200
    assert client.get("/api/mods").status_code == 200
    assert client.put(f"/api/scenarios/{foreign['id']}/world", json={"config": {}}).status_code == 403
    # Todo o resto recusa a chave, inclusive criar outra chave.
    for method, path in (("get", "/api/adventures"), ("get", "/api/settings/providers"), ("get", "/api/keys"),
                         ("post", "/api/keys"), ("get", "/api/publications"), ("get", "/api/auth/check"),
                         ("get", "/api/scenariosx"), ("get", "/api/modsx")):
        res = getattr(client, method)(path, **({"json": {}} if method == "post" else {}))
        # Caminho que só parece com o permitido também não aceita a chave.
        assert res.status_code == (404 if path.endswith("x") else 401), (path, res.status_code)
    assert api_keys.path_allowed("/api/scenarios/abc/world") and api_keys.path_allowed("/api/mods")
    assert not api_keys.path_allowed("/api/scenariosx") and not api_keys.path_allowed("/api/modsx/1")
    assert client.post("/api/adventures", json={"title": "x"}).status_code == 401
    with db.session() as conn:
        assert conn.execute("SELECT last_used_at FROM api_keys").fetchone()["last_used_at"]

    # Chave errada ou revogada não entra.
    client.headers["Authorization"] = f"Bearer {key[:-2]}xx"
    assert client.get("/api/scenarios").status_code == 401
    client.headers["Authorization"] = session
    revoked = client.delete(f"/api/keys/{body['id']}")
    assert revoked.status_code == 200 and revoked.json()["keys"][0]["revoked_at"]
    assert client.delete("/api/keys/nao-existe").status_code == 404
    client.headers["Authorization"] = f"Bearer {key}"
    assert client.get("/api/scenarios").status_code == 401


def test_api_keys_belong_to_one_user_and_die_with_the_account(client):
    session = client.headers["Authorization"]
    first = client.post("/api/keys", json={}).json()
    _as_other(client)
    bia_session = client.headers["Authorization"]
    bia_key = client.post("/api/keys", json={"label": "da Bia"}).json()
    # Cada um vê e revoga só as suas.
    assert [row["label"] for row in client.get("/api/keys").json()["keys"]] == ["da Bia"]
    assert client.delete(f"/api/keys/{first['id']}").status_code == 404
    scenario = _scenario(owner="Bia", title="Da Bia")
    client.headers["Authorization"] = f"Bearer {bia_key['key']}"
    assert client.put(f"/api/scenarios/{scenario['id']}/world", json={"config": {}}).status_code == 200
    # Sem a conta, a chave para de valer.
    with db.session() as conn:
        users.delete_user(conn, "Bia")
    assert client.get("/api/scenarios").status_code == 401

    client.headers["Authorization"] = session
    for _ in range(api_keys.MAX_ACTIVE - 1):
        assert client.post("/api/keys", json={}).status_code == 201
    full = client.post("/api/keys", json={})
    assert full.status_code == 409 and full.json()["error"]["code"] == "too_many_keys"
    assert client.delete(f"/api/keys/{first['id']}").status_code == 200
    assert client.post("/api/keys", json={}).status_code == 201
    assert bia_session  # sessão da Bia só serviu para criar a chave dela
