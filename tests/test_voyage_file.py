"""Importar um arquivo JSON de mundo do Voyage (V38) sem chave e sem rede.

O mundo de exemplo é escrito aqui, à mão; nada vem do Voyage.
"""
from __future__ import annotations

import copy

import httpx
import pytest

from app import auth, db, voyage_creator
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER

PREVIEW = "/api/scenarios/world/import-file/preview"
IMPORT = "/api/scenarios/world/import-file"


def comp(kind, name, **extra):
    return {"components": {kind: {"name": name, "description": f"{name} de teste.", **extra}}}


def sample_world():
    entities = {
        "npcA1": comp("NPC", "Irmã Bruma"),
        "npcA2": comp("NPC", "Irmã Bruma"),
        "locFarol": comp("Location", "Farol Velho", areas={"arLant": True}),
        "arLant": {"components": {"Area": {"name": "Lanterna", "description": "Topo."}}},
        "stCais": {"components": {"StoryStart": {"name": "Chegada", "storyStart": "Você desce no cais."}}},
        "qLuz": {"components": {"Quest": {"name": "Acender a luz", "objectives": ["obSubir"]}}},
        "obSubir": {"components": {"Objective": {"name": "Subir a escada"}}},
        "itLamp": comp("ItemDefinition", "Lamparina"),
        "trLamp": {"components": {"TriggerDefinition": {
            "conditions": [{"type": "action", "query": "pega a lamparina"}],
            "effects": [{"type": "item-add", "item": "itLamp", "quantity": 1}]}}},
        "musica": comp("MusicCue", "Tema do farol"),
        "velho": {"components": {"NPC": {"name": "Esquecido"}, "Archived": {}}},
    }
    return {"world": {"title": "Ilha do Farol", "description": "Uma ilha de teste.", "tags": ["teste"],
                      "initialGameState": {
                          "entities": entities,
                          "storySettings": {"worldBackground": "Névoa constante.", "tone": "calmo"},
                          "successLevelSettings": {"tiers": []}}}}


@pytest.fixture()
def offline(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("a importação de arquivo não pode usar a rede")
    monkeypatch.setattr(httpx, "get", refuse)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", refuse)


def count_scenarios():
    with db.session() as conn:
        return conn.execute("SELECT COUNT(*) FROM scenarios").fetchone()[0]


def test_preview_reports_kept_dropped_and_duplicates_without_writing(client, offline):
    before = count_scenarios()
    r = client.post(PREVIEW, json={"document": sample_world()})
    assert r.status_code == 200, r.text
    report = r.json()
    assert report["ok"] and report["errors"] == []
    assert report["title"] == report["final_title"] == "Ilha do Farol"
    kept = report["preserved"]
    assert kept["story_cards.character"] == 2 and kept["story_cards.location"] == 1
    assert kept["story_starts"] == 1 and kept["quests"] == 1 and kept["triggers"] == 1 and kept["items"] == 1
    assert kept["plot_essentials"] == 1
    assert report["skipped"] == {"MusicCue": 1}
    # successLevelSettings passou a ser lida (faixas de desfecho); só o que ninguém lê aparece aqui.
    assert report["ignored_sections"] == ["storySettings.tone"]
    assert any("npcA1, npcA2" in note for note in report["duplicates"])
    assert "_scenario" not in report and count_scenarios() == before


def test_import_creates_editable_scenario_and_keeps_ids(client, offline):
    r = client.post(IMPORT, json={"document": sample_world()})
    assert r.status_code == 201, r.text
    sid = r.json()["id"]
    scenario = client.get(f"/api/scenarios/{sid}").json()
    assert scenario["owner"] == TEST_AUTH_USER and "Voyage" in scenario["tags"]
    ids = {c["title"] + ":" + c["sheet"]["voyage_id"] for c in scenario["story_cards"]}
    assert {"Irmã Bruma:npcA1", "Irmã Bruma:npcA2", "Farol Velho:locFarol"} <= ids
    farol = next(c for c in scenario["story_cards"] if c["title"] == "Farol Velho")
    # A área também guarda o ID da entidade, para voltar ao mesmo registro na exportação.
    assert farol["sheet"]["areas"] == [{"name": "Lanterna", "voyage_id": "arLant", "description": "Topo."}]
    assert scenario["story_starts"] == [{"id": "stCais", "title": "Chegada", "text": "Você desce no cais."}]
    config = client.get(f"/api/scenarios/{sid}/world").json()["config"]
    quest = config["quests"][0]
    assert quest["id"] == voyage_creator._quest_id("qLuz") and quest["stages"][0]["id"] == "obSubir"
    # Editável como qualquer cenário: a ficha (com a ID) sobrevive a um PUT.
    cards = scenario["story_cards"]
    cards[0]["entry"] = "Editada."
    saved = client.put(f"/api/scenarios/{sid}", json={"story_cards": cards})
    assert saved.status_code == 200, saved.text
    again = client.get(f"/api/scenarios/{sid}").json()["story_cards"]
    assert again[0]["entry"] == "Editada." and again[0]["sheet"]["voyage_id"] == cards[0]["sheet"]["voyage_id"]


def test_reimport_never_overwrites_and_gets_distinct_title(client, offline):
    first = client.post(IMPORT, json={"document": sample_world()}).json()["id"]
    original = client.get(f"/api/scenarios/{first}").json()
    preview = client.post(PREVIEW, json={"document": sample_world()}).json()
    assert preview["final_title"] == "Ilha do Farol (2)" and preview["warnings"]
    second = client.post(IMPORT, json={"document": sample_world()})
    assert second.status_code == 201 and second.json()["id"] != first
    assert client.get(f"/api/scenarios/{second.json()['id']}").json()["title"] == "Ilha do Farol (2)"
    assert client.get(f"/api/scenarios/{first}").json() == original
    assert client.post(IMPORT, json={"document": sample_world()}).json()["final_title"] == "Ilha do Farol (3)"


def test_same_title_from_another_owner_is_not_a_conflict(client, offline):
    client.post(IMPORT, json={"document": sample_world()})
    client.headers["Authorization"] = "Bearer " + auth.make_token("other", TEST_AUTH_SECRET, ttl_h=1)
    r = client.post(IMPORT, json={"document": sample_world()})
    assert r.status_code == 201 and r.json()["final_title"] == "Ilha do Farol"
    assert client.get(f"/api/scenarios/{r.json()['id']}").json()["owner"] == "other"


@pytest.mark.parametrize("wrap", [
    lambda d: {"data": d},
    lambda d: d["world"],
    lambda d: d["world"]["initialGameState"],
])
def test_accepts_documented_wrappers(client, offline, wrap):
    report = client.post(PREVIEW, json={"document": wrap(sample_world())}).json()
    assert report["ok"], report["errors"]
    assert report["preserved"]["story_cards.character"] == 2


@pytest.mark.parametrize("document, needle", [
    ([], "objeto JSON"),
    ({"foo": 1}, "initialGameState"),
    ({"initialGameState": {"entities": {"x": {"name": "sem components"}}}}, "entities.x"),
])
def test_invalid_files_are_reported_and_not_created(client, offline, document, needle):
    before = count_scenarios()
    report = client.post(PREVIEW, json={"document": document}).json()
    assert not report["ok"] and any(needle in e for e in report["errors"]), report["errors"]
    r = client.post(IMPORT, json={"document": document})
    assert r.status_code == 422 and count_scenarios() == before


def test_too_many_starts_are_trimmed_with_warning_on_file_and_creator_api(client, offline, monkeypatch):
    world = sample_world()
    entities = world["world"]["initialGameState"]["entities"]
    for i in range(35):
        entities[f"st{i:02}"] = {"components": {"StoryStart": {"name": f"Início {i}", "storyStart": "Texto."}}}
    report = client.post(PREVIEW, json={"document": copy.deepcopy(world)}).json()
    assert report["ok"] and report["preserved"]["story_starts"] == 30
    assert any("30 primeiros" in w for w in report["warnings"])
    # A Creator API usa o mesmo caminho: corta e avisa em vez de recusar o mundo.
    monkeypatch.setattr(voyage_creator, "fetch", lambda *args: copy.deepcopy(world))
    r = client.post("/api/scenarios/creator/voyage/worlds/abc/import", headers={"X-Voyage-Key": "test"})
    assert r.status_code == 201, r.text
    assert r.json()["preserved"]["story_starts"] == 30 and any("30 primeiros" in w for w in r.json()["warnings"])


def test_odd_starts_and_long_titles_do_not_break_create_or_editor(client, offline):
    world = sample_world()
    entities = world["world"]["initialGameState"]["entities"]
    world["world"]["title"] = "T" * 250
    entities["x" * 90 + "1"] = {"components": {"StoryStart": {"name": "A", "storyStart": "Um."}}}
    entities["x" * 90 + "2"] = {"components": {"StoryStart": {"name": "B", "storyStart": "Dois."}}}
    entities["stBad"] = {"components": {"StoryStart": {"name": "C", "storyStart": {"a": 1}}}}
    entities["obSo"] = {"components": {"Objective": {"description": "Só descrição"}}}
    entities["qLuz"]["components"]["Quest"]["objectives"].append("obSo")
    report = client.post(PREVIEW, json={"document": world}).json()
    assert report["ok"] and "Objective" not in report["skipped"]
    assert any("sem texto" in w for w in report["warnings"])
    first = client.post(IMPORT, json={"document": world})
    second = client.post(IMPORT, json={"document": world})
    assert first.status_code == second.status_code == 201, second.text
    title = second.json()["final_title"]
    assert len(title) == 200 and title.endswith(" (2)")
    scenario = client.get(f"/api/scenarios/{second.json()['id']}").json()
    assert len({s["id"] for s in scenario["story_starts"]}) == len(scenario["story_starts"]) == 3
    assert client.put(f"/api/scenarios/{scenario['id']}", json={"title": scenario["title"]}).status_code == 200


def test_file_size_is_checked_while_reading(client, monkeypatch):
    from app import voyage_file
    monkeypatch.setattr(voyage_file, "MAX_FILE_BYTES", 128)
    response = client.post(PREVIEW, content=iter([b'{"document":"', b'x' * 160, b'"}']),
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 413
