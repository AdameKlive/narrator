"""Lektor do filmu z napisów: `python -m studio.video film.mkv [--subs napisy.srt] --voice lektor.wav`.

Kroki: napisy (wbudowane albo osobny .srt/.ass) -> lines.db z czasami ->
tłumaczenie (jeśli napisy nie są po polsku) -> synteza dopasowana do czasu
kwestii -> ścieżka "Polski - lektor" (oryginał ściszony) dopisana do nowego
.mkv bez rekompresji obrazu. Przerwane zadanie wznawia się tym samym
poleceniem - tłumaczenie i synteza pomijają gotowe kwestie.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from dataclasses import asdict
import json
from pathlib import Path

from shared import constants as C
from shared.db import connect
from studio.translate.glossary import Glossary
from studio.translate.pipeline import PENDING_FILTER_SQL, translate_all
from studio.video import mix
from studio.video.subtitles import Cue, looks_polish, pick_subtitle_stream, probe, read_cues


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('video', type=Path)
    parser.add_argument('--subs', type=Path, help='Osobny plik napisów (.srt/.ass/.vtt); domyślnie wbudowane')
    parser.add_argument('--subtitle-stream', type=int, help='Numer ścieżki napisów w filmie, od 0 '
                        '(domyślnie polska, potem angielska, potem pierwsza tekstowa)')
    parser.add_argument('--burned', action='store_true',
                        help='Napisy wypalone w obraz - odczyt OCR Windows (polski pakiet językowy)')
    parser.add_argument('--burned-band', type=float, default=C.VIDEO_BURNED_BAND_TOP,
                        help='Od jakiej wysokości kadru szukać napisów (0 = góra, 1 = dół)')
    parser.add_argument('--audio-stream', type=int, default=0, help='Numer ścieżki audio pod lektorem, od 0')
    parser.add_argument('--subtitle-lang', choices=['auto', 'pl', 'obcy'], default='auto',
                        help='pl = napisy już po polsku (bez tłumaczenia); auto = po tagu ścieżki i znakach')
    parser.add_argument('--translator', choices=['ollama', 'claude', 'none'], default='ollama')
    parser.add_argument('--model', help='Model tłumacza; puste = domyślny z constants.py')
    parser.add_argument('--glossary', type=Path, help='Glosariusz imion/terminów (JSON)')
    parser.add_argument('--backend', choices=['omnivoice', 'voxcpm2'], default='omnivoice')
    parser.add_argument('--voice', default=C.DEFAULT_VOICE, help='Próbka głosu lektora (własny albo za zgodą)')
    parser.add_argument('--model-dir', type=Path)
    parser.add_argument('--device', choices=['cpu', 'cuda'], default='cuda')
    parser.add_argument('--work', type=Path, help='Katalog roboczy (lines.db, audio); domyślnie <film>.narrator')
    parser.add_argument('--output', type=Path, help='Plik wynikowy; domyślnie <film>.lektor.mkv')
    parser.add_argument('--default-track', action='store_true', help='Lektor jako domyślna ścieżka audio')
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _parser()
    args = parser.parse_args(argv)
    if not args.video.is_file():
        parser.error(f'Nie ma pliku: {args.video}')
    if args.subs is not None and not args.subs.is_file():
        parser.error(f'Nie ma pliku napisów: {args.subs}')
    if not Path(args.voice).is_file():
        parser.error(f'Nie ma próbki głosu: {args.voice}')
    work = args.work or args.video.with_name(args.video.stem + '.narrator')
    output = args.output or args.video.with_name(args.video.stem + '.lektor.mkv')
    if output.suffix.lower() != '.mkv':
        parser.error('Wynik musi być .mkv (Matroska przyjmie każdą ścieżkę oryginału bez rekompresji)')
    if output.resolve() == args.video.resolve():
        parser.error('Wynik nie może nadpisać filmu źródłowego')
    work.mkdir(parents=True, exist_ok=True)
    db_path = work / 'lines.db'

    info = probe(args.video)
    audio_streams = info.of_kind('audio')
    audio = None
    if audio_streams:
        if not 0 <= args.audio_stream < len(audio_streams):
            parser.error(f'Film nie ma ścieżki audio nr {args.audio_stream} (jest {len(audio_streams)})')
        audio = audio_streams[args.audio_stream]
    else:
        # Np. pobrane z CDA: obraz i dźwięk to osobne pliki.
        print('Film nie ma dźwięku - ścieżka lektora bez oryginału pod spodem', flush=True)
    if not 0 < args.burned_band < 1:
        parser.error('--burned-band musi być między 0 a 1')

    if args.burned:
        from studio.video.burned import read_burned_cues
        cues = read_cues_cached(work / 'burned_cues.json',
                                lambda: read_burned_cues(args.video, args.burned_band,
                                                         progress=lambda text: print(text, flush=True)))
        language = None
        print('Napisy: wypalone w obraz (OCR Windows)', flush=True)
    elif args.subs is not None:
        cues, language = read_cues(args.subs), None
        print(f'Napisy: {args.subs.name}', flush=True)
    else:
        stream = pick_subtitle_stream(info, args.subtitle_stream)
        cues, language = read_cues(args.video, stream), stream.language
        print(f'Napisy: ścieżka 0:{stream.index} ({stream.codec}, {language or "bez języka"}'
              f'{", " + stream.title if stream.title else ""})', flush=True)
    if not cues:
        raise SystemExit('Napisy nie zawierają żadnej kwestii do przeczytania')
    if args.subtitle_lang == 'auto':
        polish = language in C.VIDEO_POLISH_LANGUAGE_TAGS if language else looks_polish(cues)
    else:
        polish = args.subtitle_lang == 'pl'
    print(f'Kwestii: {len(cues)}, napisy {"po polsku - bez tłumaczenia" if polish else "do przetłumaczenia"}',
          flush=True)

    conn = connect(db_path)
    try:
        added = mix.import_cues(conn, cues, already_polish=polish)
        print(f'Baza: {db_path} (nowych kwestii: {added})', flush=True)
        pending = conn.execute(f'SELECT COUNT(*) FROM lines WHERE {PENDING_FILTER_SQL}').fetchone()[0]
        if pending:
            if args.translator == 'none':
                raise SystemExit(f'{pending} kwestii bez tłumaczenia, a wybrano --translator none')
            from studio.translate.__main__ import _make_translator
            translator = _make_translator(args.translator, args.model, None)
            print(f'Tłumaczenie {pending} kwestii ({args.translator})...', flush=True)
            report = translate_all(conn, translator, glossary=Glossary.load(args.glossary) if args.glossary else None,
                                   on_line=lambda done, total, result: print(
                                       f'{done}/{total} | {result.translation}\n'
                                       f'@postep tlumaczenie {done} {total}', flush=True))
            print(f'Przetłumaczono {report.lines} (do korekty: {report.flagged})', flush=True)
    finally:
        conn.close()

    _synthesize(args, db_path, work)

    conn = connect(db_path)
    try:
        placements, missing = mix.plan_placements(conn, work)
    finally:
        conn.close()
    if not placements:
        raise SystemExit('Żadna kwestia nie ma audio lektora - sprawdź log syntezy')
    lektor, envelope = work / 'lektor.wav', work / 'duck.wav'
    mix.write_lektor_track(placements, lektor)
    last = placements[-1]
    total_ms = max(info.duration_ms or 0, last.start_ms + last.duration_ms) + C.VIDEO_DUCK_HOLD_MS
    if audio is not None:
        mix.write_envelope(mix.duck_envelope(placements, total_ms), envelope)
    print('Miks i zapis filmu (obraz bez rekompresji)...', flush=True)
    mix.mux(args.video, info, audio, lektor, envelope, output, make_default=args.default_track)
    print(mix.dump_summary(mix.summary(placements, missing)))
    print(f'Gotowe: {output}')


def read_cues_cached(path: Path, read: Callable[[], list[Cue]]) -> list[Cue]:
    """OCR całego filmu trwa minuty - wynik zapisany obok bazy, wznowienie go nie powtarza.
    Plik można poprawić ręcznie (literówka OCR) i puścić ponownie."""
    if path.is_file():
        print(f'Napisy z OCR wczytane z {path} (usuń plik, żeby odczytać ponownie)', flush=True)
        return [Cue(**item) for item in json.loads(path.read_text('utf-8'))]
    cues = read()
    path.write_text(json.dumps([asdict(cue) for cue in cues], ensure_ascii=False, indent=1), 'utf-8')
    return cues


def _synthesize(args: argparse.Namespace, db_path: Path, work: Path) -> None:
    """Ta sama synteza co zakładka Synteza - jedna zła kwestia nie zatrzymuje filmu."""
    from studio.synthesize.__main__ import main as synthesize
    argv = ['--db', str(db_path), '--cache', str(work), '--backend', args.backend, '--device', args.device]
    if args.voice:
        argv += ['--voice', args.voice]
    if args.model_dir:
        argv += ['--model-dir', str(args.model_dir)]
    try:
        synthesize(argv)
    except SystemExit as exc:
        if exc.code not in (0, 1, None):
            raise
        if exc.code == 1:
            print('Część kwestii bez audio - film powstanie bez nich (lista wyżej)', flush=True)


if __name__ == '__main__':
    main()
