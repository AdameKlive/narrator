"""Most między `studio/extract` (`result.json`) i resztą pipeline'u, które
czyta/pisze `lines.db` (fingerprint, ocr_index, translate, synthesize) -
sekcja 7 briefu (schemat), sekcja 6.1 (ekstrakcja).

`extract_audio`/`extract_text`/`link()` z M4 zwracają obiekty w pamięci
(albo `result.json`), ale nic wcześniej nie wstawiało tego do bazy - ta
luka blokowała zbudowanie indeksu odcisku/n-gramów z prawdziwej
ekstrakcji, nie tylko z ręcznej próbki testowej z M1.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from shared.db import connect
from studio.extract.__main__ import ExtractionResult


def import_result(result_path: Path, db_path: Path) -> dict[str, int]:
    """Wstawia/aktualizuje linie z `result.json` do `lines.db`.

    Linie z dopasowanym audio kluczują po `voice_ref` (plik jest unikalny).
    Linie BEZ audio (gry bez dubbingu - --text-only, albo klipy się nie
    dopasowały) nie mają takiego klucza, więc kluczują po `source_ref` -
    stabilnym identyfikatorze lokalizacyjnym z samej gry (RawLine.source_ref).
    Bez tego drugiego przypadku `result.lines` bez pary audio były po cichu
    gubione - realny błąd znaleziony 2026-09-09 na grze bez VO (0/1355
    zaimportowanych mimo poprawnej ekstrakcji).

    Gotowe tłumaczenie z gry (RawLine.translation, np. spolszczenie BL2) trafia tylko
    do pustego pola - istniejącego tłumaczenia (LLM/ręcznego) nie nadpisuje."""
    result = ExtractionResult.model_validate_json(result_path.read_text(encoding="utf-8"))
    conn = connect(db_path)
    counts = {"inserted": 0, "updated": 0, "unmatched": 0, "text_only": 0}
    try:
        linked_keys = {(line.text, line.context_id, line.source_ref) for line, _ in result.links}
        for line, clip in result.links:
            voice_ref = str(clip.path.resolve())
            row = conn.execute("SELECT id FROM lines WHERE voice_ref=?", (voice_ref,)).fetchone()
            if row is None and line.source_ref:
                # Real bug 2026-10-19 (Hellraiser): pierwsza ekstrakcja tylko tekstu,
                # druga z audio - bez tego linia dostawała DRUGI wiersz zamiast
                # nagrania do istniejącego (z tłumaczeniem).
                row = conn.execute("SELECT id FROM lines WHERE source_ref=? AND context_id IS ?",
                                   (line.source_ref, line.context_id)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO lines(source_text, normalized, speaker, context_id, kind, "
                    "voice_ref, original_ms, source_ref, translation) VALUES(?,?,?,?,?,?,?,?,?)",
                    (line.text, line.text, line.speaker, line.context_id,
                     line.kind.value if line.kind else None, voice_ref, clip.duration_ms, line.source_ref,
                     line.translation),
                )
                counts["inserted"] += 1
            else:
                conn.execute(
                    "UPDATE lines SET source_text=?, normalized=?, speaker=?, context_id=?, "
                    "kind=?, original_ms=?, voice_ref=?, source_ref=COALESCE(?, source_ref), "
                    "translation=COALESCE(translation, ?) WHERE id=?",
                    (line.text, line.text, line.speaker, line.context_id,
                     line.kind.value if line.kind else None, clip.duration_ms, voice_ref,
                     line.source_ref, line.translation, row[0]),
                )
                counts["updated"] += 1
        for clip in result.unmatched_clips:
            # Audio bez potwierdzonego tekstu - nadal warto zaindeksować pod odcisk
            # (źródło A dopasowuje po dźwięku, tekst jest potrzebny dopiero do tłumaczenia).
            voice_ref = str(clip.path.resolve())
            row = conn.execute("SELECT id FROM lines WHERE voice_ref=?", (voice_ref,)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO lines(source_text, normalized, voice_ref, original_ms) "
                    "VALUES('','',?,?)",
                    (voice_ref, clip.duration_ms),
                )
                counts["unmatched"] += 1
        for line in result.lines:
            key = (line.text, line.context_id, line.source_ref)
            if key in linked_keys:
                continue  # już zapisana wyżej razem z audio
            if line.source_ref:
                row = conn.execute(
                    "SELECT id FROM lines WHERE source_ref=? AND context_id IS ?",
                    (line.source_ref, line.context_id)).fetchone()
            else:
                # Brak source_ref (np. GenericExtractor) - najlepsze dostępne
                # dopasowanie, może się zdublować przy identycznym tekście dwa razy.
                row = conn.execute(
                    "SELECT id FROM lines WHERE source_ref IS NULL AND voice_ref IS NULL "
                    "AND context_id IS ? AND source_text=?",
                    (line.context_id, line.text)).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO lines(source_text, normalized, speaker, context_id, kind, source_ref, "
                    "translation) VALUES(?,?,?,?,?,?,?)",
                    (line.text, line.text, line.speaker, line.context_id,
                     line.kind.value if line.kind else None, line.source_ref, line.translation),
                )
                counts["text_only"] += 1
            else:
                conn.execute(
                    "UPDATE lines SET source_text=?, normalized=?, speaker=?, kind=?, "
                    "translation=COALESCE(translation, ?) WHERE id=?",
                    (line.text, line.text, line.speaker,
                     line.kind.value if line.kind else None, line.translation, row[0]),
                )
                counts["updated"] += 1
        conn.commit()
    finally:
        conn.close()
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path, help="Ścieżka do result.json ze studio.extract")
    parser.add_argument("--db", type=Path, default=Path("lines.db"))
    args = parser.parse_args()
    print(import_result(args.result, args.db))


if __name__ == "__main__":
    main()
