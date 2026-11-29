"""Budowa wznawialnego indeksu offline (sekcje 3 i 11 briefu)."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from pydantic import BaseModel
import soundfile as sf

from shared import constants as C
from shared.progress import Reporter
from shared.db import connect
from shared.fingerprint import augment, landmarks, read_audio


class IndexReport(BaseModel):
    """Liczba zapisanych i pominiętych klipów w tym przebiegu."""

    indexed: int = 0
    skipped: int = 0
    skipped_no_text: int = 0
    fingerprints: int = 0


def build_fingerprints_for_clip(audio_path: Path, line_id: int,
                                augment_variants: bool = False) -> list[tuple[int, int, int]]:
    """Zwraca (hash, line_id, offset_ms), używając wspólnego algorytmu.

    augment_variants=True: dodatkowo generuje "zahartowane" kopie klipu
    (patrz FP_AUGMENT_LEVELS) i łączy ich odciski - gra potrafi odtworzyć tę
    samą kwestię wyraźnie ciszej i z podniesionym szumem tła (potwierdzone
    pomiarem na Borderlands, docs/M1_LIVE_VALIDATION.md), a czysty wzorzec
    sam w sobie tego nie łapie. Każdy wariant to osobne ziarno RNG (deterministyczne).
    """
    samples = read_audio(audio_path, C.FINGERPRINT_WINDOW_S)
    if not augment_variants:
        return [(key, line_id, offset) for key, offset in landmarks(samples)]
    result: set[tuple[int, int]] = set()
    for index, (gain_db, noise_std) in enumerate(C.FP_AUGMENT_LEVELS):
        rng = np.random.default_rng(C.FP_AUGMENT_SEED + index)
        variant = augment(samples, gain_db, noise_std, rng)
        result.update(landmarks(variant))
    return [(key, line_id, offset) for key, offset in sorted(result)]


def build_index(audio_dir: Path, db_path: Path, require_text: bool = False,
                augment_variants: bool = False) -> IndexReport:
    """Indeksuje katalog rekurencyjnie; checkpoint obejmuje dane i znacznik.

    Klucz to pełna ścieżka voice_ref. Istniejące linie zachowują tekst i ID.
    Zmiana zawartości lub wersji algorytmu wymusza zastąpienie odcisków.
    Błąd cofa tylko niezatwierdzoną partię; kolejny przebieg ją ponawia.

    require_text=True (dla pełnego korpusu gry, PO uruchomieniu import_result.py):
    klipy bez dopasowanej kwestii (source_text puste - osierocone przez import,
    czyli ambient/SFX/muzyka błędnie zebrane przez ekstrakcję jako "voice") są
    pomijane przy odciskach - to nie dialog, więc nie ma czego dublować, a same
    tylko generują fałszywe trafienia (potwierdzone na Borderlands: 44,7% klipów,
    37% odcisków w indeksie - patrz docs/M1_LIVE_VALIDATION.md). Nadal trafiają
    do lines/fingerprint_clips (checkpoint), ale bez wpisów w fingerprints.
    Domyślnie False, bo ta funkcja indeksuje też samodzielne klipy testowe/pomiarowe
    bez żadnego importu tekstu (patrz tests/test_fingerprint.py) - tam brak tekstu
    nie oznacza "nie dialog", tylko "tekst nie był jeszcze potrzebny".
    """
    if not audio_dir.is_dir():
        raise NotADirectoryError(audio_dir)
    paths = sorted(p for p in audio_dir.rglob("*") if p.suffix.lower() in C.FP_AUDIO_EXTENSIONS)
    report = IndexReport()
    conn = connect(db_path)
    progress = Reporter('odcisk', len(paths))
    try:
        for done, path in enumerate(paths, start=1):
            progress(done - 1)
            voice_ref = str(path.resolve())
            text_row = conn.execute('SELECT source_text FROM lines WHERE voice_ref=?', (voice_ref,)).fetchone()
            # Checkpoint opisuje także konfigurację. Sam hash pliku + ręcznie
            # zmieniana wersja pomijały np. przejście z/na --augment-variants.
            configuration = {
                'algorithm': C.FP_ALGORITHM_VERSION,
                'sample_rate': C.FINGERPRINT_SAMPLE_RATE_HZ,
                'window_s': C.FINGERPRINT_WINDOW_S,
                'parameters': [C.FP_FFT_SIZE, C.FP_HOP_SIZE, C.FP_PEAK_FREQ_RADIUS,
                               C.FP_PEAK_TIME_RADIUS, C.FP_PEAK_RELATIVE_FLOOR,
                               C.FP_MIN_FREQ_BIN, C.FP_FANOUT, C.FP_MIN_PAIR_FRAMES,
                               C.FP_MAX_PAIR_FRAMES],
                'require_text': require_text,
                'has_required_text': bool(text_row and (text_row[0] or '').strip()) if require_text else None,
                'augment': augment_variants,
                'augment_levels': C.FP_AUGMENT_LEVELS if augment_variants else None,
                'augment_seed': C.FP_AUGMENT_SEED if augment_variants else None,
            }
            signature = (json.dumps(configuration, sort_keys=True) + ':'
                         + hashlib.sha256(path.read_bytes()).hexdigest())
            saved = conn.execute(
                "SELECT signature FROM fingerprint_clips WHERE voice_ref=?", (voice_ref,)
            ).fetchone()
            if saved and saved[0] == signature:
                report.skipped += 1
                continue
            info = sf.info(path)
            duration_ms = round(info.duration * C.MS_PER_SECOND)
            row = conn.execute("SELECT id FROM lines WHERE voice_ref=?", (voice_ref,)).fetchone()
            if row is None:
                cursor = conn.execute(
                    "INSERT INTO lines(source_text,normalized,voice_ref,original_ms,kind) VALUES(?,?,?,?,?)",
                    ("", "", voice_ref, duration_ms, "dialog"),
                )
                assert cursor.lastrowid is not None
                line_id = cursor.lastrowid
            else:
                line_id = int(row[0])
                conn.execute("UPDATE lines SET original_ms=? WHERE id=?", (duration_ms, line_id))
            source_text = conn.execute("SELECT source_text FROM lines WHERE id=?", (line_id,)).fetchone()[0]
            if require_text and not (source_text or "").strip():
                # Klip bez dopasowanej kwestii (osierocony przez import_result.py) to
                # nie dialog do zdubbingowania - ambient/SFX/muzyka błędnie zebrane przez
                # ekstrakcję jako "voice". Fingerprinting takich klipów tylko zaśmieca
                # indeks (potwierdzone: 44,7% klipów w Borderlands, 37% odcisków w
                # indeksie - patrz docs/M1_LIVE_VALIDATION.md) i generuje fałszywe
                # trafienia o wysokiej liczbie głosów na przypadkowym szumie/ciszy.
                conn.execute("DELETE FROM fingerprints WHERE line_id=?", (line_id,))
                conn.execute(
                    "INSERT OR REPLACE INTO fingerprint_clips VALUES(?,?,?)",
                    (voice_ref, signature, line_id),
                )
                report.skipped_no_text += 1
                if report.skipped_no_text % C.STUDIO_CHECKPOINT_ITEMS == 0:
                    conn.commit()
                continue
            fingerprints = build_fingerprints_for_clip(path, line_id, augment_variants=augment_variants)
            conn.execute("DELETE FROM fingerprints WHERE line_id=?", (line_id,))
            conn.executemany("INSERT INTO fingerprints VALUES(?,?,?)", fingerprints)
            conn.execute(
                "INSERT OR REPLACE INTO fingerprint_clips VALUES(?,?,?)",
                (voice_ref, signature, line_id),
            )
            report.indexed += 1
            report.fingerprints += len(fingerprints)
            if report.indexed % C.STUDIO_CHECKPOINT_ITEMS == 0:
                conn.commit()
        conn.commit()
        progress(len(paths))
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()
    return report


def prune_popular_hashes(db_path: Path) -> int:
    """Usuwa hashe-"stop words" (>FP_MAX_HASH_OCCURRENCES wystąpień) - zbyt
    generyczne (wspólne formanty/bas wielu różnych kwestii), nie niosą sygnału
    rozróżniającego, tylko puchną indeks i spowalniają dopasowanie (na pełnym
    korpusie Borderlands 5,4% hashy odpowiadało za 52% indeksu, pojedyncze
    zapytanie okna zwracało ~975 tys. wierszy - realny crash bufora WASAPI na
    żywo, patrz docs/M1_LIVE_VALIDATION.md). Idempotentne - bezpieczne do
    ponownego uruchomienia.
    """
    conn = connect(db_path)
    try:
        before = conn.execute("SELECT COUNT(*) FROM fingerprints").fetchone()[0]
        conn.execute(
            "DELETE FROM fingerprints WHERE hash IN "
            "(SELECT hash FROM fingerprints GROUP BY hash HAVING COUNT(*) > ?)",
            (C.FP_MAX_HASH_OCCURRENCES,),
        )
        conn.commit()
        after = conn.execute("SELECT COUNT(*) FROM fingerprints").fetchone()[0]
        return before - after
    finally:
        conn.close()


def main() -> None:
    """CLI Studio: katalog oryginalnych klipów oraz docelowe lines.db."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio_dir", type=Path)
    parser.add_argument("--db", type=Path, default=Path("lines.db"))
    parser.add_argument("--require-text", action="store_true",
                         help="Pomiń odciski dla klipów bez dopasowanej kwestii (uruchom po import_result.py)")
    parser.add_argument("--prune-popular-hashes", action="store_true",
                         help="Po zbudowaniu usuń hashe-'stop words' zaśmiecające indeks (patrz prune_popular_hashes)")
    parser.add_argument("--augment-variants", action="store_true",
                         help="Indeksuj dodatkowo kilka 'zahartowanych' (cichszych/zaszumionych) wariantów każdego klipu (patrz FP_AUGMENT_LEVELS)")
    args = parser.parse_args()
    report = build_index(args.audio_dir, args.db, require_text=args.require_text,
                         augment_variants=args.augment_variants)
    if args.prune_popular_hashes:
        removed = prune_popular_hashes(args.db)
        print(f"Usunięto {removed} odcisków popularnych hashy.")
    print(report.model_dump_json(indent=2))


if __name__ == "__main__":
    main()
