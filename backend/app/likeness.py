"""Ficha de pessoa real (contrato C8) e o guardrail do que pode ser pintado.

O bloqueio é só para menores: menor nunca entra em nudez ou sexo, e não
ganha foto de referência nem retrato. Pessoa real adulta pode ser pintada,
inclusive em cena explícita, quando o usuário marcou o card assim.

A imagem principal da Wikipedia (REST page/summary) vai para data/references
com a URL e a licença. Upload manual tem prioridade sobre esse download.
Uma foto de NPC fictício fica em sheet["reference"] e não marca pessoa real.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import re
import time
import urllib.parse
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable

import httpx
from PIL import Image

from app import db, llm_client, npc_assets
from app.errors import GameError
from app.image_plan import FaceRef

log = logging.getLogger("aidungeon.likeness")

CODE_MINOR = "minor"
MSG_MINOR = "Não gero nudez nem sexo com menor."
# Retrato de pessoa real vindo da Wikipedia, sempre a partir da foto.
# Abaixo da âncora fictícia (0.35): 0.45 já é denoise alto demais para o rosto
# da foto sobreviver a outro enquadramento.
REFERENCE_DENOISE = 0.25
# Foto enviada pelo usuário. 0.15 segura o rosto; 0.30 já troca a pessoa.
VISUAL_REFERENCE_DENOISE = 0.15
MAX_REFERENCES = 6
# Elenco de uma cena. Abaixo do teto de dez imagens do FineView.
CAST_REFERENCE_LIMIT = 4
PORTRAIT_WAIT = "Aguarde os retratos dos personagens para montar a cena"
MAX_IMAGE_BYTES = 8 * 1024 * 1024

_USER_AGENT = "AIDungeonLocal/1.0 (character reference research; https://github.com/Caiolinooo/aidungeon-local)"

_PT_MARK = re.compile(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]")
_EXPLICIT_STRIP = re.compile(
    r"(?i)\b(?:naked|nude|nudes|topless|bottomless|undressed|undressing|"
    r"uncensored|sex|sexual|fuck(?:ing)?|fod(?:er|o|e|endo|a)|orgasm|penis|"
    r"vagina|nipples?|genitals?|buttocks?|anus|intercourse|nua|nuas|nus|"
    r"pelad[oa]s?|despid[oa]s?)\b|clothes off|do not restore outfits"
)
_FICTIONAL = re.compile(
    r"(?i)\b(?:fictional|fictitious|fictício|ficticio|personagem fictício|"
    r"anime character|comic character|mythological)\b"
)
_BORN = re.compile(
    r"(?i)(?:born|nascimento|nascid[oa]|\bn\.)\D{0,48}((?:1[5-9]|20)\d{2})"
)
_DIED = re.compile(
    r"(?i)(?:died|morte|falecid[oa]|\bm\.)\D{0,48}((?:1[5-9]|20)\d{2})"
)
_AGE = re.compile(r"(?i)\b(\d{1,2})\s*[- ]years?[- ]old\b")
_IMAGE_EXT = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


@dataclass
class FrameDecision:
    cast: list[dict]
    allow_explicit: bool
    refusal: str | None = None
    message: str = ""


@dataclass
class WikiPage:
    title: str
    extract: str
    description: str
    image_url: str
    thumb_url: str
    page_url: str
    fictional: bool
    minor: bool
    disambiguation: bool
    wikibase_item: str = ""

    @property
    def is_real_adult(self) -> bool:
        return not self.fictional and not self.minor and not self.disambiguation and bool(self.title)


def sheet_of(card: dict) -> dict:
    return npc_assets.parse_sheet(card.get("sheet") or "")


def likeness_of(card: dict) -> dict:
    raw = sheet_of(card).get("likeness")
    return raw if isinstance(raw, dict) else {}


def is_real_person(card: dict) -> bool:
    if card.get("type") not in (None, "", "character"):
        return False
    return sheet_of(card).get("real_person") is True


def uses_personal_references(card: dict) -> bool:
    return sheet_of(card).get("catalog_identity_kind") in ("private", "unknown")


def is_minor(card: dict) -> bool:
    sheet = sheet_of(card)
    if sheet.get("minor") is True:
        return True
    try:
        age = sheet.get("age")
        if age is not None and int(age) < 18:
            return True
    except (TypeError, ValueError):
        return False
    return False


def display_name(card: dict) -> str:
    name = " ".join(str(sheet_of(card).get("real_name") or "").split())
    if name:
        return name
    return " ".join(str(card.get("title") or "").split()) or "the person"


def story_name(card: dict) -> str:
    """Nome que a narração e a contagem da cena usam.

    O título da Wikipedia ("Iza (cantora)", "Bia Arantes") no mesmo prompt
    que o card ("IZA", "Bia Mare") faz o modelo pintar outra pessoa.
    """
    title = " ".join(str(card.get("title") or "").split())
    return title or display_name(card)


def decide_frame(cast: list[dict], *, explicit: bool) -> FrameDecision:
    """Quem pode ficar no quadro e se a pintura pode ser explícita.

    Menor em cena explícita recusa o quadro inteiro. Pessoa real adulta fica.
    """
    minors = [card for card in cast if is_minor(card)]
    if explicit and minors:
        return FrameDecision([], False, CODE_MINOR, MSG_MINOR)
    return FrameDecision(list(cast), bool(explicit), None, "")


def strip_explicit(text: str) -> str:
    """Tira nudez e sexo de um prompt que não pode ser explícito."""
    cleaned = _EXPLICIT_STRIP.sub(" ", text or "")
    cleaned = re.sub(r"\s+([,.;])", r"\1", cleaned)
    cleaned = re.sub(r"(?:\s*,\s*){2,}", ", ", cleaned)
    return " ".join(cleaned.split()).strip(" ,.;")


def english_bits(text: str, limit: int = 220) -> str:
    """Primeira frase em inglês. Um nome acentuado (Júnior) não apaga o resto.

    Frase em português, com acento espalhado, não entra no CLIP.
    """
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    sentence = re.split(r"(?<=[.!?])\s+", flat)[0]
    words = sentence.split()
    if not words:
        return ""
    accented = sum(1 for word in words if _PT_MARK.search(word))
    if accented / len(words) > 0.25:
        return ""
    kept = [word for word in words if not _PT_MARK.search(word)]
    sentence = " ".join(kept)
    if not sentence or _PT_MARK.search(sentence):
        return ""
    return sentence[:limit].rstrip(" ,;:")


def english_descriptor(card: dict) -> str:
    like = likeness_of(card)
    desc = english_bits(str(like.get("descriptor") or ""))
    if desc:
        return desc
    return english_bits(str(sheet_of(card).get("appearance") or ""))


def opening_clause(cards: list[dict], *, explicit: bool = False) -> str:
    """Nome e aparência na frente, mais os traços lidos da referência.

    O texto livre do card não descreve cabelo, olhos ou rosto de quem tem foto:
    descrição concorrente fazia o SD trocar a pessoa. Os traços do `look_lock`
    (lidos da própria foto, ou da âncora sem foto) vêm depois, para todo
    mundo: no See de três pessoas a Renata perdia os óculos sem eles. Roupa
    de cena ou nudez nunca mexe nesses traços.
    """
    # Quem tem look perde a descrição livre do card: os traços lidos da
    # referência mandam e cabem no limite de 420 caracteres do See, que antes
    # cortava justamente os óculos da Renata (descrição longa do Ladrão na
    # frente). Mais de uma pessoa: versão curta dos traços.
    looked = {str(card.get("id")) for card in cards if _has_look(card)}
    clause = _opening_clause(cards, explicit=explicit, name_only=looked)
    # Uma pessoa: âncora de identidade com o sorriso; várias: o mínimo de cada.
    # Na cena comum a roupa do momento e as marcas visíveis vão na linha da
    # própria pessoa: numa frase à parte o vestido da Marina foi pintado na
    # fada e no lobo.
    looks = _look_bits(cards, level="compact" if len(cards) > 1 else "scene",
                       state=not explicit)
    if not looks:
        return clause
    return f"{clause}. {looks}" if clause else looks


def _has_look(card: dict) -> bool:
    from app import look_lock

    return (not is_minor(card) and card.get("type") in (None, "", "character")
            and bool(look_lock.identity_text(look_lock.current(card))))


def _look_bits(cards: list[dict], *, compact: bool = False, level: str = "",
               state: bool = False) -> str:
    from app import look_lock

    lines = []
    states = npc_assets.cast_state_bits(cards) if state else {}
    for card in cards:
        name = story_name(card)
        animal = npc_assets.animal_kind(card) if state else ""
        if animal and name:
            # A leitura de aparência usa a ficha de gente ("no glasses; face:
            # wolf-like face with fur…") e o modelo pintava um lobisomem.
            lines.append(f"{name}: a real {animal}, an animal with the body of a {animal}, "
                         "never a person")
            continue
        kind = npc_assets.creature_kind(card) if state else ""
        if kind and name:
            # Salamandra, dragão, sapo: a frase de espécie já diz "creature
            # body". A leitura do retrato errado ("máscara, cabelo liso,
            # torso humano") voltava em seguida e o modelo pintava uma pessoa.
            lines.append(
                f"{name}: a {kind} with the body of a {kind}, "
                "not a human face, not human hair, not a humanoid torso"
            )
            continue
        if not _has_look(card):
            now = states.get(str(card.get("id")), [])
            if now and name:
                lines.append(f"{name}: " + "; ".join(now))
            continue
        text = look_lock.identity_text(look_lock.current(card), compact=compact, level=level)
        if text and name:
            # O estado da história vai logo depois do primeiro traço (óculos
            # ou "no glasses"), colado ao nome de quem o veste: o corte por
            # traços guarda os dois e solta o resto. Na frente de tudo, a
            # Marina ficou só com a capa amarela, sem óculos nem cabelo, e a
            # pintura trocou de pessoa.
            now = states.get(str(card.get("id")), [])
            first, _, rest = text.partition("; ")
            lines.append(f"{name}: " + "; ".join(bit for bit in (first, *now, rest) if bit))
    return ". ".join(lines)


def _opening_clause(cards: list[dict], *, explicit: bool = False,
                    name_only: set[str] | frozenset = frozenset()) -> str:
    reals = [card for card in cards if is_real_person(card) and not is_minor(card)]
    others = [card for card in cards if card not in reals]
    rest = npc_assets.likeness_clause(
        [card for card in others
         if not has_reference_image(card) and str(card.get("id")) not in name_only],
        explicit=explicit,
    )
    photo_names = [
        (card.get("title") or "").strip()
        for card in others
        if has_reference_image(card) or str(card.get("id")) in name_only
    ]
    if not reals and not photo_names:
        return rest
    bits: list[str] = []
    for card in reals:
        name = story_name(card)
        if has_reference_image(card):
            bits.append(name)
            continue
        desc = english_descriptor(card)
        if not explicit:
            desc = strip_explicit(desc)
        bits.append(f"{name}: {desc}" if desc else name)
    bits.extend(name for name in photo_names if name)
    lead = "exact likeness of " + ", ".join(bits)
    if not rest:
        return lead
    prefix = "exact likeness, "
    tail = rest[len(prefix):] if rest.startswith(prefix) else rest
    return f"{lead}. {tail}"
def real_person_prefix(card: dict) -> str:
    """Abre o retrato com o nome real. Vazio se não for pessoa real adulta."""
    if not is_real_person(card) or is_minor(card):
        return ""
    desc = strip_explicit(english_descriptor(card))
    name = story_name(card)
    if desc:
        return f"exact likeness of {name}, {desc}"
    return f"exact likeness of {name}"


def face_refs_for(cards: list[dict]) -> list[FaceRef]:
    refs: list[FaceRef] = []
    for card in cards:
        if not is_real_person(card) or is_minor(card):
            continue
        path = absolute_reference(str(likeness_of(card).get("reference_image_path") or ""))
        if path is not None:
            refs.append(FaceRef(image_path=str(path)))
    return refs


def references_dir() -> Path:
    override = os.environ.get("AIDUNGEON_REFERENCES_DIR")
    if override:
        return Path(override)
    return db.REPO_ROOT / "data" / "references"


def absolute_reference(path: str) -> Path | None:
    text = " ".join((path or "").split())
    if not text:
        return None
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = db.REPO_ROOT / candidate
    try:
        resolved = candidate.resolve()
        root = references_dir().resolve()
    except OSError:
        return None
    if root not in resolved.parents and resolved != root:
        return None
    return resolved if resolved.is_file() else None


def reference_bytes(card: dict) -> bytes | None:
    path = absolute_reference(str(likeness_of(card).get("reference_image_path") or ""))
    if path is None:
        return None
    return path.read_bytes()

def has_reference_image(card: dict) -> bool:
    """Existe foto real para travar a aparência desta carta."""
    return bool(visual_reference_bytes(card) or (
        is_real_person(card) and reference_bytes(card)
    ))



def visual_reference_bytes(card: dict) -> bytes | None:
    """Primeira foto enviada pelo usuário em sheet['reference']."""
    images = visual_reference_images(card)
    return images[0] if images else None


def visual_reference_images(card: dict) -> list[bytes]:
    """Todas as fotos enviadas, na ordem de upload."""
    raw = sheet_of(card).get("reference")
    if not isinstance(raw, dict):
        return []
    paths = []
    if raw.get("image_path"):
        paths.append(raw["image_path"])
    for item in raw.get("images") or []:
        if isinstance(item, dict) and item.get("image_path"):
            paths.append(item["image_path"])
        elif isinstance(item, str):
            paths.append(item)
    found: list[bytes] = []
    seen: set[str] = set()
    for value in paths:
        path = absolute_reference(str(value))
        if path is None:
            continue
        try:
            blob = path.read_bytes()
        except OSError:
            continue
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        found.append(blob)
    return found


def reference_images(cards: list[dict]) -> list[bytes]:
    """Uma referência principal por personagem, na ordem dos cards.

    Várias fotos do mesmo NPC não viram várias unidades: isso estourava a
    VRAM e fazia a máscara de um NPC cair na posição de outro. A primeira
    foto da galeria é a referência principal; as demais ficam para variação.
    """
    seen: set[str] = set()
    found: list[bytes] = []
    for card in cards:
        if is_minor(card):
            continue
        blobs = visual_reference_images(card)
        if not blobs and is_real_person(card):
            single = reference_bytes(card)
            blobs = [single] if single else []
        if not blobs:
            continue
        blob = blobs[0]
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen:
            continue
        seen.add(digest)
        found.append(blob)
        if len(found) >= MAX_REFERENCES:
            break
    return found

def portrait_pixels(card: dict, anchor: bytes | None = None) -> list[bytes]:
    """Até duas referências, reservando um slot para a âncora canônica."""
    candidates = visual_reference_images(card)[:1 if anchor else 2]
    if not candidates and is_real_person(card):
        reference = reference_bytes(card)
        candidates = [reference] if reference else []
    if anchor:
        candidates.append(anchor)
    found: list[bytes] = []
    seen: set[str] = set()
    for blob in candidates:
        digest = hashlib.sha256(blob).hexdigest()
        if digest not in seen:
            seen.add(digest)
            found.append(blob)
    return found[:2]


def portrait_required() -> GameError:
    """Cena sem o PNG de alguém do elenco. See síncrono vira 409."""
    return GameError.conflict("portrait_required", PORTRAIT_WAIT)


def reference_image_id(card: dict) -> str:
    """Âncora canônica, ou o retrato atual quando a âncora ainda não existe.

    Vale para o protagonista (`use_for_character_creation`) como para qualquer
    NPC. Não há exceção por nome, foto solta ou embedding.
    """
    return str(card.get("portrait_anchor_id") or card.get("portrait_image_id") or "")


def cast_reference_ids(cast: list[dict]) -> tuple[list[str], list[str]]:
    """Ids de cards de personagem e imagens, na ordem, no máximo quatro.

    Localizações continuam no prompt, mas não exigem retrato nem ocupam slot de
    referência. Todo personagem sem PNG mantém posição com id vazio.
    """
    card_ids: list[str] = []
    image_ids: list[str] = []
    for card in cast:
        if card.get("type") != "character":
            continue
        card_ids.append(str(card.get("id") or ""))
        image_ids.append(reference_image_id(card))
        if len(card_ids) >= CAST_REFERENCE_LIMIT:
            break
    return card_ids, image_ids


def cast_reference_ids_for_provider(
    cast: list[dict], provider: str, *, explicit: bool = False,
) -> tuple[list[str], list[str]]:
    """ComfyUI: mestre+ficha; legado: âncora+vistas, sem repetir a frontal.

    Cena explícita usa só a âncora de cada pessoa. O mestre e a ficha são
    folhas de roupa: mesmo recortados, dois latents do mesmo rosto gastam
    slots e ainda puxam o figurino. A âncora é o retrato frontal, com o
    rosto maior e mais nítido para o recorte.
    """
    card_ids, anchor_ids = cast_reference_ids(cast)
    if explicit or provider != "comfyui":
        return card_ids, anchor_ids
    characters = [card for card in cast if card.get("type") == "character"][:CAST_REFERENCE_LIMIT]
    records: list[dict] = []
    for card, anchor_id in zip(characters, anchor_ids):
        sheet = sheet_of(card)
        reference = sheet.get("reference") if isinstance(sheet.get("reference"), dict) else {}
        turnaround = (reference.get("turnaround")
                      if isinstance(reference.get("turnaround"), dict) else {})
        master_id = str(turnaround.get("master_image_id") or "")
        design_sheet_id = str(turnaround.get("design_sheet_image_id") or "")
        raw_views = turnaround.get("view_image_ids")
        views = [
            str(image_id) for image_id in (raw_views if isinstance(raw_views, list) else [])
            if str(image_id or "").strip()
        ][:4]
        extras: list[str] = []
        if design_sheet_id:
            # Mestre+ficha já traz frente, perfis, costas e close-ups. Acrescentar
            # âncora/vistas duplica condicionamento e aumenta render e mistura.
            extras.append(design_sheet_id)
        else:
            if master_id and anchor_id and anchor_id != master_id:
                extras.append(anchor_id)
            # Legado: a vista 0 repete a frontal; perfil/costas agregam informação.
            extras.extend(views[1:])
        records.append({"primary": master_id or anchor_id, "extras": extras})
    image_ids = [record["primary"] for record in records]
    if len(records) <= 2:
        view_index = 0
        while len(image_ids) < CAST_REFERENCE_LIMIT:
            added = False
            for record in records:
                extras = record["extras"]
                if view_index >= len(extras):
                    continue
                image_ids.append(extras[view_index])
                added = True
                if len(image_ids) >= CAST_REFERENCE_LIMIT:
                    break
            if not added:
                break
            view_index += 1
    return card_ids, image_ids


def reference_hashes(blobs: list[bytes]) -> list[str]:
    """SHA-256 de cada PNG, na mesma ordem enviada ao provider."""
    return [hashlib.sha256(blob).hexdigest() for blob in blobs]


def stored_image_path(file_path: str) -> Path:
    """Path absoluto, ou relativo a `db.REPO_ROOT`.

    Relativo que escapa do repositório não é lido. Absoluto (storage de
    teste, fora do repo) continua válido.
    """
    text = str(file_path or "").strip()
    if not text:
        raise FileNotFoundError("empty image path")
    candidate = Path(text)
    try:
        if candidate.is_absolute():
            return candidate.resolve()
        root = db.REPO_ROOT.resolve()
        resolved = (root / candidate).resolve()
    except OSError as exc:
        raise FileNotFoundError(text) from exc
    if not candidate.is_absolute() and resolved != root and root not in resolved.parents:
        raise FileNotFoundError(text)
    return resolved


def read_stored_image_bytes(image: dict) -> bytes:
    """Bytes do PNG já gravado. Arquivo ausente ou path inválido falha."""
    path = stored_image_path(str((image or {}).get("file_path") or ""))
    if not path.is_file():
        raise FileNotFoundError(str(path))
    return path.read_bytes()


def load_reference_images(conn, adventure_id: str, image_ids: list[str]) -> list[bytes]:
    """PNGs das âncoras, na ordem pedida, todos da mesma aventura.

    Id desconhecido, outra aventura ou arquivo sumido levantam
    `portrait_required`. Não devolve lista parcial.
    """
    blobs: list[bytes] = []
    for image_id in image_ids:
        token = str(image_id or "").strip()
        image = db.get_image(conn, token) if token else None
        if image is None or str(image.get("adventure_id") or "") != str(adventure_id):
            raise portrait_required()
        try:
            blobs.append(read_stored_image_bytes(image))
        except OSError:
            raise portrait_required() from None
    return blobs


_FACE_MODEL_FILE = "face_detection_yunet_2023mar.onnx"
_FACE_MODEL_PATH = Path(__file__).with_name("assets") / _FACE_MODEL_FILE
_FACE_CASCADE_FILE = "haarcascade_frontalface_default.xml"
_FACE_CASCADE_PATH = Path(__file__).with_name("assets") / _FACE_CASCADE_FILE


def _face_detector():
    """YuNet DNN local. O OpenCV 5 removeu o CascadeClassifier.

    O modelo é pequeno (~230 KB) e já vem no pacote; sem ele o OpenCV 5
    não tem nenhum detector de rosto utilizável. Um detector por chamada
    evita corrida de `setInputSize` entre workers.
    """
    try:
        import cv2

        if not _FACE_MODEL_PATH.is_file():
            log.warning("likeness: %s ausente", _FACE_MODEL_PATH)
            return None
        create = getattr(cv2, "FaceDetectorYN_create", None)
        if create is None:
            factory = getattr(cv2, "FaceDetectorYN", None)
            create = getattr(factory, "create", None)
        if create is None:
            log.warning("likeness: OpenCV sem FaceDetectorYN")
            return None
        detector = create(str(_FACE_MODEL_PATH), "", (320, 320), 0.6, 0.3, 5000)
        log.debug("likeness: face detector %s", _FACE_MODEL_PATH)
        return detector
    except Exception:  # pragma: no cover - ambiente sem OpenCV
        return None


@lru_cache(maxsize=1)
def _face_cascade():
    """Haar cascade de reserva para OpenCV antigo; o 5.x não tem a classe."""
    try:
        import cv2

        classifier = getattr(cv2, "CascadeClassifier", None)
        if classifier is None:
            return None
        candidates = [_FACE_CASCADE_PATH]
        try:
            candidates.append(Path(cv2.data.haarcascades) / _FACE_CASCADE_FILE)
        except Exception:
            pass
        for path in candidates:
            if not path.is_file():
                continue
            cascade = classifier(str(path))
            if not cascade.empty():
                log.info("likeness: face cascade %s", path)
                return cascade
        return None
    except Exception:  # pragma: no cover - ambiente sem OpenCV
        return None


def _largest_face_box(image) -> tuple[int, int, int, int] | None:
    try:
        import cv2
        import numpy as np

        pixels = np.asarray(image.convert("RGB"))
        detector = _face_detector()
        if detector is not None:
            height, width = pixels.shape[:2]
            detector.setInputSize((int(width), int(height)))
            _ok, faces = detector.detect(cv2.cvtColor(pixels, cv2.COLOR_RGB2BGR))
            if faces is not None and len(faces):
                x, y, w, h = max(
                    faces, key=lambda box: float(box[2]) * float(box[3]))[:4]
                return int(x), int(y), int(w), int(h)
        cascade = _face_cascade()
        if cascade is None:
            return None
        gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
        side = max(24, min(gray.shape[:2]) // 12)
        faces = cascade.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=5, minSize=(side, side))
        if len(faces) == 0:
            return None
        x, y, w, h = max(faces, key=lambda box: int(box[2]) * int(box[3]))
        return int(x), int(y), int(w), int(h)
    except Exception:  # pragma: no cover - OpenCV falhou em runtime
        return None


def _face_only_crop(image, box: tuple[int, int, int, int]):
    """Rosto + cabelo + pescoço. Sem ombros, roupa, corpo ou fundo de estúdio."""
    x, y, w, h = box
    # Ombros e gola ficam fora: 0,45 da largura do rosto cobre o cabelo sem
    # puxar o figurino, e o corte termina no queixo/pescoço.
    left = round(x - w * 0.45)
    right = round(x + w + w * 0.45)
    top = round(y - h * 0.55)
    bottom = round(y + h)
    left = max(0, min(left, image.width - 1))
    top = max(0, min(top, image.height - 1))
    right = max(left + 1, min(right, image.width))
    bottom = max(top + 1, min(bottom, image.height))
    return image.crop((left, top, right, bottom))


def _fallback_face_crop(image):
    """Sem detector: recorte central curto, nunca a folha de corpo inteiro.

    Imagem panorâmica é folha de vistas (frente/perfil/costas). Recortar os
    42% de cima ainda levava ternos e vestidos inteiros para a cena nua; nesse
    caso a referência é descartada. Retrato ganha um recorte de rosto curto.
    """
    if image.width >= image.height * 1.6:
        return None
    height = max(1, round(image.height * 0.32))
    width = max(1, round(image.width * 0.64))
    left = max(0, (image.width - width) // 2)
    return image.crop((left, 0, left + width, height))


def portrait_face_references(blobs: list[bytes]) -> list[bytes]:
    """Rosto detectado vira a referência do retrato, já perto de 1 MP.

    A foto inteira da Bia deixa o rosto pequeno no latent e o Flux pinta
    outro cabelo. Sem detecção, a foto original segue.
    """
    found: list[bytes] = []
    for raw in blobs:
        try:
            with Image.open(io.BytesIO(raw)) as source:
                image = source.convert("RGB")
        except OSError:
            found.append(raw)
            continue
        box = _largest_face_box(image)
        if not box:
            found.append(raw)
            continue
        _x, _y, width, height = box
        # Rosto de 84 px ampliado até 1 MP inventa outra pessoa. A foto
        # inteira guarda os pixels reais.
        if min(width, height) < 180:
            found.append(raw)
            continue
        face = _face_only_crop(image, box)
        pixels = face.width * face.height
        if pixels < 900_000:
            scale = (1_000_000 / pixels) ** 0.5
            face = face.resize(
                (max(64, int(face.width * scale)), max(64, int(face.height * scale))),
                Image.Resampling.LANCZOS,
            )
        output = io.BytesIO()
        face.save(output, format="PNG")
        found.append(output.getvalue())
    return found


def identity_face_pngs(blobs: list[bytes]) -> list[bytes]:
    """Recorta rosto/cabelo; ombros, roupa e pose da referência ficam fora.

    O recorte fixo dos 42% superiores levava blusa e terno para a cena nua.
    O detector local segue o rosto; sem detecção, retrato tem recorte curto e
    folha panorâmica é descartada, em vez de vestir a cena inteira.
    """
    from PIL import Image

    found: list[bytes] = []
    for raw in blobs:
        try:
            with Image.open(io.BytesIO(raw)) as source:
                image = source.convert("RGB")
        except OSError:
            found.append(raw)
            continue
        box = _largest_face_box(image)
        face = _face_only_crop(image, box) if box else _fallback_face_crop(image)
        if face is None:
            continue
        output = io.BytesIO()
        face.save(output, format="PNG")
        found.append(output.getvalue())
    return found


def _stored_anchor_bytes(conn, card: dict) -> bytes | None:
    anchor_id = str(card.get("portrait_anchor_id") or "")
    image = db.get_image(conn, anchor_id) if anchor_id else None
    if not image:
        return None
    try:
        return read_stored_image_bytes(image)
    except OSError:
        return None


def reference_pixels(cards: list[dict], conn) -> list[bytes]:
    """Pixels por card/âncora para Qwen; cards sem retrato canônico não entram."""
    found: list[bytes] = []
    seen: set[str] = set()
    for card in cards:
        if not card.get("portrait_anchor_id") or is_minor(card):
            continue
        for blob in portrait_pixels(card, _stored_anchor_bytes(conn, card)):
            digest = hashlib.sha256(blob).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            found.append(blob)
            if len(found) >= MAX_REFERENCES:
                return found
    return found


def portrait_init(card: dict, anchor: bytes | None, *,
                  anchor_denoise: float,
                  force_reference: bool = False) -> tuple[bytes | None, float | None]:
    """Foto enviada, senão a referência de pessoa real, senão a âncora.

    `force_reference` ignora a âncora: o retrato novo sai só da foto enviada.
    Foto enviada usa o denoise rígido. Menor real não ganha retrato.
    """
    if is_real_person(card) and is_minor(card):
        raise GameError(422, CODE_MINOR, "Não gero retrato de menor.")
    visual = visual_reference_bytes(card)
    if visual:
        return visual, VISUAL_REFERENCE_DENOISE
    if force_reference:
        return None, None
    if is_real_person(card):
        ref = reference_bytes(card)
        if ref:
            return ref, REFERENCE_DENOISE
    if anchor:
        return anchor, anchor_denoise
    return None, None


def age_class(text: str, *, today: date | None = None) -> str:
    """'minor', 'adult' ou 'unknown' a partir do texto da Wikipedia."""
    blob = text or ""
    today = today or date.today()
    born = _year(_BORN, blob)
    died = _year(_DIED, blob)
    age_match = _AGE.search(blob)
    if age_match and died is None:
        return "minor" if int(age_match.group(1)) < 18 else "adult"
    if born and died:
        return "minor" if died - born < 18 else "adult"
    if born and not died:
        years = today.year - born
        return "minor" if years <= 18 else "adult"
    return "unknown"


def _year(pattern: re.Pattern[str], text: str) -> int | None:
    match = pattern.search(text or "")
    if not match:
        return None
    return int(match.group(1))


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    kwargs: dict[str, Any] = {
        "timeout": httpx.Timeout(20.0, connect=5.0),
        "headers": {"User-Agent": _USER_AGENT, "Accept": "application/json"},
        "follow_redirects": True,
        "trust_env": False,
    }
    if transport is not None:
        kwargs["transport"] = transport
    return httpx.Client(**kwargs)


def _summary_url(lang: str, title: str) -> str:
    slug = urllib.parse.quote(title.replace(" ", "_"), safe="")
    return f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{slug}"


_NON_PERSON_DESC = re.compile(
    r"(?i)\b(?:given name|male given name|female given name|name list|surname|"
    r"family name|disambiguation|list of|wikimedia disambiguation|"
    r"nome próprio|prenome|sobrenome|desambiguação|lista de)\b"
)


def _page_from_summary(data: dict) -> WikiPage | None:
    if not isinstance(data, dict):
        return None
    title = " ".join(str(data.get("title") or "").split())
    if not title:
        return None
    kind = str(data.get("type") or "")
    extract = " ".join(str(data.get("extract") or "").split())
    description = " ".join(str(data.get("description") or "").split())
    blob = f"{description}\n{extract}"
    image = ""
    thumb_url = ""
    original = data.get("originalimage")
    thumb = data.get("thumbnail")
    if isinstance(original, dict) and original.get("source"):
        image = str(original["source"])
    if isinstance(thumb, dict) and thumb.get("source"):
        thumb_url = str(thumb["source"])
    if not image:
        image = thumb_url
    content = ((data.get("content_urls") or {}).get("desktop") or {})
    page_url = str(content.get("page") or "")
    item = data.get("wikibase_item")
    is_disambig = kind == "disambiguation" or _NON_PERSON_DESC.search(description) is not None
    return WikiPage(
        title=title,
        extract=extract,
        description=description,
        image_url=image,
        thumb_url=thumb_url,
        page_url=page_url,
        fictional=_FICTIONAL.search(blob) is not None,
        minor=age_class(blob) == "minor",
        disambiguation=is_disambig,
        wikibase_item=item if isinstance(item, str) and re.fullmatch(r"Q[1-9]\d*", item) else "",
    )


def _search_titles(client: httpx.Client, lang: str, query: str, limit: int = 3) -> list[str]:
    response = client.get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={
            "action": "opensearch",
            "search": query,
            "limit": limit,
            "namespace": 0,
            "format": "json",
        },
    )
    if response.status_code != 200:
        return []
    try:
        payload = response.json()
    except ValueError:
        return []
    if not isinstance(payload, list) or len(payload) < 2 or not isinstance(payload[1], list):
        return []
    out: list[str] = []
    for item in payload[1]:
        clean = " ".join(str(item or "").split())
        if clean and clean not in out:
            out.append(clean)
    return out


def _search_title(client: httpx.Client, lang: str, query: str) -> str:
    titles = _search_titles(client, lang, query, limit=1)
    return titles[0] if titles else ""


def _fetch_summary(client: httpx.Client, lang: str, title: str) -> WikiPage | None:
    response = client.get(_summary_url(lang, title))
    if response.status_code != 200:
        return None
    try:
        return _page_from_summary(response.json())
    except ValueError:
        return None


def _clean_hint_words(hint: str) -> str:
    # Remove JSON/lixo acidental e pega só 1-2 palavras úteis de ofício/contexto.
    text = re.sub(r"\{.*$", "", str(hint or ""), flags=re.DOTALL)
    text = re.sub(r"[^\wÀ-ÿ\s-]", " ", text)
    stop = {
        "de", "da", "do", "dos", "das", "em", "no", "na", "um", "uma", "e", "o", "a",
        "os", "as", "com", "para", "por", "que", "se", "como", "mais", "sem", "muito",
        "the", "and", "for", "with", "from", "into", "that", "this", "who", "her", "his",
    }
    words = [w for w in text.split() if len(w) >= 2 and w.casefold() not in stop]
    return " ".join(words[:2])


def _search_fulltext(client: httpx.Client, lang: str, query: str, limit: int = 3) -> list[str]:
    response = client.get(
        f"https://{lang}.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "format": "json",
            "utf8": 1,
        },
    )
    if response.status_code != 200:
        return []
    try:
        payload = response.json()
    except ValueError:
        return []
    items = ((payload.get("query") or {}).get("search") or [])
    out: list[str] = []
    for item in items:
        clean = " ".join(str(item.get("title") or "").split())
        if clean and clean not in out:
            out.append(clean)
    return out


def _rank_candidates(query: str, titles: list[str]) -> list[str]:
    """Prioriza título exato ou com desambiguação entre parênteses ('Alok (DJ)') antes de homônimos com outro sobrenome ('Alok Sharma')."""
    q = query.casefold()
    prefix = f"{q} ("
    exact_or_paren: list[str] = []
    others: list[str] = []
    for t in titles:
        low = t.casefold()
        if low == q or low.startswith(prefix):
            exact_or_paren.append(t)
        else:
            others.append(t)
    return exact_or_paren + others


def lookup_person(query: str, transport: httpx.BaseTransport | None = None, *,
                  hint: str = "") -> WikiPage | None:
    """Página da Wikipedia para o nome. None se a rede ou o título falhar."""
    query = " ".join((query or "").split())
    if len(query) < 2:
        return None
    hint_words = _clean_hint_words(hint)
    fallback: WikiPage | None = None
    checked: set[tuple[str, str]] = set()

    def _inspect(client: httpx.Client, lang: str, title: str) -> WikiPage | None:
        nonlocal fallback
        key = (lang, title.casefold())
        if key in checked:
            return None
        checked.add(key)
        page = _fetch_summary(client, lang, title)
        if not page or page.disambiguation:
            return None
        if page.minor:
            return page
        if page.is_real_adult and page.image_url:
            return page
        if fallback is None or (page.is_real_adult and not fallback.is_real_adult):
            fallback = page
        return None

    try:
        with _client(transport) as client:
            # Passo 1: título exato em EN e PT primeiro (ex.: pt.wikipedia.org/wiki/Alok).
            for lang in ("en", "pt"):
                hit = _inspect(client, lang, query)
                if hit is not None:
                    return hit

            # Passo 2: busca com hint (full-text entende 'Alok DJ'; opensearch cobre prefixos).
            for lang in ("pt", "en") if hint_words else ("en", "pt"):
                found_titles: list[str] = []
                if hint_words and hint_words.casefold() not in query.casefold():
                    hq = f"{query} {hint_words}"
                    for t in _search_fulltext(client, lang, hq, limit=3):
                        if t not in found_titles:
                            found_titles.append(t)
                    for t in _search_titles(client, lang, hq, limit=3):
                        if t not in found_titles:
                            found_titles.append(t)
                for t in _search_titles(client, lang, query, limit=4):
                    if t not in found_titles:
                        found_titles.append(t)
                for found in _rank_candidates(query, found_titles):
                    hit = _inspect(client, lang, found)
                    if hit is not None:
                        return hit
    except httpx.HTTPError as exc:
        log.warning("likeness: wikipedia falhou para %s (%s)", query, exc)
        return fallback
    return fallback


def _sniff_ext(content: bytes, content_type: str, url: str) -> str:
    if content.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return ".webp"
    kind = content_type.split(";", 1)[0].strip().lower()
    if kind in _IMAGE_EXT:
        return _IMAGE_EXT[kind]
    lower = url.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        if lower.split("?", 1)[0].endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return ""


def _image_url(url: str) -> str:
    """Tira o utm da Wikipedia. O arquivo em si não muda."""
    return (url or "").split("?", 1)[0]


def _download(client: httpx.Client, url: str) -> tuple[bytes, str]:
    target = _image_url(url)
    response = None
    for attempt in range(2):
        response = client.get(target, headers={"Accept": "image/*,*/*"})
        if response.status_code != 429 or attempt == 1:
            break
        time.sleep(2.5)
    if response is None or response.status_code != 200:
        raise GameError(502, "likeness_unavailable", "Não consegui baixar a foto de referência.")
    content = response.content
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise GameError(502, "likeness_unavailable", "A foto de referência veio vazia ou grande demais.")
    ext = _sniff_ext(content, response.headers.get("content-type", ""), target)
    if not ext:
        raise GameError(502, "likeness_unavailable", "A referência não é uma imagem.")
    return content, ext


def _download_with_fallback(client: httpx.Client, primary: str, thumb: str) -> tuple[bytes, str]:
    """O original às vezes toma 429. O thumbnail do mesmo arquivo serve."""
    urls: list[str] = []
    for url in (primary, thumb):
        cleaned = _image_url(url)
        if cleaned and cleaned not in urls:
            urls.append(cleaned)
    last: GameError | None = None
    for url in urls:
        try:
            return _download(client, url)
        except GameError as exc:
            last = exc
    if last is not None:
        raise last
    raise GameError(502, "likeness_unavailable", "Não consegui baixar a foto de referência.")


def _commons_filename(image_url: str) -> str:
    """Nome do File: no Commons, inclusive quando a URL é um thumbnail."""
    path = urllib.parse.unquote(_image_url(image_url))
    parts = [part for part in path.split("/") if part]
    if "thumb" in parts:
        index = parts.index("thumb")
        # .../thumb/a/ab/Nome.jpg/320px-Nome.jpg
        if index + 3 < len(parts):
            return parts[index + 3]
    if parts:
        return parts[-1]
    return ""


def _commons_license(client: httpx.Client, image_url: str) -> str:
    name = _commons_filename(image_url)
    if not name:
        return ""
    try:
        response = client.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "titles": f"File:{name}",
                "prop": "imageinfo",
                "iiprop": "extmetadata",
                "format": "json",
            },
        )
        if response.status_code != 200:
            return ""
        pages = ((response.json().get("query") or {}).get("pages") or {})
    except (httpx.HTTPError, ValueError):
        return ""
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = (info.get("extmetadata") or {})
        short = (meta.get("LicenseShortName") or {}).get("value") or ""
        text = re.sub(r"<[^>]+>", "", str(short))
        return " ".join(text.split())[:120]
    return ""


def _safe_id(card_id: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "", card_id)[:80]
    return cleaned or "ref"


def _write_reference(card_id: str, content: bytes, ext: str) -> str:
    folder = references_dir()
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(content).hexdigest()[:12]
    filename = f"{_safe_id(card_id)}-{digest}{ext}"
    path = folder / filename
    path.write_bytes(content)
    override = os.environ.get("AIDUNGEON_REFERENCES_DIR")
    if override:
        return str(path)
    return f"data/references/{filename}"


def _default_describe(content: bytes, llm_cfg: dict | None,
                      transport: httpx.BaseTransport | None) -> str:
    """Visão do llama-server. Sem mmproj ou sem prazo, fica o texto da Wikipedia."""
    if not llm_cfg:
        return ""
    encoded = base64.b64encode(content).decode("ascii")
    kind = "image/png" if content.startswith(b"\x89PNG") else "image/jpeg"
    messages = [{
        "role": "user",
        "content": [
            {
                "type": "text",
                "text": (
                    "Describe only this adult person's face for an image model. "
                    "One English sentence: hair, skin, eyes, age range, distinctive marks. "
                    "No name, no clothes, no nudity."
                ),
            },
            {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{encoded}"}},
        ],
    }]
    try:
        text = llm_client.chat_completion(
            llm_cfg, messages, role="assistant", temperature=0.2,
            max_tokens=80, timeout_s=25, transport=transport,
        )
    except Exception as exc:
        log.info("likeness: visão indisponível (%s)", exc)
        return ""
    return english_bits(text)

_VISUAL_CARD_SYSTEM = """You analyze one reference photo for an RPG character card.
Describe only visible, non-sensitive physical attributes. Do not identify the person.
Return STRICT JSON only:
{
  "appearance": "face, hair color/style, eyes, skin, distinctive marks",
  "body": "visible build, posture and physical features",
  "clothing": "visible outfit, accessories, jewelry, glasses, tattoos",
  "portrait_prompt": "one detailed English portrait prompt matching the photo",
  "entry_visual": "one concise visual description for the story card"
}
Do not invent biography, personality, age, ethnicity or identity. No nudity."""


def analyze_visual_card(content: bytes, llm_cfg: dict | None,
                        transport: httpx.BaseTransport | None) -> dict:
    """Lê a foto e devolve campos visuais para atualizar o card."""
    if not llm_cfg:
        return {}
    encoded = base64.b64encode(content).decode("ascii")
    kind = "image/png" if content.startswith(b"\x89PNG") else "image/jpeg"
    messages = [
        {"role": "system", "content": _VISUAL_CARD_SYSTEM},
        {"role": "user", "content": [
            {"type": "text", "text": "Analyze this reference photo and fill the JSON."},
            {"type": "image_url", "image_url": {"url": f"data:{kind};base64,{encoded}"}},
        ]},
    ]
    try:
        raw = llm_client.chat_completion(
            llm_cfg, messages, role="assistant", temperature=0.1,
            max_tokens=350, timeout_s=45, transport=transport,
        )
        start, end = raw.find("{"), raw.rfind("}")
        if start < 0 or end <= start:
            return {}
        data = json.loads(raw[start:end + 1])
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        log.info("likeness: análise visual do card indisponível (%s)", exc)
        return {}


def apply_visual_card(conn, card: dict, content: bytes, *,
                      llm_cfg: dict | None,
                      transport: httpx.BaseTransport | None) -> dict:
    """Atualiza os campos visuais do card sem tocar na mente ou no estado."""
    analysis = analyze_visual_card(content, llm_cfg, transport)
    if not analysis:
        return card
    sheet = dict(sheet_of(card))
    for key in ("appearance", "body", "clothing"):
        value = analysis.get(key)
        if isinstance(value, str) and value.strip():
            sheet[key] = value.strip()
    fields: dict = {"sheet": json.dumps(sheet, ensure_ascii=False)}
    prompt = analysis.get("portrait_prompt")
    if isinstance(prompt, str) and prompt.strip():
        fields["portrait_prompt"] = prompt.strip()
    visual = analysis.get("entry_visual")
    if isinstance(visual, str) and visual.strip():
        old_entry = str(card.get("entry") or "").strip()
        marker = "Visual de referência:"
        clean = re.sub(r"(?:^|\n)Visual de referência:.*?(?=\n|$)", "", old_entry).strip()
        fields["entry"] = f"{marker} {visual.strip()}" + (f"\n{clean}" if clean else "")
    updated = db.update_card(conn, card["adventure_id"], card["id"], fields)
    return updated or card


def _store_sheet(conn, card: dict, sheet: dict) -> dict:
    updated = db.update_card(conn, card["adventure_id"], card["id"], {
        "sheet": json.dumps(sheet, ensure_ascii=False),
    })
    return updated or card


def resolve_card(conn, card: dict, *, query: str | None = None,
                 hint: str = "",
                 transport: httpx.BaseTransport | None = None,
                 llm_cfg: dict | None = None, force: bool = False,
                 describe: Callable[[bytes], str] | None = None) -> dict:
    """Baixa a referência, grava o likeness e marca a pessoa como real.

    Upload com verified_by_user só é trocado com force. Menor não ganha arquivo.
    """
    if is_minor(card):
        raise GameError(422, CODE_MINOR, "Não guardo referência de menor.")
    if uses_personal_references(card):
        raise GameError(422, "personal_references", "Use a foto ou as referências fornecidas para esta pessoa.")
    current = likeness_of(card)
    if current.get("verified_by_user") and current.get("reference_image_path") and not force:
        return card
    effective_hint = hint or ("" if query else str(card.get("entry") or ""))
    page = lookup_person(
        query or display_name(card),
        transport=transport,
        hint=effective_hint,
    )
    if page is None or page.fictional or page.disambiguation or not page.title:
        raise GameError(422, "not_a_real_person",
                        "A Wikipedia não confirmou essa pessoa como real.")
    sheet = dict(sheet_of(card))
    if page.minor:
        sheet["minor"] = True
        sheet["real_person"] = False
        sheet["wiki_title"] = page.title
        _store_sheet(conn, card, sheet)
        raise GameError(422, CODE_MINOR, "Não guardo referência de menor.")
    if not page.image_url:
        raise GameError(502, "likeness_unavailable", "A Wikipedia não tem uma foto principal.")
    try:
        with _client(transport) as client:
            content, ext = _download_with_fallback(client, page.image_url, page.thumb_url)
            license_name = _commons_license(client, page.image_url)
    except GameError:
        raise
    except httpx.HTTPError as exc:
        raise GameError(502, "likeness_unavailable",
                        "Não consegui baixar a foto de referência.") from exc
    rel = _write_reference(card["id"], content, ext)
    if describe is not None:
        descriptor = english_bits(describe(content))
    else:
        descriptor = _default_describe(content, llm_cfg, transport)
    if not descriptor:
        descriptor = english_bits(page.extract)
    sheet["real_person"] = True
    sheet["minor"] = False
    sheet["real_name"] = page.title
    sheet["wiki_title"] = page.title
    sheet["likeness"] = {
        "descriptor": descriptor,
        "reference_image_path": rel,
        "source_url": _image_url(page.image_url),
        "license": license_name,
        "page_url": page.page_url,
        "verified_by_user": False,
    }
    # Limpa a âncora antiga (possivelmente gerada sem referência) para o
    # próximo retrato partir diretamente da foto real recém-baixada.
    conn.execute(
        "UPDATE story_cards SET portrait_anchor_id='', updated_at=? WHERE id=?",
        (db.utcnow(), card["id"]),
    )
    return _store_sheet(conn, card, sheet)


def set_turnaround(conn, card: dict, reference: dict, *, job_id: str) -> dict:
    """Liga a folha ao card somente enquanto o job produtor continua running."""
    sheet = sheet_of(card)
    raw = sheet.get("reference") if isinstance(sheet.get("reference"), dict) else {}
    raw["turnaround"] = {
        "source_image_id": str(reference["source_image_id"]),
        "master_image_id": str(reference["master_image_id"]),
        "design_sheet_image_id": str(reference["design_sheet_image_id"]),
        "split_image_id": str(reference["split_image_id"]),
        "sheet_image_id": str(reference["sheet_image_id"]),
        "clip_image_id": str(reference["clip_image_id"]),
        "view_image_ids": [str(value) for value in reference["view_image_ids"]],
    }
    sheet["reference"] = raw
    cur = conn.execute(
        "UPDATE story_cards SET sheet=?, updated_at=? WHERE id=? AND adventure_id=?"
        " AND EXISTS (SELECT 1 FROM jobs WHERE id=? AND status='running')",
        (json.dumps(sheet, ensure_ascii=False), db.utcnow(), card["id"],
         card["adventure_id"], job_id),
    )
    if cur.rowcount != 1:
        job = db.get_job(conn, job_id)
        if job is None or job["status"] != "running":
            raise db.JobCanceled(job_id)
        raise GameError.not_found(f"card {card['id']} not found")
    return db.get_card(conn, card["adventure_id"], card["id"])


def save_upload(conn, card: dict, content: bytes, *, filename: str = "",
                mode: str = "reference") -> dict:
    """Upload manual. `reference` não marca pessoa real; `real_person` marca."""
    if mode not in ("reference", "real_person"):
        raise GameError(400, "invalid_payload",
                        "mode deve ser 'reference' ou 'real_person'.")
    if is_minor(card):
        raise GameError(422, CODE_MINOR, "Não guardo referência de menor.")
    if not content or len(content) > MAX_IMAGE_BYTES:
        raise GameError(400, "invalid_payload", "Envie uma imagem de até 8 MB.")
    ext = _sniff_ext(content, "", filename)
    if not ext:
        raise GameError(400, "invalid_payload", "A referência precisa ser JPEG, PNG ou WebP.")
    rel = _write_reference(card["id"], content, ext)
    sheet = dict(sheet_of(card))
    previous = sheet.get("reference") if isinstance(sheet.get("reference"), dict) else {}
    images = []
    seen_paths: set[str] = set()
    # A primeira foto enviada substitui a foto automática da biblioteca.
    manual = previous if previous.get("source") != "catalog_reference" else {}
    candidates = [manual.get("image_path")]
    for item in manual.get("images") or []:
        candidates.append(item.get("image_path") if isinstance(item, dict) else item)
    for value in candidates:
        if value and value not in seen_paths:
            seen_paths.add(value)
            images.append({"image_path": value})
    if rel not in seen_paths:
        images.append({"image_path": rel})
    sheet["reference"] = {
        "image_path": images[0]["image_path"],
        "images": images,
        "source": "upload",
        "mode": mode,
        "created_at": db.utcnow(),
    }
    if isinstance(previous.get("turnaround"), dict):
        sheet["reference"]["turnaround"] = previous["turnaround"]
    if mode == "real_person":
        previous = likeness_of(card)
        sheet["real_person"] = True
        if not str(sheet.get("real_name") or "").strip():
            sheet["real_name"] = display_name(card)
        sheet["likeness"] = {
            "descriptor": previous.get("descriptor") or "",
            "reference_image_path": rel,
            "source_url": "",
            "license": "user upload",
            "page_url": previous.get("page_url") or "",
            "verified_by_user": True,
        }
    conn.execute(
        "UPDATE story_cards SET portrait_anchor_id='', updated_at=? WHERE id=?",
        (db.utcnow(), card["id"]),
    )
    return _store_sheet(conn, card, sheet)

def set_primary_reference(conn, card: dict, image_path: str) -> dict:
    """Marca uma foto da galeria como referência principal do NPC."""
    sheet = dict(sheet_of(card))
    raw = sheet.get("reference") if isinstance(sheet.get("reference"), dict) else {}
    images = raw.get("images") or []
    if not images and raw.get("image_path"):
        images = [{"image_path": raw["image_path"]}]
    normalized = []
    for item in images:
        if isinstance(item, dict):
            normalized.append(item)
        elif isinstance(item, str):
            normalized.append({"image_path": item})
    if not any(item.get("image_path") == image_path for item in normalized):
        raise GameError(422, "reference_not_found", "A foto não está na galeria.")
    raw["image_path"] = image_path
    raw["images"] = normalized
    sheet["reference"] = raw
    return _store_sheet(conn, card, sheet)


def clear_reference(conn, card: dict) -> dict:
    """Apaga todas as fotos enviadas e o caminho espelhado no likeness."""
    sheet = dict(sheet_of(card))
    like = dict(likeness_of(card))
    raw_ref = sheet.get("reference") if isinstance(sheet.get("reference"), dict) else {}
    seen: set[Path] = set()
    paths = [raw_ref.get("image_path"), like.get("reference_image_path")]
    for item in raw_ref.get("images") or []:
        paths.append(item.get("image_path") if isinstance(item, dict) else item)
    for raw in paths:
        path = absolute_reference(str(raw or ""))
        if path is None or path in seen:
            continue
        seen.add(path)
        path.unlink(missing_ok=True)
    sheet["reference"] = {}
    like["reference_image_path"] = ""
    like["source_url"] = ""
    like["verified_by_user"] = False
    sheet["likeness"] = like
    return _store_sheet(conn, card, sheet)
