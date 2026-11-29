"""Buduje ground truth (M0 fixture) z transkrypcji Whisper + `lines.db`.

Whisper (fallback z sekcji 6.1 briefu, "gdy się nie da: transkrybuje i
dopasowujemy fuzzy") daje przybliżony tekst + czas dla każdego segmentu
mowy w nagraniu. Dopasowujemy go do prawdziwych tekstów linii w bazie
(`rapidfuzz`, ten sam mechanizm co M7 dla OCR) - powyżej progu pewności
zapisujemy jako ground truth w formacie zgodnym z
`runtime/sources/benchmark.py --ground-truth`:
`[{"line_id": 1, "start_s": 2.0, "end_s": 4.0}]`.

To NIE jest precyzyjne - Whisper myli się na nazwach własnych i gubi się
w hałasie gry, fuzzy match ma swoje własne progi błędu. Traktuj to jako
**szkic do ręcznej korekty**, nie gotowy wynik - stąd też CLI wypisuje
osobno dopasowania poniżej progu (do przejrzenia), nie tylko te pewne.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path

from pydantic import BaseModel
from rapidfuzz import fuzz

from shared import constants as C


class TranscriptSegment(BaseModel):
    start: float
    end: float
    text: str


class GroundTruthEntry(BaseModel):
    line_id: int
    start_s: float
    end_s: float


def load_candidates(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    return [(row[0], row[1]) for row in
            conn.execute("SELECT id, source_text FROM lines WHERE source_text != ''")]


def match_segment(text: str, candidates: list[tuple[int, str]]) -> tuple[int, float] | None:
    """Najlepsze dopasowanie (line_id, score 0-100) albo None gdy brak kandydatów."""
    if not candidates:
        return None
    best_id, best_score = None, -1.0
    for line_id, candidate_text in candidates:
        score = fuzz.token_sort_ratio(text.casefold(), candidate_text.casefold())
        if score > best_score:
            best_id, best_score = line_id, score
    return (best_id, best_score) if best_id is not None else None


def build(transcript_path: Path, db_path: Path, threshold: float) -> tuple[list[GroundTruthEntry], list[dict]]:
    segments = [TranscriptSegment(**item) for item in
                json.loads(transcript_path.read_text(encoding="utf-8"))]
    conn = sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)
    candidates = load_candidates(conn)
    conn.close()

    confident: list[GroundTruthEntry] = []
    uncertain: list[dict] = []
    for segment in segments:
        match = match_segment(segment.text, candidates)
        if match is None:
            continue
        line_id, score = match
        tied_ids = [candidate_id for candidate_id, candidate_text in candidates
                    if fuzz.token_sort_ratio(segment.text.casefold(), candidate_text.casefold()) == score]
        if score >= threshold and len(tied_ids) == 1:
            confident.append(GroundTruthEntry(line_id=line_id, start_s=segment.start, end_s=segment.end))
        else:
            uncertain.append({"start": segment.start, "end": segment.end, "text": segment.text,
                              "best_line_id": line_id, "score": round(score, 1),
                              "reason": "ambiguous_audio_variant" if len(tied_ids) > 1 else "low_text_score",
                              "candidate_line_ids": tied_ids})
    return confident, uncertain


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path, help="JSON z whisper: [{start,end,text}]")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("ground_truth.json"))
    parser.add_argument("--threshold", type=float, default=C.OCR_MATCH_THRESHOLD,
                        help="rapidfuzz 0-100, reużywa progu z OCR (M7) jako rozsądny domysł")
    parser.add_argument("--review-output", type=Path, default=Path("ground_truth_review.json"),
                        help="Segmenty poniżej progu - do ręcznego przejrzenia")
    args = parser.parse_args()

    confident, uncertain = build(args.transcript, args.db, args.threshold)
    args.output.write_text(
        json.dumps([entry.model_dump() for entry in confident], indent=2), encoding="utf-8"
    )
    args.review_output.write_text(json.dumps(uncertain, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Propozycje tekstowe: {len(confident)} -> {args.output}")
    print("Czasy segmentów ASR i wariant audio wymagają weryfikacji; użyj tools.align_ground_truth i przeglądu.")
    print(f"Do ręcznego przejrzenia: {len(uncertain)} -> {args.review_output}")


if __name__ == "__main__":
    main()
