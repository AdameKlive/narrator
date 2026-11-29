"""Korelacja przebiegu audio niezależna od landmarków (sekcja 3)."""
from __future__ import annotations

import numpy as np
from numpy.typing import NDArray
from scipy.signal import correlate, resample_poly

from shared import constants as C


def normalized_correlation(signal: NDArray[np.float64], reference: NDArray[np.float64]) -> NDArray[np.float64]:
    """Korelacja ważna tylko przy niezerowej energii; cisza nie jest trafieniem."""
    if not len(reference) or len(signal) < len(reference):
        return np.empty(0, dtype=np.float64)
    reference_energy = float(np.dot(reference, reference))
    if reference_energy <= C.ALIGN_MIN_ENERGY:
        return np.zeros(len(signal) - len(reference) + 1, dtype=np.float64)
    cumulative = np.r_[0.0, np.cumsum(signal.astype(np.float64) ** 2)]
    energy = cumulative[len(reference):] - cumulative[:-len(reference)]
    valid = energy > C.ALIGN_MIN_ENERGY
    result = np.zeros(len(energy), dtype=np.float64)
    numerator = correlate(signal, reference, mode='valid', method='fft')
    result[valid] = np.abs(numerator[valid]) / np.sqrt(energy[valid] * reference_energy)
    return np.clip(result, 0.0, 1.0)


def features(samples: NDArray[np.float32]) -> NDArray[np.float64]:
    reduced = resample_poly(samples.astype(np.float64), C.ALIGN_SAMPLE_RATE_HZ,
                            C.FINGERPRINT_SAMPLE_RATE_HZ)
    return np.diff(reduced, prepend=reduced[0]) if len(reduced) else reduced

