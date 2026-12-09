"""Rotas do mundo vivo: HUD (relógio e corpo), view da vida, notícias vistas,
Modo Vida sem efeito, modelo da vida do mundo, perfil na fila ao criar card e
o minuto do jogo no plano de voz. Estados montados à mão, no formato do contrato."""

from __future__ import annotations

import json

import pytest

from app import db, llm_scheduler, npc_profile
from app.sim import life, nature, news, state

from conftest import TEST_AUTH_USER, make_adventure


def _needs(**over) -> dict:
    base = {key: 80 for key in nature.NEED_KEYS}
    base.update(over)
    return base


def _life(**over) -> dict:
    base = {
        "enabled": False, "world_on": True, "day": 3, "minute": 20 * 60 + 15,
        "wage_per_hour": 5, "npcs": {}, "relations": {}, "relations_day": {},
        "weather_override": {"day": 3, "weather": "chuva"},
    }
    base.update(over)
    return base


def _save(adventure_id: str, sim: dict) -> None:
    with db.session() as conn:
        db.set_sim_state(conn, adventure_id, sim)


def _sim(**life_over) -> dict:
    sim = state.empty()
    sim["life"] = _life(**life_over)
    sim["world"] = {"climate": "temperado"}
    sim["rng"] = {"seed": 7}
    return sim


def _player(sim: dict, **actor) -> dict:
    row = {"name": "Ana", "needs": _needs(), "deprivation": {"fome": 0, "sede": 0, "energia": 0}}
    row.update(actor)
    sim.setdefault("actors", {})[state.actor_key(TEST_AUTH_USER)] = row
    return row


# --- HUD -------------------------------------------------------------------------

def test_hud_turns_on_with_the_world_and_shows_clock_and_body(client):
    adv = make_adventure(title="Cais", owner=TEST_AUTH_USER)
    sim = _sim()
    _player(sim, needs=_needs(sede=0, fome=40), deprivation={"fome": 0, "sede": 30, "energia": 0})
    _save(adv["id"], sim)

    hud = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()
    assert hud["engine"] is True
    clock = hud["clock"]
    assert (clock["day"], clock["clock"], clock["hour"]) == (3, "20:15", 20)
    assert (clock["weather"], clock["weather_label"]) == ("chuva", "Chuva")
    assert clock["weekday"] and clock["season"]
    body = hud["body"]
    assert body["stages"][0] == {"need": "sede", "stage": "critico", "label": "Desidratando"}
    assert {"need": "fome", "stage": "leve", "label": "Com fome"} in body["stages"]
    assert body["warnings"] == ["Você está desidratando: 1 dia sem beber."]
    assert body["nature"] == ""
    assert hud["actor"]["name"] == "Ana" and hud["actor"]["hp"] is None


def test_hud_body_reads_the_player_nature_from_the_profile(client):
    adv = make_adventure(title="Noite", owner=TEST_AUTH_USER)
    vampire = {"needs": {"fome": "none", "sede": {"replaced_by": "sangue"}}, "death": "immortal",
               "weaknesses": ["luz do sol"], "label": "Vampiro", "sources": ["ficha: vampiro"]}
    with db.session() as conn:
        db.insert_card(conn, adv["id"], title="Ana", type="character", player_username=TEST_AUTH_USER,
                       sheet=json.dumps({"life_profile": {"nature": vampire}}))
    sim = _sim()
    _player(sim, needs=_needs(fome=0, sede=20))
    _save(adv["id"], sim)

    body = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()["body"]
    assert body["nature"] == nature.describe(vampire) and body["nature"].startswith("Vampiro")
    assert body["stages"] == [{"need": "sede", "stage": "forte", "label": "Com muita sede de sangue"}]
    assert body["warnings"] == []


def test_hud_body_without_profile_uses_keywords_and_inventory(client):
    adv = make_adventure(title="Anel", owner=TEST_AUTH_USER)
    with db.session() as conn:
        db.insert_card(conn, adv["id"], title="Ana", type="character", player_username=TEST_AUTH_USER,
                       sheet=json.dumps({"class": "Guerreira"}))
    sim = _sim()
    _player(sim, inventory=[{"name": "Anel de imortalidade", "qty": 1}])
    _save(adv["id"], sim)

    body = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()["body"]
    assert "imortal" in body["nature"].casefold()
    assert body["stages"] == [] and body["warnings"] == []


def test_hud_stays_off_when_the_world_is_off(client):
    adv = make_adventure(title="Parado", owner=TEST_AUTH_USER)
    sim = _sim(world_on=False)
    _player(sim)
    _save(adv["id"], sim)
    hud = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()
    assert hud["engine"] is False and hud["clock"] is None and hud["body"] is None

    # O mundo desliga a vida pela seção life.
    sim = _sim()
    sim["world"]["life"] = {"enabled": False}
    _save(adv["id"], sim)
    hud = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()
    assert hud["engine"] is False and hud["clock"] is None and hud["body"] is None


def test_hud_without_needs_when_survival_is_off(client):
    adv = make_adventure(title="Sem fome", owner=TEST_AUTH_USER)
    sim = _sim()
    sim["world"]["survival"] = {"enabled": False}
    _player(sim, needs=_needs(sede=0), deprivation={"fome": 0, "sede": 40, "energia": 0})
    _save(adv["id"], sim)
    body = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()["body"]
    assert body == {"stages": [], "warnings": [], "nature": ""}


# --- view da vida ------------------------------------------------------------------

def _event(eid: str, day: int, minute: int, actors: list[str], text: str, **over) -> dict:
    row = {"id": eid, "day": day, "minute": minute, "place": "", "place_name": "", "actors": actors,
           "kind": "conversa", "importance": 2, "text": text, "prose": "", "witnesses": [],
           "known_by": list(actors), "public": False}
    row.update(over)
    return row


def test_sim_view_life_has_world_news_and_npc_details(client):
    adv = make_adventure(title="Vila", owner=TEST_AUTH_USER)
    sim = _sim()
    sim["life"]["npcs"] = {
        "c1": {
            "name": "Tomás", "needs": _needs(sede=41.6), "deprivation": {"fome": 2.5, "sede": 0, "energia": 0},
            "place": "loc-1", "place_name": "Mercado", "activity": "work", "reason": "turno",
            "agenda_next": {}, "pinned_until": 0, "dormant": False,
            "desires": [{"kind": "vinganca", "target": "c2", "target_name": "Nara", "intensity": 70,
                         "progress": 40.4, "origin": "", "since_day": 1, "blocked": 0}],
        },
        # Registro antigo (antes da onda 3): sem sede, sem place_name, lugar genérico.
        "c2": {"name": "Nara", "needs": {"fome": 50, "energia": 60}, "place": "taverna", "activity": "eat"},
    }
    sim["life"]["events"] = [
        _event("e1-60-0", 1, 60, ["c1"], "Tomás conversou com Nara."),
        _event("e1-90-0", 1, 90, ["c2"], "Nara comeu."),
        _event("e2-60-0", 2, 60, ["c1", "c2"], "Tomás brigou com Nara.", kind="briga", importance=3,
               prose="Tomás e Nara trocaram socos no cais."),
        _event("e2-80-0", 2, 80, ["c1"], "Tomás ajudou alguém."),
        _event("e3-10-0", 3, 10, ["c1"], "Tomás fez negócio."),
    ]
    sim["life"]["known"] = [{"id": "e2-60-0", "seen": False}, {"id": "e1-60-0", "seen": True}]
    _save(adv["id"], sim)

    life = client.get(f"/api/adventures/{adv['id']}/sim").json()["life"]
    assert life["world_on"] is True
    assert (life["weather"], life["weather_label"]) == ("chuva", "Chuva")
    assert life["news"] == news.known(sim["life"])
    # Da última ouvida para a primeira; a prosa vence o texto.
    assert [(item["id"], item["new"]) for item in life["news"]] == [("e1-60-0", False), ("e2-60-0", True)]
    assert life["news"][1]["text"] == "Tomás e Nara trocaram socos no cais."

    npcs = {npc["card_id"]: npc for npc in life["npcs"]}
    tomas = npcs["c1"]
    assert tomas["place"] == "loc-1" and tomas["place_name"] == "Mercado"
    assert tomas["desires"] == [{"kind": "vinganca", "label": "Vingança", "target_name": "Nara", "progress": 40}]
    assert tomas["deprivation"] == {"fome": 2.5, "sede": 0, "energia": 0}
    assert set(tomas["needs"]) == set(nature.NEED_KEYS) and tomas["needs"]["sede"] == 42
    # Os 3 últimos, do mais novo para o mais velho; a prosa vence o texto.
    assert tomas["events"] == ["Tomás fez negócio.", "Tomás ajudou alguém.", "Tomás e Nara trocaram socos no cais."]

    nara = npcs["c2"]
    assert nara["place_name"] == "taverna" and nara["desires"] == []
    assert nara["needs"]["sede"] == 80 and nara["deprivation"] == {"fome": 0, "sede": 0, "energia": 0}
    assert nara["events"] == ["Tomás e Nara trocaram socos no cais.", "Nara comeu."]


def test_sim_view_life_without_climate_has_no_weather(client):
    adv = make_adventure(title="Estação", owner=TEST_AUTH_USER)
    sim = _sim()
    sim["world"] = {"climate": "nenhum"}
    _save(adv["id"], sim)
    life = client.get(f"/api/adventures/{adv['id']}/sim").json()["life"]
    assert life["weather"] is None and life["weather_label"] == "" and life["news"] == []
    assert client.get(f"/api/adventures/{adv['id']}/sim/hud").json()["clock"]["weather"] is None


# --- notícias vistas ---------------------------------------------------------------

def test_news_seen_marks_every_known_item(client):
    adv = make_adventure(title="Boatos", owner=TEST_AUTH_USER)
    sim = _sim()
    sim["life"]["events"] = [_event("e1-60-0", 1, 60, ["c1"], "Tomás sumiu.", public=True, importance=4)]
    sim["life"]["known"] = [{"id": "e1-60-0", "seen": False}]
    _save(adv["id"], sim)

    res = client.post(f"/api/adventures/{adv['id']}/sim/news/seen")
    assert res.status_code == 200, res.text
    assert [item["new"] for item in res.json()["news"]] == [False]
    with db.session() as conn:
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert saved["life"]["known"] == [{"id": "e1-60-0", "seen": True}]
    assert client.get(f"/api/adventures/{adv['id']}/sim").json()["life"]["news"][0]["new"] is False

    # Sem relógio ainda: nada a marcar, nada quebra.
    empty = make_adventure(title="Crua", owner=TEST_AUTH_USER)
    res = client.post(f"/api/adventures/{empty['id']}/sim/news/seen")
    assert res.status_code == 200 and res.json()["news"] == []
    other = make_adventure(title="Alheia", owner="outra_pessoa")
    assert client.post(f"/api/adventures/{other['id']}/sim/news/seen").status_code in (403, 404)


# --- Modo Vida antigo ----------------------------------------------------------------

def test_put_life_only_records_the_old_switch(client):
    adv = make_adventure(title="Chave", owner=TEST_AUTH_USER)
    sim = _sim(enabled=True)
    sim["life"]["npcs"] = {"c1": {"name": "Tomás", "needs": _needs()}}
    _save(adv["id"], sim)

    off = client.put(f"/api/adventures/{adv['id']}/sim/life", json={"enabled": False})
    assert off.status_code == 200, off.text
    assert off.json()["life"]["world_on"] is True and off.json()["life"]["enabled"] is False
    with db.session() as conn:
        saved = state.load(db.get_adventure(conn, adv["id"]))["life"]
    assert saved["enabled"] is False and saved["world_on"] is True
    assert saved["npcs"] == sim["life"]["npcs"] and saved["minute"] == sim["life"]["minute"]

    on = client.put(f"/api/adventures/{adv['id']}/sim/life", json={"enabled": True, "wage_per_hour": 99})
    assert on.status_code == 200 and on.json()["life"]["enabled"] is True
    with db.session() as conn:
        assert state.load(db.get_adventure(conn, adv["id"]))["life"]["wage_per_hour"] == 5


def test_time_buttons_follow_the_world_not_the_old_switch(client):
    adv = make_adventure(title="Relógio", owner=TEST_AUTH_USER)
    sim = _sim(enabled=False, minute=600)
    _save(adv["id"], sim)
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 60, "activity": "other"})
    assert res.status_code == 200, res.text
    assert res.json()["life"]["minute"] == 660

    off = make_adventure(title="Sem mundo", owner=TEST_AUTH_USER)
    sim = _sim(minute=600)
    sim["world"]["life"] = {"enabled": False}
    _save(off["id"], sim)
    res = client.post(f"/api/adventures/{off['id']}/sim/life/advance", json={"minutes": 60, "activity": "other"})
    assert res.status_code == 409 and res.json()["error"]["code"] == "life_disabled"


# --- botões de tempo gravam o que o mundo viveu ----------------------------------------

def _dying_of_thirst(adventure_id: str, *, pack: str = "", inventory: list | None = None) -> None:
    """Jogador a meia hora de morrer de sede (72 h em zero), já migrado."""
    sim = _sim(minute=600, migrated=life.MIGRATION)
    sim["pack"] = pack
    _player(sim, needs=_needs(sede=0), deprivation={"fome": 0, "sede": 71.5, "energia": 0})
    _save(adventure_id, sim)
    with db.session() as conn:
        db.insert_card(conn, adventure_id, type="character", title="Ana",
                       sheet=json.dumps({"inventory": inventory or []}),
                       player_username=TEST_AUTH_USER)


def _loaded(adventure_id: str) -> dict:
    with db.session() as conn:
        return state.load(db.get_adventure(conn, adventure_id))


def test_time_button_thirst_death_ends_the_adventure(client):
    adv = make_adventure(title="Deserto", owner=TEST_AUTH_USER)
    _dying_of_thirst(adv["id"])
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 60, "activity": "other"})
    assert res.status_code == 200, res.text
    sim = _loaded(adv["id"])
    assert sim["ended"]["result"] == "lose"
    assert sim["actors"][state.actor_key(TEST_AUTH_USER)]["dead"] is True


def test_time_button_thirst_death_respects_the_player_nature(client):
    adv = make_adventure(title="Deserto", owner=TEST_AUTH_USER)
    _dying_of_thirst(adv["id"], inventory=["Anel de imortalidade"])
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 60, "activity": "other"})
    assert res.status_code == 200, res.text
    sim = _loaded(adv["id"])
    assert not sim.get("ended")
    assert any("não pode morrer: Anel de imortalidade" in row for row in sim.get("story_queue") or [])


def test_action_button_thirst_death_ends_the_adventure(client):
    adv = make_adventure(title="Arena", owner=TEST_AUTH_USER)
    _dying_of_thirst(adv["id"], pack="d20")
    res = client.post(f"/api/adventures/{adv['id']}/sim/action", json={"kind": "rest", "minutes": 60})
    assert res.status_code == 200, res.text
    assert _loaded(adv["id"])["ended"]["result"] == "lose"


def test_action_button_fall_passes_through_the_player_nature(client, monkeypatch):
    from app.routes import sim as sim_routes
    from app.sim import rules

    adv = make_adventure(title="Arena", owner=TEST_AUTH_USER)
    _dying_of_thirst(adv["id"], pack="d20", inventory=["Anel de imortalidade"])
    sim = _loaded(adv["id"])
    sim["actors"][state.actor_key(TEST_AUTH_USER)]["deprivation"]["sede"] = 0
    _save(adv["id"], sim)

    def knocked_out(sim, pack, raw, key, cards, penalty, rng):
        sim["actors"][key]["hp"] = 0
        sim["actors"][key]["down"] = True
        return rules.Resolution()

    monkeypatch.setattr(sim_routes.rules, "resolve", knocked_out)
    res = client.post(f"/api/adventures/{adv['id']}/sim/action", json={"kind": "rest", "minutes": 5})
    assert res.status_code == 200, res.text
    sim = _loaded(adv["id"])
    assert not sim.get("ended")
    actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
    assert not actor.get("down") and not actor.get("dead")
    assert any("não pode morrer: Anel de imortalidade" in row for row in sim.get("story_queue") or [])


@pytest.mark.parametrize(("inventory", "filled"), [([], False), (["Cantil de água"], True)],
                         ids=["sem-agua", "cantil"])
def test_drink_button_needs_water_at_hand(client, inventory, filled):
    adv = make_adventure(title="Deserto", owner=TEST_AUTH_USER)
    _dying_of_thirst(adv["id"], inventory=inventory)
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 15, "activity": "drink"})
    # Sem água, o botão recusa e o tempo não passa (antes passava calado).
    assert res.status_code == (200 if filled else 409), res.text
    actor = _loaded(adv["id"])["actors"][state.actor_key(TEST_AUTH_USER)]
    assert (actor["needs"]["sede"] > 50) is filled
    assert not actor.get("dead")


def test_time_button_writes_relations_to_the_sheets(client):
    adv = make_adventure(title="Vila", owner=TEST_AUTH_USER)
    with db.session() as conn:
        tom = db.insert_card(conn, adv["id"], type="character", title="Tomás", sheet="{}")
        bia = db.insert_card(conn, adv["id"], type="character", title="Bia", sheet="{}")
    sim = _sim(minute=600)
    sim["life"]["relations"] = {f"{tom['id']}|{bia['id']}": 60}
    _save(adv["id"], sim)
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 30, "activity": "other"})
    assert res.status_code == 200, res.text
    assert _loaded(adv["id"])["life"]["relations"] == {}
    with db.session() as conn:
        sheet = json.loads(db.get_card(conn, adv["id"], tom["id"])["sheet"])
    assert sheet["relations"][bia["id"]]["affinity"] == 80


# --- modelo da vida do mundo ------------------------------------------------------------

@pytest.fixture()
def admin(client, admin_token):
    client.headers["Authorization"] = f"Bearer {admin_token}"
    return client


def test_world_group_shows_the_chronicle_model_when_it_has_none(admin):
    listed = admin.get("/api/settings/llm/roles").json()
    main = listed["main"]
    assert listed["groups"]["world"]["roles"] == ["life"]
    assert listed["groups"]["world"]["effective"] == {"base_url": main["base_url"], "model_alias": main["model_alias"]}

    saved = admin.put("/api/settings/llm/roles", json={"groups": {
        "character": {"base_url": "http://127.0.0.1:1250/v1", "model_alias": "cronista"}}}).json()
    world = saved["groups"]["world"]
    assert world["own"] is False
    assert world["effective"] == {"base_url": "http://127.0.0.1:1250/v1", "model_alias": "cronista"}

    saved = admin.put("/api/settings/llm/roles", json={"groups": {"world": {"model_alias": "vida"}}}).json()
    world = saved["groups"]["world"]
    assert world["own"] is True
    assert world["effective"] == {"base_url": main["base_url"], "model_alias": "vida"}


def test_life_role_waits_behind_the_other_aux_roles():
    assert llm_scheduler.PRIORITIES["life"] == 7
    assert llm_scheduler.PRIORITIES["life"] > max(
        value for role, value in llm_scheduler.PRIORITIES.items() if role != "life")


# --- perfil na fila ao criar ou editar card -------------------------------------------

def test_character_card_create_and_edit_queue_the_profile(client, monkeypatch):
    adv = make_adventure(title="Elenco", owner=TEST_AUTH_USER)
    calls: list[str] = []
    real = npc_profile.enqueue_missing

    def spy(conn, adventure_id):
        calls.append(adventure_id)
        return real(conn, adventure_id)

    monkeypatch.setattr(npc_profile, "enqueue_missing", spy)
    made = client.post(f"/api/adventures/{adv['id']}/cards",
                       json={"title": "Tomás", "type": "character", "entry": "Guarda do porto."})
    assert made.status_code == 201, made.text
    assert calls == [adv["id"]]
    with db.session() as conn:
        assert db.find_active_job(conn, "npc_profile", adv["id"]) is not None

    edited = client.patch(f"/api/adventures/{adv['id']}/cards/{made.json()['id']}",
                          json={"entry": "Guarda do porto, vampiro."})
    assert edited.status_code == 200, edited.text
    assert calls == [adv["id"], adv["id"]]

    place = client.post(f"/api/adventures/{adv['id']}/cards", json={"title": "Cais", "type": "location"})
    assert place.status_code == 201 and calls == [adv["id"], adv["id"]]


def test_card_routes_survive_a_failing_profile_queue(client, monkeypatch):
    adv = make_adventure(title="Frágil", owner=TEST_AUTH_USER)

    def boom(conn, adventure_id):
        raise RuntimeError("fila caiu")

    monkeypatch.setattr(npc_profile, "enqueue_missing", boom)
    made = client.post(f"/api/adventures/{adv['id']}/cards", json={"title": "Nara", "type": "character"})
    assert made.status_code == 201, made.text
    edited = client.patch(f"/api/adventures/{adv['id']}/cards/{made.json()['id']}", json={"entry": "Pescadora."})
    assert edited.status_code == 200, edited.text
    with db.session() as conn:
        assert db.get_card(conn, adv["id"], made.json()["id"])["entry"] == "Pescadora."


# --- voz: o decaimento dos sentimentos usa o minuto do jogo ------------------------------

def test_tts_plan_passes_the_game_minute_to_emotions(client, monkeypatch):
    from app import npc_bonds

    adv = make_adventure(title="Voz", owner=TEST_AUTH_USER)
    with db.session() as conn:
        db.insert_card(conn, adv["id"], title="Marina", type="character")
    _save(adv["id"], _sim(day=2, minute=600))
    seen: list = []

    def fake(cards, text, *, now=None):
        seen.append(now)
        return {}

    monkeypatch.setattr(npc_bonds, "emotions_for_cards", fake)
    res = client.post("/api/tts/plan", json={"adventure_id": adv["id"], "text": '"Oi", disse Marina.'})
    assert res.status_code == 200, res.text
    assert seen == [1440 + 600]
    with db.session() as conn:
        # Só leitura: a cópia não grava nada.
        assert state.load(db.get_adventure(conn, adv["id"]))["life"]["minute"] == 600


# --- fim da aventura: tempo recusado, reabrir revive, HUD mostra a morte ----------------

_ENDED = "A aventura terminou. O dono pode reabri-la no Diário."


def _died_of_thirst(client, adventure_id: str, inventory: list | None = None) -> None:
    _dying_of_thirst(adventure_id, inventory=inventory)
    res = client.post(f"/api/adventures/{adventure_id}/sim/life/advance", json={"minutes": 60, "activity": "other"})
    assert res.status_code == 200, res.text
    assert _loaded(adventure_id)["ended"]["result"] == "lose"


@pytest.mark.parametrize(("path", "body"), [
    ("life/advance", {"minutes": 60, "activity": "other"}),
    ("life/step", {"minutes": 60}),
    ("life/catchup", {"minutes": 120, "key": "manual:1"}),
], ids=["advance", "step", "catchup"])
def test_time_routes_refuse_after_the_end(client, path, body):
    adv = make_adventure(title="Fim", owner=TEST_AUTH_USER)
    _died_of_thirst(client, adv["id"])
    before = _loaded(adv["id"])["life"]
    res = client.post(f"/api/adventures/{adv['id']}/sim/{path}", json=body)
    assert res.status_code == 409, res.text
    assert res.json()["error"]["code"] == "adventure_ended"
    assert res.json()["error"]["message"] == _ENDED
    assert _loaded(adv["id"])["life"] == before


def test_reopen_after_a_defeat_brings_the_player_back(client):
    adv = make_adventure(title="Deserto", owner=TEST_AUTH_USER)
    _died_of_thirst(client, adv["id"], inventory=["Cantil de água"])
    with db.session() as conn:
        card = db.player_character(conn, adv["id"], TEST_AUTH_USER)
    assert json.loads(card["sheet"])["status"] == "dead"

    res = client.post(f"/api/adventures/{adv['id']}/sim/ending", json={"reopen": True})
    assert res.status_code == 200, res.text
    sim = _loaded(adv["id"])
    actor = sim["actors"][state.actor_key(TEST_AUTH_USER)]
    assert not sim.get("ended") and not actor.get("dead") and actor["down"] is False
    assert actor["needs"]["sede"] == 50 and actor["deprivation"]["sede"] == 0
    with db.session() as conn:
        assert json.loads(db.get_card(conn, adv["id"], card["id"])["sheet"])["status"] == "alive"

    # 10 h sem beber: a sede cai e a privação volta a contar, sem matar.
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 600, "activity": "other"})
    assert res.status_code == 200, res.text
    actor = _loaded(adv["id"])["actors"][state.actor_key(TEST_AUTH_USER)]
    assert actor["needs"]["sede"] == 0 and 0 < actor["deprivation"]["sede"] < 3
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 30, "activity": "drink"})
    assert res.status_code == 200, res.text
    actor = _loaded(adv["id"])["actors"][state.actor_key(TEST_AUTH_USER)]
    assert actor["needs"]["sede"] > 50 and actor["deprivation"]["sede"] == 0


def test_reopen_after_a_win_leaves_the_bodies_alone(client):
    adv = make_adventure(title="Vitória", owner=TEST_AUTH_USER)
    sim = _sim()
    _player(sim, dead=True, needs=_needs(sede=0))
    sim["ended"] = {"result": "win", "name": "Vitória", "turn": 1, "text": "", "narrated": True}
    _save(adv["id"], sim)
    res = client.post(f"/api/adventures/{adv['id']}/sim/ending", json={"reopen": True})
    assert res.status_code == 200, res.text
    assert _loaded(adv["id"])["actors"][state.actor_key(TEST_AUTH_USER)]["dead"] is True


def test_hud_shows_the_dead_player_and_the_narrated_end(client):
    adv = make_adventure(title="Fim", owner=TEST_AUTH_USER)
    _died_of_thirst(client, adv["id"])
    hud = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()
    assert hud["actor"]["dead"] is True
    assert hud["ended"] == {"result": "lose", "name": "Derrota", "turn": 0, "narrated": False}

    alive = make_adventure(title="Vivo", owner=TEST_AUTH_USER)
    sim = _sim()
    _player(sim)
    _save(alive["id"], sim)
    hud = client.get(f"/api/adventures/{alive['id']}/sim/hud").json()
    assert hud["actor"]["dead"] is False and hud["ended"] is None


RING = {"needs": {}, "death": "immortal", "label": "", "weaknesses": [],
        "sources": ["item: Anel de imortalidade"]}


def test_hud_nature_drops_the_ring_once_it_is_gone(client):
    adv = make_adventure(title="Anel", owner=TEST_AUTH_USER)
    with db.session() as conn:
        db.insert_card(conn, adv["id"], title="Ana", type="character", player_username=TEST_AUTH_USER,
                       sheet=json.dumps({"life_profile": {"nature": RING}}))
    sim = _sim()
    _player(sim, inventory=[])
    _save(adv["id"], sim)
    body = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()["body"]
    assert "imortal" not in body["nature"].casefold()

    # Sem pacote, o inventário do widget também conta.
    with db.session() as conn:
        db.update_adventure_ui_state(conn, adv["id"], {"inventory": [{"name": "Anel de imortalidade"}]})
    body = client.get(f"/api/adventures/{adv['id']}/sim/hud").json()["body"]
    assert "imortal" in body["nature"].casefold()


@pytest.mark.parametrize(("activity", "code", "message"), [
    ("drink", "nothing_to_drink",
     "Não há água por perto nem no inventário. Procure um rio, uma taverna ou um cantil."),
    ("eat", "nothing_to_eat", "Não há comida por perto nem no inventário."),
], ids=["beber", "comer"])
def test_eat_and_drink_buttons_without_supplies_do_not_pass_time(client, activity, code, message):
    adv = make_adventure(title="Ermo", owner=TEST_AUTH_USER)
    sim = _sim(minute=600)
    _player(sim)
    _save(adv["id"], sim)
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 30, "activity": activity})
    assert res.status_code == 409, res.text
    assert res.json()["error"] == {**res.json()["error"], "code": code, "message": message}
    assert _loaded(adv["id"])["life"]["minute"] == 600


def test_feed_button_names_the_source_of_the_nature(client):
    vampire = {"needs": {"fome": "none", "sede": {"replaced_by": "sangue"}}, "death": "mortal",
               "label": "Vampiro", "weaknesses": [], "sources": ["ficha: vampiro"]}
    adv = make_adventure(title="Noite", owner=TEST_AUTH_USER)
    with db.session() as conn:
        db.insert_card(conn, adv["id"], title="Ana", type="character", player_username=TEST_AUTH_USER,
                       sheet=json.dumps({"life_profile": {"nature": vampire}}))
    sim = _sim(minute=600)
    _player(sim)
    _save(adv["id"], sim)
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 30, "activity": "drink"})
    assert res.status_code == 409 and res.json()["error"]["code"] == "cannot_feed"
    assert res.json()["error"]["message"] == "Você só se alimenta de sangue."
    # Fora de casa, alimentar-se passa o tempo e enche a sede trocada.
    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 30, "activity": "feed"})
    assert res.status_code == 200, res.text
    assert _loaded(adv["id"])["life"]["minute"] == 630

    human = make_adventure(title="Dia", owner=TEST_AUTH_USER)
    sim = _sim(minute=600)
    _player(sim)
    _save(human["id"], sim)
    res = client.post(f"/api/adventures/{human['id']}/sim/life/advance", json={"minutes": 30, "activity": "feed"})
    assert res.status_code == 409 and res.json()["error"]["code"] == "cannot_feed"
    assert _loaded(human["id"])["life"]["minute"] == 600


def test_life_routes_speak_portuguese(client):
    off = make_adventure(title="Sem mundo", owner=TEST_AUTH_USER)
    res = client.post(f"/api/adventures/{off['id']}/sim/life/advance", json={"minutes": 60, "activity": "other"})
    assert res.json()["error"]["message"] == "A vida do mundo está desligada nesta aventura."
    res = client.post(f"/api/adventures/{off['id']}/sim/life/advance", json={"minutes": 60, "activity": "voar"})
    assert res.status_code == 422 and res.json()["error"]["message"] == "Atividade desconhecida."
    res = client.post(f"/api/adventures/{off['id']}/sim/action", json={"kind": "rest"})
    assert res.status_code == 409 and res.json()["error"]["message"] == "Ligue um sistema de regras ou a vida do mundo."
    res = client.post(f"/api/adventures/{off['id']}/sim/action", json={"kind": "voar"})
    assert res.status_code == 422 and res.json()["error"]["message"] == "Ação desconhecida."
    for path, body in (("life/step", {"minutes": 5}), ("life/catchup", {"minutes": 5})):
        res = client.post(f"/api/adventures/{off['id']}/sim/{path}", json=body)
        assert res.status_code == 409 and res.json()["error"]["message"] == "A vida do mundo está desligada nesta aventura."
    res = client.put(f"/api/adventures/{off['id']}/sim/life/playback", json={"running": True})
    assert res.status_code == 409 and res.json()["error"]["message"] == "A vida do mundo está desligada nesta aventura."


def test_d20_pack_rebuilds_the_minimal_body_actor(client):
    adv = make_adventure(title="Arena", owner=TEST_AUTH_USER)
    sim = _sim()
    _player(sim, needs=_needs(sede=10), deprivation={"fome": 0, "sede": 0, "energia": 3},
            nature={"needs": {}, "death": "mortal"})
    _save(adv["id"], sim)
    res = client.put(f"/api/adventures/{adv['id']}/sim/pack", json={"pack": "d20"})
    assert res.status_code == 200, res.text
    actor = _loaded(adv["id"])["actors"][state.actor_key(TEST_AUTH_USER)]
    assert actor["abilities"] and actor["hp"] and actor["hp_max"]
    assert actor["needs"]["sede"] == 10 and actor["deprivation"]["energia"] == 3
    assert actor["nature"] == {"needs": {}, "death": "mortal"}


def test_time_buttons_teach_news_and_refresh_feelings_at_midnight(client, monkeypatch):
    from app import jobs, npc_feelings, world_chronicle
    adv = make_adventure(title="Vila", owner=TEST_AUTH_USER)
    sim = _sim(minute=23 * 60)
    sim["life"]["events"] = [_event("e1-60-0", 1, 60, ["c1"], "Tomás sumiu.", public=True, importance=4)]
    _save(adv["id"], sim)
    feelings, chronicles = [], []
    monkeypatch.setattr(npc_feelings, "refresh_all", lambda conn, aid, now: feelings.append(now) or 0)
    monkeypatch.setattr(world_chronicle, "enqueue_if_due",
                        lambda conn, aid, state=None: chronicles.append(aid) or None)
    monkeypatch.setattr(jobs, "enqueue_day_tick", lambda *a, **k: pytest.fail("npc_day_tick antigo"))

    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 30, "activity": "other"})
    assert res.status_code == 200, res.text
    assert feelings == [] and chronicles == []
    assert [item["id"] for item in res.json()["life"]["news"]] == ["e1-60-0"]

    res = client.post(f"/api/adventures/{adv['id']}/sim/life/advance", json={"minutes": 60, "activity": "other"})
    assert res.status_code == 200, res.text
    assert feelings == [3 * 1440 + 30] and chronicles == [adv["id"]]


def test_action_button_crossing_midnight_uses_the_new_day_hooks(client, monkeypatch):
    from app import jobs, npc_feelings, world_chronicle
    adv = make_adventure(title="Arena", owner=TEST_AUTH_USER)
    sim = _sim(minute=23 * 60 + 50)
    sim["pack"] = "d20"
    _save(adv["id"], sim)
    feelings, chronicles = [], []
    monkeypatch.setattr(npc_feelings, "refresh_all", lambda conn, aid, now: feelings.append(now) or 0)
    monkeypatch.setattr(world_chronicle, "enqueue_if_due",
                        lambda conn, aid, state=None: chronicles.append(aid) or None)
    monkeypatch.setattr(jobs, "enqueue_day_tick", lambda *a, **k: pytest.fail("npc_day_tick antigo"))
    res = client.post(f"/api/adventures/{adv['id']}/sim/action", json={"kind": "rest", "minutes": 30})
    assert res.status_code == 200, res.text
    assert feelings == [3 * 1440 + 20] and chronicles == [adv["id"]]
