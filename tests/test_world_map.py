"""Mapa vivo, viagem, journal e geração de locais por IA."""

from __future__ import annotations

import json

from app import db, world_map


def _location(conn, adv_id, title):
    return db.insert_card(conn, adv_id, type="location", title=title, entry=title)


def test_map_links_travel_and_journal(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Costazul")
        beach = _location(conn, adv["id"], "Praia")
        square = _location(conn, adv["id"], "Praça")
        world_map.ensure_link(conn, adv["id"], beach["id"], square["id"])
        world_map.set_current_location(conn, adv["id"], beach["id"])
        result = world_map.travel(conn, adv["id"], square["id"])
        assert result["travelled"] is True
        assert result["location"]["title"] == "Praça"
        assert result["from"]["title"] == "Praia"
        assert world_map.current_location(conn, adv["id"])["id"] == square["id"]
        entries = world_map.journal_for(conn, adv["id"])
        assert any(entry["kind"] == "travel" for entry in entries)
        payload = world_map.map_payload(conn, adv["id"])
        assert payload["current"]["id"] == square["id"]
        assert len(payload["locations"]) == 2


def test_travel_rejects_unconnected_location(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Costazul")
        beach = _location(conn, adv["id"], "Praia")
        mountain = _location(conn, adv["id"], "Montanha")
        world_map.set_current_location(conn, adv["id"], beach["id"])
        try:
            world_map.travel(conn, adv["id"], mountain["id"])
        except ValueError as exc:
            assert str(exc) == "location_not_connected"
        else:
            raise AssertionError("viagem sem conexão deveria falhar")


def test_location_image_is_linked_to_card(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Costazul")
        card = _location(conn, adv["id"], "Praça")
        image = db.insert_image(
            conn, adventure_id=adv["id"], action_seq=-1,
            file_path="data/images/test.png", prompt="square",
            kind="location", ref_id=card["id"],
        )
        world_map.attach_location_image(conn, adv["id"], card["id"], image["id"], state_key="abc")
        latest = world_map.latest_location_image(conn, adv["id"], card["id"])
        assert latest["id"] == image["id"]
        assert latest["state_key"] == "abc"
        assert latest["url"].endswith(image["id"])


def test_generate_location_uses_reference_and_web_sources(tmp_db, monkeypatch):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Costazul")
        current = _location(conn, adv["id"], "Praia")
        world_map.set_current_location(conn, adv["id"], current["id"])

    monkeypatch.setattr(
        "app.assistant.generate_single_card",
        lambda *args, **kwargs: {
            "card": {
                "title": "Rio das Ostras",
                "type": "location",
                "triggers": ["Rio das Ostras"],
                "entry": "Cidade litorânea com praias e praças.",
            },
            "web_sources": [{"title": "Wikipedia", "url": "https://example.com"}],
        },
    )
    monkeypatch.setattr(
        "app.web_search.research_context",
        lambda *args, **kwargs: {
            "context_block": "[Web Research] Rio das Ostras facts",
            "sources": [{"title": "Wikipedia", "url": "https://example.com"}],
        },
    )
    with db.session() as conn:
        result = world_map.generate_location(
            conn, adv["id"], name="Rio das Ostras",
            reference="cidade real no Rio de Janeiro",
            llm_cfg={}, web_search=True,
        )
        card = result["card"]
        assert card["title"] == "Rio das Ostras"
        assert result["web_sources"]
        links = world_map.links_for(conn, adv["id"], current["id"])
        assert any(link["to_card_id"] == card["id"] for link in links)
        assert all(int(link["discovered"]) == 1 for link in links)
        entries = world_map.journal_for(conn, adv["id"])
        assert any(entry["kind"] == "discovery" for entry in entries)
        payload = world_map.map_payload(conn, adv["id"])
        assert any(loc["id"] == card["id"] for loc in payload["locations"])


SECRET_TITLE = "Lugar Oculto Zyx"
SECRET_ENTRY = "SEGREDO-ENTRADA-NAO-VAZAR"
SECRET_JOURNAL = "SEGREDO-JOURNAL-NAO-VAZAR"
SECRET_IMAGE = "SEGREDO-IMAGEM-NAO-VAZAR"
SECRET_TRAVEL = "SEGREDO-TRAVEL-NAO-VAZAR"
SECRET_COORD = "SEGREDO-COORD-99"
PEAK_TITLE = "Pico Sem Nome Xy"
PEAK_ENTRY = "SEGREDO-PICO-NAO-VAZAR"
PEAK_TRAVEL = "trilha-interna-nao-vazar"
CONCEALED = (
    SECRET_TITLE, SECRET_ENTRY, SECRET_JOURNAL, SECRET_IMAGE, SECRET_TRAVEL,
    SECRET_COORD, PEAK_TITLE, PEAK_ENTRY, PEAK_TRAVEL,
)


def _blob(payload) -> str:
    return json.dumps(payload, ensure_ascii=False)


def _loc_ids(payload) -> set[str]:
    return {loc["id"] for loc in payload["locations"]}


def _assert_absent(payload, *needles: str) -> None:
    blob = _blob(payload)
    for needle in needles:
        assert needle not in blob, needle


def _assert_fog_link(link: dict) -> None:
    assert link.get("hidden") is True
    assert link.get("discovered") == 0
    assert "to_card_id" not in link
    for banned in (
        "to_title", "to_entry", "title", "entry", "travel_text",
        "coordinates", "image", "hierarchy",
    ):
        assert banned not in link


def _seed_fog(conn) -> dict:
    adv = db.insert_adventure(conn, title="Neblina")
    beach = db.insert_card(conn, adv["id"], type="location", title="Praia", entry="Areia quente.")
    cave = db.insert_card(
        conn, adv["id"], type="location", title=SECRET_TITLE, entry=SECRET_ENTRY,
        sheet=json.dumps({"coordinates": {"lat": 418273, "note": SECRET_COORD}}),
    )
    peak = db.insert_card(
        conn, adv["id"], type="location", title=PEAK_TITLE, entry=PEAK_ENTRY,
    )
    world_map.set_current_location(conn, adv["id"], beach["id"])
    world_map.ensure_link(
        conn, adv["id"], beach["id"], cave["id"],
        travel_text=SECRET_TRAVEL, discovered=False,
    )
    world_map.ensure_link(
        conn, adv["id"], cave["id"], peak["id"],
        travel_text=PEAK_TRAVEL, discovered=False,
    )
    world_map.add_journal(
        conn, adv["id"], kind="discovery", title=SECRET_TITLE, text=SECRET_JOURNAL,
        entity_type="location", entity_id=cave["id"],
    )
    world_map.add_journal(
        conn, adv["id"], kind="note", title="Nota da praia", text="mar calmo",
        entity_type="location", entity_id=beach["id"],
        related=[{"type": "location", "id": cave["id"], "title": SECRET_TITLE}],
    )
    image = db.insert_image(
        conn, adventure_id=adv["id"], action_seq=-1,
        file_path="data/images/cave.png", prompt=SECRET_IMAGE,
        kind="location", ref_id=cave["id"],
    )
    world_map.attach_location_image(
        conn, adv["id"], cave["id"], image["id"], state_key="fog",
    )
    return {
        "adv": adv["id"],
        "beach": beach["id"],
        "cave": cave["id"],
        "peak": peak["id"],
        "image": image["id"],
    }


def test_map_payload_omits_undiscovered_location_journal_and_image(tmp_db):
    with db.session() as conn:
        ids = _seed_fog(conn)
        link = conn.execute(
            "SELECT discovered FROM location_links WHERE from_card_id=? AND to_card_id=?",
            (ids["beach"], ids["cave"]),
        ).fetchone()
        assert int(link["discovered"]) == 0
        payload = world_map.map_payload(conn, ids["adv"])
        _assert_absent(payload, *CONCEALED, ids["image"])
        assert _loc_ids(payload) == {ids["beach"]}
        assert payload["current"]["id"] == ids["beach"]
        assert "Areia quente." in _blob(payload)
        assert "mar calmo" in _blob(payload)
        fog = [link for loc in payload["locations"] for link in loc["links"] if link.get("hidden")]
        assert len(fog) == 1
        assert ids["cave"] not in json.dumps(fog)
        _assert_fog_link(fog[0])
        assert world_map.location_visible(conn, ids["adv"], ids["beach"])
        assert not world_map.location_visible(conn, ids["adv"], ids["cave"])
        assert not world_map.location_visible(conn, ids["adv"], ids["peak"])
    with db.session() as conn:
        payload = world_map.map_payload(conn, ids["adv"])
        _assert_absent(payload, *CONCEALED, ids["image"])
        assert _loc_ids(payload) == {ids["beach"]}


def test_reveal_location_updates_payload_and_persists(tmp_db):
    with db.session() as conn:
        ids = _seed_fog(conn)
        try:
            world_map.reveal_location(conn, ids["adv"], ids["peak"])
        except ValueError as exc:
            assert str(exc) == "location_not_connected"
        else:
            raise AssertionError("revelar o local além da névoa deveria falhar")
        _assert_absent(world_map.map_payload(conn, ids["adv"]), *CONCEALED)
        revealed = world_map.reveal_location(conn, ids["adv"], ids["cave"])
        assert revealed["id"] == ids["cave"]
        payload = world_map.map_payload(conn, ids["adv"])
        assert payload["current"]["id"] == ids["beach"]
        assert ids["cave"] in _loc_ids(payload)
        assert ids["peak"] not in _loc_ids(payload)
        cave = next(loc for loc in payload["locations"] if loc["id"] == ids["cave"])
        assert cave["entry"] == SECRET_ENTRY
        assert cave["image"]["id"] == ids["image"]
        assert cave["image"]["prompt"] == SECRET_IMAGE
        assert cave["hierarchy"]["coordinates"]["lat"] == 418273
        assert any(entry["text"] == SECRET_JOURNAL for entry in payload["journal"])
        _assert_absent(payload, PEAK_TITLE, PEAK_ENTRY, PEAK_TRAVEL)
        fog = [link for link in cave["links"] if link.get("hidden")]
        assert len(fog) == 1
        assert ids["peak"] not in json.dumps(fog)
        _assert_fog_link(fog[0])
        again = world_map.reveal_location(conn, ids["adv"], ids["cave"])
        assert again["id"] == ids["cave"]
    with db.session() as conn:
        payload = world_map.map_payload(conn, ids["adv"])
        assert ids["cave"] in _loc_ids(payload)
        assert ids["peak"] not in _loc_ids(payload)
        assert payload["current"]["id"] == ids["beach"]
        row = conn.execute(
            "SELECT discovered FROM location_links WHERE from_card_id=? AND to_card_id=?",
            (ids["beach"], ids["cave"]),
        ).fetchone()
        assert int(row["discovered"]) == 1
        far = conn.execute(
            "SELECT discovered FROM location_links WHERE from_card_id=? AND to_card_id=?",
            (ids["cave"], ids["peak"]),
        ).fetchone()
        assert int(far["discovered"]) == 0


def test_travel_reveals_undiscovered_exit_and_keeps_far_fog(tmp_db):
    with db.session() as conn:
        ids = _seed_fog(conn)
        try:
            world_map.travel(conn, ids["adv"], ids["peak"])
        except ValueError as exc:
            assert str(exc) == "location_not_connected"
        else:
            raise AssertionError("viajar duas saídas adiante deveria falhar")
        _assert_absent(world_map.map_payload(conn, ids["adv"]), *CONCEALED)
        result = world_map.travel(conn, ids["adv"], ids["cave"])
        assert result["travelled"] is True
        assert result["location"]["id"] == ids["cave"]
        assert result["from"]["id"] == ids["beach"]
        _assert_absent(result, PEAK_TITLE, PEAK_ENTRY, PEAK_TRAVEL)
        fog = [link for link in result["links"] if link.get("hidden")]
        assert len(fog) == 1
        assert ids["peak"] not in json.dumps(fog)
        _assert_fog_link(fog[0])
        payload = world_map.map_payload(conn, ids["adv"])
        assert payload["current"]["id"] == ids["cave"]
        assert {ids["beach"], ids["cave"]} <= _loc_ids(payload)
        assert ids["peak"] not in _loc_ids(payload)
        assert SECRET_ENTRY in _blob(payload)
        _assert_absent(payload, PEAK_TITLE, PEAK_ENTRY, PEAK_TRAVEL)
        back = world_map.travel(conn, ids["adv"], ids["beach"])
        assert back["travelled"] is True
        payload = world_map.map_payload(conn, ids["adv"])
        assert payload["current"]["id"] == ids["beach"]
        assert ids["cave"] in _loc_ids(payload)
        assert ids["peak"] not in _loc_ids(payload)
    with db.session() as conn:
        payload = world_map.map_payload(conn, ids["adv"])
        assert payload["current"]["id"] == ids["beach"]
        assert ids["cave"] in _loc_ids(payload)
        assert ids["peak"] not in _loc_ids(payload)
        _assert_absent(payload, PEAK_TITLE, PEAK_ENTRY, PEAK_TRAVEL)


def test_existing_world_stays_visible_when_fog_link_is_added(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Costazul")
        beach = _location(conn, adv["id"], "Praia")
        square = _location(conn, adv["id"], "Praça")
        port = db.insert_card(
            conn, adv["id"], type="location", title="Porto", entry="Cais antigo.",
            sheet=json.dumps({"coordinates": {"lat": 22001, "lng": 43}}),
        )
        world_map.ensure_link(conn, adv["id"], beach["id"], square["id"])
        world_map.set_current_location(conn, adv["id"], beach["id"])
        image = db.insert_image(
            conn, adventure_id=adv["id"], action_seq=-1,
            file_path="data/images/square.png", prompt="praca-visivel",
            kind="location", ref_id=square["id"],
        )
        world_map.attach_location_image(
            conn, adv["id"], square["id"], image["id"], state_key="known",
        )
        world_map.add_journal(
            conn, adv["id"], kind="travel", title="Na praça", text="chegou na praça",
            entity_type="location", entity_id=square["id"],
        )
        payload = world_map.map_payload(conn, adv["id"])
        assert {loc["title"] for loc in payload["locations"]} == {"Praia", "Praça", "Porto"}
        square_node = next(loc for loc in payload["locations"] if loc["id"] == square["id"])
        assert square_node["image"]["id"] == image["id"]
        assert square_node["entry"] == "Praça"
        port_node = next(loc for loc in payload["locations"] if loc["id"] == port["id"])
        assert port_node["hierarchy"]["coordinates"]["lat"] == 22001
        assert any(entry["text"] == "chegou na praça" for entry in payload["journal"])
        world_map.ensure_link(
            conn, adv["id"], beach["id"], square["id"], discovered=False,
        )
        kept = conn.execute(
            "SELECT discovered FROM location_links WHERE from_card_id=? AND to_card_id=?",
            (beach["id"], square["id"]),
        ).fetchone()
        assert int(kept["discovered"]) == 1
        secret = db.insert_card(
            conn, adv["id"], type="location", title=SECRET_TITLE, entry=SECRET_ENTRY,
            sheet=json.dumps({"coordinates": {"lat": 418273, "note": SECRET_COORD}}),
        )
        world_map.ensure_link(
            conn, adv["id"], port["id"], secret["id"],
            travel_text=SECRET_TRAVEL, discovered=False,
        )
        payload = world_map.map_payload(conn, adv["id"])
        assert {loc["title"] for loc in payload["locations"]} == {"Praia", "Praça", "Porto"}
        _assert_absent(payload, SECRET_TITLE, SECRET_ENTRY, SECRET_TRAVEL, SECRET_COORD)
        assert "praca-visivel" in _blob(payload)
        assert "chegou na praça" in _blob(payload)
        port_node = next(loc for loc in payload["locations"] if loc["id"] == port["id"])
        assert port_node["hierarchy"]["coordinates"]["lat"] == 22001
        fog = [link for link in port_node["links"] if link.get("hidden")]
        assert len(fog) == 1
        assert secret["id"] not in json.dumps(fog)
        _assert_fog_link(fog[0])


def test_map_routes_omit_fog_until_reveal_and_travel(client):
    with db.session() as conn:
        ids = _seed_fog(conn)
    hidden = client.get(f"/api/adventures/{ids['adv']}/map")
    assert hidden.status_code == 200
    for needle in (*CONCEALED, ids["image"], ids["cave"], ids["peak"]):
        assert needle not in hidden.text
    assert _loc_ids(hidden.json()) == {ids["beach"]}
    journal = client.get(f"/api/adventures/{ids['adv']}/journal")
    assert journal.status_code == 200
    assert SECRET_JOURNAL not in journal.text
    assert SECRET_TITLE not in journal.text
    assert "mar calmo" in journal.text
    denied = client.post(
        f"/api/adventures/{ids['adv']}/map/locations/{ids['cave']}/image",
        json={"reference": SECRET_ENTRY},
    )
    assert denied.status_code == 404
    assert SECRET_ENTRY not in denied.text
    assert SECRET_IMAGE not in denied.text
    revealed = client.post(f"/api/adventures/{ids['adv']}/map/reveal/{ids['cave']}")
    assert revealed.status_code == 200
    assert ids["cave"] in _loc_ids(revealed.json())
    assert ids["peak"] not in _loc_ids(revealed.json())
    assert SECRET_ENTRY in revealed.text
    assert PEAK_TITLE not in revealed.text
    reloaded = client.get(f"/api/adventures/{ids['adv']}/map")
    assert ids["cave"] in _loc_ids(reloaded.json())
    assert PEAK_ENTRY not in reloaded.text
    travelled = client.post(f"/api/adventures/{ids['adv']}/map/travel/{ids['cave']}")
    assert travelled.status_code == 200
    assert travelled.json()["travelled"] is True
    assert PEAK_TITLE not in travelled.text
    onward = client.post(f"/api/adventures/{ids['adv']}/map/travel/{ids['peak']}")
    assert onward.status_code == 200
    final = client.get(f"/api/adventures/{ids['adv']}/map")
    final_ids = _loc_ids(final.json())
    assert {ids["beach"], ids["cave"], ids["peak"]} <= final_ids
    assert final.json()["current"]["id"] == ids["peak"]
    assert PEAK_ENTRY in final.text


# ------------------------------------------------------- viagem como turno

def _login(client, username, password):
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def _character(client, adventure_id, title):
    res = client.put(
        f"/api/adventures/{adventure_id}/character",
        json={"title": title, "sheet": {"appearance": title, "status": "alive"}},
    )
    assert res.status_code == 200, res.text


def _two_places(client, title="Costazul", **sheet_b) -> dict:
    adv = client.post("/api/adventures", json={"title": title}).json()
    with db.session() as conn:
        beach = _location(conn, adv["id"], "Praia")
        square = db.insert_card(conn, adv["id"], type="location", title="Praça",
                                entry="Uma praça de pedra com um chafariz.",
                                sheet=json.dumps(sheet_b) if sheet_b else "")
        world_map.ensure_link(conn, adv["id"], beach["id"], square["id"])
        world_map.set_current_location(conn, adv["id"], beach["id"])
    return {"adv": adv["id"], "beach": beach["id"], "square": square["id"]}


def _current(adventure_id) -> str:
    with db.session() as conn:
        return world_map.current_location(conn, adventure_id)["id"]


def _action_rows(adventure_id) -> list[dict]:
    with db.session() as conn:
        return db.list_actions(conn, adventure_id)


def _travel_turn(client, adventure_id, **body):
    return client.post(f"/api/adventures/{adventure_id}/map/travel-turn", json=body)


def test_travel_turn_adds_the_action_and_streams_the_arrival(client):
    from test_v2 import make_v2_transport, override_transport
    calls: list = []
    override_transport(client, make_v2_transport(capture=calls))
    ids = _two_places(client)
    before = len(_action_rows(ids["adv"]))

    res = _travel_turn(client, ids["adv"], card_id=ids["square"])

    assert res.status_code == 200, res.text
    assert res.headers["content-type"].startswith("text/event-stream")
    # O `travel` vem antes da narração; o turno fecha em `done`, como em /action.
    assert res.text.index("event: travel") < res.text.index("event: token") < res.text.index("event: done")
    rows = _action_rows(ids["adv"])[before:]
    assert [row["type"] for row in rows] == ["do", "continue"]
    assert "Viajo para Praça" in rows[0]["text"]
    assert rows[0]["actor"] == "tester"
    assert rows[1]["text"] == "You open"
    assert _current(ids["adv"]) == ids["square"]
    with db.session() as conn:
        assert any(e["kind"] == "travel" for e in world_map.journal_for(conn, ids["adv"]))
    # O narrador recebeu a ação de viagem no prompt do turno.
    narrator = [c for c in calls if c.get("stream")]
    assert narrator and "Viajo para Praça" in json.dumps(narrator[-1], ensure_ascii=False)


def test_undoing_a_travel_turn_returns_the_party_and_redo_takes_it_back(client):
    from test_v2 import make_v2_transport, override_transport
    override_transport(client, make_v2_transport())
    ids = _two_places(client)
    before = len(_action_rows(ids["adv"]))
    with db.session() as conn:
        sim_before = db.get_adventure(conn, ids["adv"])["sim_state"]
    assert _travel_turn(client, ids["adv"], card_id=ids["square"]).status_code == 200
    assert _current(ids["adv"]) == ids["square"]

    undone = client.post(f"/api/adventures/{ids['adv']}/undo")
    assert undone.status_code == 200, undone.text
    assert len(_action_rows(ids["adv"])) == before
    assert _current(ids["adv"]) == ids["beach"]            # de volta ao lugar de origem
    with db.session() as conn:
        assert db.get_adventure(conn, ids["adv"])["sim_state"] == sim_before   # tempo e XP da viagem voltam
    # Dá para viajar de novo a partir da origem.
    redone = client.post(f"/api/adventures/{ids['adv']}/redo")
    assert redone.status_code == 200, redone.text
    assert _current(ids["adv"]) == ids["square"]
    assert [row["type"] for row in _action_rows(ids["adv"])[before:]] == ["do", "continue"]


def test_travel_turn_refuses_without_moving_or_writing(client):
    from test_v2 import make_v2_transport, override_transport
    calls: list = []
    override_transport(client, make_v2_transport(capture=calls))
    ids = _two_places(client)
    with db.session() as conn:
        far = _location(conn, ids["adv"], "Ilha")
    before = _action_rows(ids["adv"])

    res = _travel_turn(client, ids["adv"], card_id=far["id"])
    assert res.status_code == 409
    assert res.json()["error"]["code"] == "travel_not_allowed"
    here = _travel_turn(client, ids["adv"], card_id=ids["beach"])
    assert here.status_code == 409
    both = _travel_turn(client, ids["adv"], card_id=ids["square"], link_id="x")
    assert both.status_code == 400
    assert _action_rows(ids["adv"]) == before
    assert _current(ids["adv"]) == ids["beach"]
    assert calls == []
    # A aventura não ficou presa em "geração em andamento".
    ok = _travel_turn(client, ids["adv"], card_id=ids["square"])
    assert ok.status_code == 200 and "event: done" in ok.text


def test_travel_turn_follows_a_fog_exit_by_link_id(client):
    from test_v2 import make_v2_transport, override_transport
    override_transport(client, make_v2_transport())
    with db.session() as conn:
        ids = _seed_fog(conn)
        fog = next(l for l in world_map.map_payload(conn, ids["adv"])["locations"][0]["links"]
                   if l["hidden"])

    res = _travel_turn(client, ids["adv"], link_id=fog["id"])

    assert res.status_code == 200, res.text
    assert _current(ids["adv"]) == ids["cave"]
    # O título só entra na história depois da chegada.
    assert f"Viajo para {SECRET_TITLE}" in _action_rows(ids["adv"])[-2]["text"]
    assert PEAK_TITLE not in res.text


def test_travel_turn_queues_the_arrival_for_the_narrator_when_the_world_runs(client):
    from test_v2 import make_v2_transport, override_transport
    from app.sim import state as sim_state
    calls: list = []
    override_transport(client, make_v2_transport(capture=calls))
    ids = _two_places(client)
    with db.session() as conn:
        # Sem motor: nada na fila, a ação basta.
        assert world_map.queue_arrival(conn, ids["adv"], {
            "from": {"title": "Praia"}, "location": {"title": "Praça"}}) is False
        sim = sim_state.load(db.get_adventure(conn, ids["adv"]))
        sim["factions"] = {"guarda": {"id": "guarda", "name": "Guarda", "reputation": 0}}
        db.set_sim_state(conn, ids["adv"], sim)

    res = _travel_turn(client, ids["adv"], card_id=ids["square"])

    assert res.status_code == 200 and "event: done" in res.text, res.text
    prompt = json.dumps([c for c in calls if c.get("stream")][-1], ensure_ascii=False)
    assert "[Chegada]" in prompt and "saiu de Praia" in prompt and "chafariz" in prompt
    with db.session() as conn:
        # Instrução de uma vez: o turno a consumiu.
        assert not sim_state.load(db.get_adventure(conn, ids["adv"])).get("story_queue")


def test_travel_obeys_turn_order(client):
    from app import users
    from test_v2 import make_v2_transport, override_transport
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    override_transport(client, make_v2_transport())
    ids = _two_places(client, "Mesa em turnos")
    aid = ids["adv"]
    owner = client.headers["Authorization"]
    assert client.post(f"/api/adventures/{aid}/sharing", json={"username": "Mira"}).status_code == 201
    _character(client, aid, "Tester")
    _login(client, "Mira", "mira-pass")
    _character(client, aid, "Mira")
    client.headers["Authorization"] = owner
    assert client.patch(f"/api/adventures/{aid}", json={"turn_mode": True}).status_code == 200
    before = _action_rows(aid)

    _login(client, "Mira", "mira-pass")
    for res in (_travel_turn(client, aid, card_id=ids["square"]),
                client.post(f"/api/adventures/{aid}/map/travel/{ids['square']}")):
        assert res.status_code == 403, res.text
        assert res.json()["error"]["code"] == "not_your_turn"
    assert _current(aid) == ids["beach"]
    assert _action_rows(aid) == before

    client.headers["Authorization"] = owner
    mine = _travel_turn(client, aid, card_id=ids["square"])
    assert mine.status_code == 200 and "event: done" in mine.text, mine.text
    assert _current(aid) == ids["square"]
    # Viajar gastou a vez, como qualquer ação.
    assert client.get(f"/api/adventures/{aid}").json()["turn_user"] == "Mira"


def test_travel_with_a_dm_queues_an_intent_for_the_guest(client):
    from app import users
    from test_v2 import make_v2_transport, override_transport
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
    calls: list = []
    override_transport(client, make_v2_transport(capture=calls))
    ids = _two_places(client, "Mesa do mestre")
    aid = ids["adv"]
    owner = client.headers["Authorization"]
    assert client.post(f"/api/adventures/{aid}/sharing", json={"username": "Mira"}).status_code == 201
    _character(client, aid, "Tester")
    _login(client, "Mira", "mira-pass")
    _character(client, aid, "Mira")
    client.headers["Authorization"] = owner
    assert client.patch(f"/api/adventures/{aid}", json={"dm_mode": True}).status_code == 200
    before = _action_rows(aid)

    _login(client, "Mira", "mira-pass")
    queued = _travel_turn(client, aid, card_id=ids["square"])
    assert queued.status_code == 202, queued.text
    intent = queued.json()["intent"]
    assert intent["text"] == "Viajo para Praça" and intent["username"] == "Mira"
    assert intent["status"] == "pending"
    silent = client.post(f"/api/adventures/{aid}/map/travel/{ids['square']}")
    assert silent.status_code == 403
    assert _current(aid) == ids["beach"]
    assert _action_rows(aid) == before
    assert calls == []

    # O mestre viaja e narra normalmente.
    client.headers["Authorization"] = owner
    mine = _travel_turn(client, aid, card_id=ids["square"])
    assert mine.status_code == 200 and "event: done" in mine.text, mine.text
    assert _current(aid) == ids["square"]


def test_travel_waits_while_a_coop_round_is_open(client):
    from app import coop
    from test_v2 import make_v2_transport, override_transport
    calls: list = []
    override_transport(client, make_v2_transport(capture=calls))
    ids = _two_places(client, "Mesa simultânea")
    with db.session() as conn:
        coop.set_config(conn, ids["adv"], by="tester", enabled_=True)
    before = _action_rows(ids["adv"])

    for res in (_travel_turn(client, ids["adv"], card_id=ids["square"]),
                client.post(f"/api/adventures/{ids['adv']}/map/travel/{ids['square']}")):
        assert res.status_code == 409, res.text
        assert res.json()["error"]["code"] == "coop_round"
    assert _current(ids["adv"]) == ids["beach"]
    assert _action_rows(ids["adv"]) == before
    assert calls == []


# ---------------------------------------- nível da região e pontos de viagem

def test_map_payload_shows_the_region_level_range_and_travel_points(tmp_db):
    from app.sim import state as sim_state
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Níveis")
        marsh = db.insert_card(conn, adv["id"], type="location", title="Brejo",
                               sheet=json.dumps({"region": "Pântano Velho", "travel_point": True}))
        town = db.insert_card(conn, adv["id"], type="location", title="Vila",
                              sheet=json.dumps({"region": "Sem Tabela", "travel_point": "sim"}))
        world_map.ensure_link(conn, adv["id"], marsh["id"], town["id"])
        world_map.set_current_location(conn, adv["id"], marsh["id"])
        sim = sim_state.load(adv)
        sim["world"] = {"regions": [{"name": "pântano velho", "npc_level": [3, 1]}]}
        db.set_sim_state(conn, adv["id"], sim)
        nodes = {n["title"]: n for n in world_map.map_payload(conn, adv["id"])["locations"]}
    assert nodes["Brejo"]["level_range"] == [1, 3]
    assert nodes["Brejo"]["travel_point"] is True
    assert nodes["Vila"]["level_range"] is None
    # Só `true` liga o ponto de viagem.
    assert nodes["Vila"]["travel_point"] is False


def _points(conn, *, far_discovered=True):
    """Praia (ponto) — Vila; Farol (ponto) ligado só à Vila. Sem rota Praia–Farol."""
    adv = db.insert_adventure(conn, title="Pontos")
    point = json.dumps({"travel_point": True, "coordinates": {"x": 0, "y": 0}})
    beach = db.insert_card(conn, adv["id"], type="location", title="Praia", sheet=point)
    town = _location(conn, adv["id"], "Vila")
    tower = db.insert_card(conn, adv["id"], type="location", title="Farol",
                           sheet=json.dumps({"travel_point": True, "coordinates": {"x": 40, "y": 0}}))
    world_map.ensure_link(conn, adv["id"], beach["id"], town["id"])
    world_map.ensure_link(conn, adv["id"], town["id"], tower["id"], discovered=far_discovered)
    world_map.set_current_location(conn, adv["id"], beach["id"])
    return adv["id"], beach["id"], town["id"], tower["id"]


def test_travel_point_jumps_between_two_discovered_points(tmp_db):
    with db.session() as conn:
        adv_id, beach, town, tower = _points(conn)
        result = world_map.travel(conn, adv_id, tower, user="")
        assert result["travelled"] is True and result["via"] == "point"
        # Salto: sem horas de estrada, mesmo com 40 km entre os pontos.
        assert result["trip"]["distance_km"] == 40.0 and result["trip"]["minutes"] is None
        assert world_map.current_location(conn, adv_id)["id"] == tower
        entry = next(e for e in world_map.journal_for(conn, adv_id) if e["kind"] == "travel")
        assert "ponto de viagem" in entry["text"]
        # Rota normal continua sendo rota.
        assert world_map.travel(conn, adv_id, town, user="")["via"] == "route"


def test_travel_point_needs_both_ends_and_a_discovered_destination(tmp_db):
    import pytest
    with db.session() as conn:
        adv_id, beach, town, tower = _points(conn, far_discovered=False)
        # Farol ainda na névoa: não dá para saltar para um ponto que ninguém descobriu.
        with pytest.raises(ValueError, match="location_not_connected"):
            world_map.travel(conn, adv_id, tower, user="")
        world_map.travel(conn, adv_id, town, user="")
        # Da Vila (que não é ponto) para a Praia há rota; para um ponto sem rota, não.
        other = db.insert_card(conn, adv_id, type="location", title="Mirante",
                               sheet=json.dumps({"travel_point": True}))
        with pytest.raises(ValueError, match="location_not_connected"):
            world_map.travel(conn, adv_id, other["id"], user="")
        assert world_map.current_location(conn, adv_id)["id"] == town


def test_travel_point_is_a_turn_through_the_route(client):
    from test_v2 import make_v2_transport, override_transport
    override_transport(client, make_v2_transport())
    with db.session() as conn:
        adv_id, beach, town, tower = _points(conn)

    res = _travel_turn(client, adv_id, card_id=tower)

    assert res.status_code == 200 and "event: done" in res.text, res.text
    assert '"via": "point"' in res.text
    assert _current(adv_id) == tower
    assert "Viajo para Farol" in _action_rows(adv_id)[-2]["text"]
