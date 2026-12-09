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
        return httpx.Response(200, json={"type":"disambiguation"})
    refs = ["https://cultura.example.com/entrevista", "https://www.instagram.com/artista/",
            "https://cultura.example.com/entrevista#sobre"]
    hits = src.collect("Atriz", refs, public_figure=True, transport=httpx.MockTransport(read))
    assert [r["status"] for r in hits] == ["read", "link_only"]
    assert hits[0]["snippet"] == "Uma entrevista."
    assert hits[1]["snippet"] == ""
    assert destinations == ["cultura.example.com", "pt.wikipedia.org"]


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
