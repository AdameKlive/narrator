"""Wspólny algorytm dopasowania tekstu OCR do linii w bazie - źródło D (sekcja 8).

Używane zarówno przez `studio/ocr_index/build_index.py` (budowa indeksu
`ngrams`) jak i `runtime/sources/ocr.py` (dopasowanie na żywo) - tak jak
`shared/fingerprint.py` dla źródła A. `runtime/` nie importuje z `studio/`,
więc ten kod nie może leżeć w `studio/`.

Dwuetapowo: trigramy znakowe zawężają kandydatów (tania operacja na
indeksie `ngrams`), potem `rapidfuzz` ocenia dokładne podobieństwo tylko
dla tej wąskiej listy - pełne porównanie ze wszystkimi liniami byłoby zbyt
wolne przy dziesiątkach tysięcy kwestii.
"""
from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass

from rapidfuzz import fuzz

from shared import constants as C


def ngrams(text: str, size: int = C.OCR_NGRAM_SIZE) -> set[str]:
    """Zbiór trigramów znakowych ze znormalizowanego (casefold) tekstu."""
    lowered = text.casefold()
    if len(lowered) < size:
        return {lowered} if lowered else set()
    return {lowered[i:i + size] for i in range(len(lowered) - size + 1)}


@dataclass(frozen=True)
class OcrMatch:
    line_id: int
    score: float          # rapidfuzz 0-100
    original_duration_ms: int | None
    speaker: str | None


def match_text(conn: sqlite3.Connection, ocr_text: str) -> OcrMatch | None:
    """Zwraca najlepsze dopasowanie albo None, jeśli nic nie przekracza progu."""
    text = ocr_text.strip()
    if len(text) < C.OCR_MIN_TEXT_LENGTH:
        return None

    query_grams = ngrams(text)
    if not query_grams:
        return None

    placeholders = ",".join("?" for _ in query_grams)
    rows = conn.execute(
        f"SELECT line_id FROM ngrams WHERE gram IN ({placeholders})", tuple(query_grams)
    ).fetchall()
    if not rows:
        return None

    votes = Counter(line_id for (line_id,) in rows)
    candidates = [line_id for line_id, _ in votes.most_common(C.OCR_CANDIDATE_TOP_K)]

    best: OcrMatch | None = None
    for line_id in candidates:
        row = conn.execute(
            "SELECT normalized, original_ms, speaker FROM lines WHERE id=?", (line_id,)
        ).fetchone()
        if row is None:
            continue
        normalized, original_ms, speaker = row
        score = fuzz.token_sort_ratio(text.casefold(), normalized.casefold())
        if score >= C.OCR_MATCH_THRESHOLD and (best is None or score > best.score):
            best = OcrMatch(line_id=line_id, score=score, original_duration_ms=original_ms, speaker=speaker)
    return best
