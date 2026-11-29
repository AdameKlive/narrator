"""Źródło A: WASAPI, kroczące okno i wspólny matcher M1."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import closing
import logging
from math import gcd
import time
from pathlib import Path
from queue import Empty, Full, Queue
import sqlite3
from threading import Event, Thread
from time import monotonic

import numpy as np
from numpy.typing import NDArray
from scipy.signal import resample_poly

from shared import constants as C
from shared.fingerprint import landmarks
from shared.fingerprint_index import FingerprintIndex
from shared.fingerprint_verifier import WaveformVerifier
from shared.models import LineHit
from runtime.sources.capture import AudioCapture, AudioFormat, WasapiCapture
from runtime.sources.feedback import FeedbackGuard


class LiveMatcher:
    """Bufor w natywnej częstotliwości; resampling całego okna bez szwów bloków."""
    def __init__(self, conn: sqlite3.Connection, fmt: AudioFormat, guard: FeedbackGuard,
                 clock: Callable[[], float] = monotonic,
                 *, index: FingerprintIndex | None = None,
                 verify_waveform: bool = False,
                 deduplicate: bool = False,
                 prefix_index: FingerprintIndex | None = None,
                 save_hits_dir: Path | None = None) -> None:
        self.conn, self.fmt, self.guard, self.clock = conn, fmt, guard, clock
        # Diagnostyka (user 2026-10-26, BL2: "takiej linii w ogóle nie było") - zapis
        # okna, które dało trafienie, żeby dało się odsłuchać, co Narrator usłyszał.
        self.save_hits_dir = save_hits_dir
        self.index = index if index is not None else FingerprintIndex(conn)
        if prefix_index is not None and not verify_waveform:
            raise ValueError('Indeks początków wymaga weryfikacji waveform')
        self.verifier = WaveformVerifier(conn, self.index, prefix_index) if verify_waveform else None
        window_s = C.FP_VERIFY_WINDOW_S if verify_waveform else C.LIVE_BUFFER_S
        self.capacity = round(window_s * fmt.sample_rate)
        self.step = round(C.LIVE_MATCH_INTERVAL_MS * fmt.sample_rate / C.MS_PER_SECOND)
        if self.step < 1:
            raise ValueError('Częstotliwość zbyt niska dla okna live')
        self.buffer = np.empty(0, dtype=np.float32)
        self.pending = 0
        self.generation = guard.state()[1]
        self.matches = 0
        self.deduplicate = deduplicate
        self._sample_count = 0
        self._onsets: dict[int, int] = {}

    def feed(self, frames: NDArray[np.float32]) -> list[LineHit]:
        if frames.ndim != 2 or frames.shape[1] != self.fmt.channels or not np.isfinite(frames).all():
            raise ValueError('Oczekiwano skończonych próbek: ramki x kanały')
        call_start = self._sample_count
        self._sample_count += len(frames)
        allowed, generation = self.guard.state()
        if not allowed or generation != self.generation:
            self.buffer = np.empty(0, dtype=np.float32)
            self.pending = 0
            self.generation = generation
            # Odrzuć także blok przecinający zmianę stanu odtwarzacza.
            return []
        mono = frames.mean(axis=1, dtype=np.float32)
        hits: list[LineHit] = []
        position = 0
        while position < mono.size:
            count = min(self.step - self.pending, mono.size - position)
            self.buffer = np.concatenate((self.buffer, mono[position:position + count]))[-self.capacity:]
            position += count
            self.pending += count
            if self.pending != self.step:
                continue
            self.pending = 0
            observed_at = self.clock()
            divisor = gcd(self.fmt.sample_rate, C.FINGERPRINT_SAMPLE_RATE_HZ)
            samples = resample_poly(self.buffer, C.FINGERPRINT_SAMPLE_RATE_HZ // divisor,
                                    self.fmt.sample_rate // divisor)
            samples = np.asarray(samples, dtype=np.float32)
            match = self.verifier.match(samples) if self.verifier else self.index.match(landmarks(samples))
            self.matches += 1
            if self.guard.state() != (True, generation):
                self.buffer = np.empty(0, dtype=np.float32)
                return []
            if match is not None:
                # Identyfikujemy odtworzenie po spójnym początku w osi audio.
                # Sam cooldown 3 s w arbitrze ponownie uruchamiałby długi monolog.
                onset = (call_start + position - len(self.buffer)
                         - round(match.offset_ms * self.fmt.sample_rate / C.MS_PER_SECOND))
                previous_onset = self._onsets.get(match.line_id)
                tolerance = round(C.LIVE_ONSET_TOLERANCE_MS * self.fmt.sample_rate / C.MS_PER_SECOND)
                if self.deduplicate and previous_onset is not None and abs(onset - previous_onset) <= tolerance:
                    continue
                self._onsets[match.line_id] = onset
                self._save_hit(samples, match)
                hits.append(LineHit(match.line_id, match.confidence, observed_at, 'fingerprint',
                                    match.original_duration_ms, match.speaker,
                                    original_elapsed_ms=max(0, match.offset_ms + round(
                                        len(self.buffer) * C.MS_PER_SECOND / self.fmt.sample_rate))))
        return hits

    def _save_hit(self, samples: NDArray[np.float32], match) -> None:
        logging.info('ODCISK linia=%s głosy=%s pewność=%.3f', match.line_id, match.votes, match.confidence)
        if self.save_hits_dir is None:
            return
        import soundfile as sf
        self.save_hits_dir.mkdir(parents=True, exist_ok=True)
        name = (f"{time.strftime('%Y%m%d_%H%M%S')}_linia{match.line_id}_glosy{match.votes}"
                f"_pewnosc{match.confidence:.3f}.wav")
        sf.write(self.save_hits_dir / name, samples, C.FINGERPRINT_SAMPLE_RATE_HZ)


class FingerprintSource:
    name = 'fingerprint'

    def __init__(self, priority: int, db_path: str, *, capture: AudioCapture | None = None,
                 guard: FeedbackGuard | None = None,
                 clock: Callable[[], float] = monotonic,
                 verify_waveform: bool = False,
                 prefix_index_path: Path | None = None,
                 save_hits_dir: Path | None = None) -> None:
        self.priority, self.db_path = priority, db_path
        self.save_hits_dir = save_hits_dir
        self.guard = guard or FeedbackGuard(clock=clock)
        self.verify_waveform = verify_waveform
        if prefix_index_path is not None and not verify_waveform:
            raise ValueError('Indeks początków wymaga weryfikacji waveform')
        self.prefix_index_path = prefix_index_path
        self._prefix_index: FingerprintIndex | None = None
        self.capture = capture or WasapiCapture(self.guard)
        self.clock = clock
        self._stop = Event()
        self._done = Event()
        self._thread: Thread | None = None
        self._events: Queue[LineHit] = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        self._error: BaseException | None = None
        self._index: FingerprintIndex | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        # Nie twórz przypadkiem pustej bazy przy literówce w ścieżce.
        with closing(sqlite3.connect(Path(self.db_path).resolve().as_uri() + '?mode=ro', uri=True)) as conn:
            conn.execute('SELECT hash,line_id,offset_ms FROM fingerprints LIMIT 0')
            conn.execute('SELECT id,original_ms,speaker FROM lines LIMIT 0')
            # Ładowanie MUSI poprzedzać capture.start(), inaczej pełna kolejka
            # WASAPI może przepełnić się jeszcze przed pierwszym feed().
            self._index = FingerprintIndex.for_database(conn, Path(self.db_path))
            self._prefix_index = (FingerprintIndex.load(self.prefix_index_path, Path(self.db_path), conn,
                                                       kind=FingerprintIndex.prefix_kind())
                                  if self.prefix_index_path is not None else None)
        self._stop.clear()
        self._done.clear()
        self._error = None
        self._events = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        try:
            fmt = self.capture.start()
            self._thread = Thread(target=self._run, args=(fmt,), daemon=True)
            self._thread.start()
        except BaseException:
            self._thread = None
            self.capture.stop()
            raise

    def _run(self, fmt: AudioFormat) -> None:
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(Path(self.db_path).resolve().as_uri() + '?mode=ro', uri=True)
            matcher = LiveMatcher(conn, fmt, self.guard, self.clock, index=self._index,
                                  verify_waveform=self.verify_waveform, deduplicate=True,
                                  prefix_index=self._prefix_index, save_hits_dir=self.save_hits_dir)
            while not self._stop.is_set():
                frames = self.capture.read()
                if frames is None:
                    continue
                for hit in matcher.feed(frames):
                    if self._stop.is_set():
                        break
                    try:
                        self._events.put_nowait(hit)
                    except Full:
                        raise RuntimeError('Odbiorca nie nadąża z odbiorem LineHit') from None
        except EOFError:
            pass
        except BaseException as exc:
            self._error = exc
        finally:
            if conn is not None:
                conn.close()
            try:
                self.capture.stop()
            except BaseException as exc:
                self._error = self._error or exc
            self._done.set()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(C.LIVE_STOP_TIMEOUT_S)
            if self._thread.is_alive():
                raise RuntimeError('Adapter AudioCapture nie zakończył read() w terminie')
            self._thread = None
            self._index = None
            self._prefix_index = None

    def events(self) -> Iterator[LineHit]:
        if self._thread is None:
            return
        while not self._done.is_set() or not self._events.empty():
            try:
                yield self._events.get(timeout=C.LIVE_POLL_S)
            except Empty:
                continue
        if self._error is not None:
            raise self._error
