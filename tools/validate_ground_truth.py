"""Walidacja hit-rate M1 (sekcja 10) na realnym nagraniu wobec ground_truth.json.

Dla każdego wpisu przeszukuje okno wokół czasu startu (bo znaczniki czasu z
ASR/Whisper systematycznie spóźniają się względem faktycznego początku klipu,
patrz docs/M1_LIVE_VALIDATION.md) i sprawdza, czy poprawny line_id pojawia się
w którymkolwiek z przesuwanych okien LIVE_BUFFER_S.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from shared import constants as C
from shared.db import connect
from shared.fingerprint import landmarks, match_landmarks

SEARCH_RADIUS_S = 3.0
SEARCH_STEP_S = 0.25


def load_recording(path: Path) -> tuple[np.ndarray, int]:
    """Wczytuje całe nagranie do mono float32 przy oryginalnej częstotliwości."""
    with sf.SoundFile(path) as audio:
        rate = audio.samplerate
        samples = audio.read(-1, dtype="float32", always_2d=True).mean(axis=1)
    return samples, rate


def resample_window(samples: np.ndarray, rate: int) -> np.ndarray:
    """Resampluje wycięte okno do częstotliwości odcisku (jak read_audio)."""
    from math import gcd
    from scipy.signal import resample_poly
    divisor = gcd(rate, C.FINGERPRINT_SAMPLE_RATE_HZ)
    return np.asarray(
        resample_poly(samples, C.FINGERPRINT_SAMPLE_RATE_HZ // divisor, rate // divisor),
        dtype=np.float32,
    )


def find_in_window(conn, samples: np.ndarray, rate: int, center_s: float,
                    expected_line_id: int) -> tuple[bool, float | None]:
    """Przeszukuje ±SEARCH_RADIUS_S wokół center_s krokiem SEARCH_STEP_S."""
    offsets = np.arange(-SEARCH_RADIUS_S, SEARCH_RADIUS_S + SEARCH_STEP_S, SEARCH_STEP_S)
    for offset in offsets:
        probe_s = center_s + float(offset)
        if probe_s < 0:
            continue
        start_sample = int(probe_s * rate)
        end_sample = start_sample + int(C.LIVE_BUFFER_S * rate)
        if end_sample > samples.size:
            continue
        chunk = resample_window(samples[start_sample:end_sample], rate)
        match = match_landmarks(conn, landmarks(chunk))
        if match is not None and match.line_id == expected_line_id:
            return True, float(offset)
    return False, None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("artifacts/lines_full.db"))
    parser.add_argument("--recording", type=Path, default=Path("rozgrywka.wav"))
    parser.add_argument("--ground-truth", type=Path, default=Path("artifacts/ground_truth.json"))
    args = parser.parse_args()

    entries = json.loads(args.ground_truth.read_text(encoding="utf-8"))
    samples, rate = load_recording(args.recording)
    conn = connect(args.db)

    hits = 0
    results = []
    for entry in entries:
        found, offset = find_in_window(conn, samples, rate, entry["start_s"], entry["line_id"])
        results.append({**entry, "found": found, "offset_s": offset})
        status = f"OK (offset {offset:+.2f}s)" if found else "BRAK"
        print(f"line_id={entry['line_id']:<6} t={entry['start_s']:<8.2f}  {status}")
        if found:
            hits += 1

    conn.close()
    total = len(entries)
    print(f"\nWynik: {hits}/{total} = {hits/total*100:.1f}%")
    Path("artifacts/validation_result.json").write_text(
        json.dumps({"hits": hits, "total": total, "results": results}, indent=2),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
