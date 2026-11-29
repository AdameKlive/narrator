"""Kontrola metodologii eksperymentu offline (M1, sekcja 10)."""
import sqlite3

import numpy as np

from shared.fingerprint import match_landmarks
from tools.probe_temporal_fingerprint import CachedLookup, Window, collect, evaluate


def test_cached_lookup_preserves_production_match() -> None:
    with sqlite3.connect(':memory:') as conn:
        conn.execute('CREATE TABLE fingerprints(hash INTEGER, line_id INTEGER, offset_ms INTEGER)')
        conn.execute('CREATE INDEX fp_hash ON fingerprints(hash)')
        conn.execute('CREATE TABLE lines(id INTEGER, original_ms INTEGER, speaker TEXT)')
        conn.execute("INSERT INTO lines VALUES(1,2000,'A')")
        query = [(key, 0) for key in range(20)]
        conn.executemany('INSERT INTO fingerprints VALUES(?,1,0)', [(key,) for key, _ in query])
        expected = match_landmarks(conn, query)
        assert expected is not None
        lookup = CachedLookup(conn)
        for start in (0, 100, 200):
            actual = collect(lookup, query, start, 1)
            assert actual.accepted == expected.line_id
            assert actual.expected_votes == expected.votes


def test_vector_votes_equal_sets_with_repeated_hashes_and_offsets() -> None:
    with sqlite3.connect(':memory:') as conn:
        conn.execute('CREATE TABLE fingerprints(hash INTEGER, line_id INTEGER, offset_ms INTEGER)')
        conn.execute('CREATE INDEX fp_hash ON fingerprints(hash)')
        conn.execute('CREATE TABLE lines(id INTEGER, original_ms INTEGER, speaker TEXT)')
        conn.executemany('INSERT INTO lines VALUES(?,2000,NULL)', [(line,) for line in range(1, 5)])
        rng = np.random.default_rng(42)
        rows = [(int(rng.integers(0, 20)), int(rng.integers(1, 5)), int(rng.integers(0, 20))*12)
                for _ in range(300)]
        conn.executemany('INSERT INTO fingerprints VALUES(?,?,?)', rows+rows[:20])
        query = [(key, offset) for key in range(20) for offset in (0, 12, 48)]
        actual = collect(CachedLookup(conn), query+query[:10], 100, 1)
        bins: dict[tuple[int, int], set[tuple[int, int]]] = {}
        aligned: dict[tuple[int, int], set[tuple[int, int]]] = {}
        for key, offset in query:
            for ref_key, line, ref in rows:
                if ref_key == key:
                    bins.setdefault((line, round((ref-offset)/24)), set()).add((key, offset))
                    aligned.setdefault((line, round((ref-offset-100)/24)), set()).add((key, offset))
        assert actual.aligned == {key: len(values) for key, values in aligned.items()}
        assert actual.counts == {line: max(len(values) for (candidate, _), values in bins.items() if candidate == line)
                                 for line in range(1, 5)}
        expected = match_landmarks(conn, query)
        assert actual.accepted == (expected.line_id if expected else None)


def test_temporal_sum_recovers_consistent_runner_and_preserves_denominator() -> None:
    windows = [Window(start_ms=index*100, size=100, accepted=None,
                      raw_winner=competitor, expected_votes=8, winner_votes=10,
                      counts={1: 8, competitor: 10}, aligned={(1, 0): 8, (competitor, 0): 10})
               for index, competitor in enumerate((2, 3, 4, 5))]
    result = evaluate(windows, {line: 2000 for line in range(1, 6)})
    assert result['baseline'] == [None]*4
    assert result['sum_2'][1] == 1
    assert result['aligned_2'][1] == 1
    for window in windows:
        window.size = 1000
    assert all(hit is None for hit in evaluate(windows, {1: 2000})['sum_2'])


def test_alignment_rejects_jumping_offsets_and_streak_resets() -> None:
    windows = [Window(start_ms=index*100, size=100, accepted=accepted,
                      raw_winner=1, expected_votes=6, winner_votes=6,
                      counts={1: 6}, aligned={(1, index*10): 6})
               for index, accepted in enumerate((1, None, 1, 1))]
    result = evaluate(windows, {1: 2000})
    assert result['streak_2'] == [None, None, None, 1]
    assert result['sum_4'][-1] == 1
    assert result['aligned_4'][-1] is None
