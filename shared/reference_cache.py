"""Opcjonalny cache cech przy oryginale audio; runtime tylko odczytuje (sekcja 3)."""
from __future__ import annotations

import json
from pathlib import Path
from zipfile import BadZipFile
import numpy as np
from numpy.typing import NDArray
from shared import constants as C
from shared.audio_correlation import features
from shared.fingerprint import read_audio


def signature(path: Path) -> str:
    stat = path.stat()
    return json.dumps([str(path.resolve()), stat.st_size, stat.st_mtime_ns,
                       C.REFERENCE_CACHE_VERSION, C.FINGERPRINT_WINDOW_S,
                       C.FINGERPRINT_SAMPLE_RATE_HZ, C.ALIGN_SAMPLE_RATE_HZ])


def cache_path(path: Path) -> Path:
    return path.with_name(path.name + '.features.npz')


def load_reference(path: Path) -> NDArray[np.float64]:
    expected = signature(path)
    try:
        with np.load(cache_path(path), allow_pickle=False) as saved:
            if str(saved['signature']) != expected:
                raise ValueError('Nieaktualne cechy')
            samples = saved['samples']
        maximum = round(C.FINGERPRINT_WINDOW_S * C.ALIGN_SAMPLE_RATE_HZ)
        if (samples.dtype != np.float64 or samples.ndim != 1
                or len(samples) > maximum or not np.isfinite(samples).all()):
            raise ValueError('Niepoprawne cechy')
        return samples
    except (OSError, ValueError, KeyError, EOFError, BadZipFile):
        return features(read_audio(path, C.FINGERPRINT_WINDOW_S))


def export_reference(path: Path) -> None:
    before = signature(path)
    samples = features(read_audio(path, C.FINGERPRINT_WINDOW_S))
    if before != signature(path):
        raise RuntimeError('Oryginał zmienił się podczas eksportu')
    target = cache_path(path)
    temporary = target.with_name(target.name + '.tmp')
    try:
        with temporary.open('wb') as stream:
            np.savez(stream, samples=samples, signature=before)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
