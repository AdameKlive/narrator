"""Opcjonalna weryfikacja kandydatów krótkim przebiegiem audio (sekcja 3).

Wymaga dostępnych oryginalnych voice_ref. Nie używa znanego line_id ani
timestampów ground truth. Zużycie pamięci cache referencji jest ograniczone.
"""
from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import sqlite3

import numpy as np
from numpy.typing import NDArray

from shared import constants as C
from shared.audio_correlation import features, normalized_correlation
from shared.fingerprint import Match, landmarks, read_audio
from shared.fingerprint_index import FingerprintIndex
from shared.reference_cache import load_reference


class WaveformVerifier:
    def __init__(self, conn: sqlite3.Connection, index: FingerprintIndex,
                 prefix_index: FingerprintIndex | None = None) -> None:
        self.index = index
        self.prefix_index = prefix_index
        self.paths = {int(line): Path(path) for line, path in
                      conn.execute('SELECT id,voice_ref FROM lines WHERE voice_ref IS NOT NULL')}
        self.cache: OrderedDict[int, NDArray[np.float64]] = OrderedDict()
        self.cache_bytes = 0

    def reference(self, line_id: int) -> NDArray[np.float64]:
        if line_id in self.cache:
            self.cache.move_to_end(line_id)
            return self.cache[line_id]
        if line_id not in self.paths:
            raise FileNotFoundError(f'Brak voice_ref dla {line_id}; weryfikacja wymaga oryginalnego audio')
        samples = load_reference(self.paths[line_id])
        while self.cache and self.cache_bytes + samples.nbytes > C.FP_VERIFY_CACHE_BYTES:
            _, removed = self.cache.popitem(last=False)
            self.cache_bytes -= removed.nbytes
        if samples.nbytes <= C.FP_VERIFY_CACHE_BYTES:
            self.cache[line_id] = samples
            self.cache_bytes += samples.nbytes
        return samples

    def match(self, samples: NDArray[np.float32]) -> Match | None:
        query_hashes = landmarks(samples)
        ranked = self.index.rank(query_hashes, limit=C.FP_VERIFY_TOP_K)
        if self.prefix_index is not None:
            ranked += self.prefix_index.rank(query_hashes, limit=C.FP_VERIFY_TOP_K)
        query = features(samples)
        verified: list[tuple[float, int, int, int]] = []
        tolerance = round(C.FP_VERIFY_TOLERANCE_MS * C.ALIGN_SAMPLE_RATE_HZ / C.MS_PER_SECOND)
        for candidate in ranked:
            metadata = self.index.metadata.get(candidate.line_id)
            if metadata is None:
                continue
            duration, _ = metadata
            minimum_votes = (C.FP_SHORT_MIN_VOTES if duration is not None and
                             duration < C.FINGERPRINT_MIN_RELIABLE_CLIP_S * C.MS_PER_SECOND
                             else C.FP_MIN_VOTES)
            if candidate.votes < minimum_votes:
                continue
            reference = self.reference(candidate.line_id)
            guess = round(candidate.bucket * C.FP_OFFSET_BIN_MS * C.ALIGN_SAMPLE_RATE_HZ / C.MS_PER_SECOND)
            low, high = guess - tolerance, guess + tolerance
            begin, end = max(0, -low), min(len(query), len(reference) - high)
            if end - begin < round(C.FP_VERIFY_MIN_OVERLAP_S * C.ALIGN_SAMPLE_RATE_HZ):
                continue
            scores = normalized_correlation(reference[begin + low:end + high], query[begin:end])
            if not len(scores):
                continue
            shift = int(np.argmax(scores))
            offset_ms = round((low + shift) * C.MS_PER_SECOND / C.ALIGN_SAMPLE_RATE_HZ)
            verified.append((float(scores[shift]), candidate.line_id, offset_ms, candidate.votes))
        # Dwa indeksy mogą wskazywać ten sam klip: nie jest własnym konkurentem.
        best_by_line: dict[int, tuple[float, int, int, int]] = {}
        for item in verified:
            if item[1] not in best_by_line or item[0] > best_by_line[item[1]][0]:
                best_by_line[item[1]] = item
        verified = sorted(best_by_line.values(), reverse=True)
        if not verified:
            return None
        score, line, offset, votes = verified[0]
        runner = verified[1][0] if len(verified) > 1 else 0.0
        if score < C.FP_VERIFY_MIN_NCC or score - runner < C.FP_VERIFY_NCC_MARGIN:
            return None
        duration, speaker = self.index.metadata[line]
        return Match(line_id=line, offset_ms=offset, votes=votes, confidence=score,
                     original_duration_ms=duration, speaker=speaker)
