from app.sim import clock, life, state


def test_ensure_creates_world_clock_without_turning_on_needs():
    sim = state.empty()
    got = clock.ensure(sim, "A lua ilumina a noite no cais.")
    assert got is sim["life"] and got["enabled"] is False and got["world_on"] is True
    assert (got["day"], got["minute"]) == (1, 1260)


def test_ensure_keeps_existing_clock():
    sim = state.empty(); life.enable(sim, 5); sim["life"]["minute"] = 600
    clock.ensure(sim, "noite")
    assert (sim["life"]["minute"], sim["life"]["enabled"], sim["life"]["world_on"]) == (600, True, True)


def test_now_is_absolute_minutes():
    sim = state.empty(); clock.ensure(sim); sim["life"].update(day=3, minute=90)
    assert clock.now(sim) == 2 * 1440 + 90


def test_turn_minutes_by_action_and_words():
    assert clock.turn_minutes("say", "Oi") == 5
    assert clock.turn_minutes("do", "Abro a porta") == 15
    assert clock.turn_minutes(None, "") == 10
    assert clock.turn_minutes("do", "Durmo na estalagem") == 480
    assert clock.turn_minutes("do", "Espero 3 horas no cais") == 180


def test_prose_target_moves_forward_only():
    assert clock.prose_target("Ao anoitecer, o porto esvazia.", 840) == (0, 1200)
    assert clock.prose_target("Anoiteceu.", 1260) is None
    assert clock.prose_target("Ao amanhecer partimos.", 1320) == (1, 360)
    assert clock.prose_target("Horas depois, chegam.", 600) == (0, 780)
    assert clock.prose_target("No dia seguinte, o mercado abre.", 1000) == (1, 480)


def test_prose_without_transition_does_not_move_clock():
    assert clock.prose_target("Ela lembrou da noite em que fugiu.", 600) is None
    assert clock.prose_target("Na noite passada ninguém dormiu.", 600) is None


def test_after_narration_engine_advanced_only_applies_prose():
    sim = state.empty(); life.enable(sim, 5); sim["life"]["minute"] = 600
    clock.after_narration(sim, "do", "x", "A porta range.", engine_advanced=True)
    assert sim["life"]["minute"] == 600
    info = clock.after_narration(sim, "do", "x", "Ao anoitecer, o cais esvazia.", engine_advanced=True)
    assert sim["life"]["minute"] == 1200 and info["jumped"] is True


def test_after_narration_crosses_midnight():
    sim = state.empty(); clock.ensure(sim); sim["life"]["minute"] = 1430
    info = clock.after_narration(sim, "do", "Abro a porta", "A porta range.", engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"], info["crossed_midnight"]) == (2, 5, True)


# Além do contrato: o resto das tabelas da Tarefa 1.

def test_ensure_start_minute_from_recent_text():
    assert clock.ensure(state.empty(), "O sol brilha sobre o cais pela manhã.")["minute"] == 540
    assert clock.ensure(state.empty(), "")["minute"] == 480
    fresh = clock.ensure(state.empty())
    assert fresh == {"enabled": False, "world_on": True, "day": 1, "minute": 480, "wage_per_hour": 5,
                     "npcs": {}, "relations": {}, "relations_day": {}}


def test_turn_minutes_other_words_and_caps():
    assert clock.turn_minutes("story", "") == 10
    assert clock.turn_minutes("continue", "") == 10
    assert clock.turn_minutes("say", "Viajo até a capital") == 240
    assert clock.turn_minutes("do", "I wait by the door") == 60
    assert clock.turn_minutes("do", "I sleep") == 480
    assert clock.turn_minutes("do", "Viajo por 30 horas") == 720
    assert clock.turn_minutes("do", "DURMO 2 HORAS") == 120
    assert clock.turn_minutes("do", "Me desespero") == 15


def test_prose_target_table_and_last_phrase_wins():
    assert clock.prose_target("Ao meio-dia, o sino toca.", 600) == (0, 720)
    assert clock.prose_target("At noon they left.", 600) == (0, 720)
    assert clock.prose_target("The afternoon drags.", 600) is None
    assert clock.prose_target("O sol se pôs atrás da serra.", 600) == (0, 1080)
    assert clock.prose_target("À meia-noite, o portão abre.", 1300) == (1, 0)
    assert clock.prose_target("À meia-noite, o portão abre.", 60) is None
    assert clock.prose_target("Seguiram madrugada adentro.", 1300) == (1, 180)
    assert clock.prose_target("The next morning, rain.", 300) == (1, 480)
    assert clock.prose_target("Hours later, at dusk.", 600) == (0, 1080)
    assert clock.prose_target("Ao amanhecer partiram; ao meio-dia chegaram.", 300) == (0, 720)
    assert clock.prose_target("Algumas horas depois, a porta abre.", 1380) == (1, 120)
    assert clock.prose_target("", 600) is None


def test_advance_wraps_midnight_and_touches_only_the_clock():
    sim = state.empty(); life.enable(sim, 5); sim["life"].update(day=2, minute=1400)
    sim["actors"]["p"] = {"needs": {"fome": 50}}
    info = clock.advance(sim, 3000)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (5, 80)
    assert info == {"from": 1440 + 1400, "to": 1440 + 1400 + 3000, "day": 5, "crossed_midnight": True}
    assert clock.now(sim) == 1440 + 1400 + 3000
    assert sim["actors"]["p"]["needs"] == {"fome": 50} and sim["life"]["enabled"] is True
    assert clock.advance(sim, 0)["crossed_midnight"] is False


def test_after_narration_creates_clock_and_reports_now():
    sim = state.empty()
    info = clock.after_narration(sim, "say", "Oi", "Ela sorri.", engine_advanced=False)
    assert sim["life"]["world_on"] is True and sim["life"]["minute"] == 485
    assert info == {"now": 485, "crossed_midnight": False, "jumped": False}
    info = clock.after_narration(sim, "do", "x", "Horas depois, de madrugada, chegam.", engine_advanced=True)
    assert info["jumped"] is True and info["crossed_midnight"] is True
    assert (sim["life"]["day"], sim["life"]["minute"]) == (2, 180)
