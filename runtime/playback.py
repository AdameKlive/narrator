"""Ręczne uruchomienie M3: istniejący voice pack, odcisk live i odtwarzanie."""
from __future__ import annotations

import argparse
from collections.abc import Callable
from contextlib import ExitStack, closing
import logging
from pathlib import Path
import signal
import sqlite3
import sys
from threading import Event, Thread

from runtime.arbiter import Arbiter
from runtime.device_list import list_wasapi_outputs
from runtime.ducking import Ducker
from runtime.hotkeys import Hotkeys, HotkeyConfig
from runtime.player import Player, PlayerConfig
from runtime.tones import TonePlayer
from runtime.sources.engine_pipe import EnginePipeSource
from runtime.sources.feedback import FeedbackGuard, FeedbackConfig
from runtime.sources.marker import MarkerSource
from runtime.sources.fingerprint import FingerprintSource
from runtime.sources.ocr import OcrSource, ScreenRegion
from shared import constants as C
from shared.models import LineHit
from shared.pack import audio_path, DB_FILENAME, AUDIO_DIRNAME
from shared.synthesis import AudioCache


def play_hit(pack: Path, player: Player, hit: LineHit, overlay=None, *, fit_original: bool = False) -> None:
    """Połączenie SQLite powstaje w wątku odbiorcy. Linia bez gotowego audio jest
    pomijana z ostrzeżeniem (tryb LIVE z Piperem usunięty 2026-10-23 razem z Piperem).

    Log INFO na trafienie/odtworzenie - to jedyne "GUI" pierwszego testu ma:
    zakładka runtime czyta stdout tego procesu (docs/CLAUDE_GUI_FIRST_TEST_HANDOFF.md).

    `overlay` (2026-09-12, user: "tłumaczenie on screan... jak ma google
    tłumacz") - `OverlayController | None`, tylko źródło OCR wypełnia
    `hit.screen_box`, więc dla fingerprint ta gałąź po prostu się nie odpala.
    """
    timing: dict[str, float] = {}
    # Real bug 2026-11-06 (Bloodborne: "strasznie robotyczny lektor"): rozpoznanie przychodzi po
    # co najmniej 1,5 s oryginału, więc termin końca wymuszał tempo 1,15 prawie na każdej kwestii.
    if (fit_original and hit.original_duration_ms is not None and hit.original_duration_ms > 0
            and hit.original_elapsed_ms is not None):
        timing['finish_by'] = (hit.detected_at +
                               (hit.original_duration_ms - hit.original_elapsed_ms) / C.MS_PER_SECOND)
    logging.info('TRAFIENIE linia=%s pewność=%.3f wykryto=%.3f',
                 hit.line_id, hit.confidence, hit.detected_at)
    uri = (pack / DB_FILENAME).resolve().as_uri() + '?mode=ro'
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        row = conn.execute('SELECT audio_hash, translation FROM lines WHERE id=?', (hit.line_id,)).fetchone()
    if overlay is not None and hit.screen_box is not None and row is not None and row[1]:
        overlay.request_show(hit.screen_box, row[1])
    if row is None or not row[0]:
        logging.warning('POMINIĘTO linia=%s - brak gotowego audio (zrób syntezę tej linii)', hit.line_id)
        return
    path = audio_path(pack, row[0]).resolve()
    if not path.is_relative_to(pack.resolve() / AUDIO_DIRNAME):
        raise ValueError('Ścieżka audio wychodzi poza voice pack')
    if not path.is_file():
        raise FileNotFoundError(path)
    logging.info('ODTWARZAM linia=%s plik=%s', hit.line_id, path.name)
    if AudioCache(pack).lookup(row[0]) is not None:
        # M5 dopasował tempo; nie obcinamy ponownie oflagowanej wypowiedzi.
        player.play(path, **timing)
    else:
        player.play(path, original_duration_ms=hit.original_duration_ms, **timing)


def select_output(guard: FeedbackGuard) -> None:
    outputs = list_wasapi_outputs()
    names = {device.index: device.name for device in outputs}
    default = next((device.index for device in outputs if device.is_default), None)
    if default is not None:
        guard.select_output(default, set(names), names)


def tone_device(narrator_device: int | None, tones_device: int | None) -> int | None:
    """Indeks sounddevice dla dźwięków skrótów: None = jak lektor, -1 = wyjście systemowe."""
    index = narrator_device if tones_device is None else tones_device
    if index is None or index < 0:
        return None
    from runtime.sample_play import resolve_sounddevice_index
    name = {device.index: device.name for device in list_wasapi_outputs()}.get(index)
    return resolve_sounddevice_index(name) if name else None


def _log_volume(volume: float) -> None:
    # Ten format czyta GUI, żeby suwak nadążał za skrótem klawiszowym.
    logging.info('Głośność lektora: %.0f%%', volume * C.PERCENT_SCALE)


def _log_speed(speed: float) -> None:
    logging.info('Tempo lektora: %.2f', speed)


def _read_volume_commands(player: Player) -> None:
    """Wątek demon czytający `VOLUME <0.0-2.0>\\n` i `SPEED <0.8-1.5>\\n` ze stdin -
    jedyny kanał, jakim GUI (albo user ręcznie w konsoli) może zmienić głośność/tempo
    w locie, bo to osobny proces (docs/CLAUDE_GUI_FIRST_TEST_HANDOFF.md - GUI steruje
    wyłącznie przez CLI/stdio, nigdy przez import). Blokujące czytanie w wątku
    demonicznym - kończy się samo, gdy proces się kończy (stdin zamknięte albo proces ubity)."""
    commands = {'VOLUME ': (player.set_volume, _log_volume), 'SPEED ': (player.set_speed, _log_speed)}
    for line in sys.stdin:
        line = line.strip()
        for prefix, (setter, log) in commands.items():
            if not line.startswith(prefix):
                continue
            try:
                value = float(line.removeprefix(prefix).strip())
                setter(value)
                log(value)
            except ValueError as exc:
                logging.warning('Nieprawidłowa komenda %r: %s', line, exc)


def control_actions(player: Player, tones: TonePlayer) -> dict[str, Callable[[], None]]:
    """Skróty sterowania w grze (user 2026-10-28) - każdy z krótkim dźwiękiem, bo
    w pełnym ekranie gry nie widać żadnego okna Narratora."""
    def step(adjust: Callable[[float], float], get: Callable[[], float], delta: float,
             log: Callable[[float], None]) -> Callable[[], None]:
        def action() -> None:
            before = get()
            value = adjust(delta)
            log(value)
            tones.play('limit' if value == before else ('up' if delta > 0 else 'down'))
        return action

    def repeat() -> None:
        if player.replay_last():
            logging.info('POWTÓRKA ostatniej kwestii')
            tones.play('repeat')
        else:
            tones.play('limit')

    def mute() -> None:
        muted = player.toggle_mute()
        logging.info('Lektor %s', 'WYCISZONY (rozpoznawanie działa dalej)' if muted else 'WŁĄCZONY')
        tones.play('mute' if muted else 'unmute')

    def skip() -> None:
        player.skip()
        logging.info('POMINIĘTO bieżącą kwestię')
        tones.play('skip')

    return {
        'volume_up': step(player.adjust_volume, player.get_volume, C.PLAYER_VOLUME_STEP, _log_volume),
        'volume_down': step(player.adjust_volume, player.get_volume, -C.PLAYER_VOLUME_STEP, _log_volume),
        'speed_up': step(player.adjust_speed, player.get_speed, C.PLAYER_SPEED_STEP, _log_speed),
        'speed_down': step(player.adjust_speed, player.get_speed, -C.PLAYER_SPEED_STEP, _log_speed),
        'repeat': repeat, 'mute': mute, 'stop': skip,
    }


def _parse_hotkey(text: str) -> tuple[str, str]:
    action, sep, key = text.partition('=')
    if not sep or action not in C.M3_CONTROL_HOTKEYS:
        raise argparse.ArgumentTypeError(f'oczekiwano AKCJA=SKRÓT, akcje: {", ".join(C.M3_CONTROL_HOTKEYS)}')
    return action, key


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pack', type=Path)
    parser.add_argument('--source', choices=('fingerprint', 'ocr', 'mod', 'marker'), default='fingerprint',
                        help="'fingerprint' (domyślne) dla gier z dubbingiem, 'ocr' dla gier bez "
                             "dubbingu (napisy czytane z ekranu, wymaga --region-file), 'mod' - mod gry "
                             "z mods/ wysyła nazwę kwestii (wymaga --game-dir i --confirm-offline)")
    parser.add_argument('--also-ocr', action='store_true',
                        help="Tylko --source mod: dodatkowo czytaj notatki z ekranu (wymaga --region-file)")
    parser.add_argument('--game-dir', type=Path, help="Tylko --source mod: folder gry (skan anty-cheatu)")
    parser.add_argument('--confirm-offline', action='store_true',
                        help="Tylko --source mod: potwierdzam, że gram offline/single player")
    parser.add_argument('--region-file', type=Path,
                        help='Plik JSON {x,y,width,height} z tools/pick_screen_region.py - wymagany przy --source ocr')
    parser.add_argument('--ocr-stability-frames', type=int, default=C.OCR_STABILITY_FRAMES,
                        help=f'Tylko --source ocr. Ile kolejnych identycznych odczytów OCR zanim dopasujemy '
                             f'(domyślnie {C.OCR_STABILITY_FRAMES}) - niżej = szybsza reakcja, ale większe '
                             'ryzyko złapania jeszcze dopisującego się tekstu.')
    parser.add_argument('--game-process', required=True, help='Nazwa procesu, np. game.exe')
    parser.add_argument('--narrator-device', type=int, help='Indeks wyjścia WASAPI/PyAudioWPatch z M2')
    parser.add_argument('--all-apps', action='store_true', help='Świadomy ducking innych aplikacji')
    parser.add_argument('--no-ducking', action='store_true',
                        help='Nie ścisza gry na czas kwestii lektora (gra i lektor grają na pełnej głośności naraz)')
    parser.add_argument('--stop-hotkey', default=C.M3_STOP_HOTKEY)
    parser.add_argument('--quit-hotkey', default=C.M3_QUIT_HOTKEY)
    parser.add_argument('--hotkey', type=_parse_hotkey, action='append', default=[], metavar='AKCJA=SKRÓT',
                        help='Zmiana skrótu sterowania, np. repeat=ctrl+alt+r; pusty skrót wyłącza akcję')
    parser.add_argument('--fit-original', action='store_true',
                        help='Przyspieszaj lektora, żeby skończył razem z oryginałem (kosztem jakości)')
    parser.add_argument('--no-tones', action='store_true', help='Bez dźwięków potwierdzenia skrótów')
    parser.add_argument('--tones-device', type=int,
                        help='Indeks wyjścia WASAPI dźwięków skrótów; bez tego jak lektor, -1 = systemowe')
    parser.add_argument('--volume', type=float, default=C.PLAYER_VOLUME_DEFAULT,
                        help=f'Głośność startowa ({C.PLAYER_VOLUME_MIN}-{C.PLAYER_VOLUME_MAX})')
    parser.add_argument('--speed', type=float, default=C.PLAYER_SPEED_DEFAULT,
                        help=f'Tempo startowe lektora ({C.PLAYER_SPEED_MIN}-{C.PLAYER_SPEED_MAX})')
    parser.add_argument('--verify-waveform', action='store_true', help='Eksperymentalne rozpoznawanie; wymaga oryginalnych voice_ref')
    parser.add_argument('--prefix-index', type=Path, help='Dodatkowy indeks czystych początków')
    parser.add_argument('--save-hits', type=Path,
                        help='Diagnostyka: zapisuj tu 1,5 s dźwięku, który dał każde rozpoznanie (WAV)')
    parser.add_argument('--queue-size', type=int, default=C.PLAYER_QUEUE_MAX,
                        help=f'Ile kwestii może czekać w kolejce zanim najstarsze zaczną się nadpisywać '
                             f'(domyślnie {C.PLAYER_QUEUE_MAX})')
    parser.add_argument('--fade-ms', type=float, default=C.PLAYER_FADE_MS,
                        help=f'Fade-in/fade-out na granicy każdej kwestii, w ms (domyślnie {C.PLAYER_FADE_MS}, '
                             '0 = wyłączony)')
    parser.add_argument('--interrupt-current', action='store_true',
                        help='Nowa kwestia przerywa aktualnie odtwarzaną zamiast czekać w kolejce '
                             '(domyślnie: czeka - kolejka gra do końca w kolejności)')
    parser.add_argument('--overlay', action='store_true',
                        help="Nakładka AR: rysuje tłumaczenie na ekranie w miejscu oryginalnego "
                             "napisu (jak Google Tłumacz w aparacie) - tylko --source ocr, "
                             "wymaga PySide6.")
    parser.add_argument('--overlay-display-s', type=float, default=C.OVERLAY_DISPLAY_S,
                        help=f'Tylko --overlay. Ile sekund tłumaczenie zostaje na ekranie, jeśli nie '
                             f'nadejdzie kolejna kwestia (domyślnie {C.OVERLAY_DISPLAY_S})')
    args = parser.parse_args()
    if (args.source == 'ocr' or args.also_ocr) and args.region_file is None:
        parser.error("--source ocr wymaga --region-file (zapisz go tools/pick_screen_region.py --out region.json)")
    if args.source == 'mod' and (args.game_dir is None or not args.confirm_offline):
        parser.error("--source mod wymaga --game-dir i --confirm-offline (mody tylko w grze offline)")
    if args.overlay and args.source != 'ocr':
        parser.error("--overlay wymaga --source ocr (tylko OCR zna pozycję tekstu na ekranie)")
    logging.basicConfig(level=logging.INFO)
    logging.info(
        'START pack=%s gra=%s urządzenie=%s źródło=%s verify_waveform=%s prefix_index=%s all_apps=%s '
        'no_ducking=%s queue_size=%s fade_ms=%s interrupt_current=%s',
        args.pack, args.game_process, args.narrator_device, args.source, args.verify_waveform,
        args.prefix_index, args.all_apps, args.no_ducking, args.queue_size, args.fade_ms,
        args.interrupt_current)
    guard = FeedbackGuard(FeedbackConfig(narrator_device_index=args.narrator_device))
    if args.source not in ('fingerprint', 'marker'):
        # Wyjście wybierało dotąd tylko przechwytywanie dźwięku, którego mod i OCR nie używają.
        select_output(guard)
    if args.source == 'ocr':
        region = ScreenRegion.model_validate_json(args.region_file.read_text(encoding='utf-8'))
        logging.info('OCR region=%s stability_frames=%s', region, args.ocr_stability_frames)
        source = OcrSource(C.M3_SOURCE_PRIORITY, str(args.pack / DB_FILENAME), region,
                          stability_frames=args.ocr_stability_frames)
    elif args.source == 'marker':
        source = MarkerSource(C.MARKER_SOURCE_PRIORITY, str(args.pack / DB_FILENAME), guard)
    elif args.source == 'mod':
        source = EnginePipeSource(C.MOD_SOURCE_PRIORITY,
                                  C.PIPE_NAME_TEMPLATE.format(game_id=C.MOD_PIPE_GAME_ID),
                                  user_confirmed_offline=args.confirm_offline,
                                  db_path=str(args.pack / DB_FILENAME), game_path=args.game_dir, reconnect=True)
    else:
        source = FingerprintSource(C.M3_SOURCE_PRIORITY, str(args.pack / DB_FILENAME), guard=guard,
                                   verify_waveform=args.verify_waveform, prefix_index_path=args.prefix_index,
                                   save_hits_dir=args.save_hits)
    sources = [source]
    if args.also_ocr:
        region = ScreenRegion.model_validate_json(args.region_file.read_text(encoding='utf-8'))
        sources.append(OcrSource(C.M3_SOURCE_PRIORITY, str(args.pack / DB_FILENAME), region,
                                 stability_frames=args.ocr_stability_frames, notes_only=True))
    player = Player(guard=guard,
                    ducker=None if args.no_ducking else Ducker(target_process_only=not args.all_apps),
                    game_process_name=args.game_process,
                    config=PlayerConfig(queue_size=args.queue_size, fade_ms=args.fade_ms,
                                       interrupt_on_new=args.interrupt_current))
    try:
        player.set_volume(args.volume)
        player.set_speed(args.speed)
    except ValueError as exc:
        parser.error(str(exc))
    Thread(target=_read_volume_commands, args=(player,), daemon=True).start()

    qt_app = overlay_controller = None
    if args.overlay:
        try:
            from PySide6.QtWidgets import QApplication
            from runtime.overlay import OverlayController, TranslationOverlay
        except ImportError as exc:
            parser.error(f"--overlay wymaga PySide6 (pip install PySide6): {exc}")
        qt_app = QApplication.instance() or QApplication([str(args.pack)])
        overlay_controller = OverlayController(TranslationOverlay(), display_s=args.overlay_display_s)
        logging.info('Nakładka AR aktywna')

    arbiter = Arbiter(sources, lambda hit: play_hit(args.pack, player, hit, overlay_controller,
                                                    fit_original=args.fit_original))
    quit_event = Event()
    # CTRL_BREAK_EVENT (GUI Stop, docs/CLAUDE_GUI_FIRST_TEST_HANDOFF.md) dociera jako
    # SIGBREAK, nie SIGINT - bez własnego handlera Windows ubija proces od razu
    # (STATUS_CONTROL_C_EXIT), pomijając sprzątanie ExitStack (głośność zostaje ściszona).
    if hasattr(signal, 'SIGBREAK'):
        signal.signal(signal.SIGBREAK, lambda *_: quit_event.set())
    tones = TonePlayer(enabled=not args.no_tones, device=tone_device(args.narrator_device, args.tones_device))
    keys = Hotkeys({**control_actions(player, tones), 'quit': quit_event.set})
    bindings = {**C.M3_CONTROL_HOTKEYS, **dict(args.hotkey),
                'stop': args.stop_hotkey, 'quit': args.quit_hotkey}
    bindings = {action: key for action, key in bindings.items() if key.strip()}
    # Kolejność sprzątania: skróty, źródła/arbiter, odtwarzacz i głośność.
    with ExitStack() as stack:
        stack.callback(player.close)
        stack.callback(arbiter.stop)
        stack.callback(keys.stop)
        keys.configure(HotkeyConfig(bindings=bindings))
        logging.info('SKRÓTY %s', ', '.join(f'{action}={key}' for action, key in bindings.items()))
        arbiter.start()
        logging.info('GOTOWE - nasłuch aktywny')
        try:
            if qt_app is not None:
                # app.exec() blokuje wątek główny (potrzebne dla nakładki Qt) -
                # ten sam warunek stopu (quit_event) sprawdzamy timerem zamiast
                # bezpośredniego wait(), żeby pętla Qt w ogóle dostała okazję
                # przetworzyć zdarzenia (i dostarczyć SIGBREAK do Pythona -
                # bez okresowego powrotu do interpretera Qt by je połykał).
                from PySide6.QtCore import QTimer

                # Wyjątek z timera Qt (slot) NIE propaguje się normalnie przez
                # stos wywołań jak w zwykłej pętli - Qt tylko by go zalogował
                # i pętla by szła dalej. Zbieramy go i re-raise'ujemy PO
                # qt_app.exec(), żeby zachowanie (nonzero exit, sprzątanie
                # przez ExitStack) było identyczne z gałęzią bez nakładki.
                pending_error: list[BaseException] = []

                def _poll() -> None:
                    for error in (arbiter.error, player.error, keys.error):
                        if error is not None:
                            pending_error.append(error)
                            qt_app.exit(1)
                            return
                    if quit_event.is_set():
                        qt_app.quit()

                timer = QTimer()
                timer.timeout.connect(_poll)
                timer.start(int(C.LIVE_POLL_S * C.MS_PER_SECOND))
                qt_app.exec()
                if pending_error:
                    raise pending_error[0]
            else:
                while not quit_event.wait(C.LIVE_POLL_S):
                    for error in (arbiter.error, player.error, keys.error):
                        if error is not None:
                            raise error
        except KeyboardInterrupt:
            logging.info('ZATRZYMYWANIE - sygnał przerwania')
    logging.info('ZAKOŃCZONO - głośność i wątki posprzątane')


if __name__ == '__main__':
    main()
