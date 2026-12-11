"""Assistente do dono na partida: mundo, conteúdo vivo, mapa e inventário.

Cada tipo de mudança é proposto (sem gravar), aplicado pelo log de edições e
desfeito sozinho. Proposta inválida é recusada pelo validador do mundo.
"""

from __future__ import annotations

import json

from app import db, world_map
from app.sim import state as sim_state, world

from conftest import TEST_AUTH_USER, add_action, make_adventure

_WORLD = {
    "narrator": "Sempre chove no porto.",
    "climate": "temperado",
    "items": [
        {"name": "Amuleto da maré", "category": "accessory", "description": "Concha num cordão."},
        {"name": "Carta selada", "category": "readable", "text": "O sino voltou a tocar."},
    ],
    "shops": [{"name": "Armazém do Cais", "gold": 100, "stock": [{"name": "Corda", "qty": 3, "price": 5}]}],
    "death": {"permadeath": False, "instructions": "A maré devolve o corpo à praia."},
    "factions": [{"id": "guarda", "name": "Guarda do Cais"}],
    "events": [{"id": "sino", "title": "O sino toca", "beats": "O sino afogado toca três vezes."}],
    "arcs": [{"id": "mare", "title": "A maré sobe", "secrets": ["O farol está vazio."]}],
    "quests": [{"id": "carta", "title": "Entregar a carta", "status": "accepted"}],
}


def _model(monkeypatch, reply) -> list[list[dict]]:
    calls: list[list[dict]] = []

    def fake(cfg, messages, **kwargs):
        calls.append(messages)
        return json.dumps(reply, ensure_ascii=False)

    monkeypatch.setattr("app.llm_client.chat_completion", fake)
    return calls


def _save() -> dict:
    adv = make_adventure(title="Mesa", owner=TEST_AUTH_USER)
    add_action(adv["id"], 0, "start", "O portão está fechado.")
    with db.session() as conn:
        sim = sim_state.load(db.get_adventure(conn, adv["id"]))
        world.install(sim, json.loads(json.dumps(_WORLD)))
        sim["actors"] = {"marina": {"name": "Marina", "hp": 8, "hp_max": 12, "dead": False, "down": False,
                                    "resources": {"gold": 20}, "inventory": [{"name": "Tocha", "qty": 2}]}}
        db.set_sim_state(conn, adv["id"], sim)
        pier = db.insert_card(conn, adv["id"], title="Cais", type="location", entry="Madeira podre.")
        market = db.insert_card(conn, adv["id"], title="Mercado", type="location", entry="Bancas de peixe.")
        world_map.ensure_link(conn, adv["id"], pier["id"], market["id"])
        world_map.set_current_location(conn, adv["id"], pier["id"])
    return {"id": adv["id"], "pier": pier["id"], "market": market["id"]}


def _sim(adventure_id: str) -> dict:
    with db.session() as conn:
        return sim_state.load(db.get_adventure(conn, adventure_id))


def _propose(client, monkeypatch, save: dict, changes: list[dict]) -> dict:
    _model(monkeypatch, {"reply": "Pronto.", "changes": changes})
    res = client.post(f"/api/adventures/{save['id']}/assistant", json={"request": "mude"})
    assert res.status_code == 200, res.text
    return res.json()


def _apply(client, save: dict, body: dict):
    return client.post(f"/api/adventures/{save['id']}/assistant/apply",
                       json={"changes": [row["change"] for row in body["changes"]]})


def _edits(client, save: dict) -> list[dict]:
    return client.get(f"/api/adventures/{save['id']}/edits").json()["edits"]


def _undo(client, save: dict, edit_id: str):
    return client.post(f"/api/adventures/{save['id']}/edits/{edit_id}/undo")


def _texts(body: dict) -> list[str]:
    return [row.get("text") or row.get("error") for row in body["changes"]]


def test_world_rows_are_added_changed_and_removed_each_undoable_on_its_own(client, monkeypatch):
    save = _save()
    before = _sim(save["id"])["world"]
    body = _propose(client, monkeypatch, save, [
        {"kind": "world", "section": "items", "op": "add", "set": {"name": "Lanterna de sebo", "category": "tool"}},
        {"kind": "world", "section": "items", "op": "set", "name": "amuleto da maré",
         "set": {"description": "Rachado ao meio.", "value": 25}},
        {"kind": "world", "section": "items", "op": "remove", "name": "Carta selada"},
        {"kind": "world", "section": "shops", "op": "add",
         "set": {"name": "Banca da Lia", "gold": 40, "stock": [{"name": "Lanterna de sebo", "qty": 2, "price": 9}]}},
    ])
    assert body["ok"] is True
    assert _texts(body) == [
        "Itens: adiciona “Lanterna de sebo” (categoria tool)",
        "Itens › Amuleto da maré: descrição Concha num cordão. → Rachado ao meio.; valor vazio → 25",
        "Itens: remove “Carta selada”",
        'Lojas: adiciona “Banca da Lia” (ouro 40; estoque [{"name": "Lanterna de sebo", "qty": 2, "price": 9}])',
    ]
    assert _sim(save["id"])["world"] == before and _edits(client, save) == []  # proposta não grava

    applied = _apply(client, save, body)
    assert applied.status_code == 200, applied.text
    assert len(applied.json()["applied"]) == 4 and applied.json()["skipped"] == []
    now = _sim(save["id"])["world"]
    assert [row["name"] for row in now["items"]] == ["Amuleto da maré", "Lanterna de sebo"]
    assert now["items"][0]["description"] == "Rachado ao meio." and now["items"][0]["value"] == 25
    assert [row["name"] for row in now["shops"]] == ["Armazém do Cais", "Banca da Lia"]

    edits = {edit["label"]: edit for edit in _edits(client, save)}
    assert len(edits) == 4 and all(edit["can_undo"] for edit in edits.values())
    # Três mudanças na mesma tabela, em linhas diferentes: a do meio volta sozinha.
    amulet = next(edit for label, edit in edits.items() if "Amuleto" in label)
    assert amulet["target_kind"] == "world" and _undo(client, save, amulet["id"]).status_code == 200
    now = _sim(save["id"])["world"]
    assert now["items"][0] == before["items"][0]
    assert [row["name"] for row in now["items"]] == ["Amuleto da maré", "Lanterna de sebo"]
    removed = next(edit for label, edit in edits.items() if "remove “Carta selada”" in label)
    assert _undo(client, save, removed["id"]).status_code == 200
    assert [row["name"] for row in _sim(save["id"])["world"]["items"]] == [
        "Amuleto da maré", "Carta selada", "Lanterna de sebo"]  # volta para o lugar de antes
    for edit in edits.values():
        if edit["id"] not in (amulet["id"], removed["id"]):
            assert _undo(client, save, edit["id"]).status_code == 200
    assert _sim(save["id"])["world"] == before
    with db.session() as conn:
        assert len(db.list_actions(conn, save["id"])) == 1  # nenhum turno saiu


def test_world_settings_and_texts_change_by_key_and_undo(client, monkeypatch):
    save = _save()
    body = _propose(client, monkeypatch, save, [
        {"kind": "world", "section": "death", "op": "set", "set": {"permadeath": True, "respawn.local": "Praia"}},
        {"kind": "world", "section": "narrator", "op": "set", "value": "  A chuva   parou. "},
        {"kind": "world", "section": "climate", "op": "set", "value": "Frio"},
        {"kind": "world", "section": "survival", "op": "set", "set": {"enabled": True}},
        {"kind": "world", "section": "death", "op": "remove", "name": "instructions"},
    ])
    assert _texts(body) == [
        "Morte: permadeath não → sim; respawn.local vazio → Praia",
        "Instruções ao narrador: Sempre chove no porto. → A chuva parou.",
        "Clima: temperado → frio",
        "Sobrevivência: enabled vazio → sim",
        "Morte: instructions A maré devolve o corpo à praia. → vazio",
    ]
    assert _apply(client, save, body).status_code == 200
    now = _sim(save["id"])["world"]
    assert now["death"] == {"permadeath": True, "respawn": {"local": "Praia"}}
    assert (now["narrator"], now["climate"], now["survival"]) == ("A chuva parou.", "frio", {"enabled": True})

    edits = _edits(client, save)
    assert len(edits) == 5
    # Duas mudanças em `death`, em chaves diferentes: a primeira volta sem levar a segunda.
    first_death = next(edit for edit in edits if "permadeath" in edit["label"])
    assert first_death["can_undo"] is True and _undo(client, save, first_death["id"]).status_code == 200
    assert _sim(save["id"])["world"]["death"] == {"permadeath": False}
    for edit in edits:
        if edit["id"] != first_death["id"]:
            assert _undo(client, save, edit["id"]).status_code == 200, edit["label"]
    now = _sim(save["id"])["world"]
    assert now["death"] == _WORLD["death"] and now["narrator"] == _WORLD["narrator"]
    assert now["climate"] == "temperado" and "survival" not in now


def test_invalid_world_proposals_are_refused_and_never_written(client, monkeypatch):
    save = _save()
    before = _sim(save["id"])
    body = _propose(client, monkeypatch, save, [
        {"kind": "world", "section": "climate", "op": "set", "value": "lunar"},
        {"kind": "world", "section": "death", "op": "set", "set": {"permadeath": "talvez"}},
        {"kind": "world", "section": "shops", "op": "add", "set": {"name": "Loja vazia", "gold": 5, "stock": []}},
        {"kind": "world", "section": "items", "op": "add", "set": {"name": "Amuleto da Maré"}},
        {"kind": "world", "section": "items", "op": "set", "name": "Espada", "set": {"value": 3}},
        {"kind": "world", "section": "mods", "op": "set", "set": {"x": 1}},
        {"kind": "world", "section": "narrator", "op": "set", "value": 7},
        {"kind": "world", "section": "items", "op": "troca", "name": "Carta selada"},
        {"kind": "quest", "op": "set", "name": "Entregar a carta", "set": {"status": "voando"}},
        {"kind": "faction", "op": "add", "set": {"description": "Sem nome."}},
        {"kind": "route", "op": "add", "from": "Cais", "to": "Mercado"},
        {"kind": "place", "op": "remove", "name": "Cais"},
    ])
    assert body["ok"] is False and all("error" in row for row in body["changes"])
    errors = _texts(body)
    assert errors[0] == "O mundo não aceita: climate: use temperado, tropical, arido, frio, nenhum"
    assert errors[1] == "O mundo não aceita: death.permadeath: true ou false"
    assert errors[2].startswith("O mundo não aceita: shops[1]: Confira nome, caixa, estoque")
    assert errors[3] == "Itens: já existe “Amuleto da Maré”."
    assert errors[4] == "Itens: não achei “Espada”."
    assert errors[5] == "Não conheço a seção “mods” do mundo."
    assert errors[6] == "Instruções ao narrador: precisa de um texto."
    assert errors[7] == "Diga o que fazer: op add, set ou remove."
    assert errors[10] == "Já existe uma rota entre Cais e Mercado."
    assert errors[11].startswith("Cais é o local atual da aventura")
    refused = _apply(client, save, body)
    assert refused.status_code == 422 and refused.json()["error"]["code"] == "nothing_to_apply"
    assert _sim(save["id"]) == before and _edits(client, save) == []


def test_quests_factions_events_arcs_flags_and_triggers(client, monkeypatch):
    save = _save()
    before = _sim(save["id"])
    body = _propose(client, monkeypatch, save, [
        {"kind": "quest", "op": "add", "set": {"title": "Achar o sino", "description": "Sob o cais.",
                                               "status": "available"}},
        {"kind": "quest", "op": "set", "name": "entregar a carta", "set": {"status": "completed"}},
        {"kind": "faction", "op": "set", "name": "Guarda", "set": {"description": "Cobra pedágio."},
         "add": {"rep": 25}},
        {"kind": "faction", "op": "add", "set": {"name": "Contrabandistas", "rep": -10}},
        {"kind": "event", "op": "set", "name": "O sino toca", "start": True},
        {"kind": "arc", "op": "set", "name": "A maré sobe", "set": {"status": "concluded"}},
        {"kind": "flag", "op": "set", "name": "porta_aberta", "value": True},
        {"kind": "trigger", "op": "add", "set": {"id": "aviso", "when": [{"fact": "turn", "value": 9}],
                                                 "apply": [{"type": "story", "text": "A maré recua."}]}},
        {"kind": "quest", "op": "remove", "name": "Achar o sino"},
    ])
    assert body["ok"] is True, body
    assert _texts(body) == [
        "Missão nova: Achar o sino (available)",
        "Missão Entregar a carta: estado accepted → completed; progresso 0 → 1",
        "Facção Guarda do Cais: descrição vazio → Cobra pedágio.; reputação 0 → 25",
        "Facção nova: Contrabandistas",
        "Evento O sino toca: estado idle → active",
        "Arco A maré sobe: estado active → concluded",
        "Marca porta_aberta: vazio → sim",
        "Gatilho novo: aviso",
        "Missão apagada: Achar o sino",  # criada duas linhas acima, na mesma proposta
    ]
    assert _sim(save["id"]) == before  # proposta não grava
    applied = _apply(client, save, body)
    assert applied.status_code == 200 and len(applied.json()["applied"]) == 9, applied.text
    sim = _sim(save["id"])
    assert [(q["title"], q["status"]) for q in sim["quests"]] == [("Entregar a carta", "completed")]
    assert sim["factions"]["guarda"]["rep"] == 25 and sim["factions"]["contrabandistas"]["rep"] == -10
    assert sim["events"]["sino"]["status"] == "active" and sim["arcs"]["mare"]["status"] == "concluded"
    assert sim["flags"]["porta_aberta"] is True
    assert [t["id"] for t in sim["triggers"]] == ["aviso"]

    edits = _edits(client, save)
    assert len(edits) == 9 and all(edit["label"].startswith("Assistente: ") for edit in edits)
    by = {edit["label"]: edit for edit in edits}
    # Cada uma volta sozinha: a facção nova sai, a reputação da Guarda fica.
    assert _undo(client, save, by["Assistente: Facção nova: Contrabandistas"]["id"]).status_code == 200
    assert _undo(client, save, by["Assistente: Marca porta_aberta: vazio → sim"]["id"]).status_code == 200
    assert _undo(client, save, by["Assistente: Gatilho novo: aviso"]["id"]).status_code == 200
    sim = _sim(save["id"])
    assert list(sim["factions"]) == ["guarda"] and sim["factions"]["guarda"]["rep"] == 25
    assert "porta_aberta" not in sim["flags"] and sim["triggers"] == []
    assert _undo(client, save, by["Assistente: Evento O sino toca: estado idle → active"]["id"]).status_code == 200
    assert _sim(save["id"])["events"]["sino"]["status"] == "idle"


def test_places_and_routes_enter_and_leave_the_map_through_the_edit_log(client, monkeypatch):
    save = _save()
    body = _propose(client, monkeypatch, save, [
        {"kind": "place", "op": "add", "name": "Farol", "set": {"entry": "Torre de pedra sem luz."}},
        {"kind": "route", "op": "add", "from": "Farol", "to": "Mercado", "set": {"travel_text": "Pela praia."}},
        {"kind": "route", "op": "remove", "from": "Mercado", "to": "Cais"},
        {"kind": "place", "op": "set", "name": "Mercado", "set": {"entry": "Bancas vazias."}},
    ])
    assert _texts(body) == [
        "Local novo: Farol (rota a partir de Cais)",
        "Rota nova: Farol ↔ Mercado",
        "Rota apagada: Mercado ↔ Cais",
        "Mercado: texto Bancas de peixe. → Bancas vazias.",
    ]
    with db.session() as conn:
        assert len(db.list_cards(conn, save["id"])) == 2  # proposta não grava
    applied = _apply(client, save, body)
    assert applied.status_code == 200 and len(applied.json()["applied"]) == 4, applied.text

    def places() -> dict:
        with db.session() as conn:
            cards = {c["id"]: c["title"] for c in db.list_cards(conn, save["id"]) if c["type"] == "location"}
            routes = sorted(tuple(sorted((cards[r["from_card_id"]], cards[r["to_card_id"]])))
                            for r in world_map._link_rows(conn, save["id"]))
        return {"cards": sorted(cards.values()), "routes": routes}

    assert places() == {"cards": ["Cais", "Farol", "Mercado"],
                        "routes": [("Cais", "Farol"), ("Farol", "Mercado")]}
    by = {edit["label"]: edit for edit in _edits(client, save)}
    assert by["Assistente: Local novo: Farol (rota a partir de Cais)"]["target_kind"] == "card_created"
    # A rota apagada volta; o local novo sai (com as rotas dele) e volta inteiro.
    assert _undo(client, save, by["Assistente: Rota apagada: Mercado ↔ Cais"]["id"]).status_code == 200
    assert ("Cais", "Mercado") in places()["routes"]
    assert _undo(client, save, by["Assistente: Local novo: Farol (rota a partir de Cais)"]["id"]).status_code == 200
    assert places() == {"cards": ["Cais", "Mercado"], "routes": [("Cais", "Mercado")]}
    edits = _edits(client, save)
    assert edits[0]["label"] == "Card apagado: Farol" and edits[0]["can_undo"] is True
    assert next(e for e in edits if e["label"] == "Assistente: Rota nova: Farol ↔ Mercado")["blocked"] \
        == "A rota não existe mais."
    assert _undo(client, save, edits[0]["id"]).status_code == 200
    assert places() == {"cards": ["Cais", "Farol", "Mercado"],
                        "routes": [("Cais", "Farol"), ("Cais", "Mercado"), ("Farol", "Mercado")]}

    # Apagar um local guarda as rotas e a posição no mapa junto.
    body = _propose(client, monkeypatch, save, [{"kind": "place", "op": "remove", "name": "Mercado"}])
    assert _texts(body) == ["Local apagado: Mercado (e 2 rota(s) do mapa)"]
    assert _apply(client, save, body).status_code == 200
    assert places() == {"cards": ["Cais", "Farol"], "routes": [("Cais", "Farol")]}
    gone = _edits(client, save)[0]
    assert gone["target_kind"] == "card_deleted" and _undo(client, save, gone["id"]).status_code == 200
    assert len(places()["routes"]) == 3
    with db.session() as conn:
        assert db.get_card(conn, save["id"], save["market"])["entry"] == "Bancas vazias."


def test_inventory_is_given_and_taken_and_the_brief_lists_the_world(client, monkeypatch):
    save = _save()
    calls = _model(monkeypatch, {"reply": "", "changes": [
        {"kind": "actor", "actor": "Marina", "give": [{"name": "Corda", "qty": 2}], "take": [{"name": "tocha"}]},
        {"kind": "actor", "actor": "Marina", "take": [{"name": "Espada"}]},
    ]})
    body = client.post(f"/api/adventures/{save['id']}/assistant", json={"request": "dê corda"}).json()
    assert _texts(body) == ["Marina: inventário › Corda 0 → 2; inventário › Tocha 2 → 1", "Marina não tem “Espada”."]
    brief = calls[0][1]["content"]
    assert "- items (lista): Amuleto da maré; Carta selada" in brief and "- climate (texto): temperado" in brief
    assert "Missões: Entregar a carta (accepted)" in brief and "Facções: Guarda do Cais (reputação 0)" in brief
    assert "Locais do mapa: Cais; Mercado" in brief and "Local atual: Cais" in brief and "Rotas: Cais ↔ Mercado" in brief
    assert "inventário: Tocha x2" in brief
    assert _apply(client, save, body).status_code == 200
    assert _sim(save["id"])["actors"]["marina"]["inventory"] == [{"name": "Tocha", "qty": 1}, {"name": "Corda", "qty": 2}]
    edit = _edits(client, save)[0]
    assert _undo(client, save, edit["id"]).status_code == 200
    assert _sim(save["id"])["actors"]["marina"]["inventory"] == [{"name": "Tocha", "qty": 2}]
