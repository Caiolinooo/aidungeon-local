"""Pesos de vínculo do NPC e o bloco que o narrador lê antes de escrever."""

from __future__ import annotations

import itertools
import json
import random

from app import context_builder as cb
from app import db, npc_assets, npc_bonds, npc_chronicle, npc_gate, settings_store
from app import npc_bonds as nb
from app import npc_feelings as nf

from conftest import add_action, make_adventure


def _update(card_id, target, delta, *, reason, evidence):
    return {
        "card_id": card_id,
        "target": target,
        "delta": delta,
        "reason": reason,
        "evidence": evidence,
    }


def test_emotion_for_card_does_not_borrow_the_other_persons_mood():
    elara = {"id": "elara", "title": "Elara", "triggers": [], "sheet": "{}"}
    lexi = {"id": "lexi", "title": "Lexi", "triggers": [], "sheet": "{}"}
    text = "Elara está furiosa, mas sorri. Lexi está aliviada."
    emotions = npc_bonds.emotions_for_cards([elara, lexi], text)
    assert emotions["elara"] == "anger"
    assert emotions["lexi"] == "joy"


def test_life_mood_canonical_neutral_wins_over_bonds_and_free_mood_still_maps():
    neutral = {
        "id": "elara", "title": "Elara", "triggers": [],
        "sheet": json.dumps({"life": {"mood": "neutral"}, "bonds": {"fear": 90}}),
    }
    happy = {
        "id": "lexi", "title": "Lexi", "triggers": [],
        "sheet": json.dumps({"life": {"mood": "muito feliz"}}),
    }
    emotions = npc_bonds.emotions_for_cards([neutral, happy], "Elara and Lexi wait.")
    assert emotions["elara"] == "neutral"
    assert emotions["lexi"] == "joy"


def test_reaction_and_initiative_persist_the_recovered_emotion(tmp_db):
    adv = make_adventure(title="Emoção persistida")
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], title="Elara", type="character", sheet="{}")
        payload = {
            "action": "Elara is furious.",
            "people": [{"name": "Elara", "card_id": card["id"], "aliases": ["Elara"]}],
        }
        result = npc_gate._normalize_payload({
            "decision": "allow",
            "reactions": [{"npc": "Elara", "card_id": card["id"], "reaction": "She smiles.", "emotion": "neutral"}],
            "initiative": {"npc": "Elara", "card_id": card["id"], "line": "She smiles.", "emotion": "neutral"},
        }, payload)
        npc_bonds.apply_adjudication(
            conn, adv["id"], result, seq=1, player_text=payload["action"])
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], card["id"])["sheet"])
    assert sheet["visual_state"]["emotion"] == "anger"


def test_player_card_is_not_selected_as_npc_for_voice():
    cards = [
        {"id": "elara", "title": "Elara", "type": "character", "triggers": [], "sheet": "{}"},
        {"id": "caio", "title": "Caio", "type": "character", "triggers": [],
         "player_username": "caio", "sheet": "{}"},
    ]
    assert npc_bonds.npc_emotion_for_line(cards, "Elara is afraid for Caio.") == "fear"


def test_material_deltas_persist_and_words_alone_do_not(tmp_db):
    adv = make_adventure(title="Bonds")
    with db.session() as conn:
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character",
            triggers=["Mira"], entry="Guarda.")
        kind = npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [_update(
                mira["id"], "player",
                {"trust": 4, "relationship": 3, "fear": -2},
                reason="ela aceita a ajuda",
                evidence="obrigado pela ajuda",
            )],
        }, seq=1, player_text="Eu agradeço a ajuda da Mira")
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
    assert kind[0]["delta"] == {"trust": 4, "relationship": 3, "fear": -2}
    assert sheet["bonds"]["trust"] == npc_bonds.DEFAULTS["trust"] + 4
    assert sheet["bonds"]["relationship"] == npc_bonds.DEFAULTS["relationship"] + 3
    assert sheet["bonds"]["fear"] == npc_bonds.DEFAULTS["fear"] - 2
    with db.session() as conn:
        untouched = npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [_update(
                mira["id"], "player", {"trust": 8},
                reason="conversa fiada", evidence="oi, tudo bem?",
            )],
        }, seq=2, player_text="Oi Mira, tudo bem?")
        again = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
    assert untouched == []
    assert again["bonds"]["trust"] == sheet["bonds"]["trust"]


def test_deltas_clamp_to_the_scale_and_to_the_turn(tmp_db):
    adv = make_adventure(title="Teto")
    with db.session() as conn:
        high = db.insert_card(
            conn, adv["id"], title="Alta", type="character", entry="A.",
            sheet=json.dumps({"bonds": {"trust": 98}}))
        mid = db.insert_card(
            conn, adv["id"], title="Meio", type="character", entry="B.",
            sheet=json.dumps({"bonds": {"trust": 40}}))
        low = db.insert_card(
            conn, adv["id"], title="Baixa", type="character", entry="C.",
            sheet=json.dumps({"bonds": {"trust": 3}}))
        npc_bonds.apply_adjudication(conn, adv["id"], {"relation_updates": [
            _update(high["id"], "player", {"trust": 50},
                     reason="ajuda", evidence="ela protegeu o grupo"),
            _update(mid["id"], "player", {"trust": 50},
                     reason="ajuda", evidence="ele salvou a criança"),
            _update(low["id"], "player", {"trust": -50},
                     reason="golpe", evidence="o soco quebrou o nariz"),
        ]}, seq=1, player_text="Eu ajudo e também soco")
        high_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], high["id"])["sheet"])
        mid_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mid["id"])["sheet"])
        low_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], low["id"])["sheet"])
    assert high_sheet["bonds"]["trust"] == 100
    assert mid_sheet["bonds"]["trust"] == 60
    assert low_sheet["bonds"]["trust"] == 0


def test_only_the_named_npc_changes(tmp_db):
    adv = make_adventure(title="Bonds")
    with db.session() as conn:
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character",
            triggers=["Mira"], entry="Guarda do portão.")
        tom = db.insert_card(
            conn, adv["id"], title="Tom", type="character",
            triggers=["Tom"], entry="Cozinheiro.")
        changed = npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [_update(
                mira["id"], "player", {"trust": 5},
                reason="ajuda", evidence="Mira agradece a proteção",
            )],
        }, seq=1, player_text="Eu protejo Mira")
        mira_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
        tom_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], tom["id"])["sheet"])
    assert len(changed) == 1
    assert changed[0]["card_id"] == mira["id"]
    assert mira_sheet["bonds"]["trust"] == npc_bonds.DEFAULTS["trust"] + 5
    assert "bonds" not in tom_sheet


def test_a_refused_kiss_costs_trust_instead_of_desire(tmp_db):
    adv = make_adventure(title="Recusa")
    with db.session() as conn:
        card = db.insert_card(
            conn, adv["id"], title="Elara", type="character",
            triggers=["Elara"], entry="Uma mulher.")
        npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [_update(
                card["id"], "player",
                {"desire": 10, "trust": -6, "fear": 6},
                reason="ela recusa o beijo",
                evidence="Elara recusa e dá um passo para trás",
            )],
        }, seq=1, player_text="Eu beijo Elara")
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], card["id"])["sheet"])
    assert sheet["bonds"]["desire"] == npc_bonds.DEFAULTS["desire"]
    assert sheet["bonds"]["fear"] == npc_bonds.DEFAULTS["fear"] + 6
    assert sheet["bonds"]["trust"] == npc_bonds.DEFAULTS["trust"] - 6


def test_moment_demands_a_visible_action():
    card = {"type": "character", "title": "Elara", "triggers": ["Elara"], "sheet": ""}
    block = npc_bonds.format_moment([card], "Elara está na pista.")
    assert "visible action" in block
    assert "stance resist" in block
    assert "do not instantly undress" in block


def test_stance_follows_the_numbers():
    def bonds(**over):
        data = dict(npc_bonds.DEFAULTS)
        data.update(over)
        return data

    assert npc_bonds.stance_of(bonds()) == "resist"
    assert npc_bonds.stance_of(bonds(trust=70, relationship=60, fear=10)) == "help"
    assert npc_bonds.stance_of(bonds(fear=75, boldness=30)) == "flee"
    assert npc_bonds.stance_of(bonds(trust=10, boldness=70, relationship=20, fear=10)) == "attack"
    assert npc_bonds.stance_of(bonds(desire=80, trust=50, fear=10)) == "flirt"


def test_moment_is_only_in_the_final_user_message(tmp_db):
    adv = make_adventure(title="Momento", authors_note="NPCs têm vontade própria.")
    add_action(adv["id"], 0, "start", "Mira waits by the gate.")
    add_action(adv["id"], 1, "do", "wave at Mira")
    add_action(adv["id"], 2, "continue", "Mira waves back, afraid.")
    with db.session() as conn:
        db.insert_card(
            conn, adv["id"], title="Mira", type="character",
            triggers=["Mira"], entry="Guarda do portão.",
            sheet=json.dumps({"bonds": {"fear": 80, "boldness": 20, "trust": 20}}),
        )
        actions = db.list_actions(conn, adv["id"])
        cfg = settings_store.runtime_config(conn)
        early = cb.build_context(adv, actions[:2], cfg, conn)
        built = cb.build_context(adv, actions, cfg, conn)

    # A user final antiga não vira mensagem da janela: o marcador fica só no fim.
    assert npc_bonds.MOMENT_MARKER in early.messages[-1]["content"]
    assert built.messages[:-1] == [
        early.messages[0],
        {"role": "user", "content": "Mira waits by the gate."},
        {"role": "user", "content": "\n> You wave at Mira\n"},
    ]
    for message in built.messages[:-1]:
        assert npc_bonds.MOMENT_MARKER not in message["content"]
    final = built.messages[-1]["content"]
    assert npc_bonds.MOMENT_MARKER in final
    assert "Mira:" in final
    assert "stance flee" in final
    assert "emotion fear" in final
    # O prefixo estável (system + janela) não carrega o bloco.
    assert npc_bonds.MOMENT_MARKER not in built.messages[0]["content"]
    window = "".join(message["content"] for message in built.messages[1:-1])
    assert "Mira waits by the gate." in window
    assert npc_bonds.MOMENT_MARKER not in window


def test_next_turn_keeps_the_prefix_when_bonds_change(tmp_db):
    adv = make_adventure(title="Prefixo")
    add_action(adv["id"], 0, "start", "Mira stands in the yard.")
    add_action(adv["id"], 1, "do", "look at Mira")
    with db.session() as conn:
        card = db.insert_card(
            conn, adv["id"], title="Mira", type="character",
            triggers=["Mira"], entry="Guarda.")
        actions = db.list_actions(conn, adv["id"])
        cfg = settings_store.runtime_config(conn)
        before = cb.build_context(adv, actions, cfg, conn)
        npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [{
                "card_id": card["id"],
                "target": "player",
                "delta": {"fear": 8, "trust": -6},
                "reason": "ameaça",
                "evidence": "ele ameaçou matar",
            }],
        }, seq=2, player_text="I threaten to kill Mira")
        after = cb.build_context(adv, actions, cfg, conn)
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], card["id"])["sheet"])
    assert before.messages[:-1] == after.messages[:-1]
    assert npc_bonds.MOMENT_MARKER in after.messages[-1]["content"]
    assert sheet["bonds"]["fear"] > npc_bonds.DEFAULTS["fear"]
    assert sheet["bonds"]["trust"] < npc_bonds.DEFAULTS["trust"]


def test_enrich_keeps_bonds():
    previous = {"appearance": "dark hair", "bonds": {"trust": 77, "fear": 10}}
    sheet = npc_assets._normalize_sheet(
        {"appearance": "other face", "personality": "quiet"}, previous)
    assert sheet["bonds"]["trust"] == 77
    assert sheet["appearance"] == "dark hair"


def test_chronicle_keeps_bonds(tmp_db):
    adv = make_adventure(title="Cronica")
    with db.session() as conn:
        card = db.insert_card(
            conn, adv["id"], title="Mira", type="character",
            triggers=["Mira"], entry="Guarda.",
            sheet=json.dumps({
                "notes": "guarda o portão",
                "bonds": {"trust": 70, "relationship": 40, "fear": 15,
                          "desire": 15, "boldness": 40},
            }),
        )
        cards = db.list_cards(conn, adv["id"])
        kind = npc_chronicle.apply_character(
            conn, adv["id"], cards,
            {"name": "Mira", "facts": ["viu o portao fechar a noite"]},
            set(),
        )
        assert kind == "updated"
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], card["id"])["sheet"])
    assert sheet["bonds"]["trust"] == 70


def test_small_talk_and_proximity_leave_bonds_at_zero(tmp_db):
    adv = make_adventure(title="Papo")
    with db.session() as conn:
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character", entry="Guarda.")
        changes = npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [
                _update(mira["id"], "player", {"trust": 5, "relationship": 3},
                         reason="cumprimento", evidence="oi, tudo bem?"),
                _update(mira["id"], "player", {"trust": 2},
                         reason="está por perto", evidence="Mira fica perto"),
            ],
        }, seq=1, player_text="Oi Mira, tudo bem?")
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
    assert changes == []
    assert "bonds" not in sheet


def test_material_harm_persists_as_a_small_delta(tmp_db):
    adv = make_adventure(title="Dano")
    with db.session() as conn:
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character", entry="Guarda.")
        changes = npc_bonds.apply_adjudication(conn, adv["id"], {
            "reactions": [{
                "card_id": mira["id"],
                "npc": "Mira",
                "reaction": "Ela recua com a mão no rosto.",
                "emotion": "fear",
                "pose": "recoiling, hand on cheek",
            }],
            "relation_updates": [_update(
                mira["id"], "player", {"fear": 6, "trust": -4},
                reason="apanhou", evidence="o soco acertou o rosto",
            )],
        }, seq=4, player_text="Eu soco Mira")
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
    assert changes[0]["delta"] == {"fear": 6, "trust": -4}
    assert sheet["bonds"]["fear"] == npc_bonds.DEFAULTS["fear"] + 6
    assert sheet["bonds"]["trust"] == npc_bonds.DEFAULTS["trust"] - 4
    assert sheet["visual_state"] == {
        "action": "Ela recua com a mão no rosto.",
        "emotion": "fear",
        "pose": "recoiling, hand on cheek",
        "seq": 4,
    }
    assert sheet["expression"] == "afraid"
    assert sheet["bond_log"][-1]["seq"] == 4
    assert sheet["bond_log"][-1]["delta"] == {"fear": 6, "trust": -4}
    assert "soco" in sheet["bond_log"][-1]["evidence"]


def test_npc_to_npc_delta_is_directional(tmp_db):
    adv = make_adventure(title="Entre eles")
    with db.session() as conn:
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character", entry="Guarda.")
        bram = db.insert_card(
            conn, adv["id"], title="Bram", type="character", entry="Mercador.")
        changes = npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [_update(
                mira["id"], bram["id"],
                {"trust": -5, "fear": 4, "affinity": -6, "relationship": 9},
                reason="Bram empurrou Mira",
                evidence="Bram empurrou Mira contra a porta",
            )],
        }, seq=7, player_text="Eu observo")
        mira_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
        bram_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], bram["id"])["sheet"])
    assert changes[0]["target"] == bram["id"]
    assert changes[0]["delta"] == {"trust": -5, "fear": 4, "affinity": -6}
    assert "relationship" not in changes[0]["delta"]
    relation = mira_sheet["relations"][bram["id"]]
    assert relation["trust"] == 35
    assert relation["fear"] == 14
    assert relation["affinity"] == 24
    assert relation["history"][-1].startswith("seq 7 ")
    assert "empurrou" in relation["history"][-1]
    assert "relations" not in bram_sheet
    assert "bonds" not in mira_sheet


def test_player_card_is_not_an_npc_update(tmp_db):
    adv = make_adventure(title="Jogador")
    with db.session() as conn:
        player = db.insert_card(
            conn, adv["id"], title="Caio", type="character",
            player_username="caio", entry="O protagonista.",
            sheet=json.dumps({"expression": "calm"}))
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character", entry="Guarda.")
        changes = npc_bonds.apply_adjudication(conn, adv["id"], {
            "actor_pose": "fist raised",
            "relation_updates": [
                _update(player["id"], "player", {"trust": -10},
                         reason="golpe", evidence="o soco"),
                _update(mira["id"], player["id"], {"trust": -10},
                         reason="golpe", evidence="o soco"),
                _update(player["id"], mira["id"], {"affinity": -5},
                         reason="golpe", evidence="o soco"),
            ],
        }, seq=3, player_text="Eu soco Mira", actor_name="Caio")
        player_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], player["id"])["sheet"])
        mira_sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
    assert changes == []
    assert "bonds" not in player_sheet
    assert "relations" not in player_sheet
    assert "bonds" not in mira_sheet
    assert "relations" not in mira_sheet
    assert player_sheet["visual_state"]["action"] == "Eu soco Mira"
    assert player_sheet["visual_state"]["pose"] == "fist raised"
    assert player_sheet["visual_state"]["emotion"] == ""
    assert player_sheet["visual_state"]["seq"] == 3
    assert player_sheet["expression"] == "calm"


def test_public_payload_omits_secrets(tmp_db):
    adv = make_adventure(title="Segredo")
    secret = "Ela quer o trono em segredo e não pode dizer"
    with db.session() as conn:
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character", entry="Guarda.")
        changes = npc_bonds.apply_adjudication(conn, adv["id"], {
            "cue": secret,
            "relation_updates": [{
                "card_id": mira["id"],
                "target": "player",
                "delta": {"trust": -4},
                "reason": secret,
                "evidence": "o soco no rosto",
                "hidden_motive": "usurpar o trono",
                "goals": "o plano secreto",
            }],
        }, seq=5, player_text="Eu soco Mira")
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
    assert set(changes[0]) == {"card_id", "name", "target", "delta", "reason", "evidence"}
    rendered = json.dumps(changes[0], ensure_ascii=False)
    assert "trono" not in rendered
    assert "usurpar" not in rendered
    assert "secreto" not in rendered
    assert changes[0]["evidence"] == "o soco no rosto"
    assert changes[0]["reason"] == ""
    assert "trono" not in json.dumps(sheet["bond_log"], ensure_ascii=False)


def test_alignment_follows_the_bonds_after_a_delta(tmp_db):
    adv = make_adventure(title="Lado")
    with db.session() as conn:
        mira = db.insert_card(
            conn, adv["id"], title="Mira", type="character", entry="Guarda.",
            sheet=json.dumps({"alignment": "neutro"}))
        npc_bonds.apply_adjudication(conn, adv["id"], {
            "relation_updates": [_update(
                mira["id"], "player", {"trust": 20, "relationship": 20},
                reason="ela lutou ao lado", evidence="Mira protegeu o jogador",
            )],
        }, seq=1, player_text="Eu luto com Mira")
        sheet = npc_assets.parse_sheet(db.get_card(conn, adv["id"], mira["id"])["sheet"])
    assert sheet["alignment"] == "aliado"
    assert sheet["bonds"]["trust"] == npc_bonds.DEFAULTS["trust"] + 20


def test_strip_leaked_moment():
    prose = "Mira recua.\n\n[NPC moment] Private cue: follow it, do not quote it.\nMira: emotion fear\n\nEla fecha a porta."
    assert npc_bonds.strip_leaked(prose) == "Mira recua.\n\nEla fecha a porta."
    assert npc_bonds.strip_leaked("Só prosa.") == "Só prosa."


# --- postura por pontuação (mundo vivo, fase 1, tarefa 6) -------------------

def _f(kind, intensity, toward="player"):
    return nf.normalize({"kind": kind, "intensity": intensity, "toward": toward}, 0, lambda n: n)


def test_neutral_inputs_reproduce_legacy_stance():
    for trust, fear, boldness, rel, distrust, desire in itertools.product((10, 40, 70), repeat=6):
        b = {"trust": trust, "fear": fear, "boldness": boldness, "relationship": rel,
             "distrust": distrust, "desire": desire}
        assert nb.stance_of(b) == nb._legacy_stance(b)


def test_gratitude_turns_resistance_into_help():
    b = dict(nb.DEFAULTS)
    assert nb._legacy_stance(b) == "resist"
    assert nb.stance_of(b, feelings=[_f("gratidao", 90)]) == "help"


def test_strong_fear_prefers_avoid_or_flee():
    b = dict(nb.DEFAULTS, fear=50)
    assert nb.stance_of(b, feelings=[_f("medo", 80)]) in ("avoid", "flee")


def test_guards_and_crowd_hold_back_an_attack():
    b = dict(nb.DEFAULTS, trust=10, boldness=80, relationship=20)
    assert nb._legacy_stance(b) == "attack"
    env = {"public": True, "guards": True, "night": False, "wild": False, "allies_present": False}
    assert nb.stance_of(b, env=env) != "attack"


def test_noise_never_starts_combat():
    b = dict(nb.DEFAULTS, trust=30, boldness=58, relationship=40)
    feelings = [_f("raiva", 50)]
    assert nb.attack_intent(b, feelings=feelings) is False
    for seed in range(50):
        nb.stance_of(b, feelings=feelings, rng=random.Random(seed))  # pode variar; não importa
    assert nb.attack_intent(b, feelings=feelings) is False


def test_real_anger_can_start_combat():
    hostile = dict(nb.DEFAULTS, trust=20, boldness=70, relationship=30)
    assert nb.attack_intent(hostile) is True
    wary = dict(nb.DEFAULTS, trust=30, boldness=60, relationship=40)
    assert nb.attack_intent(wary, feelings=[_f("raiva", 90), _f("ressentimento", 90)]) is True


def test_obedient_never_attacks():
    hostile = dict(nb.DEFAULTS, trust=20, boldness=70, relationship=30)
    assert nb.attack_intent(hostile, obedience="obedient_compelled") is False


def test_new_stances_have_wants_and_order():
    assert nb.STANCES == ("help", "resist", "negotiate", "flirt", "avoid", "flee", "attack")
    assert nb._WANTS["negotiate"] == "bargain with the player for something in return"
    assert nb._WANTS["avoid"] == "keep their distance from the player without fleeing"
    assert set(nb._WANTS) == set(nb.STANCES)


def test_only_feelings_toward_the_player_move_the_stance():
    b = dict(nb.DEFAULTS)
    assert nb.stance_scores(b, feelings=[_f("gratidao", 90, toward="card-nara")]) == nb.stance_scores(b)
    assert nb.stance_of(b, feelings=[_f("gratidao", 90, toward="card-nara")]) == "resist"


def test_obedient_compelled_always_helps():
    hostile = dict(nb.DEFAULTS, trust=20, boldness=70, relationship=30)
    assert nb.stance_of(hostile, obedience="obedient_compelled", feelings=[_f("raiva", 100)]) == "help"


def test_allies_present_reads_affinity_toward_others_in_the_scene():
    friend = {"id": "b", "title": "Bia"}
    stranger = {"id": "c", "title": "Caio"}
    card = {"id": "a", "title": "Ana",
            "sheet": json.dumps({"relations": {"b": {"affinity": 60}, "c": {"affinity": 59}}})}
    assert nb.allies_present(card, [card, friend]) is True
    assert nb.allies_present(card, [card, stranger]) is False
    assert nb.allies_present(card, [card]) is False
    assert nb.allies_present({"id": "x", "sheet": "{}"}, [friend, stranger]) is False


# --- emoção visível e momento do NPC (tarefa 7) ------------------------------

def test_emotion_falls_back_to_strongest_feeling():
    card = {"id": "ada", "title": "Ada", "type": "character", "triggers": [],
            "sheet": json.dumps({"feelings": [_f("medo", 80, toward=None)]})}
    assert npc_bonds.emotions_for_cards([card], "Ada espera no cais.")["ada"] == "fear"
    weak = {"id": "ada", "title": "Ada", "type": "character", "triggers": [],
            "sheet": json.dumps({"feelings": [_f("medo", 20, toward=None)]})}
    assert npc_bonds.emotions_for_cards([weak], "Ada espera no cais.")["ada"] == "neutral"


def test_prose_still_beats_the_feeling():
    card = {"id": "ada", "title": "Ada", "type": "character", "triggers": [],
            "sheet": json.dumps({"feelings": [_f("medo", 80)]})}
    assert npc_bonds.emotions_for_cards([card], "Ada está furiosa.")["ada"] == "anger"


def test_moment_line_mentions_feeling():
    card = {"id": "tomas", "title": "Tomás", "type": "character", "triggers": [], "sheet": "{}"}
    line = npc_bonds._moment_line(card, "anger", feelings=[_f("ressentimento", 75)],
                                  names={"player": "você"})
    assert "feels ressentimento forte por você" in line
    assert "feels" not in npc_bonds._moment_line(card, "anger")


def test_format_moment_reads_feelings_from_the_sheet():
    card = {"id": "tomas", "title": "Tomás", "type": "character", "triggers": [],
            "sheet": json.dumps({"feelings": [_f("gratidao", 90)]})}
    block = npc_bonds.format_moment([card], "Tomás espera no cais.")
    assert "feels gratidão forte por você" in block
    assert "stance help" in block
    assert "emotion joy" in block


def test_moment_cue_guards_the_new_stances_too():
    card = {"type": "character", "title": "Elara", "triggers": ["Elara"], "sheet": ""}
    block = npc_bonds.format_moment([card], "Elara está na pista.")
    assert "stance resist, avoid, negotiate, flee or attack: an attempt to grab" in block
    assert "stance negotiate:" in block and "stance avoid:" in block


# --- postura com personalidade, lugar e ruído (mundo vivo 6.5) -----------------

def test_the_brave_does_not_flee_where_the_coward_flees():
    b = dict(nb.DEFAULTS, fear=55)
    scared = [_f("medo", 60)]
    assert nb.stance_of(b, feelings=scared, traits={"corajoso": 10}) == "flee"
    assert nb.stance_of(b, feelings=scared, traits={"corajoso": 90}) != "flee"
    # Traço no meio (50) ou ausente: a pontuação de antes.
    assert nb.stance_scores(b, feelings=scared, traits={"corajoso": 50}) == nb.stance_scores(b, feelings=scared)
    assert nb.stance_scores(b, traits={}) == nb.stance_scores(b)


def test_ambition_pulls_bargains_and_empathy_pulls_help():
    b = dict(nb.DEFAULTS)
    base = nb.stance_scores(b)
    ambitious = nb.stance_scores(b, traits={"ambicioso": 100})
    assert round(ambitious["negotiate"] - base["negotiate"], 6) == 0.6
    kind = nb.stance_scores(b, traits={"empatico": 100})
    assert round(kind["help"] - base["help"], 6) == 0.6
    cold = nb.stance_scores(b, traits={"empatico": 0})
    assert round(cold["help"] - base["help"], 6) == -0.6


def test_home_and_work_hold_the_ground():
    b = dict(nb.DEFAULTS)
    base = nb.stance_scores(b)
    for flag in ("at_home", "at_work"):
        scores = nb.stance_scores(b, env={flag: True})
        assert round(scores["attack"] - base["attack"], 6) == 0.3
        assert round(scores["resist"] - base["resist"], 6) == 0.3
        assert round(scores["flee"] - base["flee"], 6) == -0.3


def test_noise_grows_with_impulse_and_at_night_or_in_the_wild():
    assert nb.noise_amplitude() == nb.NOISE
    assert nb.noise_amplitude({"impulsivo": 100}) == round(nb.NOISE * 2, 6)
    assert nb.noise_amplitude({"impulsivo": 50}, {"night": True}) == round(nb.NOISE * 1.5 * 1.5, 6)
    assert nb.noise_amplitude({"impulsivo": 0}, {"wild": True}) == round(nb.NOISE * 1.5, 6)


def test_the_same_seed_gives_the_same_stance():
    b = dict(nb.DEFAULTS, fear=50)
    feelings = [_f("medo", 45), _f("gratidao", 40)]
    traits = {"impulsivo": 100, "corajoso": 50}
    env = {"night": True}
    runs = {nb.stance_of(b, feelings=feelings, env=env, traits=traits,
                         rng=random.Random("seed:900:tomas")) for _ in range(5)}
    assert len(runs) == 1
    # Sementes diferentes mexem de verdade (o ruído não é decorativo).
    spread = {nb.stance_of(b, feelings=feelings, env=env, traits=traits,
                           rng=random.Random(f"seed:{minute}:tomas")) for minute in range(200)}
    assert len(spread) > 1
    # Ruído nunca chega ao início de combate.
    assert nb.attack_intent(b, feelings=feelings) is False


def test_stance_extras_read_home_traits_and_seed():
    card = {"id": "tomas", "title": "Tomás", "type": "character",
            "sheet": json.dumps({"life_profile": {"traits": {"corajoso": 80, "impulsivo": 70}}})}
    stranger = {"id": "bia", "title": "Bia", "type": "character", "sheet": "{}"}
    records = {"tomas": {"home": "casa-1", "work": "doca"}}
    env = {"place_id": "casa-1", "flags": {"night": True, "public": False}}
    extras = nb.stance_extras(card, env, 900, records, "s1")
    assert extras["env"] == {"night": True, "public": False, "at_home": True, "at_work": False}
    assert extras["traits"]["corajoso"] == 80 and extras["traits"]["impulsivo"] == 70
    again = nb.stance_extras(card, env, 900, records, "s1")
    assert extras["rng"].random() == again["rng"].random()
    # Sem registro na simulação: sem lugar de casa e sem ruído (a postura de sempre).
    plain = nb.stance_extras(stranger, env, 900, records, "s1")
    assert plain["rng"] is None and "at_home" not in plain["env"]
    assert nb.stance_extras(card, env, None, records, "s1")["rng"] is None


def test_moment_for_uses_the_simulated_home_and_traits(tmp_db, monkeypatch):
    """O momento do narrador passa casa, traços e a semente da simulação para a postura."""
    adv = make_adventure()
    with db.session() as conn:
        home = db.insert_card(conn, adv["id"], type="location", title="Casa de Tomás", triggers=[])
        db.insert_card(conn, adv["id"], type="location", title="Ponte Velha", triggers=[])
        tomas = db.insert_card(conn, adv["id"], type="character", title="Tomás", triggers=["Tomás"],
                               sheet=json.dumps({
                                   "feelings": [_f("medo", 60)],
                                   "life_profile": {"traits": {"corajoso": 30, "impulsivo": 0}}}))
        db.insert_card(conn, adv["id"], type="character", title="Bia", triggers=["Bia"], sheet="{}")
        db.set_sim_state(conn, adv["id"], {"rng": {"seed": 7}, "life": {
            "enabled": False, "world_on": True, "day": 1, "minute": 600,
            "npcs": {tomas["id"]: {"home": home["id"], "work": ""}}}})
    calls = []
    real = nb.stance_of

    def spy(bonds, **kwargs):
        rng = kwargs.get("rng")
        calls.append({**kwargs, "seed_state": rng.getstate() if rng is not None else None})
        return real(bonds, **kwargs)

    monkeypatch.setattr(nb, "stance_of", spy)
    with db.session() as conn:
        npc_bonds.moment_for(conn, adv["id"], "Na Casa de Tomás, Tomás recua e Bia olha.")
        at_home, bia = calls
        calls.clear()
        npc_bonds.moment_for(conn, adv["id"], "Na Ponte Velha, Tomás recua.")
        outside, = calls
    assert at_home["env"]["at_home"] is True and at_home["env"]["at_work"] is False
    assert outside["env"]["at_home"] is False
    assert at_home["traits"]["corajoso"] == 30
    assert at_home["seed_state"] == random.Random(f"7:600:{tomas['id']}").getstate()
    # Bia não está na simulação: sem casa e sem ruído.
    assert "at_home" not in bia["env"] and bia["rng"] is None
