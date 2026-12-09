"""Identificação local seguida de verificação da biografia no catálogo."""

import json
from urllib.parse import quote

import httpx
import pytest

from app import catalog_identity as identity, db


@pytest.fixture(autouse=True)
def local_model(tmp_db):
    with db.session() as conn:
        db.set_setting(conn, "llm.base_url", json.dumps("http://127.0.0.1:1234/v1"))
        db.set_setting(conn, "llm.model_alias", '"llm-local"')


def proposal(name, kind, *, candidate="", clue="", trait="", work="", invention=""):
    return dict(name=name, kind=kind, candidate=candidate, clue=clue, trait=trait,
                work=work, invention=invention)


def article(title, extract, *, kind="standard", lang="pt"):
    slug = quote(title.replace(" ", "_"), safe="()")
    return {"title": title, "extract": extract, "type": kind,
            "content_urls": {"desktop": {"page": f"https://{lang}.wikipedia.org/wiki/{slug}"}}}


def servers(first, *, pages=None, search=None, verify=None):
    """Exercita o cliente do catálogo, a descoberta de slots e a API da Wikipédia."""
    def respond(request):
        path = request.url.path
        if request.url.host == "127.0.0.1":
            if path.endswith("/props"):
                return httpx.Response(200, json={"total_slots": 3})
            if path.endswith("/models"):
                return httpx.Response(200, json={"data": [{"id": "llm-local"}]})
            assert path.endswith("/chat/completions")
            data = json.loads(request.content)
            prompt = json.loads(data["messages"][-1]["content"])
            if "pages" in prompt:
                assert verify is not None
                result = verify(prompt) if callable(verify) else verify
            else:
                result = first
            if isinstance(result, Exception):
                raise result
            reply = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
            return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})
        assert request.url.host in {"pt.wikipedia.org", "en.wikipedia.org"}
        assert pages is not None, "Uma identidade particular ou incerta não deve gerar busca externa."
        if path == "/w/api.php":
            titles = search(request.url.params["srsearch"]) if search else []
            return httpx.Response(200, json={"query": {"search": [{"title": t} for t in titles]}})
        lang = request.url.host[:2]
        title = path.rsplit("/", 1)[-1].replace("_", " ")
        page = pages.get((lang, title))
        if isinstance(page, Exception):
            raise page
        return httpx.Response(200, json=page) if page else httpx.Response(404)
    return httpx.MockTransport(respond)


@pytest.mark.parametrize("prompt", ["crie a cantora Anita do Brasil", "Crie a cantora Anita do Brasil.",
                                    "CRIE A CANTORA ANITA DO BRASIL!"])
def test_vague_spelling_with_brazilian_singer_context(prompt):
    bio = "Larissa de Macedo Machado, conhecida como Anitta, é uma cantora brasileira."
    other = "Anita é uma cantora austríaca."
    pages = {("pt", "Anitta"): article("Anitta", bio),
             ("pt", "Anita (cantora)"): article("Anita (cantora)", other)}

    def search(query):
        assert "anita" in query.casefold() and "cantora" in query
        return ["Anita (cantora)", "Anitta"]

    def choose(payload):
        assert payload["pedido"] == prompt
        options = {p["title"]: p["passages"] for p in payload["pages"]}
        assert options.keys() == {"Anitta", "Anita (cantora)"}
        assert options["Anita (cantora)"][0]["text"] == other
        evidence = next(p for p in options["Anitta"] if p["text"] == bio)
        return {"evidence_id": str(evidence["id"])}

    api = servers(proposal("Anita", "public", candidate="Anita", clue="cantora Anita do Brasil"),
                  pages=pages, search=search, verify=choose)
    result = identity.resolve("", prompt, transport=api)
    assert result == {"name": "Anitta", "kind": "public", "description_supplied": False,
                      "wiki_title": "Anitta", "evidence_url": "https://pt.wikipedia.org/wiki/Anitta",
                      "evidence_excerpt": bio}


@pytest.mark.parametrize(("name", "bio"), [
    ("Marie Curie", "Marie Curie foi física e química."),
    ("Pelé", "Edson Arantes do Nascimento, mais conhecido como Pelé, foi um futebolista brasileiro."),
    ("Frida Kahlo", "Frida Kahlo foi uma pintora mexicana.")])
def test_various_public_figures_by_name_only(name, bio):
    page = article(name, bio)
    api = servers(proposal(name, "public", candidate=name), pages={("pt", name): page},
                  verify={"evidence_id": 1})
    result = identity.resolve(name, "", transport=api)
    assert (result["kind"], result["wiki_title"], result["description_supplied"]) == ("public", name, False)
    assert result["evidence_url"] == page["content_urls"]["desktop"]["page"]


@pytest.mark.parametrize(("hint", "subject", "brief", "response", "kind", "described"), [
    ("auto", "", "Crie minha amiga Taylor Swift", proposal("Taylor Swift", "public"), "private", False),
    ("auto", "Lia", "Minha vizinha, tem olhos verdes", proposal("Lia", "private", trait="olhos verdes"), "private", True),
    ("private", "Rita Lee", "É cantora brasileira", proposal("Rita Lee", "public"), "private", False),
    ("fictional", "Rita Lee", "Usa boina vermelha", proposal("Rita Lee", "public", trait="boina vermelha"), "fictional", True),
    ("auto", "", "Quero Hermione Granger", proposal("Hermione Granger", "fictional", work="Harry Potter"), "fictional", False),
    ("auto", "", "Invente uma elfa tímida", proposal("", "fictional", trait="tímida", invention="Invente"), "fictional", True),
    ("auto", "", "Crie João Silva", proposal("João Silva", "fictional", invention="Crie João Silva"), "unknown", False),
    ("auto", "Alex", "Crie uma ficha e pesquise a aparência dele", proposal("Alex", "unknown"), "unknown", False),
    ("auto", "Ana", "É de Recife", proposal("Ana", "unknown", trait="tímida"), "unknown", False),
    ("auto", "Lia", "Responde perguntas com outras perguntas",
     proposal("Lia", "unknown", trait="Responde perguntas com outras perguntas"), "unknown", True),
])
def test_local_character_and_supplied_description(hint, subject, brief, response, kind, described):
    result = identity.resolve(subject, brief, hint=hint, transport=servers(response))
    assert result == {"kind": kind, "name": response["name"], "wiki_title": "", "evidence_url": "",
                      "description_supplied": described}


def test_uncorrected_subject_is_preserved_on_ambiguity_or_wrong_context():
    bio = "João Silva é um economista português."
    page = article("João Silva", bio)
    api = servers(proposal("João Silva", "public", candidate="João Silva", clue="nadador"),
                  pages={("pt", "João Silva"): page}, verify={"evidence_id": 0})
    result = identity.resolve("João Silva", "O nadador da seleção", hint="public", transport=api)
    assert result["kind"] == "unknown" and result["name"] == "João Silva" and not result["evidence_url"]


def test_two_people_matching_the_same_name_and_job_remain_ambiguous():
    pages = {("pt", title): article(title, f"{title} é uma cantora.")
             for title in ("Lia Lima", "Lia Silva")}

    def compare(payload):
        assert {p["title"] for p in payload["pages"]} == {"Lia Lima", "Lia Silva"}
        second = next(p for p in payload["pages"] if p["title"] == "Lia Silva")
        return {"evidence_id": second["passages"][0]["id"]}

    api = servers(proposal("Lia", "public", clue="cantora"), pages=pages,
                  search=lambda _: ["Lia Lima", "Lia Silva"], verify=compare)
    result = identity.resolve("Lia", "A cantora", transport=api)
    assert result["kind"] == "unknown" and result["evidence_url"] == ""


def test_direct_guess_does_not_hide_other_matching_biographies():
    pages = {("pt", "Lia"): article("Lia (cantora de pop)", "Lia é cantora."),
             ("en", "Lia (cantora de jazz)"): article("Lia (cantora de jazz)", "Lia é cantora.", lang="en")}
    api = servers(proposal("Lia", "public", clue="cantora"), pages=pages,
                  search=lambda _: ["Lia (cantora de jazz)"], verify={"evidence_id": 1})
    assert identity.resolve("Lia", "A cantora", transport=api)["kind"] == "unknown"


@pytest.mark.parametrize("other,expected", [("Q42", "public"), ("Q43", "unknown")])
def test_interlanguage_pages_need_the_same_identity(other, expected):
    pages = {("pt", "Lia"): {**article("Lia", "Lia é cantora."), "wikibase_item": "Q42"},
             ("en", "Lia"): {**article("Lia", "Lia is a singer.", lang="en"), "wikibase_item": other}}
    api = servers(proposal("Lia", "public"), pages=pages, verify={"evidence_id": 1})
    assert identity.resolve("Lia", "", transport=api)["kind"] == expected


def test_chosen_wikipedia_description_is_included_in_stored_excerpt():
    page = article("Zora", "Zora lançou seu primeiro disco em 2007.")
    page["description"] = "cantora argentina"
    api = servers(proposal("Zora", "public", clue="cantora"), pages={("pt", "Zora"): page},
                  verify={"evidence_id": "1"})
    result = identity.resolve("Zora", "A cantora da Argentina", transport=api)
    assert result["evidence_excerpt"] == "cantora argentina. Zora lançou seu primeiro disco em 2007."


def test_unqualified_ambiguous_name_and_first_name_expansion_require_a_clue():
    entry = article("Alex", "Alex pode referir-se a várias pessoas.", kind="disambiguation")
    real = article("Alex", "Alex was a politician.", lang="en")
    api = servers(proposal("Alex", "public", candidate="Alex"), pages={("pt", "Alex"): entry, ("en", "Alex"): real})
    assert identity.resolve("Alex", "", transport=api)["kind"] == "unknown"
    api = servers(proposal("Alex", "public", candidate="Alex Morgan"))
    assert identity.resolve("Alex", "", transport=api)["kind"] == "unknown"


@pytest.mark.parametrize("page", [
    article("Alex", "Alex is a fictional character."),
    article("Alex", "", lang="en"),
    {"title": "Alex", "extract": "Alex foi uma escritora.", "content_urls": {"desktop": {"page": "https://example.org/wiki/Alex"}}},
    {"title": "Alex", "extract": "Alex foi uma escritora.", "content_urls": {"desktop": {"page": "https://pt.wikipedia.org/wiki/Outro"}}},
    {"title": "Alex", "extract": "Alex foi uma escritora.", "content_urls": {"desktop": "Resposta incompleta"}},
    httpx.ConnectError("Wikipedia offline")])
def test_no_evidence_from_fiction_noncanonical_url_or_network_failure(page):
    api = servers(proposal("Alex", "public"), pages={("pt", "Alex"): page})
    result = identity.resolve("Alex", "", hint="public", transport=api)
    assert result["kind"] == "unknown" and not result["wiki_title"] and not result["evidence_url"]


@pytest.mark.parametrize("bad", ["texto livre", "[]", {}, httpx.ConnectError("offline")])
def test_unavailable_local_model_never_falls_back_to_search(bad):
    result = identity.resolve("Taylor Swift", "", hint="public", transport=servers(bad))
    assert result["kind"] == "unknown" and result["name"] == "Taylor Swift"
    result = identity.resolve("Taylor Swift", "minha amiga", transport=servers(bad))
    assert result["kind"] == "private" and not result["evidence_url"]


@pytest.mark.parametrize("index", [0, None, -1, 2, True, 1.1, "foi uma atriz francesa"])
def test_verifier_must_reference_a_supplied_passage(index):
    api = servers(proposal("Anitta", "public"), pages={("pt", "Anitta"): article("Anitta", "Anitta é cantora.")},
                  verify={"evidence_id": index})
    result = identity.resolve("Anitta", "", transport=api)
    assert result["kind"] == "unknown" and not result["wiki_title"]


def test_minor_marker_is_available_before_preparation():
    from datetime import date

    text = f"Zora (born {date.today().year - 14}) is a British actress."
    page = article("Zora", text, lang="en")
    api = servers(proposal("Zora", "public", clue="atriz"),
                  pages={("en", "Zora"): page}, verify={"evidence_id": 1})
    result = identity.resolve("Zora", "A atriz", transport=api)
    assert result["kind"] == "public" and result["minor"] is True


def test_negated_relationship_allows_identification():
    text = "Anitta é uma cantora brasileira."
    api = servers(proposal("Anitta", "public", clue="cantora brasileira"),
                  pages={("pt", "Anitta"): article("Anitta", text)},
                  verify={"evidence_id": 1})
    result = identity.resolve("Anitta", "Não é minha amiga, é a cantora brasileira.", transport=api)
    assert result["kind"] == "public"


@pytest.mark.parametrize("nation,expected", [("austríaca","public"), ("brasileira","unknown")])
def test_artist_biographies_compare_country_and_detect_multiple_matches(nation, expected):
    pages = {("pt", "Anita (artista)"): {**article("Anita (artista)", "Anita é uma intérprete."),
                                       "description": "cantora " + nation},
             ("pt", "Anitta"): {**article("Anitta", "Anitta é uma intérprete."),
                                "description": "cantora brasileira"}}
    api = servers(AssertionError("Esse pedido pode ser verificado sem chamar o modelo."),
                  pages=pages, search=lambda _: ["Anita (artista)", "Anitta"])
    result = identity.resolve("", "Crie a cantora Anita do Brasil.", transport=api)
    assert result["kind"] == expected
    assert bool(result["evidence_url"]) == (expected == "public")


def test_relation_and_literal_appearance_survive_bad_model_parsing():
    api = servers("conteúdo inválido")
    known = identity.resolve("Crie minha amiga Anitta", "Ela tem olhos verdes.", transport=api)
    assert (known["name"], known["kind"], known["description_supplied"]) == ("Anitta", "private", True)
