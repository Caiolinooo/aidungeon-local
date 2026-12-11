"""Arquivos de imagem que as rotas de mídia gravam fora do worker de jobs.

Três origens, sempre PNG no disco:
- upload do jogador (JPEG/PNG/WebP validado e convertido);
- cópia de uma imagem que a pessoa já vê na galeria;
- geração, quando o chamador já tem os bytes.

Dois destinos: `images` (dentro de uma aventura) e `media_images` (arte das
fichas de um mundo e capas de publicação, que não pertencem a aventura
nenhuma). Cada uso ganha o próprio arquivo: apagar uma imagem nunca derruba
outra. Quando duas linhas guardam o mesmo arquivo (cópia de cenário, pacote
restaurado), ou uma publicação ainda cita a arte, `app/media_refs.py` decide
se o arquivo pode sair do disco.
"""

from __future__ import annotations

import io

from PIL import Image

from app import db, gallery, image_client, likeness
from app.errors import GameError

MAX_UPLOAD_BYTES = likeness.MAX_IMAGE_BYTES
MAX_SIDE = 2048
_UPLOAD_FORMATS = ("JPEG", "PNG", "WEBP")


def png_from_upload(content: bytes) -> tuple[bytes, int, int]:
    """Valida o arquivo enviado e devolve (png, largura, altura)."""
    if not content:
        raise GameError.bad_request("invalid_image", "Envie um arquivo de imagem.")
    if len(content) > MAX_UPLOAD_BYTES:
        raise GameError(413, "image_too_large", "A imagem passa de 8 MB.")
    try:
        with Image.open(io.BytesIO(content), formats=_UPLOAD_FORMATS) as probe:
            probe.verify()
        with Image.open(io.BytesIO(content), formats=_UPLOAD_FORMATS) as photo:
            photo.load()
            picture = photo.convert("RGBA" if "A" in photo.getbands() else "RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise GameError(422, "invalid_image", "Envie uma imagem JPEG, PNG ou WebP legível.") from None
    if max(picture.size) > MAX_SIDE:
        picture.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    picture.save(out, format="PNG")
    return out.getvalue(), picture.width, picture.height


def _png_bytes(image: dict) -> tuple[bytes, int | None, int | None]:
    """Bytes de uma imagem guardada, como PNG."""
    try:
        raw = likeness.read_stored_image_bytes(image)
    except (OSError, FileNotFoundError):
        raise GameError.not_found(f"image file for {image.get('id')} not found") from None
    if raw.startswith(b"\x89PNG\r\n\x1a\n"):
        return raw, image.get("width"), image.get("height")
    return png_from_upload(raw)


def gallery_image_bytes(conn, username: str, image_id: str) -> tuple[dict, bytes, int | None, int | None]:
    """Imagem que a pessoa vê na própria galeria, pronta para copiar. 404 se não vê."""
    gallery.visible_image(conn, username, image_id)
    image = db.get_image(conn, image_id)
    png, width, height = _png_bytes(image)
    return image, png, width, height


def save_adventure_image(conn, adventure_id: str, png: bytes, *, kind: str, ref_id: str = "",
                         prompt: str = "", provider: str = "upload",
                         width: int | None = None, height: int | None = None,
                         uploaded_by: str = "") -> dict:
    """Grava um PNG na pasta da aventura e cria a linha em `images`."""
    cfg = image_client.effective_settings(conn)
    image_id = db.new_id()
    file_path = image_client._save_png(cfg, adventure_id, image_id, png)
    image = db.insert_image(conn, adventure_id=adventure_id, action_seq=-1, file_path=file_path,
                            prompt=prompt, provider=provider, width=width, height=height,
                            image_id=image_id, kind=kind, ref_id=ref_id)
    if uploaded_by:
        conn.execute("UPDATE images SET uploaded_by=? WHERE id=?", (uploaded_by, image_id))
    return image


def copy_into_adventure(conn, username: str, image_id: str, adventure_id: str, *,
                        kind: str, ref_id: str = "") -> dict:
    """Cópia independente de uma imagem da galeria dentro de outra aventura."""
    source, png, width, height = gallery_image_bytes(conn, username, image_id)
    return save_adventure_image(conn, adventure_id, png, kind=kind, ref_id=ref_id,
                                prompt=source.get("prompt") or "", provider="gallery",
                                width=width, height=height)


# ------------------------------------------------- imagens fora de aventura
def media_image_to_dict(row) -> dict:
    scope = row["scope"] or "scenario"
    url = (f"/api/media/covers/{row['id']}" if scope == "cover"
           else f"/api/media/images/{row['id']}")
    return {
        "id": row["id"], "owner": row["owner"] or "", "scope": scope,
        "scenario_id": row["scenario_id"], "kind": row["kind"] or "portrait",
        "title": row["title"] or "", "prompt": row["prompt"] or "",
        "file_path": row["file_path"], "provider": row["provider"] or "",
        "width": row["width"], "height": row["height"],
        "media_type": row["media_type"] or "image/png",
        "created_at": row["created_at"], "url": url,
    }


def get_media_image(conn, image_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM media_images WHERE id=?", (image_id,)).fetchone()
    return media_image_to_dict(row) if row else None


def public_media_image(image: dict) -> dict:
    return {key: image[key] for key in
            ("id", "scope", "scenario_id", "kind", "title", "prompt", "width", "height",
             "created_at", "url")}


def save_media_image(conn, png: bytes, *, owner: str, scope: str, scenario_id: str | None = None,
                     kind: str = "portrait", title: str = "", prompt: str = "",
                     provider: str = "upload", width: int | None = None,
                     height: int | None = None) -> dict:
    cfg = image_client.effective_settings(conn)
    image_id = db.new_id()
    folder = f"world-{scenario_id}" if scenario_id else "covers"
    file_path = image_client._save_png(cfg, folder, image_id, png)
    conn.execute(
        "INSERT INTO media_images(id, owner, scope, scenario_id, kind, title, prompt, file_path,"
        " provider, width, height, media_type, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (image_id, owner or "", scope, scenario_id, kind, title[:200], prompt[:2000], file_path,
         provider, width, height, "image/png", db.utcnow()))
    return get_media_image(conn, image_id)


def media_image_path(image: dict):
    try:
        path = likeness.stored_image_path(image["file_path"])
    except (OSError, FileNotFoundError):
        raise GameError.not_found(f"image file for {image['id']} not found") from None
    if not path.is_file():
        raise GameError.not_found(f"image file for {image['id']} not found")
    return path


def delete_media_image(conn, image_id: str) -> bool:
    """Tira a arte do cenário (a ficha para de apontar para ela). O arquivo sai
    do disco quando nenhuma outra linha o guarda; arte que uma publicação, um
    pacote ou outro cenário ainda cita fica guardada, solta do cenário (ver
    app/media_refs.py)."""
    from app import media_refs
    if media_refs.remove(conn, "media_images", image_id) == "missing":
        return False
    media_refs.sweep_detached(conn)
    return True


def create_cover(conn, username: str, image_id: str) -> dict:
    """Capa de publicação a partir da galeria. A cópia fica legível por link."""
    source, png, width, height = gallery_image_bytes(conn, username, image_id)
    return save_media_image(conn, png, owner=username, scope="cover", kind="cover",
                            prompt="", provider="gallery", width=width, height=height)


def copy_media_into_adventure(conn, media_image_id: str, adventure_id: str, *,
                              kind: str, ref_id: str = "") -> dict | None:
    """Arte de uma ficha de mundo copiada para a aventura que nasce dele."""
    image = get_media_image(conn, media_image_id) if media_image_id else None
    if not image or image["scope"] != "scenario":
        return None
    try:
        png = media_image_path(image).read_bytes()
    except (GameError, OSError):
        return None
    return save_adventure_image(conn, adventure_id, png, kind=kind, ref_id=ref_id,
                                prompt=image["prompt"], provider=image["provider"] or "world",
                                width=image["width"], height=image["height"])
