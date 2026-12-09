import httpx
import pytest

from app import catalog_sources as src


@pytest.mark.parametrize("url", [
    "file:///home/page", "https://localhost/nota", "https://127.0.0.1/",
    "https://[::1]/", "https://user@site.com/noticia", "https://site.com:8443/",
    "https://user:senha@site.com/", "javascript:alert(1)",
])
def test_only_public_https_links_can_be_stored(url):
    assert not src.public_url(url)


def test_public_article_before_search_and_social_links_without_claims(monkeypatch):
    monkeypatch.setattr(src, "_public_addresses", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(src.web_search, "search_web", lambda *a, **kw: [])
    destinations = []
    def read(request):
        destinations.append(request.headers["host"])
        if request.headers["host"] == "cultura.example.com":
            assert request.url.host == "93.184.216.34"
            assert request.extensions["sni_hostname"] == "cultura.example.com"
            return httpx.Response(200, headers={"Content-Type":"text/html; charset=UTF-8"},
                                  content=b"<title>Palco</title><article><p>Uma entrevista.</p></article>")
        if request.headers["host"] == "www.instagram.com":
            # Perfil público servido apenas como casca de login: nada atribuível.
            return httpx.Response(200, headers={"Content-Type":"text/html; charset=UTF-8"},
                                  content=b"<title>Instagram</title><meta property='og:description' "
                                          b"content='See Instagram photos and videos from artista (@artista)'>"
                                          b"<form><input type='password'></form>")
        return httpx.Response(200, json={"type":"disambiguation"})
    refs = ["https://cultura.example.com/entrevista", "https://www.instagram.com/artista/",
            "https://cultura.example.com/entrevista#sobre"]
    hits = src.collect("Atriz", refs, public_figure=True, transport=httpx.MockTransport(read))
    assert [r["status"] for r in hits] == ["read", "link_only"]
    assert hits[0]["snippet"] == "Uma entrevista."
    assert hits[1]["snippet"] == "" and hits[1]["title"] == "www.instagram.com"
    assert destinations == ["cultura.example.com", "www.instagram.com", "pt.wikipedia.org"]


def test_mixed_dns_and_redirect_back_to_private_network(monkeypatch):
    monkeypatch.setattr(src.socket, "getaddrinfo", lambda *a, **k: [
        (0, 0, 0, "", ("93.184.216.34", 443)), (0, 0, 0, "", ("127.0.0.1", 443))])
    assert not src._public_addresses("noticias.example.com")
    monkeypatch.setattr(src, "_public_addresses", lambda host: ["93.184.216.34"])
    visited = []
    def redirect(req):
        visited.append(req.url)
        return httpx.Response(302, headers={"Location":"https://127.0.0.1/private"})
    [hit] = src.collect("Mara", ["https://noticias.example.com/r"], public_figure=False,
                        transport=httpx.MockTransport(redirect))
    assert hit["status"] == "unavailable" and not hit["snippet"]
    assert len(visited) == 1


def test_explicit_photo_recognized_and_sanitized(monkeypatch):
    import io
    from PIL import Image

    monkeypatch.setattr(src, "_public_addresses", lambda host: ["93.184.216.34"])
    buf = io.BytesIO()
    Image.new("RGB", (32, 40), "blue").save(buf, format="PNG")
    url = "https://retratos.example.com/referencia"
    photo = httpx.MockTransport(lambda req: httpx.Response(
        200, headers={"Content-Type": "image/png"}, content=buf.getvalue()))
    [found] = src.collect("NPC", [url], public_figure=False, transport=photo)
    assert found["status"] == "image_link"
    out, ext = src.reference_photo(url, transport=photo)
    assert ext == ".jpg" and Image.open(io.BytesIO(out)).size == (32, 40)
    broken = httpx.MockTransport(lambda req: httpx.Response(
        200, headers={"Content-Type": "image/jpeg"}, content=b"not a photo"))
    assert src.reference_photo(url, transport=broken) is None


def test_public_profile_metadata_is_read_without_auth(monkeypatch):
    monkeypatch.setattr(src, "_public_addresses", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(src.web_search, "search_web", lambda *a, **kw: [])
    seen = []

    def read(request):
        seen.append(request)
        return httpx.Response(200, headers={"Content-Type": "text/html; charset=UTF-8"}, content=(
            b"<html><head><title>Mara Ateli\xc3\xaa | Pinterest</title>"
            b"<meta property='og:title' content='Mara Ateli\xc3\xaa'>"
            b"<meta property='og:description' "
            b"content='Figurinos de \xc3\xa9poca, bordado livre e moda hist\xc3\xb3rica.'>"
            b"</head><body></body></html>"))

    [hit] = src.collect("Mara", ["https://br.pinterest.com/maraatelie/"], public_figure=False,
                        transport=httpx.MockTransport(read))
    assert hit["status"] == "read"
    assert hit["title"] == "Mara Ateliê"
    assert hit["snippet"] == "Figurinos de época, bordado livre e moda histórica."
    [request] = seen
    assert request.headers["host"] == "br.pinterest.com"
    assert request.url.host == "93.184.216.34"
    assert "authorization" not in request.headers and "cookie" not in request.headers


def test_login_and_generic_profiles_stay_link_only(monkeypatch):
    monkeypatch.setattr(src, "_public_addresses", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(src.web_search, "search_web", lambda *a, **kw: [])

    def read(request):
        host = request.headers["host"]
        if host == "www.instagram.com":
            body = (b"<html><head><title>Instagram</title>"
                    b"<meta property='og:description' content='1.234 seguidores, 56 seguindo, 78 publica\xc3\xa7\xc3\xb5es"
                    b" - See Instagram photos and videos from Mara (@mara)'>"
                    b"</head><body><form><input type='password'></form></body></html>")
        elif host == "www.facebook.com":
            body = (b"<html><head><title>Facebook</title>"
                    b"<meta property='og:description' content='Log in or sign up to view this profile.'>"
                    b"</head><body><form><input type='password'></form></body></html>")
        else:
            body = (b"<html><head><title>Pinterest</title>"
                    b"<meta name='description' content='Discover recipes, home ideas, style inspiration.'>"
                    b"</head></html>")
        return httpx.Response(200, headers={"Content-Type": "text/html; charset=UTF-8"}, content=body)

    refs = ["https://www.instagram.com/mara/", "https://www.facebook.com/maraoficial/",
            "https://www.pinterest.com/mara/"]
    hits = src.collect("Mara", refs, public_figure=False, transport=httpx.MockTransport(read))
    assert [hit["status"] for hit in hits] == ["link_only", "link_only", "link_only"]
    for hit in hits:
        assert hit["snippet"] == ""
        assert hit["title"] == httpx.URL(hit["url"]).host


def test_profile_redirected_to_login_is_link_only(monkeypatch):
    monkeypatch.setattr(src, "_public_addresses", lambda host: ["93.184.216.34"])
    monkeypatch.setattr(src.web_search, "search_web", lambda *a, **kw: [])
    visited = []

    def read(request):
        visited.append((request.headers["host"], request.url.path))
        if request.url.path == "/maraoficial":
            return httpx.Response(302, headers={"Location": "https://www.facebook.com/login/?next=%2Fmaraoficial"})
        return httpx.Response(200, headers={"Content-Type": "text/html; charset=UTF-8"}, content=(
            b"<html><head><title>Log in to Facebook</title>"
            b"<meta property='og:description' content='Log in to continue.'></head></html>"))

    [hit] = src.collect("Mara", ["https://www.facebook.com/maraoficial"], public_figure=False,
                        transport=httpx.MockTransport(read))
    assert hit["status"] == "link_only" and hit["snippet"] == ""
    assert [path for _, path in visited] == ["/maraoficial"]


def test_video_reference_is_link_only_without_reading_pixels(monkeypatch):
    def unexpected(host):
        raise AssertionError(f"vídeo não deveria resolver DNS: {host}")
    monkeypatch.setattr(src, "_public_addresses", unexpected)
    monkeypatch.setattr(src.web_search, "search_web", lambda *a, **kw: [])
    transport = httpx.MockTransport(lambda request: pytest.fail("vídeo não deveria ser buscado"))
    [hit] = src.collect("Mara", ["https://www.youtube.com/watch?v=abc123"], public_figure=False,
                        transport=transport)
    assert hit["status"] == "link_only" and hit["snippet"] == "" and hit["title"] == "www.youtube.com"


def test_social_profile_pixels_are_never_downloaded(monkeypatch):
    def unexpected(host):
        raise AssertionError(f"foto de perfil social não deveria ser buscada: {host}")
    monkeypatch.setattr(src, "_public_addresses", unexpected)
    transport = httpx.MockTransport(lambda request: pytest.fail("nenhuma requisição era esperada"))
    assert src.reference_photo("https://www.instagram.com/mara/", transport=transport) is None


@pytest.mark.parametrize("count", ["61M Followers", "300K followers", "2,5 milhões de seguidores"])
def test_abbreviated_social_counts_do_not_unlock_personal_references(count):
    html = f'<meta property="og:description" content="{count}, See Instagram photos and videos from Lia (@lia)">'
    assert src._profile_meta(html.encode(), "www.instagram.com") == ("", "")
