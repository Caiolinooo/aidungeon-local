"""Catálogo e comunidade no servidor: controles do autor, descoberta,
avaliações, números, perfil, seguir, avisos e preferências por conta."""

from __future__ import annotations

import json

import pytest

from app import auth as auth_core
from app import db, publications, users
from app.routes import adventures as adventure_routes

from conftest import TEST_AUTH_SECRET, TEST_AUTH_USER


@pytest.fixture(autouse=True)
def _quiet_creation(monkeypatch):
    monkeypatch.setattr(adventure_routes, "_enqueue_creation_jobs", lambda _aid: None)
    monkeypatch.setattr(adventure_routes.consistency, "audit", lambda *_args: {})


@pytest.fixture
def people(client):
    """Duas contas além do tester; devolve uma função que troca quem fala."""
    with db.session() as conn:
        users.create_user(conn, "Mira", "mira-pass-1")
        users.create_user(conn, "Davi", "davi-pass-1")

    def speak_as(name: str):
        token = auth_core.make_token(name, TEST_AUTH_SECRET, ttl_h=1)
        client.headers["Authorization"] = f"Bearer {token}"
        return client

    return speak_as


def _scenario(title="Porto Velho", owner=TEST_AUTH_USER, **fields) -> dict:
    with db.session() as conn:
        return db.insert_scenario(
            conn, title=title, description=fields.pop("description", "neblina no cais"),
            opening_text="A maré sobe.", tags=fields.pop("tags", ["mar"]), owner=owner, **fields)


def _publish(client, scenario_id: str, **extra) -> dict:
    res = client.post("/api/publications",
                      json={"kind": "scenario", "source_id": scenario_id, **extra})
    assert res.status_code in (200, 201), res.text
    return res.json()


def _ids(res) -> list[str]:
    assert res.status_code == 200, res.text
    return [item["id"] for item in res.json()]


def _play(client, publication_id: str, version: int | None = None) -> dict:
    body = {"publication_id": publication_id}
    if version:
        body["publication_version"] = version
    res = client.post("/api/adventures", json=body)
    assert res.status_code == 201, res.text
    return res.json()


# ------------------------------------------------------------- 1. controles
def test_author_edits_controls_with_patch(client, people):
    pub = _publish(client, _scenario()["id"])
    assert (pub["status"], pub["visibility"], pub["remixable"], pub["content_rating"]) == (
        "published", "public", True, "livre")
    updated_at = pub["updated_at"]

    res = client.patch(f"/api/publications/{pub['id']}", json={
        "visibility": "unlisted", "remixable": False, "content_rating": "16",
        "long_description": "  Um porto onde a neblina guarda nomes.  ", "pinned": True,
    })
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["visibility"] == "unlisted"
    assert body["remixable"] is False
    assert body["content_rating"] == "16"
    assert body["long_description"] == "Um porto onde a neblina guarda nomes."
    assert body["pinned"] is True
    assert body["can_edit"] is True
    # Editar controles não cria versão nem mexe na data das novidades.
    assert body["latest_version"] == 1
    assert body["updated_at"] == updated_at

    assert client.patch(f"/api/publications/{pub['id']}",
                        json={"visibility": "secret"}).json()["error"]["code"] == "invalid_visibility"
    assert client.patch(f"/api/publications/{pub['id']}",
                        json={"content_rating": "21"}).json()["error"]["code"] == "invalid_rating"
    assert client.patch(f"/api/publications/{pub['id']}",
                        json={"status": "gone"}).json()["error"]["code"] == "invalid_status"

    people("Mira")
    denied = client.patch(f"/api/publications/{pub['id']}", json={"visibility": "public"})
    assert denied.status_code == 403
    people("Caio")
    assert client.patch(f"/api/publications/{pub['id']}",
                        json={"content_rating": "12"}).json()["content_rating"] == "12"


def test_visibility_and_status_are_enforced_everywhere(client, people):
    public = _publish(client, _scenario("Aberto")["id"])
    unlisted = _publish(client, _scenario("Pelo link")["id"], visibility="unlisted")
    private = _publish(client, _scenario("Guardado")["id"], visibility="private")
    paused = _publish(client, _scenario("Pausado")["id"], status="unpublished")
    assert private["visibility"] == "private"
    assert paused["status"] == "unpublished"

    # O autor continua vendo tudo o que é dele.
    assert set(_ids(client.get("/api/publications"))) == {
        public["id"], unlisted["id"], private["id"], paused["id"]}

    people("Mira")
    assert _ids(client.get("/api/publications")) == [public["id"]]
    # Não listado: abre, joga e remixa por quem tem o link.
    assert client.get(f"/api/publications/{unlisted['id']}").status_code == 200
    assert client.get(f"/api/publications/{unlisted['id']}/versions/1").status_code == 200
    assert client.post("/api/adventures",
                       json={"publication_id": unlisted["id"]}).status_code == 201
    assert client.post(f"/api/publications/{unlisted['id']}/remix").status_code == 201
    # Privado e despublicado: o mesmo 404 de um id que não existe, em tudo.
    for hidden in (private, paused):
        pid = hidden["id"]
        assert client.get(f"/api/publications/{pid}").status_code == 404
        assert client.get(f"/api/publications/{pid}/versions/1").status_code == 404
        assert client.post("/api/adventures", json={"publication_id": pid}).status_code == 404
        assert client.post(f"/api/publications/{pid}/remix").status_code == 404
        assert client.post(f"/api/publications/{pid}/like").status_code == 404
        assert client.put(f"/api/publications/{pid}/bookmark").status_code == 404
        assert client.get(f"/api/publications/{pid}/feedback").status_code == 404
        assert client.patch(f"/api/publications/{pid}", json={"pinned": True}).status_code == 404
        assert client.delete(f"/api/publications/{pid}").status_code == 404

    people("Caio")  # admin modera pelo id, mas a vitrine dele é a de todos
    assert client.get(f"/api/publications/{private['id']}").status_code == 200
    assert _ids(client.get("/api/publications")) == [public["id"]]

    people(TEST_AUTH_USER)
    back = client.patch(f"/api/publications/{paused['id']}", json={"status": "published"})
    assert back.status_code == 200
    people("Mira")
    assert client.get(f"/api/publications/{paused['id']}").status_code == 200


def test_remix_needs_the_authors_permission(client, people):
    pub = _publish(client, _scenario()["id"], remixable=False)
    people("Mira")
    denied = client.post(f"/api/publications/{pub['id']}/remix")
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "remix_disabled"
    people(TEST_AUTH_USER)
    assert client.post(f"/api/publications/{pub['id']}/remix").status_code == 201


def test_publish_overrides_enter_the_snapshot(client):
    scenario = _scenario("Nome interno", tags=["rascunho"])
    pub = _publish(client, scenario["id"], title="  Porto   das Brumas ",
                   description="Para a vitrine.", tags=["mar", "Mar", "mistério"])
    assert pub["title"] == "Porto das Brumas"
    assert pub["snapshot"]["description"] == "Para a vitrine."
    assert pub["tags"] == ["mar", "mistério"]
    assert pub["content_hash"] == publications.content_hash(pub["snapshot"])
    # Mesmos campos de novo: nenhuma versão nova.
    again = _publish(client, scenario["id"], title="Porto das Brumas",
                     description="Para a vitrine.", tags=["mar", "mistério"])
    assert again["created"] is False and again["latest_version"] == 1


# ------------------------------------------------------------ 2. descoberta
def test_bookmarks_counts_sorts_and_filters(client, people):
    world = {"rules": "d20", "mods": [{"mod_id": "m1", "version_id": "v1", "version": 1, "title": "Clima"}]}
    sea = _publish(client, _scenario("Mar Alto", tags=["mar", "vela"])["id"])
    town = _publish(client, _scenario("Vila Baixa", tags=["vila"],
                                      description="feira e sinos")["id"], content_rating="16")
    with db.session() as conn:
        # mundo com mods, gravado direto para não depender do catálogo de mods
        mod_scenario = db.insert_scenario(conn, title="Ilha Viva", description="clima muda",
                                          opening_text="Chove.", tags=["mar"], owner=TEST_AUTH_USER)
        conn.execute("UPDATE scenarios SET world_config=? WHERE id=?",
                     (json.dumps(world), mod_scenario["id"]))
    isle = _publish(client, mod_scenario["id"])
    with db.session() as conn:
        for index, pid in enumerate((sea["id"], town["id"], isle["id"])):
            conn.execute("UPDATE publications SET created_at=?, updated_at=? WHERE id=?",
                         (f"2026-01-0{index + 1}T00:00:00.000Z",
                          f"2026-02-0{3 - index}T00:00:00.000Z", pid))

    people("Mira")
    assert client.put(f"/api/publications/{town['id']}/bookmark").json() == {
        "publication_id": town["id"], "bookmarked": True}
    assert client.put(f"/api/publications/{town['id']}/bookmark").status_code == 200  # idempotente
    _play(client, sea["id"])
    _play(client, sea["id"])
    _play(client, town["id"])
    assert client.post(f"/api/publications/{isle['id']}/remix").status_code == 201
    assert client.post(f"/api/publications/{isle['id']}/like").status_code == 200

    listing = {item["id"]: item for item in client.get("/api/publications").json()}
    assert listing[sea["id"]]["play_count"] == 2
    assert listing[isle["id"]]["remix_count"] == 1
    assert listing[town["id"]]["bookmarked"] is True
    assert listing[sea["id"]]["bookmarked"] is False
    assert listing[isle["id"]]["has_mods"] is True
    assert listing[sea["id"]]["has_mods"] is False

    assert _ids(client.get("/api/publications?sort=new")) == [isle["id"], town["id"], sea["id"]]
    assert _ids(client.get("/api/publications?sort=updated")) == [sea["id"], town["id"], isle["id"]]
    assert _ids(client.get("/api/publications?sort=plays"))[0] == sea["id"]
    assert _ids(client.get("/api/publications?sort=likes"))[0] == isle["id"]

    assert _ids(client.get("/api/publications?bookmarked=true")) == [town["id"]]
    assert _ids(client.get("/api/publications?mods=true")) == [isle["id"]]
    assert set(_ids(client.get("/api/publications?tags=MAR"))) == {sea["id"], isle["id"]}
    assert _ids(client.get("/api/publications?tags=mar,vela")) == [sea["id"]]
    assert _ids(client.get("/api/publications?rating=16")) == [town["id"]]
    assert set(_ids(client.get("/api/publications?rating=livre,12"))) == {sea["id"], isle["id"]}
    assert client.get("/api/publications?rating=99").json()["error"]["code"] == "invalid_rating"
    assert len(_ids(client.get(f"/api/publications?author={TEST_AUTH_USER}"))) == 3
    assert _ids(client.get("/api/publications?author=Mira")) == []

    # Frase exata entre aspas; palavras soltas entram todas, em qualquer ordem.
    assert _ids(client.get('/api/publications?q="feira e sinos"')) == [town["id"]]
    assert _ids(client.get('/api/publications?q="sinos e feira"')) == []
    assert _ids(client.get("/api/publications?q=sinos feira")) == [town["id"]]
    assert _ids(client.get('/api/publications?q="vila baixa" sinos')) == [town["id"]]

    assert client.delete(f"/api/publications/{town['id']}/bookmark").json()["bookmarked"] is False
    assert _ids(client.get("/api/publications?bookmarked=true")) == []


def test_parse_query_splits_phrases_and_words():
    assert publications.parse_query('"Porto  Velho" NEBLINA cais') == (
        ["porto velho"], ["neblina", "cais"])
    assert publications.parse_query(None) == ([], [])
    assert publications.parse_query('"aspas abertas') == ([], [])


def test_revised_row_lists_only_new_versions(client):
    first = _scenario("Primeiro")
    second = _scenario("Segundo")
    one = _publish(client, first["id"])
    two = _publish(client, second["id"])
    with db.session() as conn:
        db.update_scenario(conn, first["id"], description="mudou")
    assert _publish(client, first["id"])["latest_version"] == 2
    assert _ids(client.get("/api/publications?revised=true&sort=updated")) == [one["id"]]
    assert two["id"] in _ids(client.get("/api/publications"))


# ------------------------------------------------------------- 3. avaliações
def test_feedback_needs_a_play_and_author_replies(client, people):
    scenario = _scenario()
    pub = _publish(client, scenario["id"])
    pid = pub["id"]

    people("Mira")
    blocked = client.post(f"/api/publications/{pid}/feedback", json={"rating": 5})
    assert blocked.status_code == 403
    assert blocked.json()["error"]["code"] == "not_played"
    adventure = _play(client, pid)
    assert client.post(f"/api/publications/{pid}/feedback",
                       json={"rating": 6}).status_code == 422
    # Turno de outra aventura, ou turno que não existe, é recusado.
    assert client.post(f"/api/publications/{pid}/feedback", json={
        "rating": 4, "adventure_id": "0" * 32}).json()["error"]["code"] == "invalid_adventure"
    assert client.post(f"/api/publications/{pid}/feedback", json={
        "rating": 4, "adventure_id": adventure["id"], "turn_seq": 99,
    }).json()["error"]["code"] == "invalid_turn"
    created = client.post(f"/api/publications/{pid}/feedback", json={
        "rating": 4, "comment": " A abertura prende. ", "adventure_id": adventure["id"],
        "turn_seq": 0})
    assert created.status_code == 201, created.text
    fb = created.json()
    assert fb["comment"] == "A abertura prende."
    assert fb["version"] == 1  # herdada da aventura
    assert fb["turn_seq"] == 0
    assert fb["adventure_id"] == adventure["id"]

    people("Davi")
    listing = client.get(f"/api/publications/{pid}/feedback").json()
    assert listing["can_rate"] is False and listing["can_reply"] is False
    seen = listing["items"][0]
    assert seen["adventure_id"] is None  # id da aventura alheia não vaza
    assert seen["can_delete"] is False
    assert client.put(f"/api/publications/{pid}/feedback/{fb['id']}/reply",
                      json={"text": "oi"}).status_code == 403
    assert client.delete(f"/api/publications/{pid}/feedback/{fb['id']}").status_code == 403

    people(TEST_AUTH_USER)
    replied = client.put(f"/api/publications/{pid}/feedback/{fb['id']}/reply",
                         json={"text": "Obrigado! A v2 melhora o cais."})
    assert replied.status_code == 200, replied.text
    assert replied.json()["reply"] == "Obrigado! A v2 melhora o cais."
    assert replied.json()["reply_by"] == TEST_AUTH_USER

    people("Mira")
    notes = client.get("/api/notifications").json()
    assert notes["unread"] == 1
    assert notes["items"][0]["kind"] == "feedback_reply"
    assert notes["items"][0]["payload"]["publication_id"] == pid
    assert client.delete(f"/api/publications/{pid}/feedback/{fb['id']}").status_code == 200
    assert client.get(f"/api/publications/{pid}/feedback").json()["items"] == []


def test_author_and_admin_remove_any_feedback(client, people):
    pid = _publish(client, _scenario()["id"])["id"]
    ids = []
    for name in ("Mira", "Davi"):
        people(name)
        _play(client, pid)
        ids.append(client.post(f"/api/publications/{pid}/feedback",
                               json={"rating": 3, "comment": name}).json()["id"])
    people(TEST_AUTH_USER)
    assert client.delete(f"/api/publications/{pid}/feedback/{ids[0]}").status_code == 200
    people("Caio")
    assert client.delete(f"/api/publications/{pid}/feedback/{ids[1]}").status_code == 200
    assert client.delete(f"/api/publications/{pid}/feedback/{ids[1]}").status_code == 404


def test_rating_average_per_version_and_analytics(client, people):
    scenario = _scenario()
    pid = _publish(client, scenario["id"])["id"]

    people("Mira")
    first = _play(client, pid, 1)
    client.post(f"/api/publications/{pid}/feedback",
                json={"rating": 2, "adventure_id": first["id"]})
    people("Davi")
    davi = _play(client, pid, 1)
    client.post(f"/api/publications/{pid}/feedback",
                json={"rating": 4, "adventure_id": davi["id"]})

    people(TEST_AUTH_USER)
    with db.session() as conn:
        db.update_scenario(conn, scenario["id"], description="cais novo")
    assert _publish(client, scenario["id"])["latest_version"] == 2

    people("Mira")
    second = _play(client, pid, 2)
    # Nota nova da mesma jogadora: vale a mais recente no geral, e uma por versão.
    client.post(f"/api/publications/{pid}/feedback",
                json={"rating": 5, "adventure_id": second["id"]})
    with db.session() as conn:
        db.insert_action(conn, second["id"], 1, "do", "> You abre a porta")
        db.insert_action(conn, second["id"], 2, "continue", "A porta range.")
        sim = json.loads(conn.execute("SELECT sim_state FROM adventures WHERE id=?",
                                      (second["id"],)).fetchone()[0] or "{}")
        from app.sim import ending
        assert ending.finish(sim, ending.RESULTS[0])
        conn.execute("UPDATE adventures SET sim_state=? WHERE id=?",
                     (json.dumps(sim), second["id"]))

    summary = client.get(f"/api/publications/{pid}/feedback").json()["summary"]
    assert summary["average"] == 4.5 and summary["count"] == 2
    assert summary["versions"] == [
        {"version": 2, "average": 5.0, "count": 1},
        {"version": 1, "average": 3.0, "count": 2},
    ]
    detail = client.get(f"/api/publications/{pid}").json()
    assert detail["rating_avg"] == 4.5 and detail["rating_count"] == 2
    assert detail["played"] is True
    listed = client.get("/api/publications").json()[0]
    assert listed["rating_avg"] == 4.5 and listed["rating_count"] == 2

    assert client.get(f"/api/publications/{pid}/analytics").status_code == 403
    people(TEST_AUTH_USER)
    stats = client.get(f"/api/publications/{pid}/analytics")
    assert stats.status_code == 200, stats.text
    data = stats.json()
    assert data["plays"] == 3 and data["players"] == 2
    assert data["turns"] == 2 and data["completed"] == 1
    assert data["completion"] == round(1 / 3, 3)
    by_version = {row["version"]: row for row in data["versions"]}
    assert by_version[2]["plays"] == 1 and by_version[2]["completion"] == 1.0
    assert by_version[2]["rating_avg"] == 5.0
    assert by_version[1]["plays"] == 2 and by_version[1]["rating_count"] == 2


# ------------------------------------------------- 5 e 6. perfil, seguir, avisos
def test_profile_follow_and_following_feed(client, people):
    shown = _publish(client, _scenario("Vitrine")["id"])
    client.patch(f"/api/publications/{shown['id']}", json={"pinned": True})
    hidden = _publish(client, _scenario("Rascunho")["id"], visibility="private")

    mine = client.get(f"/api/users/{TEST_AUTH_USER}/profile").json()
    assert mine["is_me"] is True
    assert {item["id"] for item in mine["publications"]} == {shown["id"], hidden["id"]}

    people("Mira")
    profile = client.get(f"/api/users/{TEST_AUTH_USER}/profile")
    assert profile.status_code == 200, profile.text
    body = profile.json()
    assert [item["id"] for item in body["publications"]] == [shown["id"]]
    assert [item["id"] for item in body["pinned"]] == [shown["id"]]
    assert body["following"] is False and body["followers"] == 0
    assert client.get("/api/users/ninguem/profile").status_code == 404

    followed = client.put(f"/api/users/{TEST_AUTH_USER}/follow")
    assert followed.json() == {"author": TEST_AUTH_USER, "following": True, "followers": 1}
    client.put(f"/api/users/{TEST_AUTH_USER}/follow")  # repetir não duplica nem avisa de novo
    assert client.put("/api/users/Mira/follow").json()["error"]["code"] == "invalid_follow"
    assert client.get("/api/users/me/following").json() == {"authors": [TEST_AUTH_USER]}
    assert _ids(client.get("/api/publications?following=true")) == [shown["id"]]
    assert client.get(f"/api/publications/{shown['id']}").json()["following"] is True

    people(TEST_AUTH_USER)
    notes = client.get("/api/notifications").json()
    assert [(item["kind"], item["payload"]) for item in notes["items"]] == [
        ("follow", {"by": "Mira"})]

    people("Mira")
    assert client.delete(f"/api/users/{TEST_AUTH_USER}/follow").json()["following"] is False
    assert _ids(client.get("/api/publications?following=true")) == []


def test_notifications_for_new_version_and_remix(client, people):
    scenario = _scenario()
    pid = _publish(client, scenario["id"])["id"]
    people("Mira")
    client.put(f"/api/publications/{pid}/bookmark")
    people("Davi")
    _play(client, pid)
    client.post(f"/api/publications/{pid}/remix")

    people(TEST_AUTH_USER)
    remix = client.get("/api/notifications").json()
    assert remix["unread"] == 1
    assert remix["items"][0]["kind"] == "remix"
    assert remix["items"][0]["payload"]["by"] == "Davi"
    with db.session() as conn:
        db.update_scenario(conn, scenario["id"], description="versão dois")
    assert _publish(client, scenario["id"])["latest_version"] == 2
    # Publicar de novo o mesmo conteúdo não avisa ninguém.
    _publish(client, scenario["id"])
    assert client.get("/api/notifications").json()["unread"] == 1  # o autor não avisa a si

    for name in ("Mira", "Davi"):  # quem salvou e quem joga
        people(name)
        notes = client.get("/api/notifications").json()
        assert notes["unread"] == 1, name
        item = notes["items"][0]
        assert item["kind"] == "new_version"
        assert item["payload"] == {"publication_id": pid, "title": "Porto Velho",
                                   "version": 2, "by": TEST_AUTH_USER}
        assert item["read_at"] is None

    marked = client.post("/api/notifications/read", json={"ids": [item["id"]]})
    assert marked.json() == {"marked": 1, "unread": 0}
    assert client.get("/api/notifications").json()["items"][0]["read_at"]
    # Aviso de outra conta não é marcado por quem não é o dono dele.
    people("Mira")
    other = client.get("/api/notifications").json()["items"][0]["id"]
    people("Davi")
    assert client.post("/api/notifications/read", json={"ids": [other]}).json()["marked"] == 0
    people("Mira")
    assert client.post("/api/notifications/read").json() == {"marked": 1, "unread": 0}


def test_private_new_version_notifies_nobody(client, people):
    scenario = _scenario()
    pid = _publish(client, scenario["id"])["id"]
    people("Mira")
    client.put(f"/api/publications/{pid}/bookmark")
    people(TEST_AUTH_USER)
    client.patch(f"/api/publications/{pid}", json={"visibility": "private"})
    with db.session() as conn:
        db.update_scenario(conn, scenario["id"], description="segredo")
    _publish(client, scenario["id"])
    people("Mira")
    assert client.get("/api/notifications").json() == {"unread": 0, "items": []}


# ------------------------------------------------------- 8. preferências
def test_prefs_are_per_user_merged_and_sanitised(client, people):
    assert client.get("/api/users/me/prefs").json() == {"prefs": {}, "updated_at": None}
    saved = client.put("/api/users/me/prefs", json={"prefs": {
        "theme": "parchment",
        "reader": {"fontSize": 21, "fontFamily": "sans", "lineHeight": "weird",
                   "columnWidth": "wide", "dyslexic": True, "junk": {"nested": 1}},
        "token": "should-not-be-stored",
    }})
    assert saved.status_code == 200, saved.text
    assert saved.json()["prefs"] == {
        "theme": "parchment",
        "reader": {"fontSize": 21, "fontFamily": "sans", "columnWidth": "wide", "dyslexic": True},
    }
    # Outro aparelho manda só o tema: a leitura gravada continua.
    merged = client.put("/api/users/me/prefs", json={"prefs": {"theme": "oled"}}).json()["prefs"]
    assert merged["theme"] == "oled"
    assert merged["reader"]["fontSize"] == 21
    assert client.put("/api/users/me/prefs",
                      json={"prefs": {"theme": "neon"}}).json()["prefs"]["theme"] == "oled"

    people("Mira")
    assert client.get("/api/users/me/prefs").json()["prefs"] == {}
