"""Território navegável: posições estáveis, névoa sem vazamento e viagem por saída."""

from __future__ import annotations

import json
import math

from app import db, world_map

SECRET = "Gruta-Zx91-segredo"


def _loc(conn, adv_id, title, **sheet):
    return db.insert_card(
        conn, adv_id, type="location", title=title, entry=f"{title} descrito.",
        sheet=json.dumps(sheet) if sheet else "",
    )


def _nodes(payload):
    return {loc["id"]: loc for loc in payload["locations"]}


def test_positions_are_persisted_and_new_places_do_not_move_old_ones(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Vale")
        a = _loc(conn, adv["id"], "Aldeia")
        b = _loc(conn, adv["id"], "Moinho")
        world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
        world_map.set_current_location(conn, adv["id"], a["id"])
        first = _nodes(world_map.map_payload(conn, adv["id"]))
        c = _loc(conn, adv["id"], "Ponte")
        d = _loc(conn, adv["id"], "Torre", region="Serra")
        world_map.ensure_link(conn, adv["id"], b["id"], c["id"])
        second = _nodes(world_map.map_payload(conn, adv["id"]))
    for card_id in (a["id"], b["id"]):
        assert first[card_id]["position"] == second[card_id]["position"]
    pts = [(n["position"]["x"], n["position"]["y"]) for n in second.values()]
    assert len(pts) == 4
    for i, p in enumerate(pts):
        for q in pts[i + 1:]:
            assert math.dist(p, q) > 1.0, "locais não podem se sobrepor"
    # Ligado à ponte, o moinho fica perto; a torre de outra região fica mais longe.
    near = math.dist(*(tuple(second[k]["position"][c] for c in "xy") for k in (b["id"], c["id"])))
    assert near < world_map.DEFAULT_SPACING_KM * 2.5
    assert d["id"] in second
    # Persistido: um banco novo de leitura vê os mesmos valores gravados.
    with db.session() as conn:
        again = _nodes(world_map.map_payload(conn, adv["id"]))
    assert again[c["id"]]["position"] == second[c["id"]]["position"]


def test_sheet_coordinates_win_and_lat_lng_is_projected(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Mapa")
        a = _loc(conn, adv["id"], "Forte", coordinates={"x": 40, "y": -12})
        b = _loc(conn, adv["id"], "Porto", coordinates={"lat": -23.0, "lng": -43.0})
        junk = _loc(conn, adv["id"], "Ruído", coordinates={"lat": 22001, "lng": 43})
        nodes = _nodes(world_map.map_payload(conn, adv["id"]))
    assert nodes[a["id"]]["position"] == {"x": 40.0, "y": -12.0, "source": "sheet"}
    assert nodes[b["id"]]["position"]["source"] == "sheet"
    assert nodes[b["id"]]["position"]["y"] > 0  # sul fica para baixo
    assert nodes[junk["id"]]["position"]["source"] == "auto"


def test_hidden_place_has_no_position_and_travel_link_reveals_it(client):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Névoa")
        start = _loc(conn, adv["id"], "Acampamento")
        cave = db.insert_card(conn, adv["id"], type="location", title=SECRET,
                              entry="pedra fria", sheet=json.dumps({"coordinates": {"x": 777, "y": 333}}))
        world_map.ensure_link(conn, adv["id"], start["id"], cave["id"], discovered=False)
        world_map.set_current_location(conn, adv["id"], start["id"])
        adv_id, start_id, cave_id = adv["id"], start["id"], cave["id"]
    hidden = client.get(f"/api/adventures/{adv_id}/map")
    assert hidden.status_code == 200
    for needle in (SECRET, cave_id, '"x":777.0', '"y":333.0', "pedra fria"):
        assert needle not in hidden.text
    node = _nodes(hidden.json())[start_id]
    fog = [link for link in node["links"] if link["hidden"]]
    assert len(fog) == 1 and "to_card_id" not in fog[0]
    wrong = client.post(f"/api/adventures/{adv_id}/map/travel-link/nao-existe")
    assert wrong.status_code == 409
    went = client.post(f"/api/adventures/{adv_id}/map/travel-link/{fog[0]['id']}")
    assert went.status_code == 200, went.text
    assert went.json()["location"]["id"] == cave_id
    after = client.get(f"/api/adventures/{adv_id}/map").json()
    assert after["current"]["id"] == cave_id
    assert _nodes(after)[cave_id]["position"]["x"] == 777.0


def test_travel_link_must_leave_from_current_place(tmp_db):
    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Rotas")
        a, b, c = (_loc(conn, adv["id"], t) for t in ("A", "B", "C"))
        world_map.ensure_link(conn, adv["id"], a["id"], b["id"])
        far = world_map.ensure_link(conn, adv["id"], b["id"], c["id"])
        one_way = world_map.ensure_link(conn, adv["id"], c["id"], a["id"], bidirectional=False)
        world_map.set_current_location(conn, adv["id"], a["id"])
        for link in (far, one_way):
            try:
                world_map.travel_link(conn, adv["id"], link["id"])
            except ValueError as exc:
                assert str(exc) == "location_not_connected"
            else:
                raise AssertionError("rota que não sai daqui não pode levar")
        moved = world_map.travel_link(
            conn, adv["id"],
            conn.execute("SELECT id FROM location_links WHERE from_card_id=? AND to_card_id=?",
                         (a["id"], b["id"])).fetchone()["id"],
        )
        assert moved["location"]["id"] == b["id"]
        back = world_map.travel_link(conn, adv["id"], moved["links"][0]["id"])
        assert back["travelled"] is True


def test_starter_worlds_get_a_spread_territory_and_travel_keeps_it(client):
    import os

    from app import starter_worlds
    with db.session() as conn:
        rows = starter_worlds.seed(conn, "autora")
    dump = os.environ.get("MAP_PAYLOAD_DUMP")
    for row in rows:
        adv = client.post("/api/adventures", json={"publication_id": row["publication_id"]}).json()
        adventure_id = adv.get("id") or adv["adventure"]["id"]
        first = client.get(f"/api/adventures/{adventure_id}/map").json()
        nodes = first["locations"]
        assert nodes and all(n["position"] for n in nodes)
        pts = [(n["position"]["x"], n["position"]["y"]) for n in nodes]
        assert len(set(pts)) == len(pts)
        current = next(n for n in nodes if n["current"])
        known = next((l for l in current["links"] if not l["hidden"]), None)
        if dump:
            with open(os.path.join(dump, f"{row['title']}.json"), "w", encoding="utf-8") as fh:
                json.dump(first, fh, ensure_ascii=False)
        if known is None:
            continue
        went = client.post(f"/api/adventures/{adventure_id}/map/travel/{known['to_card_id']}")
        assert went.status_code == 200, went.text
        after = client.get(f"/api/adventures/{adventure_id}/map").json()
        before = {n["id"]: n["position"] for n in nodes}
        for n in after["locations"]:
            if n["id"] in before:
                assert n["position"] == before[n["id"]]
        assert after["current"]["id"] == known["to_card_id"]


def test_duplicate_preserves_layout_with_new_location_ids(tmp_db):
    from app import portability

    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Território", owner="ana")
        _loc(conn, adv["id"], "Píer")
        _loc(conn, adv["id"], "Fortim")
        original = world_map.map_payload(conn, adv["id"])["locations"]
    duplicate = portability.duplicate(adv["id"], user="ana")
    with db.session() as conn:
        copied = world_map.map_payload(conn, duplicate["id"])["locations"]
    assert {p["title"]: p["position"] for p in copied} == {p["title"]: p["position"] for p in original}
    assert {p["id"] for p in copied}.isdisjoint(p["id"] for p in original)


def test_scene_switches_on_map_travel_before_the_next_narration(tmp_db):
    from app import scene

    with db.session() as conn:
        adv = db.insert_adventure(conn, title="Travessia")
        aid = adv["id"]
        before = _loc(conn, aid, "Cais Velho")
        after = _loc(conn, aid, "Estação Nova")
        world_map.ensure_link(conn, aid, before["id"], after["id"])
        world_map.set_current_location(conn, aid, before["id"])
        db.insert_action(conn, aid, 1, "start", "Você espera no Cais Velho.")
        world_map.travel(conn, aid, after["id"])
    with db.session() as conn:
        assert scene.sync_scene(conn, aid)["location"] == "Estação Nova"
        assert conn.execute("SELECT COUNT(*) FROM actions WHERE adventure_id=?", (aid,)).fetchone()[0] == 1
        db.insert_action(conn, aid, 2, "continue", "Ao amanhecer você volta ao Cais Velho.")
        assert scene.sync_scene(conn, aid)["location"] == "Cais Velho"
