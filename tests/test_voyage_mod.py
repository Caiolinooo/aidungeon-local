"""Mods do Voyage pela API oficial: conversão, versão mais nova, chave salva e contadores."""

from __future__ import annotations

import json

import httpx
import pytest

from app import db, mods, voyage_mod
from app.errors import GameError
from app.sim import state as sim_state, triggers

from conftest import TEST_AUTH_USER

KEY = "sk-voyage-v1-00000000-0000-0000-0000-000000000000"


def _file(path: str, content, removed: bool = False) -> dict:
    return {"path": path, "id": path, "removed": removed,
            "contentJson": None if removed else json.dumps(content)}


SECTIONS = [
    {"field": "aiInstructions", "label": "AI Instructions", "files": [
        _file("ai-instructions/generateNewNPC/custom.json", "Mortos-vivos não falam."),
        _file("ai-instructions/generateStory/custom.json", "Nunca repita a fala do jogador."),
        _file("ai-instructions/generateStory/old.json", None, removed=True),
    ]},
    {"field": "narratorStyle", "label": "Narrator Style", "files": [_file("narrator.json", "Seco e direto.")]},
    {"field": "worldLore", "label": "World Lore", "files": [
        _file("world-lore/clima.json", {"name": "clima", "text": "O clima muda de hora em hora."})]},
    {"field": "nameFilterSettings", "label": "Name Filter Settings", "files": [
        _file("name-filter.json", {"Elara": {"replacements": ["Thea", "Cora", "Thea"]}, "Marcus": None})]},
    {"field": "traits", "label": "Traits", "files": [
        _file("traits/Recognized.json", {"name": "Recognized", "description": "Conhecido na vila.",
                                         "traitNarrativeEffects": "As pessoas sabem o seu nome."})]},
    {"field": "itemTypes", "label": "Items", "files": [
        _file("items/Makarov.json", {"name": "Makarov", "category": "Weapon", "description": "Pistola compacta."})]},
    {"field": "quests", "label": "Quests", "files": [_file("quests/q.json", {"name": "Resgate"})]},
    {"field": "tipSettings", "label": "Tip Settings", "files": [_file("settings/tips.json", {"tips": ["x"]})]},
    {"field": "triggerDefinitions", "label": "Triggers", "files": [
        _file("trigger-definitions/fame_up.json", {
            "name": "fame up", "recurring": True,
            "conditions": [{"type": "story", "query": "O personagem fez algo visto por todos.", "embeddingId": "a"}],
            "effects": [{"type": "write-number", "key": "fame", "operator": "add", "value": 2}]}),
        _file("trigger-definitions/recognized.json", {
            "name": "recognized", "recurring": False,
            "conditions": [{"type": "read-number", "key": "fame", "operator": "greaterThanOrEqual", "value": 4},
                           {"type": "player-traits", "operator": "notContains", "value": "Recognized"}],
            "effects": [{"type": "player-traits", "operator": "add", "value": "Recognized"},
                        {"type": "story", "instruction": "A vila passa a reconhecer o personagem."}]}),
        _file("trigger-definitions/gag.json", {
            "name": "[GAG]", "recurring": True,
            "conditions": [{"type": "action-text", "operator": "contains", "value": "[GAG]"},
                           {"type": "player-traits", "operator": "contains", "value": "Recognized"}],
            "effects": [{"type": "story", "instruction": "A cena vira comédia."},
                        {"type": "quest-init", "operator": "set", "value": "x"}]}),
        _file("trigger-definitions/init.json", {
            "name": "init", "conditions": [{"type": "game-tick", "operator": "equals", "value": 1}],
            "effects": [{"type": "write-number", "key": "fame", "operator": "set", "value": 0}],
            "script": "storage.x = 1"}),
        _file("trigger-definitions/odd.json", {
            "name": "odd", "conditions": [{"type": "location-is", "value": "x"}],
            "effects": [{"type": "story", "instruction": "x"}]}),
    ]},
]


def test_adapt_turns_voyage_sections_into_a_local_package():
    package, skipped = voyage_mod.adapt(SECTIONS)
    clean = mods.normalize_package(package)

    # O estilo segue nas instruções gerais; cada tarefa vai só para o prompt dela.
    assert clean["append"]["ai_instructions"] == "Estilo do narrador:\nSeco e direto."
    assert clean["ai_tasks"] == {"story": "Nunca repita a fala do jogador.", "new_npc": "Mortos-vivos não falam."}
    assert clean["append"]["plot_essentials"] == "O clima muda de hora em hora."
    assert clean["replacements"] == {"Elara": ["Thea", "Cora"]}
    assert [(c["title"], c["type"]) for c in clean["cards"]] == [("Recognized", "other"), ("Makarov", "item")]
    assert "Tipo: Weapon." in clean["cards"][1]["entry"]

    by_id = {row["id"]: row for row in clean["triggers"]}
    assert set(by_id) == {"fame-up", "recognized", "GAG", "traco-Recognized"}
    assert by_id["fame-up"]["apply"] == [{"type": "flag", "name": "fame", "delta": 2}]
    assert by_id["recognized"]["when"] == [
        {"fact": "flag", "op": "gte", "name": "fame", "value": 4},
        {"fact": "flag", "name": "traço:Recognized", "value": False}]
    assert by_id["recognized"]["apply"][0] == {"type": "flag", "name": "traço:Recognized", "value": True}
    assert by_id["GAG"]["when"][0] == {"fact": "semantic", "source": "action",
                                       "query": 'O jogador escreveu "[GAG]" na ação.'}
    assert by_id["GAG"]["apply"] == [{"type": "story", "text": "A cena vira comédia."}]
    # O traço que o mod concede passa a pesar na narração enquanto estiver ativo.
    assert by_id["traco-Recognized"]["recurring"] is True
    assert "As pessoas sabem o seu nome." in by_id["traco-Recognized"]["apply"][0]["text"]

    assert skipped == {"Quests": 1, "gatilhos com script": 1, "gatilhos com condição sem equivalente": 1,
                       "efeitos sem equivalente (o resto do gatilho entrou)": 1}
    assert voyage_mod.summary(skipped).startswith("Não entraram: Quests (1); ")


def test_long_instructions_stop_at_the_budget():
    # Tarefa sem equivalente local continua nas instruções gerais, até o orçamento.
    files = [_file(f"ai-instructions/generateLearnedAbilities/{n}.json", "x" * 3000) for n in range(4)]
    package, skipped = voyage_mod.adapt([{"field": "aiInstructions", "label": "AI", "files": files}])
    assert len(package["append"]["ai_instructions"]) == 6002
    assert skipped == {"instruções além do limite": 2}
    mods.normalize_package(package)
    # Tarefa com equivalente tem o limite dela.
    files = [_file(f"ai-instructions/generateStory/{n}.json", "x" * 1400) for n in range(3)]
    package, skipped = voyage_mod.adapt([{"field": "aiInstructions", "label": "AI", "files": files}])
    assert package["append"]["ai_instructions"] == "" and len(package["ai_tasks"]["story"]) == 2801
    assert skipped == {"instruções além do limite": 1}
    assert mods.normalize_package(package)["ai_tasks"] == package["ai_tasks"]
    assert not voyage_mod.is_empty(package)
    empty, _ = voyage_mod.adapt([{"field": "quests", "label": "Quests", "files": [_file("q.json", {"name": "x"})]}])
    assert voyage_mod.is_empty(empty)


def _api(last: int, calls: list[int]):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer " + KEY
        assert "origin" not in request.headers
        version = int(request.url.params["publishedVersion"])
        calls.append(version)
        if version > last:
            return httpx.Response(404, json={"error": {"message": "Published version not found"}})
        return httpx.Response(200, json={"data": {"sections": [{"field": "v", "label": str(version), "files": []}]}})
    return httpx.MockTransport(handler)


@pytest.mark.parametrize("last", [1, 2, 3, 5, 8])
def test_fetch_reads_the_latest_published_version(last):
    calls: list[int] = []
    version, sections = voyage_mod.fetch("abc_DEF-1", KEY, _api(last, calls))
    assert version == last and sections[0]["label"] == str(last)
    assert len(calls) == len(set(calls)) <= 8


def test_fetch_refuses_a_bad_key_and_reports_an_unpublished_mod():
    with pytest.raises(GameError) as bad:
        voyage_mod.fetch("abc", "sk-other", _api(1, []))
    assert bad.value.status == 400
    with pytest.raises(GameError) as missing:
        voyage_mod.fetch("abc", KEY, _api(0, []))
    assert missing.value.status == 404
    assert voyage_mod.short_id("https://voyage.io/mod/NLx2cZCfKrNd/social-behavior-party-pack") == "NLx2cZCfKrNd"
    with pytest.raises(GameError):
        voyage_mod.short_id("https://voyage.io/world/x y")


def test_key_is_saved_per_user_and_import_creates_a_private_mod(client, monkeypatch):
    assert client.get("/api/voyage/key").json() == {"saved": False, "masked": None}
    url = "https://voyage.io/mod/NLx2cZCfKrNd/social-behavior-party-pack"
    assert client.post("/api/mods/voyage/import", json={"url": url}).status_code == 400
    assert client.put("/api/voyage/key", json={"key": "nope"}).status_code == 400
    saved = client.put("/api/voyage/key", json={"key": KEY}).json()
    assert saved == {"saved": True, "masked": "sk-…0000"}
    with db.session() as conn:
        assert voyage_mod.saved_key(conn, TEST_AUTH_USER) == KEY
        assert voyage_mod.saved_key(conn, "outra") == ""

    seen = {}

    def fetch(ident, key, transport=None):
        seen.update(ident=ident, key=key)
        return 3, SECTIONS

    monkeypatch.setattr(voyage_mod, "fetch", fetch)
    made = client.post("/api/mods/voyage/import", json={
        "url": url, "title": "Pacote social", "description": "NPCs mais amigáveis."})
    assert made.status_code == 201, made.text
    body = made.json()
    assert seen == {"ident": "NLx2cZCfKrNd", "key": KEY}
    assert body["mod"]["visibility"] == "private" and body["voyage_version"] == 3
    assert body["mod"]["contents"]["triggers"] == 4 and body["skipped"]["Quests"] == 1
    description = body["mod"]["description"]
    assert description.startswith("NPCs mais amigáveis.") and description.endswith(url)
    assert "API oficial (versão 3)" in description and "Não entraram:" in description
    assert KEY not in made.text

    monkeypatch.setattr(voyage_mod, "fetch", lambda *a, **k: (1, [SECTIONS[6]]))
    assert client.post("/api/mods/voyage/import", json={"url": url}).status_code == 422
    assert client.put("/api/voyage/key", json={"key": ""}).json()["saved"] is False


def test_counters_marks_and_mixed_triggers_run_in_the_engine(client):
    package, _ = voyage_mod.adapt(SECTIONS)
    made = client.post("/api/mods", json={"title": "Fama", "package": package, "visibility": "private"}).json()
    version_id = made["version"]["id"]
    adventure = client.post("/api/adventures", json={"title": "Aventura"}).json()
    adventure_id = adventure.get("id") or adventure["adventure"]["id"]
    assert client.post(f"/api/adventures/{adventure_id}/mods",
                       json={"mod_version_id": version_id}).status_code == 200
    fame, gag = f"mod:{version_id}:fame-up", f"mod:{version_id}:GAG"

    def candidates() -> set[str]:
        with db.session() as conn:
            sim = sim_state.load(db.get_adventure(conn, adventure_id))
            return set(triggers.narrative_candidates(
                sim, triggers.narrative_facts(conn, adventure_id, sim, TEST_AUTH_USER)))

    def flags() -> dict:
        with db.session() as conn:
            return dict(sim_state.load(db.get_adventure(conn, adventure_id)).get("flags") or {})

    # Sem o traço, o gatilho misto nem chega ao juiz do turno.
    assert candidates() == {fame}
    with db.session() as conn:
        triggers.commit_narrative(conn, adventure_id, TEST_AUTH_USER, [fame, gag], 1)
        triggers.commit_narrative(conn, adventure_id, TEST_AUTH_USER, [fame], 2)
    assert flags() == {"fame": 4}

    # fame >= 4 e sem o traço: o gatilho de estado dá o traço e avisa o narrador.
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adventure_id))
        hits = triggers.refresh(conn, adventure_id, sim, user=TEST_AUTH_USER)
        again = triggers.refresh(conn, adventure_id, sim, user=TEST_AUTH_USER)
        db.set_sim_state(conn, adventure_id, sim)
    # A marca escrita num passe vale a partir do passe seguinte.
    assert [hit["id"].rsplit(":", 1)[1] for hit in hits] == ["recognized"]
    assert [hit["id"].rsplit(":", 1)[1] for hit in again] == ["traco-Recognized"]
    assert flags() == {"fame": 4, "traço:Recognized": True}
    assert any("reconhecer" in line for line in sim["story_queue"])
    assert any("sabem o seu nome" in line for line in sim["story_queue"])
    assert candidates() == {fame, gag}


def test_a_trait_on_the_sheet_counts_as_the_mark():
    sim = {"actors": {}, "flags": {"traço:Banido": False}}
    actor = {"traits": ["Recognized", "Banido"]}
    flags = triggers._flags(sim, actor)
    assert flags == {"traço:Recognized": True, "traço:Banido": False}
    facts = {"flags": {}}
    assert triggers._flag_ok({"name": "fame", "op": "lt", "value": 1}, facts)
    assert triggers._flag_ok({"name": "traço:X", "value": False}, facts)
    assert not triggers._flag_ok({"name": "traço:X", "value": True}, facts)
    assert triggers._flag_ok({"name": "weather", "op": "ne", "value": "harsh"}, facts)


def test_removed_and_replaced_records_become_remove_and_replace(tmp_db):
    """Arquivo removido tira o registro do mundo; arquivo de registro que já existe troca o de lá."""
    sections = [
        {"field": "itemTypes", "label": "Items", "files": [
            _file("items/Makarov.json", {"name": "Makarov", "category": "Weapon", "description": "Pistola compacta."}),
            _file("items/Old_Rifle.json", None, removed=True)]},
        {"field": "skills", "label": "Skills", "files": [_file("skills/Lockpicking.json", None, removed=True)]},
        {"field": "triggerDefinitions", "label": "Triggers", "files": [_file("t/x.json", None, removed=True)]},
    ]
    package, skipped = voyage_mod.adapt(sections)
    clean = mods.normalize_package(package)
    assert skipped == {}
    assert clean["cards"][0]["replace"] is True
    assert clean["patch"] == [{"target": {"section": "items", "title": "Makarov"},
                               "set": {"description": "Pistola compacta."}}]
    assert clean["remove"] == [
        {"target": {"type": "item", "title": "Old Rifle"}},
        {"target": {"section": "items", "title": "Old Rifle"}},
        {"target": {"type": "skill", "title": "Lockpicking"}}]
    only_removals, _ = voyage_mod.adapt(sections[1:2])
    assert not voyage_mod.is_empty(only_removals)

    # No save: a carta e a linha do mundo que já existiam são trocadas e removidas, e voltam.
    from app.sim import world
    with db.session() as conn:
        adventure = db.insert_adventure(conn, title="Save", owner=TEST_AUTH_USER)
        old = db.insert_card(conn, adventure["id"], title="makarov", type="item", entry="Arma velha.")
        rifle = db.insert_card(conn, adventure["id"], title="Old Rifle", type="item", entry="Enferrujado.")
        sim = sim_state.load(db.get_adventure(conn, adventure["id"]))
        world.install(sim, {"items": [{"name": "Makarov", "description": "Antiga."},
                                      {"name": "Old Rifle", "description": "Enferrujado."}]})
        db.set_sim_state(conn, adventure["id"], sim)
        made = mods.publish_mod(conn, TEST_AUTH_USER, title="Armas", package=package)
        applied = mods.apply_version(conn, adventure["id"], made["version"]["id"], TEST_AUTH_USER)
        assert applied["inserted_cards"] == 0
        cards = {card["title"]: card for card in db.list_cards(conn, adventure["id"])}
        assert set(cards) == {"makarov"} and cards["makarov"]["id"] == old["id"]
        assert cards["makarov"]["entry"].startswith("Pistola compacta.")
        items = db.get_adventure(conn, adventure["id"])["sim_state"]["world"]["items"]
        assert items == [{"name": "Makarov", "description": "Pistola compacta."}]

        mods.set_enabled(conn, adventure["id"], made["version"]["id"], False)
        cards = {card["title"]: card for card in db.list_cards(conn, adventure["id"])}
        assert cards["makarov"]["entry"] == "Arma velha." and cards["Old Rifle"]["id"] == rifle["id"]
        assert db.get_adventure(conn, adventure["id"])["sim_state"]["world"]["items"] == [
            {"name": "Makarov", "description": "Antiga."}, {"name": "Old Rifle", "description": "Enferrujado."}]
