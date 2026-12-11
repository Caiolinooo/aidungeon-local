"""Quem ainda usa um arquivo de mídia antes de ele sair do disco.

Faixas (`soundtrack_tracks`), arte de mundo e capas (`media_images`) e imagens
de aventura (`images`) guardam o caminho do arquivo. Um arquivo só é apagado
quando ninguém mais precisa dele:

- outra linha com o mesmo caminho (cópia de cenário ou pacote restaurado que
  reaproveita o arquivo): a linha pedida sai, o arquivo fica;
- um documento que cita o id da linha ou o caminho do arquivo — retrato de
  publicação, capa de publicação, fichas e JSON de mundo de OUTRO cenário,
  revisão de outro cenário, retrato de pacote: a linha é solta do cenário ou
  da campanha (some da biblioteca de quem apagou), mas continua existindo
  com o arquivo, para quem a cita continuar achando.

Linha solta que ninguém mais cita é recolhida, com o arquivo, na próxima vez
que alguém apaga uma mídia (`sweep_detached`).

As revisões do próprio cenário não seguram o arquivo: o autor apagou a arte
dele, e restaurar uma revisão antiga traz a ficha sem ela.

Quem guarda retratos em outra tabela registra a coluna em `DOCUMENTS`.
"""

from __future__ import annotations

import logging
from pathlib import Path

from app import likeness

log = logging.getLogger("aidungeon.media_refs")

# Tabelas com uma linha por arquivo.
FILE_TABLES = ("images", "media_images", "soundtrack_tracks")

# (tabela, coluna de texto, coluna com o id do cenário dono do documento ou None).
# Documento do próprio cenário não conta como "outro uso".
DOCUMENTS: list[tuple[str, str, str | None]] = [
    ("publication_versions", "snapshot", None),
    ("publication_versions", "cover_image", None),
    ("publications", "cover_image", None),
    ("scenarios", "story_cards", "id"),
    ("scenarios", "world_config", "id"),
    ("scenario_revisions", "snapshot", "scenario_id"),
]


def register_document(table: str, column: str, scenario_column: str | None = None) -> None:
    """Outra tabela que guarda retratos com ids de mídia (pacotes, por exemplo)."""
    entry = (table, column, scenario_column)
    if entry not in DOCUMENTS:
        DOCUMENTS.append(entry)


def _columns(conn, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


def other_rows_using(conn, file_path: str, *, table: str, row_id: str) -> list[tuple[str, str]]:
    """Outras linhas (tabela, id) que guardam o mesmo arquivo."""
    path = str(file_path or "")
    if not path:
        return []
    found: list[tuple[str, str]] = []
    for name in FILE_TABLES:
        if "file_path" not in _columns(conn, name):
            continue
        for row in conn.execute(f"SELECT id FROM {name} WHERE file_path=?", (path,)):
            if (name, row["id"]) != (table, row_id):
                found.append((name, row["id"]))
    return found


def documents_using(conn, needles: list[str], *, scenario_id: str | None = None) -> list[str]:
    """Onde um destes textos (id da linha, caminho do arquivo) ainda é citado.

    Devolve rótulos "tabela.coluna". `scenario_id` é o cenário dono da mídia:
    os documentos dele não contam.
    """
    wanted = [str(needle) for needle in needles if needle and len(str(needle)) >= 8]
    if not wanted:
        return []
    found: list[str] = []
    for table, column, scenario_column in DOCUMENTS:
        columns = _columns(conn, table)
        if column not in columns:
            continue  # tabela ou coluna que este banco não tem
        clause = " OR ".join(f"instr({column}, ?) > 0" for _ in wanted)
        params: list = list(wanted)
        sql = f"SELECT 1 FROM {table} WHERE ({clause})"
        if scenario_column and scenario_column in columns and scenario_id:
            sql += f" AND {scenario_column} != ?"
            params.append(scenario_id)
        if conn.execute(sql + " LIMIT 1", params).fetchone():
            found.append(f"{table}.{column}")
    return found


def unlink_if_unused(conn, file_path: str, *, table: str, row_id: str) -> bool:
    """Apaga o arquivo se nenhuma outra linha o guarda. Chame depois de tirar a linha."""
    if other_rows_using(conn, file_path, table=table, row_id=row_id):
        return False
    try:
        path: Path = likeness.stored_image_path(file_path)
    except (OSError, FileNotFoundError):
        return False
    try:
        path.unlink(missing_ok=True)
    except OSError:
        log.warning("mídia: não apaguei %s", path, exc_info=True)
        return False
    return True


# ------------------------------------------------------------------ apagar
def _clear_card_image(conn, scenario_id: str, image_id: str) -> None:
    """A ficha do cenário dono para de apontar para a arte apagada."""
    import json
    row = conn.execute("SELECT story_cards FROM scenarios WHERE id=?", (scenario_id,)).fetchone()
    if not row or image_id not in (row["story_cards"] or ""):
        return
    try:
        cards = json.loads(row["story_cards"])
    except ValueError:
        return
    changed = False
    for card in cards if isinstance(cards, list) else []:
        if isinstance(card, dict) and card.get("image_id") == image_id:
            card.pop("image_id")
            changed = True
    if changed:
        conn.execute("UPDATE scenarios SET story_cards=? WHERE id=?",
                     (json.dumps(cards, ensure_ascii=False), scenario_id))


def _detached_where(table: str) -> str:
    if table == "soundtrack_tracks":
        return "scenario_id IS NULL AND adventure_id IS NULL"
    return "scope='scenario' AND scenario_id IS NULL"


def remove(conn, table: str, row_id: str) -> str:
    """Tira uma faixa ou uma arte de mundo da biblioteca de quem a tem.

    Devolve o que aconteceu:
    - "deleted": linha e arquivo apagados;
    - "row": linha apagada, arquivo mantido (outra linha usa o mesmo arquivo);
    - "detached": linha e arquivo mantidos, soltos do cenário ou da campanha
      (uma publicação, um pacote ou outro cenário ainda os cita);
    - "missing": a linha não existe.
    """
    if table not in ("soundtrack_tracks", "media_images"):
        raise ValueError(f"tabela sem remoção guardada: {table}")
    row = conn.execute(f"SELECT * FROM {table} WHERE id=?", (row_id,)).fetchone()
    if not row:
        return "missing"
    file_path = row["file_path"] or ""
    if table == "media_images" and row["scenario_id"]:
        _clear_card_image(conn, row["scenario_id"], row_id)
    cited = documents_using(conn, [row_id, file_path], scenario_id=row["scenario_id"])
    if cited:
        if table == "soundtrack_tracks":
            conn.execute("UPDATE soundtrack_tracks SET scenario_id=NULL, adventure_id=NULL, use=''"
                         " WHERE id=?", (row_id,))
        else:
            # Capa (scope 'cover') não pertence a cenário: fica como está.
            conn.execute("UPDATE media_images SET scenario_id=NULL WHERE id=?", (row_id,))
        log.info("mídia: %s %s mantida, ainda citada em %s", table, row_id, ", ".join(cited))
        return "detached"
    conn.execute(f"DELETE FROM {table} WHERE id=?", (row_id,))
    return "deleted" if unlink_if_unused(conn, file_path, table=table, row_id=row_id) else "row"


def sweep_detached(conn) -> int:
    """Recolhe linhas soltas que ninguém mais cita. Devolve quantas saíram."""
    gone = 0
    for table in ("soundtrack_tracks", "media_images"):
        rows = conn.execute(
            f"SELECT id, file_path FROM {table} WHERE {_detached_where(table)}").fetchall()
        for row in rows:
            if documents_using(conn, [row["id"], row["file_path"] or ""]):
                continue
            conn.execute(f"DELETE FROM {table} WHERE id=?", (row["id"],))
            unlink_if_unused(conn, row["file_path"] or "", table=table, row_id=row["id"])
            gone += 1
    return gone


def release_scenario(conn, scenario_id: str) -> None:
    """Antes de apagar um cenário de vez: as faixas e a arte dele saem do disco,
    menos o que uma publicação, um pacote ou outro cenário ainda usa (o
    ON DELETE CASCADE tiraria só as linhas e largaria os arquivos)."""
    for table in ("soundtrack_tracks", "media_images"):
        for row in conn.execute(f"SELECT id FROM {table} WHERE scenario_id=?", (scenario_id,)).fetchall():
            remove(conn, table, row["id"])


def release_adventure(conn, adventure_id: str) -> None:
    """Antes de apagar uma campanha de vez: as faixas dela saem do disco."""
    for row in conn.execute(
            "SELECT id FROM soundtrack_tracks WHERE adventure_id=?", (adventure_id,)).fetchall():
        remove(conn, "soundtrack_tracks", row["id"])


def image_held(conn, image: dict) -> list[str]:
    """Documentos que ainda citam uma imagem de aventura (id ou arquivo)."""
    return documents_using(conn, [image.get("id") or "", image.get("file_path") or ""])


__all__ = [
    "DOCUMENTS", "FILE_TABLES", "documents_using", "image_held", "other_rows_using",
    "register_document", "release_adventure", "release_scenario", "remove", "sweep_detached",
    "unlink_if_unused",
]
