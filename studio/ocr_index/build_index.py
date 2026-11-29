"""Budowa indeksu n-gramowego dla źródła D - OCR (sekcja 8, tabela `ngrams` z sekcji 7).

Dla każdej linii w `lines`: trigramy znakowe ze znormalizowanego tekstu ->
wpisy `(gram, line_id)`. Algorytm trigramów jest w `shared/ocr_match.py`
(współdzielony z dopasowaniem w runtime) - ten moduł tylko zapisuje do bazy.
"""
from __future__ import annotations

from pathlib import Path

from shared.db import connect
from shared.ocr_match import ngrams


def build_index(db_path: Path) -> int:
    """Przebudowuje `ngrams` od zera dla wszystkich linii - tania operacja, bez checkpointów."""
    conn = connect(db_path)
    try:
        conn.execute("DELETE FROM ngrams")
        rows = conn.execute("SELECT id, normalized FROM lines WHERE normalized != ''").fetchall()
        inserted = 0
        for line_id, normalized in rows:
            grams = ngrams(normalized)
            conn.executemany(
                "INSERT INTO ngrams(gram, line_id) VALUES(?,?)",
                [(gram, line_id) for gram in grams],
            )
            inserted += len(grams)
        conn.commit()
        return inserted
    finally:
        conn.close()


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    args = parser.parse_args()
    count = build_index(args.db)
    print(f"Zapisano {count} wpisów n-gramowych.")


if __name__ == "__main__":
    main()
