"""Conferência do cenário por etapa: rascunho avisa, publicação barra.

No rascunho só o que impede o mundo de funcionar é erro; o resto vira aviso
para o autor seguir escrevendo. Ao publicar, o que quebraria a partida de quem
joga (mundo inválido, gatilho apontando para o que não existe) passa a bloquear.
"""

from __future__ import annotations

from app.errors import GameError

STAGES = ("draft", "publish")
# Trecho dos avisos de `sim.world._check_references` (id citado que o mundo não define).
_BROKEN_REFERENCE = " e não definid"


def _blockers(scenario: dict) -> list[str]:
    """O que só bloqueia na hora de publicar."""
    out = []
    if not str(scenario.get("title") or "").strip():
        out.append("O cenário está sem título.")
    return out


def _has_opening(scenario: dict) -> bool:
    starts = [row for row in scenario.get("story_starts") or []
              if isinstance(row, dict) and str(row.get("text") or "").strip()]
    return bool(str(scenario.get("opening_text") or "").strip() or starts)


def check_scenario(scenario: dict, stage: str = "draft") -> dict:
    """{"ok", "stage", "errors", "warnings"}: `errors` são os que bloqueiam nesta etapa."""
    from app.sim import world
    if stage not in STAGES:
        raise GameError.bad_request("invalid_stage", "stage precisa ser draft ou publish")
    config = scenario.get("world_config")
    _clean, errors, world_warnings = world.validate(config if isinstance(config, dict) else {})
    errors = [f"Mundo: {text}" for text in errors]
    warnings: list[str] = []
    late = _blockers(scenario)
    for text in world_warnings:
        if _BROKEN_REFERENCE in text:
            late.append(f"Mundo: {text}")
        else:
            warnings.append(f"Mundo: {text}")
    if stage == "publish":
        errors += late
    else:
        warnings = [f"Antes de publicar: {text}" for text in late] + warnings
    # Cenário sem abertura ainda se joga (o narrador começa do zero), então só avisa.
    if not _has_opening(scenario):
        warnings.append("Sem texto de abertura: a história começa em branco.")
    if not str(scenario.get("description") or "").strip():
        warnings.append("Sem descrição: o catálogo mostra o cenário sem resumo.")
    return {"ok": not errors, "stage": stage, "errors": errors, "warnings": warnings}


def require_publishable(scenario: dict) -> None:
    """Publicar com erro que bloqueia é recusado, com a lista do que falta."""
    result = check_scenario(scenario, "publish")
    if not result["ok"]:
        raise GameError(422, "not_publishable", "Não dá para publicar ainda: " + " ".join(
            f"({i}) {text}" for i, text in enumerate(result["errors"][:8], 1)))
