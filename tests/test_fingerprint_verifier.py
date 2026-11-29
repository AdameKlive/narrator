"""Weryfikacja waveform na prawdziwych plikach WAV, nie mocku silnika."""
from __future__ import annotations

from pathlib import Path
import sqlite3

import numpy as np
import pytest
import soundfile as sf

from shared import constants as C
from shared.fingerprint import landmarks
from shared.fingerprint_index import FingerprintIndex
from shared.fingerprint_verifier import WaveformVerifier


def test_waveform_disambiguates_hash_collision_and_rejects_unknown(tmp_path: Path) -> None:
    rng = np.random.default_rng(735)
    source = rng.normal(0, 0.1, C.FINGERPRINT_SAMPLE_RATE_HZ * 2).astype(np.float32)
    other = rng.normal(0, 0.1, len(source)).astype(np.float32)
    paths = [tmp_path / 'a.wav', tmp_path / 'b.wav']
    for path, samples in zip(paths, (source, other)):
        sf.write(path, samples, C.FINGERPRINT_SAMPLE_RATE_HZ, subtype='FLOAT')
    with sqlite3.connect(':memory:') as conn:
        conn.execute('CREATE TABLE lines(id INTEGER,original_ms INTEGER,speaker TEXT,voice_ref TEXT)')
        conn.execute('CREATE TABLE fingerprints(hash INTEGER,line_id INTEGER,offset_ms INTEGER)')
        conn.executemany('INSERT INTO lines VALUES(?,2000,NULL,?)', [(i+1, str(p)) for i,p in enumerate(paths)])
        fingerprints = landmarks(source)
        for line in (1, 2):
            conn.executemany('INSERT INTO fingerprints VALUES(?,?,?)', [(key, line, offset) for key,offset in fingerprints])
        index = FingerprintIndex(conn)
        verifier = WaveformVerifier(conn, index)
        query = source[128:128+6400] * 0.1
        assert index.match(landmarks(query)) is None  # Dwie kandydatury mają te same głosy.
        hit = verifier.match(query)
        assert hit is not None and hit.line_id == 1 and hit.confidence > 0.99
        assert abs(hit.offset_ms - 8) <= 1
        assert verifier.match(np.zeros(6400, dtype=np.float32)) is None
        assert verifier.match(rng.normal(0, 0.1, 6400).astype(np.float32)) is None
        assert verifier.cache_bytes <= C.FP_VERIFY_CACHE_BYTES
        # Ta sama kandydatura z dwóch indeksów nie może obniżać przewagi.
        combined = WaveformVerifier(conn, index, prefix_index=index)
        assert combined.match(query) == hit


def test_missing_original_is_explicit_error() -> None:
    with sqlite3.connect(':memory:') as conn:
        conn.execute('CREATE TABLE lines(id INTEGER,original_ms INTEGER,speaker TEXT,voice_ref TEXT)')
        conn.execute('CREATE TABLE fingerprints(hash INTEGER,line_id INTEGER,offset_ms INTEGER)')
        verifier = WaveformVerifier(conn, FingerprintIndex(conn))
        with pytest.raises(FileNotFoundError, match='voice_ref'):
            verifier.reference(1)
