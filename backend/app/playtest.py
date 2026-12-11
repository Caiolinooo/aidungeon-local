"""Partida de teste de um cenário: cópia descartável, fora da campanha.

Uma partida de teste é uma aventura comum marcada com `source='playtest'` e o
`scenario_id` do rascunho. Ela nasce de dois jeitos:

  * do rascunho: mesmos campos, cards e mundo que uma aventura nova receberia;
  * de um save: cópia independente (`portability.duplicate`) com o mundo do
    rascunho instalado por cima. O save original não muda.

O testador automático (`run`) joga N turnos na cópia e conta, gatilho por
gatilho e missão por missão, o que disparou ou avançou, além de qualquer erro
do motor. Ele se recusa a jogar em aventura que não seja de teste.
"""

from __future__ import annotations

import logging

from app import db
from app.errors import GameError

log = logging.getLogger(__name__)

SOURCE = "playtest"
JOB_TYPE = "playtest_run"
DEFAULT_TURNS = 4
MAX_TURNS = 12
MAX_SCRIPT_CHARS = 400
# Ações neutras para quando o modelo não devolve uma jogada utilizável.
_FALLBACK = (
    "olho ao redor com atenção",
    "sigo em frente pelo caminho mais óbvio",
    "falo com quem estiver por perto",
    "examino de perto o que acabei de encontrar",
)
_CHOOSER = (
    "Você testa uma história interativa no lugar do jogador. Leia a cena e os "
    "objetivos em aberto e responda com UMA ação curta do personagem (até 20 "
    "palavras), em primeira pessoa, sem aspas e sem explicação. Prefira a ação "
    "que faz um objetivo em aberto avançar."
)


def is_playtest(adventure: dict | None) -> bool:
    return bool(adventure) and (adventure.get("source") or "") == SOURCE


# --- criação -----------------------------------------------------------------

def _from_draft(conn, scenario: dict, user: str) -> str:
    from app.routes import adventures as adventure_routes
    adv = db.insert_adventure(
        conn, scenario_id=scenario["id"], owner=user,
        title=f"Teste: {scenario.get('title') or 'cenário'}"[:200],
        description=scenario.get("description") or "",
        ai_instructions=scenario.get("ai_instructions") or "",
        plot_essentials=scenario.get("plot_essentials") or "",
        authors_note=scenario.get("authors_note") or "",
        image_style=scenario.get("image_style") or "",
        tags=scenario.get("tags") or [],
        third_person=bool(scenario.get("third_person")),
        character_rules=scenario.get("character_rules") or "",
        source=SOURCE,
    )
    db.insert_action(conn, adv["id"], 0, "start", db.resolve_start_text(scenario, None))
    adventure_routes._copy_scenario_cards(conn, adv["id"], scenario.get("story_cards") or [])
    adventure_routes._install_world(conn, adv["id"], scenario.get("world_config"))
    return adv["id"]


def _from_save(scenario: dict, user: str, from_adventure_id: str) -> str:
    from app import portability
    try:
        copy = portability.duplicate(
            from_adventure_id, user=user,
            title=f"Teste: {scenario.get('title') or 'cenário'}"[:200])
    except portability.PackageError as exc:
        raise GameError.bad_request(exc.code, exc.message) from exc
    return copy["id"]


def _install_draft_world(conn, adventure_id: str, scenario: dict) -> None:
    """Mundo do rascunho por cima do save copiado, sem duplicar o que já existe."""
    from app.sim import quests, state, world
    config = scenario.get("world_config")
    if not isinstance(config, dict) or not config:
        return
    sim = state.load(db.get_adventure(conn, adventure_id) or {})
    try:
        world.install(sim, config)
    except quests.QuestError as exc:
        raise GameError.bad_request(exc.code, f"O mundo do rascunho não instala: {exc.message}") from exc
    db.set_sim_state(conn, adventure_id, sim)


def _apply_presets(conn, adventure_id: str, user: str,
                   level: int | None, quest_id: str | None) -> None:
    """Nível do personagem de teste e missão já aceita, para testar um trecho do meio."""
    if not level and not quest_id:
        return
    from app.sim import packs, progress, quests, rules, state
    sim = state.load(db.get_adventure(conn, adventure_id) or {})
    if level:
        pack = packs.load_pack(sim["pack"]) if sim.get("pack") else None
        card = db.player_character(conn, adventure_id, user)
        name = ((card or {}).get("title") or "").strip() or "Personagem de teste"
        actor = rules.ensure_actor(sim, pack, user, name, None)
        cfg = progress.settings(sim)
        target = max(1, min(int(level), progress.max_level(cfg, pack)))
        current = int(actor.get("level") or 1)
        if target > current:
            # Pelo caminho normal: a subida entrega PV, pontos e títulos de cada nível.
            progress.gain(sim, actor, pack, progress.xp_for(target, cfg, pack) - int(actor.get("xp") or 0))
        elif target < current:
            actor["level"] = target
            actor["xp"] = progress.xp_for(target, cfg, pack)
    if quest_id:
        try:
            quest = quests.find_quest(sim, quest_id)
            for status in _PATH_TO_ACCEPTED.get(quest.get("status"), ()):
                quests.transition_status(quest, status)
        except quests.QuestError as exc:
            raise GameError.bad_request(exc.code, "Esta missão não existe no mundo do rascunho.") from exc
    db.set_sim_state(conn, adventure_id, sim)


_PATH_TO_ACCEPTED = {
    "hidden": ("available", "accepted"),
    "planned": ("available", "accepted"),
    "available": ("accepted",),
    "failed": ("planned", "available", "accepted"),
}


def create(scenario: dict, user: str, *, from_adventure_id: str | None = None,
           level: int | None = None, quest_id: str | None = None) -> dict:
    """Cria a partida de teste. Se um preset falha, a cópia não fica para trás."""
    if from_adventure_id:
        adventure_id = _from_save(scenario, user, from_adventure_id)
        try:
            with db.session() as conn:
                conn.execute("UPDATE adventures SET source=?, scenario_id=? WHERE id=?",
                             (SOURCE, scenario["id"], adventure_id))
                _install_draft_world(conn, adventure_id, scenario)
                _apply_presets(conn, adventure_id, user, level, quest_id)
        except Exception:
            discard(adventure_id)
            raise
    else:
        with db.session() as conn:
            adventure_id = _from_draft(conn, scenario, user)
            _apply_presets(conn, adventure_id, user, level, quest_id)
    with db.session() as conn:
        return view(conn, db.get_adventure(conn, adventure_id))


def discard(adventure_id: str) -> bool:
    """Apaga a partida de teste e o que depende dela. Só toca em aventura de teste."""
    from app import game_engine
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not is_playtest(adventure):
            return False
        gone = db.delete_adventure(conn, adventure_id)
    game_engine.forget_adventure(adventure_id)
    return gone


# --- leitura -----------------------------------------------------------------

def _last_job(conn, adventure_id: str) -> dict | None:
    row = conn.execute(
        "SELECT id FROM jobs WHERE adventure_id=? AND type=? ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (adventure_id, JOB_TYPE)).fetchone()
    return db.get_job(conn, row["id"]) if row else None


def view(conn, adventure: dict | None) -> dict | None:
    if not adventure:
        return None
    turns = conn.execute("SELECT COUNT(*) AS c FROM actions WHERE adventure_id=?",
                         (adventure["id"],)).fetchone()["c"]
    job = _last_job(conn, adventure["id"])
    run = None
    if job:
        result = job.get("result") if isinstance(job.get("result"), dict) else None
        run = {
            "job_id": job["id"], "status": job["status"],
            "error": job.get("error") or "",
            "report": result if result and "triggers" in result else None,
        }
    return {
        "id": adventure["id"], "title": adventure.get("title") or "",
        "scenario_id": adventure.get("scenario_id") or "",
        "created_at": adventure.get("created_at") or "",
        "updated_at": adventure.get("updated_at") or "",
        "action_count": int(turns), "run": run,
    }


def list_for_scenario(conn, scenario_id: str, user: str, *, admin: bool = False) -> list[dict]:
    rows = conn.execute(
        "SELECT id FROM adventures WHERE source=? AND scenario_id=? ORDER BY created_at DESC",
        (SOURCE, scenario_id)).fetchall()
    out = []
    for row in rows:
        adventure = db.get_adventure(conn, row["id"])
        if adventure and (admin or (adventure.get("owner") or "") in ("", user)):
            out.append(view(conn, adventure))
    return out


# --- testador automático -----------------------------------------------------

def clean_script(raw) -> list[str]:
    out = []
    for line in raw if isinstance(raw, list) else []:
        text = " ".join(str(line or "").split())[:MAX_SCRIPT_CHARS]
        if text:
            out.append(text)
    return out[:MAX_TURNS]


def clean_turns(raw, script: list[str]) -> int:
    try:
        turns = int(raw) if raw is not None else (len(script) or DEFAULT_TURNS)
    except (TypeError, ValueError):
        turns = DEFAULT_TURNS
    return max(1, min(MAX_TURNS, turns))


def _snapshot(sim: dict) -> dict:
    from app.sim import quests
    triggers = {}
    for row in quests.triggers_of(sim):
        if isinstance(row, dict) and row.get("id"):
            triggers[row["id"]] = {"applied": bool(row.get("applied")), "last_turn": row.get("last_turn")}
    found = {}
    for quest in quests.quests_of(sim):
        if isinstance(quest, dict) and quest.get("id"):
            public = quests.public_quest(quest)
            found[quest["id"]] = {
                "title": public["title"], "status": public["status"],
                "value": public["progress"]["value"], "target": public["progress"]["target"],
                "stages": sum(1 for stage in public["stages"] if stage["done"]),
            }
    return {"triggers": triggers, "quests": found}


def _trigger_label(trigger: dict) -> str:
    """Resumo curto das condições, para o autor reconhecer o gatilho na lista."""
    parts = []
    for clause in trigger.get("when") or []:
        if not isinstance(clause, dict):
            continue
        fact = str(clause.get("fact") or "")
        if fact == "semantic":
            parts.append(str(clause.get("query") or "condição narrativa")[:80])
            continue
        key = next((str(clause[k]) for k in ("name", "quest_id", "event_id", "arc_id",
                                             "faction_id", "card_id") if clause.get(k)), "")
        parts.append(" ".join(p for p in (fact, key, str(clause.get("op") or ""),
                                          str(clause.get("value") if clause.get("value") is not None else "")) if p))
    return "; ".join(parts)[:200]


def _goals(sim: dict) -> list[str]:
    from app.sim import quests
    out = []
    for quest in quests.quests_of(sim):
        if isinstance(quest, dict) and quest.get("status") in ("available", "accepted"):
            stage = next((s.get("title") for s in quest.get("stages") or []
                          if isinstance(s, dict) and not s.get("done")), "")
            out.append(f"{quest.get('title') or ''}" + (f" — {stage}" if stage else ""))
    for trigger in quests.triggers_of(sim):
        if isinstance(trigger, dict) and not trigger.get("applied"):
            for clause in trigger.get("when") or []:
                if isinstance(clause, dict) and clause.get("fact") == "semantic":
                    out.append(str(clause.get("query") or "")[:160])
    return [line for line in out if line.strip()][:8]


def _choose(conn_cfg: dict, scene: str, goals: list[str], turn: int, transport) -> tuple[str, str]:
    """(ação, origem). O modelo escolhe; sem resposta utilizável, uma ação neutra."""
    from app import llm_client
    user = "Cena:\n" + (scene or "(início)")[-1500:]
    if goals:
        user += "\n\nObjetivos em aberto:\n" + "\n".join(f"- {goal}" for goal in goals)
    try:
        reply = llm_client.chat_completion(
            conn_cfg, [{"role": "system", "content": _CHOOSER}, {"role": "user", "content": user}],
            role="assistant", temperature=0.7, max_tokens=60, timeout_s=45, transport=transport)
    except Exception:
        log.info("teste: o modelo não escolheu a ação do turno %s", turn, exc_info=True)
        reply = ""
    text = " ".join((reply or "").strip().strip('"“”').split())[:MAX_SCRIPT_CHARS]
    if text and not text.startswith("/"):
        return text, "llm"
    return _FALLBACK[(turn - 1) % len(_FALLBACK)], "fallback"


def _play(adventure_id: str, text: str, user: str, transport) -> list[str]:
    """Um turno pelo mesmo caminho do jogador. Devolve as mensagens de erro do motor."""
    from app import game_engine
    errors = []
    for event in game_engine.handle_action(adventure_id, "do", text, transport, user=user):
        if isinstance(event, dict) and event.get("event") == "error":
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            errors.append(str(data.get("message") or "erro sem mensagem"))
    return errors


def run(adventure_id: str, transport=None, *, user: str = "", turns: int | None = None,
        script: list | None = None, beat=None) -> dict:
    """Joga os turnos e devolve o relatório. `beat()` é chamado a cada turno."""
    from app import settings_store
    from app.sim import ending, quests, state
    lines = clean_script(script)
    total = clean_turns(turns, lines)
    with db.session() as conn:
        adventure = db.get_adventure(conn, adventure_id)
        if not is_playtest(adventure):
            raise GameError.conflict("not_a_playtest", "O testador só joga em partidas de teste.")
        llm_cfg = settings_store.runtime_config(conn)["llm"]
    user = user or adventure.get("owner") or ""
    sim = state.load(adventure)
    start = _snapshot(sim)
    labels = {row["id"]: _trigger_label(row) for row in quests.triggers_of(sim)
              if isinstance(row, dict) and row.get("id")}
    fired: dict[str, int] = {}
    moved: dict[str, int] = {}
    played, errors = [], []
    previous = start
    for turn in range(1, total + 1):
        if beat is not None:
            beat()
        with db.session() as conn:
            last = conn.execute("SELECT text FROM actions WHERE adventure_id=? ORDER BY seq DESC LIMIT 1",
                                (adventure_id,)).fetchone()
        if turn <= len(lines):
            text, origin = lines[turn - 1], "script"
        else:
            text, origin = _choose(llm_cfg, (last["text"] if last else "") or "", _goals(sim), turn, transport)
        row = {"turn": turn, "action": text, "origin": origin, "fired": [], "advanced": []}
        stop = False
        try:
            for message in _play(adventure_id, text, user, transport):
                errors.append({"turn": turn, "message": message})
        except GameError as exc:
            errors.append({"turn": turn, "message": f"{exc.code}: {exc.message}"})
            stop = True
        except Exception as exc:  # erro do motor é justamente o que o relatório procura
            log.exception("teste: turno %s de %s quebrou", turn, adventure_id)
            errors.append({"turn": turn, "message": f"{type(exc).__name__}: {exc}"})
            stop = True
        with db.session() as conn:
            adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            errors.append({"turn": turn, "message": "a partida de teste foi apagada durante o teste"})
            played.append(row)
            break
        sim = state.load(adventure)
        now = _snapshot(sim)
        for trigger_id, info in now["triggers"].items():
            before = previous["triggers"].get(trigger_id) or {"applied": False, "last_turn": None}
            if (info["applied"] and not before["applied"]) or info["last_turn"] != before["last_turn"]:
                fired.setdefault(trigger_id, turn)
                row["fired"].append(trigger_id)
                labels.setdefault(trigger_id, "")
        for quest_id, info in now["quests"].items():
            before = previous["quests"].get(quest_id)
            if before is None or any(info[k] != before[k] for k in ("status", "value", "stages")):
                moved.setdefault(quest_id, turn)
                row["advanced"].append(quest_id)
        previous = now
        played.append(row)
        if stop or ending.ended(sim):
            break
    end = previous
    trigger_rows = []
    for trigger_id in sorted(set(start["triggers"]) | set(end["triggers"])):
        already = bool((start["triggers"].get(trigger_id) or {}).get("applied"))
        trigger_rows.append({
            "id": trigger_id, "label": labels.get(trigger_id, ""),
            "fired": trigger_id in fired, "turn": fired.get(trigger_id),
            "already_fired": already and trigger_id not in fired,
        })
    quest_rows = []
    for quest_id in sorted(set(start["quests"]) | set(end["quests"])):
        before, after = start["quests"].get(quest_id), end["quests"].get(quest_id)
        final = after or before
        quest_rows.append({
            "id": quest_id, "title": final["title"],
            "from": (before or {}).get("status") or "", "to": (after or {}).get("status") or "",
            "progress": {"value": final["value"], "target": final["target"]},
            "advanced": quest_id in moved, "turn": moved.get(quest_id),
            "new": before is None,
        })
    ended = ending.ended(sim) if adventure else None
    return {
        "adventure_id": adventure_id,
        "turns_requested": total, "turns_played": len(played),
        "turns": played, "triggers": trigger_rows, "quests": quest_rows,
        "errors": errors, "ended": (ended or {}).get("result") or "",
        "ok": not errors,
    }
