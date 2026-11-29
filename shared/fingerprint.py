"""Wspólne landmarki i histogram przesunięć (sekcja 3)."""
from __future__ import annotations

from collections import Counter
from math import gcd
from pathlib import Path
import sqlite3

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel
from scipy.ndimage import maximum_filter
from scipy.signal import resample_poly, stft
import soundfile as sf

from shared import constants as C


class Match(BaseModel):
    """Najsilniejszy spójny histogram, z przesunięciem względem próbki."""

    line_id: int
    offset_ms: int
    votes: int
    confidence: float
    original_duration_ms: int | None
    speaker: str | None


def read_audio(path: Path, seconds: float | None = None) -> NDArray[np.float32]:
    """Dekoduje ograniczony początek do 16 kHz mono (sekcja 3)."""
    with sf.SoundFile(path) as audio:
        rate = audio.samplerate
        frames = -1 if seconds is None else int(seconds * rate)
        samples = audio.read(frames, dtype="float32", always_2d=True).mean(axis=1)
    divisor = gcd(rate, C.FINGERPRINT_SAMPLE_RATE_HZ)
    return np.asarray(resample_poly(samples, C.FINGERPRINT_SAMPLE_RATE_HZ // divisor,
                                   rate // divisor), dtype=np.float32) if samples.size else samples


def augment(samples: NDArray[np.float32], gain_db: float, noise_std: float,
           rng: np.random.Generator) -> NDArray[np.float32]:
    """Symuluje typowe zniekształcenie audio w grze (cichszy dźwięk + szum tła) -
    patrz FP_AUGMENT_LEVELS w constants.py. gain_db=0, noise_std=0 zwraca
    kopię bez zmian (wariant "czysty")."""
    gain = 10 ** (gain_db / C.MEASUREMENT_DB_POWER_DIVISOR)
    noise = rng.normal(0.0, noise_std, size=samples.shape).astype(np.float32) if noise_std else 0.0
    return (samples * gain + noise).astype(np.float32)


def landmarks(samples: NDArray[np.float32]) -> list[tuple[int, int]]:
    """Zwraca (hash, czas kotwicy); hash koduje częstotliwości i odstęp."""
    if samples.size < C.FP_FFT_SIZE:
        return []
    _, _, spectrum = stft(samples, fs=C.FINGERPRINT_SAMPLE_RATE_HZ,
                          nperseg=C.FP_FFT_SIZE,
                          noverlap=C.FP_FFT_SIZE - C.FP_HOP_SIZE,
                          boundary=None, padded=False)
    magnitude = np.abs(spectrum)
    maxima = maximum_filter(magnitude, size=(C.FP_PEAK_FREQ_RADIUS, C.FP_PEAK_TIME_RADIUS))
    mask = (magnitude == maxima) & (magnitude > magnitude.max() * C.FP_PEAK_RELATIVE_FLOOR)
    mask[:C.FP_MIN_FREQ_BIN] = False
    frequencies, times = np.nonzero(mask)
    peaks = sorted(zip(times.tolist(), frequencies.tolist()))
    result: set[tuple[int, int]] = set()
    for index, (time, frequency) in enumerate(peaks):
        targets = 0
        for target_time, target_frequency in peaks[index + 1:]:
            delta = target_time - time
            if delta > C.FP_MAX_PAIR_FRAMES:
                break
            if delta < C.FP_MIN_PAIR_FRAMES:
                continue
            key = (frequency * C.FP_FFT_SIZE + target_frequency) * (C.FP_MAX_PAIR_FRAMES + 1) + delta
            offset = round(time * C.FP_HOP_SIZE * C.MS_PER_SECOND / C.FINGERPRINT_SAMPLE_RATE_HZ)
            result.add((key, offset))
            targets += 1
            if targets >= C.FP_FANOUT:
                break
    return sorted(result)


def match_landmarks(conn: sqlite3.Connection, query: list[tuple[int, int]]) -> Match | None:
    """Głosują różne landmarki, nie pojedyncze kolizje (sekcja 3)."""
    by_hash: dict[int, list[int]] = {}
    for key, offset in set(query):
        by_hash.setdefault(key, []).append(offset)
    keys = list(by_hash)
    bins: dict[tuple[int, int], set[tuple[int, int]]] = {}
    for start in range(0, len(keys), C.FP_SQL_BATCH):
        batch = keys[start:start + C.FP_SQL_BATCH]
        rows = conn.execute(f"SELECT hash,line_id,offset_ms FROM fingerprints WHERE hash IN ({','.join('?' for _ in batch)})", batch)
        for key, line_id, reference_offset in rows:
            for query_offset in by_hash[key]:
                bucket = round((reference_offset - query_offset) / C.FP_OFFSET_BIN_MS)
                bins.setdefault((line_id, bucket), set()).add((key, query_offset))
    if not bins:
        return None
    ranked = Counter({key: len(values) for key, values in bins.items()}).most_common()
    (line_id, bucket), votes = ranked[0]
    runner_up = max((count for (candidate, _), count in ranked if candidate != line_id), default=0)
    row = conn.execute("SELECT original_ms,speaker FROM lines WHERE id=?", (line_id,)).fetchone()
    if row is None:
        return None
    short = row[0] is not None and row[0] < C.FINGERPRINT_MIN_RELIABLE_CLIP_S * C.MS_PER_SECOND
    threshold = C.FP_SHORT_MIN_VOTES if short else C.FP_MIN_VOTES
    # Sam szum daje liczne przypadkowe kolizje przy dużej liczbie landmarków.
    confidence = votes / len(set(query))
    if votes < threshold or votes < runner_up + C.FP_MIN_MARGIN or confidence < C.FP_MIN_CONFIDENCE:
        return None
    return Match(line_id=line_id, offset_ms=bucket * C.FP_OFFSET_BIN_MS, votes=votes,
                 confidence=confidence, original_duration_ms=row[0], speaker=row[1])
