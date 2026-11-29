"""Krótkie dźwięki potwierdzenia skrótów (user 2026-10-28: sterowanie w grze).

Generowane w kodzie (sinus z wygładzonymi brzegami), żadnych plików. Grają na
domyślnym wyjściu przez osobny strumień - nie wchodzą w kolejkę lektora i nie
ściszają gry. Odcisk ich nie rozpozna: to czyste tony, nie mowa.
"""
from __future__ import annotations

import logging
from threading import Thread
from typing import Any

import numpy as np
from numpy.typing import NDArray

from runtime.player import match_device_rate
from shared import constants as C

# Częstotliwości kolejnych nut (Hz): w górę = rosnąco, w dół = malejąco.
TONES: dict[str, tuple[float, ...]] = {
    'up': (660.0, 880.0),
    'down': (880.0, 660.0),
    'limit': (440.0,),
    'mute': (520.0, 390.0),
    'unmute': (390.0, 520.0),
    'repeat': (740.0, 740.0),
    'skip': (600.0,),
}


def make_tone(kind: str) -> NDArray[np.float32]:
    rate = C.TONE_SAMPLE_RATE_HZ
    note_len = int(rate * C.TONE_DURATION_MS / C.MS_PER_SECOND)
    gap = np.zeros(int(rate * C.TONE_GAP_MS / C.MS_PER_SECOND), dtype=np.float32)
    window = np.hanning(note_len).astype(np.float32)
    t = np.arange(note_len, dtype=np.float32) / rate
    parts: list[NDArray[np.float32]] = []
    for i, freq in enumerate(TONES[kind]):
        if i:
            parts.append(gap)
        parts.append((np.sin(2 * np.pi * freq * t) * window * C.TONE_LEVEL).astype(np.float32))
    return np.concatenate(parts)


class TonePlayer:
    def __init__(self, *, enabled: bool = True, backend: Any = None, device: int | None = None) -> None:
        self.enabled = enabled
        self._backend = backend
        self.device = device  # indeks sounddevice; None = wyjście systemowe

    def play(self, kind: str) -> None:
        if not self.enabled:
            return
        Thread(target=self._play, args=(make_tone(kind),), daemon=True).start()

    def _play(self, data: NDArray[np.float32]) -> None:
        try:
            if self._backend is None:
                import sounddevice
                self._backend = sounddevice
            samples, rate = match_device_rate(self._backend, self.device, data[:, None], C.TONE_SAMPLE_RATE_HZ)
            with self._backend.OutputStream(device=self.device, samplerate=rate, channels=1,
                                            dtype='float32') as stream:
                stream.write(samples)
        except Exception as exc:  # dźwięk potwierdzenia nigdy nie może zabić lektora
            logging.warning('Nie udało się zagrać dźwięku potwierdzenia: %s', exc)
