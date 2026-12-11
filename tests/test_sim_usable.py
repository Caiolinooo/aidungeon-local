"""O motor decide o que dá para usar agora: itens da mochila e poderes."""

from __future__ import annotations

from app import db
from app.sim import ending, gear, rules, state, traits

from test_coop_table import _shared
from test_sim_rules import Script, _actor, _intent


def _hero(sim):
    return sim["actors"]["hero"]


def _rows(sim, pack):
    return {row["name"]: row for row in gear.public_items(sim, _hero(sim), pack)}


def _use(row):
    return row["use_as"], row["usable"], row["usable_reason"]


def test_backpack_item_is_usable_and_equipment_is_not():
    sim, pack, _key = _actor()
    actor = _hero(sim)
    actor["inventory"] = [
        {"name": "Poção de cura", "qty": 2}, {"name": "Tocha", "qty": 1},
        {"name": "Adaga", "qty": 1, "equipped": "arma"}, {"name": "Cota de malha", "qty": 1},
    ]
    rows = _rows(sim, pack)
    assert _use(rows["Poção de cura"]) == ("action", True, "")
    assert _use(rows["Tocha"]) == ("action", True, "")
    assert _use(rows["Adaga"]) == ("equipment", False, "Está equipado.")
    assert _use(rows["Cota de malha"]) == ("equipment", False, "É de equipar, não de usar.")


def test_dead_character_ended_adventure_and_empty_stack_say_why():
    sim, pack, _key = _actor()
    actor = _hero(sim)
    actor["inventory"] = [{"name": "Poção de cura", "qty": 1}, {"name": "Corda", "qty": 0}]
    assert _use(_rows(sim, pack)["Corda"]) == ("action", False, "Acabou.")
    actor["dead"] = True
    assert _use(_rows(sim, pack)["Poção de cura"]) == ("action", False, "Seu personagem morreu.")
    actor["dead"] = False
    ending.finish(sim, "win")
    assert _use(_rows(sim, pack)["Poção de cura"]) == ("action", False, "A aventura terminou.")


def test_down_or_dying_character_can_still_use_the_potion_that_lifts_it():
    sim, pack, key = _actor()
    actor = _hero(sim)
    actor["inventory"] = [{"name": "Poção de cura", "qty": 1}]
    actor.update(hp=0, down=True, dying={"turns": 2, "by": "Orc"})
    assert _use(_rows(sim, pack)["Poção de cura"]) == ("action", True, "")
    # A tela diz que dá, e o turno confirma: a poção levanta o personagem.
    out = rules.resolve(sim, pack, _intent(kind="use_item", item="poção"), key, [], 0, Script([4, 3]))
    assert out.refusal is None and actor["hp"] > 0 and not actor["down"]


def test_power_says_cooldown_then_missing_resource_then_ready():
    sim, pack, _key = _actor()
    sim["world"] = {
        "resources": [{"name": "Mana", "max": 5, "initial": 2}],
        "traits": [{"name": "Bruxa", "category": "classe", "powers": ["Raio", "Bênção", "Brisa"]}],
        "powers": [
            {"name": "Raio", "cost": {"resource": "Mana", "amount": 3}},
            {"name": "Bênção", "cooldown": 3, "cost": {"resource": "mana", "amount": 1}},
            {"name": "Brisa", "cost": {"resource": "Fôlego", "amount": 1}},
        ],
    }
    actor = _hero(sim)
    traits.choose(sim, actor, pack, "Bruxa")
    sim["turn"] = 4
    actor["cooldowns"] = {state.fold("Bênção"): 7}

    def view():
        powers = gear.mark_powers(sim, actor, traits.public(sim, actor, pack)["powers"])
        return {row["name"]: (row["usable"], row["usable_reason"]) for row in powers}

    # Mana ainda não aberta na ficha: vale o valor inicial (2), como no turno.
    actor["resources"].pop("Mana", None)
    assert view() == {
        "Raio": (False, "Falta Mana"),
        "Bênção": (False, "Recarrega em 2 turnos"),
        "Brisa": (False, "Falta Fôlego"),
    }
    actor["resources"]["Mana"] = 3
    actor["cooldowns"] = {state.fold("Bênção"): 6}
    assert view()["Raio"] == (True, "")
    assert view()["Bênção"] == (False, "Recarrega em 1 turno")
    actor["cooldowns"] = {}
    assert view()["Bênção"] == (True, "")
    actor["dead"] = True
    assert view()["Raio"] == (False, "Seu personagem morreu.")


def test_guest_gets_the_answer_for_their_own_character(client):
    aid, mira = _shared(client)
    base = f"/api/adventures/{aid}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    for who in (client, mira):
        res = who.post(f"{base}/action", json={"kind": "take", "item": "Poção de cura"})
        assert res.status_code == 200, res.text
    with db.session() as conn:
        sim = db.get_adventure(conn, aid)["sim_state"]
        sim["actors"][state.actor_key("Mira")]["dead"] = True
        db.set_sim_state(conn, aid, sim)

    def potion(who):
        view = who.get(base).json()
        row = next(item for item in view["items"] if item["name"] == "Poção de cura")
        return view["actor"]["name"], row["usable"], row["usable_reason"]

    assert potion(client) == ("Kael", True, "")
    assert potion(mira) == ("Lira", False, "Seu personagem morreu.")


def test_view_marks_every_power_of_the_player(client):
    aid, _mira = _shared(client)
    base = f"/api/adventures/{aid}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    assert client.post(f"{base}/action", json={"kind": "take", "item": "Tocha"}).status_code == 200
    assert client.post(f"{base}/actor/traits", json={"name": "Guerreiro"}).status_code == 200
    powers = client.get(base).json()["traits"]["powers"]
    assert powers and all(row["usable"] is True and row["usable_reason"] == "" for row in powers)
