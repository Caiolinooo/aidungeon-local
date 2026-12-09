"""Referências públicas do catálogo. O conteúdo lido entra como material citado do NPC."""

from __future__ import annotations

import io
import ipaddress
import re
import socket
import time
from datetime import datetime, timezone
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup
from PIL import Image, ImageOps

from app import web_search


_MAX_BYTES = 384 * 1024
_MAX_SOURCES = 12
_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
_IMAGE_BYTES = 8 * 1024 * 1024
_AGENT = "AIDungeonLocal/1.0 (character reference research; https://github.com/Caiolinooo/aidungeon-local)"
# Perfis públicos: só metadados abertos, sem login e sem perseguir outros perfis.
_SOCIAL = ("instagram.com", "facebook.com", "fb.com", "fb.me", "pinterest.com", "pin.it",
           "pinterest.com.br", "threads.net", "threads.com", "x.com", "twitter.com",
           "tiktok.com", "linkedin.com", "tumblr.com", "vk.com", "snapchat.com")
# Vídeo exige assistir aos pixels; como referência fica link_only.
_VIDEO = ("youtube.com", "youtu.be", "vimeo.com", "dailymotion.com", "twitch.tv")
_SHELL = re.compile(
    r"^(?:see (?:instagram )?photos and videos|see more of|log ?in|sign ?in|sign ?up|"
    r"entrar|criar (?:uma )?conta|cadastr\w*|descubra|discover (?:recipes|ideas|style|creators)|"
    r"explore|follow .+ on (?:instagram|facebook|pinterest)|the latest .+ from)\b", re.I)
_STATS = re.compile(
    r"\b[\d.,]+\s*(?:milh[õo]es|milh[aã]o|millions?|mil|mi|[kmb])?\s*(?:de\s+)?"
    r"(?:followers?|following|posts?|pins|seguidores?|seguindo|publica[çc][õo]es)\b[^\w]*", re.I)
_BRAND = re.compile(
    r"\s*[|•·-]\s*(?:Instagram|Facebook|Pinterest|Threads|TikTok|LinkedIn|Tumblr|X|Twitter)"
    r"(?:\s+photos and videos)?\s*$", re.I)
_BRANDS = {"instagram", "facebook", "pinterest", "threads", "tiktok", "linkedin", "tumblr",
           "x", "twitter", "snapchat", "vk"}
_LOGIN_PATH = re.compile(r"/(?:accounts/)?(?:login(?:\.php)?|signin|signup|checkpoint|challenge|authwall)(?:/|$)", re.I)


def public_url(value: str) -> str:
    """Somente HTTPS público, sem credenciais. A conexão confere e fixa o IP depois."""
    try:
        raw = str(value).strip()
        if len(raw) > 2048 or re.search(r"[\s\\\x00-\x1f]", raw):
            return ""
        url = urlsplit(raw)
        host = (url.hostname or "").lower().rstrip(".").encode("idna").decode()
        if (url.scheme != "https" or not host or url.username is not None
                or url.password is not None or url.port not in (None, 443)):
            return ""
        try:
            addr = ipaddress.ip_address(host)
            if not addr.is_global or addr.is_multicast:
                return ""
            authority = f"[{addr}]" if addr.version == 6 else str(addr)
        except ValueError:
            if "." not in host or not re.fullmatch(r"[a-z0-9.-]+", host):
                return ""
            if host.endswith((".local", ".localhost", ".internal", ".test", ".onion")):
                return ""
            authority = host
        return urlunsplit(("https", authority, url.path or "/", url.query, ""))
    except (ValueError, UnicodeError):
        return ""


def _public_addresses(host: str) -> list[str]:
    found = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(rec[4][0] for rec in found))
    if any(not ipaddress.ip_address(ip).is_global or ipaddress.ip_address(ip).is_multicast
           for ip in addresses):
        return []
    return sorted(addresses, key=lambda ip: ":" in ip)


def _social(host: str) -> bool:
    return any(host == site or host.endswith("." + site) for site in _SOCIAL)


def _video(host: str) -> bool:
    return any(host == site or host.endswith("." + site) for site in _VIDEO)


def _short(value: str, size: int) -> str:
    return " ".join(value.split())[:size]


def _article(content: bytes) -> tuple[str, str]:
    soup = BeautifulSoup(content, "html.parser")
    metadata = soup.find("meta", property="og:title")
    title = str(metadata.get("content") or "") if metadata else ""
    if not title and soup.title:
        title = soup.title.get_text(" ", strip=True)
    article = soup.find("article") or soup.find("main")
    paragraphs = article.find_all("p", limit=16) if article else []
    snippet = " ".join(p.get_text(" ", strip=True) for p in paragraphs)
    if not snippet:
        desc = soup.find("meta", property="og:description") or soup.find("meta", attrs={"name": "description"})
        snippet = str(desc.get("content") or "") if desc else ""
    return _short(title, 160), _short(snippet, 1000)


def _profile_meta(content: bytes, host: str) -> tuple[str, str]:
    """Metadados que o perfil entrega sem autenticação. Casca de login não é conteúdo.

    Redes sociais só expõem título/descrição públicos; o corpo da página costuma
    trazer a parede de login e não é lido. Quando sobra só o texto genérico da
    rede, a referência continua link_only e nada é atribuído à pessoa.
    """
    soup = BeautifulSoup(content, "html.parser")

    def meta(*keys):
        for key in keys:
            tag = soup.find("meta", property=key) or soup.find("meta", attrs={"name": key})
            if tag and tag.get("content"):
                return str(tag["content"])
        return ""

    title = meta("og:title", "twitter:title") or (soup.title.get_text(" ", strip=True) if soup.title else "")
    title = _short(_BRAND.sub("", _short(title, 200)).strip(), 160)
    if _SHELL.match(title) or title.casefold() in _BRANDS:
        return "", ""
    snippet = _STATS.sub(" ", meta("og:description", "twitter:description", "description"))
    snippet = _short(snippet, 1200).lstrip(" -–—.,;:·|")
    if (len(snippet) < 4 or snippet.casefold().strip(" .") in _BRANDS
            or _SHELL.match(snippet)):
        return "", ""
    return title or host, _short(snippet, 1000)


def _fetch(url: str, *, image: bool, transport=None) -> tuple[str, bytes] | None:
    """Lê HTML ou uma foto explicitamente indicada, mantendo cada redirecionamento público."""
    deadline = time.monotonic() + 12
    original = urlsplit(url)
    try:
        for _ in range(4):
            parts = urlsplit(url)
            host = parts.hostname
            if _video(host) or (_social(host) and _LOGIN_PATH.search(parts.path)):
                return None
            if url != original.geturl() and (_social(original.hostname) or _social(host)):
                alias = {"pin.it": ("pinterest.com", "pinterest.com.br"), "fb.me": ("facebook.com",)}.get(original.hostname)
                if alias and not any(host == domain or host.endswith("." + domain) for domain in alias):
                    return None
                if not alias and (host.removeprefix("www.") != original.hostname.removeprefix("www.")
                                  or parts.path.rstrip("/") != original.path.rstrip("/")):
                    return None
            if image and _social(host):
                return None
            addresses = _public_addresses(host)
            if not addresses:
                break
            # Fixar o destino evita uma segunda resolução entre validação e conexão.
            # Um cliente por hop mantém Host, certificado TLS e pool vinculados ao domínio certo.
            endpoint = httpx.URL(url).copy_with(host=addresses[0])
            headers = {"Host": host, "User-Agent": _AGENT, "Accept": "text/html,image/jpeg,image/png,image/webp", "Accept-Encoding": "identity"}
            with httpx.Client(trust_env=False, timeout=6, transport=transport) as client:
                with client.stream("GET", endpoint, headers=headers, extensions={"sni_hostname": host}) as response:
                    if response.is_redirect:
                        url = public_url(urljoin(url, response.headers.get("location", "")))
                        if not url:
                            break
                        continue
                    if not response.is_success or response.headers.get("content-encoding", "identity").lower() != "identity":
                        break
                    mime = response.headers.get("content-type", "").partition(";")[0].strip().lower()
                    if mime in _IMAGE_TYPES:
                        if not image:
                            return mime, b""
                        limit = _IMAGE_BYTES
                    elif mime in ("text/html", "application/xhtml+xml") and not image:
                        limit = _MAX_BYTES
                    else:
                        break
                    buf = bytearray()
                    for block in response.iter_bytes():
                        buf.extend(block[:limit + 1 - len(buf)])
                        if len(buf) > limit or time.monotonic() >= deadline:
                            if image:
                                return None
                            break
                    return mime, bytes(buf)
    except (OSError, httpx.HTTPError, ValueError):
        return None
    return None


def _reference(value: str, transport=None) -> dict | None:
    original = public_url(value)
    if not original:
        return None
    host = urlsplit(original).hostname
    result = {"url": original, "title": host, "snippet": "", "source": "user",
              "status": "link_only", "checked_at": datetime.now(timezone.utc).isoformat()}
    if _video(host):
        return result
    if _social(host):
        fetched = _fetch(original, image=False, transport=transport)
        if not fetched:
            return result
        mime, content = fetched
        if mime in _IMAGE_TYPES:
            return result
        title, snippet = _profile_meta(content, host)
        if snippet:
            result.update(title=title or host, snippet=snippet, status="read")
        return result
    fetched = _fetch(original, image=False, transport=transport)
    result["status"] = "unavailable"
    if fetched:
        mime, content = fetched
        if mime in _IMAGE_TYPES:
            result["status"] = "image_link"
        else:
            title, snippet = _article(content)
            if snippet:
                result.update(title=title or host, snippet=snippet, status="read")
    return result


def reference_photo(url: str, transport=None) -> tuple[bytes, str] | None:
    """Decodifica uma foto de referência pública e descarta os metadados do arquivo."""
    clean = public_url(url)
    fetched = _fetch(clean, image=True, transport=transport) if clean else None
    if not fetched:
        return None
    try:
        with Image.open(io.BytesIO(fetched[1]), formats=("JPEG", "PNG", "WEBP")) as source:
            if source.width * source.height > 16_000_000:
                return None
            source.thumbnail((2048, 2048))
            photo = ImageOps.exif_transpose(source).convert("RGB")
            out = io.BytesIO()
            photo.save(out, format="JPEG", quality=90)
            return out.getvalue(), ".jpg"
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def collect(name: str, references: list[str], *, public_figure: bool, transport=None) -> list[dict]:
    sources = []
    seen = set()
    for link in references:
        url = public_url(link)
        if not url or url in seen:
            continue
        seen.add(url)
        ref = _reference(url, transport)
        if ref:
            sources.append(ref)
        if len(sources) >= _MAX_SOURCES:
            break
    if not public_figure:
        return sources
    # O título exato em português ajuda quando a busca devolve homônimos ou
    # fica indisponível. Desambiguações nunca entram como evidência.
    try:
        with httpx.Client(transport=transport, trust_env=False, timeout=6,
                          headers={"User-Agent": _AGENT, "Accept": "application/json"}) as client:
            resp = client.get("https://pt.wikipedia.org/api/rest_v1/page/summary/" + quote(name.replace(" ", "_"), safe=""))
            if resp.is_success:
                page = resp.json()
                url = public_url(page.get("content_urls", {}).get("desktop", {}).get("page", ""))
                if (page.get("type") == "standard" and url and url not in seen and page.get("extract")
                        and urlsplit(url).hostname == "pt.wikipedia.org"):
                    sources.append({"title": _short(str(page["title"]), 160), "url": url,
                                    "snippet": _short(str(page["extract"]), 1000),
                                    "source": "wikipedia", "status": "read"})
                    seen.add(url)
    except (ValueError, KeyError, TypeError, AttributeError, httpx.HTTPError):
        pass
    for hit in web_search.search_web(name, language="pt", max_results=4, transport=transport):
        url = public_url(hit.get("url", ""))
        if url and url not in seen and hit.get("snippet") and not _social(urlsplit(url).hostname):
            sources.append({"title": _short(str(hit.get("title") or urlsplit(url).hostname), 160),
                            "url": url, "snippet": _short(str(hit["snippet"]), 1000),
                            "source": hit.get("source") or "web", "status": "search_excerpt"})
            seen.add(url)
    return sources
