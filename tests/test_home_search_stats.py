"""Busca global e o cartão "Minha atividade" da tela inicial."""

from __future__ import annotations

from app import auth, db, mods, player_stats, publications, starter_worlds, users
from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER, add_action, make_adventure


def _other(name: str = "Ana") -> dict:
    with db.session() as conn:
        users.create_user(conn, name, f"senha-de-{name.lower()}-123")
    return {"Authorization": f"Bearer {auth.make_token(name, TEST_AUTH_SECRET, ttl_h=1)}"}


def _found(client, q: str, **kw) -> list[tuple[str, str]]:
    res = client.get("/api/search", params={"q": q}, **kw)
    assert res.status_code == 200, res.text
    return [(row["kind"], row["title"]) for row in res.json()["results"]]


def test_search_finds_my_adventures_worlds_publications_and_mods(client):
    make_adventure(title="A Torre do Farol", description="Uma costa fria.", owner=TEST_AUTH_USER)
    make_adventure(title="Mina de sal", description="Tudo começa num farol apagado.", owner=TEST_AUTH_USER)
    with db.session() as conn:
        scenario = db.insert_scenario(conn, title="Faróis do Norte", description="Mundo de marés.",
                                      opening_text="O mar sobe.", owner=TEST_AUTH_USER)
        publications.publish(conn, actor=TEST_AUTH_USER, kind="scenario", source_id=scenario["id"])
        mods.publish_mod(conn, TEST_AUTH_USER, title="Farol assombrado", description="Luzes no mar.",
                         visibility="public", package={"cards": [{"key": "luz", "title": "Luz", "entry": "Uma luz."}]})
    found = _found(client, "farol")
    # Título que começa com o termo antes de título que só o contém; descrição por último.
    assert found == [
        ("adventure", "A Torre do Farol"), ("adventure", "Mina de sal"),
        ("mod", "Farol assombrado"),
    ]
    # Sem acento e em maiúsculas dá no mesmo.
    assert ("scenario", "Faróis do Norte") in _found(client, "FAROIS")
    assert ("publication", "Faróis do Norte") in _found(client, "faróis")
    row = client.get("/api/search", params={"q": "torre"}).json()["results"][0]
    assert set(row) >= {"kind", "id", "title", "description", "owner", "updated_at"}


def test_search_needs_two_characters(client):
    make_adventure(title="A", owner=TEST_AUTH_USER)
    assert client.get("/api/search", params={"q": "a"}).json() == {
        "q": "a", "results": [], "min_chars": 2, "viewer": TEST_AUTH_USER}
    assert client.get("/api/search").json()["results"] == []
    assert client.get("/api/search", params={"q": "x" * 81}).status_code == 422


def test_search_respects_who_can_see_each_thing(client):
    ana = _other("Ana")
    mine = make_adventure(title="Segredo do tester", owner=TEST_AUTH_USER)
    hers = make_adventure(title="Segredo da Ana", owner="Ana")
    shared = make_adventure(title="Segredo da mesa", owner="Ana")
    trashed = make_adventure(title="Segredo apagado", owner=TEST_AUTH_USER)
    with db.session() as conn:
        db.share_adventure(conn, shared["id"], TEST_AUTH_USER)
        db.insert_adventure(conn, title="Segredo do estúdio", owner=TEST_AUTH_USER, source="character_studio")
        mods.publish_mod(conn, "Ana", title="Segredo privado", description="", visibility="private",
                         package={"cards": [{"key": "x", "title": "X", "entry": "x"}]})
        mods.publish_mod(conn, "Ana", title="Segredo público", description="", visibility="public",
                         package={"cards": [{"key": "x", "title": "X", "entry": "x"}]})
    client.delete(f"/api/adventures/{trashed['id']}")

    assert sorted(_found(client, "segredo")) == [
        ("adventure", "Segredo da mesa"), ("adventure", "Segredo do tester"), ("mod", "Segredo público")]
    assert sorted(_found(client, "segredo", headers=ana)) == [
        ("adventure", "Segredo da Ana"), ("adventure", "Segredo da mesa"),
        ("mod", "Segredo privado"), ("mod", "Segredo público")]
    ids = {row["id"] for row in client.get("/api/search", params={"q": "segredo"}).json()["results"]}
    assert mine["id"] in ids and hers["id"] not in ids


def test_search_caps_each_group(client):
    for index in range(9):
        make_adventure(title=f"Caverna {index}", owner=TEST_AUTH_USER)
    assert len(_found(client, "caverna")) == 6


# ------------------------------------------------------------ minha atividade
def _turn(adventure_id: str, seq: int, kind: str, when: str, actor: str = "") -> None:
    with db.session() as conn:
        db.insert_action(conn, adventure_id, seq, kind, "texto", created_at=when, actor=actor)


def test_played_time_counts_only_short_gaps():
    stamps = ["2026-01-01T10:00:00.000Z", "2026-01-01T10:10:00.000Z", "2026-01-01T10:25:00.000Z",
              "2026-01-01T12:00:00.000Z", "2026-01-01T12:05:00.000Z", None, "lixo"]
    # 10 + 15 minutos, pausa longa ignorada, mais 5 minutos.
    assert player_stats.played_seconds(stamps) == 30 * 60
    assert player_stats.played_seconds([]) == 0


def test_my_stats_count_turns_adventures_worlds_and_hours(client):
    empty = client.get("/api/users/me/stats").json()
    assert (empty["turns"], empty["adventures"], empty["worlds_created"], empty["hours"]) == (0, 0, 0, 0.0)

    adv = make_adventure(title="Minha", owner=TEST_AUTH_USER)
    _turn(adv["id"], 0, "start", "2026-01-01T10:00:00.000Z")
    _turn(adv["id"], 1, "do", "2026-01-01T10:20:00.000Z")
    _turn(adv["id"], 2, "continue", "2026-01-01T10:21:00.000Z")
    _turn(adv["id"], 3, "say", "2026-01-01T10:50:00.000Z", actor=TEST_AUTH_USER)
    _turn(adv["id"], 4, "continue", "2026-01-01T10:51:00.000Z")
    _turn(adv["id"], 5, "see", "2026-01-03T09:00:00.000Z")
    ana = _other("Ana")
    table = make_adventure(title="Mesa da Ana", owner="Ana")
    _turn(table["id"], 0, "start", "2026-01-02T10:00:00.000Z")
    _turn(table["id"], 1, "do", "2026-01-02T10:05:00.000Z", actor="Ana")
    _turn(table["id"], 2, "do", "2026-01-02T10:10:00.000Z", actor=TEST_AUTH_USER)
    _turn(table["id"], 3, "do", "2026-01-02T10:25:00.000Z", actor=TEST_AUTH_USER)
    trashed = make_adventure(title="Apagada", owner=TEST_AUTH_USER)
    _turn(trashed["id"], 0, "do", "2026-01-04T10:00:00.000Z")
    client.delete(f"/api/adventures/{trashed['id']}")
    with db.session() as conn:
        db.insert_scenario(conn, title="Meu mundo", owner=TEST_AUTH_USER)
        db.insert_scenario(conn, title="Mundo da Ana", owner="Ana")

    stats = client.get("/api/users/me/stats").json()
    assert stats["username"] == TEST_AUTH_USER
    # 2 turnos na própria aventura + 2 na mesa da Ana; narração e imagem não contam.
    assert stats["turns"] == 4
    assert stats["adventures"] == 1 and stats["shared_tables"] == 1 and stats["worlds_created"] == 1
    # Própria: 20+1+29+1 = 51 min. Mesa da Ana: 15 min entre as duas ações dele.
    assert stats["hours"] == round((51 + 15) / 60, 1)
    assert stats["since"] == "2026-01-01T10:00:00.000Z"

    hers = client.get("/api/users/me/stats", headers=ana).json()
    assert hers["turns"] == 1 and hers["adventures"] == 1 and hers["worlds_created"] == 1
    assert hers["shared_tables"] == 0


def test_installed_starter_worlds_do_not_count_as_created(client):
    with db.session() as conn:
        assert starter_worlds.ensure_seeded(conn, TEST_AUTH_USER)
        db.insert_scenario(conn, title="Feito por mim", owner=TEST_AUTH_USER)
    assert client.get("/api/users/me/stats").json()["worlds_created"] == 1
