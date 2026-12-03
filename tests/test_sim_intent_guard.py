"""Fala do jogador classificada como uso de item não pode recusar o turno."""

from __future__ import annotations

import json

from app import llm_client
from app.sim import intent


def test_a_sentence_is_not_an_item():
    said = "falar no ouvido dela, vamos. Vc e minha agr"
    wrong = intent.normalize({"kind": "use_item", "item": said})
    fixed = intent.drop_false_item(wrong, said)
    assert fixed["kind"] == "none" and fixed["item"] == ""
    # Frase com pontuação no meio, mesmo curta, também não é nome de objeto.
    assert intent.drop_false_item(
        intent.normalize({"kind": "equip", "item": "Vem cá. Agora mesmo"}), "digo: Vem cá. Agora mesmo")["kind"] == "none"
    # A ação inteira devolvida como item.
    whole = "beijo a mão dela devagar"
    assert intent.drop_false_item(intent.normalize({"kind": "take", "item": whole}), whole)["kind"] == "none"


def test_a_real_object_keeps_the_mechanic():
    for kind, item, action in (
        ("use_item", "Poção de cura", "bebo a poção de cura"),
        ("equip", "Espada longa de aço", "empunho a espada longa de aço"),
        ("sell", "Anel", "vendo o anel"),
        ("use_item", "", "uso isso"),
    ):
        kept = intent.drop_false_item(intent.normalize({"kind": kind, "item": item}), action)
        assert (kept["kind"], kept["item"]) == (kind, item)
    # O que está no inventário nunca é descartado, nem com nome comprido.
    long_name = "Poção de cura maior do velho alquimista cego"
    owned = intent.drop_false_item(intent.normalize({"kind": "use_item", "item": long_name}), long_name, [long_name])
    assert owned["kind"] == "use_item"
    attack = intent.normalize({"kind": "attack", "item": "um dois três quatro cinco seis sete"})
    assert intent.drop_false_item(attack, "ataco")["kind"] == "attack"


def test_the_classifier_reply_passes_through_the_guard(monkeypatch):
    said = "falar no ouvido dela, vamos. Vc e minha agr"
    monkeypatch.setattr(llm_client, "chat_completion", lambda *a, **k: json.dumps(
        {"kind": "use_item", "item": said, "minutes": 2}))
    got = intent.classify(said, {"inventory": []}, [], None, {}, None, {})
    assert got["kind"] == "none" and got["minutes"] == 2
