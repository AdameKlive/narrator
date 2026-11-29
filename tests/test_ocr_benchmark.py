"""Testy M7: pomiar na żywo (runtime/sources/ocr_benchmark.py)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from shared.db import connect
from studio.ocr_index.build_index import build_index
from runtime.sources.ocr import ScreenRegion
from runtime.sources.ocr_benchmark import benchmark
from tests.test_ocr import FakeCapture, FakeOcrEngine, insert_line


def test_benchmark_ends_on_time_without_any_hit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regresja: brak trafień przez cały czas trwania nie może zawiesić pomiaru w nieskończoność -
    events() nigdy nie oddaje sterowania między pustymi odczytami kolejki, więc timeout
    musi budzić source.stop() z zewnątrz (Timer), nie sprawdzać czasu wewnątrz pętli po hitach."""
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    conn = connect(tmp_path / "lines.db")
    insert_line(conn, source_text="Nigdy się nie pojawi na ekranie")
    conn.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    frame = np.zeros((4, 4, 3), dtype=np.uint8)
    capture = FakeCapture([frame])
    engine = FakeOcrEngine([""])  # pusty odczyt - nigdy nie ma dopasowania
    report = benchmark(db_path, ScreenRegion(x=0, y=0, width=4, height=4),
                       duration_s=0.2, capture=capture, engine=engine)

    assert report.hits == []
    assert report.wall_s < 5.0  # dawniej: zawieszało się bezterminowo
    assert capture.closed


def test_benchmark_reports_real_hit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import shared.constants as C
    monkeypatch.setattr(C, "OCR_CAPTURE_INTERVAL_MS", 1)

    conn = connect(tmp_path / "lines.db")
    line_id = insert_line(conn, source_text="Uwaga za tobą!", original_ms=1500, speaker="Marcus")
    conn.close()
    db_path = tmp_path / "lines.db"
    build_index(db_path)

    frames = [np.full((4, 4, 3), fill_value=i, dtype=np.uint8) for i in range(1, 4)]
    capture = FakeCapture(frames)
    engine = FakeOcrEngine(["Uwaga za tobą!"] * 3)
    report = benchmark(db_path, ScreenRegion(x=0, y=0, width=4, height=4),
                       duration_s=1.0, capture=capture, engine=engine)

    assert len(report.hits) == 1
    assert report.hits[0].line_id == line_id
    assert report.cpu_percent_one_core >= 0
