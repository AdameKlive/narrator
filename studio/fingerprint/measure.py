"""Powtarzalny pomiar próbki oraz dopasowywanie WAV offline."""
from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3

import numpy as np
from pydantic import BaseModel

from shared import constants as C
from shared.db import connect
from shared.fingerprint import Match, landmarks, match_landmarks, read_audio


class Measurement(BaseModel):
    """FP to błędne rozpoznania / wszystkie próby danej grupy."""

    signal_ms: int
    snr_db: int | None
    trials: int = 0
    hits: int = 0
    wrong: int = 0
    negative_trials: int = 0
    false_positives: int = 0

    @property
    def hit_rate(self) -> float:
        return self.hits / self.trials if self.trials else 0.0

    @property
    def false_positive_rate(self) -> float:
        return self.false_positives / self.negative_trials if self.negative_trials else 0.0


class OfflineHit(BaseModel):
    """Trafienie z czasem końca okna w nagraniu."""

    window_end_ms: int
    match: Match


def match_recording(conn: sqlite3.Connection, path: Path) -> list[OfflineHit]:
    """Przesuwa okno po pliku; zwraca surowe trafienia bez deduplikacji."""
    samples = read_audio(path)
    step = C.MEASUREMENT_STEP_MS * C.FINGERPRINT_SAMPLE_RATE_HZ // C.MS_PER_SECOND
    window = C.MEASUREMENT_WINDOW_MS * C.FINGERPRINT_SAMPLE_RATE_HZ // C.MS_PER_SECOND
    hits: list[OfflineHit] = []
    ends = list(range(step, samples.size, step)) + [samples.size]
    for end in ends:
        match = match_landmarks(conn, landmarks(samples[max(0, end-window):end]))
        if match is not None:
            hits.append(OfflineHit(window_end_ms=round(end*C.MS_PER_SECOND/C.FINGERPRINT_SAMPLE_RATE_HZ), match=match))
    return hits


def measure_sample(conn: sqlite3.Connection, audio_dir: Path) -> list[Measurement]:
    """Początki klipów: czyste i z szumem Gaussa; negatywy: sam szum.

    Szum nie zastępuje muzyki, efektów i nieznanych dialogów z rozgrywki.
    Krótkie klipy nie są wydłużane: signal_ms jest limitem sygnału.
    """
    rng = np.random.default_rng(C.MEASUREMENT_SEED)
    references = dict(conn.execute("SELECT voice_ref,id FROM lines"))
    reports: list[Measurement] = []
    for duration in C.MEASUREMENT_SIGNAL_MS:
        for snr in (None, *C.MEASUREMENT_NOISE_SNR_DB):
            report = Measurement(signal_ms=duration, snr_db=snr)
            for path in sorted(audio_dir.glob("*.ogg")):
                samples = read_audio(path, duration / C.MS_PER_SECOND)
                noise = rng.normal(size=samples.size).astype(np.float32)
                power = float(np.sqrt(np.mean(samples**2)))
                query = samples if snr is None else samples + noise * power / (10 ** (snr/C.MEASUREMENT_DB_POWER_DIVISOR))
                match = match_landmarks(conn, landmarks(query))
                report.trials += 1
                report.hits += int(match is not None and match.line_id == references[str(path.resolve())])
                report.wrong += int(match is not None and match.line_id != references[str(path.resolve())])
                report.negative_trials += 1
                report.false_positives += int(match_landmarks(conn, landmarks(noise)) is not None)
            reports.append(report)
    return reports


def main() -> None:
    """CLI pomiaru próbki albo dopasowywania nagrania WAV."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sample", type=Path)
    group.add_argument("--recording", type=Path)
    args = parser.parse_args()
    conn = connect(args.db)
    try:
        results = measure_sample(conn, args.sample) if args.sample else match_recording(conn, args.recording)
        print("[" + ",\n".join(item.model_dump_json() for item in results) + "]")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
