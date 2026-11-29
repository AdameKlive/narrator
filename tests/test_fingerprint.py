"""Weryfikacja wspólnych landmarków, checkpointów i próbki Marcusa."""
from pathlib import Path
import sqlite3

import numpy as np
import pytest
import soundfile as sf

from shared import constants as C
from shared.db import connect
from shared.fingerprint import augment, landmarks, match_landmarks, read_audio
from studio.fingerprint import build_index as builder
from studio.fingerprint.measure import match_recording, measure_sample

AUDIO = Path(__file__).parent / 'fixtures' / 'audio'


@pytest.fixture
def clip(tmp_path: Path) -> Path:
    path = tmp_path / 'clip.wav'
    samples = np.random.default_rng(C.MEASUREMENT_SEED).normal(size=C.FINGERPRINT_SAMPLE_RATE_HZ * 3).astype(np.float32)
    sf.write(path, samples, C.FINGERPRINT_SAMPLE_RATE_HZ, subtype='FLOAT')
    return path


def test_build_and_match(clip: Path, tmp_path: Path) -> None:
    db = tmp_path / 'lines.db'
    report = builder.build_index(tmp_path, db)
    assert report.indexed == 1 and report.fingerprints > 0
    conn = connect(db)
    try:
        line_id, duration = conn.execute('SELECT id,original_ms FROM lines').fetchone()
        assert duration == 3000
        expected = landmarks(read_audio(clip, C.FINGERPRINT_WINDOW_S))
        assert builder.build_fingerprints_for_clip(clip, line_id) == [(key, line_id, offset) for key, offset in expected]
        query = read_audio(clip)[C.FP_HOP_SIZE * 25:C.FP_HOP_SIZE * 125]
        hit = match_landmarks(conn, landmarks(query))
        assert hit is not None and hit.line_id == line_id
        assert abs(hit.offset_ms - 200) <= C.FP_OFFSET_BIN_MS
        assert 0 < hit.confidence <= 1
        assert match_landmarks(conn, []) is None
        assert landmarks(np.zeros(C.FINGERPRINT_SAMPLE_RATE_HZ, dtype=np.float32)) == []
        assert match_recording(conn, clip)
    finally:
        conn.close()
    assert builder.build_index(tmp_path, db).skipped == 1
    sf.write(clip, np.zeros(C.FINGERPRINT_SAMPLE_RATE_HZ), C.FINGERPRINT_SAMPLE_RATE_HZ)
    assert builder.build_index(tmp_path, db).indexed == 1
    conn = connect(db)
    try:
        assert conn.execute('SELECT count(*) FROM fingerprints').fetchone()[0] == 0
        assert conn.execute('SELECT id,original_ms FROM lines').fetchone() == (line_id, 1000)
    finally:
        conn.close()
    assert builder.build_index(tmp_path, db).skipped == 1


def test_require_text_skips_orphan_clips(clip: Path, tmp_path: Path) -> None:
    """Klip bez dopasowanej kwestii (ambient/SFX błędnie zebrany jako "voice")
    nie trafia do fingerprints przy require_text=True - patrz docs/M1_LIVE_VALIDATION.md.
    Import tekstu (import_result.py) musi więc zawsze poprzedzać ten tryb."""
    db = tmp_path / 'lines.db'
    report = builder.build_index(tmp_path, db, require_text=True)
    assert report.skipped_no_text == 1 and report.indexed == 0
    conn = connect(db)
    try:
        assert conn.execute('SELECT count(*) FROM fingerprints').fetchone()[0] == 0
    finally:
        conn.close()
    # bez require_text ten sam katalog indeksuje się normalnie (ogólne zastosowanie,
    # np. testy/pomiary bez importu tekstu) - w OSOBNEJ bazie, bo sygnatura klipu
    # (hash+wersja algorytmu) już go oznaczyła jako przetworzony w powyższej.
    other_db = tmp_path / 'lines2.db'
    assert builder.build_index(tmp_path, other_db).indexed == 1


def test_augment_zero_level_is_identity(clip: Path) -> None:
    samples, _ = sf.read(clip, dtype='float32')
    rng = np.random.default_rng(C.FP_AUGMENT_SEED)
    result = augment(samples, gain_db=0.0, noise_std=0.0, rng=rng)
    np.testing.assert_array_equal(result, samples)


def test_augment_reduces_gain_and_adds_noise(clip: Path) -> None:
    samples, _ = sf.read(clip, dtype='float32')
    rng = np.random.default_rng(C.FP_AUGMENT_SEED)
    quiet = augment(samples, gain_db=-10.0, noise_std=0.0, rng=rng)
    # -10dB to dokladnie 10**(-10/20) skalowania amplitudy - sprawdzamy wprost, nie w przyblizeniu.
    np.testing.assert_allclose(quiet, samples * 10 ** (-10 / C.MEASUREMENT_DB_POWER_DIVISOR), atol=1e-6)
    noisy = augment(samples, gain_db=0.0, noise_std=0.02, rng=rng)
    assert not np.array_equal(noisy, samples)
    assert noisy.std() > samples.std()  # szum realnie podnosi wariancje sygnalu


def test_prune_popular_hashes_removes_only_over_threshold(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regresja: hash 'stop word' zaśmiecający indeks (>FP_MAX_HASH_OCCURRENCES
    wystąpień w różnych klipach) musi zniknąć, ale rzadki hash zostaje."""
    monkeypatch.setattr(C, 'FP_MAX_HASH_OCCURRENCES', 3)
    db = tmp_path / 'lines.db'
    conn = connect(db)
    try:
        conn.execute("INSERT INTO lines(id,source_text,normalized) VALUES(1,'','')")
        conn.execute("INSERT INTO lines(id,source_text,normalized) VALUES(2,'','')")
        # hash=100 w 4 wierszach (>3, popularny) - do usunięcia; hash=200 w 1 (zostaje).
        conn.executemany('INSERT INTO fingerprints VALUES(?,?,?)', [
            (100, 1, 0), (100, 1, 24), (100, 2, 0), (100, 2, 48), (200, 1, 0),
        ])
        conn.commit()
    finally:
        conn.close()

    removed = builder.prune_popular_hashes(db)
    assert removed == 4

    conn = connect(db)
    try:
        remaining = conn.execute('SELECT hash FROM fingerprints').fetchall()
    finally:
        conn.close()
    assert remaining == [(200,)]
    # idempotentne - drugie uruchomienie nic już nie usuwa
    assert builder.prune_popular_hashes(db) == 0


def test_checkpoint_resume(clip: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audio = tmp_path / 'many'
    audio.mkdir()
    for index in range(C.STUDIO_CHECKPOINT_ITEMS + 2):
        (audio / f'{index:03}.wav').write_bytes(clip.read_bytes())
    original = builder.build_fingerprints_for_clip
    calls = 0

    def interrupted(path: Path, line_id: int, augment_variants: bool = False) -> list[tuple[int, int, int]]:
        nonlocal calls
        calls += 1
        if calls == C.STUDIO_CHECKPOINT_ITEMS + 2:
            raise RuntimeError('Przerwanie')
        return original(path, line_id, augment_variants=augment_variants)

    monkeypatch.setattr(builder, 'build_fingerprints_for_clip', interrupted)
    db = tmp_path / 'lines.db'
    with pytest.raises(RuntimeError, match='Przerwanie'):
        builder.build_index(audio, db)
    conn = connect(db)
    try:
        assert conn.execute('SELECT count(*) FROM fingerprint_clips').fetchone()[0] == C.STUDIO_CHECKPOINT_ITEMS
        assert conn.execute('SELECT count(*) FROM lines').fetchone()[0] == C.STUDIO_CHECKPOINT_ITEMS
    finally:
        conn.close()
    monkeypatch.setattr(builder, 'build_fingerprints_for_clip', original)
    report = builder.build_index(audio, db)
    assert report.skipped == C.STUDIO_CHECKPOINT_ITEMS and report.indexed == 2


def test_checkpoint_tracks_options_and_newly_linked_text(clip: Path, tmp_path: Path) -> None:
    db = tmp_path / 'options.db'
    assert builder.build_index(tmp_path, db, require_text=True).skipped_no_text == 1
    with connect(db) as conn:
        conn.execute("UPDATE lines SET source_text='Now linked'")
    assert builder.build_index(tmp_path, db, require_text=True).indexed == 1
    assert builder.build_index(tmp_path, db, require_text=True).skipped == 1
    assert builder.build_index(tmp_path, db, require_text=True, augment_variants=True).indexed == 1
    assert builder.build_index(tmp_path, db, require_text=True, augment_variants=True).skipped == 1
    assert builder.build_index(tmp_path, db, require_text=True, augment_variants=False).indexed == 1


def test_voting_thresholds(tmp_path: Path) -> None:
    conn = connect(tmp_path / 'lines.db')
    try:
        conn.execute("INSERT INTO lines(id,source_text,normalized,original_ms) VALUES(1,'','',500)")
        query = [(key, 0) for key in range(C.FP_SHORT_MIN_VOTES)]
        conn.executemany('INSERT INTO fingerprints VALUES(?,1,0)', [(key,) for key, _ in query])
        assert match_landmarks(conn, query[:-1]) is None
        assert match_landmarks(conn, query) is not None
        conn.execute("INSERT INTO lines(id,source_text,normalized,original_ms) VALUES(2,'','',2000)")
        conn.executemany('INSERT INTO fingerprints VALUES(?,2,0)', [(key,) for key, _ in query])
        assert match_landmarks(conn, query) is None
    finally:
        conn.close()


def test_marcus_measurement(tmp_path: Path) -> None:
    paths = sorted(AUDIO.glob('*.ogg'))
    if not paths:
        pytest.skip('Lokalne klipy gry: patrz tests/fixtures/audio/README.md')
    assert len(paths) == C.MEASUREMENT_FIXTURE_COUNT
    assert sum(sf.info(p).duration < C.FINGERPRINT_MIN_RELIABLE_CLIP_S for p in paths) >= 3
    db = tmp_path / 'lines.db'
    assert builder.build_index(AUDIO, db).indexed == len(paths)
    conn = connect(db)
    try:
        reports = measure_sample(conn, AUDIO)
    finally:
        conn.close()
    for report in reports:
        assert report.trials == len(paths)
        assert report.wrong == 0
        assert report.false_positive_rate <= C.M1_TARGET_FALSE_POSITIVE_RATE
    clean = next(r for r in reports if r.signal_ms == C.M1_TARGET_MAX_SIGNAL_MS and r.snr_db is None)
    assert clean.hit_rate >= C.M1_TARGET_HIT_RATE


def test_resampling_and_metadata(tmp_path: Path) -> None:
    path = tmp_path / 'stereo.wav'
    rate = C.FINGERPRINT_SAMPLE_RATE_HZ * 3
    samples = np.random.default_rng(C.MEASUREMENT_SEED).normal(size=rate).astype(np.float32)
    sf.write(path, np.column_stack((samples, samples)), rate, subtype='FLOAT')
    decoded = read_audio(path)
    assert decoded.shape == (C.FINGERPRINT_SAMPLE_RATE_HZ,)
    assert decoded.dtype == np.float32
    db = tmp_path / 'lines.db'
    conn = connect(db)
    conn.execute("INSERT INTO lines(id,source_text,normalized,speaker,translation,voice_ref) VALUES(42,'Hello','hello','Marcus','Cześć',?)", (str(path.resolve()),))
    conn.commit()
    conn.close()
    builder.build_index(tmp_path, db)
    conn = connect(db)
    try:
        assert conn.execute('SELECT id,source_text,translation FROM lines').fetchone() == (42, 'Hello', 'Cześć')
        hit = match_landmarks(conn, landmarks(decoded))
        assert hit is not None and hit.speaker == 'Marcus'
    finally:
        conn.close()


def test_incoherent_offsets_and_low_confidence(tmp_path: Path) -> None:
    conn = connect(tmp_path / 'lines.db')
    try:
        conn.execute("INSERT INTO lines(id,source_text,normalized,original_ms) VALUES(1,'','',2000)")
        query = [(key, 0) for key in range(C.FP_MIN_VOTES)]
        conn.executemany('INSERT INTO fingerprints VALUES(?,1,?)', [(key, key*C.FP_OFFSET_BIN_MS*2) for key, _ in query])
        assert match_landmarks(conn, query) is None
        conn.execute('UPDATE fingerprints SET offset_ms=0')
        assert match_landmarks(conn, query) is not None
        dense_query = [(key, 0) for key in range(int(C.FP_MIN_VOTES/C.FP_MIN_CONFIDENCE)+1)]
        assert match_landmarks(conn, dense_query) is None
        assert match_landmarks(conn, [query[0]] * C.FP_MIN_VOTES) is None
    finally:
        conn.close()
