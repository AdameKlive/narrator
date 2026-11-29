"""Routing lektora i bramkowanie; odtwarzacz M3 potwierdza otwarte wyjście."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from threading import RLock
from time import monotonic

from pydantic import BaseModel, Field

from shared import constants as C


class FeedbackConfig(BaseModel):
    # Indeks WASAPI/PyAudioWPatch, nigdy indeks innego backendu PortAudio.
    narrator_device_index: int | None = Field(default=None, ge=0)
    tail_s: float = Field(default=C.FEEDBACK_TAIL_S, ge=0)


class FeedbackGuard:
    def __init__(self, config: FeedbackConfig | None = None,
                 clock: Callable[[], float] = monotonic) -> None:
        self.config = config or FeedbackConfig()
        self.clock = clock
        self._lock = RLock()
        self._isolated = False
        self._playing = 0
        self._until = 0.0
        self._generation = 0
        self._default: int | None = None
        self.selected_output: int | None = None
        self.output_names: dict[int, str] = {}

    def select_output(self, default: int, available: set[int],
                      names: dict[int, str] | None = None) -> int:
        """Wybiera dostępne wyjście; sama konfiguracja nie dowodzi izolacji."""
        with self._lock:
            requested = self.config.narrator_device_index
            self._default = default
            self.output_names = dict(names or {})
            self.selected_output = requested if requested in available else default
            self._isolated = False
            self._generation += 1
            return self.selected_output

    def confirm_output(self, opened_device: int) -> None:
        """Wywołać po otwarciu wyjścia WASAPI; inne backendy wymagają mapowania."""
        with self._lock:
            self._isolated = (opened_device == self.selected_output
                              and self._default is not None
                              and opened_device != self._default)
            self._generation += 1

    def revoke_output(self) -> None:
        """Zamknięcie/błąd wyjścia odbiera potwierdzenie izolacji."""
        with self._lock:
            self._isolated = False
            self._generation += 1

    def playback_started(self) -> None:
        with self._lock:
            self._playing += 1
            if not self._isolated:
                self._generation += 1

    def playback_stopped(self) -> None:
        with self._lock:
            if self._playing:
                self._playing -= 1
                if not self._isolated:
                    self._until = self.clock() + self.config.tail_s
                    self._generation += 1

    @contextmanager
    def playback(self) -> Iterator[None]:
        self.playback_started()
        try:
            yield
        finally:
            self.playback_stopped()

    def state(self) -> tuple[bool, int]:
        with self._lock:
            return (self._isolated or (self._playing == 0 and self.clock() >= self._until),
                    self._generation)
