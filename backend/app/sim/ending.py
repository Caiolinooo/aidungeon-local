"""Morte do personagem e fim da aventura (vitória, derrota ou final neutro).

`death` no mundo: `permadeath` (morrer encerra como derrota; vale sempre, a não
ser que o mundo diga `false`) e `instructions` (como narrar a volta quando não é
permanente). Numa mesa com mais de um lugar (`sim["seats"]`, gravado por
`coop.sync_seats`), a morte permanente tira só aquele personagem; a aventura
acaba quando todos os lugares estão mortos. Antes do mundo, a natureza do personagem decide (`nature.resolve_death`):
imortal sobrevive, quem tem volta (pena de fênix) volta. `end_game`:
instrução ao narrador para cada final. O efeito de gatilho `end_game`
encerra; aventura encerrada recusa ações até o dono reabrir.
"""

from __future__ import annotations

from app.sim import world

RESULTS = ("win", "lose", "end")
NAMES = {"win": "Vitória", "lose": "Derrota", "end": "Fim"}
DEFAULT_END = {
    "win": "A aventura chega a um final vitorioso. Narre o desfecho e as consequências "
           "da vitória com peso, fechando os fios abertos que importam.",
    "lose": "A aventura termina em derrota. Narre o fim com dignidade e consequência, "
            "sem reverter o que aconteceu.",
    "end": "A aventura chega ao fim. Narre um encerramento que feche a história.",
}
DEFAULT_DEATH = (
    "O personagem caiu, mas não morre: narre um nocaute. Ele desperta mais tarde, "
    "ferido e com um custo real (algo perdido, alguém capturado, tempo gasto)."
)
PERMADEATH_LINE = "O personagem do jogador morreu. Narre a morte sem reverter."
TABLE_DEATH_LINE = ("[Morte na mesa] {name} morreu de vez. Narre a morte sem reverter. "
                    "A aventura continua para os outros personagens.")
TABLE_WIPE_TEXT = "Todos os personagens morreram."


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def death_rules(sim: dict | None) -> dict:
    raw = world.section(sim, "death")
    raw = raw if isinstance(raw, dict) else {}
    # Morte é permanente, salvo o mundo dizer false. O modo de jogo pode endurecer.
    return {
        "permadeath": raw.get("permadeath") is not False or world.mode(sim).get("permadeath") is True,
        "instructions": _text(raw.get("instructions"), 600) or DEFAULT_DEATH,
    }


def end_instructions(sim: dict | None, result: str) -> str:
    raw = world.section(sim, "end_game")
    row = raw.get(result) if isinstance(raw, dict) else None
    text = _text(row.get("instructions") if isinstance(row, dict) else row, 800)
    return text or DEFAULT_END.get(result, DEFAULT_END["end"])


def ended(sim: dict | None) -> dict | None:
    row = (sim or {}).get("ended")
    return row if isinstance(row, dict) and row.get("result") in RESULTS else None


def finish(sim: dict, result: str, text: str = "") -> str:
    """Encerra a aventura. Devolve a nota ao jogador; vazio se já estava encerrada."""
    if result not in RESULTS:
        from app.sim.quests import QuestError
        raise QuestError("invalid_end", f"final desconhecido: {result}")
    if ended(sim):
        return ""
    sim["ended"] = {"result": result, "name": NAMES[result], "turn": int(sim.get("turn") or 0),
                    "text": _text(text, 300), "narrated": False}
    from app.sim import story
    story.queue(sim, f"[Fim de jogo: {NAMES[result]}] {end_instructions(sim, result)}"
                + (f" {sim['ended']['text']}" if sim["ended"]["text"] else ""))
    return f"Fim de jogo: {NAMES[result]}."


def reopen(sim: dict) -> str:
    if not ended(sim):
        return ""
    sim.pop("ended", None)
    return "Aventura reaberta."


def on_down(sim: dict, actor: dict, was_down: bool, *, nature: dict | None = None,
            verdicts: list | None = None, cause: str = "") -> list[str]:
    """Chamado depois de resolver: o actor acabou de cair a 0 PV?

    `cause`: o golpe que derrubou ("queda: fogo Dragão"); a fraqueza da natureza casa com ele.
    """
    if was_down or not actor.get("down"):
        return []
    verdict = resolve_player_death(sim, actor, nature, cause or "queda")
    if verdicts is not None:
        verdicts.append(verdict)
    return verdict["notes"]


_DEPRIVED = ("sede", "fome")


def _same(a, b) -> bool:
    from app.sim.state import fold
    return fold(" ".join(str(a or "").split())) == fold(" ".join(str(b or "").split()))


def consume(rows, used: str):
    """Tira uma unidade do item `used` de uma lista de inventário. Devolve a lista nova ou None."""
    if not isinstance(rows, list) or not used:
        return None
    for index, row in enumerate(rows):
        name = row.get("name") if isinstance(row, dict) else row
        if not isinstance(name, str) or not _same(name, used):
            continue
        out = list(rows)
        qty = int(row.get("qty") or 1) if isinstance(row, dict) else 1
        if qty > 1:
            out[index] = {**row, "qty": qty - 1}
        else:
            del out[index]
        return out
    return None


def _stand(actor: dict, cause: str, revived: bool) -> None:
    """De pé de novo: 1 PV se tem PV, sem queda nem morte; a privação da causa recomeça."""
    if "hp" in actor:
        actor["hp"] = max(1, int(actor.get("hp") or 0)) if not revived else 1
    actor.pop("dead", None)
    actor.pop("death", None)
    actor["down"] = False
    if revived:
        _refill(actor)
    elif cause in _DEPRIVED and isinstance(actor.get("deprivation"), dict):
        actor["deprivation"][cause] = 0


def _refill(actor: dict) -> None:
    """Sede e fome a 50 e privação zerada: quem volta não morre de novo no turno seguinte."""
    needs = actor.get("needs") if isinstance(actor.get("needs"), dict) else None
    if needs is not None:
        for need in _DEPRIVED:
            needs[need] = max(int(needs.get(need) or 0), 50)
    if isinstance(actor.get("deprivation"), dict):
        actor["deprivation"] = {key: 0 for key in actor["deprivation"]}


def living_seats(sim: dict, actor: dict) -> list[str]:
    """Chaves dos OUTROS lugares da mesa que ainda têm personagem vivo.

    `sim["seats"]` lista os lugares (um por jogador com personagem). Lugar sem
    actor no motor ainda não agiu e conta como vivo. Sem a lista (jogo solo), [].
    """
    seats = sim.get("seats") if isinstance(sim.get("seats"), list) else []
    actors = sim.get("actors") if isinstance(sim.get("actors"), dict) else {}
    own = next((key for key, row in actors.items() if row is actor), None)
    if own is None or own not in seats:
        return []
    return [key for key in seats if key != own
            and not (isinstance(actors.get(key), dict) and actors[key].get("dead"))]


def resolve_player_death(sim: dict, actor: dict, nat: dict | None, cause: str) -> dict:
    """Queda a 0 PV, privação letal ou morte narrada do jogador. A natureza decide antes do mundo.

    Devolve o veredito de `nature.resolve_death` com `cause`, `notes` (para o jogador),
    `permadeath` e `consumed` (o item gasto saiu do inventário do actor).
    """
    from app.sim import nature as nature_mod
    from app.sim import story
    verdict = {**nature_mod.resolve_death(nat or {}, cause), "cause": cause, "notes": [],
               "permadeath": False, "consumed": False}
    result = verdict["result"]
    label = str((nat or {}).get("label") or "")
    if label and _same(label, verdict["reason"]):
        verdict["reason"] = label  # "ficha: vampiro" vira "Vampiro"
    if result == "survives":
        story.queue(sim, f"[Morte evitada] O personagem do jogador não pode morrer: {verdict['reason']}. "
                         "Narre como ele resiste ao que o mataria.")
        _stand(actor, cause, revived=False)
    elif result == "revives":
        rows = consume(actor.get("inventory"), verdict["used"])
        if rows is not None:
            actor["inventory"] = rows
            verdict["consumed"] = True
        story.queue(sim, f"[Volta à vida] O personagem do jogador morreu e voltou à vida: {verdict['used']}. "
                         "Narre a morte e a volta, com 1 de vida.")
        _stand(actor, cause, revived=True)
    else:
        rules = death_rules(sim)
        if rules["permadeath"]:
            actor["dead"] = True
            actor["death"] = {"cause": cause, "turn": int(sim.get("turn") or 0)}
            verdict["permadeath"] = True
            name = str(actor.get("name") or "").strip() or "O personagem"
            if living_seats(sim, actor):
                # Mesa compartilhada: só este personagem sai; os outros seguem jogando.
                verdict["table_continues"] = True
                story.queue(sim, TABLE_DEATH_LINE.format(name=name))
                verdict["notes"].append(f"{name} morreu. A mesa continua com os outros personagens.")
            else:
                wiped = isinstance(sim.get("seats"), list) and len(sim["seats"]) > 1
                story.queue(sim, PERMADEATH_LINE)
                note = finish(sim, "lose", TABLE_WIPE_TEXT if wiped else "O personagem morreu.")
                if note:
                    verdict["notes"].append(note)
        else:
            story.queue(sim, f"[Queda] {rules['instructions']}")
            if cause in _DEPRIVED:
                _refill(actor)
    return verdict


def refusal(sim: dict | None) -> str:
    """Recusa só depois do turno que narrou o fim (`narrated`)."""
    row = ended(sim)
    if not row or not row.get("narrated"):
        return ""
    return (f"A aventura terminou ({row.get('name') or NAMES.get(row['result'], 'Fim')}). "
            "O dono pode reabri-la no Diário.")
