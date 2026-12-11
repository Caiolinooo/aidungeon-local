"""Vozes do mundo: o elenco de vozes que o autor declara no JSON de mundo.

`voices: [{id, name, voice, speed, tags[]}]`: `voice` é a voz do servidor de
voz (preset como "F1" ou o id de uma voz clonada); `tags` são etiquetas
curtas de gênero, idade e tom, usadas como filtro onde se escolhe a voz.

Fichas do cenário e personagens prontos podem apontar para uma voz do mundo
pelo id (`voice_id`). Quando a aventura nasce, o id vira a voz da ficha
(`story_cards.voice`) e fica guardado em `story_cards.world_voice_id`.

Velocidade (`speed`): o servidor de voz não tem controle de ritmo (o
omnivoice-serve recebe só texto, voz, passos e semente), então ela vale na
hora de tocar. O plano de vozes (`/tts/plan`) manda a velocidade de cada
trecho e o tocador do navegador multiplica pela preferência de quem ouve,
sem mudar o tom. A velocidade vem da voz do mundo ligada à ficha; ficha sem
ligação usa a velocidade da única voz do mundo com aquela voz do servidor.
"""

from __future__ import annotations

import re

from app.sim.state import fold

MAX_VOICES = 60
MAX_TAGS = 8
# Sugestões para a tela; o autor pode escrever qualquer etiqueta curta.
TAG_GROUPS = {
    "genero": ("feminina", "masculina", "neutra"),
    "idade": ("criança", "jovem", "adulta", "idosa"),
    "tom": ("grave", "aguda", "suave", "rouca", "firme", "alegre", "sombria"),
}
_ID_RE = re.compile(r"[^a-z0-9_-]+")


def clean_id(value) -> str:
    return _ID_RE.sub("-", fold(str(value or "")).strip()).strip("-")[:40]


def _tags(raw) -> list[str]:
    tags: list[str] = []
    for tag in raw if isinstance(raw, list) else []:
        text = " ".join(str(tag).split()).lower()[:24] if isinstance(tag, str) else ""
        if text and text not in tags:
            tags.append(text)
    return tags[:MAX_TAGS]


def clean(raw) -> tuple[list[dict], list[str]]:
    """Normaliza `voices` do JSON de mundo. Devolve (lista, erros)."""
    if not isinstance(raw, list):
        return [], ["voices: lista de {id, name, voice, speed, tags}"]
    errors: list[str] = []
    voices: list[dict] = []
    seen: set[str] = set()
    for index, row in enumerate(raw[:MAX_VOICES]):
        if not isinstance(row, dict):
            errors.append(f"voices[{index}]: objeto {{id, name, voice}}")
            continue
        name = " ".join(str(row.get("name") or "").split())[:60]
        voice = str(row.get("voice") or "").strip()[:80]
        voice_id = clean_id(row.get("id") or name)
        if not voice_id or not voice:
            errors.append(f"voices[{index}]: precisa de id (ou name) e voice")
            continue
        if voice_id in seen:
            errors.append(f"voices[{index}]: id repetido ({voice_id})")
            continue
        seen.add(voice_id)
        speed = row.get("speed")
        if isinstance(speed, bool) or not isinstance(speed, (int, float)):
            speed = 1.0
        entry = {
            "id": voice_id, "name": name or voice_id, "voice": voice,
            "speed": round(max(0.5, min(2.0, float(speed))), 2), "tags": _tags(row.get("tags")),
        }
        # Voz vinda de um mundo importado: o id de origem volta na exportação.
        source_id = row.get("voyage_id")
        if isinstance(source_id, str) and source_id.strip():
            entry["voyage_id"] = source_id.strip()[:80]
        voices.append(entry)
    return voices, errors


def of_config(config) -> list[dict]:
    raw = config.get("voices") if isinstance(config, dict) else None
    return clean(raw)[0] if isinstance(raw, list) else []


def find(voices: list[dict], voice_id) -> dict | None:
    wanted = clean_id(voice_id)
    return next((row for row in voices if row["id"] == wanted), None) if wanted else None


def filter_by_tags(voices: list[dict], tags: list[str]) -> list[dict]:
    wanted = [str(tag).lower() for tag in tags if tag]
    return [row for row in voices if all(tag in row["tags"] for tag in wanted)]


def apply_to_adventure(conn, adventure_id: str, source: dict | None) -> int:
    """Resolve `voice_id` das fichas e dos personagens prontos em `card.voice`.

    `source` é o cenário (ou o retrato de uma publicação). Ficha que já tem
    voz escolhida à mão não é trocada. Devolve quantas fichas ganharam voz.
    """
    if not isinstance(source, dict):
        return 0
    config = source.get("world_config") if isinstance(source.get("world_config"), dict) else {}
    voices = of_config(config)
    # título dobrado -> (voz do servidor, id da voz do mundo ou "")
    wanted: dict[str, tuple[str, str]] = {}
    for card in source.get("story_cards") or []:
        if not isinstance(card, dict):
            continue
        entry = find(voices, card.get("voice_id"))
        voice = entry["voice"] if entry else str(card.get("voice") or "").strip()
        if voice and card.get("title"):
            wanted.setdefault(fold(card["title"]), (voice, entry["id"] if entry else ""))
    premades = config.get("premade_characters")
    for row in premades if isinstance(premades, list) else []:
        entry = find(voices, row.get("voice_id")) if isinstance(row, dict) else None
        if entry and row.get("name"):
            wanted.setdefault(fold(str(row["name"])), (entry["voice"], entry["id"]))
    if not wanted:
        return 0
    changed = 0
    rows = conn.execute(
        "SELECT id, title, voice FROM story_cards WHERE adventure_id=?", (adventure_id,)).fetchall()
    for row in rows:
        voice, world_voice_id = wanted.get(fold(row["title"] or ""), ("", ""))
        if voice and not (row["voice"] or ""):
            conn.execute("UPDATE story_cards SET voice=?, world_voice_id=? WHERE id=?",
                         (voice, world_voice_id, row["id"]))
            changed += 1
    return changed


def of_adventure(adventure: dict | None) -> list[dict]:
    """Elenco de vozes do mundo desta aventura (vazio se ela não tem mundo)."""
    from app.sim import state as sim_state
    try:
        return of_config(sim_state.load(adventure).get("world")) if adventure else []
    except Exception:
        return []


def card_speed(voices: list[dict], card: dict | None) -> float:
    """Velocidade da fala desta ficha: a da voz do mundo ligada a ela.

    A ligação só vale enquanto a ficha usa a voz do servidor daquela voz do
    mundo. Sem ligação, vale a velocidade da voz do mundo que usa a mesma voz
    do servidor, se for uma só; com duas ou mais, não dá para saber: 1,0.
    """
    voice = str((card or {}).get("voice") or "").strip()
    if not voice or not voices:
        return 1.0
    entry = find(voices, (card or {}).get("world_voice_id"))
    if entry and entry["voice"] == voice:
        return float(entry["speed"])
    same = [row for row in voices if row["voice"] == voice]
    return float(same[0]["speed"]) if len(same) == 1 else 1.0


def attach_speed(adventure: dict | None, cards: list[dict]) -> list[dict]:
    """Põe `voice_speed` nas fichas com voz (as telas que falam uma linha solta
    com a voz da ficha tocam nessa velocidade)."""
    voiced = [card for card in cards if str(card.get("voice") or "").strip()]
    if voiced:
        cast = of_adventure(adventure)
        for card in voiced:
            card["voice_speed"] = card_speed(cast, card)
    return cards


def link_card(conn, adventure: dict, card_id: str, voice_id) -> dict | None:
    """Liga a ficha a uma voz do mundo (a voz do servidor vem junto) ou, com
    id vazio ou desconhecido, desfaz a ligação. Devolve a voz do mundo ligada."""
    entry = find(of_adventure(adventure), voice_id)
    if entry:
        conn.execute("UPDATE story_cards SET voice=?, world_voice_id=? WHERE id=? AND adventure_id=?",
                     (entry["voice"], entry["id"], card_id, adventure["id"]))
    else:
        conn.execute("UPDATE story_cards SET world_voice_id='' WHERE id=? AND adventure_id=?",
                     (card_id, adventure["id"]))
    return entry
