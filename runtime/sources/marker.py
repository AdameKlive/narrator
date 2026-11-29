"""Źródło "znacznik z moda": numer kwestii odczytany wprost z dźwięku gry (shared/marker.py)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
import logging
from pathlib import Path
import sqlite3
from queue import Empty, Full, Queue
from threading import Event, Thread
from time import monotonic

import numpy as np

from runtime.sources.capture import AudioCapture, WasapiCapture
from runtime.sources.feedback import FeedbackGuard
from shared import constants as C
from shared.marker import MarkerDetector
from shared.models import LineHit


class MarkerSource:
    name = "marker"

    def __init__(self, priority: int, db_path: str, guard: FeedbackGuard, *,
                 capture: AudioCapture | None = None, clock=monotonic) -> None:
        self.priority = priority
        self.db_path = db_path
        self.capture = capture or WasapiCapture(guard)
        self.clock = clock
        self._stop = Event()
        self._done = Event()
        self._thread: Thread | None = None
        self._events: Queue[LineHit] = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        self._error: BaseException | None = None

    def start(self) -> None:
        if self._thread is not None:
            return
        fmt = self.capture.start()
        self._stop.clear()
        self._done.clear()
        self._error = None
        self._thread = Thread(target=self._run, args=(fmt.sample_rate,), daemon=True)
        self._thread.start()

    def _run(self, rate: int) -> None:
        try:
            uri = Path(self.db_path).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as conn:
                lines = {line_id: (ms, speaker) for line_id, ms, speaker in
                         conn.execute("SELECT id, original_ms, speaker FROM lines")}
            detector = MarkerDetector(rate)
            while not self._stop.is_set():
                frames = self.capture.read()
                if frames is None:
                    continue
                for line_id in detector.feed(np.asarray(frames.mean(axis=1), dtype=np.float32)):
                    if line_id not in lines:
                        logging.warning("ZNACZNIK z nieznanym numerem %s - mod z innej paczki?", line_id)
                        continue
                    logging.info("ZNACZNIK linia=%s", line_id)
                    ms, speaker = lines[line_id]
                    try:
                        self._events.put_nowait(LineHit(line_id, 1.0, self.clock(), self.name, ms, speaker))
                    except Full:
                        raise RuntimeError("Odbiorca nie nadąża z odbiorem LineHit") from None
        except EOFError:
            pass
        except BaseException as exc:
            self._error = exc
        finally:
            self._done.set()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(C.LIVE_STOP_TIMEOUT_S)
            if self._thread.is_alive():
                raise RuntimeError("MarkerSource nie zakończył pracy w terminie")
            self._thread = None
        self.capture.stop()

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
