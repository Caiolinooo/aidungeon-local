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
    assert clock.turn_minutes("say", "Viajo até a capital") == 5  # fala nunca passa horas
    assert clock.turn_minutes("do", "Viajo até a capital") == 240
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
    assert clock.prose_target("The next morning, rain.", 300) == (0, 480)  # antes das 6h: a manhã é a de hoje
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


# --- revisão: a marca de dia seguinte conta do começo do turno ----------------

def _at(day: int, minute: int) -> dict:
    sim = state.empty()
    clock.ensure(sim)
    sim["life"].update(day=day, minute=minute)
    return sim


def test_next_morning_after_sleeping_is_the_next_day_not_two_days_later():
    sim = _at(1, 22 * 60)
    clock.after_narration(sim, "do", "Vou dormir", "Na manhã seguinte, você acorda com o sino.",
                          engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (2, 480)


def test_next_day_before_dawn_is_the_same_day_at_eight():
    sim = _at(1, 2 * 60)
    clock.after_narration(sim, "do", "Espero", "No dia seguinte, o mercado abre.", engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (1, 480)


def test_next_morning_in_the_afternoon_is_tomorrow_at_eight():
    sim = _at(3, 14 * 60)
    clock.after_narration(sim, "do", "Converso com o ferreiro", "Na manhã seguinte, partem.",
                          engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (4, 480)


def test_next_morning_counts_from_the_turn_start_when_the_engine_moved_the_clock():
    # O motor já dormiu 8 h (22:00 → 06:00); o começo do turno vem de fora.
    sim = _at(2, 6 * 60)
    clock.after_narration(sim, "do", "Vou dormir", "Na manhã seguinte, você acorda.",
                          engine_advanced=True, start=22 * 60)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (2, 480)
    # Já passou das 8h do dia seguinte: a marca não anda mais.
    late = _at(2, 10 * 60)
    clock.after_narration(late, "do", "Durmo 12 horas", "Na manhã seguinte, você acorda.",
                          engine_advanced=True, start=22 * 60)
    assert (late["life"]["day"], late["life"]["minute"]) == (2, 600)


# --- revisão: o relógio não anda por palavra solta -----------------------------

def test_speech_never_skips_hours():
    assert clock.turn_minutes("say", "Nos vemos às 11 horas") == 5
    assert clock.turn_minutes("say", "Vou dormir agora") == 5


def test_quoted_words_do_not_move_the_clock():
    assert clock.turn_minutes("do", 'Grito "vou dormir 10 horas!" para o guarda') == 15
    assert clock.turn_minutes("do", "Leio “espero 3 horas” no bilhete") == 15
    assert clock.turn_minutes("do", "Ele diz «viajo amanhã»") == 15


def test_only_player_verbs_count():
    assert clock.turn_minutes("do", "Vou até o dormitório procurar o mestre") == 15
    assert clock.turn_minutes("do", "Espero que goste") == 15
    assert clock.turn_minutes("do", "Guardo a esperança") == 15
    assert clock.turn_minutes("do", "Vou dormir") == 480
    assert clock.turn_minutes("do", "Deito para dormir") == 480
    assert clock.turn_minutes("do", "Cochilo um pouco") == 480
    assert clock.turn_minutes("do", "Aguardo o barco") == 60
    assert clock.turn_minutes("do", "Sigo viagem para o norte") == 240


def test_negation_cancels_the_verb():
    assert clock.turn_minutes("do", "Não vou dormir") == 15
    assert clock.turn_minutes("do", "Nunca espero ninguém") == 15
    assert clock.turn_minutes("do", "I don't sleep tonight") == 15
    assert clock.turn_minutes("do", "Não durmo, mas espero") == 60


def test_explicit_hours_need_a_duration_or_a_waiting_verb():
    assert clock.turn_minutes("do", "Nos vemos às 11 horas") == 15
    assert clock.turn_minutes("do", "Espero 12 horas") == 720
    assert clock.turn_minutes("do", "Leio o livro por 2 horas") == 120
    assert clock.turn_minutes("do", "Trabalho durante 3 horas") == 180
    assert clock.turn_minutes("do", "Descanso 4 horas") == 240
    assert clock.turn_minutes("do", "I read for 2 hours") == 120
    assert clock.turn_minutes("do", "Marco o encontro às 11 horas e espero") == 60


def test_prose_marks_inside_speech_are_ignored():
    assert clock.prose_target("— Partiremos ao amanhecer — diz o capitão.", 840) is None
    assert clock.prose_target('"Partiremos ao amanhecer", diz o capitão.', 840) is None
    assert clock.prose_target("“Ao anoitecer, voltem”, ordena ela.", 600) is None
    # A fala some, a narração depois dela vale.
    assert clock.prose_target("— Até logo — diz ela. Ao anoitecer, o cais esvazia.", 600) == (0, 1200)
    assert clock.prose_target("— Olá — disse ele. — Vamos ao meio-dia.", 600) is None


def _sim_at(day: int, minute: int) -> dict:
    return {"life": {"enabled": False, "world_on": True, "day": day, "minute": minute,
                     "npcs": {}, "relations": {}, "relations_day": {}}}


def test_sleeping_until_morning_lands_on_the_next_morning_without_a_prose_mark():
    sim = _sim_at(1, 22 * 60)
    clock.after_narration(sim, "do", "Procuro um canto seguro e durmo até de manhã.",
                          "Você se encolhe junto à parede e fecha os olhos.", engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (2, 480)


def test_sleeping_until_morning_from_the_daytime_wakes_the_next_day():
    sim = _sim_at(1, 9 * 60)
    clock.after_narration(sim, "do", "Durmo até o amanhecer.", "O silêncio toma conta.",
                          engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (2, 480)


def test_waiting_all_night_lands_on_the_morning_and_after_midnight_the_same_day():
    sim = _sim_at(1, 2 * 60)
    clock.after_narration(sim, "do", "Fico de vigia e espero a noite toda.", "Nada se move.",
                          engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (1, 480)


def test_until_morning_needs_an_affirmed_verb():
    sim = _sim_at(1, 22 * 60)
    clock.after_narration(sim, "do", "Não durmo até de manhã, fico acordado lendo.", "A vela queima.",
                          engine_advanced=False)
    assert sim["life"]["day"] == 1
    sim = _sim_at(1, 22 * 60)
    clock.after_narration(sim, "say", "Vou dormir até de manhã", "Ela assente.", engine_advanced=False)
    assert sim["life"]["day"] == 1


def test_prose_mark_still_wins_over_until_morning():
    sim = _sim_at(1, 22 * 60)
    clock.after_narration(sim, "do", "Durmo até de manhã.", "Ao meio-dia você acorda, assustado.",
                          engine_advanced=False)
    assert (sim["life"]["day"], sim["life"]["minute"]) == (2, 720)


def test_new_clock_starts_at_the_period_the_opening_names():
    cases = {
        "Marina chega à vila de Pedra Rasa ao fim da tarde, com o cantil quase vazio.": 1080,
        "Ao meio-dia, o mercado ferve.": 720,
        "Você acorda de madrugada com um barulho.": 180,
        "Pela manhã, a vila desperta devagar.": 540,
        "À tarde, o sol castiga a estrada.": 900,
        "Ao anoitecer, as tochas são acesas.": 1200,
        "A lua ilumina a noite no cais.": 1260,
        "Você entra na taverna.": 480,
    }
    for text, minute in cases.items():
        sim = state.empty()
        clock.ensure(sim, text)
        assert sim["life"]["minute"] == minute, text
