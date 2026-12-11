"""Assistente do Studio que edita um mundo que já existe.

O autor pede em português ("deixe o amuleto mais raro", "crie uma loja no
cais") e o modelo devolve um JSON Patch (RFC 6902) sobre o JSON de mundo do
cenário. Nada é gravado na proposta: ela volta com o resumo de cada mudança e
com o resultado da validação do mundo já alterado. Só `apply` grava, e guarda o
mundo de antes para `undo` devolver exatamente.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from typing import Any

from app import db, world_schema
from app.errors import GameError

MAX_OPS = 40
MAX_REQUEST_CHARS = 2000
MAX_HISTORY = 8
_OUTLINE_CHARS = 9000
_OPS = ("add", "replace", "remove")
# Os mods do mundo têm painel próprio, com prévia e ordem.
_LOCKED = ("mods",)

_SYSTEM = """Você ajuda o autor a editar o JSON de mundo de um RPG de texto.
Você recebe as seções que o mundo aceita, um resumo do mundo atual, a conversa e o pedido.
Responda SOMENTE com um objeto JSON, sem markdown:
{"reply": "uma ou duas frases para o autor, em português", "patch": [operações]}
Cada operação é JSON Patch: {"op": "add" | "replace" | "remove", "path": "/secao/indice/campo", "value": ...}.
O path é um JSON Pointer a partir da raiz do mundo. Use os índices mostrados no resumo.
Para acrescentar uma linha a uma lista use o índice "-", por exemplo "/items/-".
Mude só o que o pedido pede: prefira trocar um campo a reescrever a seção inteira.
Use apenas as seções e os campos listados. Não toque em "mods".
Se o pedido for uma pergunta ou não pedir mudança, devolva "patch": [] e responda em "reply"."""


class PatchError(ValueError):
    pass


# --- JSON Patch ---------------------------------------------------------------

def _pointer(path: Any) -> list[str]:
    if not isinstance(path, str) or not path.startswith("/"):
        raise PatchError("o caminho precisa começar com /")
    return [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]


def clean_patch(raw: Any) -> list[dict]:
    """Só add, replace e remove, com caminho válido e fora das seções travadas."""
    if not isinstance(raw, list):
        raise PatchError("o patch precisa ser uma lista de operações")
    if len(raw) > MAX_OPS:
        raise PatchError(f"no máximo {MAX_OPS} mudanças por vez")
    out = []
    for index, row in enumerate(raw):
        if not isinstance(row, dict) or row.get("op") not in _OPS:
            raise PatchError(f"patch[{index}]: use add, replace ou remove")
        try:
            parts = _pointer(row.get("path"))
        except PatchError as exc:
            raise PatchError(f"patch[{index}]: {exc}") from exc
        if not parts or not parts[0]:
            raise PatchError(f"patch[{index}]: o caminho não pode ser a raiz do mundo")
        if parts[0] in _LOCKED:
            raise PatchError(f"patch[{index}]: {world_schema.label(parts[0])} se muda no painel próprio")
        op = {"op": row["op"], "path": "/" + "/".join(p.replace("~", "~0").replace("/", "~1") for p in parts)}
        if row["op"] != "remove":
            if "value" not in row:
                raise PatchError(f"patch[{index}]: falta o valor")
            op["value"] = json.loads(json.dumps(row["value"], ensure_ascii=False))
        out.append(op)
    return out


def _index(node: list, part: str, *, adding: bool) -> int:
    if part == "-" and adding:
        return len(node)
    if not part.isdigit() or int(part) > len(node) - (0 if adding else 1):
        raise PatchError("esse item não existe na lista")
    return int(part)


def _apply_one(config: dict, op: dict) -> None:
    parts = _pointer(op["path"])
    node: Any = config
    for depth, part in enumerate(parts[:-1]):
        if isinstance(node, dict):
            if part not in node:
                # Seção que o mundo ainda não tem nasce junto com a primeira linha.
                if depth == 0 and op["op"] == "add":
                    following = parts[depth + 1]
                    node[part] = [] if following == "-" or following.isdigit() else {}
                else:
                    raise PatchError("esse caminho não existe no mundo")
            node = node[part]
        elif isinstance(node, list):
            node = node[_index(node, part, adding=False)]
        else:
            raise PatchError("esse caminho não existe no mundo")
    last = parts[-1]
    if isinstance(node, list):
        at = _index(node, last, adding=op["op"] == "add")
        if op["op"] == "add":
            node.insert(at, op["value"])
        elif op["op"] == "replace":
            node[at] = op["value"]
        else:
            del node[at]
    elif isinstance(node, dict):
        if op["op"] == "add":
            node[last] = op["value"]
        elif last not in node:
            raise PatchError("esse campo não existe no mundo")
        elif op["op"] == "replace":
            node[last] = op["value"]
        else:
            del node[last]
    else:
        raise PatchError("esse caminho não existe no mundo")


def apply_patch(config: dict, patch: list[dict]) -> dict:
    """O mundo com o patch aplicado, numa cópia. PatchError diz qual passo falhou."""
    out = copy.deepcopy(config if isinstance(config, dict) else {})
    for index, op in enumerate(patch):
        try:
            _apply_one(out, op)
        except PatchError as exc:
            raise PatchError(f"patch[{index}] ({op['path']}): {exc}") from exc
    return out


# --- resumo para quem lê --------------------------------------------------------

def _row_name(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("title") or value.get("id") or "").strip()
    return ""


def _short(value: Any, limit: int = 140) -> str:
    if value is None:
        return ""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def _lookup(config: Any, parts: list[str]) -> Any:
    node = config
    for part in parts:
        if isinstance(node, dict):
            node = node.get(part)
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            return None
    return node


def summarize(config: dict, patch: list[dict]) -> list[dict]:
    """Uma linha por mudança, lida contra o mundo no momento em que ela acontece."""
    work = copy.deepcopy(config if isinstance(config, dict) else {})
    lines = []
    for op in patch:
        parts = _pointer(op["path"])
        section = world_schema.label(parts[0])
        before = _lookup(work, parts)
        row = _lookup(work, parts[:2]) if len(parts) >= 2 else None
        row_name = _row_name(row)
        where = f"{section} › {row_name}" if row_name and len(parts) > 2 else section
        value = op.get("value")
        if op["op"] == "add" and len(parts) == 2 and isinstance(_lookup(work, parts[:1]) or [], list) \
                and (parts[1] == "-" or parts[1].isdigit()):
            text = f"{section}: adiciona “{_row_name(value) or _short(value, 60)}”"
        elif op["op"] == "remove" and len(parts) == 2 and row_name:
            text = f"{section}: remove “{row_name}”"
        elif op["op"] == "remove":
            text = f"{where}: remove {'/'.join(parts[1:]) or 'a seção inteira'}"
        elif len(parts) == 1:
            text = f"{section}: {'define' if before is None else 'troca'} o conteúdo"
        else:
            field = "/".join(parts[2:] if row_name and len(parts) > 2 else parts[1:])
            text = f"{where}: {'define' if before is None else 'muda'} {field}"
        lines.append({"op": op["op"], "path": op["path"], "text": text,
                      "before": _short(before), "after": _short(value) if op["op"] != "remove" else ""})
        try:
            _apply_one(work, op)
        except PatchError:
            break
    return lines


# --- proposta -------------------------------------------------------------------

def outline(config: dict) -> str:
    """O mundo em poucas linhas: cada seção com os nomes e os índices das linhas."""
    lines = []
    for key, value in (config or {}).items():
        if key in _LOCKED:
            continue
        if isinstance(value, list):
            names = [f"{index}: {_row_name(row) or _short(row, 50)}" for index, row in enumerate(value)]
            lines.append(f"/{key} (lista, {len(value)}): " + "; ".join(names[:60]))
            if value:
                lines.append(f"  exemplo /{key}/0 = {_short(value[0], 420)}")
        elif isinstance(value, dict):
            lines.append(f"/{key} (objeto) = {_short(value, 600)}")
        else:
            lines.append(f"/{key} = {_short(value, 600)}")
    text = "\n".join(lines) or "(mundo vazio)"
    return text[:_OUTLINE_CHARS]


def _reference() -> str:
    rows = []
    for section in world_schema.schema()["sections"]:
        if section["key"] in _LOCKED or section["kind"] == "managed":
            continue
        fields = ", ".join(field["key"] for field in section.get("fields") or [])
        rows.append(f"{section['key']} ({section['kind']}): {section['help']}" + (f" Campos: {fields}." if fields else ""))
    return "\n".join(rows)


def clean_history(raw: Any) -> list[dict]:
    out = []
    for row in raw if isinstance(raw, list) else []:
        if isinstance(row, dict) and row.get("role") in ("user", "assistant") and isinstance(row.get("content"), str):
            text = " ".join(row["content"].split())[:MAX_REQUEST_CHARS]
            if text:
                out.append({"role": row["role"], "content": text})
    return out[-MAX_HISTORY:]


def check(config: dict, patch: list[dict]) -> dict:
    """Aplica numa cópia e valida. {ok, errors, warnings, config (se aplicou), summary}."""
    from app.sim import world
    summary = summarize(config, patch)
    try:
        patched = apply_patch(config, patch)
    except PatchError as exc:
        return {"ok": False, "errors": [str(exc)], "warnings": [], "summary": summary, "config": None}
    errors: list[str] = []
    if len(json.dumps(patched, ensure_ascii=False)) > world.MAX_CHARS:
        errors.append("o JSON do mundo passou do limite")
    _clean, found, warnings = world.validate(patched)
    errors.extend(found)
    return {"ok": not errors, "errors": errors[:12], "warnings": warnings[:12], "summary": summary,
            "config": patched}


def propose(llm_cfg: dict, config: dict, request: str, history: Any, transport: Any) -> dict:
    """Pede o patch ao modelo e devolve a proposta conferida. Não grava nada."""
    from app import assistant
    request = " ".join((request or "").split())[:MAX_REQUEST_CHARS]
    if not request:
        raise GameError.bad_request("empty_request", "Escreva o que você quer mudar no mundo.")
    talk = "\n".join(f"{'Autor' if row['role'] == 'user' else 'Assistente'}: {row['content']}"
                     for row in clean_history(history))
    user = (f"Seções que o mundo aceita:\n{_reference()}\n\nMundo atual:\n{outline(config)}\n\n"
            + (f"Conversa até aqui:\n{talk}\n\n" if talk else "") + f"Pedido: {request}")
    raw = assistant._chat_object(llm_cfg, _SYSTEM, user, max_tokens=1800, temperature=0.3, transport=transport)
    if not isinstance(raw, dict):
        raise GameError(502, "invalid_proposal", "A IA não devolveu uma proposta legível. Tente de novo.")
    reply = " ".join(str(raw.get("reply") or "").split())[:1200]
    try:
        patch = clean_patch(raw.get("patch") if raw.get("patch") is not None else [])
    except PatchError as exc:
        return {"reply": reply, "patch": [], "summary": [], "config": None,
                "validation": {"ok": False, "errors": [f"A proposta veio em formato inválido: {exc}"], "warnings": []}}
    result = check(config, patch)
    return {"reply": reply, "patch": patch, "summary": result["summary"], "config": result["config"],
            "validation": {"ok": result["ok"] and bool(patch), "errors": result["errors"],
                           "warnings": result["warnings"]}}


# --- aplicar, listar, desfazer ----------------------------------------------------

def _entry(row: sqlite3.Row, current: dict | None = None) -> dict:
    after = db._loads(row["after_json"], {})
    return {
        "id": row["id"], "actor": row["actor"] or "", "request": row["request"] or "",
        "summary": db._loads(row["summary_json"], []), "created_at": row["created_at"],
        "undone_at": row["undone_at"],
        # Só a mudança que ainda está de pé por inteiro pode voltar atrás.
        "can_undo": not row["undone_at"] and (current is None or current == after),
    }


def apply(conn: sqlite3.Connection, scenario: dict, patch: Any, actor: str, request: str = "") -> dict:
    """Confere de novo contra o mundo de agora, grava e guarda o mundo de antes."""
    before = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    try:
        ops = clean_patch(patch)
    except PatchError as exc:
        raise GameError(422, "invalid_patch", str(exc)) from exc
    if not ops:
        raise GameError(422, "invalid_patch", "Não há mudança para aplicar.")
    result = check(before, ops)
    if not result["ok"]:
        raise GameError(422, "invalid_world", "; ".join(result["errors"][:8]))
    after = result["config"]
    from app import scenario_store
    with scenario_store.recorded(conn, scenario["id"], actor):
        saved = db.set_scenario_world(conn, scenario["id"], after)
    entry_id = db.new_id()
    conn.execute(
        "INSERT INTO world_assist_log(id, scenario_id, actor, request, summary_json, before_json, after_json,"
        " created_at) VALUES(?,?,?,?,?,?,?,?)",
        (entry_id, scenario["id"], actor, " ".join((request or "").split())[:MAX_REQUEST_CHARS],
         json.dumps([line["text"] for line in result["summary"]], ensure_ascii=False),
         json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), db.utcnow()))
    # Guarda as 50 mais novas por cenário: cada linha tem duas cópias do mundo.
    conn.execute(
        "DELETE FROM world_assist_log WHERE scenario_id=? AND id NOT IN ("
        " SELECT id FROM world_assist_log WHERE scenario_id=? ORDER BY created_at DESC, rowid DESC LIMIT 50)",
        (scenario["id"], scenario["id"]))
    row = conn.execute("SELECT * FROM world_assist_log WHERE id=?", (entry_id,)).fetchone()
    return {"config": (saved or {}).get("world_config") or after, "warnings": result["warnings"],
            "entry": _entry(row, after)}


def entries(conn: sqlite3.Connection, scenario: dict, limit: int = 20) -> list[dict]:
    current = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    rows = conn.execute(
        "SELECT * FROM world_assist_log WHERE scenario_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?",
        (scenario["id"], max(1, min(50, int(limit))))).fetchall()
    return [_entry(row, current) for row in rows]


def undo(conn: sqlite3.Connection, scenario: dict, entry_id: str, actor: str = "") -> dict:
    row = conn.execute("SELECT * FROM world_assist_log WHERE id=? AND scenario_id=?",
                       (entry_id, scenario["id"])).fetchone()
    if row is None:
        raise GameError.not_found("mudança não encontrada")
    if row["undone_at"]:
        raise GameError.conflict("already_undone", "Esta mudança já foi desfeita.")
    current = scenario.get("world_config") if isinstance(scenario.get("world_config"), dict) else {}
    if current != db._loads(row["after_json"], {}):
        raise GameError.conflict(
            "world_changed", "O mundo mudou de novo depois desta mudança. Desfaça primeiro a mais recente.")
    before = db._loads(row["before_json"], {})
    from app import scenario_store
    with scenario_store.recorded(conn, scenario["id"], actor):
        saved = db.set_scenario_world(conn, scenario["id"], before)
    conn.execute("UPDATE world_assist_log SET undone_at=? WHERE id=?", (db.utcnow(), entry_id))
    fresh = conn.execute("SELECT * FROM world_assist_log WHERE id=?", (entry_id,)).fetchone()
    return {"config": (saved or {}).get("world_config") or before, "entry": _entry(fresh)}
