"""Mente do NPC: cânone, memória do turno, dia e o bloco do narrador."""

from __future__ import annotations

import json

from app import context_builder as cb
from app import db, npc_assets, npc_life, settings_store
from conftest import add_action, make_adventure


def _character(adventure_id: str, **sheet: object) -> dict:
    with db.session() as conn:
        return db.insert_card(
            conn, adventure_id, type="character", title="Ada",
            triggers=["Ada"], entry="Sky captain.", pinned=True,
            sheet=json.dumps(sheet, ensure_ascii=False) if sheet else "",
        )


def test_card_canon_text_includes_the_living_fields():
    rendered = npc_assets.card_canon_text({
        "title": "Ada",
        "entry": "Sky captain.",
        "sheet": json.dumps({
            "humor": "dry jokes",
            "lifestyle": "sleeps on the bridge",
            "sentiments": "wary of the player",
            "life": {"mood": "wary", "activity": "mending a sail"},
        }),
    })
    assert "Humor: dry jokes" in rendered
    assert "Lifestyle: sleeps on the bridge" in rendered
    assert "Sentiments: wary of the player" in rendered
    assert "Mood: wary" in rendered
    assert "Doing: mending a sail" in rendered
    assert rendered.index("Mood: wary") < rendered.index("Humor: dry jokes")
    assert rendered.index("Humor: dry jokes") < rendered.index("Ada: Sky captain.")


def test_run_mind_stores_memory_mood_and_trust_and_keeps_humor(tmp_db, monkeypatch):
    adv = make_adventure()
    card = _character(
        adv["id"], humor="dry jokes",
        bonds={"relationship": 40, "trust": 10, "fear": 15, "desire": 15, "boldness": 40},
    )
    add_action(adv["id"], 0, "story", "Ada hides the compass from you.")

    def fake(_cfg, _messages, **_kwargs):
        return json.dumps({"characters": [{
            "name": "Ada",
            "memory": "Ada hid the compass.",
            "mood": "wary",
            "activity": "watching the door",
            "sentiments": "does not trust the player",
            "expression": "wary glance",
            "bonds": {"trust": 77},
        }]})

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    result = npc_life.run_mind(adv["id"])
    assert result["updated"] == 1
    with db.session() as conn:
        memories = db.list_npc_memories(conn, adv["id"], card["id"])
        stored = json.loads(db.get_card(conn, adv["id"], card["id"])["sheet"])
    assert len(memories) == 1
    assert memories[0]["kind"] == "event"
    assert memories[0]["text"] == "Ada hid the compass."
    assert stored["life"]["mood"] == "wary"
    assert stored["bonds"]["trust"] == 10
    assert stored["expression"] == "wary glance"
    assert stored["humor"] == "dry jokes"
    assert "absolute" not in npc_life._MIND_SYSTEM


def _named(adventure_id: str, title: str, *, player: str = "", **sheet: object) -> dict:
    with db.session() as conn:
        return db.insert_card(
            conn, adventure_id, type="character", title=title,
            triggers=[title], entry=f"{title} works the docks.",
            sheet=json.dumps(sheet, ensure_ascii=False) if sheet else "",
            player_username=player,
        )


def _feelings_of(adventure_id: str, card_id: str) -> list[dict]:
    with db.session() as conn:
        return json.loads(db.get_card(conn, adventure_id, card_id)["sheet"]).get("feelings") or []


def test_run_mind_only_sends_characters_in_the_latest_passage(tmp_db, monkeypatch):
    adv = make_adventure()
    _named(adv["id"], "Ada")
    _named(adv["id"], "Bruno")
    add_action(adv["id"], 0, "story", "Ada hides the compass from you.")
    sent: list[list[dict]] = []

    def fake(_cfg, messages, **_kwargs):
        sent.append(messages)
        return json.dumps({"characters": [{"name": "Ada", "memory": "Ada hid the compass."}]})

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    assert npc_life.run_mind(adv["id"]) == {"updated": 1}
    assert len(sent) == 1
    assert "Ada" in sent[0][1]["content"]
    assert "Bruno" not in sent[0][1]["content"]


def test_run_mind_skips_llm_when_nobody_is_present(tmp_db, monkeypatch):
    adv = make_adventure()
    _named(adv["id"], "Ada")
    add_action(adv["id"], 0, "story", "The wind howls over the empty deck.")
    calls: list[int] = []

    def fake(*_args, **_kwargs):
        calls.append(1)
        raise AssertionError("a mente não devia chamar a IA")

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    assert npc_life.run_mind(adv["id"]) == {"updated": 0}
    assert calls == []


def test_run_mind_stores_feelings_with_target(tmp_db, monkeypatch):
    adv = make_adventure()
    ada = _named(adv["id"], "Ada")
    add_action(adv["id"], 0, "story", "You lie to Ada about the cargo.")

    def fake(_cfg, _messages, **_kwargs):
        return json.dumps({"characters": [{
            "name": "Ada", "memory": "Ada was lied to.",
            "feelings": [
                {"kind": "ressentimento", "intensity": 70, "toward": "player", "cause": "foi enganada"},
                {"kind": "inexistente", "intensity": 50},
            ],
        }]})

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    assert npc_life.run_mind(adv["id"]) == {"updated": 1}
    stored = _feelings_of(adv["id"], ada["id"])
    assert len(stored) == 1
    assert (stored[0]["kind"], stored[0]["toward"], stored[0]["intensity"]) == ("ressentimento", "player", 70)
    assert stored[0]["cause"] == "foi enganada"


def test_mind_feelings_resolve_names_and_keep_three(tmp_db, monkeypatch):
    adv = make_adventure()
    ada = _named(adv["id"], "Ada")
    bruno = _named(adv["id"], "Bruno", status="dead")
    _named(adv["id"], "Rafa", player="hero")
    add_action(adv["id"], 0, "story", "Ada weeps at the grave while you watch.")

    def fake(_cfg, _messages, **_kwargs):
        return json.dumps({"characters": [{
            "name": "Ada", "memory": "Ada mourned.",
            "feelings": [
                {"kind": "Luto", "intensity": 400, "toward": "Bruno"},  # morto ainda é alvo
                {"kind": "gratidão", "intensity": 70, "toward": "Rafa"},  # card do jogador
                {"kind": "culpa", "intensity": 40, "toward": "Ninguém"},  # alvo inexistente
                {"kind": "raiva", "intensity": 30, "toward": "você"},  # passa do teto de 3
            ],
        }]})

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    assert npc_life.run_mind(adv["id"]) == {"updated": 1}
    stored = _feelings_of(adv["id"], ada["id"])
    assert [(f["kind"], f["toward"], f["intensity"]) for f in stored] == [
        ("luto", bruno["id"], 100), ("gratidao", "player", 70), ("culpa", None, 40),
    ]


def _desires_of(adventure_id: str, card_id: str) -> list[dict]:
    with db.session() as conn:
        life = db.get_adventure(conn, adventure_id)["sim_state"].get("life") or {}
    return ((life.get("npcs") or {}).get(card_id) or {}).get("desires") or []


def test_run_mind_applies_one_desire_update_per_character(tmp_db, monkeypatch):
    from app.sim import engine
    adv = make_adventure()
    ada = _named(adv["id"], "Ada")
    bruno = _named(adv["id"], "Bruno")
    add_action(adv["id"], 0, "story", "Bruno humilha Ada no cais.")
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], {"life": {
            "enabled": False, "world_on": True, "day": 2, "minute": 600,
            "npcs": {bruno["id"]: {"desires": [
                {"kind": "riqueza", "intensity": 60, "target": "", "progress": 10}]}}}})

    def fake(_cfg, _messages, **_kwargs):
        return json.dumps({"characters": [
            {"name": "Ada", "memory": "Ada foi humilhada.", "desire_update": [
                {"action": "new", "kind": "vinganca", "target": "Bruno", "amount": 20,
                 "origin": "humilhada no cais"},
                {"action": "new", "kind": "amor", "target": "player", "amount": 10},  # passa de 1
            ]},
            {"name": "Bruno", "memory": "Bruno riu.", "desire_update": [
                {"action": "advance", "kind": "riqueza", "amount": 25}]},
        ]})

    touched = []
    monkeypatch.setattr(engine, "touch_after",
                        lambda _conn, adventure_id, _sim, keys: touched.append((adventure_id, keys)))
    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    assert npc_life.run_mind(adv["id"]) == {"updated": 2}
    wishes = _desires_of(adv["id"], ada["id"])
    assert len(wishes) == 1
    wish = wishes[0]
    assert (wish["kind"], wish["target"], wish["target_name"]) == ("vinganca", bruno["id"], "Bruno")
    assert wish["origin"] == "humilhada no cais" and wish["since_day"] == 2
    assert wish["progress"] == 0 and 1 <= wish["intensity"] <= 100
    assert _desires_of(adv["id"], bruno["id"])[0]["progress"] == 35
    assert touched == [(adv["id"], ("life",))]


def test_mind_desire_update_drops_caps_and_ignores_unknown_kinds(tmp_db, monkeypatch):
    adv = make_adventure()
    ada = _named(adv["id"], "Ada")
    bruno = _named(adv["id"], "Bruno")
    add_action(adv["id"], 0, "story", "Ada perdoa Bruno; Bruno sonha alto.")
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], {"life": {
            "enabled": False, "world_on": True, "day": 3, "minute": 600,
            "npcs": {
                ada["id"]: {"desires": [
                    {"kind": "vinganca", "intensity": 80, "target": bruno["id"], "target_name": "Bruno"},
                    {"kind": "riqueza", "intensity": 40, "target": ""}]},
                bruno["id"]: {"desires": [
                    {"kind": "riqueza", "intensity": 20, "target": ""},
                    {"kind": "status", "intensity": 30, "target": ""},
                    {"kind": "fama", "intensity": 90, "target": ""}]}}}})

    def fake(_cfg, _messages, **_kwargs):
        return json.dumps({"characters": [
            {"name": "Ada", "desire_update": [{"action": "drop", "kind": "vingança", "target": "Bruno"}]},
            {"name": "Bruno", "desire_update": [{"action": "new", "kind": "dominar o mundo", "amount": 30}]},
        ]})

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    npc_life.run_mind(adv["id"])
    assert [w["kind"] for w in _desires_of(adv["id"], ada["id"])] == ["riqueza"]
    assert [w["kind"] for w in _desires_of(adv["id"], bruno["id"])] == ["riqueza", "status", "fama"]

    def fake_new(_cfg, _messages, **_kwargs):
        return json.dumps({"characters": [
            {"name": "Bruno", "desire_update": {"action": "new", "kind": "amor", "target": "Ada",
                                                "amount": 30, "origin": "Ada o perdoou"}}]})

    monkeypatch.setattr("app.llm_client.chat_completion", fake_new)
    npc_life.run_mind(adv["id"])
    kept = _desires_of(adv["id"], bruno["id"])
    # Teto de 3: o novo, mais forte, toma o lugar do mais fraco.
    assert sorted(w["kind"] for w in kept) == ["amor", "fama", "status"]


def test_mind_prompt_asks_for_desire_updates():
    from app.sim import npc_sim
    assert '"desire_update"' in npc_life._MIND_SYSTEM
    assert all(kind in npc_life._MIND_SYSTEM for kind in npc_sim.DESIRE_KINDS)
    assert "At most 1 desire_update" in npc_life._MIND_SYSTEM


def test_mind_prompt_lists_every_feeling_kind():
    from app import npc_feelings
    assert '"feelings"' in npc_life._MIND_SYSTEM
    for kind in npc_feelings.FEELINGS:
        assert kind in npc_life._MIND_SYSTEM
    assert "Up to 3 feelings per character" in npc_life._MIND_SYSTEM


def test_tick_day_advances_and_reflects_after_six_memories(tmp_db, monkeypatch):
    adv = make_adventure()
    card = _character(adv["id"], humor="dry jokes")
    with db.session() as conn:
        for index in range(6):
            db.insert_npc_memory(
                conn, adventure_id=adv["id"], card_id=card["id"],
                kind="event", text=f"Ada counted crate {index}.",
            )

    def fake(_cfg, _messages, **_kwargs):
        return json.dumps({
            "event": "Ada walked the docks after dark.",
            "mood": "tired",
            "activity": "sleeping in the hammock",
            "reflection": "The player keeps secrets.",
        })

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    result = npc_life.tick_day(adv["id"])
    assert result["day"] == 1
    with db.session() as conn:
        stored_adv = db.get_adventure(conn, adv["id"])
        memories = db.list_npc_memories(conn, adv["id"], card["id"])
    assert stored_adv["life_day"] == 1
    assert any(row["kind"] == "reflection" and "secrets" in row["text"] for row in memories)


def test_build_context_includes_the_mind_of_a_present_character(tmp_db):
    adv = make_adventure()
    add_action(adv["id"], 0, "start", "Ada waits on the deck.")
    card = _character(adv["id"], life={"mood": "wary", "activity": "coiling rope"})
    with db.session() as conn:
        db.insert_npc_memory(
            conn, adventure_id=adv["id"], card_id=card["id"],
            kind="event", text="Ada hid the key.",
        )
        actions = db.list_actions(conn, adv["id"])
        cfg = settings_store.runtime_config(conn)
        fresh = db.get_adventure(conn, adv["id"])
        built = cb.build_context(fresh, actions, cfg, conn)
    rendered = "\n".join(message["content"] for message in built.messages)
    assert "[NPC minds]" in rendered
    assert "Ada — wary; coiling rope" in rendered
    assert "Ada hid the key." in rendered
