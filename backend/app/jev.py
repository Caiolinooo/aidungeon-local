"""Optional local fixed-choice NPC judge, reached through a private Unix socket."""
import os
from pathlib import Path

import httpx

from app import npc_bonds

MODEL = "Jev-Style-0.8B-Decision-v3"
REACTIONS = ("allow", "partial", "refuse", "own_beat")
MIN_PROBABILITY = 0.65


def _socket() -> str:
    if not hasattr(os, "getuid"):
        return ""
    path = os.environ.get("AIDUNGEON_JEV_SOCKET", f"/run/user/{os.getuid()}/aidungeon-jev/model.sock")
    return path if path and Path(path).is_socket() else ""


def status() -> dict:
    """{installed, ready, model} para a tela de modelos. Não levanta."""
    path = _socket()
    if not path:
        return {"installed": False, "ready": False, "model": MODEL}
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=path), timeout=2.0) as client:
            data = client.get("http://localhost/health").json()
        return {"installed": True, "ready": data.get("ready") is True,
                "model": str(data.get("model") or MODEL)[:80]}
    except (httpx.HTTPError, ValueError, AttributeError):
        return {"installed": True, "ready": False, "model": MODEL}


def reaction(payload: dict) -> dict | None:
    if payload["mode"] != "player_action":
        return None
    path = _socket()
    if not path:
        return None

    people = [person for person in payload["people"] if person["present"]]
    if len(people) != 1 or (payload.get("world_check") or {}).get("action_blockers"):
        return None
    person = people[0]
    action = payload["action"]
    aliases = person.get("aliases") or [person["name"]]
    if len(action) > 650 or not any(npc_bonds._mention_at(action, name) >= 0 for name in aliases):
        return None

    profile = person["profile"]
    facts = [person["name"]]
    for key in ("entry", "personality", "goals", "obedience", "alignment"):
        if value := profile.get(key):
            facts.append(f"{key}: {str(value)[:140]}")
    if bonds := person.get("bonds"):
        facts.append(f"bonds: {str(bonds)[:120]}")
    facts.extend(memory["text"][:125] for memory in person.get("memories", [])[:2])
    body = {"action": action, "scene": payload["scene_tail"][-600:], "npc": " | ".join(facts)[:1100]}
    try:
        with httpx.Client(transport=httpx.HTTPTransport(uds=path), timeout=5.0) as client:
            response = client.post("http://localhost/reaction", json=body)
            response.raise_for_status()
            data = response.json()
        if (data["model"] == MODEL and data["answer"] in REACTIONS
                and MIN_PROBABILITY <= float(data["top_probability"]) <= 1):
            return {"decision": data["answer"], "model": MODEL}
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        pass
    return None
