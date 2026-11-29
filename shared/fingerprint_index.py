"""Zwarty indeks read-only i wektorowe głosowanie (sekcja 3 briefu).

Nie zmienia hashy ani progów. Zachowuje jeden głos na (hash, query_offset,
line_id, bucket), również przy duplikatach w bazie.
"""
from __future__ import annotations

import sqlite3
import json
from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile

import numpy as np
from numpy.typing import NDArray

from shared import constants as C
from shared.fingerprint import Match


@dataclass(frozen=True)
class Candidate:
    line_id: int
    bucket: int
    votes: int


class FingerprintIndex:
    """Indeks w RAM; SQLite pozostaje źródłem danych i metadanych."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.metadata = {int(row[0]): (row[1], row[2]) for row in
                         conn.execute('SELECT id,original_ms,speaker FROM lines')}
        count, min_line, max_line, min_offset, max_offset = conn.execute(
            'SELECT COUNT(*),MIN(line_id),MAX(line_id),MIN(offset_ms),MAX(offset_ms) FROM fingerprints'
        ).fetchone()
        line_type = (np.uint16 if (min_line or 0) >= 0 and
                     (max_line or 0) <= np.iinfo(np.uint16).max else np.int64)
        offset_type = (np.uint16 if (min_offset or 0) >= 0 and
                       (max_offset or 0) <= np.iinfo(np.uint16).max else np.int64)
        rows = np.empty(count, dtype=[('hash', np.int64), ('line', line_type), ('offset', offset_type)])
        cursor = conn.execute('SELECT hash,line_id,offset_ms FROM fingerprints')
        position = 0
        while batch := cursor.fetchmany(C.FP_INDEX_LOAD_BATCH):
            rows[position:position + len(batch)] = batch
            position += len(batch)
        rows = rows[np.argsort(rows['hash'], kind='stable')]
        self.keys, starts = np.unique(rows['hash'], return_index=True)
        self.starts = np.append(starts, count)
        self.lines = rows['line'].copy()
        self.offsets = rows['offset'].copy()

    @staticmethod
    def source_signature(db_path: Path) -> str:
        """Odrzuca cache po zmianie bazy lub WAL, bez hashowania 1 GB na starcie."""
        paths = (db_path, Path(str(db_path) + '-wal'))
        return json.dumps([(str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns)
                           if path.exists() else (str(path.resolve()), None, None) for path in paths])

    def save(self, path: Path, db_path: Path, *, kind: str = 'full') -> None:
        """Jawny eksport Studio; atomowa podmiana gotowego pliku (sekcja 6.5)."""
        temporary = path.with_name(path.name + '.tmp')
        try:
            with temporary.open('wb') as stream:
                np.savez(stream, keys=self.keys, starts=self.starts, lines=self.lines,
                         offsets=self.offsets, signature=self.source_signature(db_path),
                         version=C.FP_INDEX_CACHE_VERSION, kind=kind)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    @classmethod
    def load(cls, path: Path, db_path: Path, conn: sqlite3.Connection,
             *, kind: str = 'full') -> FingerprintIndex:
        """Cache jest opcjonalny; nie akceptuje nieaktualnych danych ani pickle."""
        with np.load(path, allow_pickle=False) as saved:
            stored_kind = str(saved['kind']) if 'kind' in saved else 'full'
            if (stored_kind != kind or int(saved['version']) != C.FP_INDEX_CACHE_VERSION or
                    str(saved['signature']) != cls.source_signature(db_path)):
                raise ValueError('Nieaktualny cache indeksu; zbuduj ponownie')
            result = cls.__new__(cls)
            result.keys, result.starts = saved['keys'], saved['starts']
            result.lines, result.offsets = saved['lines'], saved['offsets']
        arrays = (result.keys, result.starts, result.lines, result.offsets)
        if any(a.ndim != 1 or a.dtype.kind not in 'iu' for a in arrays):
            raise ValueError('Niepoprawne tablice indeksu')
        if (len(result.starts) != len(result.keys) + 1 or result.starts[0] != 0
                or result.starts[-1] != len(result.lines) or len(result.lines) != len(result.offsets)
                or np.any(result.starts[1:] <= result.starts[:-1])
                or np.any(result.keys[1:] <= result.keys[:-1])):
            raise ValueError('Niepoprawna struktura indeksu')
        result.metadata = {int(row[0]): (row[1], row[2]) for row in
                           conn.execute('SELECT id,original_ms,speaker FROM lines')}
        return result

    @classmethod
    def for_database(cls, conn: sqlite3.Connection, db_path: Path) -> FingerprintIndex:
        """Używa poprawnego cache; brak/zmiana/uszkodzenie wraca do SQLite."""
        try:
            return cls.load(db_path.with_suffix('.fp.npz'), db_path, conn)
        except (OSError, ValueError, KeyError, EOFError, BadZipFile):
            return cls(conn)

    @staticmethod
    def prefix_kind() -> str:
        """Konfiguracja ekstrakcji jest częścią tożsamości indeksu początków."""
        return json.dumps(['prefix', C.FP_ALGORITHM_VERSION, C.FP_VERIFY_WINDOW_S,
                           C.FINGERPRINT_SAMPLE_RATE_HZ, C.FP_FFT_SIZE, C.FP_HOP_SIZE,
                           C.FP_PEAK_FREQ_RADIUS, C.FP_PEAK_TIME_RADIUS, C.FP_PEAK_RELATIVE_FLOOR,
                           C.FP_MIN_FREQ_BIN, C.FP_FANOUT, C.FP_MIN_PAIR_FRAMES, C.FP_MAX_PAIR_FRAMES])

    @property
    def nbytes(self) -> int:
        return sum(array.nbytes for array in (self.keys, self.starts, self.lines, self.offsets))

    def rank(self, query: list[tuple[int, int]], *, limit: int | None = None) -> list[Candidate]:
        """Pełny ranking przed progami; przy remisie deterministyczne ID/offset."""
        if limit is not None and limit < 1:
            raise ValueError("Limit rankingu musi być dodatni")
        if not query or not self.keys.size:
            return []
        queries = np.asarray(sorted(set(query)), dtype=np.int64)
        positions = np.searchsorted(self.keys, queries[:, 0])
        valid = positions < len(self.keys)
        valid[valid] &= self.keys[positions[valid]] == queries[valid, 0]
        queries, positions = queries[valid], positions[valid]
        if not len(queries):
            return []
        starts = self.starts[positions]
        sizes = self.starts[positions + 1] - starts
        query_ids = np.repeat(np.arange(len(queries), dtype=np.int64), sizes)
        indices = (np.repeat(starts - (np.cumsum(sizes) - sizes), sizes)
                   + np.arange(int(sizes.sum())))
        buckets = np.rint((self.offsets[indices].astype(np.int64) - queries[query_ids, 1])
                          / C.FP_OFFSET_BIN_MS).astype(np.int64)
        minimum = int(buckets.min())
        span = int(buckets.max()) - minimum + 1
        line_values = self.lines[indices].astype(np.int64)
        minimum_line = int(line_values.min())
        line_span = int(line_values.max()) - minimum_line
        if (line_span + 1) * span * len(queries) > np.iinfo(np.int64).max:
            raise ValueError('Zakres ID/offsetów przekracza pojemność wektorowego histogramu')
        bins = (line_values - minimum_line) * span + buckets - minimum
        # Deduplikacja pojedynczego dowodu także przy wielu reference_offset
        # wpadających do tego samego koszyka. Nie zliczamy wierszy SQL jako głosów.
        evidence = np.unique(bins * len(queries) + query_ids)
        codes, counts = np.unique(evidence // len(queries), return_counts=True)
        order = np.argsort(-counts, kind='stable')
        seen: set[int] = set()
        result: list[Candidate] = []
        for index in order:
            line = int(codes[index] // span) + minimum_line
            if line not in seen:
                seen.add(line)
                result.append(Candidate(line, int(codes[index] % span) + minimum, int(counts[index])))
                if limit is not None and len(result) >= limit:
                    break
        return result

    def match(self, query: list[tuple[int, int]]) -> Match | None:
        ranked = self.rank(query, limit=2)
        if not ranked or ranked[0].line_id not in self.metadata:
            return None
        best = ranked[0]
        duration, speaker = self.metadata[best.line_id]
        threshold = (C.FP_SHORT_MIN_VOTES if duration is not None and
                     duration < C.FINGERPRINT_MIN_RELIABLE_CLIP_S * C.MS_PER_SECOND
                     else C.FP_MIN_VOTES)
        runner = ranked[1].votes if len(ranked) > 1 else 0
        confidence = best.votes / len(set(query))
        if (best.votes < threshold or best.votes < runner + C.FP_MIN_MARGIN
                or confidence < C.FP_MIN_CONFIDENCE):
            return None
        return Match(line_id=best.line_id, offset_ms=best.bucket * C.FP_OFFSET_BIN_MS,
                     votes=best.votes, confidence=confidence,
                     original_duration_ms=duration, speaker=speaker)
