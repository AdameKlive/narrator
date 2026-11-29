"""Pomiar M7 na żywo - lustrzane odbicie runtime/sources/benchmark.py dla źródła D (OCR).

Mierzy CPU i trafienia OcrSource na prawdziwym ekranie gry (mss + RapidOCR),
żeby dało się porównać wprost ze źródłem A (odcisk akustyczny) na tej samej
sesji rozgrywki - patrz docs/M1_LIVE_VALIDATION.md, sekcja o GameReaderAPP.
"""
from __future__ import annotations

import argparse
from pathlib import Path
from threading import Timer
from time import monotonic, process_time

from pydantic import BaseModel, Field, TypeAdapter

from shared import constants as C
from shared.models import LineHit
from runtime.sources.benchmark import ExpectedLine, detection_latencies
from runtime.sources.ocr import OcrEngine, OcrSource, ScreenCapture, ScreenRegion


class OcrBenchmarkReport(BaseModel):
    wall_s: float = Field(ge=0)
    cpu_percent_one_core: float = Field(ge=0)
    hits: list[LineHit]
    detection_latency_ms: list[float | None] | None = None
    timestamp_origin: str = "seconds_since_benchmark_start"


def benchmark(db_path: Path, region: ScreenRegion, *, duration_s: float,
              capture: ScreenCapture | None = None, engine: OcrEngine | None = None) -> OcrBenchmarkReport:
    if duration_s <= 0:
        raise ValueError("Wymagany dodatni czas trwania")
    started = monotonic()
    source = OcrSource(C.M3_SOURCE_PRIORITY, str(db_path), region, capture=capture, engine=engine,
                       clock=lambda: monotonic() - started)
    cpu_start = process_time()
    source.start()
    # Zatrzymanie budzikiem, nie wewnątrz pętli po zdarzeniach - inaczej pusty
    # okres bez trafień (typowy na starcie/pustym regionie) blokuje w nieskończoność,
    # bo events() nigdy nie oddaje sterowania między pustymi odczytami kolejki.
    timer = Timer(duration_s, source.stop)
    timer.start()
    hits: list[LineHit] = [hit for hit in source.events()]
    timer.cancel()
    wall = monotonic() - started
    cpu = process_time() - cpu_start
    return OcrBenchmarkReport(wall_s=wall, cpu_percent_one_core=cpu / wall * C.PERCENT_SCALE, hits=hits)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--duration", type=float, default=C.BENCHMARK_DURATION_S)
    parser.add_argument("--x", type=int, required=True)
    parser.add_argument("--y", type=int, required=True)
    parser.add_argument("--width", type=int, required=True)
    parser.add_argument("--height", type=int, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--ground-truth", type=Path)
    args = parser.parse_args()
    region = ScreenRegion(x=args.x, y=args.y, width=args.width, height=args.height)
    report = benchmark(args.db, region, duration_s=args.duration)
    if args.ground_truth:
        expected = TypeAdapter(list[ExpectedLine]).validate_json(args.ground_truth.read_text(encoding="utf-8"))
        report.detection_latency_ms = detection_latencies(report.hits, expected)
    result = report.model_dump_json(indent=2)
    if args.output:
        args.output.write_text(result, encoding="utf-8")
    print(result)


if __name__ == "__main__":
    main()
