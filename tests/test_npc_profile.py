"""Perfil do personagem (job `npc_profile`) e o papel de IA `life`."""

from __future__ import annotations

import json

import httpx
import pytest

from app import db, jobs, llm_client, npc_profile, settings_store
from app.sim import nature
from conftest import make_adventure

TRAITS = ("sociavel", "corajoso", "empatico", "ambicioso", "impulsivo", "leal", "curioso")


def _card(adventure_id: str, title: str, *, type_: str = "character", entry: str = "",
          player: str = "", **sheet: object) -> dict:
    with db.session() as conn:
        return db.insert_card(
            conn, adventure_id, type=type_, title=title, triggers=[title], entry=entry,
            sheet=json.dumps(sheet, ensure_ascii=False) if sheet else "",
            player_username=player,
        )


def _sheet(adventure_id: str, card_id: str) -> dict:
    with db.session() as conn:
        return json.loads(db.get_card(conn, adventure_id, card_id)["sheet"] or "{}")


def _set_sim(adventure_id: str, sim: dict) -> None:
    with db.session() as conn:
        db.set_sim_state(conn, adventure_id, sim)


def _world() -> dict:
    """Porto com dois NPCs, a jogadora (com anel no inventário) e dois locais."""
    adv = make_adventure(title="Porto Velho", description="Vila de pescadores no litoral.")
    tomas = _card(adv["id"], "Tomás", entry="Vampiro que vive no porto.",
                  personality="rancoroso", goals="Quer vingar o irmão.")
    nara = _card(adv["id"], "Nara", entry="Comerciante do mercado.", personality="calorosa")
    lia = _card(adv["id"], "Lia", entry="A heroína.", player="tester")
    casa = _card(adv["id"], "Casa do Porto", type_="location", entry="Casa de madeira.")
    mercado = _card(adv["id"], "Mercado", type_="location", entry="Bancas de peixe.")
    _set_sim(adv["id"], {
        "life": {"day": 3, "minute": 600},
        "actors": {"tester": {"name": "Lia", "inventory": [
            {"name": "Anel de imortalidade", "qty": 1}, {"name": "Pão", "qty": 2}]}},
    })
    return {"adv": adv, "tomas": tomas, "nara": nara, "lia": lia, "casa": casa,
            "mercado": mercado}


# ------------------------------------------------------------------ hash
def test_inputs_hash_ignores_live_fields_and_follows_identity_and_nature():
    """Revisão: o hash mudava com a quantidade de pão e com o fato que a crônica anexa
    ao entry; cada mudança refazia o perfil pago. Agora: título, identidade e natureza."""
    base = {"personality": "calma", "class": "guarda"}
    card = {"id": "c1", "type": "character", "title": "Ada", "entry": "Capitã.",
            "sheet": json.dumps(base)}
    digest = npc_profile.inputs_hash(card, ["Pão", "Água"], ["abençoada"], ["voo"])
    live = {**base, "feelings": [{"kind": "raiva", "intensity": 80}],
            "life": {"mood": "tensa"}, "bonds": {"trust": 90}, "expression": "sorriso",
            "status": "alive", "life_profile": {"source_hash": "x"}}
    same = {**card, "sheet": json.dumps(live)}
    assert npc_profile.inputs_hash(same, ["Água", "Pão"], ["abençoada"], ["voo"]) == digest
    # A crônica mexe em personality e entry quase todo turno: não refaz.
    chatty = {**card, "entry": "Capitã. Brigou com Bruno.",
              "sheet": json.dumps({**base, "personality": "calma; explosiva com Bruno"})}
    assert npc_profile.inputs_hash(chatty, ["Pão", "Água"], ["abençoada"], ["voo"]) == digest
    # Comer um pão (×3 → ×2) e itens comuns não mexem na natureza.
    assert npc_profile.inputs_hash(card, ["Pão", "Água", "Pão"], ["abençoada"], ["voo"]) == digest
    assert npc_profile.inputs_hash(card, ["Pão", "Água"], [], []) == digest
    # Identidade e natureza refazem.
    assert npc_profile.inputs_hash({**card, "sheet": json.dumps({**base, "class": "ferreira"})},
                                   ["Pão", "Água"], ["abençoada"], ["voo"]) != digest
    assert npc_profile.inputs_hash({**card, "title": "Ada Lima"},
                                   ["Pão", "Água"], ["abençoada"], ["voo"]) != digest
    assert npc_profile.inputs_hash({**card, "entry": "Vampira."},
                                   ["Pão", "Água"], ["abençoada"], ["voo"]) != digest
    ring = npc_profile.inputs_hash(card, ["Pão", "Água", "Anel da Imortalidade"], ["abençoada"], ["voo"])
    assert ring != digest
    assert npc_profile.inputs_hash(card, ["Pão", "Água"], ["Bênção: ressuscita uma vez"], []) != digest


def test_old_profiles_are_kept_while_the_nature_still_matches():
    """Perfil da versão anterior do hash não refaz em massa: vale enquanto a natureza bate."""
    card = {"id": "c1", "type": "character", "title": "Ada", "entry": "Capitã.", "sheet": ""}
    digest = npc_profile.inputs_hash(card, [], [], [])
    common = nature.normalize({})
    old = {**card, "sheet": json.dumps({"life_profile": {"source_hash": "hash-antigo", "nature": common}})}
    assert npc_profile.needs_profile(old, digest, nature_now=common) is False
    assert npc_profile.needs_profile(old, digest) is True
    immortal = nature.from_keywords({}, items=["Anel de imortalidade"])
    assert npc_profile.needs_profile(old, digest, nature_now=immortal) is True
    marked = {**card, "sheet": json.dumps({"life_profile": {
        "source_hash": "hash-antigo", "nature": common, "hash_v": npc_profile._HASH_VERSION}})}
    assert npc_profile.needs_profile(marked, digest, nature_now=common) is True


def test_needs_profile_only_for_characters_without_a_matching_hash():
    card = {"id": "c1", "type": "character", "title": "Ada", "entry": "", "sheet": ""}
    digest = npc_profile.inputs_hash(card, [], [], [])
    assert npc_profile.needs_profile(card, digest) is True
    done = {**card, "sheet": json.dumps({"life_profile": {"source_hash": digest}})}
    assert npc_profile.needs_profile(done, digest) is False
    assert npc_profile.needs_profile(done, "outro") is True
    place = {**card, "type": "location"}
    assert npc_profile.needs_profile(place, digest) is False


# ---------------------------------------------------------------- prompt
def test_build_prompt_lists_locations_world_inputs_and_marks_the_player():
    cards = [
        {"id": "c1", "type": "character", "title": "Tomás", "entry": "Vampiro.", "sheet": ""},
        {"id": "c2", "type": "character", "title": "Lia", "entry": "A heroína.", "sheet": "",
         "player_username": "tester"},
    ]
    messages = npc_profile.build_prompt(
        cards, ["Casa do Porto", "Mercado"], "Vila de pescadores.",
        extras={"c2": {"items": ["Anel de imortalidade"], "effects": ["Abençoada"],
                       "powers": ["Voo"]}})
    assert [m["role"] for m in messages] == ["system", "user"]
    system, user = messages[0]["content"], messages[1]["content"]
    for trait in TRAITS:
        assert trait in system
    for kind in ("riqueza", "vinganca", "proteger", "sangue"):
        assert kind in system
    assert "STRICT JSON" in system
    assert "Casa do Porto" in user and "Mercado" in user
    assert "Vila de pescadores." in user
    assert "Tomás" in user and "Lia" in user
    assert "Anel de imortalidade" in user and "Abençoada" in user and "Voo" in user
    assert user.index("player character") > user.index("Lia")


# ------------------------------------------------------------------- run
def test_run_with_good_json_writes_the_profile(tmp_db, monkeypatch):
    w = _world()
    seen: dict = {}

    def fake(_cfg, messages, **kwargs):
        seen.update(kwargs, messages=messages)
        return "```json\n" + json.dumps({"characters": [
            {"name": "tomás", "traits": {"sociavel": 20, "corajoso": 140, "empatico": "muito"},
             "desires": [
                 {"kind": "vingança", "target": "Nara", "intensity": 70,
                  "origin": "Nara humilhou Tomás no mercado diante de todos. " * 5},
                 {"kind": "voar", "target": "", "intensity": 90, "origin": "sonho"},
                 {"kind": "riqueza", "target": "", "intensity": 0, "origin": "dívidas"},
                 {"kind": "fama", "target": "", "intensity": 30, "origin": "x"},
                 {"kind": "amor", "target": "", "intensity": 30, "origin": "y"}],
             "home": "Casa do Porto", "work": "mercado",
             "nature": {"needs": {"fome": "none", "sede": {"replaced_by": "sangue"}},
                        "death": "immortal", "weaknesses": ["luz do sol"], "label": "Vampiro"}},
            {"name": "Nara", "traits": {"empatico": 85}, "desires": [
                {"kind": "proteger", "target": "Lia", "intensity": 60, "origin": "deve a vida"}],
             "home": "Lugar que não existe", "work": "Mercado", "nature": {}},
            {"name": "Lia", "traits": {}, "desires": [
                {"kind": "amor", "target": "Tomás", "intensity": 55, "origin": "olhares"}],
             "home": "", "work": "", "nature": {"death": "mortal"}},
        ]}) + "\n```"

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    result = npc_profile.run(w["adv"]["id"])
    assert result["profiled"] == 3 and result["fallback"] == 0 and result["remaining"] == 0
    assert seen["role"] == "life"

    tomas = _sheet(w["adv"]["id"], w["tomas"]["id"])["life_profile"]
    assert tomas["traits"] == {"sociavel": 20, "corajoso": 100, "empatico": 50, "ambicioso": 50,
                               "impulsivo": 50, "leal": 50, "curioso": 50}
    assert [d["kind"] for d in tomas["desires"]] == ["vinganca", "riqueza", "fama"]
    revenge = tomas["desires"][0]
    assert revenge["target"] == w["nara"]["id"] and revenge["target_name"] == "Nara"
    assert revenge["intensity"] == 70 and revenge["progress"] == 0 and revenge["blocked"] == 0
    assert revenge["since_day"] == 3 and len(revenge["origin"]) <= 120
    assert tomas["desires"][1]["intensity"] == 1
    assert tomas["home"] == w["casa"]["id"] and tomas["work"] == w["mercado"]["id"]
    assert tomas["nature"]["needs"]["sede"] == {"replaced_by": "sangue"}
    assert tomas["nature"]["death"] == "immortal"
    assert "luz do sol" in tomas["nature"]["weaknesses"]
    with db.session() as conn:
        card = db.get_card(conn, w["adv"]["id"], w["tomas"]["id"])
    assert tomas["source_hash"] == npc_profile.inputs_hash(card, [], [], [])
    assert npc_profile.needs_profile(card, tomas["source_hash"]) is False

    nara = _sheet(w["adv"]["id"], w["nara"]["id"])["life_profile"]
    assert nara["traits"]["empatico"] == 85 and nara["home"] == ""
    assert nara["desires"][0]["target"] == "player" and nara["desires"][0]["target_name"] == "Lia"
    assert nara["nature"] == nature.normalize({})

    lia = _sheet(w["adv"]["id"], w["lia"]["id"])["life_profile"]
    assert lia["desires"][0]["target"] == w["tomas"]["id"]
    # O anel no inventário vale mesmo quando a IA diz "mortal".
    assert lia["nature"]["death"] == "immortal"
    assert "item: Anel de imortalidade" in lia["nature"]["sources"]


@pytest.mark.parametrize("reply", ["isto não é JSON", "", '{"characters": "nenhum"}'])
def test_run_with_bad_or_empty_reply_falls_back_to_keywords(tmp_db, monkeypatch, reply):
    w = _world()
    monkeypatch.setattr("app.llm_client.chat_completion", lambda *_a, **_k: reply)
    result = npc_profile.run(w["adv"]["id"])
    assert result["profiled"] == 3 and result["fallback"] == 3
    tomas = _sheet(w["adv"]["id"], w["tomas"]["id"])["life_profile"]
    assert tomas["traits"] == dict.fromkeys(TRAITS, 50)
    assert tomas["nature"]["needs"]["sede"] == {"replaced_by": "sangue"}
    assert [d["kind"] for d in tomas["desires"]] == ["vinganca"]
    assert tomas["home"] == "" and tomas["work"] == ""
    lia = _sheet(w["adv"]["id"], w["lia"]["id"])["life_profile"]
    assert lia["nature"]["death"] == "immortal"
    nara = _sheet(w["adv"]["id"], w["nara"]["id"])["life_profile"]
    assert nara["desires"] == [] and nara["nature"] == nature.normalize({})


def test_run_without_ai_keeps_the_previous_profile_and_redoes_the_nature(tmp_db, monkeypatch):
    adv = make_adventure()
    casa = _card(adv["id"], "Casa", type_="location")
    ada = _card(adv["id"], "Ada", entry="Capitã do navio.", life_profile={
        "traits": {**dict.fromkeys(TRAITS, 50), "corajoso": 90},
        "desires": [{"kind": "fama", "target": "", "target_name": "", "intensity": 40,
                     "progress": 0, "origin": "quer ser lembrada", "since_day": 1,
                     "blocked": 0}],
        "home": casa["id"], "work": "", "nature": nature.normalize({}), "source_hash": "velho",
        "hash_v": npc_profile._HASH_VERSION})

    def down(*_a, **_k):
        raise llm_client.LlmUnreachable("sem servidor")

    monkeypatch.setattr("app.llm_client.chat_completion", down)
    result = npc_profile.run(adv["id"])
    assert result["fallback"] == 1
    got = _sheet(adv["id"], ada["id"])["life_profile"]
    assert got["traits"]["corajoso"] == 90
    assert got["desires"][0]["kind"] == "fama" and got["home"] == casa["id"]
    assert got["source_hash"] != "velho"


def test_run_takes_six_cards_per_batch_and_skips_dead_ones(tmp_db, monkeypatch):
    adv = make_adventure()
    for index in range(8):
        _card(adv["id"], f"NPC {index}")
    dead = _card(adv["id"], "Morto", status="dead")
    calls = []
    monkeypatch.setattr("app.llm_client.chat_completion",
                        lambda _c, messages, **_k: calls.append(messages) or "{}")
    first = npc_profile.run(adv["id"])
    assert first["profiled"] == 6 and first["remaining"] == 2
    assert "Morto" not in calls[0][1]["content"]
    second = npc_profile.run(adv["id"])
    assert second["profiled"] == 2 and second["remaining"] == 0
    assert npc_profile.run(adv["id"]) == {"profiled": 0, "fallback": 0, "remaining": 0}
    assert len(calls) == 2
    assert "life_profile" not in _sheet(adv["id"], dead["id"])


def test_editing_the_card_asks_for_a_new_profile(tmp_db, monkeypatch):
    adv = make_adventure()
    ada = _card(adv["id"], "Ada", personality="calma", **{"class": "guarda"})
    monkeypatch.setattr("app.llm_client.chat_completion", lambda *_a, **_k: "{}")
    npc_profile.run(adv["id"])
    with db.session() as conn:
        assert npc_profile.enqueue_missing(conn, adv["id"]) is None
    sheet = _sheet(adv["id"], ada["id"])
    sheet["personality"] = "furiosa"  # a crônica mexe nisso todo turno: não refaz
    with db.session() as conn:
        db.update_card(conn, adv["id"], ada["id"], {"sheet": json.dumps(sheet)})
        assert npc_profile.enqueue_missing(conn, adv["id"]) is None
    sheet["class"] = "vampira"
    with db.session() as conn:
        db.update_card(conn, adv["id"], ada["id"], {"sheet": json.dumps(sheet)})
        assert npc_profile.enqueue_missing(conn, adv["id"])["type"] == "npc_profile"


# ------------------------------------------------------------------ job
def test_enqueue_missing_queues_one_low_priority_job(tmp_db):
    adv = make_adventure()
    with db.session() as conn:
        assert npc_profile.enqueue_missing(conn, adv["id"]) is None
    _card(adv["id"], "Ada")
    with db.session() as conn:
        job = npc_profile.enqueue_missing(conn, adv["id"])
        assert job["type"] == "npc_profile" and job["ref_id"] == adv["id"]
        assert job["priority"] == jobs.PRIORITY_LIFE_TICK
        assert npc_profile.enqueue_missing(conn, adv["id"]) is None


def test_the_job_runs_through_the_worker(tmp_db, monkeypatch):
    adv = make_adventure()
    ada = _card(adv["id"], "Ada")
    monkeypatch.setattr("app.llm_client.chat_completion", lambda *_a, **_k: json.dumps(
        {"characters": [{"name": "Ada", "traits": {"curioso": 77}}]}))
    assert "npc_profile" in db.JOB_TYPES and "npc_profile" in jobs._EXECUTORS
    with db.session() as conn:
        job = npc_profile.enqueue_missing(conn, adv["id"])
    assert jobs.process_pending() == 1
    with db.session() as conn:
        stored = db.get_job(conn, job["id"])
    assert stored["status"] == "done" and stored["result"]["profiled"] == 1
    assert _sheet(adv["id"], ada["id"])["life_profile"]["traits"]["curioso"] == 77
    assert jobs._deadline_seconds("npc_profile", {}, {}) == 900.0


# ------------------------------------------------------------ papel life
MESSAGES = [{"role": "user", "content": "oi"}]


def test_life_role_uses_the_chronicle_model_when_it_has_none():
    assert "life" in llm_client.ROLES
    cronica = {"base_url": "http://cronica:1/v1", "model_alias": "cronista",
               "api_key": "sk-cronica-1234", "slot": 1}
    cfg = {"base_url": "http://main:1/v1", "model_alias": "main",
           "scheduler": {"role_overrides": {"chronicle": cronica}}}
    life = llm_client.role_config(cfg, "life")
    assert (life["base_url"], life["model_alias"], life["api_key"]) == (
        "http://cronica:1/v1", "cronista", "sk-cronica-1234")
    assert llm_client.slot_for(cfg, "life") == 1
    own = {**cfg, "scheduler": {"role_overrides": {"chronicle": cronica,
                                                   "life": {"model_alias": "vida"}}}}
    mine = llm_client.role_config(own, "life")
    assert (mine["base_url"], mine["model_alias"]) == ("http://main:1/v1", "vida")
    plain = llm_client.role_config({"base_url": "http://main:1/v1", "model_alias": "main"}, "life")
    assert plain["model_alias"] == "main"


def test_life_role_timeout_follows_the_chronicle():
    assert llm_client.role_timeout({}, "life") == 150.0
    assert llm_client.role_timeout({"role_timeouts": {"chronicle": 300}}, "life") == 300.0
    assert llm_client.role_timeout({"role_timeouts": {"chronicle": 300, "life": 90}},
                                   "life") == 90.0


def test_life_role_shares_the_chronicle_slot_on_four_slots():
    captured: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/props"):
            return httpx.Response(200, json={"total_slots": 4})
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "mock"}]})
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    llm_client.invalidate_slot_cache()
    cfg = {"base_url": "http://life-slots:1/v1", "model_alias": "auto", "timeout_seconds": 5}
    reply = llm_client.chat_completion(cfg, MESSAGES, role="life",
                                       transport=httpx.MockTransport(handler))
    assert reply == "ok"
    assert captured[-1]["id_slot"] == 2 and captured[-1]["cache_prompt"] is False


def test_world_group_sets_the_life_model(tmp_db):
    assert settings_store.ROLE_GROUPS["world"] == ("life",)
    with db.session() as conn:
        settings_store.apply_role_groups(conn, {"character": {"model_alias": "cronista"}})
        cfg = settings_store.effective_llm_settings(conn)
    assert llm_client.role_config(cfg, "life")["model_alias"] == "cronista"
    with db.session() as conn:
        settings_store.apply_role_groups(conn, {"world": {"model_alias": "vida"}})
        cfg = settings_store.effective_llm_settings(conn)
        assert settings_store.role_groups(conn)["world"]["model_alias"] == "vida"
    assert llm_client.role_config(cfg, "life")["model_alias"] == "vida"
    assert llm_client.role_config(cfg, "chronicle")["model_alias"] == "cronista"


# --------------------------------------------- revisão: natureza do item e da ficha
def _ring_reply(_cfg, _messages, **_kwargs):
    return json.dumps({"characters": [
        {"name": "Lia", "traits": {}, "desires": [], "home": "", "work": "",
         "nature": {"death": "immortal", "label": "Imortal"}},
        {"name": "Tomás", "nature": {"death": "immortal", "label": "Vampiro",
                                     "needs": {"fome": "none", "sede": {"replaced_by": "sangue"}}}},
    ]})


def test_immortality_from_the_ring_is_not_credited_to_the_sheet(tmp_db, monkeypatch):
    from app.sim import life
    w = _world()
    monkeypatch.setattr("app.llm_client.chat_completion", _ring_reply)
    npc_profile.run(w["adv"]["id"])
    lia = _sheet(w["adv"]["id"], w["lia"]["id"])["life_profile"]["nature"]
    assert lia["death"] == "immortal"
    assert not any(src.startswith("ficha:") for src in lia["sources"])
    assert "item: Anel de imortalidade" in lia["sources"]
    # Tomás é vampiro pela ficha: a IA tem razão e a ficha leva o crédito.
    tomas = _sheet(w["adv"]["id"], w["tomas"]["id"])["life_profile"]["nature"]
    assert tomas["death"] == "immortal" and any(src.startswith("ficha:") for src in tomas["sources"])
    with db.session() as conn:
        adventure = db.get_adventure(conn, w["adv"]["id"])
        card = db.get_card(conn, w["adv"]["id"], w["lia"]["id"])
    sim = adventure["sim_state"]
    actor = sim["actors"]["tester"]
    assert life.player_nature(sim, actor, card)["death"] == "immortal"
    before = npc_profile.inputs_hash(card, *npc_profile.gather_inputs(adventure, card))
    # Perdeu o anel: a imortalidade vai junto, antes mesmo do perfil novo.
    actor["inventory"] = [{"name": "Pão", "qty": 2}]
    assert life.player_nature(sim, actor, card)["death"] == "mortal"
    _set_sim(w["adv"]["id"], sim)
    with db.session() as conn:
        adventure = db.get_adventure(conn, w["adv"]["id"])
    assert npc_profile.inputs_hash(card, *npc_profile.gather_inputs(adventure, card)) != before


def test_prompt_asks_for_the_sources_of_the_nature():
    assert '"sources"' in npc_profile._SYSTEM


def test_player_items_come_from_the_panel_without_a_pack(tmp_db):
    adv = make_adventure()
    lia = _card(adv["id"], "Lia", player="tester")
    with db.session() as conn:
        db.update_adventure_ui_state(conn, adv["id"], {"bag": [
            {"name": "Anel de imortalidade", "qty": 1}, {"name": "Corda", "qty": 2}],
            "hud": [{"label": "Local", "value": "Cais"}]})
        adventure = db.get_adventure(conn, adv["id"])
        card = db.get_card(conn, adv["id"], lia["id"])
    items, _effects, _powers = npc_profile.gather_inputs(adventure, card)
    assert "Anel de imortalidade" in items and "Corda" in items
    with db.session() as conn:
        db.update_adventure_ui_state(conn, adv["id"], {"inventory": [{"name": "Pena de fênix"}],
                                                       "bag": [{"name": "Corda"}]})
        adventure = db.get_adventure(conn, adv["id"])
    items, _effects, _powers = npc_profile.gather_inputs(adventure, card)
    assert items == ["Pena de fênix"]
    nara = _card(adv["id"], "Nara")
    with db.session() as conn:
        npc = db.get_card(conn, adv["id"], nara["id"])
    assert npc_profile.gather_inputs(adventure, npc)[0] == []


def test_enqueue_missing_skips_the_work_when_nothing_changed(tmp_db, monkeypatch):
    adv = make_adventure()
    ada = _card(adv["id"], "Ada")
    monkeypatch.setattr("app.llm_client.chat_completion", lambda *_a, **_k: "{}")
    npc_profile.run(adv["id"])
    calls = []
    real = npc_profile._pending
    monkeypatch.setattr(npc_profile, "_pending", lambda *a, **k: calls.append(1) or real(*a, **k))
    with db.session() as conn:
        assert npc_profile.enqueue_missing(conn, adv["id"]) is None
        assert npc_profile.enqueue_missing(conn, adv["id"]) is None
    assert len(calls) == 1
    sheet = _sheet(adv["id"], ada["id"])
    sheet["race"] = "vampira"
    with db.session() as conn:
        db.update_card(conn, adv["id"], ada["id"], {"sheet": json.dumps(sheet)})
        assert npc_profile.enqueue_missing(conn, adv["id"])["type"] == "npc_profile"
    assert len(calls) == 2
