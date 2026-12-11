"""Retrato próprio e os retratos anteriores de um personagem.

`sheet.portrait_history` guarda os ids dos últimos `KEEP` retratos que já
foram o atual do card (o mais recente primeiro). Toda troca passa por
`db.set_card_portrait`, que chama `remember`: vale para o retrato regerado,
para o enviado pelo jogador e para a volta a um anterior.

Retrato enviado (`provider="upload"`) é gravado como veio, só reembalado em
PNG (o resto do jogo lê PNG), e não é substituído por variantes automáticas.
"""

from __future__ import annotations

import io
import json

from PIL import Image

from app import db, npc_assets
from app.errors import GameError

KEEP = 5
UPLOAD_PROVIDER = "upload"
MAX_BYTES = 8 * 1024 * 1024
MAX_SIDE = 4096
_FORMATS = ("JPEG", "PNG", "WEBP")


def current(conn, card_id: str) -> str:
    row = conn.execute("SELECT portrait_image_id FROM story_cards WHERE id=?", (card_id,)).fetchone()
    return str(row["portrait_image_id"] or "") if row else ""


def _ids(sheet: dict) -> list[str]:
    rows = sheet.get("portrait_history")
    return [str(row) for row in rows if isinstance(row, str) and row] if isinstance(rows, list) else []


def remember(conn, card_id: str, previous: str, new: str | None) -> None:
    """O retrato que saiu entra na frente do histórico; o que entrou sai dele."""
    previous, new = str(previous or ""), str(new or "")
    if previous == new:
        return
    row = conn.execute("SELECT sheet FROM story_cards WHERE id=?", (card_id,)).fetchone()
    if row is None:
        return
    sheet = npc_assets.parse_sheet(row["sheet"] or "")
    before = _ids(sheet)
    after = [image_id for image_id in before if image_id not in (previous, new)]
    if previous:
        after.insert(0, previous)
    after = after[:KEEP]
    if after == before:
        return
    sheet["portrait_history"] = after
    # Sem updated_at: quem trocou o retrato já carimbou o card.
    conn.execute("UPDATE story_cards SET sheet=? WHERE id=?",
                 (json.dumps(sheet, ensure_ascii=False), card_id))


def is_own(conn, card: dict | None) -> bool:
    """O retrato atual foi enviado pelo jogador?"""
    image_id = (card or {}).get("portrait_image_id")
    image = db.get_image(conn, image_id) if image_id else None
    return bool(image and image.get("provider") == UPLOAD_PROVIDER)


def view(conn, card: dict) -> dict:
    """Atual e anteriores que ainda existem nesta aventura, para comparar lado a lado."""
    def ref(image_id: str) -> dict | None:
        image = db.get_image(conn, image_id) if image_id else None
        if not image or image["adventure_id"] != card["adventure_id"] or image["kind"] != "portrait":
            return None
        return {"id": image["id"], "url": image["url"], "own": image["provider"] == UPLOAD_PROVIDER,
                "created_at": image["created_at"]}

    sheet = npc_assets.parse_sheet(card.get("sheet") or "")
    history = [item for item in (ref(image_id) for image_id in _ids(sheet)) if item]
    return {"card_id": card["id"], "current": ref(str(card.get("portrait_image_id") or "")),
            "history": history}


def _png(content: bytes) -> tuple[bytes, int, int]:
    """Confere tipo e tamanho e devolve o mesmo desenho em PNG."""
    if not content:
        raise GameError(422, "invalid_portrait", "Envie uma imagem JPEG, PNG ou WebP.")
    if len(content) > MAX_BYTES:
        raise GameError(413, "portrait_too_large", "A imagem passa de 8 MB.")
    try:
        with Image.open(io.BytesIO(content), formats=_FORMATS) as probe:
            probe.verify()
        with Image.open(io.BytesIO(content), formats=_FORMATS) as image:
            width, height = image.size
            if width < 64 or height < 64 or width > MAX_SIDE or height > MAX_SIDE:
                raise GameError(422, "invalid_portrait",
                                f"A imagem precisa ter entre 64 e {MAX_SIDE} px de lado.")
            if image.format == "PNG":
                return content, width, height
            buffer = io.BytesIO()
            image.convert("RGBA" if "A" in image.getbands() else "RGB").save(buffer, format="PNG")
            return buffer.getvalue(), width, height
    except GameError:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise GameError(422, "invalid_portrait", "Envie uma imagem JPEG, PNG ou WebP legível.") from None


def store_upload(conn, adventure_id: str, card: dict, content: bytes) -> dict:
    """Grava a imagem enviada e faz dela o retrato atual do card. Devolve a imagem."""
    from app import image_client
    png, width, height = _png(content)
    image_id = db.new_id()
    stored = image_client._save_png(image_client.effective_settings(conn), adventure_id, image_id, png)
    image = db.insert_image(
        conn, adventure_id=adventure_id, action_seq=-1, file_path=stored,
        provider=UPLOAD_PROVIDER, width=width, height=height, image_id=image_id,
        kind="portrait", ref_id=card["id"],
    )
    # Trabalho de retrato em fila publicaria por cima do que o jogador acabou de enviar.
    active = db.find_active_job(conn, "character_portrait", card["id"])
    if active:
        db.cancel_job(conn, active["id"], reason="Substituída por um retrato enviado.")
    db.set_card_portrait(conn, card["id"], image_id)
    return image


def revert(conn, adventure_id: str, card: dict, image_id: str | None = None) -> dict:
    """Volta a um retrato anterior (o mais recente, se nenhum for dado)."""
    options = [item["id"] for item in view(conn, card)["history"]]
    target = image_id or (options[0] if options else "")
    if not target or target not in options:
        raise GameError(409, "no_previous_portrait", "Não há retrato anterior para voltar.")
    db.set_card_portrait(conn, card["id"], target)
    return db.get_card(conn, adventure_id, card["id"]) or card
