"""Busca e gêneros em cima da listagem pública de mundos do Voyage."""

from __future__ import annotations

import json

import httpx
import pytest

from app import voyage_catalog, voyage_index

ORIGIN = "https://voyage.io"


def _world(slug: str, title: str, description: str, rating: str = "Teen") -> dict:
    return {"title": title, "description": description, "rating": rating,
            "url": f"{ORIGIN}/world/{slug}/{slug}"}


PAGES = {
    1: [
        _world("a1", "Ashes of the Dragon Kingdom", "A fantasy realm where mages and knights go to war for their saints."),
        _world("a2", "Neon Saints", "Cyberpunk heists in a megacorp city.", "Everyone"),
        _world("a3", "...", ""),
    ],
    2: [
        _world("b1", "Station Kepler", "A space station mystery with an android detective."),
        _world("b2", "Regency Hearts", "London, 1816. A romance of courtship and intrigue.", "Everyone"),
        _world("b3", "Dragão do Sertão", "Um vaqueiro e um dragão."),
        _world("b4", "Quiet Pond", "You watch ripples."),
    ],
}


@pytest.fixture()
def listing(tmp_db, monkeypatch):
    """Listagem falsa de duas páginas; nada vai à rede."""
    voyage_index._mem.clear()
    calls: list[int] = []

    def read_page(page: int, kind: str = "worlds") -> dict:
        assert kind == "worlds"
        calls.append(page)
        return {"worlds": PAGES[page], "next": page + 1 in PAGES}

    monkeypatch.setattr(voyage_catalog, "read_page", read_page)
    monkeypatch.setattr(voyage_index, "ensure_fresh", lambda **kwargs: None)
    yield calls
    voyage_index._mem.clear()


def _titles(result: dict) -> list[str]:
    return [row["title"] for row in result["worlds"]]


def test_genres_come_from_title_and_synopsis():
    assert voyage_index.genres_of("Ashes of the Dragon Kingdom", "mages go to war") == ["fantasia", "guerra"]
    assert "historico" in voyage_index.genres_of("Regency Hearts", "London, 1816.")
    # "roman" não casa dentro de "romance", nem "war" dentro de "warrior".
    assert voyage_index.genres_of("A romance", "of a warrior") == ["romance"]
    assert voyage_index.genres_of("Quiet Pond", "You watch ripples.") == ["outros"]


def test_build_reads_every_page_and_search_filters(listing):
    assert voyage_index.build(pause=0) == 7
    assert listing == [1, 2]

    everything = voyage_index.search()
    # Sem sinopse fica de fora até pedirem.
    assert everything["total"] == 6 and everything["index"]["count"] == 7
    assert voyage_index.search(described=False)["total"] == 7

    # Texto: sem acento e sem caixa, título pesa mais que sinopse.
    assert _titles(voyage_index.search(q="dragao")) == ["Dragão do Sertão"]
    assert _titles(voyage_index.search(q="DRAGON war")) == ["Ashes of the Dragon Kingdom"]
    assert _titles(voyage_index.search(q="saints")) == ["Neon Saints", "Ashes of the Dragon Kingdom"]
    assert _titles(voyage_index.search(q="saints", sort="title")) == ["Ashes of the Dragon Kingdom", "Neon Saints"]
    assert _titles(voyage_index.search(q="mystery")) == ["Station Kepler"]

    by_genre = voyage_index.search(genre="romance")
    assert _titles(by_genre) == ["Regency Hearts"]
    assert by_genre["worlds"][0]["id"] == "b2"
    assert set(by_genre["worlds"][0]) == {"id", "title", "description", "rating", "url", "genres"}
    assert _titles(voyage_index.search(rating="everyone")) == ["Neon Saints", "Regency Hearts"]
    assert _titles(voyage_index.search(genre="outros")) == ["Dragão do Sertão", "Quiet Pond"]


def test_facets_count_what_each_filter_would_show(listing):
    voyage_index.build(pause=0)
    result = voyage_index.search(rating="Everyone")
    counts = {row["id"]: row["count"] for row in result["genres"]}
    assert counts["cyberpunk"] == 1 and counts["romance"] == 1 and "fantasia" not in counts
    assert result["genres_total"] == 2
    # A contagem por classificação segue o gênero escolhido, não a classificação.
    ratings = {row["id"]: row["count"] for row in voyage_index.search(genre="misterio", rating="Teen")["ratings"]}
    assert ratings == {"Everyone": 1, "Teen": 1}


def test_pages_are_clamped(listing):
    voyage_index.build(pause=0)
    first = voyage_index.search(per_page=4)
    assert (first["page"], first["pages"], len(first["worlds"])) == (1, 2, 4)
    last = voyage_index.search(per_page=4, page=99)
    assert (last["page"], len(last["worlds"])) == (2, 2)


def test_index_survives_a_restart_and_a_failed_refresh(listing, monkeypatch):
    voyage_index.build(pause=0)
    saved = json.loads(voyage_index._path().read_text(encoding="utf-8"))
    assert len(saved["worlds"]) == 7 and set(saved["worlds"][0]) == {"title", "description", "rating", "url"}

    voyage_index._mem.clear()  # processo novo: só o arquivo

    def broken(page: int, kind: str = "worlds") -> dict:
        raise httpx.ConnectError("fora do ar")

    monkeypatch.setattr(voyage_catalog, "read_page", broken)
    assert voyage_index.search(q="kepler")["total"] == 1
    assert voyage_index.build(pause=0) == 0
    after = voyage_index.search()
    assert after["total"] == 6 and after["index"]["error"] and not after["index"]["refreshing"]


def test_first_read_that_stops_halfway_still_shows_what_came(listing, monkeypatch):
    def half(page: int, kind: str = "worlds") -> dict:
        if page == 2:
            raise httpx.ReadTimeout("lento")
        return {"worlds": PAGES[1], "next": True}

    monkeypatch.setattr(voyage_catalog, "read_page", half)
    assert voyage_index.build(pause=0) == 0
    result = voyage_index.search()
    assert result["total"] == 2 and result["index"]["updated_at"] is None
    assert not voyage_index._path().exists()


def test_search_route(client, listing):
    voyage_index.build(pause=0)
    body = client.get("/api/publications/voyage/search", params={"q": "neon", "genre": "cyberpunk"}).json()
    assert [row["title"] for row in body["worlds"]] == ["Neon Saints"]
    assert body["index"]["count"] == 7
    assert client.get("/api/publications/voyage/search", params={"per_page": 500}).status_code == 422
    assert client.post("/api/publications/voyage/refresh").status_code == 202


def test_listing_page_is_parsed(monkeypatch):
    html = (
        '<main><article><h2><a href="/world/StH-vvrYLBHh/1001-nights"> 1001 Nights</a></h2>'
        '<p>Explore a vast desert.</p><p class="rating">Teen</p>'
        '<p class="atlas"><a href="/catalog/atlas/StH-vvrYLBHh">World introduction</a></p></article>'
        '<article><h2><a href="https://evil.example/x">Fora</a></h2></article></main>'
        '<a href="/catalog/worlds/page/3">Next</a>'
    )
    monkeypatch.setattr(httpx, "get", lambda url, **kwargs: httpx.Response(
        200, text=html, request=httpx.Request("GET", url)))
    page = voyage_catalog.read_page(2)
    assert page == {"next": True, "worlds": [{
        "title": "1001 Nights", "description": "Explore a vast desert.", "rating": "Teen",
        "url": "https://voyage.io/world/StH-vvrYLBHh/1001-nights"}]}
