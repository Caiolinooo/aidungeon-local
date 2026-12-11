"""Biblioteca pessoal de NPCs. Elenco e memórias são cópias independentes."""

from __future__ import annotations

import hashlib
import json
import re

from app import catalog_preparation, db, events, likeness, settings_store
from app.catalog_sources import public_url
from app.errors import GameError

STUDIO = "character_studio"
_PREPARED_FIELDS = ("clothing", "personality", "speech", "habits", "likes", "humor", "class", "background")
_TURNAROUND_KINDS = {
    "source_image_id": "portrait",
    "master_image_id": "character_master",
    "split_image_id": "turnaround_start",
    "design_sheet_image_id": "character_sheet",
    "sheet_image_id": "reference_sheet",
    "clip_image_id": "turnaround_clip",
}


def _voice(conn, owner, value):
    voice = (value or "").strip()
    if not voice:
        return ""
    if voice.startswith("cv_"):
        row = conn.execute("SELECT 1 FROM cloned_voices WHERE id=? AND owner=?", (voice, owner))
        return voice if row.fetchone() else ""
    return voice if voice in settings_store.effective_voice_settings(conn)["voices"] else ""


def require_voice(conn, owner, value):
    if not _voice(conn, owner, value):
        raise GameError(422, "invalid_voice", "Escolha uma voz disponível na sua conta.")


def _owned_story(conn, owner, adventure_id):
    row = conn.execute(
        "SELECT 1 FROM adventures WHERE id=? AND owner=? AND source IS NOT ? AND deleted_at IS NULL",
        (adventure_id, owner, STUDIO),
    ).fetchone()
    if not row:
        raise GameError.not_found("Aventura não encontrada.")


def _studio(conn, owner):
    row = conn.execute("SELECT id FROM adventures WHERE owner=? AND source=?", (owner, STUDIO)).fetchone()
    if row:
        return row["id"]
    return db.insert_adventure(conn, title="Catálogo de personagens", owner=owner, source=STUDIO)["id"]


_CATALOG_CARDS = (
    "SELECT c.* FROM character_catalog k JOIN story_cards c ON c.id=k.card_id"
    " JOIN adventures a ON a.id=c.adventure_id WHERE a.owner=? AND a.source=?"
)

_INSTANCES = (
    "SELECT i.adventure_id, i.card_id, a.title FROM character_catalog_instances i"
    " JOIN adventures a ON a.id=i.adventure_id"
    " JOIN story_cards c ON c.adventure_id=i.adventure_id AND c.id=i.card_id"
    " WHERE i.catalog_id=? AND a.owner=? AND a.source IS NOT ? AND a.deleted_at IS NULL"
    " AND c.type='character' AND COALESCE(c.player_username,'')=''"
)


def _catalog_card(conn, owner, entry_id):
    row = conn.execute(_CATALOG_CARDS + " AND c.id=?", (owner, STUDIO, entry_id)).fetchone()
    if not row:
        raise GameError.not_found("Personagem não encontrado no catálogo.")
    return db.card_to_dict(row)


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _sources(sheet):
    result = []
    for item in _list(sheet.get("catalog_sources")):
        url = public_url(_dict(item).get("url"))
        if url:
            source = {"url": url, "title": str(item.get("title") or url)[:500]}
            for key in ("status", "source", "checked_at", "license"):
                if isinstance(item.get(key), str):
                    source[key] = item[key][:500]
            if page_url := public_url(item.get("page_url")):
                source["page_url"] = page_url
            result.append(source)
    return result


def _career(sheet):
    return [
        {"fact": item["fact"], "url": public_url(item["url"])}
        for item in _list(sheet.get("catalog_career"))
        if isinstance(item, dict) and isinstance(item.get("fact"), str) and public_url(item.get("url"))
    ]


def _entry(conn, owner, card):
    sheet = likeness.sheet_of(card)
    job = conn.execute(
        "SELECT status,error FROM jobs WHERE adventure_id=? AND ref_id=? AND type='catalog_prepare'"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1", (card["adventure_id"], card["id"]),
    ).fetchone()
    instances = conn.execute(_INSTANCES + " ORDER BY a.title, a.id", (card["id"], owner, STUDIO))
    reference = _dict(sheet.get("reference"))
    photo_status = sheet.get("catalog_photo_status")
    if reference.get("source") == "upload" and reference.get("image_path"):
        photo_status = "upload"
    return {
        "id": card["id"], "name": card["title"], "brief": sheet.get("catalog_brief", ""),
        "profile": card["entry"],
        "public_figure": sheet.get("catalog_public_figure") is True,
        "identity_kind": sheet.get("catalog_identity_kind") or ("public" if sheet.get("catalog_public_figure")
                         else "private" if sheet.get("real_person") else "fictional"),
        "identity_mode": sheet.get("catalog_identity_mode", "auto"),
        "identity_status": "needs_references" if catalog_preparation.needs_references(sheet) else "ready",
        "identity_url": public_url(sheet.get("catalog_identity_url")),
        "reference_description": sheet.get("catalog_reference_description", ""),
        "auto_prepare": sheet.get("catalog_auto_prepare") is True,
        "references": [u for u in _list(sheet.get("catalog_references")) if public_url(u)],
        "voice": _voice(conn, owner, card["voice"]),
        "studio_adventure_id": card["adventure_id"], "studio_card_id": card["id"],
        "instances": [dict(row) for row in instances], "sources": _sources(sheet),
        "career": _career(sheet), "researched_at": sheet.get("catalog_researched_at"),
        "photo_status": photo_status,
        "preparation": dict(job) if job else {"status": "idle", "error": None},
        "portrait": db.attach_portrait(conn, card)["portrait"],
        "turnaround": _dict(reference.get("turnaround")),
    }


def entries(conn, owner):
    rows = conn.execute(_CATALOG_CARDS + " ORDER BY c.title COLLATE NOCASE,c.id", (owner, STUDIO))
    return [_entry(conn, owner, db.card_to_dict(row)) for row in rows]


def _identity_sheet(card, *, prepared=False):
    sheet = likeness.sheet_of(card)
    keys = ["real_name", "wiki_title", "appearance", "body"]
    if prepared:
        keys.extend(_PREPARED_FIELDS)
    result = {key: sheet[key] for key in keys if isinstance(sheet.get(key), str) and sheet[key]}
    if likeness.is_real_person(card):
        result["real_person"] = True
    if likeness.is_minor(card):
        result["minor"] = True
    if isinstance(sheet.get("age"), (str, int)) and str(sheet["age"]).isdigit():
        result["age"] = sheet["age"]
    return result


def _copy_reference_file(value, source_id, dest_id, written):
    # Cada referência real tem o id do card e o hash do upload no nome. Uma
    # ficha editável pode citar o caminho de outro jogador, inclusive via symlink.
    if not isinstance(value, str):
        return ""
    try:
        path = likeness.absolute_reference(value)
    except (ValueError, RuntimeError):
        return ""
    if path is None or path.parent != likeness.references_dir().resolve():
        return ""
    expected = re.fullmatch(re.escape(source_id) + r"-([0-9a-f]{12})\.(png|jpg|webp)", path.name)
    if not expected:
        return ""
    try:
        with path.open("rb") as stream:
            data = stream.read(likeness.MAX_IMAGE_BYTES + 1)
    except FileNotFoundError:
        return ""
    if (len(data) > likeness.MAX_IMAGE_BYTES
            or hashlib.sha256(data).hexdigest()[:12] != expected.group(1)
            or not likeness._sniff_ext(data, "", "")):
        return ""
    rel = likeness._write_reference(dest_id, data, path.suffix)
    written.append(likeness.absolute_reference(rel))
    return rel


def _copy_uploaded(source, target, sheet, written):
    if likeness.is_minor(source):
        return
    raw = _dict(likeness.sheet_of(source).get("reference"))
    like = likeness.likeness_of(source)
    copied = {}

    def copy(path):
        if not isinstance(path, str):
            return ""
        if path not in copied:
            copied[path] = _copy_reference_file(path, source["id"], target["id"], written)
        return copied[path]

    candidates = [raw.get("image_path")]
    candidates.extend(item.get("image_path") if isinstance(item, dict) else item
                      for item in _list(raw.get("images")))
    photos = list(dict.fromkeys(photo for path in candidates if (photo := copy(path))))
    if photos:
        sheet["reference"] = {
            "image_path": photos[0], "images": [{"image_path": photo} for photo in photos],
            "source": "upload", "mode": "real_person" if sheet.get("real_person") else "reference",
        }
        if raw.get("source") == "catalog_reference" and (url := public_url(raw.get("source_url"))):
            sheet["reference"].update(source="catalog_reference", source_url=url)
    photo = copy(like.get("reference_image_path"))
    if photo:
        sheet["likeness"] = {
            "reference_image_path": photo, "verified_by_user": like.get("verified_by_user") is True,
            "source_url": public_url(like.get("source_url")), "page_url": public_url(like.get("page_url")),
            "license": str(like.get("license") or "")[:500], "descriptor": str(like.get("descriptor") or "")[:2000],
        }


def _copy_images(conn, source, target, sheet):
    raw = _dict(_dict(likeness.sheet_of(source).get("reference")).get("turnaround"))
    portraits = ("portrait_image_id", "portrait_anchor_id")
    candidates = [(source.get(key), "portrait") for key in portraits]
    candidates += [(raw.get(key), kind) for key, kind in _TURNAROUND_KINDS.items()]
    views = [v for v in _list(raw.get("view_image_ids")) if isinstance(v, str)]
    candidates += [(v, "reference_view") for v in views]
    rows = {}
    for image_id, kind in candidates:
        if not isinstance(image_id, str) or not image_id or image_id in rows:
            continue
        image = db.get_image(conn, image_id)
        if (image and image["adventure_id"] == source["adventure_id"]
                and image["ref_id"] == source["id"] and image["kind"] == kind):
            try:
                exists = likeness.stored_image_path(image["file_path"]).is_file()
            except (ValueError, OSError):
                exists = False
            if exists:
                rows[image_id] = image
    new_ids = {image_id: db.new_id() for image_id in rows}
    for image_id, image in rows.items():
        db.insert_image(conn, adventure_id=target["adventure_id"], action_seq=-1,
                        image_id=new_ids[image_id], ref_id=target["id"], kind=image["kind"],
                        file_path=image["file_path"], provider=image["provider"],
                        width=image["width"], height=image["height"], media_type=image["media_type"],
                        duration_ms=image["duration_ms"], source_image_id=new_ids.get(image["source_image_id"], ""))

    def remap(value, kind):
        if isinstance(value, str) and value in rows and rows[value]["kind"] == kind:
            return new_ids[value]
        return ""

    portrait, anchor = (remap(source.get(key), "portrait") for key in portraits)
    if portrait or anchor:
        db.set_card_portrait(conn, target["id"], portrait or anchor, anchor_id=anchor or portrait)
    turnaround = {k: remap(raw.get(k), kind) for k, kind in _TURNAROUND_KINDS.items()}
    view_ids = [iid for v in views if (iid := remap(v, "reference_view"))]
    if any(turnaround.values()) or view_ids:
        sheet.setdefault("reference", {})["turnaround"] = {**turnaround, "view_image_ids": view_ids}


def _copy_assets(conn, source, target, sheet, written):
    _copy_uploaded(source, target, sheet, written)
    _copy_images(conn, source, target, sheet)
    return db.update_card(conn, target["adventure_id"], target["id"], {"sheet": json.dumps(sheet, ensure_ascii=False)})


def _instance(conn, entry_id, adventure_id, card_id):
    conn.execute("INSERT INTO character_catalog_instances(catalog_id, adventure_id, card_id) VALUES(?,?,?)",
                 (entry_id, adventure_id, card_id))


def source_card(conn, owner, body):
    _owned_story(conn, owner, body.source_adventure_id)
    card = db.get_card(conn, body.source_adventure_id, body.source_card_id)
    if not card or card["type"] != "character" or card["player_username"]:
        raise GameError.not_found("NPC de origem não encontrado.")
    return card


def _set_identity(sheet, identity, mode):
    kind = identity["kind"]
    sheet.update(catalog_identity_kind=kind, catalog_identity_mode=mode,
                 catalog_public_figure=kind == "public", catalog_description_supplied=identity["description_supplied"],
                 catalog_identity_url=identity["evidence_url"], catalog_identity_excerpt=identity.get("evidence_excerpt", ""))
    if kind in ("public", "private"):
        sheet["real_person"] = True
    else:
        sheet.pop("real_person", None)
    if identity["wiki_title"]:
        sheet["wiki_title"] = identity["wiki_title"]
    else:
        sheet.pop("wiki_title", None)
    if identity.get("minor"):
        sheet["minor"] = True


def create(conn, owner, body, written, *, identity=None, mode="auto"):
    source = None
    sheet = {}
    if body.source_card_id:
        source = source_card(conn, owner, body)
        if conn.execute("SELECT 1 FROM character_catalog_instances WHERE card_id=?", (source["id"],)).fetchone():
            raise GameError.conflict("already_cataloged", "Este NPC já pertence ao catálogo.")
        sheet = _identity_sheet(source)
        visual = {key: sheet[key] for key in ("appearance", "body") if sheet.get(key)}
        if visual:
            sheet["catalog_visual_identity"] = visual
    if body.public_figure:
        sheet["real_person"] = True
    sheet.update(catalog_public_figure=body.public_figure, catalog_brief=body.brief, catalog_references=body.references)
    title = body.name or (source or {}).get("title") or body.brief[:160]
    if identity:
        _set_identity(sheet, identity, mode)
        title = (identity["name"] or title)[:160]
        sheet["catalog_identity_input"] = title
        if body.name and body.name != title and len(body.name.split()) > 1:
            sheet["catalog_brief"] = "\n".join(value for value in (body.name, body.brief) if value)[:4000]
    elif source and sheet.get("real_person") and not body.public_figure:
        sheet["catalog_identity_kind"] = "private"
    sheet["catalog_auto_prepare"] = body.prepare
    voice = _voice(conn, owner, body.voice if body.voice is not None else (source or {}).get("voice"))
    if body.voice and not voice:
        require_voice(conn, owner, body.voice)
    studio = _studio(conn, owner)
    card = db.insert_card(conn, studio, title=title, type="character", triggers=[title],
                          entry=sheet["catalog_brief"], voice=voice, sheet=json.dumps(sheet, ensure_ascii=False))
    conn.execute("INSERT INTO character_catalog(card_id) VALUES(?)", (card["id"],))
    if source:
        card = _copy_assets(conn, source, card, sheet, written)
        _instance(conn, card["id"], source["adventure_id"], source["id"])
        if sheet.get("catalog_identity_kind") == "private":
            source_sheet = likeness.sheet_of(source)
            source_sheet["catalog_identity_kind"] = "private"
            db.update_card(conn, source["adventure_id"], source["id"], {"sheet": json.dumps(source_sheet)})
    if body.prepare and (not catalog_preparation.needs_references(sheet) or body.references):
        return prepare(conn, owner, card["id"])
    return _entry(conn, owner, card)


def prepare(conn, owner, entry_id):
    card = _catalog_card(conn, owner, entry_id)
    sheet = likeness.sheet_of(card)
    if catalog_preparation.needs_references(sheet) and not sheet.get("catalog_references"):
        raise GameError.conflict("references_required", "Envie uma foto, um vídeo ou link, ou descreva a aparência ou personalidade.")
    catalog_preparation.enqueue(conn, card["adventure_id"], card["id"])
    return _entry(conn, owner, _catalog_card(conn, owner, entry_id))


def identity_inputs(conn, owner, entry_id):
    card = _catalog_card(conn, owner, entry_id)
    sheet = likeness.sheet_of(card)
    return (sheet.get("catalog_identity_input") or card["title"], sheet.get("catalog_brief", ""),
            sheet.get("catalog_identity_mode", "auto"), sheet.get("catalog_identity_kind"))


def updated_identity_inputs(previous, changes):
    name, brief, mode, kind = previous
    if "identity_mode" in changes and (changes["identity_mode"] != mode or kind == "unknown"):
        return name, changes.get("brief", brief), changes["identity_mode"]
    if kind in ("private", "unknown") and changes.get("brief", brief) != brief:
        return name, changes["brief"], ("private" if kind == "private" else mode)
    return None


def update(conn, owner, entry_id, changes, *, identity=None, previous=None):
    if previous and previous != identity_inputs(conn, owner, entry_id):
        raise GameError.conflict("catalog_changed", "O perfil mudou durante a edição. Atualize o catálogo e tente novamente.")

    card = _catalog_card(conn, owner, entry_id)
    sheet = likeness.sheet_of(card)
    automatic = sheet.get("catalog_auto_prepare") is True
    enabled = changes.get("auto_prepare", automatic)
    profile_changed = any(key in changes and changes[key] != sheet.get("catalog_" + key)
                          for key in ("brief", "references", "reference_description"))
    voice_changed = "voice" in changes and changes["voice"] != card["voice"]
    if voice_changed and changes["voice"]:
        require_voice(conn, owner, changes["voice"])
    if not (identity or profile_changed or voice_changed or enabled != automatic):
        return _entry(conn, owner, card)

    if automatic:
        catalog_preparation.disable(conn, card["adventure_id"], card["id"])
        sheet = likeness.sheet_of(_catalog_card(conn, owner, entry_id))
    updates = {}
    ref = sheet.get("reference") or {}
    if ("references" in changes and ref.get("source") == "catalog_reference"
            and ref.get("source_url") in (sheet.get("catalog_references") or [])
            and ref.get("source_url") not in changes["references"]):
        db.clear_card_portrait(conn, card["id"])
        for key in ("reference", "likeness", "catalog_photo_url", "catalog_photo_status", "look_lock"):
            sheet.pop(key, None)
        updates["portrait_prompt"] = ""
    if identity:
        mode = changes.get("identity_mode", sheet.get("catalog_identity_mode", "auto"))
        new_title = (identity["name"] or card["title"])[:160]
        if (identity["kind"] != sheet.get("catalog_identity_kind") or new_title != card["title"]):
            # As cópias nas aventuras conservam os próprios assets. A biblioteca
            # pode manter a foto manual, mas não deve reutilizar o retrato de um homônimo.
            db.clear_card_portrait(conn, card["id"])
            ref = sheet.get("reference") or {}
            if ref.get("source") == "upload":
                ref.pop("turnaround", None)
            else:
                sheet.pop("reference", None)
                sheet.pop("likeness", None)
            for key in ("catalog_photo_status", "catalog_photo_url", "real_name",
                        "catalog_visual_identity", "appearance", "body", "look_lock"):
                sheet.pop(key, None)
            updates.update(title=new_title, triggers=[new_title], portrait_prompt="")
        _set_identity(sheet, identity, mode)
        sheet["catalog_identity_input"] = new_title
    if identity or profile_changed:
        # Uma referência corrigida deixa de fundamentar texto ou fatos antigos.
        for key in (*_PREPARED_FIELDS, "catalog_sources", "catalog_career",
                    "catalog_researched_at", "catalog_profile_hash"):
            sheet.pop(key, None)
        for key in ("brief", "references", "reference_description"):
            if key in changes:
                sheet["catalog_" + key] = changes[key]
        updates["entry"] = "\n".join(filter(None, (sheet.get("catalog_brief"), sheet.get("catalog_reference_description"))))
    sheet["catalog_auto_prepare"] = enabled
    updates["sheet"] = json.dumps(sheet, ensure_ascii=False)
    if voice_changed:
        updates["voice"] = changes["voice"]
    if updates:
        db.update_card(conn, card["adventure_id"], card["id"], updates)
    if enabled and (not catalog_preparation.needs_references(sheet) or sheet.get("catalog_references")):
        return prepare(conn, owner, entry_id)
    return _entry(conn, owner, _catalog_card(conn, owner, entry_id))


def cast(conn, owner, adventure_id, entry_id, memory_card_id, written):
    _owned_story(conn, owner, adventure_id)
    template = _catalog_card(conn, owner, entry_id)
    params = (entry_id, owner, STUDIO)
    memory_source = None
    if memory_card_id:
        memory_source = conn.execute(_INSTANCES + " AND i.card_id=?", (*params, memory_card_id)).fetchone()
        if not memory_source:
            raise GameError.not_found("Origem das memórias não encontrada para este personagem.")
    existing = conn.execute(_INSTANCES + " AND i.adventure_id=?", (*params, adventure_id)).fetchone()
    if existing:
        return db.attach_portrait(conn, db.get_card(conn, adventure_id, existing["card_id"])), False
    if catalog_preparation.needs_references(likeness.sheet_of(template)):
        raise GameError.conflict("references_required", "O personagem precisa de referências antes de entrar na aventura.")
    # Um card reclassificado pelo editor deixa de integrar o elenco.
    conn.execute("DELETE FROM character_catalog_instances WHERE catalog_id=? AND adventure_id=?",
                 (entry_id, adventure_id))
    sheet = _identity_sheet(template, prepared=True)
    profile = likeness.sheet_of(template)
    if profile.get("catalog_identity_kind") in ("private", "unknown"):
        sheet["catalog_identity_kind"] = profile["catalog_identity_kind"]
    sheet["catalog_sources"] = _sources(profile)
    sheet["catalog_references"] = [u for u in _list(profile.get("catalog_references")) if public_url(u)]
    if profile.get("catalog_career"):
        sheet["catalog_career"] = _career(profile)
    for key in ("catalog_researched_at", "catalog_photo_status"):
        if isinstance(profile.get(key), str):
            sheet[key] = profile[key]
    card = db.insert_card(conn, adventure_id, title=template["title"], type="character",
                          triggers=[template["title"]], entry=template["entry"],
                          portrait_prompt=template["portrait_prompt"], voice=_voice(conn, owner, template["voice"]))
    card = _copy_assets(conn, template, card, sheet, written)
    _instance(conn, entry_id, adventure_id, card["id"])
    if memory_source:
        conn.execute(
            "INSERT INTO npc_memories(id,adventure_id,card_id,kind,text,mood,created_at)"
            " SELECT lower(hex(randomblob(16))),?,?,kind,text,mood,created_at FROM npc_memories"
            " WHERE adventure_id=? AND card_id=? ORDER BY created_at,rowid",
            (adventure_id, card["id"], memory_source["adventure_id"], memory_source["card_id"]),
        )
    events.record(conn, adventure_id, "card_created", {"card_id": card["id"]}, entity_id=card["id"])
    return db.attach_portrait(conn, card), True
