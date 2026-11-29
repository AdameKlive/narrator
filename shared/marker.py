"""Znacznik kwestii w dźwięku gry (user 2026-11-06: "niech wysyła sygnał do narratora").

Mod zostawia oryginalne nagranie i dokłada na jego początku cichą sekwencję wysokich tonów
z numerem linii paczki. Narrator wyłapuje ją z dźwięku gry i gra lektora na wybranym wyjściu.
Ramka: dwa tony synchronizacji, trzy cyfry szesnastkowe numeru, jedna suma kontrolna.
"""
from __future__ import annotations

from collections import deque

import numpy as np
from numpy.typing import NDArray

from shared import constants as C

_DATA_HZ = [C.MARKER_BASE_HZ + index * C.MARKER_SPACING_HZ for index in range(16)]
_SYNC_A, _SYNC_B = 16, 17  # pozycje tonów synchronizacji za 16 tonami danych
_TONES_HZ = _DATA_HZ + [C.MARKER_SYNC_A_HZ, C.MARKER_SYNC_B_HZ]
_FRAME_SYMBOLS = 6
_MAX_ID = 0xFFF


def _check(digits: list[int]) -> int:
    return (digits[0] + 3 * digits[1] + 5 * digits[2] + 7) % 16


def _symbols(line_id: int) -> list[int]:
    if not 0 < line_id <= _MAX_ID:
        raise ValueError(f"Numer linii poza zakresem znacznika: {line_id}")
    digits = [(line_id >> 8) & 15, (line_id >> 4) & 15, line_id & 15]
    return [_SYNC_A, _SYNC_B, *digits, _check(digits)]


def encode(line_id: int, rate: int) -> NDArray[np.float32]:
    """Dwie kopie ramki: druga ratuje kwestię, gdy pierwszą zagłuszy efekt albo okno detektora."""
    length = round(rate * C.MARKER_SYMBOL_MS / C.MS_PER_SECOND)
    fade = np.hanning(length)
    t = np.arange(length) / rate
    frame = np.concatenate([np.sin(2 * np.pi * _TONES_HZ[symbol] * t) * fade for symbol in _symbols(line_id)])
    return (np.tile(frame, C.MARKER_REPEATS) * C.MARKER_LEVEL).astype(np.float32)


def add_marker(samples: NDArray[np.float32], line_id: int, rate: int) -> NDArray[np.float32]:
    """Dokłada znacznik na początek nagrania, bez zmiany długości (krótsze dopełnia ciszą)."""
    marker = encode(line_id, rate)
    size = max(len(samples), len(marker))
    out = np.zeros((size, *samples.shape[1:]), dtype=np.float32)
    out[:len(samples)] = samples
    if samples.ndim == 2:
        out[:len(marker)] += marker[:, None]
    else:
        out[:len(marker)] += marker
    return out


class MarkerDetector:
    """Strumieniowy odbiór: FFT co 1/5 symbolu, najsilniejszy ton z zestawu. Ton musi wyraźnie
    wystawać ponad resztę zestawu, bo w tym paśmie gra ma tylko szum i sybilanty."""

    def __init__(self, rate: int) -> None:
        self.rate = rate
        self.window = round(rate * C.MARKER_SYMBOL_MS / C.MS_PER_SECOND)
        self.hop = self.window // C.MARKER_HOPS_PER_SYMBOL
        self._fade = np.hanning(self.window)
        spacing = rate / self.window
        self._bins = [round(frequency / spacing) for frequency in _TONES_HZ]
        self._buffer = np.zeros(0, dtype=np.float32)
        self._peaks: deque[int] = deque(maxlen=(_FRAME_SYMBOLS - 1) * C.MARKER_HOPS_PER_SYMBOL + 1)
        self._position = 0
        self._last: dict[int, int] = {}

    def _peak(self, frame: NDArray[np.float32]) -> int:
        spectrum = np.abs(np.fft.rfft(frame * self._fade))[self._bins]
        top = int(np.argmax(spectrum))
        floor = float(np.median(spectrum))
        if spectrum[top] < C.MARKER_MIN_RATIO * max(floor, 1e-9) or spectrum[top] < C.MARKER_MIN_LEVEL * self.window:
            return -1
        return top

    def _decode(self) -> int | None:
        if len(self._peaks) < self._peaks.maxlen:
            return None
        symbols = list(self._peaks)[::C.MARKER_HOPS_PER_SYMBOL]
        if symbols[0] != _SYNC_A or symbols[1] != _SYNC_B or any(not 0 <= s < 16 for s in symbols[2:]):
            return None
        digits = symbols[2:5]
        if _check(digits) != symbols[5]:
            return None
        return (digits[0] << 8 | digits[1] << 4 | digits[2]) or None

    def feed(self, samples: NDArray[np.float32]) -> list[int]:
        self._buffer = np.concatenate([self._buffer, samples])
        found = []
        offset = 0
        while offset + self.window <= len(self._buffer):
            self._peaks.append(self._peak(self._buffer[offset:offset + self.window]))
            offset += self.hop
            self._position += self.hop
            line_id = self._decode()
            if line_id is None:
                continue
            last = self._last.get(line_id)
            if last is None or self._position - last > self.rate * C.MARKER_REPEAT_GUARD_S:
                found.append(line_id)
            self._last[line_id] = self._position
        self._buffer = self._buffer[offset:]
        return found
