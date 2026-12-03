"""Read a single public Voyage listing page (worlds or mods) on demand."""
import re
from threading import BoundedSemaphore

import httpx
from bs4 import BeautifulSoup

_SETUP_SLOTS = BoundedSemaphore(2)

ORIGIN = "https://voyage.io"


def read_page(page: int, kind: str = "worlds") -> dict:
    """Uma página da listagem pública: `kind` é "worlds" ou "mods"."""
    item = {"worlds": "world", "mods": "mod"}[kind]
    response = httpx.get(f"{ORIGIN}/catalog/{kind}/page/{page}", timeout=8)
    response.raise_for_status()
    doc = BeautifulSoup(response.text, "html.parser")
    worlds = []
    for article in doc.select("article"):
        link = article.select_one("h2 a[href]")
        if not link or not re.fullmatch(rf"/{item}/[\w-]+/[^/?#\s]+", link["href"]):
            continue
        description = article.select_one("p:not([class])")
        rating = article.select_one(".rating")
        worlds.append({
            "title": link.get_text(" ", strip=True),
            "description": description.get_text(" ", strip=True) if description else "",
            "rating": rating.get_text(strip=True) if rating else "",
            "url": ORIGIN + link["href"],
        })
    if not worlds:
        raise ValueError("Página sem itens reconhecíveis.")
    return {"worlds": worlds, "next": bool(doc.select_one(
        f'a[href="/catalog/{kind}/page/{page + 1}"]'
    ))}


def read_setup(world_id: str) -> dict:
    """Read the public setup choices in a fresh guest session, stopping before Ready."""
    import shutil
    from playwright.sync_api import Error, sync_playwright
    from urllib.parse import urlsplit
    from app.errors import GameError

    chrome = shutil.which("google-chrome") or shutil.which("chromium")
    if not chrome:
        raise GameError(503, "browser_missing", "Instale Chrome ou Chromium no servidor para ler a criação pública.")
    atlas = httpx.get(f"{ORIGIN}/catalog/atlas/{world_id}", timeout=10)
    atlas.raise_for_status()
    page = BeautifulSoup(atlas.text, "html.parser")
    href = next((link["href"] for link in page.select("main a[href]")
                 if re.fullmatch(rf"/world/{re.escape(world_id)}/[\w%-]+/play", urlsplit(link["href"]).path)
                 and not urlsplit(link["href"]).netloc and not urlsplit(link["href"]).scheme), None)
    if not href:
        raise GameError(422, "setup_unavailable", "Este mundo não oferece uma entrada pública no Atlas.")
    if not _SETUP_SLOTS.acquire(blocking=False):
        raise GameError(429, "setup_busy", "Outra consulta está em andamento. Tente novamente em instantes.")
    try:
        with sync_playwright() as engine:
            browser = engine.chromium.launch(executable_path=chrome, chromium_sandbox=True)
            tab = browser.new_page(locale="en-US")
            tab.set_default_timeout(18000)
            tab.goto(ORIGIN + href, wait_until="domcontentloaded")
            modes = _visible_options(tab, "Game Settings", {"very easy", "easy", "medium", "hard", "very hard"})
            tab.get_by_role("button", name="Next: Story", exact=True).click()
            starts = _visible_options(tab, "Story Start")
            tab.get_by_role("button", name="Next: Character", exact=True).click()
            heroes = _visible_options(tab, "Character")
            return {"starts": starts, "heroes": heroes, "modes": modes}
    except Error as exc:
        raise GameError(502, "setup_unavailable", "O Voyage não apresentou as etapas de criação esperadas.") from exc
    finally:
        _SETUP_SLOTS.release()


def _visible_options(tab, heading, allowed=None):
    # The previous step stays mounted while the new panel slides into view.
    panel = tab.get_by_role("heading", name=heading, exact=True).locator("..")
    buttons = panel.get_by_role("button")
    buttons.first.wait_for()
    rows = buttons.all_inner_texts()
    options = []
    for raw in rows:
        lines = [s.strip() for s in raw.splitlines() if s.strip() and not s.strip().startswith("w_")]
        if not lines or lines[0] in ("Write Your Own", "Custom"):
            continue
        if allowed is not None and lines[0].lower() not in allowed:
            continue
        options.append({"name": lines[0][:200], "description": "\n".join(lines[1:])[:4000]})
    return options
