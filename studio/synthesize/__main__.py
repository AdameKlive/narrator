"""Synteza tłumaczeń z lines.db; każdy ukończony wiersz jest checkpointem."""
from __future__ import annotations

import argparse
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import sqlite3

from shared import constants as C
from shared.models import VoiceConfig
from shared.progress import Reporter
from shared.synthesis import AudioCache, Synthesizer, synthesize_line
from studio.synthesize.omnivoice_backend import OmniVoiceBackend, OmniVoiceConfig
from studio.synthesize.elevenlabs import ElevenLabsBackend, CostConfirmationRequired, estimate_cost
from studio.synthesize.voxcpm_backend import VoxCPMBackend, VoxCPMConfig


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, required=True)
    parser.add_argument('--cache', type=Path, help='Katalog voice packa; domyślnie katalog bazy')
    parser.add_argument('--backend', choices=['omnivoice', 'voxcpm2', 'elevenlabs'], default='omnivoice')
    parser.add_argument('--voice', default=C.DEFAULT_VOICE,
                        help='OmniVoice/VoxCPM2: próbka głosu (własny albo za zgodą); ElevenLabs: ID głosu')
    parser.add_argument('--model-dir', type=Path)
    parser.add_argument('--device', choices=['cpu', 'cuda'], default='cuda', help='Tylko OmniVoice')
    parser.add_argument('--speed', type=float, default=1.0)
    parser.add_argument('--confirmed', action='store_true', help='Potwierdzenie orientacyjnego kosztu API')
    parser.add_argument('--api-key', help='ElevenLabs: klucz API; nadpisuje ELEVENLABS_API_KEY jeśli podany')
    parser.add_argument('--line-id', type=int, action='append')
    args = parser.parse_args(argv)
    if not args.db.is_file():
        parser.error('Baza nie istnieje')
    if not args.voice:
        parser.error('--voice jest wymagany')
    voice = VoiceConfig(backend=args.backend, voice_id=args.voice, speed=args.speed)
    backend: Synthesizer
    if args.backend == 'omnivoice':
        backend = OmniVoiceBackend(OmniVoiceConfig(model_dir=args.model_dir or Path(C.OMNIVOICE_MODEL_DIR),
                                                   device=args.device))
    elif args.backend == 'voxcpm2':
        backend = VoxCPMBackend(VoxCPMConfig(model_dir=args.model_dir or Path(C.VOXCPM_MODEL_DIR)))
    else:
        # --api-key ma pierwszeństwo nad zmienną środowiskową; zauważ, że
        # klucz podany przez CLI (a więc i przez GUI/QProcess) trafia do
        # listy procesów systemu - dopuszczalne dla lokalnego narzędzia
        # desktopowego, ale nie kopiuj tego wzorca do czegoś sieciowego.
        api_key = args.api_key or os.environ.get('ELEVENLABS_API_KEY', '')
        backend = ElevenLabsBackend(api_key, confirmed=args.confirmed)
    cache = AudioCache(args.cache or args.db.parent)
    with closing(sqlite3.connect(args.db)) as conn:
        rows = conn.execute("SELECT id, translation, original_ms FROM lines "
                            "WHERE translation IS NOT NULL AND trim(translation) != '' ORDER BY id").fetchall()
        selected = [row for row in rows if args.line_id is None or row[0] in args.line_id]
        if args.backend == 'elevenlabs':
            pending = {cache.key(text, voice, backend, duration): text
                       for _, text, duration in selected
                       if cache.lookup(cache.key(text, voice, backend, duration)) is None}
            cost = sum((estimate_cost(text) for text in pending.values()), Decimal(0))
            print(f'Szacowany koszt brakującego audio: {cost:.6f} USD (orientacyjny)', flush=True)
            if pending and not args.confirmed:
                raise CostConfirmationRequired('Uruchom z --confirmed po sprawdzeniu kosztu')
        failed: list[int] = []
        progress = Reporter('synteza', len(selected))
        for done, (line_id, _, _) in enumerate(selected, start=1):
            # Real crash 2026-10-13: VoxCPM2 dał ciszę na śmieciowej linii UI
            # "D) ▼▼" i wywalił syntezę po 1091 z 1355 linii. Jedna zła linia
            # nie może zatrzymać całej gry - pomijamy ją z flagą widoczną w Korekcie.
            try:
                result = synthesize_line(conn, line_id, cache, backend, voice)
            except (ValueError, RuntimeError) as exc:
                _mark_failed(conn, line_id)
                failed.append(line_id)
                print(f'{line_id}: POMINIĘTO - {exc}', flush=True)
                progress(done)
                continue
            print(f'{line_id}: {result.path} ({result.duration_ms} ms, cache={result.cached})')
            progress(done)
        if failed:
            print(f'Bez audio: {len(failed)} linii (flaga synthesis_failed w Korekcie): {failed}')
            raise SystemExit(1)


def _mark_failed(conn: sqlite3.Connection, line_id: int) -> None:
    """Linia bez audio - czyścimy audio_hash (mógł zostać po innym silniku albo
    skopiowanej bazie i wskazywać na nieistniejący plik) i dodajemy flagę QA."""
    flags = json.loads(conn.execute('SELECT qa_flags FROM lines WHERE id=?', (line_id,)).fetchone()[0] or '[]')
    flags = [flag for flag in flags if not flag.startswith('synthesis_')] + ['synthesis_failed']
    conn.execute('UPDATE lines SET audio_hash=NULL, duration_ms=NULL, qa_flags=? WHERE id=?',
                 (json.dumps(flags), line_id))
    conn.commit()


if __name__ == '__main__':
    main()
