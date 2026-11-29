"""Arbiter dowolnych SyncSource: małe okno zbierania, priorytet, pewność, dedup."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from queue import Empty, Queue, Full
from threading import Event, Thread, current_thread
from time import monotonic

from runtime.errors import CleanupError
from shared import constants as C
from shared.models import LineHit
from runtime.sources.base import SyncSource


class Arbiter:
    def __init__(self, sources: list[SyncSource], on_line: Callable[[LineHit], None], *,
                 clock: Callable[[], float] = monotonic) -> None:
        if len({s.name for s in sources}) != len(sources):
            raise ValueError('Nazwy źródeł muszą być unikalne')
        self.sources = list(sources)
        self.on_line, self.clock = on_line, clock
        self._last: dict[int, float] = {}
        self._queue: Queue[tuple[int, LineHit]] = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        self._stop = Event()
        self._threads: list[Thread] = []
        self._dispatcher: Thread | None = None
        self._done: list[Event] = []
        self.error: Exception | None = None

    def resolve(self, candidates: Iterable[tuple[int, LineHit]]) -> LineHit | None:
        """Jedno wywołanie = jedno okno; priority pochodzi od źródła, nie LineHit."""
        now = self.clock()
        self._last = {line: at for line, at in self._last.items()
                      if now-at < C.LINE_DEDUP_WINDOW_S}
        eligible = [(priority, hit) for priority, hit in candidates
                    if hit.line_id not in self._last]
        if not eligible:
            return None
        _, hit = max(eligible, key=lambda item: (item[0], item[1].confidence,
                                                item[1].detected_at))
        self._last[hit.line_id] = now
        return hit

    def start(self) -> None:
        if self._dispatcher is not None:
            return
        self._stop.clear()
        self._last.clear()
        self.error = None
        self._queue = Queue(C.LIVE_EVENT_QUEUE_SIZE)
        self._done = [Event() for _ in self.sources]
        started: list[SyncSource] = []
        try:
            for source in self.sources:
                started.append(source)
                source.start()
            self._threads = [Thread(target=self._read, args=(s, done), daemon=True)
                             for s, done in zip(self.sources, self._done)]
            for thread in self._threads:
                thread.start()
            self._dispatcher = Thread(target=self._dispatch, daemon=True)
            self._dispatcher.start()
        except Exception as original:
            self._stop.set()
            errors: list[Exception] = [original]
            for source in reversed(started):
                try:
                    source.stop()
                except Exception as exc:
                    errors.append(exc)
            for thread in self._threads:
                thread.join(C.LIVE_STOP_TIMEOUT_S)
                if thread.is_alive():
                    errors.append(TimeoutError('Źródło nie zakończyło pracy po błędzie startu'))
            if len(errors) > 1:
                raise CleanupError('Start arbitra i sprzątanie nie powiodły się', errors)
            self._threads.clear()
            raise

    def _read(self, source: SyncSource, done: Event) -> None:
        try:
            for hit in source.events():
                if self._stop.is_set():
                    break
                try:
                    self._queue.put_nowait((source.priority, hit))
                except Full:
                    raise RuntimeError('Przepełnienie kolejki arbitra') from None
        except Exception as exc:
            self.error = exc
            self._stop.set()
        finally:
            done.set()

    def _dispatch(self) -> None:
        try:
            while not self._stop.is_set():
                try:
                    first = self._queue.get(timeout=C.LIVE_POLL_S)
                except Empty:
                    if all(done.is_set() for done in self._done):
                        return
                    continue
                candidates = [first]
                deadline = monotonic()+C.ARBITER_SIMULTANEOUS_S
                while not self._stop.is_set():
                    remaining = deadline-monotonic()
                    if remaining <= 0:
                        break
                    try:
                        candidates.append(self._queue.get(timeout=remaining))
                    except Empty:
                        break
                if not self._stop.is_set():
                    hit = self.resolve(candidates)
                    if hit is not None:
                        self.on_line(hit)
        except Exception as exc:
            self.error = exc
            self._stop.set()

    def wait(self, timeout: float = C.LIVE_STOP_TIMEOUT_S) -> None:
        if self._dispatcher:
            self._dispatcher.join(timeout)
            if self._dispatcher.is_alive():
                raise TimeoutError('Arbiter nadal działa')
        if self.error:
            raise self.error

    def stop(self) -> None:
        self._stop.set()
        errors: list[Exception] = []
        for source in reversed(self.sources):
            try:
                source.stop()
            except Exception as exc:
                errors.append(exc)
        for thread in [*self._threads, *([self._dispatcher] if self._dispatcher else [])]:
            if thread is current_thread():
                continue
            thread.join(C.LIVE_STOP_TIMEOUT_S)
            if thread.is_alive():
                errors.append(TimeoutError('SyncSource.events() musi zakończyć się po stop()'))
        if errors:
            raise CleanupError('Błędy zatrzymania arbitra', errors)
        self._threads.clear()
        self._dispatcher = None
