"""Assets derivados da ficha do NPC (v0.5.0).

Fluxo síncrono sobre o LLM efetivo:

- `enrich_card` — preenche a ficha estruturada (story_cards.sheet, JSON:
  appearance/body/clothing/class/personality/humor/speech/goals/background/
  lifestyle/habits/likes/sentiments/stats/notes) e o portrait_prompt a
  partir do entry + contexto da aventura. Cobre cards legados (aventuras
  já existentes) sob demanda.

Erros: LLM fora do ar → LlmError (mapeado p/ 503 pelas rotas); resposta sem
JSON parseável → GameError(503, generation_failed), mesmo contrato do jobs.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Any

from app import body_state, db, llm_client, stats as stats_mod
from app.errors import GameError

log = logging.getLogger("aidungeon.npc_assets")

STATS_KEYS = ("str", "dex", "con", "int", "wis", "cha")

SHEET_TEXT_FIELDS = (
    "appearance", "body", "clothing", "class", "personality", "humor", "speech",
    "goals", "background", "lifestyle", "habits", "likes", "sentiments", "notes",
)
LIFESIM_FIELDS = (
    "humor", "speech", "goals", "background", "lifestyle", "habits", "likes", "sentiments",
)
# Campos de texto que o LLM preenche. `class`, `status`, `notes` e `stats`
# sao deterministicos (ensure_sheet_complete) e nao entram aqui.
LLM_SHEET_FIELDS = (
    "appearance", "body", "clothing", "personality", "humor", "speech", "goals",
    "background", "lifestyle", "habits", "likes", "sentiments",
)
SHEET_FIELD_LIMITS = {"sentiments": 240}

_ENRICH_SYSTEM = """You build structured RPG character sheets for an interactive fiction game.
Given the character and the story context, output STRICT JSON (no markdown, no commentary) with exactly these keys:
{
  "appearance": "face, hair, eyes, distinguishing marks — vivid visual detail",
  "body": "build, height, skin, posture, physical condition",
  "clothing": "typical outfit, armor, accessories",
  "class": "role or profession in a few words, e.g. knight, thief, wizard, bard",
  "personality": "traits and mannerisms",
  "humor": "how they joke, what amuses them, what they find absurd",
  "speech": "how they talk: vocabulary, rhythm, verbal tics, nicknames, catchphrases",
  "goals": "what they want now and what they fear losing",
  "background": "2-3 sentences of history that explain the person",
  "lifestyle": "daily routine: where they wake, work, eat, sleep, who they live with",
  "habits": "repeatable tics: smokes, fidgets, counts things, whistles",
  "likes": "concrete likes and dislikes",
  "sentiments": "how they feel right now about who is in the scene and about the player; start with the feeling toward the player",
  "stats": {"str": 1-20, "dex": 1-20, "con": 1-20, "int": 1-20, "wis": 1-20, "cha": 1-20},
  "status": "alive, dead, missing or injured — only if the text establishes it",
  "notes": "abilities, secrets, plot-relevant facts (optional, short)",
  "portrait_prompt": "STRICTLY IN ENGLISH: one or two vivid sentences for a text-to-image model: physical appearance, hair, face, clothing, expression, bust/upper-body framing, neutral background — visual traits only, no names, no quotes"
}
Every key must be present. Use an empty string when a text field is unknown. status must be one of alive, dead, missing, injured. Base stats on the character concept (a frail wizard has low str, high int). Keep every text field to 1-2 sentences, except background (2-3 sentences). When [Web Research & Canon Facts] is provided, use those real facts faithfully for appearance, personality, speech, habits and background instead of inventing contradictory details. Never change an existing appearance, body or status unless the description or web research updates it. Output portrait_prompt strictly in English even when the other fields are in Portuguese. Output ONLY the JSON object."""


def _extract_json(text: str) -> dict:
    """Parse tolerante; recupera JSON truncado pelo teto de tokens."""
    cleaned = re.sub(r"```(?:json)?", "", text)
    start = cleaned.find("{")
    if start < 0:
        raise ValueError("resposta sem objeto JSON")
    try:
        obj, _ = json.JSONDecoder().raw_decode(cleaned[start:])
    except json.JSONDecodeError:
        from app.assistant import _salvage_truncated
        repaired = re.sub(r",\s*([}\]])", r"\1", cleaned[start:])
        try:
            obj, _ = json.JSONDecoder().raw_decode(repaired)
        except json.JSONDecodeError:
            obj = _salvage_truncated(cleaned)
            if obj is None:
                raise
    if not isinstance(obj, dict):
        raise ValueError("resposta não é um objeto JSON")
    return obj


def _generation_failed(detail: str) -> GameError:
    log.warning("npc_assets: falha ao interpretar resposta do LLM: %s", detail)
    return GameError(503, "generation_failed",
                     "A IA devolveu uma resposta ilegível. Tente novamente.")


def parse_sheet(raw: str) -> dict:
    """sheet armazenada (JSON ou '') → dict; tolerante a legado/inválido."""
    if not raw:
        return {}
    try:
        obj = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return obj if isinstance(obj, dict) else {}


def _field_text(key: str, value: str) -> str:
    """Corta humor/lifestyle/… no teto da chave. Campo vazio depois do strip sai."""
    text = value.strip()
    if key in LIFESIM_FIELDS:
        text = text[: SHEET_FIELD_LIMITS.get(key, 500)]
    return text


def _normalize_sheet(data: dict, previous: dict | None = None, *,
                     allow_visual_refresh: bool = False) -> dict:
    """Recorta o JSON do LLM para o contrato da ficha, preservando estado vivo."""
    known = set(SHEET_TEXT_FIELDS) | {
        "status", "stats", "bonds", "alignment", "relations", "conduct",
        "profile", "identity", "mana", "power", "poder", "real_person",
        "real_name", "wiki_title", "likeness", "minor", "age", "life",
        "reference",
    }
    sheet: dict[str, Any] = {}
    if isinstance(previous, dict):
        for key, value in previous.items():
            if key not in known:
                sheet[key] = value
    for key in (*SHEET_TEXT_FIELDS, "status"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            sheet[key] = _field_text(key, value)
    if sheet.get("status") not in ("alive", "dead", "missing", "injured"):
        sheet.pop("status", None)
    stats = data.get("stats")
    if isinstance(stats, dict):
        coerced = {}
        for key in STATS_KEYS:
            try:
                coerced[key] = max(1, min(20, int(stats.get(key))))
            except (TypeError, ValueError):
                continue
        if coerced:
            sheet["stats"] = coerced
    # A ficha já gravada é canônica: enriquecer de novo não troca o rosto,
    # não apaga a morte e não some com um fato antigo — exceto quando uma
    # pesquisa web/likeness acabou de trazer fatos reais (allow_visual_refresh).
    if previous:
        if not data.get("look_changed") and not allow_visual_refresh:
            for key in ("appearance", "body"):
                if previous.get(key):
                    sheet[key] = previous[key]
        else:
            for key in ("appearance", "body"):
                if not sheet.get(key) and previous.get(key):
                    sheet[key] = previous[key]
        if previous.get("status") and "status" not in sheet:
            sheet["status"] = previous["status"]
        if previous.get("class") and "class" not in sheet:
            sheet["class"] = previous["class"]
        if previous.get("notes") and previous["notes"] not in sheet.get("notes", ""):
            # Frase a frase: o bloco antigo colado inteiro repetia o que a
            # ficha nova já dizia com outras palavras.
            from app import text_facts
            sheet["notes"] = text_facts.append(
                sheet.get("notes", ""), text_facts.sentences(previous["notes"]), 1200)
        if previous.get("stats") and "stats" not in sheet:
            sheet["stats"] = previous["stats"]
        # Vínculo vivo (npc_bonds). O enriquecimento não reinventa o número:
        # o que o turno gravou continua na ficha.
        if isinstance(previous.get("bonds"), dict):
            sheet["bonds"] = previous["bonds"]
        if isinstance(previous.get("alignment"), str) and previous["alignment"].strip():
            sheet["alignment"] = previous["alignment"]
        if isinstance(previous.get("relations"), dict):
            sheet["relations"] = previous["relations"]
        if isinstance(previous.get("conduct"), dict):
            sheet["conduct"] = previous["conduct"]
        for key in ("profile", "identity", "mana", "power", "poder"):
            if key in previous and key not in sheet:
                sheet[key] = previous[key]
        # Pessoa real, referência e menor não saem quando a ficha é reescrita.
        for key in ("real_person", "real_name", "wiki_title", "likeness", "minor", "age",
                    "life", "reference"):
            if key in previous:
                sheet[key] = previous[key]
    return sheet


REGENERABLE_FIELDS = (
    "personality", "humor", "speech", "goals", "background",
    "lifestyle", "habits", "likes", "sentiments", "portrait_prompt",
)
SHEET_REGEN_FIELDS = tuple(key for key in REGENERABLE_FIELDS if key != "portrait_prompt")

_FIELD_SYSTEM = """You rewrite one field of an RPG character sheet.
Output STRICT JSON (no markdown, no commentary): {"value": "the new text"}.
One or two sentences. Use an empty string only when the field cannot be known.
Output ONLY the JSON object."""

_ALL_SYSTEM = """You rewrite the living parts of an RPG character sheet.
Output STRICT JSON (no markdown, no commentary) with exactly these keys, every one present
(use an empty string when unknown):
{
  "personality": "traits and mannerisms",
  "humor": "how they joke, what amuses them, what they find absurd",
  "speech": "how they talk: vocabulary, rhythm, verbal tics, nicknames, catchphrases",
  "goals": "what they want now and what they fear losing",
  "background": "2-3 sentences of history that explain the person",
  "lifestyle": "daily routine: where they wake, work, eat, sleep, who they live with",
  "habits": "repeatable tics: smokes, fidgets, counts things, whistles",
  "likes": "concrete likes and dislikes",
  "sentiments": "how they feel right now about who is in the scene and about the player"
}
Do not change appearance, body, clothing, status, stats, notes, or the description.
Output ONLY the JSON object."""


def _sheet_user(title: str, entry: str, sheet: dict, *, story: str = "",
                card_type: str = "") -> str:
    label = f"{title} ({card_type})" if card_type else title
    lines = []
    if story:
        lines.append(story)
    lines.append(f"Character: {label}")
    lines.append(f"Description: {(entry or '')[:1200]}")
    if sheet:
        lines.append(
            "Existing sheet (improve, don't contradict): "
            + json.dumps(sheet, ensure_ascii=False)[:800]
        )
    return "\n".join(lines)


def _complete_sheet(llm_cfg: dict, *, title: str, entry: str, sheet: dict,
                    transport: Any, role: str, story: str = "",
                    card_type: str = "",
                    allow_visual_refresh: bool = False) -> tuple[dict, str | None]:
    messages = [
        {"role": "system", "content": _ENRICH_SYSTEM},
        {"role": "user", "content": _sheet_user(
            title, entry, sheet, story=story, card_type=card_type)},
    ]
    content = llm_client.chat_completion(
        llm_cfg, messages, role=role, temperature=0.4, max_tokens=1200, transport=transport,
    )
    try:
        data = _extract_json(content)
    except (ValueError, TypeError) as exc:
        raise _generation_failed(str(exc)) from exc
    normalized = _normalize_sheet(data, sheet, allow_visual_refresh=allow_visual_refresh)
    if not normalized:
        raise _generation_failed("resposta sem campos de ficha aproveitáveis")
    prompt = data.get("portrait_prompt")
    portrait = prompt.strip() if isinstance(prompt, str) and prompt.strip() else None
    return normalized, portrait


def build_sheet(llm_cfg, *, title: str, entry: str = "", sheet: dict | None = None,
                transport=None, role: str = "assistant", story: str = "",
                card_type: str = "", allow_visual_refresh: bool = False) -> dict:
    """Gera a ficha completa de um NPC por LLM. Devolve o dict normalizado.

    `portrait_prompt`, quando o modelo devolve, vem na mesma dict para o
    caller gravar na coluna do card — não faz parte da ficha persistida.
    `story` e `card_type` só entram no prompt (o enrich precisa dos dois).
    """
    existing = sheet or {}
    normalized, portrait = _complete_sheet(
        llm_cfg, title=title, entry=entry, sheet=existing,
        transport=transport, role=role, story=story, card_type=card_type,
        allow_visual_refresh=allow_visual_refresh,
    )
    if portrait:
        normalized["portrait_prompt"] = portrait
    missing = [key for key in SHEET_TEXT_FIELDS if not _filled(normalized.get(key))]
    if missing:
        try:
            extra = fill_missing_fields(
                llm_cfg, title=title, entry=entry, sheet=normalized, missing=missing,
                transport=transport, role=role, story=story, card_type=card_type,
            )
        except Exception as exc:
            log.warning(
                "npc_assets: campos faltantes não preenchidos (%s): %s",
                ", ".join(missing), exc,
            )
        else:
            for key in missing:
                raw = extra.get(key)
                if isinstance(raw, str) and raw.strip():
                    normalized[key] = _field_text(key, raw)
    return normalized


def fill_missing_fields(llm_cfg, *, title: str, entry: str, sheet: dict,
                         missing: list[str], transport, role: str,
                         story: str = "", card_type: str = "") -> dict:
    """Uma chamada pedindo só o que a ficha deixou em branco.

    Devolve o dict cru do LLM (chave -> texto); quem chama decide o que
    gravar. `missing` limita o que o modelo pode inventar.
    """
    keys = ", ".join(missing)
    system = (
        "You fill ONLY these missing text fields of one character: "
        f"{keys}. "
        "Output STRICT JSON (no markdown, no commentary) whose keys are exactly "
        "the names above. Each value is one or two sentences "
        "(background may be 2-3). Use an empty string when unknown. "
        "Do not invent keys that were not requested. Output ONLY the JSON object."
    )
    user = _sheet_user(title, entry, sheet, story=story, card_type=card_type)
    user += f"\nFill only: {keys}"
    content = llm_client.chat_completion(
        llm_cfg,
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        role=role, temperature=0.5, max_tokens=600, transport=transport,
    )
    data = _extract_json(content)
    if not isinstance(data, dict):
        raise ValueError("resposta sem objeto JSON")
    return data


def _clip_role(prose: str) -> str:
    """Primeira frase curta vira a classe quando nenhuma palavra de ofício aparece."""
    first = (prose or "").strip().split("\n", 1)[0].strip()
    sentence = re.split(r"[.!?]", first, maxsplit=1)[0].strip()
    if not sentence or len(sentence) > 80:
        return ""
    return sentence


def ensure_sheet_complete(sheet: dict, *, entry: str = "", card: dict | None = None) -> dict:
    """Preenche status, stats, class e notes quando faltam. Não muta a entrada."""
    source = sheet if isinstance(sheet, dict) else {}
    out = dict(source)
    description = ""
    card_entry = ""
    if isinstance(card, dict):
        raw_description = card.get("description")
        raw_entry = card.get("entry")
        if isinstance(raw_description, str):
            description = raw_description
        if isinstance(raw_entry, str):
            card_entry = raw_entry
    # O texto do próprio card serve para inferir classe e atributos quando o
    # card não tem entry (ex.: ficha gerada por engano, só com a sheet).
    own = " ".join(
        str(out.get(field) or "").strip()
        for field in ("notes", "personality", "goals", "background",
                      "lifestyle", "habits", "likes", "sentiments", "speech", "humor")
    )
    prose_parts: list[str] = []
    for part in (entry, card_entry, description):
        part = part.strip() if part else ""
        if part and part not in prose_parts:
            prose_parts.append(part)
    prose = " ".join(prose_parts)
    # Arquétipo pode vir do texto da própria ficha; a primeira frase da prosa
    # (entry/descrição) só entra como classe quando nenhuma palavra de ofício
    # aparece.
    infer_text = " ".join(part for part in (prose, own) if part)
    role = out.get("class")
    if isinstance(role, str) and role.strip():
        out["class"] = role.strip()
    else:
        inferred = stats_mod.class_from_text(infer_text) or _clip_role(prose)
        if inferred:
            out["class"] = inferred
        else:
            out.pop("class", None)
    notes = out.get("notes")
    if not isinstance(notes, str) or not notes.strip():
        note_src = (entry or card_entry).strip()
        if note_src:
            out["notes"] = note_src[:500]
    status = out.get("status")
    if not isinstance(status, str) or not status.strip():
        out["status"] = "alive"
    raw_stats = out.get("stats") if isinstance(out.get("stats"), dict) else {}
    if not stats_mod.has_numeric_ability(raw_stats):
        extras = {
            key: value for key, value in raw_stats.items() if key not in stats_mod.ABILITIES
        }
        appearance = out.get("appearance") if isinstance(out.get("appearance"), str) else ""
        note_text = out.get("notes") if isinstance(out.get("notes"), str) else ""
        blob = " ".join(part.strip() for part in (appearance, note_text, prose, own)
                        if part.strip())
        out["stats"] = {
            **stats_mod.estimate_stats(blob, str(out.get("class") or "")),
            **extras,
        }
    return out


_PT_PROMPT_HINT = re.compile(
    r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]|"
    r"\b(?:cabelo|olhos|vestido|sorriso|cantora|mulher|homem|retrato|camisa|jaqueta|fundo neutro)\b",
    re.IGNORECASE,
)


def _ensure_english_portrait_prompt(prompt: str | None, llm_cfg: dict,
                                    transport: Any) -> str | None:
    if not prompt or not _PT_PROMPT_HINT.search(prompt):
        return prompt
    try:
        from app import image_english
        translated = image_english.render_english(
            prompt, transport=transport, llm_cfg=llm_cfg,
        )
        if translated and translated.strip():
            return translated.strip()[:500]
    except Exception as exc:
        log.debug("npc_assets: tradução do portrait_prompt indisponível (%s)", exc)
    return prompt


def enrich_card(conn, adv: dict, card: dict, llm_cfg: dict,
                transport: Any, *, role: str = "assistant",
                web_search: bool = False) -> dict:
    """LLM → ficha + portrait_prompt persistidos; devolve o card atualizado.

    Com web_search, pesquisa biografia/lore completo na web e, para personagens
    reais adultos, resolve automaticamente a foto de referência da Wikipedia.
    """
    existing = parse_sheet(card["sheet"])
    story = f"Story: {adv['title']} — {(adv.get('description') or '')[:600]}"
    web_sources: list[dict] = []
    likeness_resolved = False
    is_character = (card.get("type") or "") == "character"
    if web_search and existing.get("catalog_identity_kind") not in ("private", "unknown"):
        from app import web_search as web_search_mod
        if is_character:
            research = web_search_mod.research_character(
                card.get("title") or "",
                description=card.get("entry") or "",
                language="pt",
                max_results=5,
                transport=transport,
            )
            # Para pessoas reais adultas, baixa a foto de referência da Wikipedia
            # automaticamente (respeitando uploads manuais e bloqueio de menores).
            try:
                from app import likeness
                current_like = likeness.likeness_of(card)
                already_uploaded = bool(
                    current_like.get("verified_by_user")
                    and current_like.get("reference_image_path")
                )
                if not already_uploaded and not likeness.is_minor(card):
                    resolved = likeness.resolve_card(
                        conn, card,
                        hint=str(card.get("entry") or ""),
                        transport=transport,
                        llm_cfg=llm_cfg,
                    )
                    if resolved:
                        card = resolved
                        existing = parse_sheet(card.get("sheet") or "")
                        like_info = existing.get("likeness") if isinstance(existing.get("likeness"), dict) else {}
                        if like_info.get("reference_image_path"):
                            likeness_resolved = True
                            desc = str(like_info.get("descriptor") or "").strip()
                            page_url = str(like_info.get("page_url") or "").strip()
                            wiki_title = str(existing.get("wiki_title") or card.get("title") or "").strip()
                            if page_url and not any(s.get("url") == page_url for s in (research.get("sources") or [])):
                                web_sources.append({
                                    "title": f"{wiki_title} (Wikipedia · Foto de referência)",
                                    "url": page_url,
                                    "snippet": desc or "Foto oficial de referência baixada da Wikipedia.",
                                    "source": "wikipedia",
                                })
            except Exception as exc:
                log.debug("npc_assets: likeness automático não aplicável para '%s' (%s)", card.get("title"), exc)
        else:
            query = " ".join(part for part in (
                card.get("title") or "", card.get("entry") or "",
            ) if part).strip()
            research = web_search_mod.research_context(
                query, llm_cfg=llm_cfg, language="pt", mode="always",
                max_results=4, transport=transport,
            )
        for src in (research.get("sources") or []):
            if not any(s.get("url") == src.get("url") for s in web_sources):
                web_sources.append(src)
        if research.get("context_block"):
            story += "\n\n" + research["context_block"]
    built = build_sheet(
        llm_cfg, title=card["title"], entry=card.get("entry") or "",
        sheet=existing, transport=transport, role=role, story=story,
        card_type=card.get("type") or "",
        allow_visual_refresh=bool(web_search and (web_sources or likeness_resolved)),
    )
    portrait = _ensure_english_portrait_prompt(
        built.pop("portrait_prompt", None), llm_cfg, transport,
    )
    # O LLM pode omitir status, atributos ou classe: completa por aqui para
    # que a ficha saia sempre preenchida (ou estimada).
    sheet = ensure_sheet_complete(built, entry=card.get("entry") or "", card=card)
    fields: dict[str, Any] = {"sheet": json.dumps(sheet, ensure_ascii=False)}
    if portrait:
        fields["portrait_prompt"] = portrait
    updated = db.update_card(conn, adv["id"], card["id"], fields)
    log.info(
        "npc_assets: ficha enriquecida p/ card %s (%s) web=%s sources=%d likeness=%s",
        card["id"], card["title"], web_search, len(web_sources), likeness_resolved,
    )
    return {**updated, "web_sources": web_sources, "likeness_resolved": likeness_resolved}


def _regen_context(adv: dict, card: dict, sheet: dict) -> str:
    return (
        f"Story: {adv.get('title') or ''} — {(adv.get('description') or '')[:600]}\n"
        f"Character: {card.get('title') or ''}\n"
        f"Description: {(card.get('entry') or '')[:1200]}\n"
        f"Current sheet: {json.dumps(sheet, ensure_ascii=False)[:1200]}"
    )


def _filled(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def missing_sheet_fields(sheet: dict, fields: Any = None) -> list[str]:
    """Campos de texto da ficha que ainda estao em branco.

    Fonte unica do "o que falta": a auditoria e o job de ficha usam os dois
    a mesma lista, entao a pendencia e sempre a mesma.
    """
    source = sheet if isinstance(sheet, dict) else {}
    wanted = tuple(fields) if fields else SHEET_TEXT_FIELDS
    return [key for key in wanted if not _filled(source.get(key))]


def merge_filled_fields(sheet: dict, extra: dict, keys: Any) -> dict:
    """Grava em `sheet` so os campos pedidos que o LLM devolveu com texto.

    Nao muta a entrada: devolve uma copia. Campo em branco no LLM nao
    apaga o que a ficha ja tinha.
    """
    out = dict(sheet) if isinstance(sheet, dict) else {}
    for key in keys:
        raw = extra.get(key) if isinstance(extra, dict) else None
        if isinstance(raw, str) and raw.strip():
            out[key] = _field_text(key, raw)
    return out


def regenerate_card(conn, adv: dict, card: dict, llm_cfg: dict, *,
                    scope: str, field: str | None = None, overwrite: bool = False,
                    transport: Any = None, role: str = "assistant") -> dict:
    """Regenera um campo ou os 9 textos vivos. Não toca entry/rosto/status."""
    if scope == "field" and field not in REGENERABLE_FIELDS:
        raise GameError(422, "invalid_field", "Campo não regenerável.")
    if scope not in ("all", "field"):
        raise GameError(422, "invalid_field", "Campo não regenerável.")
    sheet = parse_sheet(card.get("sheet") or "")
    context = _regen_context(adv, card, sheet)
    regenerated: list[str] = []
    skipped: list[str] = []
    fields: dict[str, Any] = {}
    try:
        if scope == "field":
            content = llm_client.chat_completion(
                llm_cfg,
                [{"role": "system", "content": _FIELD_SYSTEM},
                 {"role": "user", "content": f"{context}\nField to rewrite: {field}"}],
                role=role, temperature=0.4, max_tokens=300, transport=transport,
            )
            data = _extract_json(content)
            raw = data.get("value") if isinstance(data, dict) else None
            text = _field_text(field, raw) if isinstance(raw, str) and field != "portrait_prompt" else ""
            if field == "portrait_prompt" and isinstance(raw, str):
                text = raw.strip()[:500]
            if text:
                if field == "portrait_prompt":
                    fields["portrait_prompt"] = text
                else:
                    sheet[field] = text
                    fields["sheet"] = json.dumps(sheet, ensure_ascii=False)
                regenerated.append(field)
            else:
                skipped.append(field)
        else:
            content = llm_client.chat_completion(
                llm_cfg,
                [{"role": "system", "content": _ALL_SYSTEM},
                 {"role": "user", "content": context}],
                role=role, temperature=0.4, max_tokens=600, transport=transport,
            )
            data = _extract_json(content)
            for key in SHEET_REGEN_FIELDS:
                if _filled(sheet.get(key)) and not overwrite:
                    skipped.append(key)
                    continue
                raw = data.get(key) if isinstance(data, dict) else None
                text = _field_text(key, raw) if isinstance(raw, str) else ""
                if not text:
                    skipped.append(key)
                    continue
                sheet[key] = text
                regenerated.append(key)
            if regenerated:
                fields["sheet"] = json.dumps(sheet, ensure_ascii=False)
    except GameError:
        raise
    except (ValueError, TypeError) as exc:
        raise _generation_failed(str(exc)) from exc
    updated = card
    if fields:
        saved = db.update_card(conn, adv["id"], card["id"], fields)
        if saved:
            updated = saved
    return {
        "card": db.attach_portrait(conn, updated),
        "regenerated": regenerated,
        "skipped": skipped,
    }


def sheet_context(raw_sheet: str, *, include_identity: bool = True) -> str:
    """Resumo textual da ficha p/ compor prompts de retrato ('' se ausente)."""
    sheet = parse_sheet(raw_sheet)
    if not sheet:
        return ""
    keys = ("appearance", "body", "clothing") if include_identity else ("clothing",)
    parts = [f"{key}: {sheet[key]}" for key in keys if sheet.get(key)]
    if sheet.get("current_outfit"):
        parts.append(f"current outfit: {sheet['current_outfit']}")
    if sheet.get("expression"):
        parts.append(f"expression: {sheet['expression']}")
    wounds = body_state.visual_prompt(sheet.get("body_state"), portrait=True)
    if wounds:
        parts.append(f"current visible condition: {wounds}")
    return "\n".join(parts)


_OUTFIT_WORDS = (
    "dress", "gown", "shirt", "armor", "armour", "outfit", "wearing",
    "clothed", "robe", "robes", "lace", "vestido", "roupa", "camis",
    "tunic", "túnica", "tunica", "coat", "jacket", "suit", "lingerie",
    "bra", "panties", "jeans", "skirt", "uniform", "cloak", "cape",
    "silk", "plate", "helmet", "helm", "boots", "boot", "glove", "casaco",
    "choker", "necklace", "heel", "heels", "stocking", "corset", "colar",
    "garment", "garments", "attire", "sleeve", "sleeves", "sock", "socks",
    "scarf", "belt", "buttons", "hem", "vestes", "veste", "seda", "transluc",
    "vestindo", "vestia", "usando", "usava", "trajando", "trajava",
    "terno", "ternos", "gravata", "camisa", "calça", "calca", "sapato",
    "sapatos", "blusa", "saia", "meia", "meias", "luvas", "manto",
    "uniforme", "sobretudo", "jaqueta",
)

# Enquadramento de retrato. Na cena ele puxa um busto e apaga o gesto.
_FRAMING_WORDS = (
    "bust", "portrait", "headshot", "close-up", "closeup", "background",
    "captured", "framing", "body shot", "medium shot", "waist-up", "waist up",
    "head and shoulders",
)
# O que sobra de "framed in a bust portrait against a neutral background"
# depois de tirar o busto e o fundo: "framed in".
_FRAMING_LEFTOVER = re.compile(
    r"(?i)^(?:framed|shown|depicted|presented|pictured|composed|rendered|seen|set)"
    r"(?:\s+(?:in|as|from|with|within|against|on))?(?:\s+(?:an?|the))?$"
)

# Negative quando o card já tem rosto. Não lista a roupa: cena nua pode trocá-la.
IDENTITY_NEGATIVE = (
    "different person, wrong hair color, wrong skin tone, extra unnamed person, "
    "extra people, crowd, background people, patrons, bystanders, onlookers"
)

_HAIR_COLORS = (
    "black", "blonde", "brown", "red", "white", "gray", "grey", "silver",
    "auburn", "ginger", "dark",
)

# Frases da ficha em português. O CLIP do SDXL ignora "pele pálida" e pinta
# outra pessoa; a mesma ficha vira pele, cabelo e porte em inglês.
_PT_LOOK_PHRASES = (
    ("cabelos pretos longos e lisos", "long straight black hair"),
    ("cabelo preto longo e liso", "long straight black hair"),
    ("cabelos longos e lisos", "long straight hair"),
    ("cabelos pretos longos", "long black hair"),
    ("cabelos loiros longos", "long blonde hair"),
    ("cabelos ruivos longos", "long red hair"),
    ("pele palida como marmore", "pale marble skin"),
    ("pele palida", "pale skin"),
    ("pele morena", "brown skin"),
    ("pele negra", "dark skin"),
    ("pele branca", "fair skin"),
    ("labios vermelhos", "red lips"),
    ("olhos escuros", "dark eyes"),
    ("olhos verdes", "green eyes"),
    ("olhos azuis", "blue eyes"),
    ("olhos castanhos", "brown eyes"),
    ("cabelos pretos", "black hair"),
    ("cabelos loiros", "blonde hair"),
    ("cabelos ruivos", "red hair"),
    ("cabelos castanhos", "brown hair"),
    ("cabelos cacheados", "curly hair"),
    ("cabelos lisos", "straight hair"),
    ("cabelo flutuando como estrelas", "hair floating like stars"),
    ("cabelos flutuando como estrelas", "hair floating like stars"),
    ("cabelo flutuando", "floating hair"),
    ("olhos de ambar", "amber eyes"),
    ("olhos cor de ambar", "amber eyes"),
    ("vestes translucidas", "translucent garments"),
    ("veste translucida", "translucent garment"),
    ("vestes de seda", "silk garments"),
    ("veste de seda", "silk garment"),
    ("magro", "slim"),
    ("agil", "agile"),
    ("armadura", "armor"),
    ("estrutura fina mas atletica", "slim athletic build"),
    ("postura elegante", "elegant posture"),
    ("jovem adulta", "young adult woman"),
    ("jovem adulto", "young adult man"),
)

_PT_WORD = re.compile(
    r"(?<!\w)(?:pele|cabelo|cabelos|olhos|olho|labios|boca|vestido|estrutura|"
    r"atletica|palida|pretos|preto|preta|lisos|liso|cachead\w*|ruivos|ruivo|"
    r"loiros|loiro|morena|moreno|sobrancelha|nariz|postura|magro|agil|vestes|"
    r"veste|translucid\w*|ambar|flutuando|armadura|elegante|terno|ternos|gravata|"
    r"camisa|calca|saias?|blusas?|sapatos?|manto|jaqueta|sobretudo|uniforme|"
    r"vestindo|vestia|usando|usava|trajando|trajava|seda|couro|algodao|brancos?|"
    r"brancas?|vermelhos?|vermelhas?|azuis?|verdes?|cinza|escuros?|claras?|"
    r"claros?)(?!\w)"
)


def _fold(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(ascii_text.casefold().split())


def _looks_portuguese(text: str) -> bool:
    if re.search(r"[áàâãéêíóôõúçÁÀÂÃÉÊÍÓÔÕÚÇ]", text or ""):
        return True
    return _PT_WORD.search(_fold(text)) is not None


_LEADING_JUNK = re.compile(r"^[\s,;.:]+")
_DANGLING_TAIL = re.compile(
    r"(?i)\s+(?:with|on|in|at|of|against|over|and|to|from|a|an|the)$"
)


def _trim_part(part: str) -> str:
    """Limpa a sobra de pontuação e a preposição que ficou pendurada."""
    bit = " ".join((part or "").split())
    bit = _LEADING_JUNK.sub("", bit)
    bit = _DANGLING_TAIL.sub("", bit)
    return bit.strip(" ,;:.")


def _clip(text: str, limit: int = 240) -> str:
    """Corta no limite sem deixar palavra pela metade."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    return (cut[:space] if space > 0 else cut).rstrip(" ,;:.")


def _drop_clauses(text: str, words: tuple[str, ...], *, cut: re.Pattern[str] | None = None) -> str:
    kept: list[str] = []
    for part in re.split(r"[,;]", text or ""):
        if cut is not None:
            part = cut.split(part, maxsplit=1)[0]
        folded = part.casefold()
        if any(re.search(rf"(?<!\w){re.escape(word)}", folded) for word in words):
            continue
        bit = _trim_part(part)
        if bit:
            kept.append(bit)
    return ", ".join(kept)


_OUTFIT_PHRASE = re.compile(
    r"(?i)\b(?:wearing|wears|wear|wore|dressed in|clad in|clothed in|covered (?:in|with)|"
    r"vestindo|vestia|usando|usava|trajando|trajava)\b[^.;,]*"
)


def without_outfit(text: str) -> str:
    """Tira o trecho de roupa. O rosto fica, para a cena nua não herdar o vestido.

    A frase de roupa sai inteira: o resto do retrato (cabelo, olhos, porte)
    sobrevive, senão a cena nua pinta outra pessoa.
    """
    trimmed = _OUTFIT_PHRASE.sub("", text or "")
    return _drop_clauses(trimmed, tuple(word for word in _OUTFIT_WORDS if word != "wearing"))


def current_outfit_text(card: dict | None) -> str:
    """Roupa atual em inglês curto, do estado vivo ou do retrato.

    A ficha em português não serve ao renderizador; nesse caso o retrato
    (que já tem a roupa em inglês) é a fonte. Sem roupa conhecida, vazio.
    """
    if not card:
        return ""
    sheet = parse_sheet(card.get("sheet") or "")
    # Sem roupa da história, a roupa padrão travada (peças da referência).
    lock = sheet.get("outfit_lock")
    current = sheet.get("current_outfit")
    if (not (isinstance(current, str) and current.strip()) and isinstance(lock, dict)
            and isinstance(lock.get("top"), str) and lock["top"].strip()):
        return _clip(" ".join(lock["top"].split()).strip(" ,.;"), 90)
    for key in ("current_outfit", "clothing"):
        value = sheet.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        text = english_appearance(value)
        if _looks_portuguese(text):
            text = ""
        text = " ".join(text.split()).strip(" ,.;")
        text = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
        text = _clip(text, 90)
        if text:
            return text[:1].lower() + text[1:]
    prompt = " ".join(str(card.get("portrait_prompt") or "").split())
    match = _OUTFIT_PHRASE.search(prompt)
    if not match:
        return ""
    phrase = re.sub(
        r"(?i)^(?:wearing|wears|wear|wore|dressed\s+in|clad\s+in|clothed\s+in|"
        r"vestindo|vestia|usando|usava|trajando|trajava)\s+",
        "",
        match.group(0),
    )
    phrase = " ".join(phrase.split()).strip(" ,.;")
    if _looks_portuguese(phrase):
        return ""
    return _clip(phrase, 90)


_POSE_WORDS = (
    "pose", "poses", "posed", "posing", "resting", "rests", "rested",
    "chin", "hand on", "one hand", "leaning", "leans", "leaned",
    "sitting", "sits", "sat", "standing", "stands", "stood",
    "kneeling", "kneels", "knelt", "looking", "gazing", "facing",
    "turned", "smiling", "smile", "expression", "head tilted",
)
_POSE_CLAUSE = re.compile(
    r"(?i)(?:,|;|\band\b|\bwhile\b|\bwith\b)\s*[^.;,]*\b(?:"
    + "|".join(re.escape(word) for word in _POSE_WORDS)
    + r")\b[^.;,]*"
)


def without_pose(text: str) -> str:
    """Tira pose de retrato da identidade. A pose da cena vem da ação."""
    parts: list[str] = []
    for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
        cleaned = _POSE_CLAUSE.sub("", sentence)
        cleaned = re.sub(
            r"(?i)\b(?:poses?|posing|resting|standing|sitting|kneeling|"
            r"leaning|looking|gazing|facing|smiling)\b[^.;,]*",
            "",
            cleaned,
        )
        # Pronome que sobra depois de tirar a pose ("..., She.").
        cleaned = re.sub(
            r"(?i)(?:^|[,;])\s*(?:she|he|they|it)\s*(?=$|[,;.])", "", cleaned
        )
        cleaned = re.sub(
            r"(?i),\s*(she|he|they|it)\b",
            lambda match: ", " + match.group(1).lower(),
            cleaned,
        )
        cleaned = " ".join(cleaned.split()).strip(" ,.;")
        if cleaned:
            parts.append(cleaned)
    return ", ".join(parts)


_PORTRAIT_OF = re.compile(
    r"(?i)^(?:a\s+|an\s+)?(?:bust\s+|headshot\s+|close-up\s+|closeup\s+)?portrait\s+of\s+"
)


_BACKGROUND_PHRASE = re.compile(
    r"(?i)\s+(?:against|on|over|with|in|before|behind)\s+(?:an?|the)\s+"
    r"[\w-]*(?:\s+[\w-]+){0,2}?\s*background\b"
    r"|(?:^|\s+)(?:[\w-]+\s+){0,2}?background\b"
)


_LIGHTING_PHRASE = re.compile(
    r"(?i)\b(?:soft|studio|natural|dramatic|cinematic|warm|cool|dim|bright|moody)\s+"
    r"(?:studio\s+)?light(?:ing)?\b[^.;,]*"
)


def without_framing(text: str) -> str:
    """Tira 'bust portrait' e o fundo neutro. O rosto depois de 'portrait of' fica.

    O fundo sai com a frase, nao com a clausula: a roupa e o cabelo do retrato
    precisam sobreviver para a cena vestir a personagem como a ficha manda.
    """
    kept: list[str] = []
    for part in re.split(r"[,;]", text or ""):
        part = _PORTRAIT_OF.sub("", part.strip())
        part = _BACKGROUND_PHRASE.sub("", part)
        part = _LIGHTING_PHRASE.sub("", part)
        part = re.split(
            r"(?i)\b(?:captured|bust|headshot|close-up|closeup)\b",
            part,
            maxsplit=1,
        )[0]
        folded = part.casefold()
        if any(re.search(rf"(?<!\w){re.escape(word)}", folded) for word in _FRAMING_WORDS):
            continue
        bit = _trim_part(part)
        if bit.casefold() in {"she", "he", "they", "it", "her", "his", "their"}:
            continue
        if _FRAMING_LEFTOVER.match(bit):
            continue
        if bit:
            kept.append(bit)
    return ", ".join(kept)


def english_appearance(text: str) -> str:
    """Aparência em inglês curto. Texto que já está em inglês passa inteiro.

    Ficha em português não entra no prompt: o modelo pinta um estranho.
    """
    raw = " ".join((text or "").split())
    if not raw or not _looks_portuguese(raw):
        return raw
    folded = _fold(raw)
    hits: list[tuple[int, str]] = []
    occupied = [False] * len(folded)
    phrases = sorted(_PT_LOOK_PHRASES, key=lambda item: len(item[0]), reverse=True)
    for phrase, english in phrases:
        start = 0
        while True:
            at = folded.find(phrase, start)
            if at < 0:
                break
            end = at + len(phrase)
            if not any(occupied[at:end]):
                hits.append((at, english))
                for index in range(at, end):
                    occupied[index] = True
            start = end
    hits.sort(key=lambda item: item[0])
    # Cláusula que já está em inglês fica. O resto em português não entra.
    kept = [english for _, english in hits]
    for part in re.split(r"[,;]", raw):
        bit = " ".join(part.split())
        if bit and not _looks_portuguese(bit):
            kept.append(bit)
    return ", ".join(dict.fromkeys(kept))


def _portrait_face(card: dict) -> str:
    prompt = " ".join(str(card.get("portrait_prompt") or "").split())
    if not prompt:
        return ""
    return _clip(without_pose(without_framing(without_outfit(prompt))))


def _sheet_person_parts(card: dict) -> list[str]:
    sheet = parse_sheet(card.get("sheet") or "")
    parts: list[str] = []
    for key in ("appearance", "body"):
        value = sheet.get(key)
        if not isinstance(value, str) or not value.strip():
            continue
        text = without_pose(
            without_framing(without_outfit(english_appearance(value)))
        )
        if text:
            parts.append(text)
    return parts


def _hair_colors(text: str) -> set[str]:
    found: set[str] = set()
    folded = (text or "").casefold()
    for match in re.finditer(r"(?<!\w)hair(?:ed)?(?!\w)", folded):
        window = folded[max(0, match.start() - 32):match.end() + 8]
        for color in _HAIR_COLORS:
            if re.search(rf"(?<!\w){color}(?!\w)", window):
                found.add(color)
    return found


def _has_face(text: str) -> bool:
    return re.search(
        r"(?<!\w)(?:hair|haired|skin|eyes|eye)(?!\w)",
        text or "",
        re.IGNORECASE,
    ) is not None


def _covered(part: str, blob: str) -> bool:
    """True se cada palavra do trecho já está no outro texto."""
    blob_l = (blob or "").casefold()
    tokens = re.findall(r"[^\W\d_]{4,}", (part or "").casefold())
    if not tokens:
        return True
    return all(
        re.search(rf"(?<!\w){re.escape(token)}(?!\w)", blob_l) for token in tokens
    )


_BODY_BUILD = (
    "build", "body", "skin", "complexion", "shoulders", "collarbones",
    "collarbone", "waist", "hips", "athletic", "slender", "slim",
    "muscular", "curvy", "posture", "torso", "frame", "physique",
)


def _clause_with(part: str, words: tuple[str, ...]) -> str:
    """Primeira oração que fala de corpo/porte, sem arrastar rosto e roupa."""
    for clause in re.split(r"[,;]", part or ""):
        folded = clause.casefold()
        if any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", folded)
               for word in words):
            bit = _trim_part(clause)
            if bit:
                return bit
    return ""


def _is_body_part(part: str) -> bool:
    return bool(_clause_with(part, _BODY_BUILD))


def identity_bits(card: dict) -> list[str]:
    """Rosto, cabelo, pele e porte. Sem a roupa, em palavras que o CLIP lê.

    A cor de cabelo do retrato aceito vence a ficha. A ficha em português
    entra traduzida e só acrescenta o que o retrato não contradiz (porte, tom
    de pele). Sem isso o See nu repetia a ficha crua no fim do bloco e o
    modelo pintava outra mulher.
    """
    portrait = _portrait_face(card)
    portrait_colors = _hair_colors(portrait)
    agreed: list[str] = []
    for part in _sheet_person_parts(card):
        colors = _hair_colors(part)
        if portrait_colors and colors and colors.isdisjoint(portrait_colors):
            continue
        agreed.append(part)
    if portrait:
        # O retrato aceito é a âncora do rosto. A ficha só acrescenta o
        # porte/tom de pele que ele não cobre; repetir cabelo e olhos cria
        # uma segunda descrição concorrente que o CLIP pode escolher.
        extra = ""
        for part in agreed:
            if _covered(part, portrait):
                continue
            clause = _clause_with(part, _BODY_BUILD)
            if clause and not _covered(clause, portrait):
                extra = clause
                break
        return [bit for bit in (portrait, extra) if bit]
    return agreed


def scene_bits(card: dict, *, explicit: bool = False) -> list[str]:
    """O que a cena mostra da pessoa. Nudez não herda roupa nem busto."""
    if explicit:
        return identity_bits(card)
    bits: list[str] = []
    for bit in visual_bits(card):
        cleaned = without_framing(bit)
        if cleaned:
            bits.append(_clip(cleaned))
    return bits


def likeness_clause(cards: list[dict], *, explicit: bool = False) -> str:
    """Nome e rosto no começo do prompt. Vazio se ninguém tem visual ainda."""
    lines: list[str] = []
    any_bits = False
    for card in cards:
        bits = scene_bits(card, explicit=explicit)
        title = (card.get("title") or "").strip()
        if bits:
            any_bits = True
            line = f"{title}: " + "; ".join(bits) if title else "; ".join(bits)
        elif title:
            line = title
        else:
            continue
        status = parse_sheet(card.get("sheet") or "").get("status") or ""
        if isinstance(status, str) and status in ("dead", "missing", "injured"):
            line += f"; status {status}"
        lines.append(line)
    if not any_bits or not lines:
        return ""
    # Um personagem por frase: a descrição de cada um já tem vírgulas, e com
    # vírgula também entre os nomes o rosto de um ia parar no outro.
    return "exact likeness, " + ". ".join(lines)


def current_visual(card: dict) -> list[str]:
    """Estado que muda por turno: roupa atual, expressão e feridas visíveis."""
    sheet = parse_sheet(card.get("sheet") or "")
    bits: list[str] = []
    outfit = " ".join(str(sheet.get("current_outfit") or "").split())
    if outfit:
        bits.append("currently wearing " + outfit)
    expression = " ".join(str(sheet.get("expression") or "").split())
    if expression:
        bits.append(expression + " expression")
    wounds = body_state.visual_prompt(sheet.get("body_state"), portrait=False)
    if wounds:
        bits.append(wounds)
    return bits


def visual_bits(card: dict) -> list[str]:
    """O visual que a pintura tem de obedecer.

    O rosto do retrato aceito é a âncora; roupa atual, expressão e feridas
    visíveis são aplicados por cima, senão o See congela o primeiro turno.
    """
    prompt = " ".join(str(card.get("portrait_prompt") or "").split())
    if prompt:
        return [prompt, *current_visual(card)]
    sheet = parse_sheet(card.get("sheet") or "")
    bits = []
    for key in ("appearance", "body", "clothing"):
        value = sheet.get(key)
        if isinstance(value, str) and value.strip():
            bits.append(value.strip())
    bits.extend(current_visual(card))
    return bits


_VISUAL_STATE_KEYS = ("action", "emotion", "pose")
_ALIGNMENT_STAGES = ("aliado", "neutro", "desconfiado", "oposto")
_ALIGNMENT_LOOK = {
    "aliado": "warm allied stance",
    "neutro": "neutral stance",
    "desconfiado": "wary guarded stance",
    "oposto": "hostile opposing stance",
}


def _sheet_dict(card: dict) -> dict:
    """Ficha do card, seja dict já parseado ou JSON armazenado."""
    raw = card.get("sheet") if isinstance(card, dict) else None
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        return parse_sheet(raw)
    return {}


def visual_reaction(sheet: dict | None) -> dict[str, str]:
    """Ação, emoção e pose observáveis. Sem seq e sem números de vínculo."""
    if not isinstance(sheet, dict):
        return {}
    raw = sheet.get("visual_state")
    if not isinstance(raw, dict):
        return {}
    found: dict[str, str] = {}
    for key in _VISUAL_STATE_KEYS:
        raw_value = raw.get(key)
        if not isinstance(raw_value, str):
            continue
        text = _clip(" ".join(raw_value.split()), 120)
        if text:
            found[key] = text
    return found


def alignment_stage(sheet: dict | None) -> str:
    """Estágio público: aliado, neutro, desconfiado ou oposto. Sem o inteiro."""
    if not isinstance(sheet, dict):
        return ""
    raw = sheet.get("alignment")
    if isinstance(raw, dict):
        raw = raw.get("stage") or raw.get("alignment") or ""
    if not isinstance(raw, str):
        return ""
    stage = " ".join(raw.split()).casefold()
    if stage in _ALIGNMENT_STAGES:
        return stage
    return ""


def _reaction_bits(sheet: dict) -> list[str]:
    bits: list[str] = []
    reaction = visual_reaction(sheet)
    for key in _VISUAL_STATE_KEYS:
        if reaction.get(key):
            bits.append(f"{key}: {reaction[key]}")
    stage = alignment_stage(sheet)
    if stage:
        bits.append(f"alignment stage: {stage}, {_ALIGNMENT_LOOK[stage]}")
    return bits


def portrait_variant_prompt(card: dict) -> str:
    """Prompt do retrato do estado atual, mantendo identidade, enquadramento e âncora.

    Ação, emoção, pose e o estágio de alignment entram quando existem.
    O texto base (busto, rosto, cabelo) continua no fim, preso à âncora.
    """
    base = " ".join(str(card.get("portrait_prompt") or "").split())
    sheet = _sheet_dict(card)
    bits: list[str] = []
    if not base:
        for key in ("appearance", "body", "clothing"):
            value = sheet.get(key)
            if isinstance(value, str) and value.strip():
                bits.append(value.strip())
        if not bits:
            bits.append("bust portrait, upper body")
    outfit = " ".join(str(sheet.get("current_outfit") or "").split())
    if outfit:
        bits.append("currently wearing " + outfit)
    expression = " ".join(str(sheet.get("expression") or "").split())
    if expression:
        bits.append(expression + " expression")
    wounds = body_state.visual_prompt(sheet.get("body_state"), portrait=True)
    if wounds:
        bits.append(wounds + ", visible in portrait")
    bits.extend(_reaction_bits(sheet))
    if not bits:
        return base
    return (
        "; ".join(bits)
        + ". Keep this same person from the original portrait, face and hair: "
        + base
    ).strip(" ,;")


def portrait_state_key(card: dict, img_cfg: dict, *, image_style: str = "",
                       reference_bytes: bytes = b"") -> str:
    """Hash da aparência: variante, ficha, âncora, foto, estilo e modelo.

    `request_key` entra com prompt vazio e tamanho 0. O fingerprint é o que
    essa função inclui (provider, modelo, CLIP, VAE, sampler, shift), sem
    misturar o texto da cena. `visual_state` entra só com ação, emoção e
    pose; `alignment_stage` é o rótulo, nunca o inteiro de bonds. Um tick
    numérico sem estágio novo não muda a chave e não pede GPU.
    """
    import hashlib

    from app import image_client

    sheet = _sheet_dict(card)
    raw_sheet = card.get("sheet") or ""
    if isinstance(raw_sheet, dict):
        raw_sheet = json.dumps(raw_sheet, ensure_ascii=False)
    elif not isinstance(raw_sheet, str):
        raw_sheet = ""
    reaction = visual_reaction(sheet)
    stage = alignment_stage(sheet)
    blob = bytes(reference_bytes or b"")
    payload = {
        "portrait_variant_prompt": portrait_variant_prompt(card),
        "sheet_context": sheet_context(raw_sheet),
        "portrait_anchor_id": str(card.get("portrait_anchor_id") or ""),
        "reference_sha256": hashlib.sha256(blob).hexdigest(),
        "image_style": str(image_style or ""),
        "request_key": image_client.request_key(
            img_cfg, "", width=0, height=0, init_image=blob,
        ),
    }
    # Ausentes ficam de fora: a chave antiga continua válida e não pede GPU.
    if reaction:
        payload["visual_state"] = {key: reaction[key] for key in _VISUAL_STATE_KEYS if reaction.get(key)}
    if stage:
        payload["alignment_stage"] = stage
    payload["prompt_locale"] = "en"
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def portrait_image_for(card: dict, conn) -> dict | None:
    """Imagem de retrato que casa com o estado atual da ficha, se já existir."""
    key = str(card.get("portrait_state_key") or "")
    image_id = card.get("portrait_image_id")
    if key and image_id:
        image = db.get_image(conn, image_id)
        if image and image.get("cache_key") == key:
            return image
    return None


def ensure_portrait_prompt(conn, card: dict) -> dict:
    """Se a foto existe e o texto do retrato sumiu, copia o prompt da imagem.

    Sem isso o See pinta outra pessoa: sobrou a prosa e não o rosto já visto.
    """
    if " ".join(str(card.get("portrait_prompt") or "").split()):
        return card
    image_id = card.get("portrait_image_id")
    if not image_id:
        return card
    image = db.get_image(conn, image_id)
    prompt = " ".join(str((image or {}).get("prompt") or "").split())[:500]
    if not prompt:
        return card
    updated = db.update_card(
        conn, card["adventure_id"], card["id"], {"portrait_prompt": prompt},
    )
    if updated:
        card.update(updated)
    else:
        card["portrait_prompt"] = prompt
    return card


def card_canon_text(card: dict) -> str:
    """Texto do card para o narrador. Sem ficha, fica 'título: entry'.

    Status, rosto e atributos vêm antes da entry: o orçamento corta o fim,
    e morte ou aparência não podem ser a parte que some.
    """
    title = (card.get("title") or "").strip()
    entry = (card.get("entry") or "").strip()
    if title and entry:
        identity = f"{title}: {entry}"
    else:
        identity = title or entry
    sheet = parse_sheet(card.get("sheet") or "")
    # O portrait_prompt é legenda de retrato ("Bust portrait of...").
    # O narrador lê a ficha. A pintura continua usando o prompt do retrato.
    if not sheet:
        return identity
    first: list[str] = []
    status = sheet.get("status")
    if isinstance(status, str) and status.strip():
        first.append(f"Status: {status.strip()}")
    role = sheet.get("class")
    if isinstance(role, str) and role.strip():
        first.append(f"Class: {role.strip()}")
    life = sheet.get("life") if isinstance(sheet.get("life"), dict) else {}
    mood = life.get("mood")
    if isinstance(mood, str) and mood.strip():
        first.append(f"Mood: {mood.strip()}")
    activity = life.get("activity")
    if isinstance(activity, str) and activity.strip():
        first.append(f"Doing: {activity.strip()}")
    state = body_state.body_state_of(sheet)
    if state.get("pain"):
        first.append(f"Pain: {state['pain']}/10")
    expression = sheet.get("expression")
    if isinstance(expression, str) and expression.strip():
        first.append(f"Expression: {expression.strip()}")
    condition_text = body_state.condition_context(state, limit=6)
    if condition_text:
        first.append("Conditions: " + condition_text.replace("\n", " | "))
    current_outfit = sheet.get("current_outfit")
    if isinstance(current_outfit, str) and current_outfit.strip():
        first.append(f"Current outfit: {current_outfit.strip()}")
    for key, label in (
        ("appearance", "Appearance"),
        ("body", "Body"),
        ("clothing", "Clothing"),
        ("personality", "Personality"),
        ("humor", "Humor"),
        ("speech", "Speech"),
        ("goals", "Goals"),
        ("background", "Background"),
        ("lifestyle", "Lifestyle"),
        ("habits", "Habits"),
        ("likes", "Likes"),
        ("sentiments", "Sentiments"),
    ):
        value = sheet.get(key)
        if isinstance(value, str) and value.strip():
            first.append(f"{label}: {value.strip()}")
    stats = sheet.get("stats")
    if isinstance(stats, dict) and stats:
        bits = [f"{key} {stats[key]}" for key in STATS_KEYS if key in stats]
        if bits:
            first.append("Stats: " + ", ".join(bits))
    parts = list(first)
    if identity:
        parts.append(identity)
    notes = sheet.get("notes")
    if isinstance(notes, str) and notes.strip():
        parts.append(f"Notes: {notes.strip()}")
    return "\n".join(part for part in parts if part).strip()


# Palavra que indica que já existe um visual para pintar. Sem isso o primeiro
# retrato inventa um rosto e a âncora prende a cara errada.
_LOOK_WORDS = (
    "hair", "eye", "scar", "beard", "skin", "armor", "armour", "helm",
    "blonde", "redhead", "freckle", "tattoo",
    "cabelo", "olho", "cicatriz", "barba", "pele", "armadura", "elmo",
)


def has_visual(card: dict) -> bool:
    """True se a ficha, o prompt ou o entry já descrevem um corpo ou roupa."""
    sheet = parse_sheet(card.get("sheet") or "")
    blob = " ".join(
        str(sheet.get(key) or "") for key in ("appearance", "body", "clothing")
    )
    blob = f"{blob} {card.get('portrait_prompt') or ''} {card.get('entry') or ''}".lower()
    return any(word in blob for word in _LOOK_WORDS)


def mentioned_looks(cards: list[dict], text: str) -> list[str]:
    """Quem o texto cita e já tem um visual travado. Sem menção, não entra."""
    lines = []
    for card in cards:
        if (card.get("type") or "") != "character":
            continue
        names = [card.get("title") or "", *(card.get("triggers") or [])]
        if not any(_mentioned(text, name) for name in names):
            continue
        bits = visual_bits(card)
        if not bits:
            continue
        line = f"{card.get('title')}: " + _clip("; ".join(bits))
        status = parse_sheet(card.get("sheet") or "").get("status") or ""
        if status in ("dead", "missing", "injured"):
            line += f"; status {status}"
        lines.append(line)
    return lines


def character_canon(cards: list[dict], text: str) -> str:
    """Bloco para o modelo que resume a cena: a ficha vence a prosa."""
    lines = mentioned_looks(cards, text)
    if not lines:
        return ""
    return (
        "Character canon, mandatory whenever they are visible, overrides the prose: "
        + " | ".join(lines)
        + ". Same hair, face, age, build and clothing. Do not invent a different person."
    )


def _card_sex_blob(card: dict | None) -> str:
    if not card:
        return ""
    sheet = parse_sheet(card.get("sheet") or "")
    parts = [
        card.get("title") or "",
        card.get("entry") or "",
        card.get("portrait_prompt") or "",
    ]
    for key in ("appearance", "body", "clothing", "personality", "notes"):
        value = sheet.get(key)
        if isinstance(value, str):
            parts.append(value)
    return " ".join(str(part) for part in parts if part)


def _after_name(text: str, end: int) -> str:
    """Só o pronome que abre a frase seguinte, nunca o objeto da ação."""
    rest = text[end:end + 140]
    pieces = re.split(r"[.!?]", rest, maxsplit=1)
    if len(pieces) < 2:
        return ""
    word = pieces[1].lstrip().split(" ", 1)[0].strip(",;:")
    if word.casefold() in set(_FEMALE_WORD) | set(_MALE_WORD):
        return word
    return ""


def _sex_sides(text: str, name: str) -> tuple[str, str]:
    """(antes, depois) de cada menção. O pronome dela não vira o sexo de quem vem em seguida."""
    if not text or not name:
        return "", ""
    pattern = re.compile(r"(?<!\w)" + re.escape(name.strip()) + r"(?!\w)", re.IGNORECASE)
    before: list[str] = []
    after: list[str] = []
    for match in pattern.finditer(text):
        before.append(text[max(0, match.start() - 16):match.start()])
        after.append(_after_name(text, match.end()))
    return " ".join(before), " ".join(after)


def _word_hits(text: str, words: tuple[str, ...]) -> int:
    return sum(
        1 for word in words
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text or "", re.IGNORECASE)
    )


def sex_label(name: str, *blobs: str, card: dict | None = None) -> str:
    """'adult woman' ou 'adult man' quando o texto já disse o sexo. Senão vazio.

    O CLIP não lê 'ela'. Sem a palavra woman, um corpo nu vira homem.
    """
    name = " ".join((name or "").split())
    if len(name) < 3:
        return ""
    before, after = _sex_sides("\n".join(blobs), name)
    own = _card_sex_blob(card)
    own_female = _word_hits(own, _FEMALE_WORD)
    own_male = _word_hits(own, _MALE_WORD)
    if own_female > own_male:
        return "adult woman"
    if own_male > own_female:
        return "adult man"
    female = _word_hits(after, _FEMALE_WORD) + own_female
    male = _word_hits(after, _MALE_WORD) + own_male
    first = name.split()[0].casefold()
    if first in _FEMALE_TITLE:
        female += 2
    if first in _MALE_TITLE:
        male += 2
    if re.search(r"(?i)\b(?:" + "|".join(_FEMALE_TITLE) + r")\s+$", before):
        female += 2
    if re.search(r"(?i)\b(?:" + "|".join(_MALE_TITLE) + r")\s+$", before):
        male += 2
    if re.search(r"(?i)\b(?:a|da|na|pela|uma)\s+$", before):
        female += 2
    if re.search(r"(?i)\b(?:o|do|no|pelo|um)\s+$", before):
        male += 2
    if female > male and female:
        return "adult woman"
    if male > female and male:
        return "adult man"
    return ""


# Espécie vence "adult woman". Esse rótulo no começo do CLIP pinta um humano
# no epiCRealism, e sem roupa na frase o corpo sai nu.
_CREATURE_KINDS = (
    ("salamandra", "salamander"),
    ("salamander", "salamander"),
    ("amphibian", "amphibian"),
    ("anfíbio", "amphibian"),
    ("anfibio", "amphibian"),
    ("sapo", "frog"),
    ("frog", "frog"),
    ("grilo", "cricket"),
    ("cricket", "cricket"),
    ("inseto", "insect"),
    ("insect", "insect"),
    ("réptil", "reptile"),
    ("reptil", "reptile"),
    ("reptile", "reptile"),
    ("dragão", "dragon"),
    ("dragao", "dragon"),
    ("dragon", "dragon"),
    ("serpente", "snake"),
    ("snake", "snake"),
    ("serpent", "snake"),
)
# "cobra" também é verbo ("cobra um preço"): a Fada dos Espelhos virou cobra.
# Só vale como bicho depois de artigo ou preposição ("uma cobra", "da cobra").
_COBRA_NOUN = re.compile(
    r"(?i)(?<!\w)(?:uma|a|as|da|das|de|à|na|nas|pela|pelas|como|essa|esta|aquela|"
    r"grande|enorme|gigante)\s+cobras?(?!\w)")
# Bichos que também são apelido de gente ("Lobo do Mar", "Ladrão de Jibóia"):
# só contam quando a descrição visual do retrato, em inglês, diz o animal, ou
# quando o texto do card diz que é criatura/animal.
_VISUAL_CREATURES = (
    (("wolf", "lobo", "loba"), "wolf"),
    (("bear", "urso", "ursa"), "bear"),
    (("fox", "raposa"), "fox"),
    (("tiger", "tigre"), "tiger"),
    (("lion", "leão", "leao"), "lion"),
    (("horse", "cavalo", "égua", "egua"), "horse"),
    (("dog", "hound", "cão", "cao", "cachorro"), "dog"),
    (("cat", "gato", "gata"), "cat"),
    (("bird", "pássaro", "passaro", "ave", "corvo", "raven", "crow", "owl", "coruja"), "bird"),
    (("spider", "aranha"), "spider"),
    (("jibóia", "jiboia", "boa constrictor", "python"), "snake"),
)
_CREATURE_WORD = re.compile(
    r"(?i)(?<!\w)(?:criatura|animal|besta|fera|bicho|creature|beast|monster|monstro)(?!\w)")
CLOTHED_LOCK = "fully clothed, wearing clothes, covered torso"
CREATURE_LOCK = "natural hide covering the body, not bare human skin"
NUDITY_BAN = (
    "nude, naked, topless, bottomless, nudity, nipples, genitals, "
    "undressed, nsfw, bare breasts, exposed chest"
)
# Cena explícita: a roupa do elenco vestido não pode vazar para quem está nu.
# O Flux2 mantém calça e cueca quando o negativo não as nomeia, mesmo com
# "completely naked" no positivo. Esta lista é o que derrubou o thong nos
# testes reais com CFG 2.0.
EXPLICIT_CLOTHING_NEGATIVE = (
    "underwear, bra, panties, thong, bikini, lingerie, clothes, clothing, "
    "pants, shorts, skirt, dress"
)


def negative_without_nudity_ban(text: str) -> str:
    """Mantém outros negatives, mas nunca proíbe a nudez já autorizada."""
    banned = {part.casefold() for part in NUDITY_BAN.split(", ")}
    kept: list[str] = []
    for part in (text or "").split(","):
        cleaned = part.strip()
        key = cleaned.casefold()
        while key.startswith("(") and key.endswith(")"):
            key = key[1:-1].strip()
        weighted = re.fullmatch(
            r"\(?\s*(.*?)\s*:\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)\s*\)?",
            key,
        )
        if weighted:
            key = weighted.group(1).strip()
        if cleaned and key not in banned:
            kept.append(cleaned)
    return ", ".join(kept)


def creature_kind(card: dict | None = None, name: str = "") -> str:
    """Espécie não humana do card. Vazio se a ficha não diz."""
    sheet = parse_sheet((card or {}).get("sheet") or "") if card else {}
    parts = [
        (card or {}).get("title") or "",
        (card or {}).get("entry") or "",
        (card or {}).get("portrait_prompt") or "",
        name or "",
    ]
    for key in ("appearance", "class", "body"):
        value = sheet.get(key)
        if isinstance(value, str):
            parts.append(value)
    blob = " ".join(parts)
    for needle, kind in _CREATURE_KINDS:
        if re.search(r"(?<!\w)" + re.escape(needle) + r"(?!\w)", blob, re.IGNORECASE):
            return kind
    if _COBRA_NOUN.search(blob):
        return "snake"
    visual = (card or {}).get("portrait_prompt") or ""
    title = (card or {}).get("title") or name or ""
    described = " ".join(str(part) for part in parts[1:] if part)      # sem o título
    is_creature = bool(_CREATURE_WORD.search(described))
    for needles, kind in _VISUAL_CREATURES:
        pattern = r"(?i)(?<!\w)(?:" + "|".join(re.escape(n) for n in needles) + r")(?!\w)"
        # O bicho tem de estar no retrato ou no próprio nome de uma criatura.
        # Procurado no texto inteiro, a fada virou lobo porque o texto dela
        # cita o Lobo de Fogo.
        if re.search(pattern, visual) or (is_creature and re.search(pattern, title)):
            return kind
    return ""


# Bichos de corpo de bicho. As outras espécies (salamandra, dragão, réptil)
# podem ser personagens de corpo humano na história e seguem como estavam.
_ANIMALS = frozenset(kind for _needles, kind in _VISUAL_CREATURES)


def animal_kind(card: dict | None = None, name: str = "") -> str:
    """Espécie quando o personagem é um animal (lobo, urso, cão, ave…)."""
    kind = creature_kind(card, name)
    return kind if kind in _ANIMALS else ""


def split_cast(cards: list[dict]) -> tuple[list[dict], list[dict]]:
    """(pessoas, animais). Contado como "pessoa", o lobo virava uma quinta
    figura: 4 de 4 fundos numa cabana saíram com quatro humanos e um lobo, ou
    com um lobisomem sentado ao lado do lobo."""
    people = [card for card in cards if not animal_kind(card)]
    animals = [card for card in cards if animal_kind(card)]
    return people, animals


def count_phrase(people: int, animals: int) -> str:
    """ "3 people and 1 animal" """
    bits = []
    if people:
        bits.append(f"{people} {'person' if people == 1 else 'people'}")
    if animals:
        bits.append(f"{animals} {'animal' if animals == 1 else 'animals'}")
    return " and ".join(bits)


def coverage_lock(*cards: dict | None, explicit: bool = False) -> str:
    """Trava de corpo coberto. Cena nua de propósito não leva isto.

    Elenco misto: gente continua vestida e só o bicho leva a pelagem. Com uma
    criatura na cena a trava inteira virava "natural hide covering the body",
    também para as pessoas.
    """
    if explicit:
        return ""
    present = [card for card in cards if card]
    creatures = [card for card in present if creature_kind(card)]
    if not creatures:
        return CLOTHED_LOCK
    people = [card for card in present if card not in creatures]
    if not people:
        return CREATURE_LOCK
    def names(group: list[dict]) -> str:
        return ", ".join(" ".join(str(card.get("title") or "").split()) or "character"
                         for card in group)
    return (f"{names(people)}: {CLOTHED_LOCK}. "
            f"{names(creatures)}: {CREATURE_LOCK}")


_NO_OUTFIT = re.compile(
    r"(?i)^(?:no|not|none|nothing|unknown|unspecified|unchanged|same|n/?a|empty|undefined)\b"
    r"|\b(?:not|none|nothing|no\s+(?:clothing|clothes|outfit|garments?))\s+"
    r"(?:is\s+|was\s+|are\s+)?(?:described|specified|mentioned|stated|given|shown|known|visible)\b"
    r"|\bunknown\b")


def is_outfit(text: str) -> bool:
    """Falso para a não-resposta do modelo ("no clothing described", "unknown",
    "same as before"): gravada como roupa, o See pintava "now wearing no
    clothing described"."""
    text = " ".join(str(text or "").split())
    return bool(text) and not _NO_OUTFIT.search(text)


# "fairy on shoulder", "cat perched on her arm", "A Fada pousa no ombro dele":
# um ser pousado na pessoa. "wolf bite on left arm" não casa: depois do ser
# vem a marca, não a posição.
_BESIDE = (
    r"\s+(?:(?:is\s+|est[aá]\s+)?(?:perched|sitting|seated|resting|riding|standing|clinging|"
    r"hovering|flying|floating|pousad[ao]|sentad[ao]|pousa|senta|fica|descansa)\s+)?"
    r"(?:on|upon|atop|beside|near|behind|next\s+to|above|over|n[ao]s?|sobre|ao\s+lado)\b")
_BEING_BESIDE = re.compile(
    r"(?i)\b(?:fairy|pixie|sprite|imp|familiar|wolf|dog|cat|bird|owl|raven|crow|parrot|dragon|"
    r"snake|spider|rat|mouse|monkey|fox|bear|horse|creature|companion|pet|ghost|spirit|"
    r"man|woman|girl|boy|child|person|fada|lobo|gato|p[aá]ssaro|coruja|corvo|drag[aã]o|cobra)"
    + _BESIDE)


def other_names(card: dict, cards: list[dict]) -> list[str]:
    """Nomes, apelidos e espécie dos outros personagens, em minúsculas."""
    own = str(card.get("id"))
    names: list[str] = []
    for other in cards:
        if str(other.get("id")) == own or (other.get("type") or "character") != "character":
            continue
        names.extend(title_aliases(str(other.get("title") or "")))
        kind = creature_kind(other)
        if kind:
            names.append(kind)
    return [name.casefold() for name in names if len(name) >= 3]


def names_someone(text: str, names: list[str]) -> bool:
    """A marca cita outro personagem ("fairy on shoulder"): não é marca no
    corpo, é quem está ao lado. Pintada como marca, a fada virou um enfeite
    no ombro de duas pessoas."""
    low = " ".join(str(text or "").split()).casefold()
    if _BEING_BESIDE.search(low):
        return True
    # O nome sozinho não basta: "wolf bite on left arm" e "Bruno's blood on her
    # sleeve" são marcas de verdade que citam quem as causou.
    return any(re.search(rf"(?i)(?<![\wÀ-ÿ]){re.escape(name)}{_BESIDE}", low) for name in names)


_DRESSING = re.compile(r"(?i)\b(?:bandage[sd]?|bandaging|sling|splint|cast|gauze|tourniquet)\b")
_MARK_PLACE = re.compile(r"(?i)\s+on\s+(?:the\s+|his\s+|her\s+|their\s+)?")


def owned_mark(mark: str, owner: str, *, dressed: bool) -> str:
    """Marca com o nome do dono, para cena com mais gente.

    "white bandage on right forearm" na linha do Bruno, de casaco, foi pintada
    no braço nu da fada em 4 de 4 fundos. Com o nome no lugar do braço e o
    curativo "por cima da roupa", ficou no Bruno em 2 de 4: melhora, não resolve.
    """
    owner = " ".join(str(owner or "").split())
    if not owner or owner.casefold() in mark.casefold():
        return mark
    named, count = _MARK_PLACE.subn(f" on {owner}'s ", mark, count=1)
    if not count:
        named = f"{mark} on {owner}"
    if dressed and _DRESSING.search(mark):
        named += ", worn over the clothes"
    return named


_NUDE_OUTFIT_RE = re.compile(
    r"(?i)^(?:nude|naked|nu|nua|nus|nuas|pelad[oa]s?|sem\s+roupas?|unclothed|"
    r"undressed|completely\s+(?:nude|naked)|fully\s+(?:nude|naked)|nothing|"
    r"bare\s+skin)\b"
)


def is_nude_outfit(text: str) -> bool:
    """True when an outfit string actually records nudity ('naked', 'nude', 'sem roupa')."""
    clean = " ".join(str(text or "").split()).strip(" ,.;")
    return bool(clean and _NUDE_OUTFIT_RE.match(clean))


def story_state_bits(card: dict | None, *, limit: int = 80,
                     others: list[str] | None = None, owner: str = "") -> list[str]:
    """O que a história mudou nesta pessoa e a pintura tem de mostrar: roupa
    do momento e marcas visíveis. Só texto em inglês (o estado gravado em
    português não serve ao renderizador). Criatura não leva roupa.
    """
    if not card or creature_kind(card):
        return []
    sheet = parse_sheet(card.get("sheet") or "")
    bits = []
    outfit = " ".join(str(sheet.get("current_outfit") or "").split()).strip(" ,.;")
    # Português entra: o job traduz o prompt inteiro antes do Flux. Sem a
    # frase, a roupa da história (quase sempre gravada em pt-BR) sumia e a
    # referência vestia a pessoa com a roupa do retrato.
    if outfit and is_outfit(outfit) and not is_nude_outfit(outfit):
        bits.append(_clip("now wearing " + outfit, limit))
    marks = [
        mark for mark in body_state.visual_marks(sheet.get("body_state"), portrait=False)
        if not _looks_portuguese(mark) and not names_someone(mark, others or [])
    ]
    if owner:
        marks = [owned_mark(mark, owner, dressed=bool(bits)) for mark in marks]
    if marks:
        bits.append(_clip(", ".join(marks), limit + (40 if owner else 0)))
    return bits


_DANGLING = re.compile(r"(?i)(?:\s+(?:and|with|of|in|the|a|an|over|on))+$")
_GARMENT_NOUN = re.compile(
    r"(?i)\b(?:t-?shirts?|shirts?|tops?|camisoles?|blouses?|dress(?:es)?|gowns?|robes?|coats?|"
    r"jackets?|jumpsuits?|trousers|pants|jeans|skirts?|shorts|tunics?|armou?r|cloaks?|capes?|"
    r"hoodies?|sweaters?|vests?|suits?|uniforms?|overalls|leggings|kimonos?|raincoats?|"
    r"cardigans?|bodices?|corsets?|bikinis?|swimsuits?|aprons?|habits?|togas?)\b")
# Peças que não fecham a frase de uma roupa mas provam que o texto é roupa.
_WORN_NOUN = re.compile(
    r"(?i)\b(?:hats?|caps?|hoods?|helmets?|boots?|shoes?|sandals?|sneakers?|gloves?|scar(?:f|ves)|"
    r"shawls?|ponchos?|mantles?|blankets?|towels?|sheets?|pajamas?|pyjamas?|nightgowns?|"
    r"sleepwear|clothes|clothing|outfits?|garments?|costumes?|disguises?|masks?|veils?|"
    r"stockings?|socks?|belts?|ties?|waistcoats?|blazers?|parkas?|anoraks?|overcoats?|"
    r"trench\s?coats?|dungarees|breeches|chainmail|plate|leathers?|furs?|wraps?|sarongs?|"
    r"sar(?:i|ee)s?|tuxedos?|scrubs|rags)\b")


def names_garment(text: str) -> bool:
    """O texto cita uma peça de roupa. "bandaged arm" não cita: o See leu o
    braço enfaixado do pedido como a roupa do Bruno e tirou o casaco dele."""
    return bool(_GARMENT_NOUN.search(text or "") or _WORN_NOUN.search(text or ""))


def _fit_garment(piece: str, room: int) -> str:
    """Peça dentro de `room` sem perder a cor (no começo) nem o nome da peça.

    "light blue sheer floral-embroidered camisole top" → "light blue camisole
    top". Cortar no limite deixava "light blue sheer", sem dizer o que é.
    """
    nouns = list(_GARMENT_NOUN.finditer(piece))
    if nouns:
        piece = piece[:nouns[-1].end()]          # o que vem depois da peça é detalhe
    if len(piece) <= room:
        return piece
    words = piece.split()
    # "red and black plaid …": a cor composta fica inteira.
    lead = 3 if len(words) > 3 and words[1].lower() in ("and", "&") else 2
    for head, tail in ((lead, 2), (lead, 1), (1, 2), (1, 1), (0, 1)):
        if head + tail >= len(words):
            continue
        short = " ".join([*words[:head], *words[-tail:]])
        if len(short) <= room:
            return short
    return _DANGLING.sub("", _clip(piece, room)).strip()


def _short_garment(text: str) -> str:
    """ "camisole top with thin straps and floral embellishments" → "camisole top"."""
    text = " ".join(str(text or "").split()).strip(" ,.;")
    if not text or re.match(r"(?i)^(none|no|n/?a|nothing|bare ?foot)\b", text):
        return ""
    return re.split(r"(?i)\s+(?:with|featuring|that|which)\s+|,", text, maxsplit=1)[0].strip()


def own_outfit_bit(card: dict | None, *, limit: int = 80) -> str:
    """Roupa da própria referência, numa linha curta ("wearing …")."""
    if not card or creature_kind(card):
        return ""
    from app import look_lock, outfit_lock
    pieces = look_lock.visible_clothing(look_lock.current(card))
    lock = outfit_lock.current(card) or {}
    parts = []
    for key in ("top", "bottom"):
        piece = _short_garment(pieces.get(key) or lock.get(key) or "")
        if piece and not _looks_portuguese(piece):
            parts.append(piece)
    if not parts:
        return ""
    # Cada peça recebe a sua parte do limite: o corte no fim da frase deixava
    # "…camisole top and flowing petal and".
    room = max(16, (limit - len("wearing ") - 5 * (len(parts) - 1)) // len(parts))
    parts = [_fit_garment(piece, room) for piece in parts]
    return "wearing " + " and ".join(piece for piece in parts if piece)


def cast_state_bits(cards: list[dict], *, limit: int = 80) -> dict[str, list[str]]:
    """Estado de cada pessoa do elenco, por id do cartão.

    Quando a história trocou a roupa de alguém, quem não trocou também recebe
    a própria roupa por escrito. Sem isso a pessoa sem linha de roupa pegava a
    de outra: em 6 fundos de quatro personagens, a fada saiu duas vezes com o
    macacão da Marina e uma vez virou um segundo homem de camisa xadrez. Com a
    roupa de cada um escrita, 6 de 6 saíram certos.
    """
    several = len(cards) > 1
    bits = {str(card.get("id")): story_state_bits(
                card, limit=limit, others=other_names(card, cards),
                owner=str(card.get("title") or "") if several else "")
            for card in cards}
    changed = any(bit.startswith("now wearing") for found in bits.values() for bit in found)
    if not changed or len(cards) < 2:
        return bits
    for card in cards:
        found = bits[str(card.get("id"))]
        if any(bit.startswith("now wearing") for bit in found):
            continue
        own = own_outfit_bit(card, limit=limit)
        if own:
            bits[str(card.get("id"))] = [own, *found]
    return bits


STORY_STATE_NOTE = (
    "Paint each person's \"now wearing\" clothes and marks on that person only, "
    "not the outfit in their reference image")


def story_state_note(cards: list[dict]) -> str:
    """Frase curta que faz a roupa do momento vencer a da referência."""
    return STORY_STATE_NOTE if any(story_state_bits(card) for card in cards) else ""


_TITLE_STOP = {
    "a", "o", "as", "os", "da", "do", "das", "dos", "de", "di", "du",
    "the", "of", "and", "e", "em", "no", "na", "nos", "nas", "um", "uma",
    "ao", "à", "la", "le", "les", "el", "los", "las",
}


def _singular_forms(token: str) -> list[str]:
    """Formas singulares/bilingues para cartões coletivos ('Elves' -> 'Elf', 'Elfa')."""
    low = token.casefold()
    forms: list[str] = []
    if low == "elves":
        forms.extend(["Elf", "Elfa", "Elfas", "Elfo", "Elfos"])
    elif low in ("elfas", "elfos"):
        forms.extend(["Elfa", "Elfo", "Elf", "Elves"])
    elif low.endswith("ves") and len(token) >= 5:
        forms.append(token[:-3] + "f")
    elif low.endswith("s") and not low.endswith("ss") and len(token) >= 5:
        forms.append(token[:-1])
    return forms


def title_aliases(title: str) -> list[str]:
    """Título completo + o primeiro nome significativo (e singular se plural).

    "A Donzela da Noite" também é chamada de "Donzela" na fala do jogador.
    Sem esse alias, o pedido "donzela sem roupa" não encontrava o card e a
    cena saía vestida.
    """
    clean = " ".join(str(title or "").split())
    if not clean:
        return []
    names = [clean]
    for word in clean.split():
        token = word.strip(".,;:!?()[]{}'\"“”‘’")
        if (len(token) >= 4 and token[0].isupper()
                and token.casefold() not in _TITLE_STOP):
            names.append(token)
            names.extend(_singular_forms(token))
            break
    if len(clean.split()) == 1:
        names.extend(_singular_forms(clean))
    return list(dict.fromkeys(names))


def _nude_states(cards: list[dict], text: str, *,
                 include_sheet: bool = False) -> tuple[set[str], set[str]]:
    """Estados locais por card: nudez afirmada e nudez negada/roupa."""
    titles = [" ".join(str(card.get("title") or "").split()) for card in cards]
    short_aliases = [title_aliases(title)[1:] for title in titles]
    short_counts: dict[str, int] = {}
    for title, extras in zip(titles, short_aliases):
        if len(title.split()) == 1 and title:
            short_counts[title.casefold()] = short_counts.get(title.casefold(), 0) + 1
        for alias in extras:
            key = alias.casefold()
            short_counts[key] = short_counts.get(key, 0) + 1
    aliases: list[list[str]] = []
    for card, title, extras in zip(cards, titles, short_aliases):
        names = [
            title,
            *(card.get("aliases") or []),
            *(card.get("triggers") or []),
            *[alias for alias in extras if short_counts.get(alias.casefold()) == 1],
        ]
        aliases.append(list(dict.fromkeys(
            str(name) for name in names if len(str(name)) >= 3
        )))
    everyone = sorted({name for names in aliases for name in names},
                      key=len, reverse=True)
    if not everyone:
        return set(), set()
    states: dict[int, bool] = {}
    if include_sheet:
        for index, card in enumerate(cards):
            sheet = parse_sheet(card.get("sheet") or "")
            if is_nude_outfit(str(sheet.get("current_outfit") or "")):
                states[index] = False
    if not text:
        nude_titles = {titles[index] for index, covered_state in states.items()
                       if not covered_state and titles[index]}
        covered_titles = {titles[index] for index, covered_state in states.items()
                          if covered_state and titles[index]}
        return nude_titles, covered_titles
    # Quebra de linha separa quem fala de quem é narrado. Sem a marca, o
    # "\s+" dos padrões colava o fim de uma linha no nome que abre a seguinte:
    # "…e as deixo nuas" + "Caio observou…" despia o Caio.
    text = re.sub(r"[ \t]*\n+[ \t]*", " ¶\n", text)
    coordinated_names = "|".join(re.escape(name) for name in everyone)
    coordinated = rf"(?:\s*(?:,|and|e)\s*(?:{coordinated_names}))*"
    nude = (
        r"(?:naked|nudes?|nua?s?|nu|pelad[oa]s?|desnud[oa]s?|topless|"
        r"sem\s+roupas?|sem\s+nada|clothes\s+off|"
        r"(?:naked|nude|bare)\s+body|corpo\s+(?:nu|nua)|"
        r"tir(?:ar|a|ou|ando)\s+(?:a\s+|as\s+|sua\s+|suas\s+)?roupa|"
        r"despi(?:r|u|ndo)|despid[oa]s?)"
    )
    covered = (
        r"(?:clothed|dressed|vestid[oa]s?|cobert[oa]s?|wearing\s+clothes|"
        r"com\s+roupa|de\s+roupa|fully\s+dressed|"
        r"keeps?\s+(?:(?:her|his|their)\s+)?clothes\s+on)"
    )
    words = (
        "is", "are", "was", "were", "está", "estao", "estava", "estavam",
        "estão", "fica", "ficam", "now", "agora", "completely",
        "completamente", "totally", "totalmente", "already", "já", "finally",
        "finalmente", "both", "ambos", "and", "e", "the", "a", "o", "fully",
        "still", "ainda", "stay", "stays", "remain", "remains", "keep", "keeps",
        # Postura também é estado: "Caio stands nude" ficava de fora e a
        # cena o vestia contra a narração.
        "stand", "stands", "standing", "stood", "sit", "sits", "sitting", "sat",
        "lie", "lies", "lying", "lay", "kneel", "kneels", "kneeling", "knelt",
        "lean", "leans", "leaning", "recline", "reclines", "reclining",
        "pose", "poses", "posing", "appear", "appears", "appeared", "wait",
        "waits", "waiting", "walk", "walks", "walking", "tower", "towers",
        "not", "never", "no", "nao", "não", "nunca", "nem",
    )
    between = rf"(?P<between>(?:(?:{'|'.join(words)})\s+){{0,4}}?)"
    after_state = rf"(?:(?:{'|'.join(words)})\s+){{0,4}}?"
    state_verbs = (
        r"(?:is|are|was|were|está|estao|estava|estavam|estão|fica|ficam|"
        r"stand|stands|stood|sit|sits|sat|lie|lies|lay|kneel|kneels|knelt|"
        r"lean|leans|recline|reclines|pose|poses|appear|appears|wait|waits|"
        r"walk|walks)"
    )
    negation = re.compile(
        r"(?i)\b(?:not|never|no|nao|não|nunca|nem)\b"
        r"(?:\s+[\w'-]+){0,2}\s*$"
    )
    for index, names in enumerate(aliases):
        other_names = [
            other for other_index, other_aliases in enumerate(aliases)
            if other_index != index for other in other_aliases
        ]
        matches: list[tuple[int, bool]] = []
        for name in names:
            escaped = re.escape(name)
            possessive = rf"{escaped}(?:['’]s)?"
            direct_nude = rf"(?i)\b{possessive}\b\s*(?:,|;)?\s*{between}{nude}\b"
            trailing_nude = (
                rf"(?i)\b(?P<between>(?:(?:not|never|no|nao|não|nunca|nem)\s+)?)"
                rf"{nude}\s+{escaped}\b"
            )
            compound_nude = (
                rf"(?i)\b{possessive}\b{coordinated}\s+"
                rf"(?:are|were|estão|estao|estavam|ficam)\s+{between}{nude}\b"
            )
            direct_covered = rf"(?i)\b{possessive}\b\s*(?:,|;)?\s*{between}{covered}\b"
            compound_covered = (
                rf"(?i)\b{possessive}\b{coordinated}\s+"
                rf"(?:are|were|estão|estao|estavam|ficam)\s+{between}{covered}\b"
            )
            action_nude = (
                rf"(?i)\b{possessive}\b\s+(?P<between>[^.!?…;\n]{{0,160}}?"
                rf"\b{state_verbs}\s+{after_state}){nude}\b"
            )
            action_covered = (
                rf"(?i)\b{possessive}\b\s+(?P<between>[^.!?…;\n]{{0,160}}?"
                rf"\b{state_verbs}\s+{after_state}){covered}\b"
            )
            body_nude = (
                rf"(?i)\b{possessive}\b(?P<between>[^.!?…;\n]{{0,120}}?)"
                rf"\b(?:naked|nude|bare)\s+body\b"
            )
            pronoun_nude = (
                rf"(?i)\b{possessive}\b(?P<between>[^\n]{{0,180}}?)"
                rf"\b(?:she|he|they|ela|ele)\b[^.!?…;\n]{{0,40}}?\b{nude}\b"
            )
            undress_before = (
                rf"(?i)\b(?:tirar|tira|tirou|tirando|despir|despe|despindo)\s+"
                rf"(?:a\s+|as\s+|sua\s+|suas\s+|da\s+|do\s+|das\s+|dos\s+)?roupa\s+"
                rf"(?:d[aeo]s?\s+)?{escaped}\b"
            )
            for pattern, covered_term, guard_people in (
                (direct_nude, False, False), (trailing_nude, False, False),
                (compound_nude, False, False), (direct_covered, True, False),
                (compound_covered, True, False), (action_nude, False, True),
                (action_covered, True, True), (body_nude, False, True),
                (pronoun_nude, False, True), (undress_before, False, False),
            ):
                for match in re.finditer(pattern, text or ""):
                    local = match.groupdict().get("between") or ""
                    if guard_people and any(re.search(
                        rf"(?<!\w){re.escape(other)}(?!\w)", local, re.IGNORECASE,
                    ) for other in other_names):
                        continue
                    negated = negation.search(local) is not None
                    is_covered = not negated if covered_term else negated
                    matches.append((match.end(), is_covered))
        for _at, is_covered in sorted(matches):
            states[index] = is_covered
    nude_titles = {titles[index] for index, covered_state in states.items()
                   if not covered_state and titles[index]}
    covered_titles = {titles[index] for index, covered_state in states.items()
                      if covered_state and titles[index]}
    return nude_titles, covered_titles


def scene_clothing(cards: list[dict], moment: str, order: str = "") -> tuple[set[str], set[str]]:
    """Estados de roupa para a pintura, com o pedido do jogador mandando.

    `nude_names` combina momento e pedido (additive): serve para o cânone.
    No See, porém, "donzela sem roupa" é uma instrução sobre a foto. Se ela
    nomeia quem fica nu, o resto do elenco fica vestido — mesmo que a prosa
    anterior tenha despido o protagonista. Sem nudez no pedido, o momento
    continua mandando, descontando quem o pedido vestiu.

    Devolve (títulos nus, títulos vestidos pelo pedido).
    """
    nude_moment, _covered_moment = _nude_states(cards, moment, include_sheet=True)
    nude_order, covered_order = _nude_states(cards, order)
    if nude_order:
        return nude_order, covered_order
    return nude_moment - covered_order, covered_order


def nude_names(cards: list[dict], moment: str, order: str = "") -> list[str]:
    """`(nude_moment - cobertos_order) ∪ nude_order`, sem cruzar sujeitos."""
    nude_moment, _covered_moment = _nude_states(cards, moment, include_sheet=True)
    nude_order, covered_order = _nude_states(cards, order)
    found = (nude_moment - covered_order) | nude_order
    return [title for card in cards
            if (title := " ".join(str(card.get("title") or "").split())) in found]


def sex_phrase(name: str, label: str, *, explicit: bool, card: dict | None = None) -> str:
    """Frase curta no começo do prompt. O CLIP obedece o início."""
    kind = creature_kind(card, name)
    if kind:
        return f"{name} is a {kind}, creature body, not a human"
    if label == "adult woman" and explicit:
        return f"{name} is an adult woman with a feminine face"
    if label == "adult woman":
        return f"{name} is an adult woman"
    if label == "adult man" and explicit:
        return f"{name} is an adult man with a masculine face"
    if label == "adult man":
        return f"{name} is an adult man"
    return ""


def image_canon_clause(cards: list[dict], text: str) -> str:
    """Frase curta no começo do prompt de imagem.

    O CLIP corta o que vem depois. Se o rosto for no fim, a prosa (outro
    cabelo, outro vestido) é o que a pintura obedece.
    """
    lines = mentioned_looks(cards, text)
    if not lines:
        return ""
    return "exact likeness, " + ", ".join(lines)


_FEMALE_WORD = (
    "woman", "women", "female", "girl", "lady", "she", "her", "hers", "herself",
    "mulher", "menina", "garota", "moça", "moca", "ela", "dela", "nela",
    "senhora", "esposa", "wife", "mother", "daughter", "feminina", "irmã", "irma",
)
_MALE_WORD = (
    "man", "men", "male", "boy", "gentleman", "he", "his", "him", "himself",
    "homem", "menino", "garoto", "rapaz", "ele", "dele", "nele", "handsome",
    "marido", "husband", "father", "son", "masculino", "irmão", "irmao",
)
_FEMALE_TITLE = ("princess", "princesa", "queen", "rainha", "lady", "senhora", "duchess")
_MALE_TITLE = ("king", "rei", "prince", "príncipe", "principe", "lord", "senhor", "duke")
_SKIP_NAME = {
    "you", "the", "she", "her", "his", "him", "ela", "ele", "uma", "um",
    "para", "com", "that", "this", "and", "but",
}


def _mentioned(text: str, name: str) -> bool:
    name = (name or "").strip()
    if len(name) < 3 or not text:
        return False
    return re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", text, re.IGNORECASE) is not None
