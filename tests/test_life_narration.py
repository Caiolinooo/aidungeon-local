"""Bloco [Vida] do narrador: dia, corpo do jogador, quem está aqui, laços e boatos."""
from __future__ import annotations

import json
import re

from app import db
from app.sim import life_narration
from app.sim import state as sim_state


def _feeling(kind, intensity, toward="player"):
    return {"kind": kind, "intensity": intensity, "toward": toward, "cause": ""}


def _npc(conn, adventure_id, title, *, feelings=None, relations=None, status="alive"):
    sheet = {"status": status}
    if feelings:
        sheet["feelings"] = feelings
    if relations:
        sheet["relations"] = relations
    return db.insert_card(conn, adventure_id, title=title, type="character", sheet=json.dumps(sheet))


def _needs(**over):
    needs = {key: 80 for key in ("fome", "sede", "energia", "higiene", "social", "diversao", "bexiga")}
    needs.update(over)
    return needs


def _world(conn, *, sede=80, deprivation=None, entry="Uma viajante do norte.", pack="",
           with_people=True, text="Ana entra na Taverna do Porto."):
    """Aventura sem pacote, relógio nascido (world_on), Ana jogando na taverna."""
    adv = db.insert_adventure(conn, title="Porto", owner="ana")
    hero = db.insert_card(conn, adv["id"], title="Ana", type="character", entry=entry,
                          player_username="ana")
    tavern = db.insert_card(conn, adv["id"], title="Taverna do Porto", type="location",
                            entry="Uma taverna no cais.")
    people = {}
    npcs = {}
    if with_people:
        nara = _npc(conn, adv["id"], "Nara")
        tomas = _npc(conn, adv["id"], "Tomás", feelings=[_feeling("ressentimento", 95, nara["id"])],
                     relations={nara["id"]: {"trust": 5, "fear": 0, "affinity": 2}})
        lia = _npc(conn, adv["id"], "Lia", feelings=[_feeling("medo", 50)])
        bram = _npc(conn, adv["id"], "Bram")
        dead = _npc(conn, adv["id"], "Osvaldo", status="dead")
        sleeper = _npc(conn, adv["id"], "Dormente")
        people = {"nara": nara, "tomas": tomas, "lia": lia, "bram": bram, "dead": dead, "sleeper": sleeper}
        place = tavern["id"]
        npcs = {
            tomas["id"]: {"place": place, "activity": "drink", "needs": _needs(), "desires": [
                {"kind": "vinganca", "intensity": 80, "target": nara["id"], "target_name": "Nara"}]},
            nara["id"]: {"place": place, "activity": "work", "needs": _needs()},
            lia["id"]: {"place": "longe", "activity": "sleep", "needs": _needs()},
            bram["id"]: {"place": place, "activity": "fun", "needs": _needs()},
            dead["id"]: {"place": place, "activity": "other", "status": "dead"},
            sleeper["id"]: {"place": place, "activity": "sleep", "dormant": True},
        }
    sim = {
        "pack": pack,
        "here": {"card_id": tavern["id"]},
        "actors": {"ana": {"name": "Ana", "needs": _needs(sede=sede),
                           "deprivation": deprivation or {"fome": 0, "sede": 0, "energia": 0}}},
        "life": {
            "enabled": False, "world_on": True, "day": 3, "minute": 1290, "npcs": npcs,
            "events": [
                {"id": "e1", "kind": "briga", "day": 3, "minute": 600, "importance": 3,
                 "text": "Tomás brigou com Nara no cais."},
                {"id": "e2", "kind": "festa", "day": 3, "minute": 700, "importance": 2,
                 "text": "Bram deu uma festa na praça."},
                {"id": "e3", "kind": "roubo", "day": 2, "minute": 700, "importance": 2,
                 "text": "Alguém roubou o moinho."},
            ],
            "known": [{"id": "e3", "seen": True}, {"id": "e1"}, {"id": "e2"}],
        },
    }
    db.set_sim_state(conn, adv["id"], sim)
    db.insert_action(conn, adv["id"], 0, "story", text)
    adv = db.get_adventure(conn, adv["id"])
    return adv, hero, tavern, people


def _lines(conn, adv):
    actions = db.list_actions(conn, adv["id"])
    return life_narration.lines(conn, adv, sim_state.load(adv), actions)


def test_life_block_has_body_people_bonds_and_rumors(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=20)
        lines = _lines(conn, adv)
    text = "\n".join(lines)
    assert lines[0] == "[Vida] Dia 3 (quarta, Primavera)."
    assert len(lines) <= 6
    assert len(text) <= 560
    # Sede em 20 é o estágio forte: o narrador sabe sem ver o número.
    assert any(line.startswith("Você: Com muita sede") for line in lines)
    here = next(line for line in lines if line.startswith("Aqui: "))
    assert "Tomás (bebendo; ressentimento forte por Nara; quer vingança (Nara))" in here
    assert "Nara (trabalhando)" in here
    assert "Osvaldo" not in here and "Dormente" not in here and "Lia" not in here
    assert any(line.startswith("Entre eles: Tomás–Nara, inimigos") for line in lines)
    rumors = next(line for line in lines if line.startswith("Boatos aqui: "))
    assert "Bram deu uma festa" in rumors and "Tomás brigou" in rumors
    assert "moinho" not in rumors  # já visto
    assert lines[-1] == "Use com naturalidade; não cite números."
    # Sem números (o dia do cabeçalho é a exceção) e sem a hora.
    assert not re.search(r"\d", "\n".join(lines[1:]))
    assert "21" not in text


def test_people_cited_in_the_scene_come_first_and_at_most_three(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, text="Ana vê Lia e Bram perto do balcão.")
        lines = _lines(conn, adv)
    here = next(line for line in lines if line.startswith("Aqui: "))
    names = re.findall(r"(?:^Aqui: |\), )(\w+)", here)
    assert names[:2] == ["Lia", "Bram"]
    assert len(names) == 3
    # Lia foi citada mas a simulação a pôs longe: sem atividade de outro lugar.
    assert "Lia (medo moderado por você)" in here


def test_body_line_only_when_something_is_off(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=80)
        lines = _lines(conn, adv)
    assert not any(line.startswith("Você:") for line in lines)


def test_mild_thirst_reads_com_sede(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=30, with_people=False)
        lines = _lines(conn, adv)
    assert "Você: Com sede." in lines


def test_deprivation_brings_conditions_and_warnings_without_numbers(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=0, with_people=False,
                                              deprivation={"fome": 0, "sede": 13, "energia": 0})
        lines = _lines(conn, adv)
    body = next(line for line in lines if line.startswith("Você: "))
    assert "Desidratando" in body
    assert "Fraqueza" in body
    assert "fraco de sede" in body
    assert not re.search(r"\d", body)


def test_unusual_nature_rides_with_the_body(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=20, with_people=False,
                                              entry="Vampira antiga do porto.")
        lines = _lines(conn, adv)
    body = next(line for line in lines if line.startswith("Você: "))
    assert "Com muita sede de sangue" in body
    assert "Vampiro" in body


def test_ring_in_the_panel_inventory_counts_without_a_pack(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=30, with_people=False)
        db.update_adventure_ui_state(conn, adv["id"], {"inventory": [{"name": "Anel de imortalidade"}]})
        adv = db.get_adventure(conn, adv["id"])
        lines = _lines(conn, adv)
    body = next(line for line in lines if line.startswith("Você: "))
    assert "imortal" in body


def test_a_spent_revival_effect_no_longer_shows(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=30, with_people=False)
        db.update_adventure_ui_state(conn, adv["id"], {"world_effects": [
            {"kind": "blessing", "target": "Ana", "summary": "Ressurreição ativa"}]})
        adv = db.get_adventure(conn, adv["id"])
        fresh = next(line for line in _lines(conn, adv) if line.startswith("Você: "))
        sim = sim_state.load(adv)
        sim["actors"]["ana"]["spent_effects"] = ["ressurreicao ativa"]
        db.set_sim_state(conn, adv["id"], sim)
        adv = db.get_adventure(conn, adv["id"])
        spent = next(line for line in _lines(conn, adv) if line.startswith("Você: "))
    assert "volta com ressurreição ativa" in fresh.casefold()
    assert "volta" not in spent.casefold()


def test_nothing_to_say_gives_no_block(tmp_db):
    """Aventura nova (corpo bem, ninguém por perto, sem boatos): nada de [Vida]."""
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Nova")
        db.set_sim_state(conn, adv["id"], {"life": {"enabled": False, "world_on": True,
                                                     "day": 1, "minute": 480}})
        adv = db.get_adventure(conn, adv["id"])
        assert life_narration.lines(conn, adv, sim_state.load(adv), []) == []


def test_old_sim_state_without_new_keys_does_not_break(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Velha", owner="ana")
        db.insert_card(conn, adv["id"], title="Ana", type="character", player_username="ana")
        db.set_sim_state(conn, adv["id"], {
            "actors": {"ana": {"name": "Ana", "needs": {"fome": 15}}},
            "life": {"enabled": True, "day": "x", "npcs": {"c1": "lixo"}, "known": ["e9"]}})
        adv = db.get_adventure(conn, adv["id"])
        lines = life_narration.lines(conn, adv, sim_state.load(adv), [])
    assert lines[0].startswith("[Vida] Dia 1 ")
    assert "Você: Faminto." in lines


def test_render_block_without_pack_carries_only_the_life_lines(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=20)
        block = sim_state.render_block(adv, conn, db.list_actions(conn, adv["id"]))
    assert "[Estado simulado]" not in block
    assert block.startswith("[Vida] Dia 3")
    assert "Com muita sede" in block


def test_render_block_is_empty_without_pack_and_without_world(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Crua")
        assert sim_state.render_block(adv, conn, []) == ""


def test_render_block_with_pack_keeps_the_engine_block_and_adds_life(tmp_db):
    with db.session() as conn:
        adv, _hero, _tavern, _people = _world(conn, sede=20, pack="d20")
        engine, life_block = sim_state.render_parts(adv, conn, db.list_actions(conn, adv["id"]))
        block = sim_state.render_block(adv, conn, db.list_actions(conn, adv["id"]))
    assert engine.startswith("[Estado simulado]")
    assert life_block.startswith("[Vida]")
    assert block == engine + "\n" + life_block
