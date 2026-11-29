"""Przyczynowy replay pełnego WAV przez LiveMatcher; bez oczekiwania na zegar.

Timestamp oznacza koniec dostępnego audio, nie latencję urządzenia. Propozycje
wyrównania są raportowane jako niezweryfikowane ręcznie. Nieoznaczone trafienia
nie są automatycznie fałszywe, ponieważ etykiety nie pokrywają całego nagrania.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from time import perf_counter, process_time

import numpy as np
import soundfile as sf

from shared import constants as C
from shared.fingerprint_index import FingerprintIndex
from runtime.sources.capture import AudioFormat
from runtime.sources.feedback import FeedbackGuard
from runtime.sources.fingerprint import LiveMatcher


def replay(db: Path, recording: Path, alignment: Path | None = None,
           verify_waveform: bool = False, prefix_index_path: Path | None = None,
           deduplicate: bool = False) -> dict[str, object]:
    if prefix_index_path is not None and not verify_waveform:
        raise ValueError('Indeks początków wymaga weryfikacji waveform')
    started = perf_counter()
    with closing(sqlite3.connect(db.resolve().as_uri() + '?mode=ro', uri=True)) as conn, sf.SoundFile(recording) as audio:
        index = FingerprintIndex.for_database(conn, db)
        prefix_index = (FingerprintIndex.load(prefix_index_path, db, conn, kind=FingerprintIndex.prefix_kind())
                        if prefix_index_path is not None else None)
        load_s = perf_counter() - started
        position = 0
        matcher = LiveMatcher(conn, AudioFormat(sample_rate=audio.samplerate, channels=audio.channels),
                              FeedbackGuard(), clock=lambda: position / audio.samplerate, index=index,
                              verify_waveform=verify_waveform, prefix_index=prefix_index,
                              deduplicate=deduplicate)
        block_size = round(audio.samplerate * C.LIVE_CAPTURE_BLOCK_MS / C.MS_PER_SECOND)
        costs: list[float] = []
        hits: list[dict[str, object]] = []
        started, cpu_started = perf_counter(), process_time()
        checkpoint = 0
        while True:
            frames = audio.read(block_size, dtype='float32', always_2d=True)
            if not len(frames):
                break
            position += len(frames)
            before, previous = perf_counter(), matcher.matches
            emitted = matcher.feed(frames)
            if matcher.matches != previous:
                costs.append((perf_counter() - before) * C.MS_PER_SECOND)
            hits.extend(vars(hit) for hit in emitted)
            seconds = position / audio.samplerate
            if seconds >= checkpoint + C.REPLAY_PROGRESS_S:
                checkpoint = seconds
                print(f'audio={seconds:.1f}s wall={perf_counter()-started:.1f}s hits={len(hits)}', flush=True)
        wall, cpu = perf_counter() - started, process_time() - cpu_started
        duration = position / audio.samplerate
    comparisons: list[dict[str, object]] = []
    if alignment is not None:
        aligned = json.loads(alignment.read_text(encoding='utf-8'))
        for row in aligned['entries']:
            proposal = row['proposal']
            times = ([float(hit['detected_at']) for hit in hits if
                      hit['line_id'] == proposal['line_id'] and
                      proposal['start_s'] <= float(hit['detected_at']) <= proposal['end_s']]
                     if proposal else [])
            comparisons.append({'original': row['original'], 'proposal': proposal,
                                'latency_ms': (min(times)-proposal['start_s'])*C.MS_PER_SECOND if times else None})
    return {'recording': str(recording.resolve()), 'window_s': C.FP_VERIFY_WINDOW_S if verify_waveform else C.LIVE_BUFFER_S,
            'verify_waveform': verify_waveform,
            'prefix_index': str(prefix_index_path) if prefix_index_path else None,
            'deduplicate': deduplicate,
            'manual_ground_truth': False, 'timestamp_origin': 'available_audio_end',
            'index_load_s': load_s, 'index_bytes': index.nbytes + (prefix_index.nbytes if prefix_index else 0), 'audio_s': duration,
            'wall_s': wall, 'cpu_s': cpu, 'real_time_factor': wall/duration if duration else 0.0,
            'processing_p50_ms': float(np.percentile(costs, C.PERCENT_SCALE / 2)) if costs else 0.0,
            'processing_p95_ms': float(np.percentile(costs, C.BENCHMARK_P95)) if costs else 0.0,
            'processing_max_ms': max(costs, default=0.0), 'comparisons': comparisons, 'hits': hits}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--recording', type=Path, required=True)
    parser.add_argument('--alignment', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--verify-waveform', action='store_true')
    parser.add_argument('--prefix-index', type=Path)
    parser.add_argument('--deduplicate', action='store_true', help='Zdarzenia raz na odtworzenie, jak FingerprintSource; domyślnie surowe okna do diagnostyki')
    parser.add_argument('--window-ms', type=int, help='Wyłącznie eksperyment długości okna; nie zmienia zapisanej konfiguracji')
    args = parser.parse_args()
    if args.window_ms is not None:
        if args.verify_waveform:
            raise ValueError('--window-ms i --verify-waveform są osobnymi eksperymentami')
        if args.window_ms <= 0:
            raise ValueError('Długość okna musi być dodatnia')
        C.LIVE_BUFFER_S = args.window_ms / C.MS_PER_SECOND
    protected = ([args.db, args.recording] + ([args.alignment] if args.alignment else [])
                 + ([args.prefix_index] if args.prefix_index else []))
    if args.output.resolve() in [path.resolve() for path in protected]:
        raise ValueError('Raport nie może nadpisać wejścia')
    result = replay(args.db, args.recording, args.alignment, args.verify_waveform,
                    args.prefix_index, args.deduplicate)
    args.output.write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key not in ('hits', 'comparisons')}))


if __name__ == '__main__':
    main()
