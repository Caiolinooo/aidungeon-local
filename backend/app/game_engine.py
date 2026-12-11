"""Game engine — action/continue/retry/undo/edit (PLANO.md §4.2, openapi.yaml).

Semânticas do contrato:
- Lock por aventura: geração concorrente → 409 `generation_in_progress`.
  Só a narração (action/continue/retry) usa esse lock; choices, See e
  ui-profile rodam em paralelo como auxiliares (contrato C1).
- Toda ação nova entra por `appending` + `append_action`: max_seq, insert e
  commit sob um lock próprio, porque See e narrador gravam ao mesmo tempo.
- Ganchos C3: `meta_commands.match` antes do narrador (se casar, o narrador
  não roda) e `output_sanitizer.clean_narration` antes de gravar.
- `action` persiste a ação do jogador FORMATADA (do → "\\n> You {text}\\n";
  say → '\\n> You say "{text}"\\n'; story → prosa) — byte a byte como o backup.
- `retry` só sobre a última action `continue`: regenera com o mesmo contexto
  anterior a ela e substitui (mesmo `seq`, novo `id`). Se a última ação não
  for da IA → 409. Em erro de geração, a resposta antiga é preservada.
- `undo` remove o último turno (resposta da IA + ação do jogador que a
  originou) e NUNCA remove `start` (409 `nothing_to_undo`).
- `PATCH` marca `edited_at`.
- Pós-turno (G3), depois do `done` e com o lock já solto, só em turno novo
  (retry não dispara): choices pré-geradas (C7, slot 1) em paralelo com a
  série chronicle → consequências → XP → mente → tick e, depois,
  `memory.summarizer.maybe_update()` (slot 2), best-effort. Falha do chronicle
  não cancela o resto. A mente não regrava os vínculos. Ação nova cancela
  choices e summary pendentes, nunca o chronicle.

Eventos emitidos pelo gerador (a rota serializa em SSE):
    {"event": "rules_roll", "data": {resolution}}
    {"event": "action_check", "data": {"possible": bool, "blockers": [], "risks": [], "notes": "", "cost": "", "consequence": ""}}
    {"event": "adjudication", "data": {"decision", "outcome", "reactions", "initiative"}}
    {"event": "token", "data": {"token": "..."}}
    {"event": "done",  "data": {"player_action"?: Action, "action": Action, "action_check"?: object, "adjudication"?: object}}
    {"event": "error", "data": {"message": "..."}}
`adjudication` sai antes dos tokens e não traz `relation_changes`. Esses só
entram no `done`, já filtrados para fatos observáveis. Retry e story não
emitem nem reaplicam. Antes do `done`, `turn_done {action_id, seq}` sai em
`events` (C2).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
from typing import Any, Iterator

from app import (
    action_check,
    canon,
    choices_service,
    context_builder,
    db,
    events as events_bus,
    llm_client,
    meta_commands,
    npc_bonds,
    npc_chronicle,
    npc_life,
    post_turn_state,
    output_sanitizer,
    scripting,
    settings_store,
    web_search as web_search_mod,
    world_facts,
)
from app.errors import GameError

log = logging.getLogger("aidungeon.game")


def _preempt_automatic_clips(adventure_id: str, transport: Any) -> None:
    """Mídia de fundo nunca pode bloquear a próxima ação do jogador."""
    try:
        from app import jobs
        jobs.preempt_automatic_clips(adventure_id, transport)
    except Exception:
        log.exception("não foi possível preemptar clipes automáticos de %s", adventure_id)

_locks_guard = threading.Lock()
_locks: dict[str, threading.Lock] = {}
# Trabalho pós-turno (summarizer + chronicle) não usa o lock de geração:
# esse já foi solto antes do thread. Um lock próprio por aventura impede
# dois passes de lerem os mesmos marcadores antes de qualquer um gravar.
_post_turn_guard = threading.Lock()
_post_turn_locks: dict[str, threading.Lock] = {}
_post_turn_cancels: dict[str, threading.Event] = {}
_post_turn_stops: dict[str, threading.Event] = {}
# Jogador rápido não pode deixar o resumo parado para sempre: depois de tantos
# passes adiados seguidos, a ação nova deixa o summary terminar.
_MAX_SUMMARY_DEFERRALS = 2
_summary_deferrals: dict[str, int] = {}
_append_guard = threading.Lock()
_append_locks: dict[str, threading.Lock] = {}


# --------------------------------------------------------------- locking
def _lock_for(adventure_id: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(adventure_id, threading.Lock())


def _post_turn_lock_for(adventure_id: str) -> threading.Lock:
    with _post_turn_guard:
        return _post_turn_locks.setdefault(adventure_id, threading.Lock())


def _append_lock_for(adventure_id: str) -> threading.Lock:
    with _append_guard:
        return _append_locks.setdefault(adventure_id, threading.Lock())


@contextmanager
def appending(adventure_id: str) -> Iterator[sqlite3.Connection]:
    """Transação que grava no fim da aventura. O lock cobre até o commit:
    `actions` tem UNIQUE(adventure_id, seq) e See, jogador e narrador gravam
    em paralelo."""
    with _append_lock_for(adventure_id):
        with db.session() as conn:
            yield conn


def append_action(conn: sqlite3.Connection, adventure_id: str, type_: str,
                  text: str, *, actor: str = "") -> dict:
    """Ação no próximo seq. Só dentro de `appending`."""
    last_seq = db.max_seq(conn, adventure_id)
    seq = 0 if last_seq is None else last_seq + 1
    action = db.insert_action(conn, adventure_id, seq, type_, text, actor=actor)
    db.touch_adventure(conn, adventure_id)
    return action


def acquire_generation_lock(adventure_id: str) -> bool:
    """Lock por aventura (não-bloqueante) da narração: action, continue e
    retry não rodam juntos na mesma aventura."""
    return _lock_for(adventure_id).acquire(blocking=False)


def release_generation_lock(adventure_id: str) -> None:
    try:
        lock = _lock_for(adventure_id)
        if lock.locked():
            try:
                lock.release()
            except RuntimeError:
                pass
    finally:
        try:
            from app import jobs
            jobs.resume_portrait_prepare()
        except Exception:
            log.warning("não foi possível retomar preparação de retratos", exc_info=True)


def is_any_generation_active() -> bool:
    """True quando qualquer aventura está narrando no momento."""
    with _locks_guard:
        return any(lock.locked() for lock in _locks.values())


def is_generation_active(adventure_id: str) -> bool:
    return _lock_for(adventure_id).locked()


# --------------------------------------------------------------- helpers
def _adventure_or_404(adventure_id: str) -> dict:
    with db.session() as conn:
        adv = db.get_adventure(conn, adventure_id)
    if not adv:
        raise GameError.not_found("Aventura não encontrada.")
    return adv


def _revert_applied_rules(adventure_id: str, action_id: int | None) -> None:
    """Narrador falhou depois do motor: desfaz PV/itens para a próxima tentativa."""
    if not action_id:
        return
    try:
        from app.sim import engine as sim_engine
        with appending(adventure_id) as conn:
            sim_engine.revert(conn, adventure_id, action_id)
    except Exception:
        log.warning("sim: revert falhou", exc_info=True)


def _undo_failed_turn(adventure_id: str, player_action: dict | None, retry_of: dict | None,
                      generation_id: str, closing: str = "") -> None:
    """O narrador falhou depois do motor: tudo volta ao começo do turno.

    O motor e a morte (pena de fênix gasta, ficha "dead", luto dos NPCs) já gravaram
    fichas e memórias, e o desfazer do motor só volta o sim. A foto do canon volta
    tudo; a ação do jogador fica no feed, então a foto é tirada de novo. Continuar
    não tem foto ancorada: o fim que ele ia narrar volta a esperar.
    """
    try:
        if player_action is not None and retry_of is None and player_action.get("id") is not None:
            with appending(adventure_id) as conn:
                if canon.restore(conn, adventure_id, [player_action["id"]]):
                    canon.capture(conn, adventure_id, generation_id, player_action["id"])
                    db.clear_action_rules(conn, int(player_action["id"]))
        elif player_action is None and closing:
            _reopen_closing(adventure_id, closing)
    except Exception:
        log.warning("turno falho não foi desfeito (adventure=%s)", adventure_id, exc_info=True)


def _reopen_closing(adventure_id: str, closing: str) -> None:
    try:
        from app.sim import engine as sim_engine
        sim_engine.unclose(adventure_id, closing)
    except Exception:
        log.warning("fim não voltou a esperar narração (adventure=%s)", adventure_id, exc_info=True)


def _refuse_if_ended(adventure: dict) -> None:
    """Aventura encerrada e já narrada: nenhuma ação nova (o dono reabre ou desfaz)."""
    from app.sim import ending, state as sim_state
    closed = ending.refusal(sim_state.load(adventure))
    if closed:
        raise GameError.conflict("adventure_ended", closed)


def _publish_live(adventure_id: str, type_: str, data: dict) -> None:
    """Evento do bus para quem observa. Falha aqui não interrompe o stream."""
    try:
        events_bus.publish(adventure_id, type_, data)
    except Exception:
        log.warning("live event %s not published", type_, exc_info=True)


def _turn_phase_event(adventure_id: str, phase: str, state: str,
                      started: float | None = None) -> dict:
    data = {"phase": phase, "state": state}
    if started is not None:
        data["elapsed_ms"] = max(0, int((time.monotonic() - started) * 1000))
    _publish_live(adventure_id, "turn_phase", data)
    return {"event": "turn_phase", "data": data}


def _run_turn_phase(adventure_id: str, phase: str, call) -> Iterator[dict]:
    """Executa uma chamada e sempre fecha a fase, inclusive em exceções."""
    started = time.monotonic()
    yield _turn_phase_event(adventure_id, phase, "start")
    try:
        return call()
    finally:
        yield _turn_phase_event(adventure_id, phase, "end", started)


def _format_player_text(type_: str, text: str) -> str:
    """Texto persistido da ação do jogador — mesmo formato do backup original."""
    inner = text.strip()
    if type_ == "do":
        return f"\n> You {inner}\n"
    if type_ == "say":
        return f'\n> You say "{inner}"\n'
    return inner  # story: prosa pura


def _maybe_update_memory(adventure_id: str,
                         cancel: threading.Event | None = None) -> None:
    """Hook do memory bank/summarizer — best-effort, nunca quebra a geração."""
    mod = context_builder._memory_module("summarizer")
    if mod is None or not hasattr(mod, "maybe_update"):
        return
    try:
        if cancel is None:
            mod.maybe_update(adventure_id)
        else:
            mod.maybe_update(adventure_id, cancel=cancel)
    except Exception:
        pass


def _prime_memory_query(adventure_id: str) -> None:
    """Vetor da cena para as memórias do próximo turno, fora do TTFT."""
    mod = context_builder._memory_module("retrieval")
    if mod is None or not hasattr(mod, "prime_scene_vector"):
        return
    try:
        with db.session() as conn:
            actions = db.list_actions(conn, adventure_id)
            mem_cfg = settings_store.runtime_config(conn).get("memory_bank", {})
            emb_cfg = settings_store.effective_embeddings_settings(conn)
        mod.prime_scene_vector(
            adventure_id, context_builder.story_text(actions),
            actions[-1]["seq"] if actions else None, emb_cfg,
            query_chars=int(mem_cfg.get("query_chars", mod.DEFAULT_QUERY_CHARS)))
    except Exception:
        pass
def _evaluate_consequences(adventure_id: str, transport: Any = None,
                           stop: threading.Event | None = None) -> None:
    """Registra magia, percepção e fatos sociais do último trecho canônico."""
    try:
        from app import consequences
        with db.session() as conn:
            adventure = db.get_adventure(conn, adventure_id)
            if not adventure:
                return
            actions = db.list_actions(conn, adventure_id)
            cards = db.list_cards(conn, adventure_id)
            llm_cfg = settings_store.effective_llm_settings(conn)
        passage = "\n".join(
            (action.get("text") or "") for action in actions[-3:]
            if action.get("type") in world_facts.CANON_TYPES
        )
        if not passage.strip():
            return
        evaluation = consequences.evaluate_passage(
            llm_cfg, passage, cards, adventure, transport=transport,
        )
        with db.session() as conn:
            # Turno desfeito enquanto o LLM respondia: o resultado é de um
            # trecho que não existe mais.
            if stop is not None and stop.is_set():
                return
            consequences.apply_evaluation(conn, adventure_id, evaluation)
    except Exception:
        log.warning("consequences: avaliação falhou", exc_info=True)

def _apply_progression(adventure_id: str, user: str) -> None:
    """XP por turno canônico do jogador."""
    try:
        from app import progression
        from app.sim import progress as sim_progress
        with db.session() as conn:
            player = db.player_character(conn, adventure_id, user)
            adventure = db.get_adventure(conn, adventure_id) or {}
            # Com actor no motor, o XP vem das regras: a ficha não ganha XP por turno.
            if player and sim_progress.actor_for_card(adventure, player) is None:
                progression.apply_turn_progression(conn, adventure_id, player["id"], 5)
    except Exception:
        log.warning("progression: falha ao aplicar XP", exc_info=True)


def _guard_post(label: str, fn) -> None:
    """Um passo do pós-turno. Falha fica no log e não corta o seguinte."""
    try:
        fn()
    except Exception:
        log.warning("post-turn %s falhou", label, exc_info=True)



_CHRONICLE_RETRY_S = 65.0


def _chronicle_with_retry(adventure_id: str, transport: Any, cancel: threading.Event) -> None:
    """A crônica grava roupa, ferimentos, painel e cards do turno; sem ela o
    jogo não acompanha a história. Prazo estourado ou disjuntor aberto (três
    prazos seguidos fecham as auxiliares por 60 s) ganha uma segunda chance
    depois da janela do disjuntor, a não ser que outro turno já tenha começado.
    """
    try:
        npc_chronicle.update_from_turn(adventure_id, transport)
        return
    except llm_client.LlmError as exc:
        log.warning("post-turn chronicle falhou (%s); nova tentativa em %.0f s",
                    exc.code, _CHRONICLE_RETRY_S)
    if cancel.wait(_CHRONICLE_RETRY_S):
        return
    npc_chronicle.update_from_turn(adventure_id, transport)


def _spawn_post_turn(adventure_id: str, transport: Any = None, user: str = "") -> None:
    """Fora dos testes, roda em background, depois do done e com o lock da
    aventura já solto: choices pré-geradas, o vetor da cena das memórias e,
    em série, chronicle, consequências, XP e mente, depois o summarizer.
    Retry não chama esta função."""
    if os.environ.get("AIDUNGEON_CHRONICLE", "1") == "0":
        # Modo de teste determinístico: summarizer roda síncrono e chronicle fica desligado
        _maybe_update_memory(adventure_id)
        return
    choices_service.start(adventure_id, transport=transport)
    cancel = threading.Event()
    # `stop`: o turno foi desfeito. Diferente de `cancel` (ação nova, que só
    # adia o summary), nada mais deste pós-turno pode gravar.
    stop = threading.Event()
    with _post_turn_guard:
        _post_turn_cancels[adventure_id] = cancel
        _post_turn_stops[adventure_id] = stop
    post_turn_state.begin(adventure_id)

    def _bg() -> None:
        # finally: um erro fora dos guardas não pode deixar a fila de jobs da
        # aventura segura (post_turn_state) até o teto.
        try:
            with _post_turn_lock_for(adventure_id):
                steps = (
                    ("chronicle", lambda: _chronicle_with_retry(adventure_id, transport, cancel)),
                    ("consequences", lambda: _evaluate_consequences(adventure_id, transport, stop)),
                    ("progression", lambda: _apply_progression(adventure_id, user)),
                    ("mind", lambda: npc_life.run_mind(adventure_id, transport, stop)),
                )
                for label, step in steps:
                    if stop.is_set():
                        return
                    _guard_post(label, step)
                if not cancel.is_set() and not stop.is_set():
                    _maybe_update_memory(adventure_id, cancel)
        finally:
            _finish_post_turn(adventure_id, cancel)

    threading.Thread(target=_prime_memory_query, args=(adventure_id,),
                     name="memory-query", daemon=True).start()
    threading.Thread(target=_bg, name="post-turn-worker", daemon=True).start()


def _finish_post_turn(adventure_id: str, cancel: threading.Event) -> None:
    with _post_turn_guard:
        if _post_turn_cancels.get(adventure_id) is cancel:
            del _post_turn_cancels[adventure_id]
            _post_turn_stops.pop(adventure_id, None)
            # Só o pós-turno mais recente libera a fila: o de um turno antigo
            # que termina não solta os jobs enquanto o novo ainda roda.
            post_turn_state.end(adventure_id)
        if cancel.is_set():
            _summary_deferrals[adventure_id] = _summary_deferrals.get(adventure_id, 0) + 1
        else:
            _summary_deferrals.pop(adventure_id, None)


def stop_post_turn(adventure_id: str) -> None:
    """Undo: o pós-turno do turno desfeito para no próximo passo e não grava
    o que estava esperando do LLM."""
    # Sob a trava: um turno novo que troca os eventos no meio não fica com o
    # undo marcado no evento velho.
    with _post_turn_guard:
        for events in (_post_turn_stops, _post_turn_cancels):
            event = events.get(adventure_id)
            if event is not None:
                event.set()
    choices_service.cancel(adventure_id)


def cancel_post_turn(adventure_id: str) -> None:
    """Ação nova do jogador: choices e summary pendentes do turno anterior
    perdem a vez (o summary roda no pós-turno seguinte); o chronicle segue."""
    with _post_turn_guard:
        cancel = _post_turn_cancels.get(adventure_id)
        if cancel is not None \
                and _summary_deferrals.get(adventure_id, 0) < _MAX_SUMMARY_DEFERRALS:
            cancel.set()
    choices_service.cancel(adventure_id)


def forget_adventure(adventure_id: str) -> None:
    """Aventura apagada: pós-turno cancelado, choices e eventos descartados."""
    with _post_turn_guard:
        cancel = _post_turn_cancels.pop(adventure_id, None)
        stop = _post_turn_stops.pop(adventure_id, None)
    post_turn_state.end(adventure_id)
    for event in (cancel, stop):
        if event is not None:
            event.set()
    choices_service.forget(adventure_id)
    events_bus.forget(adventure_id)


_retry_counts: dict[tuple[str, int], int] = {}


def reset_retry_counts() -> None:
    _retry_counts.clear()


def get_retry_count(adventure_id: str, seq: int) -> int:
    return _retry_counts.get((adventure_id, seq), 0)


# -------------------------------------------------------------- geração
def _advance_committed_turn(conn: sqlite3.Connection, adventure_id: str,
                            player_action: dict | None, user: str) -> str | None:
    """do/say/story do dono da vez passam a vez. continue/retry/see não entram."""
    if not user or not player_action or player_action.get("type") not in db.PLAYER_TYPES:
        return None
    adv = db.get_adventure(conn, adventure_id)
    if not adv or not adv.get("turn_mode") or (adv.get("turn_user") or "") != user:
        return None
    return db.advance_turn(conn, adv)


def _advance_world_clock(conn: sqlite3.Connection, adventure_id: str,
                         player_action: dict | None, narration: str, *,
                         engine_advanced: bool | None = None, user: str = "",
                         resolution: dict | None = None,
                         continue_id: int | None = None) -> dict | None:
    """Relógio, clima, corpo do jogador e vida dos NPCs andam no mesmo commit da
    narração, então desfazer e repetir continuam certos. Falha não derruba o turno.

    `engine_advanced`: o motor de regras já passou o tempo deste turno (o payload
    de resolução trouxe `time`). Aí só o salto da prosa ("na manhã seguinte") passa
    aqui, contado do começo do turno. None lê o mesmo de `resolution`.

    `continue_id`: o continue desta narração. Guarda nele (`world_undo`) o que o
    gancho mudou, para o retry desfazer o mundo da narração descartada e andar de
    novo com a nova. Só o continue mais recente da aventura guarda.
    """
    try:
        import copy
        from app.sim import clock, environment, life as sim_life, state as sim_state
        adventure = db.get_adventure(conn, adventure_id)
        if not adventure:
            return None
        sim = sim_state.load(adventure)
        undo = _world_undo_begin(conn, adventure, sim, player_action) if continue_id else None
        action = player_action or {}
        kind = action.get("type")
        if player_action is None and not user:
            user = _continue_user(conn, adventure)
        engine_time = (resolution or {}).get("time") if isinstance((resolution or {}).get("time"), dict) else {}
        if engine_advanced is None:
            engine_advanced = bool(engine_time)
        if not isinstance(sim.get("life"), dict):
            # Relógio novo: a hora inicial sai das 3 actions antes da narração
            # nova (que já está gravada).
            prior = [row for row in db.list_actions(conn, adventure_id) if row.get("type") != "see"]
            if prior and prior[-1].get("type") == "continue" and prior[-1].get("text") == narration:
                prior = prior[:-1]
            clock.ensure(sim, "\n".join(row.get("text") or "" for row in prior[-3:]))
        # Começo do turno: com motor, o relógio já andou os minutos da intenção.
        start = clock.now(sim) - (int(engine_time.get("minutes") or 0) if engine_advanced else 0)
        # O quanto o relógio anda neste turno, numa cópia: a vida anda o mesmo tanto.
        probe = {"life": copy.deepcopy(sim["life"])}
        info = clock.after_narration(probe, kind, action.get("text") or "", narration,
                                     engine_advanced=engine_advanced, start=start)
        minutes = info["now"] - clock.now(sim)
        lived = None
        scene = None
        if minutes > 0 and sim_life.world_on(sim):
            work = copy.deepcopy(sim)
            conn.execute("SAVEPOINT world_life")
            try:
                lived, scene = _live_world(conn, adventure, work, minutes, player_action, narration,
                                           user, resolution)
                conn.execute("RELEASE SAVEPOINT world_life")
                sim = work
            except Exception:
                log.warning("vida do mundo não andou (adventure=%s)", adventure_id, exc_info=True)
                conn.execute("ROLLBACK TO SAVEPOINT world_life")
                conn.execute("RELEASE SAVEPOINT world_life")
                lived, scene = None, None
        if lived is None:
            clock.after_narration(sim, kind, action.get("text") or "", narration,
                                  engine_advanced=engine_advanced, start=start)
        environment.note_prose_weather(sim, narration)
        if sim_life.world_on(sim):
            work = copy.deepcopy(sim)
            conn.execute("SAVEPOINT world_after")
            try:
                if scene is None:
                    scene = _scene_for(conn, adventure, work, user, player_action, narration)
                _credit_wanted(conn, adventure, work, player_action, narration, user, engine_time, scene)
                after_world_time(
                    conn, adventure_id, work, now=info["now"],
                    crossed=bool(info.get("crossed_midnight") or engine_time.get("crossed_midnight")),
                    place=scene["place"], present_ids=_present(work, scene), seed=_life_seed(work, adventure_id))
                conn.execute("RELEASE SAVEPOINT world_after")
                sim = work
            except Exception:
                log.warning("boatos e virada do dia falharam (adventure=%s)", adventure_id, exc_info=True)
                conn.execute("ROLLBACK TO SAVEPOINT world_after")
                conn.execute("RELEASE SAVEPOINT world_after")
        elif info.get("crossed_midnight") or engine_time.get("crossed_midnight"):
            after_world_time(conn, adventure_id, sim, now=info["now"], crossed=True, place=None,
                             present_ids=(), seed=None)
        db.set_sim_state(conn, adventure_id, sim)
        if player_action is not None:
            # Com motor, o desfazer junta antes/depois do turno com o estado
            # atual: o que o gancho mudou entra no "depois" para voltar junto.
            from app.sim import engine as sim_engine
            sim_engine.touch_after(conn, adventure_id, sim, ("life", "actors", "ended", "story_queue"))
        if undo is not None:
            _world_undo_end(conn, adventure_id, int(continue_id), undo, sim)
        return info
    except Exception:
        log.warning("relógio do mundo não avançou (adventure=%s)", adventure_id, exc_info=True)
        return None


def after_world_time(conn: sqlite3.Connection, adventure_id: str, sim: dict, *, now: int,
                     crossed: bool, place: dict | None, present_ids, seed,
                     paid: bool = True) -> list[str]:
    """Depois que o tempo do mundo anda (turno, botão ou tempo automático).

    O jogador ouve boatos de quem está aqui (`news.player_learns`, grava em
    `sim["life"]["known"]`; quem chama grava o sim). Na virada do dia, os
    sentimentos esfriam nas fichas e, com `paid`, a crônica do dia entra na fila.
    Com `paid`, perfis que faltam também. Sem IA aqui; `paid=False` (tempo
    automático sem ninguém jogando) não enfileira trabalho de IA.
    """
    from app import npc_feelings
    from app.sim import environment, life as sim_life, news
    world = sim_life.world_on(sim)
    learned: list[str] = []
    if world and isinstance(sim.get("life"), dict):
        learned = news.player_learns(
            sim["life"], place_id=str((place or {}).get("id") or ""),
            present_ids=sorted(str(cid) for cid in present_ids or ()),
            place_kind=environment.place_kind_of(place)[0] if place else "outro", seed=seed)
    if crossed:
        npc_feelings.refresh_all(conn, adventure_id, now)
        if paid and world:
            from app import world_chronicle
            world_chronicle.enqueue_if_due(conn, adventure_id, state=sim)
    if paid and world:
        from app import npc_profile
        npc_profile.enqueue_missing(conn, adventure_id)
    return learned


def _continue_user(conn: sqlite3.Connection, adventure: dict) -> str:
    """Quem joga num Continue: a vez da mesa; senão quem agiu por último; senão o dono."""
    user = adventure.get("turn_user") or ""
    if not user:
        row = conn.execute(
            f"SELECT actor FROM actions WHERE adventure_id=? AND type IN ({','.join('?' for _ in db.PLAYER_TYPES)}) "
            "ORDER BY seq DESC LIMIT 1", (adventure["id"], *db.PLAYER_TYPES)).fetchone()
        user = (row["actor"] if row is not None else "") or ""
    return user or adventure.get("owner") or ""


def _life_seed(sim: dict, adventure_id: str):
    seed = (sim.get("rng") or {}).get("seed") if isinstance(sim.get("rng"), dict) else None
    return seed if seed is not None else adventure_id


def _present(sim: dict, scene: dict) -> list[str]:
    """Quem está com o jogador: os citados na cena e os NPCs que a vida pôs no lugar dele."""
    place_id = str((scene.get("place") or {}).get("id") or "")
    life_state = sim.get("life") if isinstance(sim.get("life"), dict) else {}
    npcs = life_state.get("npcs") if isinstance(life_state.get("npcs"), dict) else {}
    here = {cid for cid, rec in npcs.items() if place_id and isinstance(rec, dict) and rec.get("place") == place_id}
    return sorted({str(cid) for cid in scene.get("pinned") or ()} | here)


def _scene_for(conn: sqlite3.Connection, adventure: dict, sim: dict, user: str,
               player_action: dict | None, narration: str) -> dict:
    from app.sim import life as sim_life, state as sim_state
    actor = (sim.get("actors") or {}).get(sim_state.actor_key(user))
    text = (player_action or {}).get("text") or ""
    return sim_life.scene_of(conn, adventure, sim, db.list_cards(conn, adventure["id"]), user=user,
                             text=text + "\n" + narration, actor=actor if isinstance(actor, dict) else None)


def _credit_wanted(conn: sqlite3.Connection, adventure: dict, sim: dict, player_action: dict | None,
                   narration: str, user: str, engine_time: dict, scene: dict) -> None:
    """Com motor, comer ou beber sem comida à vista virou "other" (`time.wanted`). Se a
    narração confirma (ou não há lugar conhecido), a necessidade enche agora."""
    from app.sim import life as sim_life, nature as nature_mod, state as sim_state
    wanted = engine_time.get("wanted")
    if wanted not in ("eat", "drink") or player_action is None:
        return
    actor = (sim.get("actors") or {}).get(sim_state.actor_key(user))
    if not isinstance(actor, dict) or actor.get("dead"):
        return
    names = [scene["card"]["title"]] if (scene.get("card") or {}).get("title") else []
    activity, source = sim_life.feasibility(sim, wanted, actor, scene, narration, names=names,
                                            third_person=bool(adventure.get("third_person")))
    if activity != wanted:
        return
    need = "fome" if wanted == "eat" else "sede"
    if nature_mod.need_rule(actor.get("nature") or scene.get("nature") or {}, need) != "normal":
        return
    needs = actor.get("needs") if isinstance(actor.get("needs"), dict) else {}
    gained = sim_life.ACTIVITY_RATES[wanted][need] * max(0, int(engine_time.get("minutes") or 0)) / 60
    needs[need] = int(min(100, round(float(needs.get(need) or 0) + gained)))
    actor["needs"] = needs
    deprivation = actor.get("deprivation") if isinstance(actor.get("deprivation"), dict) else {}
    deprivation[need] = 0
    actor["deprivation"] = deprivation
    sim_life.spend_food(conn, adventure, sim, actor, scene, activity, source)


def _world_undo_begin(conn: sqlite3.Connection, adventure: dict, sim: dict,
                      player_action: dict | None) -> dict:
    """O que o retry precisa para desfazer este gancho: estado, fichas, painel, memórias."""
    import copy
    adventure_id = adventure["id"]
    start = {
        "before": {key: copy.deepcopy(value) for key, value in sim.items() if key != "world"},
        "sheets": {str(card["id"]): card.get("sheet") or "" for card in db.list_cards(conn, adventure_id)},
        "ui_state": copy.deepcopy(adventure.get("ui_state") or {}),
        "memory_rowid": int(conn.execute(
            "SELECT COALESCE(MAX(rowid),0) FROM npc_memories WHERE adventure_id=?", (adventure_id,)).fetchone()[0]),
    }
    if player_action is not None and player_action.get("id") is not None:
        stored = db.get_action_rules(conn, int(player_action["id"])) or {}
        start["resolution"] = {"action_id": int(player_action["id"]),
                               "value": copy.deepcopy(stored.get("resolution"))}
    return start


def _world_undo_end(conn: sqlite3.Connection, adventure_id: str, continue_id: int, start: dict,
                    sim: dict) -> None:
    now_sheets = {str(card["id"]): card.get("sheet") or "" for card in db.list_cards(conn, adventure_id)}
    payload = {
        "before": start["before"],
        "after": {key: value for key, value in sim.items() if key != "world"},
        "sheets": {cid: old for cid, old in start["sheets"].items() if now_sheets.get(cid, old) != old},
        "memory_rowid": start["memory_rowid"],
    }
    ui_now = (db.get_adventure(conn, adventure_id) or {}).get("ui_state") or {}
    if ui_now != start["ui_state"]:
        payload["ui_state"] = start["ui_state"]
    if start.get("resolution"):
        payload["resolution"] = start["resolution"]
    # Um só por aventura: o continue anterior larga o dele.
    previous = conn.execute(
        "SELECT id FROM actions WHERE adventure_id=? AND type='continue' AND id<>? "
        "AND seq < (SELECT seq FROM actions WHERE id=?) ORDER BY seq DESC LIMIT 1",
        (adventure_id, continue_id, continue_id)).fetchone()
    if previous is not None:
        old = db.get_action_rules(conn, int(previous["id"])) or {}
        if "world_undo" in old:
            old.pop("world_undo")
            db.set_action_rules(conn, int(previous["id"]), old)
    db.merge_action_rules(conn, continue_id, {"world_undo": payload})


def _world_undo_apply(conn: sqlite3.Connection, adventure_id: str, undo: dict) -> None:
    """Retry: o mundo volta a antes do gancho da narração descartada."""
    from app.sim import engine as sim_engine, state as sim_state
    current = sim_state.load(db.get_adventure(conn, adventure_id) or {})
    db.set_sim_state(conn, adventure_id, sim_engine.undo_state(undo["before"], undo.get("after"), current))
    for card_id, sheet in (undo.get("sheets") or {}).items():
        if db.get_card(conn, adventure_id, str(card_id)):
            db.update_card(conn, adventure_id, str(card_id), {"sheet": sheet})
    if isinstance(undo.get("ui_state"), dict):
        db.update_adventure_ui_state(conn, adventure_id, undo["ui_state"])
    # Conversa particular com NPC não é fruto do turno: refazer a narração não a apaga.
    conn.execute("DELETE FROM npc_memories WHERE adventure_id=? AND rowid > ? AND kind<>'dialogue'",
                 (adventure_id, int(undo.get("memory_rowid") or 0)))
    kept = undo.get("resolution")
    if isinstance(kept, dict) and kept.get("action_id"):
        rules = db.get_action_rules(conn, int(kept["action_id"])) or {}
        if kept.get("value") is None:
            rules.pop("resolution", None)
        else:
            rules["resolution"] = kept["value"]
        db.set_action_rules(conn, int(kept["action_id"]), rules)


def _turn_player_action(conn: sqlite3.Connection, adventure_id: str, continue_action: dict) -> dict | None:
    """A ação do jogador que este continue respondeu (a anterior, sem contar See); None
    quando o continue veio de um Continuar."""
    row = conn.execute(
        "SELECT id FROM actions WHERE adventure_id=? AND seq<? AND type<>'see' ORDER BY seq DESC LIMIT 1",
        (adventure_id, int(continue_action.get("seq") or 0))).fetchone()
    action = db.get_action(conn, int(row["id"])) if row is not None else None
    return action if action and action.get("type") in db.PLAYER_TYPES else None


def _live_world(conn: sqlite3.Connection, adventure: dict, sim: dict, minutes: int,
                player_action: dict | None, narration: str, user: str,
                resolution: dict | None) -> tuple[dict, dict]:
    """Corpo do jogador e vida dos NPCs por `minutes`, gravando fichas, mortes e efeitos.

    Sem IA: a atividade sai das palavras do jogador (ou da narração sobre ele). Os
    outros jogadores da mesa andam junto, sem morrer. Devolve o salto e a cena.
    """
    import copy
    import random
    from app.sim import clock, effects as sim_effects, engine as sim_engine, life as sim_life
    from app.sim import state as sim_state
    adventure_id = adventure["id"]
    key = sim_state.actor_key(user)
    sim_life.migrate(sim)
    cards = db.list_cards(conn, adventure_id)
    actors = sim.get("actors") if isinstance(sim.get("actors"), dict) else {}
    actor = actors.get(key) if isinstance(actors.get(key), dict) else None
    if actor is None:
        card = db.player_character(conn, adventure_id, user) if user else None
        others_play = any(row.get("player_username") and sim_state.actor_key(row["player_username"]) != key
                          for row in cards)
        # Mesa com outros jogadores: quem não tem personagem não ganha corpo.
        if card is not None or not others_play:
            actor = sim_life.ensure_player(sim, key, (card or {}).get("title") or user)
    before = copy.deepcopy(actor) if actor is not None else None
    text = (player_action or {}).get("text") or ""
    scene = sim_life.scene_of(conn, adventure, sim, cards, user=user, text=text + "\n" + narration,
                              actor=actor)
    names = [scene["card"]["title"]] if (scene.get("card") or {}).get("title") else []
    third = bool(adventure.get("third_person"))
    wanted = sim_life.activity_of(text, narration, nature=scene["nature"], names=names, third_person=third)
    activity, source = sim_life.feasibility(sim, wanted, actor, scene, narration, names=names,
                                            third_person=third)
    sim_life.spend_food(conn, adventure, sim, actor, scene, activity, source)
    rng = random.Random(f"{_life_seed(sim, adventure_id)}:{clock.now(sim)}:life")
    jumped = sim_life.advance(sim, minutes, activity, key, cards, rng, 0.25,
                              locations=scene["locations"], pinned=scene["pinned"],
                              player_nature=scene["nature"], others=sim_engine.others_of(sim, cards, user))
    sim_life.pin_to_scene(sim, scene["pinned"], scene["place"], jumped["now"])
    sim_life.write_out(conn, adventure_id, jumped, cards=cards, state=sim)
    verdicts = []
    if actor is not None and jumped["lethal"] and not actor.get("dead"):
        verdicts.append(sim_life.settle_player_death(conn, adventure_id, sim, actor, scene["card"],
                                                     scene["nature"], jumped["lethal"]))
    rows = sim_effects.merge(sim_effects.body(before, actor, sim), sim_effects.from_verdicts(verdicts)) \
        if actor is not None else []
    # O corpo chega ao narrador pelo bloco de vida (`state.render_block`), não pela fila.
    if rows and player_action is not None and player_action.get("id") is not None:
        stored = db.get_action_rules(conn, int(player_action["id"])) or {}
        kept = stored.get("resolution") if isinstance(stored.get("resolution"), dict) else {}
        merged = {**kept, "effects": sim_effects.merge(kept.get("effects") or [], rows)}
        db.merge_action_rules(conn, int(player_action["id"]), {"resolution": merged})
        player_action["rules"] = {k: v for k, v in merged.items() if k != "block"}
        if isinstance(resolution, dict):
            resolution["effects"] = merged["effects"]
    return jumped, scene


def _prepare_action_check(player_action: dict | None, raw_text: str,
                          ) -> tuple[str, str, dict]:
    """Texto, tipo e config quando este turno passa pela checagem.

    O retrato do mundo é lido depois, com o sim já resolvido.
    """
    if player_action is None or player_action.get("type") not in ("do", "say"):
        return "", "", {}
    try:
        file_cfg = settings_store.load_file_settings().get("action_check") or {}
    except Exception:
        log.warning("action_check: configuração indisponível", exc_info=True)
        return "", "", {}
    if not isinstance(file_cfg, dict) or file_cfg.get("enabled") is not True:
        return "", "", {}
    text = (raw_text or "").strip()
    try:
        min_words = int(file_cfg.get("min_words", 4))
    except (TypeError, ValueError):
        min_words = 4
    if len(text.split()) < min_words:
        return "", "", {}
    return text, player_action.get("type") or "", file_cfg


def _public_sim(adventure: dict, resolution: dict | None) -> dict | None:
    """Recorte do sim já gravado. Sem RNG e sem bloco interno do narrador."""
    from app.sim import state as sim_state
    loaded = sim_state.load(adventure if isinstance(adventure, dict) else {})
    actors_raw = loaded.get("actors") if isinstance(loaded.get("actors"), dict) else {}
    foes_raw = loaded.get("foes") if isinstance(loaded.get("foes"), dict) else {}
    if resolution is None and not loaded.get("pack") and not actors_raw and not foes_raw:
        return None

    def row(item: dict) -> dict:
        return {
            "name": item.get("name") or "",
            "hp": item.get("hp"),
            "hp_max": item.get("hp_max"),
            "dead": bool(item.get("dead")),
        }

    view: dict[str, Any] = {
        "pack": loaded.get("pack") or "",
        "actors": [row(item) for item in actors_raw.values() if isinstance(item, dict)],
        "foes": [row(item) for item in foes_raw.values() if isinstance(item, dict)],
    }
    if isinstance(resolution, dict):
        changes = []
        for change in resolution.get("changes") or []:
            if not isinstance(change, dict):
                continue
            changes.append({
                "who": change.get("who") or "",
                "what": change.get("what") or "",
                "from": change.get("from"),
                "to": change.get("to"),
            })
        view["changes"] = changes
    return view


def _action_check_state(adventure_id: str, user: str,
                        resolution: dict | None) -> dict | None:
    """Mundo depois que o sim commitou status, PV e fatos do turno."""
    try:
        with db.session() as conn:
            adventure = db.get_adventure(conn, adventure_id)
            if not adventure:
                return None
            actions = db.list_actions(conn, adventure_id)
            cards = db.list_cards(conn, adventure_id)
            state = action_check.collect_state(conn, adventure, actions, cards, user)
        sim_view = _public_sim(adventure, resolution)
        if sim_view is not None:
            state["sim"] = sim_view
            # O sim é autoridade para PV/morte; a ficha ainda pode dizer "alive".
            foes = sim_view.get("foes") or []
            for row in (sim_view.get("actors") or []) + foes:
                name = str(row.get("name") or "").strip().casefold()
                if not name:
                    continue
                status = "dead" if row.get("dead") else "alive"
                hp = row.get("hp")
                targets = list(state.get("present_npcs") or [])
                player = state.get("player")
                if isinstance(player, dict):
                    targets.append(player)
                matched = False
                for target in targets:
                    if str(target.get("name") or "").strip().casefold() != name:
                        continue
                    matched = True
                    target["status"] = status
                    if hp is not None:
                        target["hp"] = hp
                        stats = target.get("stats")
                        if isinstance(stats, dict):
                            stats["hp"] = hp
                if not matched and row in foes:
                    state.setdefault("present_npcs", []).append({
                        "name": row.get("name") or "", "status": status, "hp": hp,
                    })
                state["absent"] = [
                    item for item in state.get("absent") or []
                    if str(item).strip().casefold() != name
                ]
        return state
    except Exception:
        log.warning("action_check: estado indisponível", exc_info=True)
        return None


def _apply_action_check(built, text: str, type_: str, state: dict | None,
                        llm_cfg: dict, transport: Any, cfg: dict, cancel=None,
                        *, allow_llm: bool = True,
                        blockers: list[str] | None = None,
                        adventure_id: str = ""):
    """Injeta o bloco no contexto. None se não houve veredito; nunca propaga."""
    if state is None:
        return None
    try:
        verdict = action_check.check_action(
            text, type_, state, llm_cfg=llm_cfg, transport=transport, cfg=cfg,
            cancel=cancel, allow_llm=allow_llm, blockers=blockers,
        )
    except llm_client.LlmCancelled:
        raise
    except Exception:
        log.warning("action_check: checagem falhou", exc_info=True)
        return None
    if verdict is None or not built.messages:
        return verdict
    built.messages[-1] = {
        "role": built.messages[-1]["role"],
        "content": context_builder.with_reference(
            built.messages[-1]["content"],
            action_check.verdict_block(verdict, _impossible_line(adventure_id, verdict))),
    }
    return verdict


def _impossible_line(adventure_id: str, verdict) -> str:
    """Instrução da faixa "impossível", com o nome e o texto que o mundo trocou."""
    if getattr(verdict, "possible", True):
        return ""
    from app.sim import outcomes, state as sim_state
    sim = None
    if adventure_id:
        try:
            with db.session() as conn:
                sim = sim_state.load(db.get_adventure(conn, adventure_id) or {})
        except Exception:
            log.warning("action_check: estado do mundo indisponível", exc_info=True)
    return outcomes.narrator_line(sim, "impossible")


def _npc_gate_world_check(adventure_id: str, player_action: dict | None,
                          raw_query_text: str, llm_cfg: dict, transport: Any,
                          user: str, *, action_blockers: list[str] | None = None,
                          cancel=None) -> dict | None:
    from app import npc_gate

    if player_action is None:
        return npc_gate.own_beat(adventure_id, llm_cfg, transport, cancel=cancel)
    world_check = None
    if action_blockers is not None:
        world_check = {"action_blockers": action_blockers[:8]}
    return npc_gate.decide(
        adventure_id,
        player_action.get("text") or raw_query_text or "",
        llm_cfg,
        transport,
        user,
        world_check=world_check,
        cancel=cancel,
    )


def _compliance_flag(text: str, adjudication: dict | None) -> list[str]:
    """O narrador obedeceu a uma decisão refuse/partial."""
    decision = str((adjudication or {}).get("decision") or "").strip().lower()
    if decision not in ("refuse", "partial"):
        return []
    from app import world_facts
    if world_facts.narration_lacks_refusal(text):
        return ["compliance"]
    return []


def _living_roster(adventure_id: str) -> list[dict]:
    """NPCs vivos para o cue. Morto, missing e o jogador ficam de fora."""
    from app import npc_assets
    roster = []
    with db.session() as conn:
        for card in db.list_cards(conn, adventure_id):
            if (card.get("type") or "") != "character" or card.get("player_username"):
                continue
            sheet = npc_assets.parse_sheet(card.get("sheet") or "")
            if not npc_bonds._living(sheet):
                continue
            name = (card.get("title") or "").strip()
            if not name:
                continue
            roster.append({"name": name, "card_id": card.get("id")})
    return roster


def _visual_map(conn: sqlite3.Connection, adventure_id: str) -> dict[str, str]:
    from app import npc_assets
    snap: dict[str, str] = {}
    for card in db.list_cards(conn, adventure_id):
        sheet = npc_assets.parse_sheet(card.get("sheet") or "")
        visual = sheet.get("visual_state")
        snap[str(card["id"])] = (
            json.dumps(visual, sort_keys=True, ensure_ascii=False)
            if isinstance(visual, dict) else ""
        )
    return snap


def _sync_visual_changes(conn: sqlite3.Connection, adventure_id: str,
                         before: dict[str, str]) -> None:
    """Enfileira retrato só de quem mudou `visual_state`. O job segue assíncrono."""
    from app import portrait_sync
    after = _visual_map(conn, adventure_id)
    for card_id, visual in after.items():
        if before.get(card_id) == visual:
            continue
        try:
            portrait_sync.sync_card(conn, adventure_id, card_id)
        except Exception:
            log.warning("portrait_sync: card %s não sincronizado", card_id, exc_info=True)


def _public_reaction(raw: dict) -> dict:
    item = {
        "npc": raw.get("npc") or "",
        "card_id": raw.get("card_id") or "",
        "reaction": raw.get("reaction") or "",
        "line": raw.get("line") or "",
    }
    for key in ("emotion", "pose"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            item[key] = value.strip()
    return item


def _public_relation_changes(changes) -> list[dict]:
    """Só o fato observável. Motivação oculta não atravessa reason/evidence."""
    public = []
    for raw in changes or []:
        if not isinstance(raw, dict):
            continue
        delta_raw = raw.get("delta") if isinstance(raw.get("delta"), dict) else {}
        delta = {}
        for key, value in delta_raw.items():
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            delta[str(key)] = value
        public.append({
            "card_id": str(raw.get("card_id") or ""),
            "name": str(raw.get("name") or ""),
            "target": str(raw.get("target") or ""),
            "delta": delta,
            "reason": str(raw.get("reason") or ""),
            "evidence": str(raw.get("evidence") or ""),
        })
    return public


def _public_adjudication(adjudication: dict | None,
                         relation_changes=None, *,
                         include_changes: bool = False) -> dict | None:
    """SSE: decision/outcome/reactions/initiative. `done` soma relation_changes."""
    if not isinstance(adjudication, dict):
        return None
    reactions = []
    for raw in adjudication.get("reactions") or []:
        if isinstance(raw, dict):
            reactions.append(_public_reaction(raw))
    initiative = None
    raw_beat = adjudication.get("initiative")
    if isinstance(raw_beat, dict):
        initiative = {
            "npc": raw_beat.get("npc") or "",
            "card_id": raw_beat.get("card_id") or "",
            "line": raw_beat.get("line") or "",
        }
        if not initiative["npc"] and not initiative["line"]:
            initiative = None
    public = {
        "decision": str(adjudication.get("decision") or "allow"),
        "outcome": str(adjudication.get("outcome") or ""),
        "reactions": reactions,
        "initiative": initiative,
    }
    for key in ("matched_rules", "npc_choices"):
        if adjudication.get(key):
            public[key] = adjudication[key]
    if adjudication.get("decision_model"):
        public["decision_model"] = adjudication["decision_model"]
    if include_changes:
        public["relation_changes"] = _public_relation_changes(relation_changes)
    return public


def _actor_name(conn: sqlite3.Connection, adventure_id: str, user: str) -> str:
    if not user:
        return ""
    card = db.player_character(conn, adventure_id, user)
    title = ((card or {}).get("title") or "").strip()
    return title or user


def _correct_narration(text: str, *, player_text: str, retry_of, built,
                       llm_cfg: dict, sampler: dict, transport,
                       out_script: str | None,
                       extra_flags: list[str] | None = None,
                       adjudication: dict | None = None,
                       adventure_id: str = "",
                       cancel=None) -> tuple[str, list[str]]:
    """Um retry silencioso quando a prosa viola as regras. Empate fica com a segunda."""
    expected = "pt" if output_sanitizer.looks_portuguese(player_text) else ""
    flags = output_sanitizer.quality_flags(text, expected_language=expected)
    for flag in extra_flags or []:
        if flag not in flags:
            flags.append(flag)
    if adventure_id:
        from app import death_rules
        with db.session() as conn:
            cards = db.list_cards(conn, adventure_id)
        if death_rules.dead_acting_alive(cards, text) and "dead_acting_alive" not in flags:
            flags.append("dead_acting_alive")
    if not flags or retry_of is not None:
        return text, flags
    log.info("narrator quality flags %s — one corrective retry", flags)
    retry_messages = [dict(message) for message in built.messages]
    note = (
        "Your previous attempt broke these rules: "
        + ", ".join(flags)
        + ". Rewrite the same beat, obeying them."
    )
    if adjudication:
        decided = (adjudication.get("outcome") or adjudication.get("cue") or "").strip()
        if decided:
            note += " O GM já decidiu o fato: " + decided[:500]
    if "compliance" in flags:
        note += (
            " The action was refused: do not write the NPC obeying, "
            "undressing, kissing back, or leaving with the player. "
            "Show their own refusal/reaction instead."
        )
    if "dead_acting_alive" in flags:
        note += (
            " A dead character was shown alive. Dead people cannot speak, act, "
            "move, smile, adjust objects or keep working. Describe only the corpse "
            "or the living people's reaction. Do not invent resurrection."
        )
    if retry_messages:
        last = retry_messages[-1]
        retry_messages[-1] = {
            "role": last["role"],
            "content": (last.get("content") or "") + "\n" + note,
        }
    retry_sampler = dict(sampler)
    retry_sampler["temperature"] = round(
        min(1.0, float(sampler.get("temperature", 0.85)) + 0.1), 4)
    parts: list[str] = []
    try:
        for token in llm_client.stream_chat_completion(
                llm_cfg, retry_messages, sampler=retry_sampler,
                stop=built.stop_sequences, transport=transport, cancel=cancel):
            parts.append(token)
    except llm_client.LlmCancelled:
        raise
    except llm_client.LlmError:
        log.warning("corrective retry failed; keeping the first narration")
        return text, flags
    alt = output_sanitizer.clean_narration("".join(parts), False)
    alt = npc_bonds.strip_leaked(alt)
    if out_script:
        alt = scripting.run_output_modifier(out_script, alt)
    if not alt.strip():
        return text, flags
    alt_flags = output_sanitizer.quality_flags(alt, expected_language=expected)
    if len(alt_flags) <= len(flags):
        return alt, alt_flags
    return text, flags


def _stream_generation(adventure_id: str, *, player_action: dict | None,
                       retry_of: dict | None,
                       retry_count: int = 0,
                       web_search: bool = False,
                       raw_query_text: str = "",
                       transport: Any,
                       user: str = "",
                       cancel: threading.Event | None = None,
                       generation_id: str = "",
                       turn_runner: Any = None) -> Iterator[dict]:
    """Gerador de eventos. Contexto = ações atuais (retry: sem a antiga).

    `turn_runner`: no lugar de `sim_engine.run_turn` (a rodada da mesa resolve
    cada jogador pelo motor e devolve uma resolução só; ver `coop.round_runner`).
    """

    def events() -> Iterator[dict]:
        full: list[str] = []
        lock_released = False
        web_sources: list[dict] = []
        new_turn: str | None = None
        try:
            verdict = None
            adjudication = None
            relation_changes: list[dict] = []
            check_state = None
            check_cfg: dict = {}
            check_text = ""
            check_type = ""
            resolution = None
            applied_action_id = None
            rules_block = ""
            closing = ""
            if cancel is not None and cancel.is_set():
                raise llm_client.LlmCancelled("Chamada à IA cancelada.")
            with db.session() as conn:
                adventure = db.get_adventure(conn, adventure_id)
                actions = db.list_actions(conn, adventure_id)
                if retry_of is not None:
                    actions = [a for a in actions if a["id"] != retry_of["id"]]
                cfg = settings_store.runtime_config(conn)
                built = context_builder.build_context(adventure, actions, cfg, conn)
                llm_cfg = cfg["llm"]
                sampler = dict(cfg["sampler"])
                preferences = (adventure.get("ui_state") or {}).get("_generation") or {}
                if isinstance(preferences, dict):
                    try:
                        if "max_tokens" in preferences:
                            sampler["max_tokens"] = max(100, min(2048, int(preferences["max_tokens"])))
                        if "temperature" in preferences:
                            sampler["temperature"] = max(0.0, min(2.0, float(preferences["temperature"])))
                    except (TypeError, ValueError):
                        log.warning("preferências de geração inválidas; usando defaults")
                if retry_of is not None and retry_count > 0:
                    base_t = float(sampler.get("temperature", 0.85))
                    step = float(sampler.get("retry_temperature_step", 0.05))
                    max_t = float(sampler.get("max_retry_temperature", 1.15))
                    sampler["temperature"] = round(min(base_t + step * retry_count, max_t), 4)
                check_text, check_type, check_cfg = _prepare_action_check(
                    player_action, raw_query_text)

            from app.sim import engine as sim_engine
            if player_action is not None and retry_of is None:
                outcome = yield from _run_turn_phase(
                    adventure_id, "intent",
                    lambda: (turn_runner or sim_engine.run_turn)(
                        adventure_id, adventure, player_action, actions, user,
                        llm_cfg, cfg, transport, cancel=cancel,
                    ))
                if outcome and outcome.get("refusal"):
                    refusal = outcome["refusal"]
                    with appending(adventure_id) as conn:
                        canon.restore(conn, adventure_id, [player_action["id"]])
                        db.delete_action(conn, player_action["id"])
                        metadata = {
                            "actor": user, "entity_id": str(player_action["id"]),
                            "turn_seq": player_action["seq"],
                            "generation_id": generation_id,
                        }
                        events_bus.record(conn, adventure_id, "undo", {}, **metadata)
                        events_bus.record(
                            conn, adventure_id, "generation_failed",
                            {"message": refusal, "code": "rules_refused"}, **metadata,
                        )
                    yield {"event": "refused", "data": {
                        "action_id": player_action["id"], "reason": refusal,
                    }}
                    yield {"event": "error", "data": {
                        "message": refusal, "code": "rules_refused",
                    }}
                    return
                if outcome and outcome.get("resolution"):
                    resolution = outcome["resolution"]
                    applied_action_id = player_action["id"]
                    rules_block = resolution.get("block") or ""
            elif retry_of is not None:
                with db.session() as conn:
                    kept = db.get_action_rules(conn, int(retry_of["id"])) or {}
                rules_block = kept.get("closing_block") or sim_engine.reuse_block(actions, retry_of) or ""
            if retry_of is None and resolution is None and (
                    player_action is None or player_action.get("type") == "story"):
                # Fim vindo do gancho (morte de sede): Continuar e story narram o fechamento.
                closing = sim_engine.closing_block(adventure_id)
                rules_block = closing or rules_block

            if cancel is not None and cancel.is_set():
                raise llm_client.LlmCancelled("Chamada à IA cancelada.")
            if web_search and raw_query_text.strip():
                research = web_search_mod.research_context(
                    raw_query_text,
                    llm_cfg=llm_cfg,
                    language="pt",
                    mode="always",
                    max_results=3,
                    transport=transport,
                )
                web_sources = research.get("sources") or []
                ctx_block = research.get("context_block") or ""
                if ctx_block and built.messages:
                    built.messages[-1] = {
                        "role": built.messages[-1]["role"],
                        "content": context_builder.with_reference(
                            built.messages[-1]["content"], ctx_block),
                    }

            # Scripting hook: context modifier (before LLM dispatch)
            ctx_script = scripting.get_adventure_script(adventure_id, "context_modifier")
            if ctx_script:
                built.messages = scripting.run_context_modifier(ctx_script, built.messages)

            if rules_block and built.messages:
                built.messages[-1] = {
                    "role": built.messages[-1]["role"],
                    "content": context_builder.with_reference(
                        built.messages[-1]["content"], rules_block),
                }
            if resolution is not None and player_action is not None:
                rolled = {
                    **{key: value for key, value in resolution.items() if key != "block"},
                    "action_id": player_action["id"],
                }
                yield {"event": "rules_roll", "data": rolled}
                _publish_live(adventure_id, "rules_roll", rolled)

            social_turn = retry_of is None and (
                player_action is None or player_action.get("type") in ("do", "say")
            )
            blockers = None
            if check_text:
                check_state = _action_check_state(adventure_id, user, resolution)
                if check_state is not None:
                    blockers = action_check.hard_blockers(check_state)

            def run_check():
                return _apply_action_check(
                    built, check_text, check_type, check_state, llm_cfg, transport,
                    check_cfg, cancel=cancel, allow_llm=check_type != "say",
                    blockers=blockers, adventure_id=adventure_id)

            def adjudicate():
                return _npc_gate_world_check(
                    adventure_id, player_action, raw_query_text, llm_cfg,
                    transport, user, action_blockers=blockers, cancel=cancel)

            if check_text and social_turn:
                check_started = time.monotonic()
                gate_started = time.monotonic()
                yield _turn_phase_event(adventure_id, "action_check", "start")
                yield _turn_phase_event(adventure_id, "npc_gate", "start")
                executor = ThreadPoolExecutor(max_workers=2)
                check_future = executor.submit(run_check)
                gate_future = executor.submit(adjudicate)
                pending = {
                    check_future: ("action_check", check_started),
                    gate_future: ("npc_gate", gate_started),
                }
                try:
                    while pending:
                        finished, _ = wait(tuple(pending), return_when=FIRST_COMPLETED)
                        for future in finished:
                            phase, started = pending.pop(future)
                            yield _turn_phase_event(
                                adventure_id, phase, "end", started)
                    verdict = check_future.result()
                    try:
                        adjudication = gate_future.result()
                    except llm_client.LlmCancelled:
                        raise
                    except Exception:
                        log.warning("npc_gate: adjudicador indisponível", exc_info=True)
                        adjudication = None
                finally:
                    executor.shutdown(wait=True)
                    for phase, started in pending.values():
                        yield _turn_phase_event(adventure_id, phase, "end", started)
            else:
                if check_text:
                    verdict = yield from _run_turn_phase(
                        adventure_id, "action_check", run_check)
                if social_turn:
                    try:
                        adjudication = yield from _run_turn_phase(
                            adventure_id, "npc_gate", adjudicate)
                    except llm_client.LlmCancelled:
                        raise
                    except Exception:
                        log.warning("npc_gate: adjudicador indisponível", exc_info=True)
                        adjudication = None

            if verdict is not None:
                payload = verdict.to_dict()
                yield {"event": "action_check", "data": payload}
                # No barramento também: os outros jogadores veem a checagem
                # da ação (com o id da ação para amarrar no balão).
                live = dict(payload)
                if player_action:
                    live["action_id"] = player_action.get("id")
                    live["seq"] = player_action.get("seq")
                _publish_live(adventure_id, "action_check", live)

            if social_turn:
                from app import npc_gate
                roster = _living_roster(adventure_id)
                cue = npc_gate.cue_block(adjudication, roster)
                if cue and built.messages:
                    last = built.messages[-1]
                    built.messages[-1] = {
                        "role": last["role"],
                        "content": (last.get("content") or "") + "\n" + cue,
                    }
                visible = _public_adjudication(adjudication)
                if visible is not None:
                    yield {"event": "adjudication", "data": visible}
                    _publish_live(adventure_id, "adjudication", visible)

            stream_state = llm_client.StreamState()
            narrative_started = time.monotonic()
            narrative_open = True
            yield _turn_phase_event(adventure_id, "narrative_wait", "start")
            yield _turn_phase_event(adventure_id, "narrative_ttft", "start")
            try:
                for token in llm_client.stream_chat_completion(
                        llm_cfg, built.messages, sampler=sampler,
                        stop=built.stop_sequences, transport=transport,
                        state=stream_state, cancel=cancel):
                    if narrative_open:
                        yield _turn_phase_event(
                            adventure_id, "narrative_wait", "end", narrative_started)
                        yield _turn_phase_event(
                            adventure_id, "narrative_ttft", "end", narrative_started)
                        narrative_open = False
                    full.append(token)
                    _publish_live(adventure_id, "token", {"token": token})
                    yield {"event": "token", "data": {"token": token}}
            finally:
                if narrative_open:
                    yield _turn_phase_event(
                        adventure_id, "narrative_wait", "end", narrative_started)
                    yield _turn_phase_event(
                        adventure_id, "narrative_ttft", "end", narrative_started)

            text = output_sanitizer.clean_narration("".join(full), stream_state.truncated)
            text = npc_bonds.strip_leaked(text)
            # Scripting hook: output modifier (after generation completion)
            out_script = scripting.get_adventure_script(adventure_id, "output_modifier")
            if out_script:
                text = scripting.run_output_modifier(out_script, text)
            player_text = (player_action or {}).get("text") or raw_query_text or ""
            compliance = _compliance_flag(text, adjudication)
            text, quality = yield from _run_turn_phase(
                adventure_id, "correction",
                lambda: _correct_narration(
                    text, player_text=player_text, retry_of=retry_of, built=built,
                    llm_cfg=llm_cfg, sampler=sampler, transport=transport,
                    out_script=out_script,
                    extra_flags=compliance,
                    adjudication=adjudication,
                    adventure_id=adventure_id,
                    cancel=cancel,
                ))
            beat = (adjudication or {}).get("initiative") or {}
            if beat.get("line") and beat.get("npc") and beat["npc"].casefold() not in text.casefold():
                text = (text.rstrip() + "\n\n" + beat["line"]).strip()
            # Trocas de nomes e frases dos mods ligados, sobre o texto final.
            from app import mods as mod_catalog
            text = mod_catalog.apply_replacements(adventure_id, text)
            if not text.strip():
                # Só notas de contexto (cortadas pela stop ou pelo sanitizer) ou
                # resposta vazia: um continue vazio quebraria choices e chronicle.
                _revert_applied_rules(adventure_id, applied_action_id)
                _undo_failed_turn(adventure_id, player_action, retry_of, generation_id, closing)
                if player_action is None:
                    _discard_pending_canon(adventure_id, generation_id)
                source = player_action or retry_of or {}
                payload = {
                    "message": "O narrador não devolveu texto; nada foi salvo. Tente novamente.",
                }
                events_bus.publish(
                    adventure_id, "generation_failed", payload,
                    actor=user, entity_id=str(source.get("id") or ""),
                    turn_seq=source.get("seq"), generation_id=generation_id,
                )
                yield {"event": "error", "data": payload}
                return

            if cancel is not None and cancel.is_set():
                raise llm_client.LlmCancelled("Chamada à IA cancelada.")
            with appending(adventure_id) as conn:
                if retry_of is not None:
                    # O mundo da narração descartada (salto de "na manhã seguinte", comer
                    # lido na prosa, NPCs, morte) sai antes; a nova anda de novo.
                    stored = db.get_action_rules(conn, int(retry_of["id"])) or {}
                    undo = stored.get("world_undo") if isinstance(stored.get("world_undo"), dict) else None
                    prior = _turn_player_action(conn, adventure_id, retry_of) if undo else None
                    if undo:
                        _world_undo_apply(conn, adventure_id, undo)
                    # substitui: mesmo seq, novo id (apaga a antiga só no sucesso)
                    db.delete_action(conn, retry_of["id"])
                    action = db.insert_action(conn, adventure_id, retry_of["seq"],
                                              "continue", text)
                    canon.reanchor(conn, adventure_id, retry_of["id"], action["id"])
                    db.touch_adventure(conn, adventure_id)
                    if stored.get("closing_block"):
                        db.merge_action_rules(conn, action["id"], {"closing_block": stored["closing_block"]})
                    if undo:
                        prior_rules = (db.get_action_rules(conn, int(prior["id"])) or {}) if prior else {}
                        _advance_world_clock(
                            conn, adventure_id, prior, text, user=(prior or {}).get("actor") or "",
                            resolution=prior_rules.get("resolution") if prior else None,
                            continue_id=action["id"])
                else:
                    action = append_action(conn, adventure_id, "continue", text)
                    canon.attach(conn, adventure_id, generation_id, action["id"])
                    if closing:
                        db.merge_action_rules(conn, action["id"], {"closing_block": closing})
                    _advance_world_clock(
                        conn, adventure_id, player_action, text,
                        engine_advanced=bool((resolution or {}).get("time")),
                        user=user, resolution=resolution, continue_id=action["id"])
                if quality:
                    db.merge_action_rules(conn, action["id"], {"quality_flags": quality})
                    action["quality_flags"] = quality
                    if player_action is not None:
                        db.merge_action_rules(
                            conn, player_action["id"], {"quality_flags": quality})
                        player_action["quality_flags"] = quality
                # O evento público sai depois que a action já contém a reação.
                # Relação e visual no mesmo commit da prosa. Falha não apaga
                # a narração. Story e retry não entram: um turno aplica uma vez.
                if social_turn:
                    from app.sim import triggers as sim_triggers
                    sim_triggers.commit_narrative(conn, adventure_id, user, (adjudication or {}).get("matched_rules"), action["seq"])
                    try:
                        before_visual = _visual_map(conn, adventure_id)
                        social_text = raw_query_text if player_action is not None else ""
                        raw_changes = npc_bonds.apply_adjudication(
                            conn,
                            adventure_id,
                            adjudication or {},
                            int(action["seq"]),
                            player_text=social_text,
                            actor_name=_actor_name(conn, adventure_id, user),
                        )
                        relation_changes = raw_changes if isinstance(raw_changes, list) else []
                        _sync_visual_changes(conn, adventure_id, before_visual)
                    except Exception:
                        log.warning("npc_bonds: adjudicação não aplicada", exc_info=True)
                        relation_changes = []
                    try:
                        from app import npc_gate
                        npc_gate.remember(conn, adventure_id, adjudication)
                    except Exception:
                        log.warning("npc_gate: histórico não gravado", exc_info=True)
                persisted = None
                if retry_of is not None:
                    persisted = retry_of.get("adjudication")
                elif isinstance(adjudication, dict) or relation_changes:
                    persisted = _public_adjudication(
                        adjudication if isinstance(adjudication, dict) else {
                            "decision": "allow", "outcome": "", "reactions": [],
                            "initiative": None,
                        }, relation_changes, include_changes=True)
                if persisted:
                    db.merge_action_rules(conn, action["id"], {"adjudication": persisted})
                    action["adjudication"] = persisted
                events_bus.record(
                    conn, adventure_id, "action", action,
                    actor="assistant", entity_id=str(action["id"]),
                    turn_seq=action["seq"], generation_id=generation_id,
                )
                new_turn = _advance_committed_turn(conn, adventure_id, player_action, user)
                if new_turn is not None:
                    events_bus.record(
                        conn, adventure_id, "turn_changed", {"turn_user": new_turn},
                        entity_id=str(action["id"]), turn_seq=action["seq"],
                        generation_id=generation_id,
                    )
                events_bus.record(
                    conn, adventure_id, "turn_done",
                    {"action_id": action["id"], "seq": action["seq"]},
                    actor="assistant", entity_id=str(action["id"]),
                    turn_seq=action["seq"], generation_id=generation_id,
                )

            data: dict[str, Any] = {"action": action}
            if player_action is not None:
                data["player_action"] = player_action
            if web_sources:
                data["web_sources"] = web_sources
            if verdict is not None:
                data["action_check"] = verdict.to_dict()
            if resolution is not None:
                data["rules"] = {key: value for key, value in resolution.items() if key != "block"}
            if action.get("adjudication"):
                data["adjudication"] = action["adjudication"]

            # Libera o lock antes de emitir 'done' para que chamadas imediatas do
            # cliente (ex.: /choices no onDone) nunca tomem 409 por corrida de thread.
            release_generation_lock(adventure_id)
            lock_released = True
            if retry_of is None:
                _spawn_post_turn(adventure_id, transport, user)
            yield {"event": "done", "data": data}
        except llm_client.LlmCancelled as exc:
            _revert_applied_rules(adventure_id, applied_action_id)
            if player_action is None and closing:
                _reopen_closing(adventure_id, closing)
            source = player_action or retry_of or {}
            metadata = {
                "actor": user, "entity_id": str(source.get("id") or ""),
                "turn_seq": source.get("seq"), "generation_id": generation_id,
            }
            payload = {"message": exc.message, "code": "llm_cancelled"}
            if player_action is not None and retry_of is None:
                with appending(adventure_id) as conn:
                    canon.restore(conn, adventure_id, [player_action["id"]])
                    db.delete_action(conn, player_action["id"])
                    events_bus.record(conn, adventure_id, "undo", {}, **metadata)
                    events_bus.record(
                        conn, adventure_id, "generation_cancelled", payload, **metadata)
            else:
                _discard_pending_canon(adventure_id, generation_id)
                events_bus.publish(adventure_id, "generation_cancelled", payload, **metadata)
            yield {"event": "error", "data": payload}
        except llm_client.LlmError as exc:
            _revert_applied_rules(adventure_id, applied_action_id)
            _undo_failed_turn(adventure_id, player_action, retry_of, generation_id, closing)
            _discard_pending_canon(adventure_id, generation_id)
            source = player_action or retry_of or {}
            payload = {"message": exc.message, "code": exc.code}
            events_bus.publish(
                adventure_id, "generation_failed", payload,
                actor=user, entity_id=str(source.get("id") or ""),
                turn_seq=source.get("seq"), generation_id=generation_id,
            )
            yield {"event": "error", "data": payload}
        except Exception as exc:  # defesa — o stream sempre termina com erro legível
            _revert_applied_rules(adventure_id, applied_action_id)
            _undo_failed_turn(adventure_id, player_action, retry_of, generation_id, closing)
            _discard_pending_canon(adventure_id, generation_id)
            source = player_action or retry_of or {}
            payload = {"message": f"{type(exc).__name__}: {exc}",
                       "code": "generation_failed"}
            events_bus.publish(
                adventure_id, "generation_failed", payload,
                actor=user, entity_id=str(source.get("id") or ""),
                turn_seq=source.get("seq"), generation_id=generation_id,
            )
            yield {"event": "error", "data": {"message": payload["message"]}}
        finally:
            if not lock_released:
                release_generation_lock(adventure_id)

    return events()


def handle_action(adventure_id: str, type_: str, text: str,
                  transport: Any = None, *,
                  web_search: bool = False,
                  user: str = "",
                  cancel: threading.Event | None = None,
                  turn_runner: Any = None,
                  canon_view: dict | None = None) -> Iterator[dict]:
    """POST /action: persiste a ação do jogador e streama a resposta da IA.

    `canon_view`: foto do estado tirada antes de algo que este turno já fez (a
    viagem pelo mapa); é ela que o desfazer restaura.
    """
    adventure = _adventure_or_404(adventure_id)
    if type_ not in db.PLAYER_TYPES:
        raise GameError.conflict("invalid_action_type", f"type deve ser um destes: {db.PLAYER_TYPES}")
    cmd = meta_commands.match(text, type_)
    if cmd is not None:
        return _meta_command_events(adventure_id, cmd, transport)
    _refuse_if_ended(adventure)
    if not acquire_generation_lock(adventure_id):
        raise GameError.conflict("generation_in_progress",
                                 "Já há uma geração em andamento nesta aventura.")
    generation_id = db.new_id()
    try:
        _preempt_automatic_clips(adventure_id, transport)
        cancel_post_turn(adventure_id)
        # Scripting hook: input modifier (before input processing)
        in_script = scripting.get_adventure_script(adventure_id, "input_modifier")
        if in_script:
            mod_action = scripting.run_input_modifier(in_script, {"type": type_, "text": text})
            if isinstance(mod_action, dict):
                type_ = mod_action.get("type", type_)
                text = mod_action.get("text", text)

        with appending(adventure_id) as conn:
            player_action = append_action(conn, adventure_id, type_,
                                          _format_player_text(type_, text),
                                          actor=user)
            _retry_counts.pop((adventure_id, player_action["seq"]), None)
            events_bus.record(
                conn, adventure_id, "player_action", player_action,
                actor=user, entity_id=str(player_action["id"]),
                turn_seq=player_action["seq"], generation_id=generation_id,
            )
            canon.capture(conn, adventure_id, generation_id, player_action["id"], view=canon_view)
    except Exception:
        release_generation_lock(adventure_id)
        raise
    return _stream_generation(adventure_id, player_action=player_action,
                              retry_of=None, retry_count=0,
                              web_search=web_search, raw_query_text=text,
                              transport=transport, user=user, cancel=cancel,
                              generation_id=generation_id, turn_runner=turn_runner)


def _meta_command_events(adventure_id: str, cmd: meta_commands.MetaCommand,
                         transport: Any) -> Iterator[dict]:
    """Meta-comando no lugar do narrador: sem lock de geração, nada vira prosa."""
    try:
        yield from meta_commands.execute(adventure_id, cmd, transport)
    except llm_client.LlmError as exc:
        yield {"event": "error", "data": {"message": exc.message}}
    except Exception as exc:  # defesa — o stream sempre termina com erro legível
        yield {"event": "error", "data": {"message": f"{type(exc).__name__}: {exc}"}}


def handle_continue(adventure_id: str, transport: Any = None, *,
                    cancel: threading.Event | None = None) -> Iterator[dict]:
    """POST /continue: a IA segue sozinha (sem nova entrada do jogador)."""
    _refuse_if_ended(_adventure_or_404(adventure_id))
    if not acquire_generation_lock(adventure_id):
        raise GameError.conflict("generation_in_progress",
                                 "Já há uma geração em andamento nesta aventura.")
    # O finally do gerador não roda se o preparo estourar antes do return.
    try:
        _preempt_automatic_clips(adventure_id, transport)
        cancel_post_turn(adventure_id)
        generation_id = db.new_id()
        with appending(adventure_id) as conn:
            canon.capture(conn, adventure_id, generation_id)
        return _stream_generation(adventure_id, player_action=None,
                                  retry_of=None, retry_count=0, transport=transport,
                                  cancel=cancel, generation_id=generation_id)
    except BaseException:
        release_generation_lock(adventure_id)
        raise


def handle_retry(adventure_id: str, transport: Any = None, *,
                 retry_count: int | None = None,
                 cancel: threading.Event | None = None) -> Iterator[dict]:
    """POST /retry: regenera a última resposta da IA com stepping de temperatura."""
    _adventure_or_404(adventure_id)
    with db.session() as conn:
        actions = db.list_actions(conn, adventure_id)
    if not actions or actions[-1]["type"] != "continue":
        raise GameError.conflict("not_regenerable",
                                 "A última ação não é uma resposta da IA.")
    old = actions[-1]
    if not acquire_generation_lock(adventure_id):
        raise GameError.conflict("generation_in_progress",
                                 "Já há uma geração em andamento nesta aventura.")
    # O finally do gerador não roda se o preparo estourar antes do return.
    try:
        _preempt_automatic_clips(adventure_id, transport)
        cancel_post_turn(adventure_id)

        with appending(adventure_id) as conn:
            _restore_body_from_action(conn, adventure_id, old)
            from app import jobs as image_jobs
            image_jobs.cancel_adventure_jobs(conn, adventure_id, "Cancelada: a resposta foi refeita.")
        key = (adventure_id, int(old["seq"]))
        if retry_count is None:
            _retry_counts[key] = _retry_counts.get(key, 0) + 1
            effective_count = _retry_counts[key]
        else:
            effective_count = retry_count

        return _stream_generation(adventure_id, player_action=None,
                                  retry_of=old, retry_count=effective_count,
                                  transport=transport, cancel=cancel,
                                  generation_id=db.new_id())
    except BaseException:
        release_generation_lock(adventure_id)
        raise


def _discard_pending_canon(adventure_id: str, generation_id: str) -> None:
    """Continue que não chegou a gravar não deixa foto órfã."""
    if not generation_id:
        return
    try:
        with db.session() as conn:
            canon.discard_unanchored(conn, adventure_id, generation_id)
    except Exception:
        log.warning("canon: foto sem action não descartada", exc_info=True)


def _restore_body_from_action(conn, adventure_id: str, action: dict | None) -> int:
    """Restaura corpo/expressão/retrato gravados antes do turno removido."""
    if not action:
        return 0
    rules = db.get_action_rules(conn, action.get("id")) or {}
    from app import body_state, npc_assets, portrait_sync
    restored = 0
    snapshots = rules.get("body_before")
    if isinstance(snapshots, dict):
        for card_id, snap in snapshots.items():
            card = db.get_card(conn, adventure_id, card_id)
            if not card or not isinstance(snap, dict):
                continue
            sheet = npc_assets.parse_sheet(card.get("sheet") or "")
            updated = body_state.restore_sheet(sheet, snap)
            db.update_card(conn, adventure_id, card_id, {
                "sheet": json.dumps(updated, ensure_ascii=False),
            })
            try:
                portrait_sync.sync_card(conn, adventure_id, card_id)
            except Exception:
                log.warning("undo: retrato não ressincronizado", exc_info=True)
            restored += 1
    ui_before = rules.get("ui_before")
    if isinstance(ui_before, dict):
        db.update_adventure_ui_state(conn, adventure_id, ui_before)
        restored += 1
    return restored


# ------------------------------------------------------------------ undo
def handle_undo(adventure_id: str) -> dict:
    """POST /undo: remove o último turno; nunca remove a action `start`."""
    # O pós-turno do turno desfeito não pode gravar consequências, XP e mente
    # depois da restauração (a crônica já se descartava sozinha como velha).
    stop_post_turn(adventure_id)
    with appending(adventure_id) as conn:
        if not db.get_adventure(conn, adventure_id):
            raise GameError.not_found("Aventura não encontrada.")
        actions = db.list_actions(conn, adventure_id)
        if not actions:
            raise GameError.conflict("nothing_to_undo", "A aventura ainda não tem ações.")
        last = actions[-1]
        if last["type"] == "start":
            raise GameError.conflict("nothing_to_undo", "Não dá para desfazer a abertura da aventura.")

        removed: list[dict] = []
        if last["type"] == "continue":
            removed.append(last)
            # Um See pedido no meio do turno grava entre a ação e a resposta;
            # ele não é parte do turno e fica.
            prev = next((a for a in reversed(actions[:-1]) if a["type"] != "see"), None)
            if prev and prev["type"] in db.PLAYER_TYPES:
                removed.append(prev)
        else:
            removed.append(last)
        from app import redo
        redo_stash = redo.before_undo(conn, adventure_id, removed)
        pre_restore = (db.get_adventure(conn, adventure_id) or {}).get("sim_state")
        restored = canon.restore(conn, adventure_id, [action["id"] for action in removed])
        if restored:
            from app.sim import engine as sim_engine
            sim_engine.undo_after_restore(
                conn, adventure_id,
                [action["id"] for action in removed if action["type"] in db.PLAYER_TYPES], pre_restore,
            )
        if not restored:
            if last["type"] == "continue":
                _restore_body_from_action(conn, adventure_id, last)
                prev = next((action for action in removed if action["id"] != last["id"]), None)
                if prev is not None:
                    from app.sim import engine as sim_engine
                    sim_engine.revert(conn, adventure_id, prev["id"])
            elif last["type"] in db.PLAYER_TYPES:
                from app.sim import engine as sim_engine
                sim_engine.revert(conn, adventure_id, last["id"])
                _restore_body_from_action(conn, adventure_id, last)
        for action in removed:
            db.delete_action(conn, action["id"])

        # Work started against the removed canon must never publish into it.
        from app import jobs as image_jobs
        image_jobs.cancel_adventure_jobs(conn, adventure_id, "Cancelada: a ação foi desfeita.")

        removed.sort(key=lambda a: a["seq"])
        db.touch_adventure(conn, adventure_id)
        remaining = db.list_actions(conn, adventure_id)
        choices_service.cancel(adventure_id)
        result = {
            "removed": removed,
            "last_action": remaining[-1] if remaining else None,
            "action_count": len(remaining),
        }
        events_bus.record(
            conn, adventure_id, "undo", {},
            entity_id=str(last["id"]), turn_seq=last["seq"],
        )
        # O turno tirado fica guardado para um refazer, enquanto nada mais mudar.
        redo.after_undo(conn, adventure_id, redo_stash)
        result["redo_available"] = True
    return result


# ------------------------------------------------------------------ edit
def handle_edit(action_id: int, text: str) -> dict:
    """PATCH /api/actions/{id}: atualiza texto e marca edited_at."""
    with db.session() as conn:
        action = db.get_action(conn, action_id)
        if not action:
            raise GameError.not_found("Ação não encontrada.")
        db.update_action_text(conn, action_id, text)
        db.touch_adventure(conn, action["adventure_id"])
        edited = db.get_action(conn, action_id)
        events_bus.record(
            conn, action["adventure_id"], "action_edited", edited,
            entity_id=str(action_id), turn_seq=action["seq"],
        )
    # O cache das choices é preso a (id, seq): texto editado não muda a chave.
    choices_service.forget(action["adventure_id"])
    return edited
