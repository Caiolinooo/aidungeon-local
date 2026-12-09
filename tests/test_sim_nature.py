"""Natureza do personagem: necessidades, morte e as exceções (sim/nature.py)."""

from __future__ import annotations

from app.sim import nature


def test_default_is_common_and_not_shared():
    n = nature.normalize(None)
    assert n == nature.DEFAULT
    assert set(n["needs"]) == set(nature.NEED_KEYS)
    assert all(rule == "normal" for rule in n["needs"].values())
    assert n["death"] == "mortal" and n["revive"] is None
    n["needs"]["fome"] = "none"
    n["weaknesses"].append("fogo")
    assert nature.DEFAULT["needs"]["fome"] == "normal"
    assert nature.DEFAULT["weaknesses"] == []
    assert nature.describe(nature.DEFAULT) == ""


def test_vampire_only_thirsts_for_blood_and_dies_to_stake():
    n = nature.from_keywords({"race": "Vampiro"})
    assert nature.need_rule(n, "sede") == {"replaced_by": "sangue"}
    assert nature.need_rule(n, "fome") == "none"
    assert nature.need_rule(n, "energia") == "normal"
    assert n["death"] == "immortal"
    assert "estaca no coração" in n["weaknesses"]
    assert "ficha: vampiro" in n["sources"]
    assert nature.resolve_death(n, "pv")["result"] == "survives"
    assert nature.resolve_death(n, "sede")["result"] == "survives"
    staked = nature.resolve_death(n, "estaca no coração")
    assert staked["result"] == "dies" and staked["used"] is None
    assert nature.resolve_death(n, "estaca")["result"] == "dies"
    assert nature.resolve_death(n, "exposta à luz do sol ao meio-dia")["result"] == "dies"
    text = nature.describe(n)
    assert text.startswith("Vampiro: ") and "só sangue" in text


def test_god_has_no_needs_and_is_immortal():
    n = nature.from_keywords({"class": "Deusa da colheita"})
    assert all(nature.need_rule(n, need) == "none" for need in nature.NEED_KEYS)
    assert n["death"] == "immortal"
    out = nature.resolve_death(n, "pv")
    assert out["result"] == "survives" and out["reason"] and out["used"] is None
    assert "sem necessidades" in nature.describe(n)


def test_keywords_searched_in_sheet_fields_and_nested_card():
    assert nature.from_keywords({"notes": "Na verdade é um zumbi."})["label"] == "Morto-vivo"
    card = {"title": "Lume", "entry": "Um fantasma que ronda o farol.", "sheet": {}}
    n = nature.from_keywords(card)
    assert n["death"] == "immortal" and n["weaknesses"] == ["exorcismo"]
    assert nature.from_keywords({"species": "elfo imortal"})["death"] == "immortal"


def test_keywords_ignore_mentions_that_are_not_identity():
    for sheet in (
        {"class": "Caçador de vampiros"},
        {"background": "Sacerdote do deus do sol."},
        {"entry": "Taverneiro honesto, graças a Deus."},
        {"notes": "Busca a imortalidade há anos."},
        {"personality": "Pálido como um fantasma."},
        {"background": "Não é um vampiro, apesar dos boatos."},
        {"race": "semideusa"},
    ):
        assert nature.from_keywords(sheet) == nature.DEFAULT, sheet


def test_android_runs_on_battery():
    n = nature.from_keywords({"species": "Androide"})
    assert nature.need_rule(n, "energia") == {"replaced_by": "bateria"}
    for need in ("fome", "sede", "higiene", "bexiga"):
        assert nature.need_rule(n, need) == "none"
    assert nature.need_rule(n, "social") == "normal"
    assert n["death"] == "mortal"
    assert nature.resolve_death(n, "pv")["result"] == "dies"
    assert nature.describe(n) == "Androide: não come, não bebe, usa bateria"
    assert nature.from_keywords({"race": "robô de carga"})["label"] == "Androide"


def test_ring_of_immortality_in_inventory_makes_immortal():
    n = nature.from_keywords({"race": "humano"}, items=["Espada curta", "Anel de Imortalidade"])
    assert n["death"] == "immortal"
    assert "item: Anel de Imortalidade" in n["sources"]
    out = nature.resolve_death(n, "pv")
    assert out["result"] == "survives" and "Anel de Imortalidade" in out["reason"]
    equipped = nature.from_keywords({}, items=[{"name": "ring of immortality", "qty": 1, "equipped": "mão"}])
    assert equipped["death"] == "immortal"


def test_immortality_potion_only_counts_when_drunk():
    assert nature.from_keywords({}, items=["Poção da imortalidade"]) == nature.DEFAULT
    n = nature.from_keywords({}, effects=["Bebeu a poção da imortalidade: imortal por um dia"])
    assert n["death"] == "immortal"
    assert any(src.startswith("efeito: ") for src in n["sources"])


def test_phoenix_feather_revives_once_and_after_revive_consumes():
    n = nature.from_keywords({}, items=["Pena de fênix"])
    assert n["death"] == "revives"
    assert n["revive"] == {"source": "Pena de fênix", "uses": 1}
    out = nature.resolve_death(n, "pv")
    assert out == {"result": "revives", "reason": "Pena de fênix", "used": "Pena de fênix"}
    spent = nature.after_revive(n)
    assert spent["revive"] is None and spent["death"] == "mortal"
    assert "item: Pena de fênix" not in spent["sources"]
    assert nature.resolve_death(spent, "pv")["result"] == "dies"
    assert n["revive"]["uses"] == 1  # não muda a natureza de entrada


def test_revive_counts_one_use_per_unit():
    n = nature.from_keywords({}, items=["Pena de fênix", "pena de fenix", {"name": "Elixir da vida", "qty": 2}])
    assert n["revive"] == {"source": "Pena de fênix", "uses": 4}
    once = nature.after_revive(n)
    assert once["revive"]["uses"] == 3 and once["death"] == "revives"
    assert nature.from_keywords({}, effects=["Bênção: ressuscita uma vez"])["revive"]["uses"] == 1


def test_weakness_beats_immortality():
    n = nature.combine(
        nature.from_keywords({}, items=["Anel de imortalidade"]),
        {"weaknesses": ["Fogo"]},
    )
    assert n["death"] == "immortal"
    out = nature.resolve_death(n, "fogo")
    assert out["result"] == "dies" and "Fogo" in out["reason"]
    assert nature.resolve_death(n, "morreu queimado no fogo")["result"] == "dies"
    assert nature.resolve_death(n, "briga")["result"] == "survives"


def test_common_character_dies():
    n = nature.from_keywords({"race": "Humana", "class": "Ferreira", "notes": "Gosta de cerveja."})
    assert n == nature.DEFAULT
    for cause in ("pv", "sede", "fome", "briga", "perigo", "doença", "velhice", "narrada"):
        out = nature.resolve_death(n, cause)
        assert out["result"] == "dies" and out["used"] is None
    assert nature.resolve_death(n, "")["result"] == "dies"


def test_combine_rules():
    vamp = nature.from_keywords({"race": "vampiro"})
    andro = nature.from_keywords({"race": "androide"})
    mixed = nature.combine(vamp, andro)
    assert nature.need_rule(mixed, "fome") == "none"
    assert nature.need_rule(mixed, "sede") == "none"  # none vence a substituída
    assert nature.need_rule(mixed, "energia") == {"replaced_by": "bateria"}  # substituída vence normal
    assert nature.need_rule(nature.combine(vamp, {}), "sede") == {"replaced_by": "sangue"}
    assert mixed["death"] == "immortal"
    assert mixed["label"] == "Vampiro"
    assert mixed["sources"] == ["ficha: vampiro", "ficha: androide"]
    god = nature.combine(vamp, nature.from_keywords({"race": "deus"}))
    assert nature.need_rule(god, "sede") == "none"
    both = nature.combine(
        {"revive": {"source": "Pena de fênix", "uses": 1}},
        {"revive": {"source": "Elixir da vida", "uses": 2}, "weaknesses": ["fogo"]},
        {"weaknesses": ["FOGO", "prata"]},
    )
    assert both["revive"] == {"source": "Pena de fênix", "uses": 3}
    assert both["death"] == "revives"
    assert both["weaknesses"] == ["fogo", "prata"]
    assert nature.combine(both, {"death": "immortal"})["death"] == "immortal"
    assert nature.combine() == nature.DEFAULT


def test_normalize_discards_junk():
    raw = {
        "needs": {"fome": "none", "sede": {"replaced_by": "  sangue  "}, "energia": "talvez",
                  "voar": "none", "higiene": {"replaced_by": ""}, "social": 7},
        "death": "sometimes",
        "revive": {"source": "", "uses": "x"},
        "weaknesses": ["fogo", "", 3, None, "fogo", "  luz   do sol "],
        "sources": "ficha",
        "label": ["Vampiro"],
        "extra": True,
    }
    n = nature.normalize(raw)
    assert set(n) == set(nature.DEFAULT)
    assert set(n["needs"]) == set(nature.NEED_KEYS)
    assert n["needs"]["fome"] == "none"
    assert n["needs"]["sede"] == {"replaced_by": "sangue"}
    assert n["needs"]["energia"] == "normal"
    assert n["needs"]["higiene"] == "normal"
    assert n["needs"]["social"] == "normal"
    assert n["death"] == "mortal"
    assert n["revive"] is None
    assert n["weaknesses"] == ["fogo", "luz do sol"]
    assert n["sources"] == []
    assert n["label"] == ""
    for junk in (None, "vampiro", 3, [], {"needs": "none"}):
        assert nature.normalize(junk) == nature.DEFAULT
    assert nature.normalize({"revive": {"source": "Pena", "uses": 0}})["revive"] is None
    assert nature.normalize({"death": "revives"})["death"] == "mortal"
    assert nature.normalize({"revive": {"source": "Pena", "uses": 2}})["death"] == "revives"
    assert nature.need_rule({"needs": {"fome": "lixo"}}, "fome") == "normal"
    assert nature.need_rule(None, "voar") == "normal"


def test_describe_lists_only_what_differs():
    undead = nature.describe(nature.from_keywords({"race": "morto-vivo"}))
    assert undead.startswith("Morto-vivo: ")
    assert "não come" in undead and "fraquezas: fogo, luz sagrada" in undead
    ring = nature.describe(nature.from_keywords({}, items=["Anel de imortalidade"]))
    assert ring.startswith("Imortal") and "Anel de imortalidade" in ring
    power = nature.from_keywords({}, powers=["Vampiro"])
    assert "ficha: vampiro" not in power["sources"] and "poder: Vampiro" in power["sources"]
    assert nature.describe(power).startswith("Vampiro: só sangue; imortal; ")
    assert nature.from_keywords({}, powers=["Caçador de mortos-vivos"]) == nature.DEFAULT
    feather = nature.describe(nature.from_keywords({}, items=["Pena de fênix"]))
    assert feather == "Volta com Pena de fênix"
    assert nature.describe({"revive": {"source": "Elixir", "uses": 2}}) == "Volta com Elixir (2 vezes)"


# ------------------------------------------- revisão: palavras-chave e causas
def test_free_text_mentions_of_vampires_and_gods_are_not_identity():
    """Plural nos campos livres nunca conta; o singular só como o que o personagem é."""
    for sheet in (
        {"background": "Sua família foi morta por vampiros"},
        {"entry": "Um paladino que jurou caçar vampiros"},
        {"personality": "Ela odeia vampiros"},
        {"background": "Ex-soldado, perdeu a fé em Deus"},
        {"entry": "Acredita que os deuses o abandonaram"},
        {"notes": "Teme os fantasmas do farol e os robôs da mina."},
        {"entry": "Encontrou um vampiro na estrada e fugiu."},
        {"notes": "Matou o vampiro da torre."},
        {"background": "Reza a Deus todas as noites."},
        {"personality": "Pede ajuda a Deus quando tem medo."},
    ):
        assert nature.from_keywords(sheet) == nature.DEFAULT, sheet


def test_free_text_identity_still_counts():
    assert nature.from_keywords({"entry": "Guarda do porto, vampiro."})["label"] == "Vampiro"
    assert nature.from_keywords({"entry": "Vampiro ancestral que teme a luz do sol."})["death"] == "immortal"
    assert nature.from_keywords({"background": "Foi transformado em vampiro há um século."})[
        "label"] == "Vampiro"
    assert nature.from_keywords({"notes": "Ela é uma deusa disfarçada."})["label"] == "Deus"
    assert nature.from_keywords({"entry": "Era um fantasma antes do ritual."})["label"] == "Fantasma"
    # Campo de identidade segue como antes (plural incluso).
    assert nature.from_keywords({"race": "vampiros"})["label"] == "Vampiro"
    assert nature.from_keywords({"class": "deus da guerra"})["label"] == "Deus"


def test_effects_with_negation_or_loss_do_not_grant():
    for effect in ("Perdeu a imortalidade", "Não é mais imortal", "Sem imortalidade",
                   "no longer immortal", "Maldição: não pode ser ressuscitado",
                   "Recém-ressuscitado: fraco", "Foi ressuscitado ontem"):
        n = nature.from_keywords({}, effects=[effect])
        assert n["death"] == "mortal" and n["revive"] is None, effect
    for effect in ("Ressurreição ativa", "Voltará à vida uma vez", "Pode ressuscitar",
                   "Revive once", "Bênção: ressuscita uma vez"):
        n = nature.from_keywords({}, effects=[effect])
        assert n["revive"] == {"source": effect, "uses": 1}, effect


def test_weakness_matches_whole_words_inside_the_cause():
    vamp = nature.from_keywords({"race": "vampiro"})
    narrated = "morte narrada: Vampiro ancestral que teme a luz do sol. Foi decapitado"
    # A causa narrada cita a fraqueza como descrição, mas quem decide é palavra inteira:
    assert nature.resolve_death(vamp, "queda: estaca no coração Caçador")["result"] == "dies"
    assert nature.resolve_death(vamp, "queda: corte Estacas")["result"] == "survives"
    assert nature.resolve_death(vamp, "queda: corte Fogoso")["result"] == "survives"
    assert nature.resolve_death(vamp, "queda: fogo Dragão")["result"] == "dies"
    assert nature.resolve_death(vamp, "decapitado")["result"] == "survives"
    # Palavra curta da causa dentro da fraqueza continua valendo ("estaca").
    assert nature.resolve_death(vamp, "estaca")["result"] == "dies"
    assert nature.resolve_death(vamp, narrated)["result"] == "dies"  # a frase inteira cita a luz do sol
