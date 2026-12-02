"""Morte do personagem e fim da aventura (vitória, derrota ou final neutro).

`death` no mundo: `permadeath` (cair a 0 PV encerra como derrota) e
`instructions` (como narrar a volta quando não é permanente). `end_game`:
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


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def death_rules(sim: dict | None) -> dict:
    raw = world.section(sim, "death")
    raw = raw if isinstance(raw, dict) else {}
    # O modo de jogo pode endurecer: "permadeath" no modo vale mesmo com o mundo em false.
    return {
        "permadeath": raw.get("permadeath") is True or world.mode(sim).get("permadeath") is True,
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


def on_down(sim: dict, actor: dict, was_down: bool) -> list[str]:
    """Chamado depois de resolver: o actor acabou de cair a 0 PV?"""
    if was_down or not actor.get("down"):
        return []
    from app.sim import story
    rules = death_rules(sim)
    if rules["permadeath"]:
        actor["dead"] = True
        story.queue(sim, PERMADEATH_LINE)
        note = finish(sim, "lose", "O personagem morreu.")
        return [note] if note else []
    story.queue(sim, f"[Queda] {rules['instructions']}")
    return []


def refusal(sim: dict | None) -> str:
    """Recusa só depois do turno que narrou o fim (`narrated`)."""
    row = ended(sim)
    if not row or not row.get("narrated"):
        return ""
    return (f"A aventura terminou ({row.get('name') or NAMES.get(row['result'], 'Fim')}). "
            "O dono pode reabri-la na aba Regras.")
