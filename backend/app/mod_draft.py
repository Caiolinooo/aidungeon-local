"""Transforma a descrição de um mod num pacote no formato nativo.

Sai um mod original equivalente: instruções permanentes ao narrador, regras
narrativas (condição observável e o que o narrador faz quando ela ocorre) e,
se a descrição pedir, trocas de nomes e frases batidas.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app import assistant, mods
from app.errors import GameError


class Rule(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    when: str = Field(min_length=5, max_length=400)
    source: Literal["story", "action"] = "story"
    instruction: str = Field(min_length=5, max_length=600)
    recurring: bool = True


class Draft(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    instructions: str = Field(default="", max_length=4000)
    rules: list[Rule] = Field(default_factory=list, max_length=24)
    replacements: dict[str, list[str]] = Field(default_factory=dict)


PROMPT = """Você cria um mod original para um RPG narrativo a partir da descrição de um mod.
Responda em JSON com:
- "instructions": instruções permanentes ao narrador que o mod pede (texto; pode ser vazio).
- "rules": lista de objetos {"when", "source", "instruction", "recurring"}.
  "when" é uma condição observável na história, em uma frase.
  "source" é "action" quando depende do que o jogador faz ou diz e "story" quando
  depende do que acontece na cena.
  "instruction" diz ao narrador o que fazer quando a condição ocorre.
  "recurring" é true quando a regra vale toda vez e false quando vale uma vez só.
- "replacements": objeto {termo: [alternativas]} só quando a descrição fala em trocar
  nomes ou frases batidas; lista vazia apaga o termo. Mantenha os termos como estão.
Siga o que a descrição pede e não invente sistemas que ela não cita. Uma regra por
comportamento descrito, no máximo 20. Escreva instruções e regras em português."""


def package_from(draft: Draft) -> dict:
    package: dict = {"append": {"ai_instructions": draft.instructions}}
    package["triggers"] = [{
        "id": f"r{index}",
        "when": [{"fact": "semantic", "source": rule.source, "query": rule.when}],
        "apply": [{"type": "story", "text": rule.instruction}],
        "recurring": rule.recurring,
    } for index, rule in enumerate(draft.rules, 1)]
    package["replacements"] = {
        term: options[:mods._MAX_OPTIONS] for term, options in list(draft.replacements.items())[:120]
        if term.strip() and len(term) <= 80
    }
    return package


def generate(cfg, title: str, description: str, transport) -> dict:
    """Pacote de mod validado. 502 quando a IA devolve algo que não serve."""
    raw = assistant._chat_object(cfg, PROMPT, f"{title}\n\n{description}", max_tokens=3000,
                                 temperature=0.4, transport=transport)
    try:
        draft = Draft.model_validate(raw or {})
        return mods.normalize_package(package_from(draft))
    except (ValidationError, ValueError) as exc:
        raise GameError(502, "invalid_mod_draft",
                        "A IA devolveu um mod incompleto. Tente novamente.") from exc
