"""Ambiente da cena: clima, tipo de lugar, movimento e linha do narrador."""

import copy
import json
from pathlib import Path

from app import db
from app.sim import clock, environment, state


def _sim(world=None):
    sim = state.empty(); sim["world"] = world or {}; clock.ensure(sim); return sim


def test_weather_is_stable_for_same_seed_day_and_block():
    a, b = _sim(), _sim()
    a["rng"] = {"seed": 123, "counter": 0}; b["rng"] = {"seed": 123, "counter": 0}
    assert environment.weather_at(a) == environment.weather_at(b)
    assert environment.weather_at(a) in environment.WEATHER_LABEL


def test_closed_world_has_no_weather_even_with_prose_rain():
    sim = _sim({"climate": "nenhum"})
    environment.note_prose_weather(sim, "Uma chuva de meteoros risca o vidro.")
    assert environment.weather_at(sim) is None


def test_station_world_infers_no_weather():
    assert environment.climate_of(_sim({"narrator": "Uma estação espacial em órbita"})) == "nenhum"


def test_starter_station_declares_no_climate():
    data = json.loads(Path("backend/app/starter_worlds/estacao_helio_9.json").read_text())
    assert data["climate"] == "nenhum"


def test_prose_rain_overrides_until_end_of_day():
    sim = _sim()
    environment.note_prose_weather(sim, "A chuva desaba sobre o cais.")
    assert environment.weather_at(sim) == "chuva"
    sim["life"]["day"] += 1
    twin = copy.deepcopy(sim); twin["life"].pop("weather_override", None)
    assert environment.weather_at(sim) == environment.weather_at(twin)


def test_place_kind_prefers_title_and_sheet_override():
    assert environment.place_kind_of({"title": "Taverna do Porto"}) == ("comida_bebida", True)
    assert environment.place_kind_of({"title": "Cais das Gaivotas"}) == ("transporte", False)
    assert environment.place_kind_of({"title": "Refeitório C", "sheet": '{"place_kind": "perigo"}'})[0] == "perigo"


def test_crowd_depends_on_kind_hour_and_people():
    assert environment.crowd("comida_bebida", 21, 0) == "movimentado"
    assert environment.crowd("comida_bebida", 9, 0) == "pouco movimento"
    assert environment.crowd("ermo", 12, 0) == "vazio"
    assert environment.crowd("ermo", 12, 3) == "pouco movimento"
    assert environment.crowd("comida_bebida", 21, 6) == "cheio"


def test_line_format():
    env = {"place": "Cais das Gaivotas", "place_kind": "transporte", "covered": False,
           "hour": 20, "weather_label": "Chuva", "crowd": "pouco movimento"}
    assert environment.line(env) == "Cais das Gaivotas (transporte, aberto) · 20h · chuva · pouco movimento"
    assert environment.line({"place": "", "hour": 7, "weather_label": "", "crowd": "vazio"}) == "7h · vazio"


# --- além do plano ---------------------------------------------------------

def test_climate_key_wins_and_keywords_infer_the_rest():
    assert environment.climate_of(_sim({"climate": "Tropical"})) == "tropical"
    assert environment.climate_of(_sim({"climate": "lava"})) == "temperado"
    assert environment.climate_of(_sim({"narrator": "O sertão queima."})) == "arido"
    assert environment.climate_of(_sim({"narrator": "Selva fechada."})) == "tropical"
    assert environment.climate_of(_sim({"narrator": "Tundra sem fim."})) == "frio"
    assert environment.climate_of(_sim({"narrator": "Bunker 7, nível -3."})) == "nenhum"
    assert environment.climate_of(_sim({"narrator": "Abordar naves piratas."})) == "nenhum"
    # "navegação" não é "nave": um mundo de piratas tem clima.
    assert environment.climate_of(_sim({"narrator": "A navegação pelo arquipélago."})) == "temperado"
    assert environment.climate_of(_sim()) == "temperado"


def test_weather_respects_climate_and_season_across_many_days():
    for climate, banned in (("arido", {"neve"}), ("tropical", {"neve"}), ("frio", {"calor"})):
        seen = set()
        for seed in range(40):
            sim = _sim({"climate": climate}); sim["rng"] = {"seed": seed, "counter": 0}
            for day in range(1, 121, 3):
                for minute in (0, 400, 800, 1200):
                    sim["life"].update(day=day, minute=minute)
                    seen.add(environment.weather_at(sim))
        assert not (seen & banned), (climate, seen)
        assert seen <= set(environment.WEATHER_LABEL)
    # Temperado na primavera (dias 1-30) não tem calor forte nem neve.
    sim = _sim()
    spring = set()
    for seed in range(60):
        sim["rng"] = {"seed": seed, "counter": 0}
        for day in range(1, 31):
            for minute in (0, 400, 800, 1200):
                sim["life"].update(day=day, minute=minute)
                spring.add(environment.weather_at(sim))
    assert "calor" not in spring and "neve" not in spring and "chuva" in spring


def test_weather_changes_at_most_every_six_hours():
    sim = _sim(); sim["rng"] = {"seed": 7, "counter": 0}
    for day in range(1, 40):
        blocks = {}
        for minute in range(0, 1440, 30):
            sim["life"].update(day=day, minute=minute)
            blocks.setdefault(minute // 360, set()).add(environment.weather_at(sim))
        assert all(len(found) == 1 for found in blocks.values())


def test_weather_does_not_write_the_state():
    sim = _sim()
    before = copy.deepcopy(sim)
    environment.weather_at(sim)
    environment.climate_of(sim)
    assert sim == before


def test_storm_words_win_over_plain_rain():
    sim = _sim()
    environment.note_prose_weather(sim, "A chuva engrossa e o trovão sacode as janelas.")
    assert environment.weather_at(sim) == "tempestade"
    sim = _sim()
    environment.note_prose_weather(sim, "A neve cobre a estrada.")
    assert environment.weather_at(sim) == "neve"
    sim = _sim()
    environment.note_prose_weather(sim, "O trovador canta na praça.")
    assert "weather_override" not in sim["life"]
    # Palavra inteira: "never", "terrain" e "brainstorm" não são neve nem chuva.
    sim = _sim()
    environment.note_prose_weather(sim, "I will never forget the terrain after that brainstorm.")
    assert "weather_override" not in sim["life"]
    sim = _sim()
    environment.note_prose_weather(sim, "It was raining hard.")
    assert environment.weather_at(sim) == "chuva"


def test_prose_weather_gives_the_adventure_its_own_seed():
    sim = _sim()
    assert sim["rng"] is None
    environment.note_prose_weather(sim, "O dia segue.")
    assert isinstance(sim["rng"]["seed"], int)
    seed = sim["rng"]["seed"]
    environment.note_prose_weather(sim, "Outro turno.")
    assert sim["rng"]["seed"] == seed
    closed = _sim({"climate": "nenhum"})
    environment.note_prose_weather(closed, "A chuva desaba.")
    assert closed["rng"] is None and "weather_override" not in closed["life"]


def test_place_kind_words_and_defaults():
    assert environment.place_kind_of({"title": "Doca 3"}) == ("transporte", False)
    assert environment.place_kind_of({"title": "Ruínas de Ostra"}) == ("perigo", True)
    assert environment.place_kind_of({"title": "Praca Central"}) == ("encontro", False)
    # "bar" não acha "barco"; sem palavra, tipo outro e cobertura desconhecida.
    assert environment.place_kind_of({"title": "Barco Velho"}) == ("outro", None)
    # Título sem palavra-chave cai no entry.
    assert environment.place_kind_of({"title": "O Poleiro", "entry": "Uma loja de penas."}) == ("comercio", False)
    # Ficha como dict, cobertura e tipo vindos do dono.
    assert environment.place_kind_of({"title": "Mercado", "sheet": {"covered": True}}) == ("comercio", True)
    assert environment.place_kind_of({"title": "X", "sheet": '{"place_kind": "invalido"}'}) == ("outro", None)
    assert environment.place_kind_of(None) == ("outro", None)


def test_crowd_busy_hours_and_unknown_kind():
    assert environment.crowd("seguranca", 3, 0) == "movimentado"
    assert environment.crowd("comercio", 18, 0) == "pouco movimento"
    assert environment.crowd("comercio", 8, 0) == "movimentado"
    assert environment.crowd("moradia", 20, 6) == "cheio"
    assert environment.crowd("qualquer", 12, 0) == "vazio"


def test_line_with_unknown_cover_and_accented_kind():
    env = {"place": "Sala Branca", "place_kind": "outro", "covered": None,
           "hour": 9, "weather_label": "", "crowd": "vazio"}
    assert environment.line(env) == "Sala Branca (outro) · 9h · vazio"
    env = {"place": "Taverna", "place_kind": "comida_bebida", "covered": True,
           "hour": 21, "weather_label": "Calor forte", "crowd": "cheio"}
    assert environment.line(env) == "Taverna (comida e bebida, coberto) · 21h · calor forte · cheio"
    env = {"place": "Quartel", "place_kind": "seguranca", "covered": True,
           "hour": 0, "weather_label": "", "crowd": "movimentado"}
    assert environment.line(env) == "Quartel (segurança, coberto) · 0h · movimentado"


def _adventure_with(sim_state=None, cards=()):
    from conftest import make_adventure
    adv = make_adventure()
    with db.session() as conn:
        made = [db.insert_card(conn, adv["id"], **card) for card in cards]
        if sim_state is not None:
            db.set_sim_state(conn, adv["id"], sim_state)
        return db.get_adventure(conn, adv["id"]), made


def test_current_place_uses_here_then_last_mention(tmp_db):
    adv, (cais, taverna) = _adventure_with(cards=[
        {"type": "location", "title": "Cais das Gaivotas", "triggers": ["cais"]},
        {"type": "location", "title": "Taverna do Porto", "triggers": []},
    ])
    with db.session() as conn:
        assert environment.current_place(conn, adv, "Nada aqui.") is None
        got = environment.current_place(conn, adv, "Saí da Taverna do Porto e fui ao cais.")
        assert got["id"] == cais["id"]
        db.set_sim_state(conn, adv["id"], {"here": {"card_id": taverna["id"], "title": "Taverna do Porto"}})
        adv = db.get_adventure(conn, adv["id"])
        assert environment.current_place(conn, adv, "Fui ao cais.")["id"] == taverna["id"]


def test_scene_env_reads_without_writing(tmp_db):
    adv, cards = _adventure_with(cards=[
        {"type": "location", "title": "Cais das Gaivotas", "triggers": []},
    ])
    with db.session() as conn:
        env = environment.scene_env(conn, adv, "A lua sobre o Cais das Gaivotas.", present=3)
        stored = db.get_adventure(conn, adv["id"])["sim_state"]
    # O id do lugar: a postura sabe se o NPC está em casa ou no trabalho.
    assert env["place_id"] == cards[0]["id"]
    assert set(env) == {"place", "place_id", "place_kind", "covered", "clock", "hour", "weather",
                        "weather_label", "crowd", "flags"}
    assert (env["place"], env["place_kind"], env["covered"]) == ("Cais das Gaivotas", "transporte", False)
    assert (env["clock"], env["hour"]) == ("21:00", 21)
    assert env["weather"] in environment.WEATHER_LABEL
    assert env["weather_label"] == environment.WEATHER_LABEL[env["weather"]]
    assert env["crowd"] == "movimentado"
    assert env["flags"] == {"public": True, "guards": False, "night": True, "wild": False}
    assert not (stored or {}).get("life")


def test_scene_env_without_place_or_weather(tmp_db):
    sim = state.empty(); sim["world"] = {"climate": "nenhum"}
    clock.ensure(sim); sim["life"]["minute"] = 600
    adv, _cards = _adventure_with(sim_state=sim)
    with db.session() as conn:
        env = environment.scene_env(conn, adv, "", present=0)
    assert (env["place"], env["place_kind"], env["covered"]) == ("", "outro", None)
    assert (env["weather"], env["weather_label"], env["crowd"]) == (None, "", "vazio")
    assert environment.line(env) == "10h · vazio"


def test_narrator_block_reads_last_actions(tmp_db):
    sim = state.empty(); clock.ensure(sim); sim["life"]["minute"] = 1200
    sim["life"]["weather_override"] = {"day": 1, "weather": "chuva"}
    adv, _cards = _adventure_with(sim_state=sim, cards=[
        {"type": "location", "title": "Cais das Gaivotas", "triggers": []},
        {"type": "location", "title": "Taverna do Porto", "triggers": []},
    ])
    actions = [{"type": "story", "text": "No Cais das Gaivotas."},
               {"type": "do", "text": "Vou à Taverna do Porto."},
               {"type": "continue", "text": "A porta range."},
               {"type": "continue", "text": "Lá fora, o vento."}]
    with db.session() as conn:
        block = environment.narrator_block(conn, adv, actions)
        older = environment.narrator_block(conn, adv, actions[:1])
    assert block == ("[Ambiente] Taverna do Porto (comida e bebida, coberto) · 20h · chuva · movimentado."
                     " Use lugar, hora e clima como textura; não os contradiga.")
    assert older.startswith("[Ambiente] Cais das Gaivotas (transporte, aberto) · 20h · chuva · ")


def test_narrator_block_on_bare_adventure(tmp_db):
    adv, _cards = _adventure_with()
    with db.session() as conn:
        block = environment.narrator_block(conn, adv, [])
    assert block.startswith("[Ambiente] 8h · ") and "h · " in block


def test_narrator_block_failure_never_breaks_the_turn(tmp_db, monkeypatch):
    adv, _cards = _adventure_with()

    def boom(*_args, **_kwargs):
        raise RuntimeError("banco fora")

    monkeypatch.setattr(db, "list_cards", boom)
    with db.session() as conn:
        assert environment.narrator_block(conn, adv, [{"text": "x"}]) == ""


def test_simulated_people_in_the_place_fill_the_crowd(tmp_db):
    """Revisão: o narrador via a taverna vazia com seis NPCs da simulação dentro."""
    adv, (taverna, praca) = _adventure_with(cards=[
        {"type": "location", "title": "Taverna do Porto", "triggers": []},
        {"type": "location", "title": "Praça", "triggers": []},
    ])
    sim = state.empty(); clock.ensure(sim); sim["life"]["minute"] = 19 * 60
    npcs = {f"n{i}": {"place": taverna["id"], "place_name": "Taverna do Porto"} for i in range(6)}
    npcs["morto"] = {"place": taverna["id"], "status": "dead"}
    npcs["dorme"] = {"place": taverna["id"], "dormant": True}
    npcs["fora"] = {"place": praca["id"]}
    sim["life"]["npcs"] = npcs
    with db.session() as conn:
        db.set_sim_state(conn, adv["id"], sim)
        adv = db.get_adventure(conn, adv["id"])
        text = "Na Taverna do Porto."
        assert environment.scene_env(conn, adv, text, present=0)["crowd"] == "cheio"
        block = environment.narrator_block(conn, adv, [{"type": "story", "text": text}])
        assert block.startswith("[Ambiente] Taverna do Porto (comida e bebida, coberto) · 19h · ")
        assert "· cheio." in block
        # Com os ids do elenco, quem está nos dois conta uma vez.
        assert environment.scene_env(conn, adv, text, present=["n0", "n1"])["crowd"] == "cheio"
        sim["life"]["npcs"] = {key: npcs[key] for key in ("n0", "n1")}
        db.set_sim_state(conn, adv["id"], sim)
        adv = db.get_adventure(conn, adv["id"])
        assert environment.scene_env(conn, adv, text, present=["n0", "n1"])["crowd"] == "movimentado"
        assert environment.scene_env(conn, adv, text, present=2)["crowd"] == "cheio"


def test_water_and_wild_titles_win_over_a_cabin_in_the_entry():
    card = {"title": "Riacho", "entry": "Um riacho raso perto da cabana do velho caçador."}
    assert environment.place_kind_of(card) == ("ermo", False)
    for title in ("Lago Azul", "Cachoeira do Véu", "Clareira", "Praia Deserta", "Bosque Antigo", "Silver Creek"):
        assert environment.place_kind_of({"title": title})[0] == "ermo", title
    assert environment.place_kind_of({"title": "Cabana do Bosque"})[0] == "moradia"
