"""Dopasowanie długości mowy (WSOLA), bez zmiany wysokości i częstotliwości próbkowania."""
from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from scipy.signal import correlate
from scipy.signal.windows import hann

from shared import constants as C


def prepare_audio(samples: NDArray[np.float32], sample_rate: int, *,
                  tempo: float = 1.0,
                  original_duration_ms: int | None = None,
                  speed: float = 1.0) -> NDArray[np.float32]:
    """Tempo >1 przyspiesza. Limit czasu może uciąć koniec wypowiedzi.
    `speed` - tempo gracza/nadrabiania z odtwarzacza, mnożone na tempo syntezy."""
    data = np.asarray(samples, dtype=np.float32)
    if sample_rate <= 0 or data.ndim not in (1, 2) or not np.isfinite(data).all():
        raise ValueError('Niepoprawny format audio')
    if data.ndim == 2 and data.shape[1] == 0:
        raise ValueError('Brak kanałów')
    if not C.TEMPO_MIN_RATIO <= tempo <= C.TEMPO_MAX_RATIO:
        raise ValueError('Tempo poza dopuszczalnym zakresem')
    if not C.PLAYER_SPEED_MIN <= speed <= C.PLAYER_SPEED_MAX:
        raise ValueError('Tempo lektora poza zakresem')
    if original_duration_ms is not None and original_duration_ms <= 0:
        raise ValueError('Czas oryginału musi być dodatni')
    limit = (int(sample_rate * original_duration_ms / C.MS_PER_SECOND)
             if original_duration_ms is not None else None)
    tempo *= speed
    if limit is not None and len(data):
        tempo = max(tempo, min(C.TEMPO_MAX_RATIO, len(data) / max(1, limit)))
    if len(data) and tempo != 1.0:
        mono = data.ndim == 1
        channels = data[:, None] if mono else data
        output = [_stretch(channels[:, i], tempo, sample_rate) for i in range(channels.shape[1])]
        data = np.stack(output, axis=1)
        if mono:
            data = data[:, 0]
    return np.ascontiguousarray(data[:limit], dtype=np.float32)


def _stretch(data: NDArray[np.float32], ratio: float, sample_rate: int) -> NDArray[np.float32]:
    """WSOLA - skleja fragmenty oryginału, każdy dobrany korelacją tak, by fala pasowała
    do poprzedniego. User 2026-11-06: "niektóre audio jest gorszej robotycznej jakości" -
    wcześniejszy vocoder fazowy bez blokady faz daje na mowie metaliczny pogłos."""
    window = max(2, round(sample_rate * C.TEMPO_WSOLA_WINDOW_MS / C.MS_PER_SECOND)) // 2 * 2
    length = round(len(data) / ratio)
    if len(data) < window * 2:  # za krótkie na sklejanie, wysokość i tak nie zdąży być słyszalna
        return np.interp(np.linspace(0, len(data) - 1, length), np.arange(len(data)), data).astype(np.float32)
    hop = window // 2
    tolerance = round(sample_rate * C.TEMPO_WSOLA_TOLERANCE_MS / C.MS_PER_SECOND)
    fade = hann(window, sym=False).astype(np.float32)
    output = np.zeros(length + window, dtype=np.float32)
    weight = np.zeros(length + window, dtype=np.float32)
    last_start = len(data) - window
    position = 0
    for frame in range(length // hop + 1):
        written = frame * hop
        output[written:written + window] += data[position:position + window] * fade
        weight[written:written + window] += fade
        natural = min(position + hop, last_start)
        template = data[natural:natural + window]
        target = round((frame + 1) * hop * ratio)
        low = max(0, min(target - tolerance, last_start))
        high = max(low, min(target + tolerance, last_start))
        scores = correlate(data[low:high + window], template, mode='valid', method='fft')
        position = low + int(np.argmax(scores))
    return (output[:length] / np.maximum(weight[:length], C.TEMPO_WSOLA_MIN_WEIGHT)).astype(np.float32)
