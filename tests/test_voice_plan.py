"""Divisão da narração entre o narrador e os NPCs com voz."""

from __future__ import annotations

from app import voice_plan

CARDS = [
    {"id": "m", "type": "character", "title": "Marina Teste", "voice": "F1"},
    {"id": "b", "type": "character", "title": "Bruno", "voice": "M2"},
    {"id": "t", "type": "character", "title": "Velho Tom", "voice": ""},
    {"id": "p", "type": "character", "title": "Caio", "voice": "M3", "player_username": "caio"},
]


def _plan(text, usable=lambda voice: True):
    return [(item["text"], item["voice"]) for item in voice_plan.plan(text, CARDS, usable)]


def test_without_voiced_npc_in_text_it_is_one_narrator_piece():
    assert _plan('"Oi", disse o Velho Tom.') == [('"Oi", disse o Velho Tom.', None)]
    assert _plan("") == []


def test_quotes_take_the_name_after_then_before():
    assert _plan('"Corra!", gritou Marina. Bruno respondeu: "Não posso."') == [
        ("Corra!", "F1"),
        ("gritou Marina. Bruno respondeu:", None),
        ("Não posso.", "M2"),
    ]


def test_curly_quotes_and_guillemets():
    assert _plan("“Venha”, chamou Bruno. «Já vou», disse Marina.") == [
        ("Venha", "M2"),
        ("chamou Bruno.", None),
        ("Já vou", "F1"),
        ("disse Marina.", None),
    ]


def test_dash_dialogue_lines():
    text = "Marina olhou o mar.\n— Vamos embora — disse Marina. — Agora!\n— Espere — pediu Bruno."
    assert _plan(text) == [
        ("Marina olhou o mar.", None),
        ("Vamos embora", "F1"),
        ("disse Marina.", None),
        ("Agora!", "F1"),
        ("Espere", "M2"),
        ("pediu Bruno.", None),
    ]


def test_unvoiced_player_and_unusable_voices_stay_with_the_narrator():
    text = '"Fique", pediu Tom. "Eu vou", disse Caio. "Eu também", disse Bruno.'
    assert _plan(text, usable=lambda voice: voice != "M2") == [
        ('Fique, pediu Tom. Eu vou, disse Caio. Eu também, disse Bruno.', None)]


def test_continuation_on_the_same_line_but_not_on_a_new_one():
    assert _plan('"Corra!", gritou Marina. "Agora!"\n"Quem?"') == [
        ("Corra!", "F1"),
        ("gritou Marina.", None),
        ("Agora!", "F1"),
        ("Quem?", None),
    ]


def test_each_piece_carries_the_speed_of_its_card_and_the_narrator_stays_at_one():
    speeds = {"m": 0.8, "b": 1.25}
    pieces = voice_plan.plan('"Corra!", gritou Marina. Bruno respondeu: "Não posso."', CARDS,
                             lambda voice: True, lambda card: speeds[card["id"]])
    assert [(item["voice"], item["speed"]) for item in pieces] == [("F1", 0.8), (None, 1.0), ("M2", 1.25)]
    # Sem quem diga a velocidade, tudo sai em 1,0; valor absurdo é limitado.
    plain = voice_plan.plan('"Corra!", gritou Marina.', CARDS, lambda voice: True)
    assert [item["speed"] for item in plain] == [1.0, 1.0]
    wild = voice_plan.plan('"Corra!", gritou Marina.', CARDS, lambda voice: True, lambda card: 9)
    assert wild[0]["speed"] == 2.0
    # Voz que a pessoa não pode usar fica com o narrador, na velocidade dele.
    denied = voice_plan.plan('"Corra!", gritou Marina. Bruno respondeu: "Não posso."', CARDS,
                             lambda voice: voice != "F1", lambda card: speeds[card["id"]])
    assert [(item["voice"], item["speed"]) for item in denied] == [(None, 1.0), ("M2", 1.25)]


def test_same_server_voice_at_two_speeds_is_not_merged_into_one_piece():
    cards = [{"id": "v", "type": "character", "title": "Velho", "voice": "M1"},
             {"id": "g", "type": "character", "title": "Garoto", "voice": "M1"}]
    speeds = {"v": 0.8, "g": 1.3}
    pieces = voice_plan.plan('"Devagar", disse o Velho. "Depressa!", disse o Garoto.', cards,
                             lambda voice: True, lambda card: speeds[card["id"]])
    voiced = [(item["text"], item["card_id"], item["speed"]) for item in pieces if item["voice"]]
    assert voiced == [("Devagar", "v", 0.8), ("Depressa!", "g", 1.3)]
