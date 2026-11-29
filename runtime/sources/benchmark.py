"""Pomiar M2: syntetyczny bufor, WAV w tempie rzeczywistym lub WASAPI."""
from __future__ import annotations

import argparse
from pathlib import Path
import sqlite3
from time import monotonic, perf_counter, process_time, sleep

import numpy as np
from pydantic import BaseModel, Field, TypeAdapter, model_validator
import soundfile as sf

from shared import constants as C
from runtime.sources.capture import AudioFormat, WasapiCapture
from runtime.sources.feedback import FeedbackGuard
from runtime.sources.fingerprint import LiveMatcher
from shared.models import LineHit
from shared.fingerprint_index import FingerprintIndex


class ExpectedLine(BaseModel):
    line_id: int
    start_s: float = Field(ge=0)
    end_s: float = Field(gt=0)

    @model_validator(mode='after')
    def ordered(self) -> ExpectedLine:
        if self.end_s <= self.start_s:
            raise ValueError('Koniec musi byc pozniejszy od poczatku')
        return self


def detection_latencies(hits: list[LineHit], expected: list[ExpectedLine]) -> list[float | None]:
    """Pierwsza poprawna detekcja podczas kwestii; None oznacza brak trafienia."""
    return [min(((hit.detected_at - line.start_s) * C.MS_PER_SECOND
                 for hit in hits if hit.line_id == line.line_id
                 and line.start_s <= hit.detected_at <= line.end_s), default=None)
            for line in expected]


class BenchmarkReport(BaseModel):
    mode: str
    wall_s: float = Field(ge=0)
    audio_s: float = Field(ge=0)
    cpu_percent_one_core: float = Field(ge=0)
    processing_p95_ms: float = Field(ge=0)
    processing_max_ms: float = Field(ge=0)
    hits: list[LineHit]
    detection_latency_ms: list[float | None] | None = None
    # detected_at jest tu czasem od startu pomiaru, do porównania z ground truth.
    timestamp_origin: str = 'seconds_since_benchmark_start'


def benchmark(db_path: Path, *, duration_s: float = C.BENCHMARK_DURATION_S,
              wav: Path | None = None, live: bool = False,
              verify_waveform: bool = False,
              prefix_index_path: Path | None = None) -> BenchmarkReport:
    if duration_s <= 0 or (wav is not None and live):
        raise ValueError('Wymagany dodatni czas i tylko jedno źródło')
    if prefix_index_path is not None and not verify_waveform:
        raise ValueError('Indeks początków wymaga weryfikacji waveform')
    guard = FeedbackGuard()
    capture = WasapiCapture(guard) if live else None
    audio: sf.SoundFile | None = None
    conn = sqlite3.connect(db_path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        index = FingerprintIndex.for_database(conn, db_path)
        prefix_index = (FingerprintIndex.load(prefix_index_path, db_path, conn, kind=FingerprintIndex.prefix_kind())
                        if prefix_index_path is not None else None)
        if capture is not None:
            fmt = capture.start()
        elif wav is not None:
            audio = sf.SoundFile(wav)
            fmt = AudioFormat(sample_rate=audio.samplerate, channels=audio.channels)
        else:
            fmt = AudioFormat(sample_rate=C.FINGERPRINT_SAMPLE_RATE_HZ, channels=C.FINGERPRINT_CHANNELS)
        started = monotonic()
        cpu_start = process_time()
        matcher = LiveMatcher(conn, fmt, guard, clock=lambda: monotonic() - started, index=index,
                              verify_waveform=verify_waveform, prefix_index=prefix_index)
        block_size = round(fmt.sample_rate * C.LIVE_CAPTURE_BLOCK_MS / C.MS_PER_SECOND)
        rng = np.random.default_rng(C.MEASUREMENT_SEED)
        costs: list[float] = []
        hits: list[LineHit] = []
        frames = 0
        while monotonic() - started < duration_s:
            if capture is not None:
                block = capture.read()
                if block is None:
                    continue
            elif audio is not None:
                block = audio.read(block_size, dtype='float32', always_2d=True)
                if not block.size:
                    break
            else:
                block = rng.normal(size=(block_size, fmt.channels)).astype(np.float32)
            frames += len(block)
            if capture is None:
                sleep(max(0.0, started + frames / fmt.sample_rate - monotonic()))
            # monotonic() can have a 15.625 ms resolution on Windows.
            before = perf_counter()
            previous = matcher.matches
            hits.extend(matcher.feed(block))
            if matcher.matches != previous:
                costs.append((perf_counter() - before) * C.MS_PER_SECOND)
        wall = monotonic() - started
        cpu = process_time() - cpu_start
        return BenchmarkReport(mode='wasapi' if live else 'wav' if wav else 'synthetic',
                               wall_s=wall, audio_s=frames / fmt.sample_rate,
                               cpu_percent_one_core=cpu / wall * C.PERCENT_SCALE,
                               processing_p95_ms=float(np.percentile(costs, C.BENCHMARK_P95)) if costs else 0,
                               processing_max_ms=max(costs, default=0), hits=hits)
    finally:
        conn.close()
        if audio is not None:
            audio.close()
        if capture is not None:
            capture.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--duration', type=float, default=C.BENCHMARK_DURATION_S)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--wav', type=Path)
    group.add_argument('--live', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--ground-truth', type=Path)
    parser.add_argument('--verify-waveform', action='store_true', help='Eksperymentalna weryfikacja; wymaga oryginalnych voice_ref')
    parser.add_argument('--prefix-index', type=Path, help='Dodatkowy indeks czystych początków; wymaga --verify-waveform')
    args = parser.parse_args()
    report = benchmark(args.db, duration_s=args.duration, wav=args.wav, live=args.live,
                       verify_waveform=args.verify_waveform, prefix_index_path=args.prefix_index)
    if args.ground_truth:
        expected = TypeAdapter(list[ExpectedLine]).validate_json(args.ground_truth.read_text(encoding='utf-8'))
        report.detection_latency_ms = detection_latencies(report.hits, expected)
    result = report.model_dump_json(indent=2)
    if args.output:
        args.output.write_text(result, encoding='utf-8')
    print(result)


if __name__ == '__main__':
    main()
