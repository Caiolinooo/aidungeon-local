"""O adjudicador é uma chamada LLM separada e sem pisos/frases prontas."""

from __future__ import annotations

import json

from app import db, npc_assets, npc_gate


def _card(title, sheet, entry=""):
    return {
        "type": "character",
        "title": title,
        "entry": entry,
        "sheet": json.dumps(sheet),
    }


def _capture(monkeypatch, response: str):
    calls = []

    def fake(cfg, messages, **kwargs):
        calls.append((cfg, messages, kwargs))
        return response

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    return calls


def test_explicit_action_emotion_survives_a_neutral_llm_reaction():
    cases = [
        ("Elara", "You smile at Elara. She is furious but smiles to reassure you.", "anger"),
        ("Lexi", "You ask Lexi whether she trusts you. She likes you but pretends indifference.", "tenderness"),
        ("A Donzela da Noite", "Lexi está furiosa.", "anger"),
    ]
    for name, action, expected in cases:
        result = npc_gate._normalize_payload({
            "decision": "allow",
            "reactions": [{
                "npc": name, "card_id": name.lower(), "reaction": "She smiles.",
                "emotion": "neutral", "pose": "still",
            }],
        }, {
            "action": action,
            "people": [{"name": name, "card_id": name.lower(), "aliases": [name, "Lexi"]}],
        })
        assert result["reactions"][0]["emotion"] == expected

    result = npc_gate._normalize_payload({
        "decision": "allow",
        "reactions": [{
            "npc": "Elara", "card_id": "elara", "reaction": "She watches.",
            "emotion": "neutral", "pose": "still",
        }],
    }, {
        "action": "You smile at Elara.",
        "people": [{"name": "Elara", "card_id": "elara"}],
    })
    assert result["reactions"][0]["emotion"] == "neutral"


def test_initiative_recovers_explicit_emotion_but_not_after_it_ends():
    payload = {
        "action": "Elara is furious.",
        "people": [{"name": "Elara", "card_id": "elara", "aliases": ["Elara"]}],
    }
    result = npc_gate._normalize_payload({
        "decision": "allow",
        "reactions": [{"npc": "Elara", "card_id": "elara", "reaction": "She does not move.", "emotion": "neutral"}],
        "initiative": {"npc": "Elara", "card_id": "elara", "line": "I am not leaving.", "emotion": "neutral"},
    }, payload)
    assert result["reactions"][0]["emotion"] == "anger"
    assert result["initiative"]["emotion"] == "anger"
    result = npc_gate._normalize_payload({
        "decision": "allow",
        "reactions": [{"npc": "Elara", "card_id": "elara", "reaction": "She smiles.", "emotion": "neutral"}],
        "initiative": {"npc": "Elara", "card_id": "elara", "line": "She is no longer angry.", "emotion": "neutral"},
    }, payload)
    assert result["reactions"][0]["emotion"] == "anger"
    assert result["initiative"]["emotion"] == "neutral"


def test_ensure_saved_is_idempotent_and_creates_body_state(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Adjudicação")
    with db.session() as conn:
        elara = db.insert_card(
            conn, adv["id"], title="Elara", type="character",
            entry="Uma inimiga antiga, desconfiada de todos.",
        )
        first = npc_gate.ensure_saved(conn, adv["id"])
        again = npc_gate.ensure_saved(conn, adv["id"])
        sheet = npc_assets.parse_sheet(
            db.get_card(conn, adv["id"], elara["id"])["sheet"])
    assert first == 1
    assert again == 0
    assert sheet["alignment"] == "oposto"
    assert sheet["body_state"]["pain"] == 0
    assert sheet["body_state"]["conditions"] == []


def test_decide_sends_every_person_body_and_memories(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Adjudicação")
        elara = db.insert_card(
            conn, adv["id"], title="Elara", type="character",
            entry="Guarda ferida na clareira.",
            sheet=json.dumps({
                "alignment": "desconfiado",
                "body_state": {"v": 1, "pain": 6, "conditions": [{
                    "id": "c1", "kind": "cut", "location": "left cheek",
                    "severity": 3, "description": "corte no rosto",
                    "visual_en": "small cut on the left cheek", "active": True,
                    "portrait_visible": True, "scene_visible": True,
                }]},
                "expression": "guarded",
            }),
        )
        db.insert_card(
            conn, adv["id"], title="Bram", type="character",
            entry="Mercador que observa.",
        )
        db.insert_action(conn, adv["id"], 0, "start", "Elara segura a faca.")
        npc_life = __import__("app.npc_life", fromlist=["add_memory"])
        npc_life.add_memory(conn, adv["id"], elara["id"], "event",
                            "O jogador já tentou passar por ela.")
    calls = _capture(monkeypatch, json.dumps({
        "decision": "partial",
        "outcome": "Elara barra a passagem, mas deixa o jogador falar.",
        "reactions": [{"npc": "Elara", "card_id": elara["id"],
                       "reaction": "Ela ergue a faca.", "line": "Fale rápido."}],
        "initiative": None,
        "cue": "Mostre a guarda ferida e desconfiada.",
    }))
    result = npc_gate.decide(
        adv["id"], "Eu empurro Elara e passo.", {}, None,
        world_check={"possible": False, "blockers": ["parede"]})
    assert result["decision"] == "partial"
    assert result["reactions"][0]["npc"] == "Elara"
    assert result["cue"]
    payload = json.loads(calls[0][1][1]["content"])
    assert payload["action"] == "Eu empurro Elara e passo."
    assert payload["world_check"]["possible"] is False
    people = {item["name"]: item for item in payload["people"]}
    assert set(people) == {"Elara", "Bram"}
    assert people["Elara"]["body"]["pain"] == 6
    assert "small cut" in people["Elara"]["body"]["visual_portrait"]
    assert people["Elara"]["memories"]


def test_no_floor_model_may_allow_a_harm_attempt(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Sem piso")
        db.insert_card(conn, adv["id"], title="Elara", type="character",
                       entry="Uma criança frágil.")
        db.insert_action(conn, adv["id"], 0, "start", "Elara está aqui.")
    _capture(monkeypatch, json.dumps({
        "decision": "allow",
        "outcome": "Elara cambaleia e cai.",
        "reactions": [{"npc": "Elara", "card_id": "", "reaction": "Ela cai."}],
        "cue": "Ela cai, ferida.",
    }))
    result = npc_gate.decide(adv["id"], "Eu bato nela.", {}, None)
    assert result["decision"] == "allow"
    assert result["outcome"] == "Elara cambaleia e cai."
    assert "não deixa" not in result["cue"]


def test_llm_failure_returns_none_without_canned_text(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Falha")
        db.insert_card(conn, adv["id"], title="Elara", type="character",
                       entry="Guarda.")
        db.insert_action(conn, adv["id"], 0, "start", "Elara está aqui.")

    def down(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr("app.llm_client.chat_completion", down)
    assert npc_gate.decide(adv["id"], "Eu passo.", {}, None) is None


def test_own_beat_uses_llm_and_returns_initiative(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Iniciativa")
        elara = db.insert_card(conn, adv["id"], title="Elara", type="character",
                               entry="Guarda inquieta.")
        db.insert_action(conn, adv["id"], 0, "start", "Elara está aqui.")
    calls = _capture(monkeypatch, json.dumps({
        "decision": "own_beat",
        "outcome": "Elara decide falar.",
        "reactions": [],
        "initiative": {"npc": "Elara", "card_id": elara["id"],
                       "line": "Elara bate a lança no chão."},
        "cue": "Deixe Elara agir.",
    }))
    result = npc_gate.own_beat(adv["id"], {}, None)
    assert calls[0][2]["role"] == "turn_gate"
    assert result["decision"] == "own_beat"
    assert result["initiative"]["npc"] == "Elara"


def test_remember_stores_only_ai_reactions(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Memória")
        elara = db.insert_card(conn, adv["id"], title="Elara", type="character",
                               entry="Guarda.")
    result = {
        "decision": "refuse",
        "reactions": [{"npc": "Elara", "card_id": elara["id"],
                       "reaction": "Ela não abaixa a lança.", "line": ""}],
    }
    with db.session() as conn:
        saved = npc_gate.remember(conn, adv["id"], result)
        memories = __import__("app.npc_life", fromlist=["list_memories"]).list_memories(
            conn, adv["id"], elara["id"])
    assert saved == 1
    assert memories[0]["text"] == "Ela não abaixa a lança."


def test_no_living_npc_skips_llm_with_neutral_allow(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Vazio")
        db.insert_card(conn, adv["id"], title="Jogador", type="character",
                       player_username="caio", entry="O protagonista.")
        db.insert_card(
            conn, adv["id"], title="Fantasma", type="character",
            entry="Já se foi.",
            sheet=json.dumps({"status": "dead"}),
        )
        db.insert_card(conn, adv["id"], title="Taverna", type="location",
                       entry="Salão vazio.")
    calls = _capture(monkeypatch, "não deveria ser chamado")
    result = npc_gate.decide(adv["id"], "Eu abro a porta.", {}, None)
    assert calls == []
    assert result["decision"] == "allow"
    assert result["reactions"] == []
    assert result["initiative"] is None
    assert result["outcome"]
    assert result["cue"] == result["outcome"]
    assert npc_gate.own_beat(adv["id"], {}, None) is None
    assert calls == []


def test_dead_only_roster_still_skips_llm(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Cemitério")
        db.insert_card(
            conn, adv["id"], title="Elara", type="character",
            entry="Guarda caída.",
            sheet=json.dumps({"status": "missing"}),
        )
    calls = _capture(monkeypatch, "não deveria ser chamado")
    result = npc_gate.decide(adv["id"], "Eu procuro Elara.", {}, None)
    assert calls == []
    assert result["decision"] == "allow"
    assert result["reactions"] == []


def test_living_npc_still_calls_llm_with_token_cap(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Com gente")
        elara = db.insert_card(conn, adv["id"], title="Elara", type="character",
                               entry="Guarda na porta.")
    calls = _capture(monkeypatch, json.dumps({
        "decision": "refuse",
        "outcome": "Elara barra a porta.",
        "reactions": [{"npc": "Elara", "card_id": elara["id"],
                       "reaction": "Ela cruza a lança.", "line": "Não."}],
        "initiative": None,
        "cue": "Mostre a recusa.",
    }))
    result = npc_gate.decide(adv["id"], "Eu entro.", {}, None)
    assert result["decision"] == "refuse"
    assert result["reactions"][0]["npc"] == "Elara"
    assert len(calls) == 1
    assert calls[0][2]["role"] == "turn_gate"


def test_cue_block_never_invents_player_prose():
    cue = npc_gate.cue_block({
        "decision": "refuse",
        "outcome": "Elara não deixa passar.",
        "reactions": [{"npc": "Elara", "reaction": "Ela ergue a lança.", "line": "Volte."}],
        "initiative": None,
        "cue": "Mostre a recusa.",
    })
    assert "Elara não deixa passar." in cue
    assert "NÃO tem o efeito" in cue or "NÃO" in cue
    assert "Fale" not in cue or "Fala possível" in cue


def test_decide_parses_visuals_and_rejects_bad_relation_targets(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Vínculo")
        elara = db.insert_card(conn, adv["id"], title="Elara", type="character",
                               entry="Guarda.")
        player = db.insert_card(
            conn, adv["id"], title="Caio", type="character",
            player_username="caio", entry="Protagonista.")
    _capture(monkeypatch, json.dumps({
        "decision": "partial",
        "outcome": "Elara apanha e não cai.",
        "reactions": [{
            "npc": "Elara", "card_id": elara["id"],
            "reaction": "Ela segura o rosto.", "line": "",
            "emotion": "fear", "pose": "hand on cheek",
        }],
        "initiative": None,
        "relation_updates": [
            {"card_id": elara["id"], "target": "player",
             "delta": {"fear": 50, "trust": -4, "affinity": 9},
             "reason": "apanhou", "evidence": "o soco no rosto"},
            {"card_id": "ninguem", "target": "player",
             "delta": {"trust": -8}, "reason": "golpe", "evidence": "o soco"},
            {"card_id": elara["id"], "target": player["id"],
             "delta": {"trust": -8}, "reason": "golpe", "evidence": "o soco"},
            {"card_id": player["id"], "target": "player",
             "delta": {"fear": 8}, "reason": "golpe", "evidence": "o soco"},
        ],
        "cue": "Mostre o golpe.",
    }))
    result = npc_gate.decide(adv["id"], "Eu soco Elara.", {}, None, user="caio")
    assert result["reactions"][0]["emotion"] == "fear"
    assert result["reactions"][0]["pose"] == "hand on cheek"
    assert result["initiative"] is None
    assert len(result["relation_updates"]) == 1
    update = result["relation_updates"][0]
    assert update["card_id"] == elara["id"]
    assert update["target"] == "player"
    assert update["delta"] == {"fear": 20, "trust": -4}
    assert "affinity" not in update["delta"]


def test_own_beat_keeps_reactions_without_initiative(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Sem iniciativa")
        elara = db.insert_card(conn, adv["id"], title="Elara", type="character",
                               entry="Guarda inquieta.")
        db.insert_action(conn, adv["id"], 0, "start", "Elara está aqui.")
    _capture(monkeypatch, json.dumps({
        "decision": "allow",
        "outcome": "Elara observa.",
        "reactions": [{
            "npc": "Elara", "card_id": elara["id"],
            "reaction": "Ela aperta a lança.", "line": "",
            "emotion": "anger",
        }],
        "initiative": None,
        "cue": "Deixe Elara presente.",
    }))
    result = npc_gate.own_beat(adv["id"], {}, None)
    assert result is not None
    assert result["decision"] == "allow"
    assert result["initiative"] is None
    assert result["reactions"][0]["npc"] == "Elara"
    assert result["reactions"][0]["emotion"] == "anger"


def test_remember_one_memory_per_npc_without_the_cue(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Memória única")
        elara = db.insert_card(conn, adv["id"], title="Elara", type="character",
                               entry="Guarda.")
        bram = db.insert_card(conn, adv["id"], title="Bram", type="character",
                              entry="Mercador.")
    cue = "Não revele o plano secreto do porto"
    result = {
        "decision": "allow",
        "cue": cue,
        "reactions": [
            {"npc": "Elara", "card_id": elara["id"],
             "reaction": "Ela ergue a lança. " + cue, "line": "Pare."},
            {"npc": "Elara", "card_id": elara["id"],
             "reaction": "Ela ergue a lança. " + cue, "line": "Pare."},
            {"npc": "Bram", "card_id": bram["id"],
             "reaction": "Bram recua.", "line": ""},
        ],
        "initiative": {"npc": "Elara", "card_id": elara["id"],
                       "line": "Ela fecha o portão."},
    }
    with db.session() as conn:
        saved = npc_gate.remember(conn, adv["id"], result)
        elara_mem = __import__("app.npc_life", fromlist=["list_memories"]).list_memories(
            conn, adv["id"], elara["id"])
        bram_mem = __import__("app.npc_life", fromlist=["list_memories"]).list_memories(
            conn, adv["id"], bram["id"])
    assert saved == 2
    assert len(elara_mem) == 1
    assert "lança" in elara_mem[0]["text"]
    assert "portão" in elara_mem[0]["text"]
    assert "secreto" not in elara_mem[0]["text"]
    assert cue not in elara_mem[0]["text"]
    assert bram_mem[0]["text"] == "Bram recua."


def test_gate_retries_once_with_legacy_budget_when_json_is_truncated(monkeypatch):
    responses = iter([
        '{"decision":"allow","reactions":[',
        json.dumps({"decision": "allow", "outcome": "Segue.",
                    "reactions": [], "initiative": None, "cue": "Segue."}),
    ])
    budgets = []

    def fake_chat(*args, **kwargs):
        budgets.append(kwargs["max_tokens"])
        return next(responses)

    monkeypatch.setattr(npc_gate.llm_client, "chat_completion", fake_chat)
    result = npc_gate._call({}, {"action": "seguir"}, None)
    assert result["decision"] == "allow"
    assert budgets == [npc_gate.GATE_MAX_TOKENS, 900]
    assert budgets[1] > budgets[0]


def test_gate_payload_keeps_present_sheet_and_bounds_the_rest(tmp_db, monkeypatch):
    personality = "desconfiada da ponte " * 30
    long_memory = "MEMORIA-LONGA " + ("lembranca " * 40)
    opening = "COMECO-UNICO "
    ending = "Elara permanece FIM-UNICO"
    scene = opening + ("cena " * 800) + ending
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Limite")
        elara = db.insert_card(
            conn, adv["id"], title="Elara", type="character",
            entry="Guarda na clareira.",
            sheet=json.dumps({
                "status": "alive",
                "class": "ranger",
                "personality": personality,
                "body_state": {"v": 1, "pain": 6, "conditions": []},
                "expression": "guarded",
                "bonds": {"trust": 12},
            }),
        )
        conn.execute(
            "UPDATE story_cards SET created_at=? WHERE id=?",
            ("2026-01-01T00:00:00.000Z", elara["id"]),
        )
        for index in range(22):
            card = db.insert_card(
                conn, adv["id"], title=f"Longe {index:02d}", type="character",
                entry="SEGREDO-AUSENTE nao entra no prompt",
                sheet=json.dumps({"status": "alive", "class": "mercador"}),
            )
            conn.execute(
                "UPDATE story_cards SET created_at=? WHERE id=?",
                (f"2026-01-01T00:00:01.{index:03d}Z", card["id"]),
            )
        db.insert_action(conn, adv["id"], 0, "story", scene)
        for index in range(5):
            row = db.insert_npc_memory(
                conn, adventure_id=adv["id"], card_id=elara["id"], kind="event",
                text=f"MEMORIA-{index}-CURTA",
            )
            conn.execute(
                "UPDATE npc_memories SET created_at=? WHERE id=?",
                (f"2026-01-02T00:00:00.{index:03d}Z", row["id"]),
            )
        row = db.insert_npc_memory(
            conn, adventure_id=adv["id"], card_id=elara["id"], kind="event",
            text=long_memory,
        )
        conn.execute(
            "UPDATE npc_memories SET created_at=? WHERE id=?",
            ("2026-01-02T00:00:00.010Z", row["id"]),
        )
    calls = _capture(monkeypatch, json.dumps({
        "decision": "allow",
        "outcome": "Elara deixa a conversa seguir.",
        "reactions": [],
        "initiative": None,
        "relation_updates": [],
        "cue": "A conversa segue.",
    }))
    result = npc_gate.decide(
        adv["id"], "Eu cumprimento Elara.", {}, None,
        world_check={"possible": False, "blockers": ["parede de gelo"]},
    )
    assert result["decision"] == "allow"
    assert calls[0][2]["role"] == "turn_gate"
    payload = json.loads(calls[0][1][1]["content"])
    assert payload["world_check"]["blockers"] == ["parede de gelo"]
    assert len(scene) > 1600
    assert len(payload["scene_tail"]) <= 1600
    assert payload["scene_tail"].endswith(ending)
    assert "COMECO-UNICO" not in payload["scene_tail"]
    people = payload["people"]
    assert [item["name"] for item in people] == ["Elara", *[f"Longe {i:02d}" for i in range(20)]]
    present = people[0]
    assert present["present"] is True
    assert present["card_id"] == elara["id"]
    assert present["profile"]["class"] == "ranger"
    # A ficha entra cortada: 5 mil tokens de entrada não cabiam no prazo do juiz.
    assert len(personality) > 260
    assert len(present["profile"]["personality"]) <= 260
    assert personality.startswith(present["profile"]["personality"])
    assert present["body"]["pain"] == 6
    assert present["bonds"]["trust"] == 12
    assert "progression" in present and "power" in present
    memories = present["memories"]
    assert len(memories) == 4
    assert len(long_memory) > 160
    assert memories[0]["text"] == npc_assets._clip(long_memory, 160)
    assert len(memories[0]["text"]) <= 160
    assert long_memory.startswith(memories[0]["text"])
    blob = json.dumps(payload, ensure_ascii=False)
    assert "MEMORIA-2-CURTA" in blob
    assert "MEMORIA-0-CURTA" not in blob
    assert "MEMORIA-1-CURTA" not in blob
    assert long_memory not in blob
    assert "SEGREDO-AUSENTE" not in blob
    for person in people[1:]:
        assert set(person) == {"name", "status", "present"}
        assert person["status"] == "alive"
        assert person["present"] is False


def test_gate_reply_is_short_enough_to_fit_the_deadline():
    """Com quatro NPCs na cena o juiz levava 28 s contra 15 s de prazo: 5,2 mil
    tokens de entrada e 620 de resposta. Duas reações, duas mudanças de relação
    e fichas cortadas cabem."""
    assert npc_gate.GATE_MAX_TOKENS <= 450
    assert npc_gate._MAX_REACTIONS == 2 and npc_gate._MAX_RELATION_UPDATES == 2
    long = "frase longa sobre a vida dela " * 60
    assert len(npc_gate._profile_text("entry", long)) <= 360
    assert len(npc_gate._profile_text("personality", long)) <= 260
    assert npc_gate.llm_client.role_timeout({}, "turn_gate") == 25.0


def test_gate_accepts_names_in_relation_updates():
    """Sem o id nas reações o modelo escreve o nome em card_id e target."""
    people = [{"name": "Marina Teste", "card_id": "m1", "aliases": ["Marina Teste", "Marina"]},
              {"name": "Bruno Teste", "card_id": "b1", "aliases": ["Bruno Teste", "Bruno"]}]
    player = {"name": "Dick Vigarista", "card_id": "p1"}
    fixed = npc_gate._relation_ids([
        {"card_id": "Marina Teste", "target": "player", "delta": {"trust": 2}},
        {"card_id": "bruno", "target": "Marina", "delta": {"trust": -1}},
        {"card_id": "Bruno Teste", "target": "Dick Vigarista", "delta": {"fear": 3}},
        {"card_id": "b1", "target": "m1", "delta": {"trust": 1}},
        {"card_id": "Ninguém", "target": "player", "delta": {"trust": 1}},
    ], people, player)
    assert [(item["card_id"], item["target"]) for item in fixed] == [
        ("m1", "player"), ("b1", "m1"), ("b1", "player"), ("b1", "m1"), ("Ninguém", "player")]
    assert npc_gate._relation_ids(None, people, player) == []


def test_gate_context_drops_repeated_lines():
    text = "[Persistent consequences]\n- a: one\n- a: one\n- b: two\n" + "\n".join(
        f"- c: fact number {index} " + "x" * 80 for index in range(20))
    kept = npc_gate._recent_lines(text, 400)
    assert kept.startswith("[Persistent consequences]")
    assert len(kept) <= 400
    assert "fact number 19" in kept and "- a: one" not in kept
    assert npc_gate._recent_lines("", 400) == ""


def test_gate_payload_keeps_the_player_action(tmp_db, monkeypatch):
    """A leitura das memórias não pode trocar a ação do jogador pelo texto de uma memória."""
    adv = __import__("tests.conftest", fromlist=["make_adventure"]).make_adventure()
    with db.session() as conn:
        card = db.insert_card(conn, adv["id"], type="character", title="Elara",
                              triggers=["Elara"], entry="Guarda da ponte.")
        from app import npc_life
        npc_life.add_memory(conn, adventure_id=adv["id"], card_id=card["id"],
                            kind="event", text="Elara lembra da ponte.", mood="")
        npc_life.add_memory(conn, adventure_id=adv["id"], card_id=card["id"],
                            kind="event", text="Elara lembra da ponte.", mood="")
    __import__("tests.conftest", fromlist=["add_action"]).add_action(
        adv["id"], 0, "start", "Elara vigia a ponte.")
    with db.session() as conn:
        payload, roster = npc_gate._payload(conn, adv["id"], "Eu cumprimento Elara.", "")
    assert payload["action"] == "Eu cumprimento Elara."
    assert payload["language"].startswith("pt-BR")
    assert [item["text"] for item in roster[0]["memories"]] == ["Elara lembra da ponte."]


def test_exact_name_wins_over_a_shared_alias():
    """Revisão: com "Ana Silva" e "Ana" na cena, o apelido "ana" da primeira
    levava a mudança de relação da segunda."""
    people = [{"name": "Ana Silva", "card_id": "a1", "aliases": ["Ana Silva", "Ana"]},
              {"name": "Ana", "card_id": "a2", "aliases": ["Ana"]},
              {"name": "Bruno Teste", "card_id": "b1", "aliases": ["Bruno Teste", "Bruno"]}]
    fixed = npc_gate._relation_ids([
        {"card_id": "Ana", "target": "player"},
        {"card_id": "Ana Silva", "target": "Bruno"},
    ], people, {"name": "Dick"})
    assert [(item["card_id"], item["target"]) for item in fixed] == [("a2", "player"), ("a1", "b1")]
    # dois cartões com o mesmo nome: não adivinha
    twins = [{"name": "Alex", "card_id": "x1", "aliases": ["Alex"]},
             {"name": "Alex", "card_id": "x2", "aliases": ["Alex"]}]
    assert npc_gate._relation_ids([{"card_id": "Alex", "target": "player"}], twins, {})[0][
        "card_id"] == "Alex"
    payload = {"people": twins, "action": "olho para eles", "player": {}}
    result = npc_gate._normalize_payload({
        "decision": "allow", "outcome": "Eles olham de volta.", "cue": "Segue.",
        "reactions": [{"npc": "Alex", "reaction": "Sorri.", "line": "", "emotion": "joy",
                       "pose": "de pé"}],
        "initiative": None, "relation_updates": []}, payload)
    assert result["reactions"] == []          # sem dono certo, a reação não vai para ninguém


def test_a_truncated_reply_is_used_when_it_already_decides(monkeypatch):
    """Revisão: a segunda chamada de 900 tokens dobrava a espera do turno."""
    calls = []

    def fake_chat(*args, **kwargs):
        calls.append(kwargs["max_tokens"])
        return ('{"decision":"partial","outcome":"Marina hesita.","cue":"Ela não entrega tudo.",'
                '"reactions":[{"npc":"Marina Teste","reaction":"Recua um passo.","line":"Ainda n')

    monkeypatch.setattr(npc_gate.llm_client, "chat_completion", fake_chat)
    result = npc_gate._call({}, {"action": "peço a lanterna"}, None)
    assert calls == [npc_gate.GATE_MAX_TOKENS]
    assert result["decision"] == "partial" and result["cue"] == "Ela não entrega tudo."
    assert npc_gate._salvage('{"decision":"allow","reactions":[') is None      # ainda não decide
    assert npc_gate._salvage("sem json") is None


# ------------------------------------------------------------- ambiente
_REPLY_KEYS = {"decision", "outcome", "cue", "reactions", "initiative", "relation_updates"}
_SURROUNDINGS_RULE = (
    "- `surroundings` gives place, hour, weather, crowd and, for each present person, the "
    "strongest feeling and the main wish. Let them shape reactions (witnesses, guards, darkness, "
    "fear, what they want). Do not quote them."
)


def _feeling(kind, intensity, toward="player"):
    return {"kind": kind, "intensity": intensity, "toward": toward, "cause": "",
            "since": 0, "updated": 0}


def _person(conn, adventure_id, title, feelings=None):
    sheet = {"status": "alive"}
    if feelings:
        sheet["feelings"] = feelings
    return db.insert_card(conn, adventure_id, title=title, type="character",
                          sheet=json.dumps(sheet))


def test_gate_payload_has_at_most_four_surrounding_lines(tmp_db):
    """Linha do lugar e até 3 sentimentos, dos mais fortes. Aventura crua, sem relógio."""
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Cais")
        tomas = _person(conn, adv["id"], "Tomás",
                        [_feeling("ressentimento", 95), _feeling("alegria", 30)])
        _person(conn, adv["id"], "Nina", [_feeling("tedio", 30, toward=None)])
        _person(conn, adv["id"], "Lia", [_feeling("medo", 98, toward=tomas["id"])])
        _person(conn, adv["id"], "Bram", [_feeling("gratidao", 90)])
        _person(conn, adv["id"], "Ausente", [_feeling("raiva", 99)])
        db.insert_action(conn, adv["id"], 0, "story", "Tomás, Lia, Bram e Nina esperam no cais.")
        payload, _roster = npc_gate._payload(conn, adv["id"], "Eu cumprimento Tomás.", "")
        stored = db.get_adventure(conn, adv["id"])
    lines = payload["surroundings"]
    assert len(lines) == 4
    assert "h · " in lines[0]
    assert lines[0].endswith("pouco movimento")  # 4 presentes num lugar sem tipo
    assert lines[1:] == [
        "Tomás: ressentimento forte por Jogador",
        "Lia: medo forte por Tomás",
        "Bram: gratidão forte por Jogador",
    ]
    assert not any("Nina" in line or "Ausente" in line for line in lines)
    # Ler a cena não grava relógio nenhum.
    assert not (stored.get("sim_state") or {}).get("life")


def test_gate_surroundings_use_the_player_name_and_skip_faded_feelings(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Cais")
        db.insert_card(conn, adv["id"], title="Caio", type="character",
                       player_username="caio", sheet=json.dumps({"status": "alive"}))
        _person(conn, adv["id"], "Elara", [_feeling("surpresa", 10)])
        _person(conn, adv["id"], "Bram")
        db.insert_action(conn, adv["id"], 0, "story", "Elara e Bram olham o mar.")
        payload, _roster = npc_gate._payload(conn, adv["id"], "Eu aceno.", "caio")
        sim = {"life": {"enabled": False, "world_on": True, "day": 4, "minute": 600}}
        db.set_sim_state(conn, adv["id"], sim)
        _person(conn, adv["id"], "Rui", [_feeling("raiva", 90)])
        db.insert_action(conn, adv["id"], 1, "story", "Rui chega.")
        later, _roster = npc_gate._payload(conn, adv["id"], "Eu aceno.", "caio")
    # Surpresa 10 decai em menos de um dia: some antes de chegar ao juiz.
    assert len(payload["surroundings"]) == 1
    # Dia 4, 10h: raiva 90 gravada no minuto 0 caiu para 22 (leve). O alvo
    # "player" leva o nome do personagem do jogador.
    assert later["surroundings"][0].startswith("10h · ")
    assert later["surroundings"][0].endswith("pouco movimento")
    assert later["surroundings"][1:] == ["Rui: raiva leve por Caio"]


def test_gate_reply_schema_is_unchanged(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Cais")
        _person(conn, adv["id"], "Tomás", [_feeling("raiva", 95)])
        db.insert_action(conn, adv["id"], 0, "story", "Tomás vigia o cais.")
    calls = _capture(monkeypatch, json.dumps({
        "decision": "allow", "outcome": "Tomás encara.", "reactions": [],
        "initiative": None, "relation_updates": [], "cue": "Tomás segue tenso.",
    }))
    result = npc_gate.decide(adv["id"], "Eu cumprimento Tomás.", {}, None)
    assert set(result) >= _REPLY_KEYS
    _cfg, messages, kwargs = calls[0]
    schema = kwargs["response_format"]["json_schema"]["schema"]
    assert set(schema["required"]) == _REPLY_KEYS
    assert set(schema["properties"]) == _REPLY_KEYS
    assert schema["additionalProperties"] is False
    assert _SURROUNDINGS_RULE in messages[0]["content"]
    assert _SURROUNDINGS_RULE in npc_gate._SYSTEM
    sent = json.loads(messages[1]["content"])
    assert sent["surroundings"][1:] == ["Tomás: raiva forte por Jogador"]


# ------------------------------------------------- revisão: tamanho do payload
def _dense_cast(conn, adventure_id, n=60):
    from app import progression
    cards = [db.insert_card(conn, adventure_id, title=f"Morador{i:02d}", type="character",
                            triggers=[f"Morador{i:02d}"], entry="Mora na vila há anos. " * 20,
                            sheet=json.dumps({"status": "alive"}))
             for i in range(n)]
    for i, card in enumerate(cards):
        sheet = {"status": "alive", "personality": "teimosa e generosa " * 30,
                 "background": "nasceu no porto " * 30, "notes": "fato antigo " * 40}
        for j, other in enumerate(cards):
            if i == j:
                continue
            for k in range(8):
                sheet = progression.update_relation(
                    sheet, other["id"], affinity=((i + j + k) % 7) - 3, trust=1,
                    event=f"Conversaram sobre o tempo na praça número {k} da vila")
        db.update_card(conn, adventure_id, card["id"], {"sheet": json.dumps(sheet, ensure_ascii=False)})
    return cards


def test_gate_payload_stays_small_with_a_dense_cast(tmp_db):
    """Revisão: 60 NPCs com relações densas mandavam 124 mil caracteres ao juiz."""
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Vila")
        cards = _dense_cast(conn, adv["id"])
        db.insert_action(conn, adv["id"], 0, "story",
                         "Morador01, Morador02, Morador03 e Morador04 discutem na praça.")
        payload, roster = npc_gate._payload(conn, adv["id"], "Eu acalmo Morador01.", "")
    size = len(json.dumps(payload, ensure_ascii=False))
    print(f"payload do juiz: {size} caracteres")
    assert size < 15000, size
    lines = payload["relationships_between_npcs"].splitlines()
    assert 0 < len(lines) <= 12 and "(" not in payload["relationships_between_npcs"]
    present_names = {f"Morador{i:02d}" for i in range(1, 5)}
    for line in lines:
        left, right = line.split(":")[0].split(" → ")
        assert left in present_names and right in present_names
    present = [person for person in roster if person["present"]]
    assert len(present) == 4
    for person in present:
        assert len(person["relationships"]) <= 6
        assert set(person["relationships"]) <= present_names
        assert all(set(rel) == {"trust", "fear", "affinity"} for rel in person["relationships"].values())


def test_gate_surroundings_carry_the_main_wish(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Cais")
        tomas = _person(conn, adv["id"], "Tomás", [_feeling("ressentimento", 95)])
        nara = _person(conn, adv["id"], "Nara")
        lia = _person(conn, adv["id"], "Lia", [_feeling("medo", 60, toward=tomas["id"])])
        bram = _person(conn, adv["id"], "Bram", [_feeling("gratidao", 90)])
        db.set_sim_state(conn, adv["id"], {"life": {
            "enabled": False, "world_on": True, "day": 1, "minute": 600, "events": [],
            "npcs": {
                tomas["id"]: {"desires": [
                    {"kind": "riqueza", "intensity": 30, "target": ""},
                    {"kind": "vinganca", "intensity": 80, "target": nara["id"], "target_name": "Nara"}]},
                nara["id"]: {"desires": [{"kind": "amor", "intensity": 99, "target": "player"}]},
            }}})
        db.insert_action(conn, adv["id"], 0, "story", "Tomás, Nara, Lia e Bram esperam no cais.")
        payload, _roster = npc_gate._payload(conn, adv["id"], "Eu cumprimento Tomás.", "")
    lines = payload["surroundings"]
    assert len(lines) <= 4
    assert any("quer" in line for line in lines)
    assert "Tomás: ressentimento forte por Jogador; quer vingança (Nara)" in lines
    assert "Nara: quer amor (Jogador)" in lines
    assert all(len(line) <= 160 for line in lines)
    assert not any(line.startswith("Lia") for line in lines)  # o 4º mais forte fica de fora
    assert "main wish" in npc_gate._SYSTEM
