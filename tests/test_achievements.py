"""Conquistas do jogador: derivadas do banco, só do que é dele."""

from __future__ import annotations

from app import achievements, db, users
from app.sim import quests, state

from conftest import TEST_AUTH_USER, make_adventure


def _by_id(payload: dict) -> dict:
    return {row["id"]: row for row in payload["achievements"]}


def _login(client, username: str, password: str) -> None:
    res = client.post("/api/auth/login", json={"username": username, "password": password})
    assert res.status_code == 200, res.text
    client.headers["Authorization"] = f"Bearer {res.json()['token']}"


def test_new_player_has_the_five_achievements_locked(client):
    res = client.get("/api/users/me/achievements")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["total"] == 5 and body["unlocked"] == 0
    assert [row["id"] for row in body["achievements"]] == [
        "first_quest", "level_5", "first_coop_round", "hundred_turns", "first_world"]
    assert all(row["unlocked"] is False and row["title"] and row["description"]
               for row in body["achievements"])
    assert _by_id(body)["hundred_turns"]["progress"] == {"value": 0, "target": 100}


def test_achievements_follow_what_the_player_did(client):
    adv = make_adventure(title="Minha", owner=TEST_AUTH_USER)
    key = state.actor_key(TEST_AUTH_USER)
    with db.session() as conn:
        sim = state.empty()
        sim["actors"][key] = {"name": "Aldric", "level": 5, "xp": 0}
        quests.create(sim, {"title": "Achar o sino", "status": "completed"})
        db.set_sim_state(conn, adv["id"], sim)
        db.insert_scenario(conn, title="Meu mundo", owner=TEST_AUTH_USER)
        for seq in range(1, 61):
            db.insert_action(conn, adv["id"], seq, "do", "ando")            # solo: sem autor
        for seq in range(61, 101):
            db.insert_action(conn, adv["id"], seq, "say", "oi", actor=TEST_AUTH_USER)
        db.insert_action(conn, adv["id"], 101, "continue", "")              # narração não conta
        conn.execute("INSERT INTO coop_rounds(id, adventure_id, number, status, created_at)"
                     " VALUES('r1', ?, 1, 'resolved', ?)", (adv["id"], db.utcnow()))
        conn.execute("INSERT INTO coop_intents(round_id, adventure_id, username, type, text,"
                     " status, created_at, updated_at) VALUES('r1', ?, ?, 'do', 'abro', 'ready', ?, ?)",
                     (adv["id"], TEST_AUTH_USER, db.utcnow(), db.utcnow()))
    body = client.get("/api/users/me/achievements").json()
    rows = _by_id(body)
    assert body["unlocked"] == 5
    assert all(row["unlocked"] for row in rows.values())
    assert rows["hundred_turns"]["progress"] == {"value": 100, "target": 100}
    assert rows["level_5"]["progress"] == {"value": 5, "target": 5}


def test_achievements_never_count_other_players_work(client):
    adv = make_adventure(title="Do dono", owner=TEST_AUTH_USER)
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass")
        users.create_user(conn, "Fora", "fora-pass")
        db.share_adventure(conn, adv["id"], "Mira")
        sim = state.empty()
        sim["actors"][state.actor_key(TEST_AUTH_USER)] = {"name": "Aldric", "level": 9}
        sim["actors"]["Mira"] = {"name": "Mira", "level": 2}
        quests.add_goal(sim, TEST_AUTH_USER, {"title": "Só do dono"})
        quests.finish_goal(sim, TEST_AUTH_USER, sim["quests"][0]["id"])
        db.set_sim_state(conn, adv["id"], sim)
        db.insert_scenario(conn, title="Mundo do dono", owner=TEST_AUTH_USER)
        for seq in range(1, 6):
            db.insert_action(conn, adv["id"], seq, "do", "ando", actor="Mira")
        conn.execute("INSERT INTO coop_rounds(id, adventure_id, number, status, created_at)"
                     " VALUES('r1', ?, 1, 'resolved', ?)", (adv["id"], db.utcnow()))
        conn.execute("INSERT INTO coop_intents(round_id, adventure_id, username, type, text,"
                     " status, created_at, updated_at) VALUES('r1', ?, 'Mira', 'do', '', 'absent', ?, ?)",
                     (adv["id"], db.utcnow(), db.utcnow()))
        # Participante: vale a ficha dela, não a do dono; objetivo pessoal alheio
        # não conta; ausente na rodada não jogou a rodada.
        mira = achievements.progress(conn, "Mira")
        assert mira == {"first_quest": 0, "level_5": 2, "first_coop_round": 0,
                        "hundred_turns": 5, "first_world": 0}
        # Quem não participa de nada não herda coisa alguma.
        assert achievements.progress(conn, "Fora") == {
            "first_quest": 0, "level_5": 0, "first_coop_round": 0, "hundred_turns": 0, "first_world": 0}
    _login(client, "Fora", "fora-pass")
    assert client.get("/api/users/me/achievements").json()["unlocked"] == 0


def test_achievements_need_a_login(client):
    client.headers.pop("Authorization", None)
    assert client.get("/api/users/me/achievements").status_code == 401
