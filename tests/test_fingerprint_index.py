"""Zgodność zwartego indeksu z dotychczasowym głosowaniem SQL."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pytest

from shared.fingerprint import match_landmarks
from shared.fingerprint_index import FingerprintIndex


def test_compact_matches_reference_with_duplicates_and_offsets() -> None:
    rng = np.random.default_rng(734)
    with sqlite3.connect(':memory:') as conn:
        conn.execute('CREATE TABLE lines(id INTEGER,original_ms INTEGER,speaker TEXT)')
        conn.execute('CREATE TABLE fingerprints(hash INTEGER,line_id INTEGER,offset_ms INTEGER)')
        conn.executemany('INSERT INTO lines VALUES(?,?,?)', [(1, 500, 'a'), (2, 2000, 'b'), (3, None, None)])
        rows = [(int(rng.integers(80)), int(rng.integers(1, 4)), int(rng.integers(-4, 12)) * 8)
                for _ in range(900)]
        conn.executemany('INSERT INTO fingerprints VALUES(?,?,?)', rows + rows[:100])
        index = FingerprintIndex(conn)
        for _ in range(100):
            query = [(int(rng.integers(100)), int(rng.integers(-4, 8)) * 8) for _ in range(50)]
            query += query[:5]
            original = match_landmarks(conn, query)
            compact = index.match(query)
            full = index.rank(query)
            for limit in (1, 2, 5):
                assert index.rank(query, limit=limit) == full[:limit]
            assert (original is None) == (compact is None)
            if original is not None:
                assert compact is not None
                # Remis koszyków tej samej linii może wybrać inny offset;
                # akceptacja, ID, głosy i confidence muszą być identyczne.
                assert (original.line_id, original.votes, original.confidence) == (
                    compact.line_id, compact.votes, compact.confidence)


def test_empty_index_and_wide_metadata() -> None:
    with sqlite3.connect(':memory:') as conn:
        conn.execute('CREATE TABLE lines(id INTEGER,original_ms INTEGER,speaker TEXT)')
        conn.execute('CREATE TABLE fingerprints(hash INTEGER,line_id INTEGER,offset_ms INTEGER)')
        assert FingerprintIndex(conn).match([(1, 0)]) is None
        conn.execute('INSERT INTO lines VALUES(100000,2000,NULL)')
        conn.executemany('INSERT INTO fingerprints VALUES(?,100000,100000)', [(i,) for i in range(20)])
        index = FingerprintIndex(conn)
        hit = index.match([(i, 0) for i in range(20)])
        assert hit is not None and hit.line_id == 100000 and hit.votes == 20
        assert index.match([]) is None
        assert index.match([(999999, 0)]) is None


def test_cache_roundtrip_and_stale_database(tmp_path: Path) -> None:
    db = tmp_path / 'lines.db'
    cache = db.with_suffix('.fp.npz')
    with sqlite3.connect(db) as conn:
        conn.execute('CREATE TABLE lines(id INTEGER,original_ms INTEGER,speaker TEXT)')
        conn.execute('CREATE TABLE fingerprints(hash INTEGER,line_id INTEGER,offset_ms INTEGER)')
        conn.execute('INSERT INTO lines VALUES(1,2000,NULL)')
        conn.executemany('INSERT INTO fingerprints VALUES(?,1,0)', [(i,) for i in range(20)])
        conn.commit()
        index = FingerprintIndex(conn)
        index.save(cache, db)
        loaded = FingerprintIndex.load(cache, db, conn)
        query = [(i, 0) for i in range(20)]
        assert loaded.match(query) == index.match(query)
        with pytest.raises(ValueError, match='Nieaktualny'):
            FingerprintIndex.load(cache, db, conn, kind=FingerprintIndex.prefix_kind())
        conn.execute('DELETE FROM fingerprints')
        conn.commit()
        with pytest.raises(ValueError, match='Nieaktualny'):
            FingerprintIndex.load(cache, db, conn)
        assert FingerprintIndex.for_database(conn, db).match(query) is None
        cache.write_bytes(b'PK\x03\x04broken archive')
        assert FingerprintIndex.for_database(conn, db).match(query) is None


def test_negative_line_id_is_not_truncated() -> None:
    with sqlite3.connect(':memory:') as conn:
        conn.execute('CREATE TABLE lines(id INTEGER,original_ms INTEGER,speaker TEXT)')
        conn.execute('CREATE TABLE fingerprints(hash INTEGER,line_id INTEGER,offset_ms INTEGER)')
        conn.execute('INSERT INTO lines VALUES(-10,2000,NULL)')
        conn.executemany('INSERT INTO fingerprints VALUES(?,-10,0)', [(i,) for i in range(20)])
        hit = FingerprintIndex(conn).match([(i, 0) for i in range(20)])
        assert hit is not None and hit.line_id == -10
