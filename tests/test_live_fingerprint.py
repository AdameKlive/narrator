from pathlib import Path
import sqlite3

import numpy as np
import pytest

from shared import constants as C
from shared.db import connect
from shared.fingerprint import landmarks
from runtime.sources.capture import AudioFormat
from runtime.sources.feedback import FeedbackConfig, FeedbackGuard
from runtime.sources.fingerprint import FingerprintSource, LiveMatcher
from runtime.sources.benchmark import benchmark


@pytest.fixture
def indexed(tmp_path: Path) -> tuple[Path, np.ndarray]:
    samples = np.random.default_rng(C.MEASUREMENT_SEED).normal(
        size=C.FINGERPRINT_SAMPLE_RATE_HZ * 2).astype(np.float32)
    path = tmp_path / 'lines.db'
    conn = connect(path)
    conn.execute("INSERT INTO lines(id,source_text,normalized,original_ms,speaker) VALUES(1,'x','x',2345,'A')")
    conn.executemany('INSERT INTO fingerprints VALUES(?,1,?)', landmarks(samples))
    conn.commit()
    conn.close()
    return path, samples[:, None]


def test_window_cadence_and_metadata(indexed: tuple[Path, np.ndarray]) -> None:
    path, samples = indexed
    with sqlite3.connect(path) as conn:
        matcher = LiveMatcher(conn, AudioFormat(sample_rate=16000, channels=1), FeedbackGuard(), lambda: 7.0)
        assert matcher.feed(samples[:1599]) == []
        assert matcher.matches == 0
        hits = matcher.feed(samples[1599:])
        assert matcher.matches == 20
        assert matcher.buffer.size == 24000
        np.testing.assert_allclose(matcher.buffer, samples[-24000:, 0])
        assert hits and all(h.original_duration_ms == 2345 and h.speaker == 'A' and h.detected_at == 7 for h in hits)


def test_guard_routes_and_nested_playback() -> None:
    now = [0.0]
    guard = FeedbackGuard(FeedbackConfig(narrator_device_index=2), lambda: now[0])
    assert guard.select_output(1, {1, 2}) == 2
    guard.playback_started()
    assert not guard.state()[0]  # Konfiguracja bez potwierdzenia nie wyłącza bramki.
    guard.confirm_output(2)
    assert guard.state()[0]
    guard.playback_stopped()
    assert guard.select_output(1, {1}) == 1
    guard.confirm_output(1)
    guard.playback_started()
    guard.playback_started()
    guard.playback_stopped()
    now[0] = 1
    assert not guard.state()[0]
    guard.playback_stopped()
    assert not guard.state()[0]
    now[0] += C.FEEDBACK_TAIL_S
    assert guard.state()[0]


def test_gate_discards_stale_audio(indexed: tuple[Path, np.ndarray]) -> None:
    path, samples = indexed
    now = [0.0]
    guard = FeedbackGuard(clock=lambda: now[0])
    with sqlite3.connect(path) as conn:
        matcher = LiveMatcher(conn, AudioFormat(sample_rate=16000, channels=1), guard)
        matcher.feed(samples[:1600])
        with guard.playback():
            assert matcher.feed(samples[:1600]) == []
            assert matcher.buffer.size == 0
        now[0] = 1
        assert matcher.feed(samples[:1600]) == []
        assert matcher.buffer.size == 0
        matcher.feed(samples[:1600])
        with guard.playback():
            pass
        now[0] = 2
        assert matcher.feed(samples[:1600]) == []
        assert matcher.buffer.size == 0


class FakeCapture:
    def __init__(self, samples: np.ndarray, error: bool = False) -> None:
        self.samples, self.error = samples, error
        self.closed = False
        self.sent = False

    def start(self) -> AudioFormat:
        self.sent = self.closed = False
        return AudioFormat(sample_rate=16000, channels=1)

    def read(self) -> np.ndarray | None:
        if self.error:
            raise RuntimeError('capture failed')
        if self.sent:
            raise EOFError
        self.sent = True
        return self.samples

    def stop(self) -> None:
        self.closed = True


def test_source_lifecycle(indexed: tuple[Path, np.ndarray]) -> None:
    path, samples = indexed
    capture = FakeCapture(samples)
    source = FingerprintSource(1, str(path), capture=capture)
    assert list(source.events()) == []
    source.stop()
    for _ in range(2):
        source.start()
        source.start()
        assert list(source.events())
        source.stop()
        assert capture.closed


def test_capture_error_propagates(indexed: tuple[Path, np.ndarray]) -> None:
    path, samples = indexed
    capture = FakeCapture(samples, error=True)
    source = FingerprintSource(1, str(path), capture=capture)
    source.start()
    with pytest.raises(RuntimeError, match='capture failed'):
        list(source.events())
    source.stop()
    assert capture.closed


def test_synthetic_benchmark(indexed: tuple[Path, np.ndarray], monkeypatch: pytest.MonkeyPatch) -> None:
    # Model a scheduling clock that does not tick during short processing calls.
    # Processing costs must use an independent, high-resolution timer.
    now = [0.0]

    def advance(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr('runtime.sources.benchmark.monotonic', lambda: now[0])
    monkeypatch.setattr('runtime.sources.benchmark.sleep', advance)
    # Po przyspieszeniu matcher mieści się poniżej rozdzielczości Windows
    # process_time; sprawdzamy obliczenie CPU na kontrolowanym zegarze.
    cpu_ticks = iter((0.0, 0.01))
    monkeypatch.setattr('runtime.sources.benchmark.process_time', lambda: next(cpu_ticks))
    report = benchmark(indexed[0], duration_s=0.3)
    assert report.mode == 'synthetic' and report.audio_s > 0
    assert report.processing_max_ms >= report.processing_p95_ms > 0
    assert report.cpu_percent_one_core > 0


def test_resampling_stereo_partition_invariance(indexed: tuple[Path, np.ndarray]) -> None:
    from scipy.signal import resample_poly

    path, samples = indexed
    native = np.repeat(resample_poly(samples[:, 0], 3, 1)[:, None], 2, axis=1).astype(np.float32)
    with sqlite3.connect(path) as conn:
        fmt = AudioFormat(sample_rate=48000, channels=2)
        whole = LiveMatcher(conn, fmt, FeedbackGuard(), lambda: 1.0)
        split = LiveMatcher(conn, fmt, FeedbackGuard(), lambda: 1.0)
        expected = whole.feed(native)
        actual = []
        for offset in range(0, len(native), 997):
            actual.extend(split.feed(native[offset:offset + 997]))
        assert actual == expected and actual
        np.testing.assert_array_equal(split.buffer, whole.buffer)


def test_idle_stop_and_missing_db(indexed: tuple[Path, np.ndarray], tmp_path: Path) -> None:
    from time import sleep

    class IdleCapture(FakeCapture):
        def read(self) -> np.ndarray | None:
            sleep(C.LIVE_POLL_S)
            return None

    path, samples = indexed
    capture = IdleCapture(samples)
    source = FingerprintSource(1, str(path), capture=capture)
    source.start()
    source.stop()
    assert capture.closed and not list(source.events())
    missing = tmp_path / 'missing.db'
    with pytest.raises(sqlite3.OperationalError):
        FingerprintSource(1, str(missing), capture=capture).start()
    assert not missing.exists()


def test_invalid_audio(indexed: tuple[Path, np.ndarray]) -> None:
    with sqlite3.connect(indexed[0]) as conn:
        matcher = LiveMatcher(conn, AudioFormat(sample_rate=16000, channels=1), FeedbackGuard())
        with pytest.raises(ValueError):
            matcher.feed(np.array([[float('nan')]], dtype=np.float32))


def test_detection_latencies() -> None:
    from runtime.sources.benchmark import ExpectedLine, detection_latencies
    from shared.models import LineHit

    hits = [LineHit(1, 1, 1.2, 'fingerprint', 1000, None),
            LineHit(1, 1, 1.4, 'fingerprint', 1000, None)]
    expected = [ExpectedLine(line_id=1, start_s=1, end_s=2),
                ExpectedLine(line_id=2, start_s=3, end_s=4)]
    result = detection_latencies(hits, expected)
    assert result[0] == pytest.approx(200) and result[1] is None
    with pytest.raises(ValueError):
        ExpectedLine(line_id=1, start_s=2, end_s=1)


def test_onset_dedup_keeps_new_playback_of_same_asset(indexed: tuple[Path, np.ndarray]) -> None:
    path, samples = indexed
    # Dwa odtworzenia tego samego nagrania, przedzielone ciszą.
    stream = np.concatenate((samples, np.zeros((16000, 1), dtype=np.float32), samples))
    with sqlite3.connect(path) as conn:
        matcher = LiveMatcher(conn, AudioFormat(sample_rate=16000, channels=1),
                              FeedbackGuard(), deduplicate=True)
        hits = matcher.feed(stream)
    assert [hit.line_id for hit in hits] == [1, 1]


def test_invalid_prefix_rejected_before_capture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_capture(*args: object, **kwargs: object) -> None:
        pytest.fail('Nieprawidłowe opcje nie mogą inicjalizować capture')

    monkeypatch.setattr('runtime.sources.benchmark.WasapiCapture', unexpected_capture)
    with pytest.raises(ValueError, match='waveform'):
        benchmark(tmp_path / 'missing.db', live=True, prefix_index_path=tmp_path / 'prefix.npz')


def test_long_monologue_emits_once_across_cooldown(tmp_path: Path) -> None:
    # Sześć sekund przekracza cooldown arbitra; kolejne okna nie restartują lektora.
    samples = np.random.default_rng(C.MEASUREMENT_SEED).normal(
        size=C.FINGERPRINT_SAMPLE_RATE_HZ * 6).astype(np.float32)
    with connect(tmp_path / 'long.db') as conn:
        conn.execute("INSERT INTO lines(id,source_text,normalized,original_ms) VALUES(1,'x','x',6000)")
        conn.executemany('INSERT INTO fingerprints VALUES(?,1,?)', landmarks(samples))
        matcher = LiveMatcher(conn, AudioFormat(sample_rate=16000, channels=1),
                              FeedbackGuard(), deduplicate=True)
        hits = []
        for start in range(0, len(samples), 320):
            hits.extend(matcher.feed(samples[start:start+320, None]))
        assert matcher.matches == 60
        assert [hit.line_id for hit in hits] == [1]


def test_fingerprint_reports_elapsed_at_window_end(indexed: tuple[Path, np.ndarray]) -> None:
    path, samples = indexed
    with sqlite3.connect(path) as conn:
        matcher = LiveMatcher(conn, AudioFormat(sample_rate=16000, channels=1),
                              FeedbackGuard(), lambda: 10.0)
        hits = matcher.feed(samples)
        assert hits
        assert hits[-1].original_elapsed_ms is not None
        assert hits[-1].original_elapsed_ms == pytest.approx(2000, abs=C.FP_OFFSET_BIN_MS)
