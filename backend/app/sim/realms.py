"""Reinos e áreas.

Reino é o nível "world" da hierarquia do local (ficha `world`). Mundo:
`realms` [{name, description, known}]. Reino com `known: false` fica fechado
até um gatilho `realm_reveal`; a viagem para um local dele é recusada.
Reino que o mundo não lista é sempre conhecido.

Área é um ponto dentro do local (ficha `areas`: nomes ou {name, description}).
`sim["area"]` guarda a área atual; viajar limpa.
"""

from __future__ import annotations

from app.sim import world
from app.sim.state import fold


def _qerr(code: str, message: str):
    from app.sim.quests import QuestError
    return QuestError(code, message)


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def normalize_realm(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise _qerr("invalid_realm", "reino inválido")
    name = _text(raw.get("name"), 80)
    if not name:
        raise _qerr("invalid_realm", "reino sem nome")
    return {"name": name, "description": _text(raw.get("description"), 300),
            "known": raw.get("known") is not False}


def realms(sim: dict | None) -> dict:
    rows = world.section(sim, "realms")
    out = {}
    for raw in rows if isinstance(rows, list) else []:
        try:
            row = normalize_realm(raw)
        except (TypeError, ValueError, AttributeError):
            continue
        out[fold(row["name"])] = row
    return out


def known(sim: dict | None, name: str) -> bool:
    key = fold(name or "")
    row = realms(sim).get(key) if key else None
    if row is None or row["known"]:
        return True
    return key in {fold(n) for n in (sim or {}).get("realms_known") or [] if isinstance(n, str)}


def reveal(sim: dict, name: str) -> str:
    row = realms(sim).get(fold(name or ""))
    if row is None:
        raise _qerr("realm_not_found", f"reino desconhecido: {name}")
    if known(sim, row["name"]):
        return ""
    rows = sim.get("realms_known") if isinstance(sim.get("realms_known"), list) else []
    sim["realms_known"] = [*rows, row["name"]][-50:]
    return f"Novo reino descoberto: {row['name']}."


def public(sim: dict | None) -> list[dict]:
    return [{**row, "known": known(sim, row["name"])} for row in realms(sim).values()]


# --- áreas -------------------------------------------------------------------

def areas_of(card: dict | None) -> list[dict]:
    from app import npc_assets
    sheet = npc_assets.parse_sheet((card or {}).get("sheet") or "") if card else {}
    rows = sheet.get("areas") if isinstance(sheet.get("areas"), list) else []
    out = []
    for row in rows[:20]:
        name = _text(row.get("name") if isinstance(row, dict) else row, 80)
        if name:
            desc = _text(row.get("description"), 300) if isinstance(row, dict) else ""
            out.append({"name": name, "description": desc})
    return out


def set_area(sim: dict, card: dict, name: str) -> str:
    """Muda a área dentro do local atual. Nome vazio volta ao local todo."""
    if not (name or "").strip():
        sim.pop("area", None)
        return f"De volta a {card.get('title') or 'o local'}."
    row = next((a for a in areas_of(card) if fold(a["name"]) == fold(name)), None)
    if row is None:
        raise _qerr("area_not_found", f"{card.get('title') or 'o local'} não tem a área {name}")
    sim["area"] = {"card_id": card.get("id"), "name": row["name"], "description": row["description"]}
    return f"Você está em {row['name']}."


def current_area(sim: dict | None, card_id: str | None = None) -> dict | None:
    row = (sim or {}).get("area")
    if not isinstance(row, dict) or not row.get("name"):
        return None
    if card_id and row.get("card_id") and str(row["card_id"]) != str(card_id):
        return None
    return row


def narrator_line(sim: dict | None) -> str:
    here = (sim or {}).get("here") if isinstance((sim or {}).get("here"), dict) else {}
    area = current_area(sim, here.get("card_id"))
    if not area:
        return ""
    text = f"Área atual: {area['name']}" + (f" ({here.get('title')})" if here.get("title") else "")
    return text + (f". {area['description']}" if area.get("description") else ".")
