"""Celowany, przyczynowy eksperyment M1; indeks otwierany wyłącznie do odczytu.

python -m tools.probe_temporal_fingerprint
Sumy liczą ponownie głosy współdzielone przez okna (jawny wariant eksperymentu).
Confidence dzieli sumę przez sumę liczby landmarków, nie liczbę z jednego okna.
"""
from __future__ import annotations

from collections import Counter, OrderedDict, defaultdict
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel
import soundfile as sf

from shared import constants as C
from shared.fingerprint import landmarks
from tools.validate_ground_truth import resample_window


class Window(BaseModel):
    start_ms: int
    size: int
    accepted: int | None
    raw_winner: int | None
    expected_votes: int
    winner_votes: int
    counts: dict[int, int]
    aligned: dict[tuple[int, int], int]


class Entry(BaseModel):
    line_id: int
    start_s: float
    end_s: float


class CachedLookup:
    """Ograniczony cache odczytów; kolejność wierszy jak w SQLite."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.cache: OrderedDict[int, list[tuple[int, int, int]]] = OrderedDict()

    def execute(self, sql: str, parameters: list[int] | tuple[int, ...]) -> sqlite3.Cursor | list[tuple[int, int, int]]:
        if not sql.startswith('SELECT hash,line_id,offset_ms FROM fingerprints WHERE hash IN'):
            return self.conn.execute(sql, parameters)
        missing = [key for key in parameters if key not in self.cache]
        if missing:
            rows: dict[int, list[tuple[int, int, int]]] = {key: [] for key in missing}
            for row in self.conn.execute(
                f"SELECT hash,line_id,offset_ms FROM fingerprints WHERE hash IN ({','.join('?' for _ in missing)})", missing
            ):
                rows[row[0]].append(row)
            self.cache.update(rows)
        result = [row for key in sorted(parameters) for row in self.cache[key]]
        for key in parameters:
            self.cache.move_to_end(key)
        while len(self.cache) > C.FP_TEMPORAL_EXPERIMENT_CACHE_HASHES:
            self.cache.popitem(last=False)
        return result


def collect(conn: CachedLookup, query: list[tuple[int, int]],
            start_ms: int, expected: int | None) -> Window:
    by_hash: dict[int, list[int]] = defaultdict(list)
    for key, offset in set(query):
        by_hash[key].append(offset)
    local_parts: list[NDArray[np.int64]] = []
    aligned_parts: list[NDArray[np.int64]] = []
    keys = list(by_hash)
    for start in range(0, len(keys), C.FP_SQL_BATCH):
        batch = keys[start:start + C.FP_SQL_BATCH]
        rows = np.asarray(list(conn.execute(
            f"SELECT hash,line_id,offset_ms FROM fingerprints WHERE hash IN ({','.join('?' for _ in batch)})", batch
        )), dtype=np.int64)
        if not rows.size:
            continue
        boundaries = np.flatnonzero(np.diff(rows[:, 0])) + 1
        for group in np.split(rows, boundaries):
            key = int(group[0, 0])
            for offset in by_hash[key]:
                local = np.column_stack((group[:, 1], np.rint((group[:, 2]-offset)/C.FP_OFFSET_BIN_MS).astype(np.int64)))
                absolute = np.column_stack((group[:, 1], np.rint((group[:, 2]-offset-start_ms)/C.FP_OFFSET_BIN_MS).astype(np.int64)))
                # Jeden głos na (hash, query_offset, line, bucket), jak zbiór w produkcji.
                local_parts.append(np.unique(local, axis=0))
                aligned_parts.append(np.unique(absolute, axis=0))
    def reduce(parts: list[NDArray[np.int64]]) -> dict[tuple[int, int], int]:
        if not parts:
            return {}
        pairs, votes = np.unique(np.concatenate(parts), axis=0, return_counts=True)
        return {(int(line), int(bucket)): int(count) for (line, bucket), count in zip(pairs, votes)}
    bins = reduce(local_parts)
    aligned = reduce(aligned_parts)
    counts: dict[int, int] = {}
    for (line, _), votes in bins.items():
        counts[line] = max(counts.get(line, 0), votes)
    winner = max(counts, key=lambda line: counts[line]) if counts else None
    durations = dict(conn.conn.execute('SELECT id,original_ms FROM lines'))
    accepted = accept(counts, len(set(query)), durations)
    return Window(start_ms=start_ms, size=len(set(query)),
                  accepted=accepted, raw_winner=winner,
                  expected_votes=counts.get(expected, 0) if expected is not None else 0,
                  winner_votes=counts.get(winner, 0) if winner is not None else 0,
                  counts=counts, aligned=aligned)



def accept(counts: dict[int, int], size: int, durations: dict[int, int | None]) -> int | None:
    ranked = sorted(counts.items(), key=lambda item: item[1], reverse=True)
    if not ranked or not size:
        return None
    line, votes = ranked[0]
    if line not in durations:
        return None
    duration = durations[line]
    threshold = (C.FP_SHORT_MIN_VOTES if duration is not None and
                 duration < C.FINGERPRINT_MIN_RELIABLE_CLIP_S*C.MS_PER_SECOND else C.FP_MIN_VOTES)
    runner = ranked[1][1] if len(ranked) > 1 else 0
    return line if (votes >= threshold and votes >= runner+C.FP_MIN_MARGIN
                    and votes/size >= C.FP_MIN_CONFIDENCE) else None


def evaluate(windows: list[Window], durations: dict[int, int | None]) -> dict[str, list[int | None]]:
    results = {'baseline': [window.accepted for window in windows]}
    for count in C.FP_TEMPORAL_EXPERIMENT_WINDOWS:
        for method in ('streak', 'sum', 'aligned'):
            output: list[int | None] = []
            for end in range(len(windows)):
                recent = windows[max(0, end-count+1):end+1]
                hit = None
                if len(recent) == count:
                    if method == 'streak':
                        hit = recent[-1].accepted if all(w.accepted == recent[-1].accepted for w in recent) else None
                    else:
                        size = sum(w.size for w in recent)
                        upper = sum(max((w.counts if method == 'sum' else w.aligned).values(), default=0)
                                    for w in recent)
                        # Żaden kandydat nie może przekroczyć sumy maksimów okien.
                        if not size or upper/size < C.FP_MIN_CONFIDENCE:
                            output.append(None)
                            continue
                        totals: Counter[int | tuple[int, int]] = Counter()
                        for window in recent:
                            totals.update(window.counts if method == 'sum' else window.aligned)
                        scores: dict[int, int] = {}
                        for key, votes in totals.items():
                            line = key if isinstance(key, int) else key[0]
                            scores[line] = max(scores.get(line, 0), votes)
                        hit = accept(scores, size, durations)
                output.append(hit)
            results[f'{method}_{count}'] = output
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resume', action='store_true', help='Pomiń kompletne wpisy zapisane przez ten eksperyment')
    args = parser.parse_args()
    db = Path('artifacts/lines_full.db')
    entries = [Entry.model_validate(entry) for entry in json.loads(
        Path('artifacts/ground_truth.json').read_text(encoding='utf-8'))]
    output_path = Path('artifacts/temporal_probe.json')
    reports: list[dict[str, object]] = json.loads(output_path.read_text(encoding='utf-8')) if args.resume and output_path.exists() else []
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True)) as conn, sf.SoundFile('rozgrywka.wav') as audio:
        conn.execute(f'PRAGMA cache_size=-{C.FP_TEMPORAL_EXPERIMENT_SQL_CACHE_KIB}')
        lookup = CachedLookup(conn)
        durations = dict(conn.execute('SELECT id,original_ms FROM lines'))
        step = C.LIVE_MATCH_INTERVAL_MS / C.MS_PER_SECOND
        radius = C.FP_TEMPORAL_EXPERIMENT_RADIUS_S
        for entry in [e for e in entries if e.line_id not in C.FP_TEMPORAL_EXPERIMENT_EXCLUDED_LINE_IDS] + [None]:
            if any(report['entry'] == (entry.model_dump() if entry else None) for report in reports):
                continue
            expected = entry.line_id if entry else None
            windows: list[Window] = []
            results: dict[str, list[int | None]] = {}
            diagnostics: list[dict[str, object]] = []
            noise: NDArray[np.float32] = np.random.default_rng(C.MEASUREMENT_SEED).normal(
                size=round(C.FP_TEMPORAL_EXPERIMENT_NOISE_S*C.FINGERPRINT_SAMPLE_RATE_HZ)).astype(np.float32)
            for index in range(round(2*radius/step)+1):
                start_s = entry.start_s-radius+index*step if entry else index*step
                if entry:
                    audio.seek(round(start_s*audio.samplerate))
                    samples = audio.read(round(C.LIVE_BUFFER_S*audio.samplerate), dtype='float32', always_2d=True).mean(axis=1)
                    samples = resample_window(samples, audio.samplerate)
                else:
                    start = round(start_s*C.FINGERPRINT_SAMPLE_RATE_HZ)
                    samples = noise[start:start+round(C.LIVE_BUFFER_S*C.FINGERPRINT_SAMPLE_RATE_HZ)]
                windows.append(collect(lookup, landmarks(samples), round(start_s*C.MS_PER_SECOND), expected))
                windows = windows[-max(C.FP_TEMPORAL_EXPERIMENT_WINDOWS):]
                for name, hits in evaluate(windows, durations).items():
                    results.setdefault(name, []).append(hits[-1])
                diagnostics.append(windows[-1].model_dump(exclude={'counts', 'aligned'}))
                print(f'line={expected} window={index+1}', flush=True)
                # Jak w validate_ground_truth: po potwierdzeniu trafienia dalsze
                # okna nie zmienią odpowiedzi. Negatywy zawsze przechodzą całość.
                if expected is not None and all(expected in hits for hits in results.values()):
                    break
            report = {'entry': entry.model_dump() if entry else None, 'hits': {name: expected in hits if expected is not None else sum(hit is not None for hit in hits)
                                              for name, hits in results.items()},
                      'outputs': results,
                      'windows': diagnostics}
            reports.append(report)
            print(json.dumps({'entry': report['entry'], 'hits': report['hits'] }), flush=True)
            output_path.write_text(json.dumps(reports, indent=2), encoding='utf-8')


if __name__ == '__main__':
    main()
