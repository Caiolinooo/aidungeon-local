#!/usr/bin/env python3
"""Grava os documentos V38 que este jogo exporta, para conferir no validador oficial.

    python tools/export_v38_samples.py <pasta de saída>

Sem servidor, sem banco e sem rede: lê os mundos iniciais do repositório e o
exemplo dos testes, exporta e grava um arquivo por documento, na forma
`{"world": {"title", "description", "tags", "initialGameState"}}`:

    w<N>-ext.json    mundo inicial N (ordem alfabética do arquivo), com o bloco de extensão
    w<N>-puro.json   o mesmo mundo, só com a parte V38
    amostra.json     o exemplo no formato real (tests/voyage_samples.rich_world)
    resumo.json      o que o conferidor local (app.voyage_schema.check) diz de cada arquivo

O conferidor local só sabe o que o validador já declarou (voyage_schema.py):
zero erros aqui não garante zero erros lá. Este script não chama o validador.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
for folder in (REPO_ROOT / "backend", REPO_ROOT / "tests"):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from app import starter_worlds, voyage_export, voyage_schema  # noqa: E402


def documents() -> list[tuple[str, str, dict]]:
    """[(nome do arquivo, título, documento)] na ordem em que são gravados."""
    from voyage_samples import rich_world
    out = []
    for index, entry in enumerate(starter_worlds.load_all()):
        scenario = dict(entry["scenario"], world_config=entry["world"])
        for suffix, extension in (("ext", True), ("puro", False)):
            document, _report = voyage_export.to_v38(scenario, None, extension=extension)
            out.append((f"w{index}-{suffix}.json", scenario["title"], document))
    out.append(("amostra.json", "exemplo dos testes (formato real)", rich_world()))
    return out


NO_MUSIC = "gameplay-music.empty-catalog"


def write(folder: Path) -> dict:
    """Grava os arquivos em `folder` e devolve o resumo ({arquivo: {title, errors, warnings…}})."""
    folder.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name, title, document in documents():
        (folder / name).write_text(json.dumps(document, ensure_ascii=False, indent=1), encoding="utf-8")
        issues = voyage_schema.check_document(document)
        row = voyage_schema.summary(issues)
        # Sem faixa hospedada, o catálogo de música sai vazio: o validador recusa, e não há como evitar aqui.
        row["no_music"] = any(issue["code"] == NO_MUSIC for issue in issues)
        row["errors"] -= row["no_music"]
        summary[name] = {"title": title, **row, "issues": [issue for issue in issues if issue["level"] != "info"]}
    (folder / "resumo.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.strip().split("\n\n")[1].strip(), file=sys.stderr)
        return 2
    summary = write(Path(argv[1]))
    for name, row in summary.items():
        print(f"{name:14} erros {row['errors']:3}  avisos {row['warnings']:3}  "
              f"campos desconhecidos {row['unknown_fields']:3}  não confirmados {row['unconfirmed']:3}  "
              f"{'sem música  ' if row['no_music'] else ''}{row['title']}")
    return 1 if any(row["errors"] or row["unknown_fields"] for row in summary.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
