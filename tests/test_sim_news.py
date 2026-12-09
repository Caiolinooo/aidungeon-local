"""Notícias e boatos do mundo vivo: registro, frases, boca a boca e o que o jogador sabe."""

from __future__ import annotations

import random

from app.sim import news


def _life(day: int = 2, minute: int = 600) -> dict:
    return {
        "day": day,
        "minute": minute,
        "npcs": {
            "c1": {"name": "Tomás"},
            "c2": {"name": "Nara"},
            "c3": {"name": "Iago"},
        },
    }


def _event(kind: str = "conversa", importance: int = 2, **extra) -> dict:
    base = {"kind": kind, "importance": importance, "actors": ["c1", "c2"], "place": "p1", "place_name": "Mercado"}
    base.update(extra)
    return base


class Always:
    def random(self) -> float:
        return 0.0


class Never:
    def random(self) -> float:
        return 0.99


# --- record -----------------------------------------------------------------


def test_record_generates_id_and_fills_defaults():
    life = _life(day=3, minute=75)
    got = news.record(life, _event("briga", importance=3, witnesses=["c3"]))
    assert got["id"] == "e3-75-0"
    assert got is life["events"][-1]
    assert (got["day"], got["minute"]) == (3, 75)
    assert got["prose"] == "" and got["public"] is False
    assert got["text"] == "Tomás brigou com Nara em Mercado."
    # Quem agiu e quem viu já sabem.
    assert set(got["known_by"]) == {"c1", "c2", "c3"}
    second = news.record(life, _event("conversa"))
    assert second["id"] == "e3-75-1"


def test_record_keeps_given_text_and_clamps_importance():
    life = _life()
    got = news.record(life, _event(importance=9, text="Algo estranho.", day=1, minute=30))
    assert got["importance"] == 5 and got["text"] == "Algo estranho."
    assert got["id"] == "e1-30-0"
    low = news.record(life, _event(importance=0))
    assert low["importance"] == 1


def test_record_cap_drops_oldest_unimportant_first():
    life = _life()
    for index in range(news.MAX_EVENTS):
        importance = 5 if index == 0 else (2 if index == 1 else 3)
        news.record(life, _event(importance=importance, day=1, minute=index))
    oldest_low = life["events"][1]["id"]
    oldest = life["events"][0]["id"]
    life["known"] = [{"id": oldest_low, "seen": False}]
    news.record(life, _event(importance=3, day=2, minute=0))
    ids = [event["id"] for event in life["events"]]
    assert len(ids) == news.MAX_EVENTS == 300
    assert oldest_low not in ids and oldest in ids
    # O que o jogador sabia de um evento descartado some junto.
    assert life["known"] == []


def test_record_cap_drops_oldest_when_all_important():
    life = _life()
    for index in range(news.MAX_EVENTS):
        news.record(life, _event(importance=4, day=1, minute=index))
    oldest = life["events"][0]["id"]
    news.record(life, _event(importance=4, day=2, minute=0))
    ids = [event["id"] for event in life["events"]]
    assert len(ids) == 300 and oldest not in ids


# --- template ---------------------------------------------------------------


def test_template_has_portuguese_sentence_for_every_kind():
    names = {"c1": "Tomás", "c2": "Nara"}
    seen = set()
    for kind in news.EVENT_KINDS:
        text = news.template({"kind": kind, "actors": ["c1", "c2"], "place_name": "Mercado"}, names)
        assert text.startswith("Tomás") and text.endswith(".")
        assert "{" not in text and "None" not in text
        seen.add(text)
    assert len(seen) == len(news.EVENT_KINDS)


def test_template_examples_and_fallbacks():
    names = {"c1": "Tomás", "c2": "Nara", "c3": "Iago"}
    assert news.template({"kind": "morte", "actors": ["c1"], "place_name": ""}, names) == "Tomás morreu."
    assert news.template({"kind": "romance", "actors": ["c1", "c2"], "place_name": "Cais"}, names) == (
        "Tomás começou um romance com Nara em Cais."
    )
    trio = {"kind": "conversa", "actors": ["c1", "c2", "c3"]}
    assert news.template(trio, names) == "Tomás conversou com Nara e Iago."
    assert news.template({"kind": "ajuda", "actors": ["c1"]}, names) == "Tomás ajudou alguém."
    assert news.template({"kind": "mudanca", "actors": ["c1"], "place_name": "Vila Nova"}, names) == (
        "Tomás se mudou para Vila Nova."
    )
    assert news.template({"kind": "briga", "actors": ["x9", "c2"]}, names) == "Alguém brigou com Nara."


# --- spread -----------------------------------------------------------------


def test_spread_passes_top_two_unknown_events_between_people_in_same_place():
    life = _life()
    low = news.record(life, _event(importance=1, actors=["c1"], witnesses=[]))
    mid = news.record(life, _event(importance=3, actors=["c1"]))
    top = news.record(life, _event(importance=5, actors=["c1"]))
    passed = news.spread(life, {"p1": ["c1", "c2"], "p2": ["c3"]}, Always())
    assert passed == 2
    assert "c2" in top["known_by"] and "c2" in mid["known_by"]
    assert "c2" not in low["known_by"]
    assert all("c3" not in event["known_by"] for event in life["events"])


def test_spread_respects_chance_and_is_deterministic_with_seed():
    def run(seed: int) -> list[list[str]]:
        life = _life()
        for importance in (1, 2, 3):
            news.record(life, _event(importance=importance, actors=["c1"]))
        news.spread(life, {"p1": ["c1", "c2", "c3"]}, random.Random(seed))
        return [sorted(event["known_by"]) for event in life["events"]]

    assert run(7) == run(7)
    life = _life()
    news.record(life, _event(importance=5, actors=["c1"]))
    assert news.spread(life, {"p1": ["c1", "c2"]}, Never()) == 0
    assert life["events"][0]["known_by"] == ["c1"]


def test_spread_stays_fast_with_forty_people_in_one_place():
    import time

    life = {"day": 1, "minute": 0, "npcs": {}}
    pick = random.Random(1)
    for index in range(news.MAX_EVENTS):
        news.record(life, _event(importance=pick.randint(1, 5), actors=[f"n{pick.randrange(40)}"], minute=index))
    people = [f"n{index}" for index in range(40)]
    start = time.perf_counter()
    for hour in range(24):
        news.spread(life, {"p1": people}, random.Random(hour))
    assert time.perf_counter() - start < 0.5


def test_spread_does_not_chain_rumours_in_the_same_call():
    life = _life()
    event = news.record(life, _event(importance=5, actors=["c1"]))
    news.spread(life, {"p1": ["c1", "c2"], "p2": ["c2", "c3"]}, Always())
    # c2 ouviu agora; só passa adiante na próxima rodada.
    assert "c2" in event["known_by"] and "c3" not in event["known_by"]
    news.spread(life, {"p2": ["c2", "c3"]}, Always())
    assert "c3" in event["known_by"]


# --- player_learns ----------------------------------------------------------


def test_player_learns_at_tavern_what_present_people_know_and_public_news():
    life = _life()
    gossip = news.record(life, _event("roubo", importance=3, actors=["c1", "c2"]))
    public = news.record(life, _event("morte", importance=4, actors=["c3"], public=True))
    news.record(life, _event("conversa", importance=2, actors=["c3"]))  # ninguém presente sabe
    got = news.player_learns(life, place_id="p1", present_ids=["c2"], place_kind="comida_bebida")
    assert set(got) == {gossip["id"], public["id"]}
    assert {item["id"] for item in life["known"]} == set(got)
    assert all(item["seen"] is False for item in life["known"])
    # Já sabe: não aprende de novo.
    assert news.player_learns(life, place_id="p1", present_ids=["c2"], place_kind="comida_bebida") == []


def test_player_learns_at_most_two_most_important_per_call():
    life = _life()
    for importance in (2, 5, 3, 4):
        news.record(life, _event(importance=importance, actors=["c1"]))
    got = news.player_learns(life, place_id="p1", present_ids=["c1"], place_kind="comercio")
    assert len(got) == 2
    learned = {event["importance"] for event in life["events"] if event["id"] in got}
    assert learned == {5, 4}


def test_player_learns_elsewhere_uses_seeded_chance():
    def run(seed: int) -> list[str]:
        life = _life()
        for _ in range(3):
            news.record(life, _event(importance=2, actors=["c1"]))
        return news.player_learns(life, place_id="p1", present_ids=["c1"], place_kind="ermo", seed=seed)

    assert run(11) == run(11)
    results = [len(run(seed)) for seed in range(30)]
    assert all(count <= 2 for count in results)
    # Metade de chance por boato: às vezes aprende menos que na taverna.
    assert any(count < 2 for count in results)


def test_player_learns_public_important_news_anywhere():
    life = _life()
    public = news.record(life, _event("morte", importance=5, actors=["c3"], public=True))
    news.record(life, _event("morte", importance=3, actors=["c2"], public=True))  # pouco importante
    got = news.player_learns(life, place_id="p9", present_ids=[], place_kind="ermo", seed=1)
    assert got == [public["id"]]


# --- known / mark_seen ------------------------------------------------------


def test_known_marks_new_uses_prose_and_lists_latest_learned_first():
    life = _life()
    first = news.record(life, _event("briga", importance=4, actors=["c1", "c2"], day=2, minute=605))
    second = news.record(life, _event("romance", importance=3, actors=["c2", "c3"], day=2, minute=700))
    second["prose"] = "Nara e Iago foram vistos juntos ao luar."
    life["known"] = [{"id": first["id"], "seen": True}, {"id": second["id"], "seen": False}]
    got = news.known(life)
    assert [item["id"] for item in got] == [second["id"], first["id"]]
    assert got[0] == {
        "id": second["id"],
        "day": 2,
        "clock": "11:40",
        "text": "Nara e Iago foram vistos juntos ao luar.",
        "importance": 3,
        "new": True,
    }
    assert got[1]["text"] == "Tomás brigou com Nara em Mercado." and got[1]["new"] is False
    assert len(news.known(life, limit=1)) == 1


def test_known_skips_missing_events_and_handles_empty_life():
    assert news.known({}) == []
    life = _life()
    life["known"] = [{"id": "e9-9-9", "seen": False}]
    assert news.known(life) == []


def test_mark_seen_clears_new_flags():
    life = _life()
    event = news.record(life, _event(importance=4, public=True))
    news.player_learns(life, place_id="p1", present_ids=[], place_kind="ermo")
    assert news.known(life)[0]["new"] is True
    news.mark_seen(life)
    assert life["known"] == [{"id": event["id"], "seen": True}]
    assert news.known(life)[0]["new"] is False
    news.mark_seen({})  # sem notícias não quebra


# --- revisão: teto de quem sabe e boato velho -------------------------------------------


def test_thirty_days_of_gossip_keep_known_by_bounded():
    """Revisão: 2019 ids em 62 eventos em 14 dias; o sim_state foi de 54 KB a 147 KB."""
    life = {"day": 1, "minute": 0, "npcs": {}}
    pick = random.Random(3)
    people = [f"n{index}" for index in range(80)]
    for day in range(1, 31):
        life["day"] = day
        for hour in range(0, 24, 3):
            life["minute"] = hour * 60
            if hour % 6 == 0:
                news.record(life, _event(importance=pick.randint(2, 5), actors=[pick.choice(people)],
                                         witnesses=pick.sample(people, 3)))
            groups = {f"g{i}": pick.sample(people, 12) for i in range(6)}
            news.spread(life, groups, random.Random(day * 100 + hour))
    for event in life["events"]:
        assert len(event["known_by"]) <= news.MAX_KNOWN_BY, event["id"]
        assert set(event["actors"] + event["witnesses"]) <= set(event["known_by"])


def test_old_news_stops_spreading():
    life = _life(day=1, minute=600)
    event = news.record(life, _event(importance=5, actors=["c1"]))
    life["day"] = 5  # quatro dias depois
    assert news.spread(life, {"p1": ["c1", "c2"]}, Always()) == 0
    assert event["known_by"] == ["c1"]
    life["day"] = 4
    assert news.spread(life, {"p1": ["c1", "c2"]}, Always()) == 1


def test_record_caps_known_by_keeping_actors_and_witnesses():
    life = _life()
    crowd = [f"x{i}" for i in range(40)]
    saved = news.record(life, _event(importance=4, actors=["c1"], witnesses=["c2", "c3"], known_by=crowd))
    assert len(saved["known_by"]) == news.MAX_KNOWN_BY
    assert saved["known_by"][:3] == ["c1", "c2", "c3"]
    assert saved["known_by"][-1] == "x39"
