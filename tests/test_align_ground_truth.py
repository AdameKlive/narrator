"""Regresje audytu etykiet: cisza, głośność, przesunięcie i wariant nagrania."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

import numpy as np
import soundfile as sf

from tools.align_ground_truth import align, normalized_correlation


def test_silence_is_not_a_match_and_gain_does_not_change_alignment() -> None:
    ref = np.random.default_rng(78).normal(size=1000)
    assert not normalized_correlation(np.zeros(5000), ref).any()
    assert not normalized_correlation(np.ones(5000), np.zeros(100)).any()
    signal = np.r_[np.zeros(345), ref * 0.1, np.zeros(333)]
    scores = normalized_correlation(signal, ref)
    assert np.argmax(scores) == 345
    assert scores[345] > 0.99999
    assert np.isfinite(scores).all() and scores.max() <= 1


def test_wrong_timestamp_and_same_text_different_take(tmp_path: Path) -> None:
    rate = 16000
    rng = np.random.default_rng(9)
    original = rng.normal(0, 0.1, rate).astype(np.float32)
    other = rng.normal(0, 0.1, rate).astype(np.float32)
    reference, wrong, recording = [tmp_path / name for name in ('ref.wav', 'wrong.wav', 'mix.wav')]
    sf.write(reference, original, rate, subtype='FLOAT')
    sf.write(wrong, other, rate, subtype='FLOAT')
    sf.write(recording, np.r_[np.zeros(rate * 10), original * 0.2, np.zeros(rate)], rate, subtype='FLOAT')
    db, truth = tmp_path / 'db.sqlite', tmp_path / 'truth.json'
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE lines(id INTEGER, source_text TEXT, voice_ref TEXT)')
        conn.executemany('INSERT INTO lines VALUES(?,?,?)', [(1, 'Same words', str(wrong)), (2, 'Same words', str(reference))])
    content = json.dumps([{'line_id': 1, 'start_s': 2, 'end_s': 11}])
    truth.write_text(content)
    report = align(db, recording, truth)
    result = report['entries'][0]
    assert result['proposal']['line_id'] == 2
    assert abs(result['proposal']['start_s'] - 10) < 0.002
    assert truth.read_text() == content
    assert report['manual_verified'] is False
