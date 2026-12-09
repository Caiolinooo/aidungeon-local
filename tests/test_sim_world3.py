"""Motor de mundo 3: prontos, poderes aprendidos, grupo pela crônica, criaturas,
reinos e áreas, nomes de atributo, venda, desfazer parcial e acesso ao mapa."""

from __future__ import annotations

import json

import httpx
import pytest

from app import db, npc_chronicle, world_facts, world_map
from app.sim import (
    creatures, engine, learning, party, premade, quests, realms, rules, state, traits, triggers, world,
)

from conftest import TEST_AUTH_USER, make_adventure
from test_sim_rules import Script, _actor, _intent


def _hero(sim):
    return sim["actors"]["hero"]


PREMADE = {
    "premade_characters": [{
        "name": "Ilsa do Cais", "description": "Contrabandista.", "backstory": "Deve favores.",
        "traits": ["Ladino"], "attributes": {"dex": 18, "cha": 14},
        "items": [{"name": "Carta selada", "qty": 1}],
    }],
}


# --- F12 personagens prontos -------------------------------------------------

def test_premade_keeps_wounds_and_locks_after_xp():
    sim, pack, _key = _actor()
    sim["world"] = dict(PREMADE)
    actor = _hero(sim)
    actor["hp"] = actor["hp_max"] - 5
    premade.choose(sim, actor, pack, "Ilsa do Cais")
    assert actor["hp"] == actor["hp_max"] - 5
    other, _pack, _key = _actor()
    other["world"] = dict(PREMADE)
    _hero(other)["xp"] = 10
    assert premade.pristine(_hero(other)) is False


def test_player_guess_never_shrinks_a_creature():
    sim, pack, _key = _actor()
    sim["world"] = {"npc_types": [{"name": "Afogado", "hp_mult": 0.25}]}
    foe = rules._find_or_create_foe(sim, pack, {"target": "Guarda", "creature": "afogado"}, [], Script([]))
    assert foe["hp_max"] == int(pack["toughness"]["normal"]["hp"])
    card = {"id": "c", "type": "character", "title": "Morto", "sheet": json.dumps({"creature": "Afogado"})}
    weak = rules._find_or_create_foe(sim, pack, {"target": "Morto"}, [card], Script([]))
    assert weak["type"] == "Afogado" and weak["hp_max"] < foe["hp_max"]


def test_premade_sets_attributes_traits_and_items():
    sim, pack, _key = _actor()
    sim["world"] = dict(PREMADE)
    actor = _hero(sim)
    note = premade.choose(sim, actor, pack, "ilsa do cais")
    assert note == "Você agora é Ilsa do Cais."
    assert actor["abilities"]["dex"] == 18 and actor["abilities"]["str"] == 16
    assert actor["ac"] == 10 + 4
    assert actor["traits"] == ["Ladino"] and actor["premade"] == "Ilsa do Cais"
    assert any(row["name"] == "Carta selada" for row in actor["inventory"])
    with pytest.raises(quests.QuestError) as exc:
        premade.choose(sim, actor, pack, "Ilsa do Cais")
    assert exc.value.code == "premade_locked"


def test_custom_traits_wait_for_a_premade_when_the_world_says_so():
    sim, pack, _key = _actor()
    sim["world"] = {**PREMADE, "character_creation": {"custom_allowed": False}}
    actor = _hero(sim)
    with pytest.raises(quests.QuestError) as exc:
        traits.choose(sim, actor, pack, "Guerreiro")
    assert exc.value.code == "premade_required"
    assert premade.public(sim, None)["can_choose"] is True


def test_premade_route(client):
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    base = f"/api/adventures/{adv['id']}/sim"
    assert client.put(f"{base}/pack", json={"pack": "d20"}).status_code == 200
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adv["id"]))
        sim["world"] = dict(PREMADE)
        db.set_sim_state(conn, adv["id"], sim)
    assert client.get(base).json()["premade"]["can_choose"] is True
    view = client.post(f"{base}/actor/premade", json={"name": "Ilsa do Cais"}).json()
    assert view["premade"]["chosen"] == "Ilsa do Cais"
    assert view["traits"]["chosen"] == ["Ladino"]
    assert client.post(f"{base}/actor/premade", json={"name": "Ilsa do Cais"}).status_code == 409


# --- F13 poderes aprendidos ----------------------------------------------------

def test_great_success_marks_then_the_power_is_learned_once():
    sim, pack, _key = _actor()
    actor = _hero(sim)
    sim["turn"] = 5
    assert learning.mark(sim, actor, "hero", {"tier": "success"}, "salto", "Atletismo") is False
    assert learning.mark(sim, actor, "hero", {"tier": "great_success"}, "Salto o abismo", "Atletismo")
    power = learning.clamp(traits.normalize_power(
        {"name": "Salto do Abismo", "bonus": 9, "cooldown": 1, "kinds": ["skill"], "damage": "1d6"},
    ))
    assert power["bonus"] == 3 and power["cooldown"] == 3 and "damage" not in power
    note = learning.apply(sim, actor, "hero", power, pack)
    assert note == "Poder aprendido: Salto do Abismo."
    assert "power_pending" not in actor
    assert [p["name"] for p in traits.powers(sim, actor, pack)] == ["Salto do Abismo"]
    # Intervalo: logo depois, outra façanha não marca.
    sim["turn"] = 6
    assert learning.mark(sim, actor, "hero", {"tier": "critical_success"}, "outra", "") is False
    assert learning.forget(actor, "salto do abismo") and traits.powers(sim, actor, pack) == []


def test_pending_power_belongs_to_each_character():
    sim, pack, _key = _actor()
    rules.ensure_actor(sim, pack, "maria", "Maria", {})
    learning.mark(sim, sim["actors"]["maria"], "maria", {"tier": "great_success"}, "feito", "")
    learning.mark(sim, _hero(sim), "hero", {"tier": "critical_success"}, "outro feito", "")
    assert sim["actors"]["maria"]["power_pending"]["action"] == "feito"
    assert _hero(sim)["power_pending"]["action"] == "outro feito"


def test_learned_power_dice_are_capped():
    big = learning.clamp(traits.normalize_power(
        {"name": "Matadeuses", "kinds": ["attack"], "damage": "20d999+999", "heal": "1d6"}))
    assert "damage" not in big and big["heal"] == "1d6"


def test_turn_learns_the_power_generated_before_the_lock(tmp_db, monkeypatch):
    from test_sim_flow import ATTACK, _armed, _events, _Narrator

    class Teacher(_Narrator):
        def transport(self):
            inner = super().transport()

            def handler(request):
                if request.url.path.endswith("/chat/completions"):
                    payload = json.loads(request.content.decode("utf-8"))
                    system = (payload.get("messages") or [{}])[0].get("content") or ""
                    if "Crie UM poder" in system:
                        self.calls.append(payload)
                        body = json.dumps({"name": "Fúria do Pátio", "description": "Golpe em giro.",
                                           "bonus": 2, "cooldown": 4, "kinds": ["attack"], "damage": "1d4"})
                        return httpx.Response(200, json={"choices": [{"message": {"content": body}}]})
                return inner.handle_request(request)
            return httpx.MockTransport(handler)

    adv = _armed(monkeypatch)
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adv["id"]))
        sim["actors"]["hero"]["power_pending"] = {"actor": "hero", "turn": 0, "tier": "great_success",
                                                  "action": "Derrubo três guardas", "skill": ""}
        db.set_sim_state(conn, adv["id"], sim)
    events = _events(adv["id"], Teacher(ATTACK), "Ataco o goblin com minha espada")
    resolution = next(event["data"] for event in events if event["event"] == "rules_roll")
    assert "Poder aprendido: Fúria do Pátio." in resolution["notes"]
    with db.session() as conn:
        saved = state.load(db.get_adventure(conn, adv["id"]))
    actor = saved["actors"]["hero"]
    assert [row["name"] for row in actor["learned_power_defs"]] == ["Fúria do Pátio"]
    assert "power_pending" not in actor


# --- F14 grupo pela crônica -----------------------------------------------------

def test_chronicle_party_moves_join_and_leave(tmp_db):
    sim, _pack, _key = _actor()
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Porto")
        db.set_sim_state(conn, adv["id"], sim)
        card = db.insert_card(conn, adv["id"], type="character", title="Bram", entry="ferreiro")
    notes = party.apply_moves(adv["id"], [{"card_id": card["id"], "name": "Bram", "move": "joins"}])
    assert notes == ["Bram entrou no grupo."]
    notes = party.apply_moves(adv["id"], [{"card_id": card["id"], "name": "Bram", "move": "leaves"}])
    assert notes == ["Bram deixou o grupo."]
    with db.session() as conn:
        assert state.load(db.get_adventure(conn, adv["id"]))["party"] == {}


def test_chronicle_payload_reports_party_move(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Porto")
        result = npc_chronicle.apply_chronicle(conn, adv["id"], {"characters": [
            {"name": "Bram", "summary": "Ferreiro do porto.", "facts": ["Aceita seguir o jogador."],
             "status": "alive", "party": "joins"},
            {"name": "Lia", "summary": "Pescadora.", "facts": ["Conserta redes."], "status": "alive"},
        ]}, plot="")
    assert [(row["name"], row["move"]) for row in result["party"]] == [("Bram", "joins")]


def test_chronicle_party_join_is_dropped_for_a_resisting_person():
    assessment = world_facts.Assessment(resisted=["Bram"])
    out = world_facts.filter_chronicle_payload(
        {"characters": [{"name": "Bram", "party": "joins", "facts": []}]}, assessment,
    )
    assert out["characters"][0]["party"] == ""


def test_party_moves_are_ignored_without_an_engine(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Sem motor")
    assert party.apply_moves(adv["id"], [{"card_id": "x", "name": "Bram", "move": "joins"}]) == []


# --- F15 criaturas, dano e nível -------------------------------------------------

UNDEAD = {"npc_types": [{"name": "Morto-vivo", "resistances": ["físico"],
                         "vulnerabilities": ["fogo"], "immunities": ["veneno"]}]}


def test_creature_type_halves_physical_damage():
    sim, pack, key = _actor()
    sim["world"] = dict(UNDEAD)
    # Acerta (15) e o dano 1d8 rola 8: 8 + 3 = 11 → resistente, 5.
    out = rules.resolve(sim, pack, _intent(kind="attack", target="Esqueleto", weapon="espada",
                                           creature="morto-vivo"), key, [], 0, Script([15, 8]))
    foe = sim["foes"]["esqueleto"]
    assert foe["type"] == "Morto-vivo"
    damage = next(step["text"] for step in out.steps if step["label"] == "damage")
    assert "resiste a fisico: 11→5" in damage


def test_damage_type_from_world_item_and_multipliers():
    sim = {"world": {**UNDEAD, "items": [{"name": "Tocha", "category": "weapon", "slot": "arma",
                                          "dice": "1d4", "damage_type": "fogo"}]}}
    foe = {"name": "Zumbi", "type": "Morto-vivo"}
    assert creatures.apply_damage(sim, foe, 4, "fogo") == (8, " (Zumbi vulnerável a fogo: 4→8)")
    assert creatures.apply_damage(sim, foe, 4, "veneno")[0] == 0
    assert creatures.apply_damage(sim, {"name": "Lobo"}, 4, "fogo") == (4, "")
    from app.sim import packs
    spec = rules._pick_weapon(sim, {"inventory": []}, packs.load_pack("d20"), "tocha")
    assert spec["damage_type"] == "fogo"


def test_region_sets_npc_level_and_card_level_wins():
    sim, pack, _key = _actor()
    sim["world"] = {"regions": [{"name": "Pântano", "npc_level": [4, 4]}]}
    sim["here"] = {"region": "Pântano"}
    foe = rules._find_or_create_foe(sim, pack, {"target": "Sapo", "toughness": "normal"}, [], Script([]))
    base = pack["toughness"]["normal"]
    assert foe["level"] == 4
    assert foe["hp_max"] == round(int(base["hp"]) * 1.3)
    assert foe["atk"] == int(base["atk"]) + 1
    card = {"id": "c", "type": "character", "title": "Rei", "sheet": json.dumps({"level": 9})}
    king = rules._find_or_create_foe(sim, pack, {"target": "Rei"}, [card], Script([]))
    assert king["level"] == 9
    assert "nível 4" in creatures.narrator_line(sim)


def test_world_validation_of_new_sections():
    _clean, errors, _warnings = world.validate({
        "npc_types": [{"description": "sem nome"}],
        "regions": [{"name": "X", "npc_level": "alto"}],
        "realms": [{"name": "Céu", "known": False}],
        "premade_characters": [{"name": "A", "attributes": []}],
        "attribute_names": {"str": "Músculo"},
    })
    assert any(e.startswith("npc_types[0]") for e in errors)
    assert any(e.startswith("regions[0]") for e in errors)
    assert any(e.startswith("premade_characters[0]") for e in errors)
    assert not any(e.startswith("realms") for e in errors)


# --- F16 reinos e áreas ---------------------------------------------------------

def _two_places(conn, sheet_b: dict | None = None):
    adv = db.insert_adventure(conn, title="Porto")
    a = db.insert_card(conn, adv["id"], type="location", title="Cais",
                       sheet=json.dumps({"region": "Porto", "areas": ["Doca", {"name": "Taverna",
                                                                                "description": "Fumaça."}]}))
    b = db.insert_card(conn, adv["id"], type="location", title="Gruta",
                       sheet=json.dumps(sheet_b or {}))
    world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
    world_map.set_current_location(conn, adv["id"], a["id"])
    return adv, a, b


def test_unknown_realm_blocks_travel_until_revealed(tmp_db):
    sim, _pack, _key = _actor()
    sim["world"] = {"realms": [{"name": "Reino Submerso", "known": False}]}
    with db.session() as conn:
        adv, _a, b = _two_places(conn, {"world": "Reino Submerso"})
        db.set_sim_state(conn, adv["id"], sim)
        with pytest.raises(ValueError, match="realm_unknown"):
            world_map.travel(conn, adv["id"], b["id"])
        payload = world_map.map_payload(conn, adv["id"])
        assert next(n for n in payload["locations"] if n["id"] == b["id"])["locked"] is True
        loaded = state.load(db.get_adventure(conn, adv["id"]))
        assert triggers.apply_effect(loaded, {"type": "realm_reveal", "name": "reino submerso"}) \
            == "Novo reino descoberto: Reino Submerso."
        db.set_sim_state(conn, adv["id"], loaded)
        assert world_map.travel(conn, adv["id"], b["id"])["travelled"] is True


def test_area_inside_the_current_location_reaches_the_narrator(tmp_db):
    sim, _pack, _key = _actor()
    with db.session() as conn:
        adv, a, _b = _two_places(conn)
        db.set_sim_state(conn, adv["id"], sim)
        result = world_map.set_area(conn, adv["id"], "taverna")
        assert result == {"note": "Você está em Taverna.", "area": "Taverna"}
        payload = world_map.map_payload(conn, adv["id"])
        assert payload["area"] == "Taverna"
        assert [row["name"] for row in next(n for n in payload["locations"] if n["id"] == a["id"])["areas"]] \
            == ["Doca", "Taverna"]
        saved = state.load(db.get_adventure(conn, adv["id"]))
        with pytest.raises(quests.QuestError):
            world_map.set_area(conn, adv["id"], "Biblioteca")
    assert realms.narrator_line(saved) == "Área atual: Taverna (Cais). Fumaça."
    assert "Área atual: Taverna" in state.render_world({"sim_state": saved})


def test_area_route_and_travel_clears_area(client):
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    sim, _pack, _key = _actor()
    with db.session() as conn:
        a = db.insert_card(conn, adv["id"], type="location", title="Cais",
                           sheet=json.dumps({"areas": ["Doca"]}))
        b = db.insert_card(conn, adv["id"], type="location", title="Farol")
        world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
        world_map.set_current_location(conn, adv["id"], a["id"])
        db.set_sim_state(conn, adv["id"], sim)
    body = client.post(f"/api/adventures/{adv['id']}/map/area", json={"name": "Doca"}).json()
    assert body["area"] == "Doca" and body["note"] == "Você está em Doca."
    assert client.post(f"/api/adventures/{adv['id']}/map/area", json={"name": "Nada"}).status_code == 404
    assert client.post(f"/api/adventures/{adv['id']}/map/travel/{b['id']}").status_code == 200
    with db.session() as conn:
        assert "area" not in state.load(db.get_adventure(conn, adv["id"]))


# --- F17 nomes de atributo ------------------------------------------------------

def test_attribute_names_reach_steps_and_narrator():
    sim, pack, key = _actor()
    sim["world"] = {"attribute_names": {"str": {"name": "Músculo", "short": "MUS"}, "wis": "Maré"}}
    assert world.attribute_names(sim) == {"str": {"name": "Músculo", "short": "MUS"},
                                          "wis": {"name": "Maré", "short": "MAR"}}
    out = rules.resolve(sim, pack, _intent(kind="skill", ability="str", skill="Atletismo"),
                        key, [], 0, Script([12]))
    assert "(MUS)" in out.steps[0]["text"]
    line = state._actor_line(_hero(sim), "Ouro", sim, pack)
    assert "Músculo 16" in line and "Maré 10" in line


# --- F18 valor e venda ----------------------------------------------------------

def test_sell_uses_catalog_value_and_buy_uses_catalog_price():
    sim, pack, key = _actor()
    sim["world"] = {"items": [{"name": "Colar de pérolas", "tier": "raro", "value": 40}]}
    actor = _hero(sim)
    actor["resources"]["gold"] = 100
    rules.resolve(sim, pack, _intent(kind="buy", item="colar de pérolas", gold=1), key, [], 0, Script([]))
    assert actor["resources"]["gold"] == 60
    rules._add_item(actor, "Faca velha", 1)
    out = rules.resolve(sim, pack, _intent(kind="sell", item="colar de pérolas"), key, [], 0, Script([]))
    assert actor["resources"]["gold"] == 80
    assert "Vende Colar de pérolas por 20." in out.steps[0]["text"]
    rules.resolve(sim, pack, _intent(kind="sell", item="faca velha", gold=500), key, [], 0, Script([]))
    assert actor["resources"]["gold"] == 85
    # Nome parecido não herda o preço do catálogo.
    rules._add_item(actor, "Colar de pérolas falso", 1)
    rules.resolve(sim, pack, _intent(kind="sell", item="colar de pérolas falso"), key, [], 0, Script([]))
    assert actor["resources"]["gold"] == 85
    refused = rules.resolve(sim, pack, _intent(kind="sell", item="espada mágica"), key, [], 0, Script([]))
    assert refused.refusal == "Você não tem espada mágica para vender."


def test_public_items_show_tier_and_value():
    from app.sim import gear
    sim, pack, _key = _actor()
    sim["world"] = {"items": [{"name": "Colar", "tier": "raro", "value": 40}]}
    rules._add_item(_hero(sim), "Colar", 1)
    row = gear.public_items(sim, _hero(sim), pack)[0]
    assert row["tier"] == "raro" and row["value"] == 40


# --- F19 desfazer parcial --------------------------------------------------------

def test_merge_back_restores_turn_changes_and_keeps_later_ones():
    before = {"turn": 1, "actors": {"hero": {"hp": 10, "xp": 0, "inventory": [{"name": "Espada"}]}},
              "foes": {}}
    after = {"turn": 2, "actors": {"hero": {"hp": 6, "xp": 50, "inventory": [{"name": "Espada"}]}},
             "foes": {"goblin": {"dead": True}}}
    current = {"turn": 2, "actors": {"hero": {"hp": 6, "xp": 50,
                                              "inventory": [{"name": "Espada", "equipped": "arma"}]}},
               "foes": {"goblin": {"dead": True}}, "here": {"title": "Farol"}}
    merged = engine.merge_back(before, after, current)
    assert merged["turn"] == 1 and merged["foes"] == {}
    assert merged["actors"]["hero"]["hp"] == 10 and merged["actors"]["hero"]["xp"] == 0
    assert merged["actors"]["hero"]["inventory"][0]["equipped"] == "arma"
    assert merged["here"] == {"title": "Farol"}


def test_merge_keeps_gold_and_inventory_together():
    before = {"actors": {"hero": {"resources": {"gold": 50}, "inventory": []}}}
    after = {"actors": {"hero": {"resources": {"gold": 10}, "inventory": [{"name": "Arco"}]}}}
    current = {"actors": {"hero": {"resources": {"gold": 10},
                                   "inventory": [{"name": "Arco", "equipped": "arma"}]}}}
    merged = engine.merge_back(before, after, current)
    assert merged["actors"]["hero"]["resources"]["gold"] == 10
    assert merged["actors"]["hero"]["inventory"][0]["equipped"] == "arma"


def test_undo_button_keeps_an_equip_made_after_the_turn(tmp_db, monkeypatch):
    from app import game_engine
    from test_sim_flow import ATTACK, _armed, _events, _Narrator
    adv = _armed(monkeypatch)
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adv["id"]))
        sim["world"] = {"narrator": "Mundo de teste."}
        db.set_sim_state(conn, adv["id"], sim)
    _events(adv["id"], _Narrator(ATTACK), "Ataco o goblin com minha espada")
    with db.session() as conn:
        sim = state.load(db.get_adventure(conn, adv["id"]))
        assert sim["foes"]["goblin"]["dead"] is True
        stored = db.get_action_rules(conn, max(
            a["id"] for a in db.list_actions(conn, adv["id"]) if a["type"] == "do"))
        assert "world" not in stored["before"] and "world" not in stored["after"]
        sim["mode"] = "brutal"
        db.set_sim_state(conn, adv["id"], sim)
    game_engine.handle_undo(adv["id"])
    with db.session() as conn:
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert saved["foes"] == {}
    assert saved["mode"] == "brutal"
    assert saved["world"] == {"narrator": "Mundo de teste."}


def test_revert_keeps_a_change_made_after_the_turn(tmp_db):
    sim, _pack, _key = _actor()
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Undo")
        action = db.insert_action(conn, adv["id"], 0, "do", "> You attack")
        before = state.snapshot(sim)
        sim["actors"]["hero"]["hp"] = 3
        db.set_action_rules(conn, int(action["id"]), {"before": before, "after": state.snapshot(sim),
                                                       "cards": {}, "resolution": {}})
        sim["mode"] = "brutal"
        db.set_sim_state(conn, adv["id"], sim)
        assert engine.revert(conn, adv["id"], int(action["id"])) is True
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert saved["actors"]["hero"]["hp"] == before["actors"]["hero"]["hp"]
    assert saved["mode"] == "brutal"


# --- F20 mapa só para participantes ----------------------------------------------

def test_map_routes_hide_someone_elses_adventure(client):
    adv = make_adventure(title="Alheia", owner="outra_pessoa")
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], type="location", title="Cais")
    base = f"/api/adventures/{adv['id']}"
    for method, path, body in (
        ("get", f"{base}/map", None),
        ("get", f"{base}/journal", None),
        ("post", f"{base}/map/travel/{card['id']}", None),
        ("post", f"{base}/map/reveal/{card['id']}", None),
        ("post", f"{base}/map/area", {"name": ""}),
        ("post", f"{base}/map/world-type", {"world_type": "fictional"}),
    ):
        response = getattr(client, method)(path, json=body) if body is not None else getattr(client, method)(path)
        assert response.status_code in (403, 404), (path, response.status_code)


# --- mundo vivo: viagem passa o tempo, grupo sem pacote ------------------------------

def _living_world(conn, owner: str = TEST_AUTH_USER, *, minute: int = 8 * 60, distance: int = 20):
    """Aventura sem pacote com a vida do mundo ligada e dois lugares a `distance` km."""
    from app.sim import clock, life
    adv = db.insert_adventure(conn, title="Estrada", owner=owner)
    a = db.insert_card(conn, adv["id"], type="location", title="Vila",
                       sheet=json.dumps({"coordinates": {"x": 0, "y": 0}}))
    b = db.insert_card(conn, adv["id"], type="location", title="Mosteiro",
                       sheet=json.dumps({"coordinates": {"x": distance, "y": 0}}))
    world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
    world_map.set_current_location(conn, adv["id"], a["id"])
    sim = state.empty()
    clock.ensure(sim)["minute"] = minute
    sim["life"]["migrated"] = life.MIGRATION
    db.set_sim_state(conn, adv["id"], sim)
    return adv, a, b


def test_travel_without_a_pack_passes_the_hours_of_the_road(tmp_db):
    with db.session() as conn:
        adv, _a, b = _living_world(conn)
        db.insert_card(conn, adv["id"], type="character", title="Ana", sheet="{}",
                       player_username=TEST_AUTH_USER)
        result = world_map.travel(conn, adv["id"], b["id"], user=TEST_AUTH_USER)
        saved = state.load(db.get_adventure(conn, adv["id"]))
    trip = result["trip"]
    assert trip["minutes"] == 240
    assert saved["life"]["minute"] == 12 * 60 and saved["life"]["day"] == 1
    assert trip["encounter"] is None
    assert not any("XP" in note for note in trip["notes"])
    actor = saved["actors"][state.actor_key(TEST_AUTH_USER)]
    assert actor["name"] == "Ana" and not actor.get("xp")
    assert actor["needs"]["sede"] < 80
    assert saved["here"]["card_id"] == b["id"]


def test_travel_can_kill_of_thirst_because_the_player_chose_to_go(tmp_db):
    with db.session() as conn:
        adv, _a, b = _living_world(conn)
        db.insert_card(conn, adv["id"], type="character", title="Ana", sheet="{}",
                       player_username=TEST_AUTH_USER)
        sim = state.load(db.get_adventure(conn, adv["id"]))
        sim["actors"] = {state.actor_key(TEST_AUTH_USER): {
            "name": "Ana", "needs": {"fome": 80, "sede": 0, "energia": 80, "higiene": 80,
                                      "social": 80, "diversao": 80, "bexiga": 80},
            "deprivation": {"fome": 0, "sede": 70, "energia": 0}}}
        db.set_sim_state(conn, adv["id"], sim)
        trip = world_map.travel(conn, adv["id"], b["id"], user=TEST_AUTH_USER)["trip"]
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert saved["ended"]["result"] == "lose"
    assert saved["actors"][state.actor_key(TEST_AUTH_USER)]["dead"] is True
    assert "Fim de jogo: Derrota." in trip["notes"]


def test_travel_by_a_guest_without_a_card_moves_no_body(tmp_db):
    with db.session() as conn:
        adv, _a, b = _living_world(conn)
        db.insert_card(conn, adv["id"], type="character", title="Bia", sheet="{}",
                       player_username="outra_pessoa")
        world_map.travel(conn, adv["id"], b["id"], user=TEST_AUTH_USER)
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert saved["life"]["minute"] == 12 * 60
    assert state.actor_key(TEST_AUTH_USER) not in (saved.get("actors") or {})


def test_travel_crossing_midnight_refreshes_feelings_and_queues_the_chronicle(tmp_db, monkeypatch):
    from app import npc_feelings, world_chronicle
    feelings, chronicles = [], []
    monkeypatch.setattr(npc_feelings, "refresh_all", lambda conn, aid, now: feelings.append(now) or 0)
    monkeypatch.setattr(world_chronicle, "enqueue_if_due",
                        lambda conn, aid, state=None: chronicles.append(aid) or None)
    with db.session() as conn:
        adv, _a, b = _living_world(conn, minute=22 * 60)
        world_map.travel(conn, adv["id"], b["id"], user=TEST_AUTH_USER)
        saved = state.load(db.get_adventure(conn, adv["id"]))
    assert saved["life"]["day"] == 2 and saved["life"]["minute"] == 2 * 60
    assert feelings == [1440 + 120] and chronicles == [adv["id"]]


def test_chronicle_party_join_works_with_the_living_world_and_no_pack(tmp_db):
    from app.sim import clock
    sim = state.empty()
    clock.ensure(sim)
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Porto")
        db.set_sim_state(conn, adv["id"], sim)
        card = db.insert_card(conn, adv["id"], type="character", title="Nara", entry="pescadora")
    notes = party.apply_moves(adv["id"], [{"card_id": card["id"], "name": "Nara", "move": "joins"}])
    assert notes == ["Nara entrou no grupo."]
    with db.session() as conn:
        members = state.load(db.get_adventure(conn, adv["id"]))["party"]
    assert [row["name"] for row in members.values()] == ["Nara"]
