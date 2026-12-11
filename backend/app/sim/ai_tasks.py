"""Instruções do mundo por tarefa da IA (`ai_tasks` do JSON de mundo).

O autor escreve uma orientação para cada trabalho que o modelo faz: narrar,
julgar a ação, decidir o que os NPCs querem, criar um NPC novo, falar como um
NPC, resumir, descrever um local, um encontro, um item, e pintar cada tipo de
imagem. Cada texto entra só no prompt da sua tarefa.

    "ai_tasks": {
      "story": "...", "action_info": "...", "npc_intents": "...", "npc_updates": "...",
      "new_npc": "...", "dialogue": "...", "summary": "...", "location": "...",
      "encounter": "...", "item": "...",
      "image": {"npc": "...", "location": "...", "area": "...", "item": "..."}
    }

Só entra na lista a tarefa que algum prompt usa: um ajuste que não muda nada
não aparece para o autor.
"""

from __future__ import annotations

TASKS = ("story", "action_info", "npc_intents", "npc_updates", "new_npc", "dialogue",
         "summary", "location", "encounter", "item")
IMAGE_TASKS = ("npc", "location", "area", "item")
# Já foi aceito e nenhuma geração usa (não existe ilustração de região nem de mapa).
# Mundo e mod que ainda trazem o texto continuam válidos; ele só não é guardado.
RETIRED_IMAGE_TASKS = ("region",)
MAX_CHARS = 3000
IMAGE_MAX_CHARS = 400
# Para as telas: nome curto e o que a tarefa faz.
HELP = {
    "story": ("Narração", "Como o narrador escreve cada turno."),
    "action_info": ("Julgar a ação", "O que torna uma ação possível, difícil ou arriscada."),
    "npc_intents": ("Intenções dos NPCs", "O que os NPCs querem e fazem por conta própria."),
    "npc_updates": ("Mudanças nos NPCs", "Como relação, humor e lealdade mudam depois de uma cena."),
    "new_npc": ("NPC novo", "Como nasce a ficha de um personagem novo."),
    "dialogue": ("Conversa com NPC", "Como os NPCs falam na conversa direta."),
    "summary": ("Resumo", "O que o resumo da história precisa guardar."),
    "location": ("Local novo", "Como é um lugar criado no mapa."),
    "encounter": ("Encontros", "Como um encontro de viagem aparece na história."),
    "item": ("Itens", "Como itens novos são classificados e descritos."),
    "image.npc": ("Imagem de NPC", "Direção de arte dos retratos."),
    "image.location": ("Imagem de local", "Direção de arte dos locais."),
    "image.area": ("Imagem de área", "Direção de arte da cena em volta do jogador."),
    "image.item": ("Imagem de item", "Direção de arte dos itens."),
}


def all_tasks() -> tuple[str, ...]:
    return TASKS + tuple(f"image.{kind}" for kind in IMAGE_TASKS)


def _text(value, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def clean(value) -> tuple[dict, list[str]]:
    """(ai_tasks limpo, erros). Texto vazio some; chave desconhecida é erro."""
    if not isinstance(value, dict):
        return {}, ["ai_tasks: objeto {tarefa: texto}"]
    out: dict = {}
    errors: list[str] = []
    for key, raw in value.items():
        if key == "image":
            if not isinstance(raw, dict):
                errors.append("ai_tasks.image: objeto {" + ", ".join(IMAGE_TASKS) + "}")
                continue
            images = {}
            for kind, text in raw.items():
                if kind in RETIRED_IMAGE_TASKS:
                    continue
                if kind not in IMAGE_TASKS:
                    errors.append(f"ai_tasks.image.{kind}: use {', '.join(IMAGE_TASKS)}")
                elif not isinstance(text, str):
                    errors.append(f"ai_tasks.image.{kind}: precisa ser texto")
                elif _text(text, IMAGE_MAX_CHARS):
                    images[kind] = _text(text, IMAGE_MAX_CHARS)
            if images:
                out["image"] = images
        elif key not in TASKS:
            errors.append(f"ai_tasks.{key}: use {', '.join(TASKS)} ou image")
        elif not isinstance(raw, str):
            errors.append(f"ai_tasks.{key}: precisa ser texto")
        elif _text(raw, MAX_CHARS):
            out[key] = _text(raw, MAX_CHARS)
    return out, errors


def get(tasks, task: str) -> str:
    """Texto de uma tarefa ('story', 'image.npc') num `ai_tasks` já limpo."""
    if not isinstance(tasks, dict):
        return ""
    if task.startswith("image."):
        images = tasks.get("image")
        text = images.get(task[6:]) if isinstance(images, dict) else None
        return _text(text, IMAGE_MAX_CHARS)
    return _text(tasks.get(task), MAX_CHARS) if task in TASKS else ""


def put(tasks: dict, task: str, text: str) -> None:
    """Grava (ou apaga, com texto vazio) uma tarefa num `ai_tasks`."""
    if task.startswith("image."):
        kind = task[6:]
        # O tipo aposentado ainda se apaga e se devolve: é como um mod antigo sai do mundo.
        if kind not in IMAGE_TASKS + RETIRED_IMAGE_TASKS:
            return
        images = dict(tasks.get("image")) if isinstance(tasks.get("image"), dict) else {}
        if text:
            images[kind] = text[:IMAGE_MAX_CHARS]
        else:
            images.pop(kind, None)
        if images:
            tasks["image"] = images
        else:
            tasks.pop("image", None)
    elif task in TASKS:
        if text:
            tasks[task] = text[:MAX_CHARS]
        else:
            tasks.pop(task, None)


def flat(tasks) -> dict[str, str]:
    """{'story': texto, 'image.npc': texto} só com o que tem texto."""
    return {task: get(tasks, task) for task in all_tasks() if get(tasks, task)}


def instructions(sim: dict | None, task: str, *, block: bool = False) -> str:
    """Instrução do mundo para a tarefa. `block=True` devolve já pronta para
    colar no fim de um prompt (com quebra de linha e título), ou '' sem texto."""
    if isinstance(sim, dict) and "world" not in sim and isinstance(sim.get("sim_state"), dict):
        sim = sim["sim_state"]  # veio a linha da aventura, não o estado carregado
    world = (sim or {}).get("world")
    text = get(world.get("ai_tasks") if isinstance(world, dict) else None, task)
    if not text or not block:
        return text
    return f"\n\n[Instruções deste mundo para esta tarefa] {text}"
