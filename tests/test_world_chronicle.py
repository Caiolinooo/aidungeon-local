"""Crônica do dia (job `world_chronicle`): prosa dos eventos e reflexões."""

from __future__ import annotations

import json
from contextlib import contextmanager

import pytest

from app import db, game_engine, jobs, llm_client, world_chronicle
from conftest import add_action, make_adventure


def _card(adventure_id: str, title: str, **sheet: object) -> dict:
    with db.session() as conn:
        return db.insert_card(
            conn, adventure_id, type="character", title=title, triggers=[title],
            entry=f"{title} vive no porto.",
            sheet=json.dumps(sheet, ensure_ascii=False) if sheet else "",
        )


def _event(eid: str, day: int, minute: int, actors: list[str], kind: str, importance: int,
           text: str, prose: str = "") -> dict:
    return {"id": eid, "day": day, "minute": minute, "place": "", "place_name": "Mercado",
            "actors": actors, "kind": kind, "importance": importance, "text": text,
            "prose": prose, "witnesses": [], "known_by": list(actors), "public": False}


def _life(adventure_id: str) -> dict:
    with db.session() as conn:
        return db.get_adventure(conn, adventure_id)["sim_state"]["life"]


def _world(*, day: int = 3, last_day: int = 1, extra: list[dict] | None = None) -> dict:
    adv = make_adventure()
    add_action(adv["id"], 0, "story", "A chuva cai sobre o porto enquanto Nara fecha a banca.")
    tomas = _card(adv["id"], "Tomás")
    nara = _card(adv["id"], "Nara")
    bento = _card(adv["id"], "Bento", status="dead")
    events = [
        _event("e2-600-0", 2, 600, [tomas["id"], nara["id"]], "briga", 4,
               "Tomás brigou com Nara em Mercado."),
        _event("e2-700-0", 2, 700, [tomas["id"], nara["id"]], "conversa", 2,
               "Tomás conversou com Nara em Mercado."),
        _event("e1-100-0", 1, 100, [tomas["id"]], "fome", 5, "Tomás está passando fome."),
        _event("e2-800-0", 2, 800, [nara["id"]], "negocio", 3, "Nara fechou negócio.",
               prose="Nara vendeu todo o peixe antes do meio-dia."),
        _event("e3-60-0", 3, 60, [nara["id"], bento["id"]], "morte", 3, "Bento morreu."),
        *(extra or []),
    ]
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], {"life": {
            "day": day, "minute": 120, "events": events, "known": [],
            "chronicle": {"last_day": last_day}, "npcs": {}}})
    return {"adv": adv, "tomas": tomas, "nara": nara, "bento": bento}


def _reflections(adventure_id: str) -> list[dict]:
    with db.session() as conn:
        rows = db.list_npc_memories(conn, adventure_id)
    return [row for row in rows if row["kind"] == "reflection"]


# ------------------------------------------------------------------- run
def test_run_with_good_json_writes_prose_reflections_and_last_day(tmp_db, monkeypatch):
    w = _world()
    seen: dict = {}

    def fake(_cfg, messages, **kwargs):
        seen.update(kwargs, messages=messages)
        return json.dumps({
            "events": [
                {"id": "e2-600-0", "prose": "Sob a chuva,\nTomás e Nara trocaram socos no mercado."},
                {"id": "e3-60-0", "prose": "Bento foi encontrado sem vida ao lado de Nara. " * 12},
                {"id": "e2-700-0", "prose": "não foi pedido"},
                {"id": "e9-9-9", "prose": "inventado"},
                {"id": "e2-800-0", "prose": "reescrito"},
            ],
            "reflections": [
                {"name": "tomás", "text": "Nara vai pagar pelo que fez."},
                {"name": "Bento", "text": "morto não pensa"},
                {"name": "Estranho", "text": "quem sou eu"},
                {"name": "Nara", "text": ""},
            ],
        })

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    result = world_chronicle.run(w["adv"]["id"])
    assert result == {"events": 2, "reflections": 1, "last_day": 2}
    assert seen["role"] == "life"
    user = seen["messages"][1]["content"]
    assert "e2-600-0" in user and "e3-60-0" in user
    for skipped in ("e2-700-0", "e1-100-0", "e2-800-0"):
        assert skipped not in user
    assert "A chuva cai sobre o porto" in user
    assert "Tomás" in user and "Nara" in user

    life = _life(w["adv"]["id"])
    by_id = {event["id"]: event for event in life["events"]}
    assert by_id["e2-600-0"]["prose"] == "Sob a chuva, Tomás e Nara trocaram socos no mercado."
    assert by_id["e2-600-0"]["text"] == "Tomás brigou com Nara em Mercado."
    assert 0 < len(by_id["e3-60-0"]["prose"]) <= 300
    assert by_id["e2-700-0"]["prose"] == ""
    assert by_id["e2-800-0"]["prose"] == "Nara vendeu todo o peixe antes do meio-dia."
    assert life["chronicle"]["last_day"] == 2
    memories = _reflections(w["adv"]["id"])
    assert [(row["card_id"], row["text"]) for row in memories] == [
        (w["tomas"]["id"], "Nara vai pagar pelo que fez.")]


@pytest.mark.parametrize("reply", ["isto não é JSON", "", '{"events": "nada"}'])
def test_run_with_bad_or_empty_reply_keeps_the_template_text(tmp_db, monkeypatch, reply):
    w = _world()
    monkeypatch.setattr("app.llm_client.chat_completion", lambda *_a, **_k: reply)
    result = world_chronicle.run(w["adv"]["id"])
    assert result == {"events": 0, "reflections": 0, "last_day": 2}
    life = _life(w["adv"]["id"])
    by_id = {event["id"]: event for event in life["events"]}
    assert by_id["e2-600-0"]["prose"] == ""
    assert by_id["e2-600-0"]["text"] == "Tomás brigou com Nara em Mercado."
    assert life["chronicle"]["last_day"] == 2
    assert _reflections(w["adv"]["id"]) == []


def test_run_without_ai_keeps_the_template_text(tmp_db, monkeypatch):
    w = _world()

    def down(*_a, **_k):
        raise llm_client.LlmUnreachable("sem servidor")

    monkeypatch.setattr("app.llm_client.chat_completion", down)
    assert world_chronicle.run(w["adv"]["id"])["events"] == 0
    assert _life(w["adv"]["id"])["chronicle"]["last_day"] == 2


def test_run_without_eligible_events_makes_no_call(tmp_db, monkeypatch):
    w = _world(last_day=3)

    def boom(*_a, **_k):
        raise AssertionError("não devia chamar a IA")

    monkeypatch.setattr("app.llm_client.chat_completion", boom)
    assert world_chronicle.run(w["adv"]["id"]) == {"events": 0, "reflections": 0, "last_day": 3}
    bare = make_adventure()
    assert world_chronicle.run(bare["id"])["events"] == 0
    # Dia ainda aberto: um npc_day_tick repetido não paga outra crônica.
    same_day = _world(day=2, last_day=1)
    assert world_chronicle.run(same_day["adv"]["id"])["events"] == 0
    assert _life(same_day["adv"]["id"])["events"][0]["prose"] == ""


def test_the_player_does_not_get_a_reflection(tmp_db, monkeypatch):
    w = _world()
    with db.session() as conn:
        lia = db.insert_card(conn, w["adv"]["id"], type="character", title="Lia",
                             entry="A heroína.", player_username="tester")
        sim = db.get_adventure(conn, w["adv"]["id"])["sim_state"]
        sim["life"]["events"].append(_event("e2-50-0", 2, 50, [lia["id"]], "ajuda", 5,
                                            "Lia ajudou alguém."))
        db.set_sim_state(conn, w["adv"]["id"], sim)
    seen: dict = {}

    def fake(_cfg, messages, **_kwargs):
        seen["user"] = messages[1]["content"]
        return json.dumps({"events": [], "reflections": [{"name": "Lia", "text": "Eu ajudei."}]})

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    assert world_chronicle.run(w["adv"]["id"])["reflections"] == 0
    reflect = seen["user"].split("Characters who may reflect:")[1]
    assert "Lia" not in reflect and "Nara" in reflect
    assert "Lia ajudou alguém." in seen["user"]


def test_run_takes_the_eight_most_important_events(tmp_db, monkeypatch):
    extra = [_event(f"e2-{900 + n}-0", 2, 900 + n, [], "fome", 5 if n < 7 else 3,
                    f"Alguém {n} passa fome.") for n in range(9)]
    w = _world(extra=extra)
    seen: dict = {}
    monkeypatch.setattr("app.llm_client.chat_completion",
                        lambda _c, messages, **_k: seen.update(messages=messages) or "{}")
    world_chronicle.run(w["adv"]["id"])
    user = seen["messages"][1]["content"]
    picked = [eid for eid in [f"e2-{900 + n}-0" for n in range(9)] + ["e2-600-0", "e3-60-0"]
              if eid in user]
    assert len(picked) == 8
    assert all(f"e2-{900 + n}-0" in picked for n in range(7))
    assert "e2-600-0" in picked


def test_run_saves_inside_the_append_lock(tmp_db, monkeypatch):
    w = _world()
    used = []
    real = game_engine.appending

    @contextmanager
    def spy(adventure_id):
        used.append(adventure_id)
        with real(adventure_id) as conn:
            yield conn

    monkeypatch.setattr(game_engine, "appending", spy)
    monkeypatch.setattr("app.llm_client.chat_completion", lambda *_a, **_k: json.dumps(
        {"events": [{"id": "e2-600-0", "prose": "Briga feia."}]}))
    world_chronicle.run(w["adv"]["id"])
    assert used == [w["adv"]["id"]]


def test_run_keeps_a_turn_that_landed_during_the_call(tmp_db, monkeypatch):
    w = _world()

    def slow(*_a, **_k):
        # Um turno gravou no meio da chamada: evento novo e outro dia.
        with db.session() as conn:
            sim = db.get_adventure(conn, w["adv"]["id"])["sim_state"]
            sim["life"]["day"] = 4
            sim["life"]["events"].append(_event("e4-10-0", 4, 10, [], "fome", 4, "Novo."))
            db.set_sim_state(conn, w["adv"]["id"], sim)
        return json.dumps({"events": [{"id": "e2-600-0", "prose": "Briga feia."}]})

    monkeypatch.setattr("app.llm_client.chat_completion", slow)
    world_chronicle.run(w["adv"]["id"])
    life = _life(w["adv"]["id"])
    assert life["day"] == 4 and life["events"][-1]["id"] == "e4-10-0"
    assert life["events"][0]["prose"] == "Briga feia."
    assert life["chronicle"]["last_day"] == 2


def test_an_undo_during_the_call_leaves_no_prose_nor_reflections(tmp_db, monkeypatch):
    """O dia foi desfeito no meio da chamada: os eventos lidos sumiram e o dia voltou."""
    w = _world()

    def undo(*_a, **_k):
        with db.session() as conn:
            sim = db.get_adventure(conn, w["adv"]["id"])["sim_state"]
            sim["life"]["day"] = 2
            sim["life"]["events"] = [event for event in sim["life"]["events"]
                                     if event["id"] not in ("e2-600-0", "e3-60-0")]
            db.set_sim_state(conn, w["adv"]["id"], sim)
        return json.dumps({
            "events": [{"id": "e2-600-0", "prose": "Briga feia."},
                       {"id": "e3-60-0", "prose": "Bento morreu ao lado de Nara."}],
            "reflections": [{"name": "Tomás", "text": "Nara vai pagar."}],
        })

    monkeypatch.setattr("app.llm_client.chat_completion", undo)
    result = world_chronicle.run(w["adv"]["id"])
    assert result == {"events": 0, "reflections": 0, "last_day": 1}
    assert _reflections(w["adv"]["id"]) == []
    life = _life(w["adv"]["id"])
    assert life["chronicle"]["last_day"] == 1
    assert all(not event.get("prose") or event["id"] == "e2-800-0" for event in life["events"])


def test_reflections_follow_only_the_events_that_survived(tmp_db, monkeypatch):
    """A briga de Tomás foi desfeita; a morte de Bento ficou: só Nara reflete."""
    w = _world()

    def undo(*_a, **_k):
        with db.session() as conn:
            sim = db.get_adventure(conn, w["adv"]["id"])["sim_state"]
            sim["life"]["events"] = [event for event in sim["life"]["events"] if event["id"] != "e2-600-0"]
            db.set_sim_state(conn, w["adv"]["id"], sim)
        return json.dumps({
            "events": [{"id": "e2-600-0", "prose": "Briga feia."},
                       {"id": "e3-60-0", "prose": "Bento morreu ao lado de Nara."}],
            "reflections": [{"name": "Tomás", "text": "Nara vai pagar."},
                            {"name": "Nara", "text": "Pobre Bento."}],
        })

    monkeypatch.setattr("app.llm_client.chat_completion", undo)
    result = world_chronicle.run(w["adv"]["id"])
    assert result == {"events": 1, "reflections": 1, "last_day": 2}
    assert [row["card_id"] for row in _reflections(w["adv"]["id"])] == [w["nara"]["id"]]


def test_a_canceled_job_writes_nothing(tmp_db, monkeypatch):
    w = _world()
    with db.session() as conn:
        job = world_chronicle.enqueue_if_due(conn, w["adv"]["id"])

    def cancel(*_a, **_k):
        with db.session() as conn:
            db.cancel_job(conn, job["id"], reason="adventure reset")
        return json.dumps({"events": [{"id": "e2-600-0", "prose": "Briga feia."}],
                           "reflections": [{"name": "Tomás", "text": "Nara vai pagar."}]})

    monkeypatch.setattr("app.llm_client.chat_completion", cancel)
    result = world_chronicle.run(w["adv"]["id"], job_id=job["id"])
    assert result["events"] == 0 and result["reflections"] == 0
    assert _reflections(w["adv"]["id"]) == []
    life = _life(w["adv"]["id"])
    assert life["chronicle"]["last_day"] == 1
    assert life["events"][0]["prose"] == ""


# ----------------------------------------------------------- enfileirar
def test_enqueue_if_due_needs_a_finished_day_and_an_eligible_event(tmp_db):
    w = _world(day=2, last_day=1)
    with db.session() as conn:
        assert world_chronicle.enqueue_if_due(conn, w["adv"]["id"]) is None
    w = _world(day=3, last_day=1)
    with db.session() as conn:
        job = world_chronicle.enqueue_if_due(conn, w["adv"]["id"])
        assert job["type"] == "world_chronicle" and job["ref_id"] == w["adv"]["id"]
        assert job["priority"] == jobs.PRIORITY_LIFE_TICK
        assert world_chronicle.enqueue_if_due(conn, w["adv"]["id"]) is None
    bare = make_adventure()
    with db.session() as conn:
        assert world_chronicle.enqueue_if_due(conn, bare["id"]) is None


def test_enqueue_if_due_reads_the_state_in_hand_and_skips_busy_adventures(tmp_db):
    w = _world(day=2, last_day=1)
    with db.session() as conn:
        sim = db.get_adventure(conn, w["adv"]["id"])["sim_state"]
    quiet = json.loads(json.dumps(sim))
    quiet["life"]["day"] = 5
    for event in quiet["life"]["events"]:
        event["importance"] = 1
    with db.session() as conn:
        assert world_chronicle.enqueue_if_due(conn, w["adv"]["id"], state=quiet) is None
        sim["life"]["day"] = 3
        jobs.enqueue(conn, "npc_day_tick", w["adv"]["id"], w["adv"]["id"], {},
                     priority=jobs.PRIORITY_LIFE_TICK)
        assert world_chronicle.enqueue_if_due(conn, w["adv"]["id"], state=sim) is None
    other = _world(day=2, last_day=1)
    with db.session() as conn:
        advanced = db.get_adventure(conn, other["adv"]["id"])["sim_state"]
        advanced["life"]["day"] = 3
        job = world_chronicle.enqueue_if_due(conn, other["adv"]["id"], state=advanced)
    assert job["type"] == "world_chronicle"


# ------------------------------------------------------------------- job
def test_jobs_run_the_chronicle(tmp_db, monkeypatch):
    assert "world_chronicle" in db.JOB_TYPES and "world_chronicle" in jobs._EXECUTORS
    assert "npc_day_tick" in db.JOB_TYPES
    calls = []
    monkeypatch.setattr(world_chronicle, "run",
                        lambda adventure_id, transport=None, *, job_id=None: calls.append(
                            (adventure_id, transport, job_id)) or {"events": 0})
    jobs._EXECUTORS["npc_day_tick"]({"adventure_id": "a1", "id": "j1"}, "tp")
    jobs._EXECUTORS["world_chronicle"]({"adventure_id": "a2", "id": "j2"}, None)
    # O executor passa o id do job: um job cancelado não grava.
    assert calls == [("a1", "tp", "j1"), ("a2", None, "j2")]
    assert jobs._deadline_seconds("world_chronicle", {}, {}) == 900.0


def test_the_chronicle_job_runs_through_the_worker(tmp_db, monkeypatch):
    w = _world()
    monkeypatch.setattr("app.llm_client.chat_completion", lambda *_a, **_k: json.dumps(
        {"events": [{"id": "e2-600-0", "prose": "Briga feia no mercado."}]}))
    with db.session() as conn:
        job = world_chronicle.enqueue_if_due(conn, w["adv"]["id"])
    assert jobs.process_pending() == 1
    with db.session() as conn:
        assert db.get_job(conn, job["id"])["status"] == "done"
    assert _life(w["adv"]["id"])["events"][0]["prose"] == "Briga feia no mercado."
