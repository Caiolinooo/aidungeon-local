from app.sim import survival

KEYS = ("fome", "sede", "energia", "higiene", "social", "diversao", "bexiga")


def _nat(needs=None, death="mortal"):
    rules = {key: "normal" for key in KEYS}
    rules.update(needs or {})
    return {"needs": rules, "death": death, "revive": None, "weaknesses": [], "sources": [], "label": ""}


HUMAN = _nat()
VAMPIRE = _nat({"fome": "none", "sede": {"replaced_by": "sangue"}}, "immortal")
GOD = _nat({key: "none" for key in KEYS}, "immortal")
ANDROID = _nat({"fome": "none", "sede": "none", "higiene": "none", "bexiga": "none",
                "energia": {"replaced_by": "bateria"}})
CFG = dict(survival.DEFAULT_SETTINGS)


def _needs(**values):
    base = {key: 80 for key in KEYS}
    base.update(values)
    return base


# Estágios

def test_stage_by_value():
    assert [survival.stage(v) for v in (100, 60, 59.9, 25, 24, 10, 9.9, 0)] == [
        "ok", "ok", "leve", "leve", "forte", "forte", "critico", "critico"]


# Privação

def test_track_counts_hours_at_zero_and_resets_when_drinking():
    dep = survival.track(_needs(sede=0), {}, 60, HUMAN)
    assert dep["sede"] == 1.0 and dep["fome"] == 0 and dep["energia"] == 0
    dep = survival.track(_needs(sede=0), dep, 90, HUMAN)
    assert dep["sede"] == 2.5
    dep = survival.track(_needs(sede=30), dep, 60, HUMAN)
    assert dep["sede"] == 0


def test_track_does_not_mutate_input_and_counts_hunger_and_energy():
    before = {"fome": 5.0}
    dep = survival.track(_needs(fome=0, energia=0), before, 120, HUMAN)
    assert before == {"fome": 5.0}
    assert (dep["fome"], dep["energia"]) == (7.0, 2.0)


def test_lethal_thirst_in_three_days_and_hunger_in_twenty_one():
    assert survival.lethal({"sede": 71.9}, CFG) is None
    assert survival.lethal({"sede": 72}, CFG) == "sede"
    assert survival.lethal({"fome": 503}, CFG) is None
    assert survival.lethal({"fome": 504}, CFG) == "fome"
    assert survival.lethal({"sede": 80, "fome": 600}, CFG) == "sede"
    assert survival.lethal({"energia": 999}, CFG) is None


def test_long_thirst_simulation_reaches_lethal_on_day_three():
    dep = {}
    for hour in range(72):
        assert survival.lethal(dep, CFG) is None, hour
        dep = survival.track(_needs(sede=0), dep, 60, HUMAN)
    assert survival.lethal(dep, CFG) == "sede"


# Natureza

def test_vampire_ignores_hunger_and_counts_blood_thirst():
    dep = survival.track(_needs(fome=0, sede=0), {"fome": 40.0}, 60, VAMPIRE)
    assert dep["fome"] == 0 and dep["sede"] == 1.0
    labels = survival.stage_labels(_needs(fome=0, sede=20), VAMPIRE)
    assert labels == [{"need": "sede", "stage": "forte", "label": "Com muita sede de sangue"}]
    assert survival.stage_labels(_needs(sede=40), VAMPIRE)[0]["label"] == "Com sede de sangue"
    warns = survival.warnings(_needs(fome=0, sede=0), {"fome": 400, "sede": 30}, CFG, VAMPIRE)
    assert warns and all("sangue" in w for w in warns)
    assert not any("comer" in w for w in warns)


def test_god_counts_nothing():
    zero = {key: 0 for key in KEYS}
    dep = survival.track(zero, {"fome": 10.0, "sede": 10.0, "energia": 10.0}, 600, GOD)
    assert dep == {"fome": 0, "sede": 0, "energia": 0}
    assert survival.stage_labels(zero, GOD) == []
    assert survival.warnings(zero, dep, CFG, GOD) == []


def test_natures_from_keywords_fit_survival():
    from app.sim import nature
    vamp = nature.from_keywords({"race": "Vampiro"})
    god = nature.from_keywords({"class": "Deusa da lua"})
    zero = {key: 0 for key in KEYS}
    assert survival.track(zero, {}, 60, vamp) == {"fome": 0, "sede": 1.0, "energia": 1.0}
    assert survival.track(zero, {}, 60, god) == {"fome": 0, "sede": 0, "energia": 0}
    assert survival.stage_labels(zero, god) == []
    assert not survival.can_consume("drink", place_kind="comida_bebida", inventory=["água"], gold=5,
                                    scarcity="normal", nature=vamp)
    assert survival.can_consume("eat", place_kind="comida_bebida", inventory=[], gold=5,
                                scarcity="normal", nature=nature.DEFAULT)


def test_android_battery_label():
    labels = survival.stage_labels(_needs(energia=20, fome=0, sede=0), ANDROID)
    assert labels == [{"need": "energia", "stage": "forte", "label": "Bateria fraca"}]


# Rótulos, condições e avisos

def test_stage_labels_in_portuguese_only_not_ok():
    labels = survival.stage_labels(_needs(sede=50, fome=20, energia=5, higiene=40, social=20, bexiga=3), HUMAN)
    assert labels == [
        {"need": "sede", "stage": "leve", "label": "Com sede"},
        {"need": "fome", "stage": "forte", "label": "Faminto"},
        {"need": "energia", "stage": "critico", "label": "Desabando"},
        {"need": "social", "stage": "forte", "label": "Sozinho"},
        {"need": "bexiga", "stage": "critico", "label": "Apertado"},
    ]
    critical = survival.stage_labels(_needs(sede=0, fome=0), HUMAN)
    assert [row["label"] for row in critical] == ["Desidratando", "Morrendo de fome"]


def test_conditions_progress_with_deprivation():
    assert survival.conditions({}, CFG) == []
    assert survival.conditions({"sede": 12}, CFG) == [{"kind": "fraqueza", "label": "Fraqueza", "penalty": 1}]
    assert survival.conditions({"sede": 24}, CFG) == [
        {"kind": "desidratacao", "label": "Desidratação", "penalty": 2}]
    assert survival.conditions({"fome": 72}, CFG) == [{"kind": "fraqueza", "label": "Fraqueza", "penalty": 1}]
    assert survival.conditions({"fome": 96}, CFG) == [{"kind": "desnutricao", "label": "Desnutrição", "penalty": 2}]
    assert survival.conditions({"energia": 24}, CFG) == [{"kind": "exaustao", "label": "Exaustão", "penalty": 2}]
    both = survival.conditions({"sede": 12, "fome": 72}, CFG)
    assert both == [{"kind": "fraqueza", "label": "Fraqueza", "penalty": 1}]


def test_warnings_are_ready_sentences_in_portuguese():
    assert survival.warnings(_needs(), {}, CFG, HUMAN) == []
    assert survival.warnings(_needs(sede=0), {"sede": 24}, CFG, HUMAN) == [
        "Você está desidratando: 1 dia sem beber."]
    assert survival.warnings(_needs(fome=0), {"fome": 96}, CFG, HUMAN) == [
        "Sem comer há 4 dias: você está desnutrido."]
    first = survival.warnings(_needs(sede=0), {"sede": 0.5}, CFG, HUMAN)
    assert len(first) == 1 and "beber" in first[0]
    dying = survival.warnings(_needs(sede=0), {"sede": 50}, CFG, HUMAN)
    assert len(dying) == 1 and "morrendo de sede" in dying[0] and "2 dias" in dying[0]


def test_warnings_ignore_need_that_is_back_above_zero():
    assert survival.warnings(_needs(sede=40), {"sede": 30}, CFG, HUMAN) == []


# Settings do mundo

def test_world_settings_override_defaults():
    assert survival.settings({}) == survival.DEFAULT_SETTINGS
    sim = {"world": {"survival": {"thirst_death_days": 5, "hunger_weak_days": "x", "enabled": False,
                                  "hunger_death_days": -1, "thirst_weak_days": "2"}}}
    got = survival.settings(sim)
    assert got["thirst_death_days"] == 5 and got["enabled"] is False
    assert got["hunger_weak_days"] == 3 and got["hunger_death_days"] == 21 and got["thirst_weak_days"] == 1
    assert survival.settings({"world": {"survival": {"enabled": True}}})["enabled"] is True


def test_custom_settings_change_lethal_and_disabled_turns_everything_off():
    slow = survival.settings({"world": {"survival": {"thirst_death_days": 5}}})
    assert survival.lethal({"sede": 72}, slow) is None
    assert survival.lethal({"sede": 120}, slow) == "sede"
    off = survival.settings({"world": {"survival": {"enabled": False}}})
    assert survival.lethal({"sede": 999, "fome": 999}, off) is None
    assert survival.conditions({"sede": 999}, off) == []
    assert survival.warnings(_needs(sede=0), {"sede": 999}, off, HUMAN) == []


# Escassez

def test_scarcity_from_place_then_world_then_normal():
    assert survival.scarcity_of({}) == "normal"
    sim = {"world": {"survival": {"scarcity": "escassez"}}}
    assert survival.scarcity_of(sim) == "escassez"
    assert survival.scarcity_of(sim, {"title": "Vila", "sheet": {"scarcity": "Fartura"}}) == "fartura"
    assert survival.scarcity_of(sim, {"title": "Vila", "sheet": '{"scarcity": "fome"}'}) == "fome"
    assert survival.scarcity_of(sim, {"title": "Vila", "sheet": '{"scarcity": "muita"}'}) == "escassez"
    assert survival.scarcity_of({"world": {"scarcity": "fome"}}) == "fome"


# can_consume

def _can(activity, place_kind="outro", inventory=(), gold=0, scarcity="normal", nature=HUMAN, **kw):
    return survival.can_consume(activity, place_kind=place_kind, inventory=list(inventory), gold=gold,
                                scarcity=scarcity, nature=nature, **kw)


def test_can_consume_by_place_and_gold():
    assert _can("eat", "comida_bebida", gold=1)
    assert not _can("eat", "comida_bebida", gold=0)
    assert _can("drink", "comida_bebida", gold=3, scarcity="escassez")
    assert not _can("drink", "comida_bebida", gold=50, scarcity="fome")
    assert _can("eat", "moradia")
    assert not _can("eat", "moradia", scarcity="escassez")
    assert not _can("eat", "moradia", scarcity="fome")
    assert not _can("eat", "comercio", gold=10)


def test_can_drink_in_the_wild_only_with_water_nearby():
    assert _can("drink", "ermo", place_text="Floresta às margens do rio")
    assert _can("drink", "outro", place_text="Lago Azul")
    assert _can("drink", "ermo", place_text="Old well")
    assert not _can("drink", "ermo", place_text="Deserto de sal")
    assert not _can("eat", "ermo", place_text="Floresta do rio")
    assert not _can("drink", "ermo")


def test_can_consume_from_inventory_even_in_famine():
    assert _can("eat", "ermo", inventory=["Pão dormido"], scarcity="fome")
    assert _can("eat", "transporte", inventory=["ração de viagem"])
    assert _can("drink", "ermo", inventory=["Cantil de couro"], scarcity="fome")
    assert _can("drink", "ermo", inventory=["Garrafa de vinho"])
    assert not _can("eat", "ermo", inventory=["Espada longa", "Corda"])
    assert not _can("drink", "ermo", inventory=["Pão"])
    assert not _can("eat", "ermo", inventory=["Cantil"])


def test_can_consume_respects_nature():
    assert not _can("eat", "comida_bebida", gold=5, inventory=["pão"], nature=VAMPIRE)
    assert not _can("drink", "comida_bebida", gold=5, inventory=["água"], nature=VAMPIRE)
    assert _can("feed", "ermo", nature=VAMPIRE)
    assert not _can("feed", "moradia", nature=VAMPIRE)
    assert not _can("feed", "ermo", nature=HUMAN)
    assert _can("sleep", "moradia", scarcity="fome")


# --- revisão: sem economia, recipientes vazios e de onde veio -----------------

def test_no_economy_does_not_charge_at_the_tavern():
    assert _can("drink", "comida_bebida", gold=None)
    assert _can("eat", "comida_bebida", gold=None, scarcity="escassez")
    assert not _can("eat", "comida_bebida", gold=None, scarcity="fome")
    # Com economia, continua pedindo ao menos 1 moeda.
    assert not _can("eat", "comida_bebida", gold=0)


def test_empty_container_is_not_a_drink():
    assert _can("drink", "ermo", inventory=[{"name": "Cantil de água", "charges": 2}])
    assert not _can("drink", "ermo", inventory=[{"name": "Cantil de água", "charges": 0}])
    assert not _can("drink", "ermo", inventory=[{"name": "Odre", "qty": 1, "charges": 0}])
    assert _can("drink", "ermo", inventory=[{"name": "Cantil de água", "charges": 0}, "Garrafa de vinho"])


def test_consume_source_prefers_the_place_then_the_inventory():
    def source(activity, place_kind, inventory=(), gold=None, **kw):
        return survival.consume_source(activity, place_kind=place_kind, inventory=list(inventory), gold=gold,
                                       scarcity=kw.pop("scarcity", "normal"), nature=HUMAN, **kw)
    assert source("drink", "comida_bebida", ["Cantil"]) == "place"
    assert source("drink", "ermo", ["Cantil"]) == "inventory"
    assert source("drink", "ermo", ["Cantil"], place_text="Margem do rio") == "place"
    assert source("eat", "ermo") == ""
