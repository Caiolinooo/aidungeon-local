"""Assistente do Studio (patch no mundo do cenário) e assistente do dono na partida."""

from __future__ import annotations

import copy
import json

import pytest

from app import db, users, world_assist, world_schema
from app.sim import quests, state as sim_state, world

from conftest import TEST_AUTH_USER, add_action, make_adventure

_WORLD = {
    "narrator": "Sempre chove no porto.",
    "items": [
        {"name": "Amuleto da maré", "category": "accessory", "description": "Concha num cordão."},
        {"name": "Carta selada", "category": "readable", "text": "O sino voltou a tocar."},
    ],
    "factions": [{"id": "guarda", "name": "Guarda do Cais"}],
}


def _scenario(owner: str = TEST_AUTH_USER) -> dict:
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Porto", owner=owner, opening_text="O navio atraca.")
        return db.set_scenario_world(conn, scenario["id"], copy.deepcopy(_WORLD))


def _world_of(scenario_id: str) -> dict:
    with db.session() as conn:
        return db.get_scenario(conn, scenario_id)["world_config"]


def _model(monkeypatch, reply) -> list[list[dict]]:
    """O modelo falso devolve `reply` (objeto vira JSON) e guarda o que recebeu."""
    calls: list[list[dict]] = []

    def fake(cfg, messages, **kwargs):
        calls.append(messages)
        return reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    return calls


_PATCH = [
    {"op": "replace", "path": "/items/0/description", "value": "Rachado ao meio."},
    {"op": "add", "path": "/items/-", "value": {"name": "Lanterna de sebo", "category": "tool"}},
    {"op": "remove", "path": "/items/1"},
    {"op": "add", "path": "/ai_tasks/story", "value": "Frases curtas."},
    {"op": "replace", "path": "/narrator", "value": "A chuva parou."},
]


def test_patch_engine_applies_reports_and_refuses():
    patched = world_assist.apply_patch(_WORLD, world_assist.clean_patch(_PATCH))
    assert [row["name"] for row in patched["items"]] == ["Amuleto da maré", "Lanterna de sebo"]
    assert patched["items"][0]["description"] == "Rachado ao meio."
    assert patched["ai_tasks"] == {"story": "Frases curtas."} and patched["narrator"] == "A chuva parou."
    assert _WORLD["items"][0]["description"] == "Concha num cordão."  # o original não muda

    lines = [row["text"] for row in world_assist.summarize(_WORLD, world_assist.clean_patch(_PATCH))]
    assert lines == [
        "Itens › Amuleto da maré: muda description",
        "Itens: adiciona “Lanterna de sebo”",
        "Itens: remove “Carta selada”",
        "Instruções por tarefa da IA: define story",
        "Instruções ao narrador: troca o conteúdo",
    ]
    for bad in ([{"op": "move", "path": "/items/0"}], [{"op": "add", "path": "items"}],
                [{"op": "add", "path": "/mods/-", "value": {}}], [{"op": "replace", "path": "/narrator"}],
                [{"op": "remove", "path": "/"}], "nada"):
        with pytest.raises(world_assist.PatchError):
            world_assist.clean_patch(bad)
    with pytest.raises(world_assist.PatchError, match=r"patch\[0\] \(/items/9\)"):
        world_assist.apply_patch(_WORLD, [{"op": "remove", "path": "/items/9"}])
    with pytest.raises(world_assist.PatchError):
        world_assist.apply_patch(_WORLD, [{"op": "replace", "path": "/items/0/nome/x", "value": 1}])


def test_assist_proposes_without_writing_then_applies_and_undoes(client, monkeypatch):
    scenario = _scenario()
    base = f"/api/scenarios/{scenario['id']}/world/assist"
    calls = _model(monkeypatch, {"reply": "Troquei o amuleto e a chuva.", "patch": _PATCH})
    res = client.post(base, json={"request": "Deixe o amuleto rachado e pare a chuva.",
                                  "history": [{"role": "user", "content": "Oi"},
                                              {"role": "assistant", "content": "Olá, autor."}]})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["reply"] == "Troquei o amuleto e a chuva."
    assert body["patch"] == world_assist.clean_patch(_PATCH)
    assert body["validation"] == {"ok": True, "errors": [], "warnings": []}
    assert [row["text"] for row in body["summary"]][1] == "Itens: adiciona “Lanterna de sebo”"
    assert body["summary"][0]["before"] == "Concha num cordão." and body["summary"][0]["after"] == "Rachado ao meio."
    assert body["config"]["narrator"] == "A chuva parou."
    assert _world_of(scenario["id"]) == _WORLD  # proposta não grava
    # O modelo recebeu o mundo, as seções aceitas, a conversa e o pedido.
    prompt = calls[0][1]["content"]
    assert "0: Amuleto da maré" in prompt and "items (list)" in prompt
    assert "Assistente: Olá, autor." in prompt and "Pedido: Deixe o amuleto rachado" in prompt

    applied = client.post(f"{base}/apply", json={"patch": body["patch"], "request": "Deixe o amuleto rachado."})
    assert applied.status_code == 200, applied.text
    assert _world_of(scenario["id"]) == body["config"]
    entry = applied.json()["entry"]
    assert entry["can_undo"] is True and entry["request"] == "Deixe o amuleto rachado."
    assert entry["summary"][2] == "Itens: remove “Carta selada”"

    # Segunda mudança por cima: só a mais nova pode voltar.
    second = client.post(f"{base}/apply", json={"patch": [{"op": "replace", "path": "/narrator", "value": "Neva."}]})
    assert second.status_code == 200
    log = client.get(f"{base}/log").json()["entries"]
    assert [row["can_undo"] for row in log] == [True, False]
    blocked = client.post(f"{base}/log/{entry['id']}/undo")
    assert blocked.status_code == 409 and "mudou de novo" in blocked.json()["error"]["message"]
    assert client.post(f"{base}/log/{second.json()['entry']['id']}/undo").status_code == 200
    undone = client.post(f"{base}/log/{entry['id']}/undo")
    assert undone.status_code == 200 and undone.json()["config"] == _WORLD
    assert _world_of(scenario["id"]) == _WORLD
    assert client.post(f"{base}/log/{entry['id']}/undo").status_code == 409


def test_assist_reports_invalid_proposals_and_never_saves_them(client, monkeypatch):
    scenario = _scenario()
    base = f"/api/scenarios/{scenario['id']}/world/assist"
    # Patch que aplica mas deixa o mundo inválido.
    _model(monkeypatch, {"reply": "Pronto.", "patch": [{"op": "replace", "path": "/narrator", "value": 7}]})
    body = client.post(base, json={"request": "x"}).json()
    assert body["validation"]["ok"] is False and body["validation"]["errors"] == ["narrator: precisa ser texto"]
    bad = client.post(f"{base}/apply", json={"patch": body["patch"]})
    assert bad.status_code == 422 and _world_of(scenario["id"]) == _WORLD
    # Caminho que não existe.
    _model(monkeypatch, {"reply": "", "patch": [{"op": "remove", "path": "/items/9"}]})
    body = client.post(base, json={"request": "x"}).json()
    assert body["validation"]["ok"] is False and "/items/9" in body["validation"]["errors"][0]
    # Formato que não é patch, resposta que não é JSON, e pergunta sem mudança.
    _model(monkeypatch, {"reply": "", "patch": [{"op": "copy", "path": "/a"}]})
    assert client.post(base, json={"request": "x"}).json()["validation"]["ok"] is False
    _model(monkeypatch, "não sei")
    assert client.post(base, json={"request": "x"}).status_code == 502
    _model(monkeypatch, {"reply": "O mundo tem dois itens.", "patch": []})
    body = client.post(base, json={"request": "Quantos itens há?"}).json()
    assert body["reply"] == "O mundo tem dois itens." and body["patch"] == [] and body["validation"]["ok"] is False

    with db.session() as conn:
        users.create_user(conn, "Bia", "senha-da-bia")
    login = client.post("/api/auth/login", json={"username": "Bia", "password": "senha-da-bia"})
    client.headers["Authorization"] = f"Bearer {login.json()['token']}"
    assert client.post(base, json={"request": "x"}).status_code == 403
    assert client.post(f"{base}/apply", json={"patch": _PATCH}).status_code == 403
    assert client.get(f"{base}/log").status_code == 403


def test_world_schema_is_generated_from_the_world_tables(client):
    res = client.get("/api/scenarios/world/schema")
    assert res.status_code == 200, res.text
    sections = {row["key"]: row for row in res.json()["sections"]}
    assert list(sections) == list(world.KNOWN_KEYS)  # toda chave do mundo, na ordem das tabelas
    items = sections["items"]
    assert items["kind"] == "list" and items["max_rows"] == world._LIST_SECTIONS["items"][2]
    assert items["name_field"] == "name" and items["label"] == "Itens" and items["help"]
    fields = {field["key"]: field for field in items["fields"]}
    assert fields["name"] == {"key": "name", "type": "text", "max_chars": 80}
    assert fields["description"]["max_chars"] == 400 and fields["bonuses"]["type"] == "json"
    assert fields["value"]["type"] == "number" and fields["text"]["max_chars"] == 4000
    assert {f["key"]: f["type"] for f in sections["encounters"]["fields"]}["hostile"] == "bool"
    assert {f["key"]: f["type"] for f in sections["npc_types"]["fields"]}["resistances"] == "tags"
    assert sections["narrator"] == {"key": "narrator", "label": "Instruções ao narrador", "kind": "text",
                                    "help": world_schema.HELP["narrator"], "max_chars": 800,
                                    "example": world.TEMPLATE["narrator"]}
    assert sections["climate"]["options"] == list(world._CLIMATES)
    assert sections["mods"]["kind"] == "managed"
    tasks = {field["key"]: field for field in sections["ai_tasks"]["fields"]}
    assert tasks["story"]["label"] == "Narração" and tasks["image.npc"]["max_chars"] == 400
    # Campos compostos dizem o que têm dentro; escolhas vêm das tabelas do motor.
    shop = {field["key"]: field for field in sections["shops"]["fields"]}
    assert shop["stock"]["type"] == "rows" and [f["key"] for f in shop["stock"]["fields"]] == ["name", "qty", "price"]
    assert shop["faction"]["ref"] == "factions"
    quest = {field["key"]: field for field in sections["quests"]["fields"]}
    assert quest["status"]["options"] == list(quests.STATUSES) and quest["xp"]["type"] == "number"
    assert quest["delivery"]["type"] == "object" and [f["key"] for f in quest["delivery"]["fields"]] == ["npc", "item", "gold"]
    assert {field["key"]: field for field in sections["factions"]["fields"]}["rep"]["type"] == "number"
    modes = {field["key"]: field for field in sections["game_modes"]["fields"]}
    assert modes["difficulty"]["options"] == list(world.DIFFICULTY)
    # O exemplo de cada lista só usa campos que o esquema anuncia.
    for key, row in sections.items():
        if row["kind"] == "list" and "example" in row:
            assert set(row["example"]) <= {field["key"] for field in row["fields"]} | {"text", "value", "weight"}, key


def _save() -> dict:
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    add_action(adv["id"], 0, "start", "O portão está fechado.")
    with db.session() as conn:
        smith = db.insert_card(conn, adv["id"], title="Ferreiro Dorn", type="character", entry="Forja espadas.",
                               voice="M2", sheet='{"status": "dead", "personality": "calado"}')
        captain = db.insert_card(conn, adv["id"], title="Capitão", type="character", entry="Comanda o cais.",
                                 voice="M2")
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        sim["actors"] = {"marina": {"name": "Marina", "hp": 0, "hp_max": 12, "down": True, "dead": False,
                                    "resources": {"gold": 20, "san": None}, "inventory": []}}
        db.set_sim_state(conn, adv["id"], sim)
    return {"id": adv["id"], "smith": smith["id"], "captain": captain["id"]}


def test_save_assistant_proposes_then_applies_through_the_edit_log(client, monkeypatch):
    save = _save()
    base = f"/api/adventures/{save['id']}"
    reply = {"reply": "Posso fazer isso.", "changes": [
        {"kind": "card", "card": "ferreiro", "set": {"status": "alive"}},
        {"kind": "actor", "actor": "Marina", "add": {"gold": 50}, "revive": True},
        {"kind": "card", "card": "Capitão", "set": {"voice": "F1", "entry": "Comanda o cais com mão leve."}},
        {"kind": "card", "card": "Ninguém", "set": {"entry": "x"}},
        {"kind": "actor", "actor": "Marina", "add": {"mana": 3}},
    ]}
    calls = _model(monkeypatch, reply)
    res = client.post(f"{base}/assistant", json={"request": "Reviva o ferreiro, dê 50 moedas à Marina e troque a voz do capitão."})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["reply"] == "Posso fazer isso." and body["ok"] is True
    texts = [row.get("text") or row.get("error") for row in body["changes"]]
    assert texts == [
        "Ferreiro Dorn: estado dead → alive",
        "Marina: ouro 20 → 70; estado caído → de pé",
        "Capitão: voz M2 → F1; texto Comanda o cais. → Comanda o cais com mão leve.",
        "Não achei um card chamado “Ninguém”.",
        "Marina não tem “mana” para mudar.",
    ]
    brief = calls[0][1]["content"]
    assert "Ferreiro Dorn (character), estado dead, voz M2" in brief and "Marina: hp 0/12, caído, gold 20" in brief
    assert client.get(f"{base}/edits").json()["edits"] == []  # proposta não grava
    with db.session() as conn:
        assert json.loads(db.get_card(conn, save["id"], save["smith"])["sheet"])["status"] == "dead"

    applied = client.post(f"{base}/assistant/apply", json={"changes": [row["change"] for row in body["changes"]]})
    assert applied.status_code == 200, applied.text
    out = applied.json()
    assert len(out["applied"]) == 3 and len(out["skipped"]) == 2
    with db.session() as conn:
        smith = db.get_card(conn, save["id"], save["smith"])
        assert json.loads(smith["sheet"]) == {"status": "alive", "personality": "calado"}
        assert db.get_card(conn, save["id"], save["captain"])["voice"] == "F1"
        marina = sim_state.load(db.get_adventure(conn, save["id"]))["actors"]["marina"]
    assert marina["resources"]["gold"] == 70 and marina["down"] is False and marina["hp"] == 1

    edits = client.get(f"{base}/edits").json()["edits"]
    assert len(edits) == 3 and all(edit["can_undo"] for edit in edits)
    assert {edit["id"] for edit in edits} == {row["edit_id"] for row in out["applied"]}
    # Cada mudança volta sozinha: o ouro sai, o ferreiro continua vivo.
    gold = next(edit for edit in edits if edit["label"].startswith("Assistente: Marina"))
    assert client.post(f"{base}/edits/{gold['id']}/undo").status_code == 200
    with db.session() as conn:
        marina = sim_state.load(db.get_adventure(conn, save["id"]))["actors"]["marina"]
        assert marina["resources"]["gold"] == 20 and marina["down"] is True and marina["hp"] == 0
        assert json.loads(db.get_card(conn, save["id"], save["smith"])["sheet"])["status"] == "alive"
        assert len(db.list_actions(conn, save["id"])) == 1  # nenhum turno saiu


def test_save_assistant_refuses_bad_values_and_other_players(client, monkeypatch):
    save = _save()
    base = f"/api/adventures/{save['id']}"
    _model(monkeypatch, {"reply": "", "changes": [
        {"kind": "card", "card": "Capitão", "set": {"status": "voando"}},
        {"kind": "card", "card": "Capitão", "set": {"owner": "eu"}},
        {"kind": "mapa", "x": 1},
    ]})
    body = client.post(f"{base}/assistant", json={"request": "x"}).json()
    assert body["ok"] is False and all("error" in row for row in body["changes"])
    bad = client.post(f"{base}/assistant/apply", json={"changes": [row["change"] for row in body["changes"][:2]]})
    assert bad.status_code == 422 and client.get(f"{base}/edits").json()["edits"] == []

    with db.session() as conn:
        users.create_user(conn, "Bia", "senha-da-bia")
        db.share_adventure(conn, save["id"], "Bia")
    login = client.post("/api/auth/login", json={"username": "Bia", "password": "senha-da-bia"})
    client.headers["Authorization"] = f"Bearer {login.json()['token']}"
    assert client.post(f"{base}/assistant", json={"request": "x"}).status_code == 403
    assert client.post(f"{base}/assistant/apply", json={"changes": [{"kind": "card"}]}).status_code == 403
