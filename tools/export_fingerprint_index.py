"""Eksport zwartego cache: python -m tools.export_fingerprint_index --db artifacts/lines_full.db."""
from __future__ import annotations

import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
from time import perf_counter

from shared.fingerprint_index import FingerprintIndex
from shared.fingerprint import landmarks, read_audio
from shared import constants as C
from shared.reference_cache import export_reference


def build_prefix(source: sqlite3.Connection) -> FingerprintIndex:
    """Osobny indeks czystych początków; główna baza pozostaje nietknięta."""
    with closing(sqlite3.connect(':memory:')) as scratch:
        scratch.execute('CREATE TABLE lines(id INTEGER,original_ms INTEGER,speaker TEXT)')
        scratch.execute('CREATE TABLE fingerprints(hash INTEGER,line_id INTEGER,offset_ms INTEGER)')
        scratch.executemany('INSERT INTO lines VALUES(?,?,?)', source.execute('SELECT id,original_ms,speaker FROM lines'))
        for number, (line, path) in enumerate(source.execute(
                "SELECT id,voice_ref FROM lines WHERE trim(source_text) != '' AND voice_ref IS NOT NULL"), start=1):
            query = landmarks(read_audio(Path(path), C.FP_VERIFY_WINDOW_S))
            scratch.executemany('INSERT INTO fingerprints VALUES(?,?,?)', [(key, line, offset) for key, offset in query])
            if number % C.STUDIO_CHECKPOINT_ITEMS == 0:
                print(f'Początki: {number} klipów', flush=True)
        return FingerprintIndex(scratch)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--prefix', action='store_true', help='Osobny indeks pierwszych 400 ms, do --prefix-index')
    parser.add_argument("--references", action="store_true", help="Eksport cech przy oryginalnych voice_ref")
    args = parser.parse_args()
    if args.references:
        if args.prefix:
            parser.error("Wybierz osobno --references lub --prefix")
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            for number, (path,) in enumerate(conn.execute("SELECT DISTINCT voice_ref FROM lines WHERE voice_ref IS NOT NULL"), 1):
                export_reference(Path(path))
                if number % C.STUDIO_CHECKPOINT_ITEMS == 0:
                    print(f"Cechy: {number}", flush=True)
        return
    started = perf_counter()
    signature = FingerprintIndex.source_signature(args.db)
    with closing(sqlite3.connect(args.db.resolve().as_uri() + '?mode=ro', uri=True)) as conn:
        index = build_prefix(conn) if args.prefix else FingerprintIndex(conn)
    if signature != FingerprintIndex.source_signature(args.db):
        raise RuntimeError('Baza zmieniła się podczas eksportu; powtórz po zakończeniu zapisu')
    output = args.db.with_suffix('.prefix.fp.npz' if args.prefix else '.fp.npz')
    index.save(output, args.db, kind=FingerprintIndex.prefix_kind() if args.prefix else 'full')
    print(f'{output}: {index.nbytes} bajtów tablic, {perf_counter() - started:.3f} s')


if __name__ == '__main__':
    main()
