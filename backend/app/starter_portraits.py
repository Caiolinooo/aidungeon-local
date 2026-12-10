"""Rostos ilustrados dos NPCs principais dos mundos originais.

Os WebP em `starter_worlds/retratos/` foram pintados no ComfyUI local com
os prompts abaixo (`tools/starter_portraits.py generate`). Ao criar uma
aventura de um mundo original, cada NPC ainda igual à ficha do JSON recebe
uma cópia PNG desse rosto no armazenamento da própria aventura, como retrato
comum: elenco, cena e replay mostram a arte antes de qualquer geração.

Nunca troca o que o jogador já tem: card com retrato ou âncora, card de
jogador, ficha com foto de referência, nome ou texto editados, ou aventura
de outro mundo com um homônimo ficam como estão.
"""

from __future__ import annotations

import io
import logging
from functools import lru_cache
from pathlib import Path

from app import db

log = logging.getLogger("aidungeon.starter_portraits")

HERE = Path(__file__).resolve().parent / "starter_worlds" / "retratos"
PROVIDER = "starter"

_STYLE = (
    "Painted character portrait illustration for a dark narrative adventure game, "
    "head and shoulders, three-quarter view, one single person, expressive detailed face, "
    "visible painterly brushwork, cinematic rim light, muted moody palette, "
    "softly blurred background, fully clothed, no text, no letters, no watermark, no frame."
)

# A IA da estação não tem corpo: busto e roupa no estilo comum criavam uma pessoa.
_MACHINE_STYLE = (
    "Painted science fiction illustration for a dark narrative adventure game, close-up of a "
    "huge holographic face projected in the air, made of light, transparent, scan lines, glow, "
    "visible painterly brushwork, muted moody palette, no human body, no text, no letters, no frame."
)
_STYLES = {"mae": _MACHINE_STYLE}

# (mundo, NPC) -> (arquivo, prompt). Só personagens fictícios dos JSONs.
PORTRAITS: dict[tuple[str, str], tuple[str, str]] = {
    ("Cinzas de Varra", "Capitã Morwen"): ("capita-morwen", (
        "Captain Morwen, weary woman in her forties who commands the Ash Guard of a walled "
        "low-fantasy city, short cropped dark hair streaked with gray, hard tired eyes, thin scar, "
        "dented iron gorget over soot-stained dark leather armor, a leather plague-style guard mask "
        "hanging at her neck, left forearm tightly wrapped in a stained bandage under the sleeve, "
        "stern protective distrustful expression, cold gray ash drifting in the air, "
        "black city walls and dim oil lamps behind her.")),
    ("Cinzas de Varra", "Irmã Odete"): ("irma-odete", (
        "Sister Odete, calm middle-aged healer nun of a monastery built around a deep well, "
        "plain undyed wool habit and gray veil, sleeves rolled up, small copper pendant shaped like "
        "a bucket, serene firm gaze that hides secrets, faint lines of fatigue, holding a clay cup "
        "of water, low stone cloister arches and candlelight behind her, fine ash in the air.")),
    ("Cinzas de Varra", "Tibério Fole"): ("tiberio-fole", (
        "Tibério Fole, plump smiling merchant of lanterns and secrets in a cold tavern, "
        "round ruddy face, oiled thin mustache, small greedy darting eyes, nervous sweat, "
        "fur-trimmed faded velvet coat with many pockets, rings on his fingers, holding a small "
        "brass lantern close to his face, friendly but cowardly look, unlit fireplace and dim "
        "tavern shelves of lanterns behind him.")),
    ("Estação Hélio-9", "MÃE"): ("mae", (
        "MÃE, the artificial intelligence of an orbital mining station: a giant serene feminine "
        "face drawn only in glowing cyan and white light lines, floating disembodied in the dark "
        "above a server console, the face fades into light particles below the chin, polite "
        "unreadable smile, blank luminous eyes, cold dark server room with blinking racks and "
        "frost, eerie calm.")),
    ("Estação Hélio-9", "Dra. Yuna Ferraz"): ("dra-yuna-ferraz", (
        "Dr. Yuna Ferraz, exhausted chief biologist of a deep space mining station, woman in her "
        "late thirties, black hair in a messy bun, dark circles under guilty brilliant eyes, "
        "bandage on her temple, worn white lab coat over a gray station jumpsuit with a mission "
        "patch, ID badge, sterile infirmary with a glowing medical pod behind her, harsh cold light.")),
    ("Estação Hélio-9", "Cabo Dinis"): ("cabo-dinis", (
        "Corporal Dinis, young station security officer, shaved head, stubble, wide paranoid eyes, "
        "sweat on his brow, bulky dented security vest over a navy station jumpsuit, headset, "
        "gripping a compact rifle held close to his chest, tense impulsive loyal expression, "
        "narrow metal corridor with flickering amber warning light behind him.")),
    ("O Sertão das Sete Luas", "Coronel Aristeu Lobo"): ("coronel-aristeu-lobo", (
        "Colonel Aristeu Lobo, powerful old landowner of the Brazilian backlands, sixties, heavy "
        "jowls, thick gray mustache, warm smile with cold eyes, white linen suit and wide straw hat, "
        "religious medals and a small strange bone amulet around his neck, sitting in a hammock on "
        "the porch of a whitewashed farmhouse, coffee pot, harsh golden dusk light, dry caatinga.")),
    ("O Sertão das Sete Luas", "Maria Faca"): ("maria-faca", (
        "Maria Faca, charismatic woman leader of a cangaço outlaw band, thirties, sun-darkened skin, "
        "long black braid, fierce just and merciless eyes, half-moon leather cangaceiro hat decorated "
        "with brass stars and coins, crossed leather cartridge belts, a long peixeira knife at her "
        "shoulder, dusty rocky canyon and a low campfire behind her under several pale moons.")),
    ("O Sertão das Sete Luas", "Beata Conceição"): ("beata-conceicao", (
        "Beata Conceição, very old gentle healer and prayer woman of a small backlands chapel, deeply "
        "wrinkled kind face, knowing enigmatic eyes, black lace veil over white hair, simple dark "
        "dress, wooden rosary and a sprig of rue in her hands, many lit votive candles glowing "
        "behind her in a dim whitewashed chapel.")),
}


def prompt_for(world: str, title: str) -> str:
    slug, text = PORTRAITS[(world, title)]
    return f"{text} {_STYLES.get(slug, _STYLE)}"


def file_for(world: str, title: str) -> Path:
    return HERE / f"{PORTRAITS[(world, title)][0]}.webp"


@lru_cache(maxsize=1)
def _originals() -> dict[tuple[str, str], str]:
    from app import starter_worlds
    out: dict[tuple[str, str], str] = {}
    for entry in starter_worlds.load_all():
        world = entry["scenario"]["title"]
        for card in entry["scenario"].get("story_cards") or []:
            if card.get("type") == "character" and (world, card["title"]) in PORTRAITS:
                out[(world, card["title"])] = " ".join(str(card.get("entry") or "").split())
    return out


def _world_titles(conn, adventure: dict) -> set[str]:
    """Título do mundo de origem: publicação e/ou cenário da aventura."""
    titles: set[str] = set()
    pub = adventure.get("publication_id")
    if pub:
        row = conn.execute("SELECT title FROM publications WHERE id=? AND kind='scenario'",
                           (pub,)).fetchone()
        if row:
            titles.add(str(row["title"]))
    if adventure.get("scenario_id"):
        scenario = db.get_scenario(conn, adventure["scenario_id"])
        if scenario:
            titles.add(str(scenario.get("title") or ""))
    return titles


def _match(card: dict, worlds: set[str]) -> tuple[str, str] | None:
    if card.get("type") != "character" or card.get("player_username"):
        return None
    if card.get("portrait_image_id") or card.get("portrait_anchor_id"):
        return None
    title = str(card.get("title") or "")
    entry = " ".join(str(card.get("entry") or "").split())
    for world in worlds:
        key = (world, title)
        if _originals().get(key) == entry and entry:
            return key
    return None


def _customized(card: dict) -> bool:
    from app import likeness
    try:
        return bool(likeness.has_reference_image(card) or likeness.is_real_person(card)
                    or likeness.uses_personal_references(card))
    except Exception:  # ficha estranha: melhor não mexer
        return True


def _install(conn, adventure_id: str, card: dict, key: tuple[str, str]) -> dict | None:
    from PIL import Image
    from app import image_client
    source = file_for(*key)
    if not source.is_file():
        return None
    cfg = image_client.effective_settings(conn)
    image_id = db.new_id()
    directory = db.REPO_ROOT / cfg["storage_dir"] / adventure_id
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{image_id}.png"
    with Image.open(source) as im:
        width, height = im.size
        buf = io.BytesIO()
        im.convert("RGB").save(buf, format="PNG", optimize=True)
    target.write_bytes(buf.getvalue())
    try:
        stored = target.relative_to(db.REPO_ROOT).as_posix()
    except ValueError:
        stored = str(target)
    # Só grava se o card ainda está sem rosto (outra requisição pode ter chegado antes).
    cur = conn.execute(
        "UPDATE story_cards SET portrait_image_id=?, portrait_anchor_id=?, updated_at=?"
        " WHERE id=? AND adventure_id=? AND COALESCE(portrait_image_id, '')=''"
        " AND COALESCE(portrait_anchor_id, '')=''",
        (image_id, image_id, db.utcnow(), card["id"], adventure_id),
    )
    if cur.rowcount != 1:
        target.unlink(missing_ok=True)
        return None
    return db.insert_image(
        conn, adventure_id=adventure_id, action_seq=-1, file_path=stored,
        prompt=prompt_for(*key), provider=PROVIDER, width=width, height=height,
        image_id=image_id, kind="portrait", ref_id=card["id"],
    )


def attach_card(conn, adventure_id: str, card: dict, *, adventure: dict | None = None) -> bool:
    """Dá o rosto original a um NPC intocado de mundo original. True se gravou."""
    if not card or card.get("type") != "character" or not any(
            card.get("title") == title for _world, title in PORTRAITS):
        return False
    adventure = adventure or db.get_adventure(conn, adventure_id)
    if not adventure:
        return False
    key = _match(card, _world_titles(conn, adventure))
    if key is None or _customized(card):
        return False
    try:
        return _install(conn, adventure_id, card, key) is not None
    except Exception as exc:  # arte é bônus: nunca derruba criação ou fila
        log.warning("starter_portraits: %s/%s sem rosto original: %s", adventure_id, card.get("id"), exc)
        return False


def attach_adventure(conn, adventure_id: str) -> int:
    adventure = db.get_adventure(conn, adventure_id)
    if not adventure or not _world_titles(conn, adventure) & {w for w, _ in PORTRAITS}:
        return 0
    return sum(attach_card(conn, adventure_id, card, adventure=adventure)
               for card in db.list_cards(conn, adventure_id))


def backfill(conn) -> int:
    """Aventuras já existentes de mundos originais (ferramenta, não a cada request)."""
    total = 0
    for row in conn.execute("SELECT id FROM adventures").fetchall():
        total += attach_adventure(conn, row["id"])
    return total
