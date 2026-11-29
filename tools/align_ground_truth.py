"""Propozycje korekty etykiet przez korelację audio; nie ręczny ground truth.

Oryginalne etykiety są zachowane w raporcie. Nie używa landmarków ani ich
indeksu. Zgodność tekstu wybiera kandydatów, korelacja rozróżnia nagrania.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3

import numpy as np
from pydantic import BaseModel, Field

from shared import constants as C
from shared.fingerprint import read_audio
from shared.audio_correlation import features, normalized_correlation


class Label(BaseModel):
    line_id: int
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)


class Alignment(BaseModel):
    line_id: int
    start_s: float
    end_s: float
    ncc: float



def normalize(text: str) -> str:
    return ' '.join(re.findall(r'\w+', text.casefold()))


def align(db: Path, recording: Path, truth: Path) -> dict[str, object]:
    audio = features(read_audio(recording))
    labels = [Label.model_validate(row) for row in json.loads(truth.read_text(encoding='utf-8'))]
    reports: list[dict[str, object]] = []
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        rows = {int(line): (text or '', ref) for line, text, ref in
                conn.execute('SELECT id,source_text,voice_ref FROM lines')}
    for label in labels:
        if label.end_s <= label.start_s:
            raise ValueError('Koniec etykiety musi być późniejszy od początku')
        text = normalize(rows[label.line_id][0])
        candidates = [(line, ref) for line, (other, ref) in rows.items() if ref and
                      (line == label.line_id or (text and f' {text} ' in f' {normalize(other)} '))]
        matches: list[Alignment] = []
        for line, ref in candidates:
            source = features(read_audio(Path(ref)))
            duration = len(source) / C.ALIGN_SAMPLE_RATE_HZ
            # Pełne źródło może rozpoczynać się przed etykietą fragmentu monologu.
            begin = max(0, round((label.start_s - duration - C.ALIGN_PADDING_S) * C.ALIGN_SAMPLE_RATE_HZ))
            end = min(len(audio), round((label.end_s + duration + C.ALIGN_PADDING_S) * C.ALIGN_SAMPLE_RATE_HZ))
            scores = normalized_correlation(audio[begin:end], source)
            if not len(scores):
                continue
            # Nie przyjmuj innego wystąpienia poza przedziałem etykiety + tolerancja.
            starts = (begin + np.arange(len(scores))) / C.ALIGN_SAMPLE_RATE_HZ
            allowed = ((starts + duration >= label.start_s - C.ALIGN_PADDING_S)
                       & (starts <= label.end_s + C.ALIGN_PADDING_S))
            scores[~allowed] = 0
            position = int(np.argmax(scores))
            start = float(starts[position])
            matches.append(Alignment(line_id=line, start_s=start, end_s=start + duration,
                                     ncc=float(scores[position])))
        matches.sort(key=lambda item: item.ncc, reverse=True)
        best = matches[0] if matches and matches[0].ncc >= C.ALIGN_MIN_NCC else None
        reports.append({'original': label.model_dump(), 'status': 'proposed' if best else 'unresolved',
                        'proposal': best.model_dump() if best else None,
                        'candidates': [item.model_dump() for item in matches]})
    return {'method': 'waveform_ncc_4khz_first_difference', 'manual_verified': False,
            'recording': str(recording.resolve()), 'source_labels': str(truth.resolve()),
            'threshold': C.ALIGN_MIN_NCC, 'entries': reports}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--recording', type=Path, required=True)
    parser.add_argument('--ground-truth', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() in (args.db.resolve(), args.recording.resolve(), args.ground_truth.resolve()):
        raise ValueError('Raport nie może nadpisać danych wejściowych')
    report = align(args.db, args.recording, args.ground_truth)
    args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print(f"Zapisano propozycje do {args.output}; wymagają przeglądu, to nie ręczny ground truth.")


if __name__ == '__main__':
    main()
