"""Mods publicados no Voyage, lidos pela Creator API oficial.

`GET /mods/{id}/changes?publishedVersion=N` devolve o mod como uma lista de
seções (gatilhos, instruções, filtro de nomes, lore, itens…), cada uma com
arquivos JSON. `adapt` converte o que tem equivalente aqui para o pacote de
mod local e conta o que ficou de fora, para a tela dizer.

O que entra:
- instruções da IA e estilo do narrador -> `append.ai_instructions`;
- lore do mundo -> `append.plot_essentials` (o que não couber vira carta);
- gatilhos sem script -> `triggers`, com contadores e marcas em flags;
- filtro de nomes -> `replacements`;
- itens, perícias, habilidades e traços -> cartas de história. A carta vem com
  `replace`: se a aventura já tem uma de mesmo tipo e título, o mod altera essa
  em vez de criar outra, e a linha de mesmo nome no mundo recebe a descrição;
- arquivo marcado como removido nessas seções -> `remove` da carta e da linha
  do mundo de mesmo nome (desligar o mod devolve as duas).
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter

import httpx

from app.errors import GameError
from app.sim import ai_tasks, quests
from app.sim.triggers import TRAIT_FLAG

API = "https://api.aidungeon.com/creator/v1/mods/"
_TEXT_BUDGET = 8_000        # mods._MAX_TEXT
_MAX_TRIGGERS = 80
_MAX_CARDS = 60
_MAX_TERMS = 300
_MAX_OPTIONS = 50
_LAST_VERSION = 128

# Prompts do Voyage, do mais próximo do nosso narrador ao mais distante.
_PROMPTS = ("generateStory", "generateNPCIntents", "generateActionInfo", "generateNPCUpdates",
            "generateNewNPC", "generateNPCDetails", "generateInitialStart")
# Pasta de `aiInstructions` -> tarefa local (app.sim.ai_tasks). O que não está
# aqui continua indo para as instruções gerais do narrador.
_TASKS = {
    "generateStory": "story", "generateInitialStart": "story",
    "generateActionInfo": "action_info",
    "generateNPCIntents": "npc_intents", "generateNPCUpdates": "npc_updates",
    "generateNewNPC": "new_npc", "generateNPCDetails": "new_npc",
    "generateDialogue": "dialogue", "generateConversationStarters": "dialogue",
    "summarization": "summary",
    "generateLocationDetails": "location", "generateRegionDetails": "location",
    "generateEncounters": "encounter",
    "generateItemGenerationAndUsage": "item", "ItemGenerationAndUsage": "item",
}
_OPS = {"equals": "eq", "notEquals": "ne", "lessThan": "lt", "lessThanOrEqual": "lte",
        "greaterThan": "gt", "greaterThanOrEqual": "gte"}
_HEALTH = ("health", "hp", "vida")
_CARD_SECTIONS = {"itemTypes": "item", "skills": "skill", "abilities": "other", "traits": "other"}
# Seção do mundo local que guarda o mesmo registro (mods.world_sections).
_WORLD_SECTIONS = {"itemTypes": "items", "abilities": "powers", "traits": "traits"}
_MAX_OPS = 200              # mods._MAX_OPS
# Vêm em quase todo mod como cópia do modelo do Voyage e não mudam o jogo aqui.
_QUIET = ("tipSettings", "locationSettings", "otherSettings", "storyStarts", "death",
          "imagePromptConfiguration", "itemSettings", "meta")


def check_key(key: str) -> str:
    key = (key or "").strip()
    if not key.startswith("sk-voyage-v1-") or len(key) > 256 or not key.isascii() or not key.isprintable():
        raise GameError(400, "creator_key", "Informe uma chave válida do Voyage Studio.")
    return key


def _key_name(username: str) -> str:
    return "voyage.api_key:" + (username or "")


def saved_key(conn, username: str) -> str:
    """Chave do Studio que este usuário salvou. Cada usuário tem a sua."""
    from app import settings_store
    return settings_store._usable_secret(settings_store._get_override(conn, _key_name(username))) or ""


def save_key(conn, username: str, key: str) -> None:
    from app import db, settings_store
    if not (key or "").strip():
        db.delete_setting(conn, _key_name(username))
        return
    settings_store._set_override(conn, _key_name(username), check_key(key))


def key_view(conn, username: str) -> dict:
    from app import settings_store
    key = saved_key(conn, username)
    return {"saved": bool(key), "masked": settings_store.mask_api_key(key) if key else None}


def resolve_key(conn, username: str, given: str | None = None) -> str:
    """A chave enviada na requisição ou, sem ela, a salva."""
    key = (given or "").strip() or saved_key(conn, username)
    if not key:
        raise GameError(400, "creator_key", "Salve a chave do Voyage Studio para usar a API oficial.")
    return key


def short_id(value: str) -> str:
    """Id do mod a partir do link público (`/mod/<id>/<slug>`) ou do próprio id."""
    text = (value or "").strip()
    match = re.search(r"/mod/([A-Za-z0-9_-]{1,80})(?:/|$)", text)
    ident = match.group(1) if match else text
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", ident):
        raise GameError.bad_request("invalid_mod_id", "Link de mod do Voyage inválido.")
    return ident


def _version(ident: str, key: str, version: int, transport=None) -> list | None:
    """Seções daquela versão publicada, ou None quando ela não existe."""
    try:
        with httpx.Client(transport=transport, timeout=25) as client:
            response = client.get(API + ident + "/changes", params={"publishedVersion": version},
                                  headers={"Authorization": "Bearer " + key})
        if response.status_code == 404:
            return None
        if response.status_code in (401, 403):
            raise GameError(403, "creator_access", "O Voyage recusou a chave do Studio.")
        if response.status_code == 429:
            raise GameError(429, "creator_busy", "O Voyage pediu para esperar. Tente de novo em um minuto.")
        response.raise_for_status()
        sections = response.json()["data"]["sections"]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
        raise GameError(502, "creator_unavailable", "O Voyage não devolveu o mod.") from exc
    return sections if isinstance(sections, list) else []


def fetch(ident: str, key: str, transport=None) -> tuple[int, list]:
    """(versão, seções) da última versão publicada. As versões são 1..N."""
    key = check_key(key)
    found = {1: _version(ident, key, 1, transport)}
    if found[1] is None:
        raise GameError(404, "mod_not_found", "Este mod não tem versão publicada que a chave possa ler.")
    low, high = 1, 2
    while high <= _LAST_VERSION:
        found[high] = _version(ident, key, high, transport)
        if found[high] is None:
            break
        low, high = high, high * 2
    else:
        return low, found[low]
    while high - low > 1:
        mid = (low + high) // 2
        found[mid] = _version(ident, key, mid, transport)
        if found[mid] is None:
            high = mid
        else:
            low = mid
    return low, found[low]


def _flat(value, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    stop = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:stop + 1] if stop > limit // 2 else cut.rstrip()


def _number(value):
    return value if type(value) in (int, float) else None


def _clause(row) -> dict | None:
    if not isinstance(row, dict):
        return None
    kind, value = row.get("type"), row.get("value")
    op = _OPS.get(row.get("operator") or "equals")
    if kind in ("story", "action") and isinstance(row.get("query"), str) and row["query"].strip():
        return {"fact": "semantic", "source": kind, "query": _flat(row["query"], 1000)}
    if kind == "action-text" and row.get("operator") == "contains" and isinstance(value, str) and value.strip():
        return {"fact": "semantic", "source": "action",
                "query": _flat(f'O jogador escreveu "{value.strip()}" na ação.', 1000)}
    if kind == "player-traits" and isinstance(value, str) and value.strip():
        if row.get("operator") in ("contains", "notContains"):
            return {"fact": "flag", "name": (TRAIT_FLAG + value.strip())[:60],
                    "value": row["operator"] == "contains"}
        return None
    if op is None:
        return None
    if kind == "game-tick" and type(value) is int:
        return {"fact": "turn", "op": op, "value": value}
    if kind == "player-level" and type(value) is int:
        return {"fact": "level", "op": op, "value": value}
    if kind == "player-resource" and type(value) is int and isinstance(row.get("resource"), str):
        name = row["resource"].strip()
        if name.lower() in _HEALTH:
            return {"fact": "hp", "op": op, "value": value}
        return {"fact": "resource", "name": name[:40], "op": op, "value": value} if name else None
    if kind in ("read-number", "read-string", "read-boolean") and isinstance(row.get("key"), str):
        name = row["key"].strip()[:60]
        if not name or not isinstance(value, (str, int, float, bool)):
            return None
        if isinstance(value, bool) or isinstance(value, str):
            if op not in ("eq", "ne"):
                return None
        return {"fact": "flag", "name": name, "op": op,
                "value": _flat(value, 120) if isinstance(value, str) else value}
    return None


def _effect(row) -> dict | None:
    """Efeito local, None quando não há equivalente e {} quando não faz nada."""
    if not isinstance(row, dict) or row.get("target") is not None:
        return None
    kind, op, value = row.get("type"), row.get("operator"), row.get("value")
    if kind == "story" and isinstance(row.get("instruction"), str) and row["instruction"].strip():
        return {"type": "story", "text": _flat(row["instruction"], quests.STORY_EFFECT_CHARS)}
    if kind == "player-traits" and op in ("add", "remove") and isinstance(value, str) and value.strip():
        return {"type": "flag", "name": (TRAIT_FLAG + value.strip())[:60], "value": op == "add"}
    if kind in ("write-number", "write-string", "write-boolean") and isinstance(row.get("key"), str):
        name = row["key"].strip()[:60]
        if not name:
            return None
        if op == "set" and isinstance(value, (str, int, float, bool)):
            return {"type": "flag", "name": name,
                    "value": _flat(value, 120) if isinstance(value, str) else value}
        if op in ("add", "subtract") and _number(value) is not None:
            return {"type": "flag", "name": name, "delta": value if op == "add" else -value} if value else {}
        return None
    if kind == "player-resource" and op in ("add", "subtract") and type(value) is int \
            and isinstance(row.get("resource"), str) and row["resource"].strip():
        name = row["resource"].strip()
        if not value:
            return {}
        return {"type": "resource", "name": "hp" if name.lower() in _HEALTH else name[:40],
                "delta": max(-9999, min(9999, value if op == "add" else -value))}
    if kind == "player-experience" and op == "add" and type(value) is int and 1 <= value <= 100000:
        return {"type": "xp", "amount": value}
    if kind in ("item-add", "item-remove") and isinstance(row.get("item"), str) and row["item"].strip():
        qty = row.get("quantity", 1)
        if type(qty) is not int or not 1 <= qty <= 99:
            return None
        return {"type": "item", "name": row["item"].strip()[:80], "qty": qty if kind == "item-add" else -qty}
    return None


def _slug(text: str, taken: set[str]) -> str:
    plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", plain).strip("-")[:34] or "t"
    ident, n = base, 2
    while ident in taken:
        ident, n = f"{base}-{n}", n + 1
    taken.add(ident)
    return ident


def _trigger(row: dict, taken: set[str], skipped: Counter) -> dict | None:
    if isinstance(row.get("script"), str) and row["script"].strip():
        skipped["gatilhos com script"] += 1
        return None
    when = [_clause(c) for c in row.get("conditions") or []]
    if not when or len(when) > 12 or any(c is None for c in when):
        skipped["gatilhos com condição sem equivalente"] += 1
        return None
    effects = [_effect(e) for e in row.get("effects") or []]
    kept = [e for e in effects if e][:8]
    if not kept:
        skipped["gatilhos com efeito sem equivalente"] += 1
        return None
    if any(e is None for e in effects):
        skipped["efeitos sem equivalente (o resto do gatilho entrou)"] += 1
    return {"id": _slug(str(row.get("name") or ""), taken), "when": when, "apply": kept,
            "recurring": row.get("recurring") is True}


def _files(section: dict):
    """(caminho, conteúdo) dos arquivos que o mod põe; os removidos não contam."""
    for file in section.get("files") or []:
        if not isinstance(file, dict) or file.get("removed") or not file.get("contentJson"):
            continue
        try:
            yield str(file.get("path") or ""), json.loads(file["contentJson"])
        except ValueError:
            continue


def _removed_names(section: dict):
    """Nome dos registros que o mod tira: o arquivo removido não traz conteúdo,
    então o nome sai do caminho (`items/Makarov.json` -> Makarov)."""
    for file in section.get("files") or []:
        if not isinstance(file, dict) or not file.get("removed"):
            continue
        stem = str(file.get("path") or "").rsplit("/", 1)[-1]
        stem = stem[:-5] if stem.lower().endswith(".json") else stem
        name = " ".join(stem.replace("_", " ").split())[:200]
        if name:
            yield name


def _prompt_name(path: str) -> str:
    parts = path.split("/")
    return parts[1] if len(parts) > 2 else ""


def _prompt_rank(path: str) -> int:
    name = _prompt_name(path)
    return _PROMPTS.index(name) if name in _PROMPTS else len(_PROMPTS)


def _card_entry(field: str, row: dict) -> str:
    lines = [str(row.get("description") or "").strip()]
    if field == "itemTypes":
        extra = [str(row.get(key)) for key in ("category", "slot") if row.get(key)]
        if extra:
            lines.append("Tipo: " + ", ".join(extra) + ".")
    elif field == "skills":
        extra = [str(row.get(key)) for key in ("type", "attribute") if row.get(key)]
        if extra:
            lines.append("Perícia: " + ", ".join(extra) + ".")
    elif field == "traits" and row.get("traitNarrativeEffects"):
        lines.append(str(row["traitNarrativeEffects"]).strip())
    return "\n".join(line for line in lines if line)[:_TEXT_BUDGET]


def adapt(sections: list) -> tuple[dict, dict]:
    """(pacote, {o que ficou de fora: quantos})."""
    skipped: Counter = Counter()
    instructions: list[tuple[int, str]] = []
    lore: list[tuple[str, str]] = []
    cards: list[dict] = []
    card_keys: set[str] = set()
    triggers: list[dict] = []
    trigger_ids: set[str] = set()
    replacements: dict[str, list[str]] = {}
    traits: dict[str, dict] = {}
    patches: list[dict] = []
    removals: list[dict] = []
    tasks: dict[str, str] = {}

    def room() -> bool:
        return len(patches) + len(removals) < _MAX_OPS

    for section in sections or []:
        if not isinstance(section, dict):
            continue
        field = section.get("field")
        label = str(section.get("label") or field or "outros")
        if field in _CARD_SECTIONS:
            for name in _removed_names(section):
                targets = [{"type": _CARD_SECTIONS[field], "title": name}]
                if field in _WORLD_SECTIONS:
                    targets.append({"section": _WORLD_SECTIONS[field], "title": name})
                for target in targets:
                    if room() and {"target": target} not in removals:
                        removals.append({"target": target})
                    elif not room():
                        skipped["remoções além do limite"] += 1
        for path, content in _files(section):
            if field == "aiInstructions" and isinstance(content, str) and content.strip():
                task = _TASKS.get(_prompt_name(path))
                text = " ".join(content.split())
                if task is None:
                    instructions.append((_prompt_rank(path), content.strip()))
                elif len(tasks.get(task, "")) + len(text) + 1 > ai_tasks.MAX_CHARS:
                    skipped["instruções além do limite"] += 1
                else:
                    # Cada tarefa entra só no prompt dela, não mais num bloco único.
                    tasks[task] = f"{tasks[task]} {text}" if tasks.get(task) else text
            elif field == "narratorStyle" and isinstance(content, str) and content.strip():
                instructions.append((-1, "Estilo do narrador:\n" + content.strip()))
            elif field == "worldLore" and isinstance(content, dict) and str(content.get("text") or "").strip():
                lore.append((str(content.get("name") or "Lore"), str(content["text"]).strip()))
            elif field == "storySettings" and isinstance(content, dict):
                if str(content.get("worldBackground") or "").strip():
                    lore.append(("Mundo", str(content["worldBackground"]).strip()))
            elif field == "triggerDefinitions" and isinstance(content, dict):
                if len(triggers) >= _MAX_TRIGGERS:
                    skipped["gatilhos além do limite"] += 1
                    continue
                trigger = _trigger(content, trigger_ids, skipped)
                if trigger:
                    triggers.append(trigger)
            elif field == "nameFilterSettings" and isinstance(content, dict):
                for term, spec in content.items():
                    options = spec.get("replacements") if isinstance(spec, dict) else None
                    if not isinstance(term, str) or not term.strip() or len(term) > 80 \
                            or not isinstance(options, list) or len(replacements) >= _MAX_TERMS:
                        continue
                    clean = [o.strip() for o in options
                             if isinstance(o, str) and o.strip() and len(o) <= 80
                             and not any(ord(ch) < 32 for ch in o)]
                    if clean:
                        replacements[term.strip()] = list(dict.fromkeys(clean))[:_MAX_OPTIONS]
            elif field in _CARD_SECTIONS and isinstance(content, dict) and str(content.get("name") or "").strip():
                name = str(content["name"]).strip()
                if field == "traits":
                    traits[name] = content
                entry = _card_entry(field, content)
                key = f"{field}:{name}"[:64]
                if not entry or key in card_keys:
                    continue
                if len(cards) >= _MAX_CARDS:
                    skipped[label + " além do limite de cartas"] += 1
                    continue
                card_keys.add(key)
                # `replace`: se o mundo já tem este registro, o mod troca o que está lá.
                cards.append({"key": key, "title": name[:200], "type": _CARD_SECTIONS[field],
                              "triggers": [name[:80]], "entry": entry, "replace": True})
                description = str(content.get("description") or "").strip()
                if field in _WORLD_SECTIONS and description and room():
                    patches.append({"target": {"section": _WORLD_SECTIONS[field], "title": name[:200]},
                                    "set": {"description": description[:2000]}})
            elif field == "resourceSettings" and isinstance(content, dict) and "maxValue" not in content \
                    and str(content.get("usageInstructions") or "").strip():
                # Só a orientação de uso de um recurso que o mundo já tem.
                instructions.append((len(_PROMPTS) + 1, str(content["usageInstructions"]).strip()))
            elif field not in _QUIET:
                skipped[label] += 1

    # Um traço que o mod dá ao personagem pesa na narração enquanto estiver ativo.
    given = {effect["name"][len(TRAIT_FLAG):] for trigger in triggers for effect in trigger["apply"]
             if effect.get("type") == "flag" and effect.get("value") is True
             and effect["name"].startswith(TRAIT_FLAG)}
    for name in sorted(given):
        row = next((value for key, value in traits.items() if key[:60 - len(TRAIT_FLAG)] == name), None)
        text = str((row or {}).get("traitNarrativeEffects") or (row or {}).get("description") or "").strip()
        if not text or len(triggers) >= _MAX_TRIGGERS:
            continue
        triggers.append({
            "id": _slug("traco-" + name, trigger_ids),
            "when": [{"fact": "flag", "name": TRAIT_FLAG + name, "value": True}],
            "apply": [{"type": "story", "text": _flat(f"O personagem tem o traço {name}: {text}", 600)}],
            "recurring": True,
        })

    append = {"ai_instructions": "", "plot_essentials": "", "authors_note": ""}
    used = 0
    for _, text in sorted(instructions, key=lambda pair: pair[0]):
        if used + len(text) + 2 > _TEXT_BUDGET:
            skipped["instruções além do limite"] += 1
            continue
        append["ai_instructions"] += ("\n\n" if append["ai_instructions"] else "") + text
        used += len(text) + 2
    used = 0
    for name, text in lore:
        if used + len(text) + 2 <= _TEXT_BUDGET:
            append["plot_essentials"] += ("\n\n" if append["plot_essentials"] else "") + text
            used += len(text) + 2
        elif len(cards) < _MAX_CARDS and f"lore:{name}"[:64] not in card_keys:
            card_keys.add(f"lore:{name}"[:64])
            cards.append({"key": f"lore:{name}"[:64], "title": name[:200], "type": "other",
                          "triggers": [name[:80]], "entry": text[:_TEXT_BUDGET]})
        else:
            skipped["lore além do limite"] += 1

    package: dict = {"cards": cards, "append": append}
    if triggers:
        package["triggers"] = triggers
    if replacements:
        package["replacements"] = replacements
    if patches:
        package["patch"] = patches
    if removals:
        package["remove"] = removals
    if tasks:
        package["ai_tasks"] = tasks
    return package, dict(skipped)


def is_empty(package: dict) -> bool:
    return not (package.get("cards") or package.get("triggers") or package.get("replacements")
                or package.get("remove") or package.get("ai_tasks")
                or any((package.get("append") or {}).values()))


def summary(skipped: dict) -> str:
    """Uma linha para a descrição do mod: o que não veio."""
    if not skipped:
        return ""
    return "Não entraram: " + "; ".join(f"{label} ({count})" for label, count in sorted(skipped.items())) + "."
