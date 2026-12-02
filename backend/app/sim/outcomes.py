"""Escala de desfechos: oito faixas, cada uma com instrução própria ao narrador.

As regras (d20/d100) dizem em que faixa o teste caiu; esta escala dá o nome
que o jogador vê e a instrução que o narrador segue. O mundo pode trocar nome
e instrução de cada faixa (`world.success_levels`), não a ordem.
"""

from __future__ import annotations

from app.sim import world
from app.sim.state import fold

TIERS = (
    "impossible",
    "critical_failure",
    "failure",
    "mixed",
    "basic_success",
    "success",
    "great_success",
    "critical_success",
)
FIRST_SUCCESS = "mixed"

DEFAULTS = {
    "impossible": {
        "name": "Impossível",
        "prompt": "A ação não pode acontecer neste mundo agora. Narre a tentativa "
                  "parando no obstáculo concreto, sem efeito algum.",
    },
    "critical_failure": {
        "name": "Falha crítica",
        "prompt": "Falha e a situação piora: algo se quebra, alguém percebe, "
                  "uma porta se fecha. Mostre o novo problema, não só a falha.",
    },
    "failure": {
        "name": "Falha",
        "prompt": "O objetivo não é alcançado. Mostre por quê, de forma concreta, "
                  "e deixe a cena como estava ou um pouco pior.",
    },
    "mixed": {
        "name": "Resultado misto",
        "prompt": "O objetivo é alcançado, mas com um custo: dor, ruído, tempo, "
                  "um recurso gasto ou uma relação abalada. Narre os dois.",
    },
    "basic_success": {
        "name": "Sucesso básico",
        "prompt": "Funciona, sem folga e sem brilho. O objetivo é alcançado e nada mais.",
    },
    "success": {
        "name": "Sucesso",
        "prompt": "Funciona como planejado, com segurança.",
    },
    "great_success": {
        "name": "Grande sucesso",
        "prompt": "Funciona melhor que o esperado: rende uma pequena vantagem "
                  "extra que faça sentido na cena.",
    },
    "critical_success": {
        "name": "Sucesso crítico",
        "prompt": "Resultado excepcional. O objetivo é alcançado com folga e abre "
                  "uma oportunidade clara que o jogador pode usar no próximo turno.",
    },
}


def rank(tier: str) -> int:
    """Posição na escala; -1 para o desconhecido."""
    return TIERS.index(tier) if tier in TIERS else -1


def is_success(tier: str) -> bool:
    return rank(tier) >= rank(FIRST_SUCCESS)


def ladder(sim: dict | None) -> dict[str, dict]:
    """As oito faixas com nome e instrução, padrões sob o que o mundo trocou."""
    custom = world.section(sim, "success_levels")
    custom = custom if isinstance(custom, dict) else {}
    out: dict[str, dict] = {}
    for tier in TIERS:
        row = dict(DEFAULTS[tier])
        override = custom.get(tier)
        if isinstance(override, dict):
            for key in ("name", "prompt"):
                value = override.get(key)
                if isinstance(value, str) and value.strip():
                    row[key] = " ".join(value.split())[:600]
        out[tier] = row
    return out


def resolve_name(sim: dict | None, value: str) -> str:
    """Id ou nome (sem acento/caixa) para o id da faixa; vazio se não bate."""
    if value in TIERS:
        return value
    want = fold(" ".join(str(value or "").split()))
    if not want:
        return ""
    for tier, row in ladder(sim).items():
        if fold(row["name"]) == want or fold(tier.replace("_", " ")) == want:
            return tier
    return ""


def d20_skill(die: int, margin: int) -> str:
    """O 20 e o 1 naturais só levam ao extremo do lado em que o total já caiu."""
    if die == 20 and margin >= 0:
        return "critical_success"
    if margin <= -10:
        return "critical_failure"
    if die == 1 and margin < 0:
        return "critical_failure" if margin < -3 else "failure"
    if margin >= 10:
        return "great_success"
    if margin >= 5:
        return "success"
    if margin >= 0:
        return "basic_success"
    if margin >= -3:
        return "mixed"
    return "failure"


def d100_skill(label: str, rolled: int, alvo: int) -> str:
    if label == "CRÍTICO":
        return "critical_success"
    if label == "EXTREMO":
        return "great_success"
    if label == "DIFÍCIL":
        return "success"
    if label == "SUCESSO":
        return "basic_success"
    if label == "DESASTRE":
        return "critical_failure"
    if rolled <= alvo + 10:
        return "mixed"
    return "failure"


def label(tier: str) -> str:
    """Rótulo do passo de rolagem, o mesmo lado da escala que a faixa."""
    return DEFAULTS[tier]["name"].upper() if tier in DEFAULTS else ""


def d20_attack(die: int, hit: bool, margin: int) -> str:
    if die == 1:
        return "critical_failure"
    if hit and die == 20:
        return "critical_success"
    if not hit:
        return "failure"
    return "success" if margin >= 5 else "basic_success"


def d100_attack(label: str) -> str:
    return {
        "CRÍTICO": "critical_success",
        "EXTREMO": "great_success",
        "DIFÍCIL": "success",
        "SUCESSO": "basic_success",
        "DESASTRE": "critical_failure",
    }.get(label, "failure")


def record(sim: dict, tier: str, kind: str) -> dict:
    """Grava o desfecho do turno em `last_outcome` para gatilhos e perícias."""
    row = ladder(sim)[tier]
    outcome = {
        "tier": tier,
        "name": row["name"],
        "success": is_success(tier),
        "kind": kind,
        "turn": int(sim.get("turn") or 0),
    }
    sim["last_outcome"] = outcome
    return outcome


def narrator_line(sim: dict | None, tier: str) -> str:
    if tier not in TIERS:
        return ""
    row = ladder(sim)[tier]
    return f"Desfecho: {row['name']}. {row['prompt']}"
