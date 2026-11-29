"""Import gotowego tłumaczenia (np. fanowskiego) do lines.db zamiast puszczania
modelu - przydatne do testowania samego lektora/runtime (M2/M3) bez czekania
na tłumaczenie maszynowe (sekcja 6.3 traktuje tłumaczenie i syntezę jako
osobne kroki - to narzędzie tylko wypełnia `translation`, resztę pipeline'u
zostawia bez zmian).

Wejście: JSON - lista obiektów, każdy z polem id linii i polem tekstu
(nazwy pól konfigurowalne, --id-field/--text-field - np. dla
work/bielik_eval/pl_reference_pairs.json to `line_id`/`pl_reference`).
Domyślnie NIE nadpisuje już istniejących tłumaczeń.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3

from shared.db import connect
from studio.translate.glossary import Glossary
from studio.translate.memory import remember
from studio.translate.qa import check_line


def import_translations(
    conn: sqlite3.Connection,
    entries: list[dict],
    *,
    id_field: str,
    text_field: str,
    overwrite: bool,
    glossary: Glossary | None = None,
) -> tuple[int, int, int]:
    """Zwraca (zaimportowano, brak_takiej_linii, juz_przetlumaczone_pominiete)."""
    glossary = glossary or Glossary({})
    imported = skipped_missing = skipped_existing = 0
    for entry in entries:
        line_id = entry[id_field]
        text = entry.get(text_field)
        if not text or not text.strip():
            continue
        row = conn.execute(
            "SELECT source_text, normalized, translation, original_ms FROM lines WHERE id=?", (line_id,)
        ).fetchone()
        if row is None:
            skipped_missing += 1
            continue
        source_text, normalized, existing, original_ms = row
        if existing is not None and not overwrite:
            skipped_existing += 1
            continue
        flags = check_line(source_text, text, original_ms=original_ms, glossary=glossary)
        conn.execute(
            "UPDATE lines SET translation=?, qa_flags=?, reviewed=0, translation_alt=NULL WHERE id=?",
            (text, json.dumps(flags) if flags else None, line_id),
        )
        remember(conn, normalized, text)
        imported += 1
    conn.commit()
    return imported, skipped_missing, skipped_existing


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("reference", type=Path, help="JSON: lista obiektów z polami id/tekst")
    parser.add_argument("--id-field", default="line_id")
    parser.add_argument("--text-field", default="translation")
    parser.add_argument("--overwrite", action="store_true", help="Nadpisz istniejące tłumaczenia")
    parser.add_argument("--glossary", type=Path, default=Path("glossary.json"))
    args = parser.parse_args()

    entries = json.loads(args.reference.read_text(encoding="utf-8"))
    conn = connect(args.db)
    glossary = Glossary.load(args.glossary)
    imported, skipped_missing, skipped_existing = import_translations(
        conn, entries, id_field=args.id_field, text_field=args.text_field,
        overwrite=args.overwrite, glossary=glossary,
    )
    print(f"Zaimportowano: {imported}, brak takiej linii w bazie: {skipped_missing}, "
         f"już przetłumaczone (pominięte, użyj --overwrite): {skipped_existing}")
    conn.close()


if __name__ == "__main__":
    main()
