from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from runtime.errors import CleanupError
from runtime.arbiter import Arbiter
from runtime.ducking import Ducker, DuckingConfig
from runtime.hotkeys import Hotkeys, HotkeyConfig
from runtime.player import Player, PlayerConfig, _apply_fade, map_output
from runtime.playback import _read_volume_commands
from runtime.sources.feedback import FeedbackGuard, FeedbackConfig
from runtime.tempo import prepare_audio
from shared.models import LineHit
from shared import constants as C


def hit(line: int, confidence: float = .5, source: str = 'test') -> LineHit:
    return LineHit(line, confidence, 10., source, 1000, 'A')


def test_arbiter_priority_confidence_dedup_expiry() -> None:
    now = [0.]
    arbiter = Arbiter([], lambda h: None, clock=lambda: now[0])
    assert arbiter.resolve([(1, hit(1, 1)), (2, hit(2, .1))]).line_id == 2
    assert arbiter.resolve([(2, hit(2)), (1, hit(1))]).line_id == 1
    assert arbiter.resolve([(100, hit(2))]) is None
    now[0] = C.LINE_DEDUP_WINDOW_S
    assert arbiter.resolve([(1, hit(1, .2)), (1, hit(2, .8))]).line_id == 2
    assert 1 not in arbiter._last


class Source:
    def __init__(self, name: str, priority: int, events: list[LineHit]) -> None:
        self.name, self.priority, self.hits = name, priority, events
        self.stopped = False

    def start(self) -> None:
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True

    def events(self) -> Iterator[LineHit]:
        yield from self.hits


def test_arbiter_multiple_sources_restart() -> None:
    found = []
    sources = [Source('low', 1, [hit(1, 1)]), Source('high', 2, [hit(2, .1)])]
    arbiter = Arbiter(sources, found.append)
    for _ in range(2):
        arbiter.start()
        arbiter.wait()
        arbiter.stop()
    assert [h.line_id for h in found] == [2, 2]
    assert all(s.stopped for s in sources)


def test_arbiter_errors_and_duplicate_names() -> None:
    with pytest.raises(ValueError):
        Arbiter([Source('x', 1, []), Source('x', 2, [])], lambda h: None)
    def fail(h: LineHit) -> None:
        raise RuntimeError('callback')
    arbiter = Arbiter([Source('x', 1, [hit(1)])], fail)
    arbiter.start()
    with pytest.raises(RuntimeError, match='callback'):
        arbiter.wait()
    arbiter.stop()


@pytest.mark.parametrize('tempo', [C.TEMPO_MIN_RATIO, C.TEMPO_MAX_RATIO])
def test_tempo_pitch_and_duration(tempo: float) -> None:
    rate = 24000
    samples = np.sin(2*np.pi*440*np.arange(rate)/rate).astype(np.float32)
    result = prepare_audio(samples, rate, tempo=tempo)
    assert len(result) == round(rate/tempo)
    middle = result[2048:-2048]
    peak = np.fft.rfftfreq(len(middle), 1/rate)[np.argmax(abs(np.fft.rfft(middle)))]
    assert abs(peak-440) < 3
    assert np.isfinite(result).all()


def test_tempo_float_step_does_not_overrun_spectrum() -> None:
    # Regresja (synteza BL2): 17664 próbek = 70 ramek STFT, przy 1.15 arange dawał krok 69.0.
    samples = np.random.default_rng(0).standard_normal(17664).astype(np.float32)
    assert len(prepare_audio(samples, 24000, tempo=C.TEMPO_MAX_RATIO)) == round(17664/C.TEMPO_MAX_RATIO)


def test_tempo_limits_stereo_short_empty() -> None:
    samples = np.ones((24000, 2), dtype=np.float32)
    assert prepare_audio(samples, 24000, original_duration_ms=500).shape == (12000, 2)
    np.testing.assert_array_equal(prepare_audio(samples, 24000), samples)
    for length in [0, 1, 8, 100]:
        result = prepare_audio(samples[:length], 24000, tempo=1.1)
        assert result.shape == (round(length/1.1), 2)
        assert np.isfinite(result).all()


@pytest.mark.parametrize('kwargs', [{'tempo': .8}, {'tempo': float('nan')},
                                   {'original_duration_ms': 0}])
def test_tempo_invalid(kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        prepare_audio(np.ones(100, dtype=np.float32), 24000, **kwargs)


class Backend:
    def __init__(self, guard: FeedbackGuard | None = None) -> None:
        self.guard = guard
        self.streams: list[Any] = []
        self.fail_open = False
        self.fail_write = False
        self.entered, self.release = Event(), Event()
        self.block = False
        self.states: list[bool] = []
        self.attempts: list[Any] = []

    def query_devices(self) -> list[dict[str, Any]]:
        return [{'name': 'Narrator', 'max_output_channels': 2, 'hostapi': 0}]

    def query_hostapis(self) -> list[dict[str, str]]:
        return [{'name': 'Windows WASAPI'}]

    def OutputStream(self, **kwargs: Any) -> Any:
        self.attempts.append(kwargs['device'])
        if self.fail_open and kwargs['device'] is not None:
            raise RuntimeError('open')
        backend = self
        class Stream:
            device = kwargs['device']
            closed = False
            aborted = False
            stopped = False
            writes = 0
            def start(self) -> None:
                pass
            def write(self, data: np.ndarray) -> bool:
                self.writes += 1
                if backend.guard:
                    backend.states.append(backend.guard.state()[0])
                backend.entered.set()
                if backend.block:
                    assert backend.release.wait(2)
                if backend.fail_write:
                    raise RuntimeError('write')
                return False
            def stop(self) -> None:
                self.stopped = True
            def abort(self) -> None:
                self.aborted = True
            def close(self) -> None:
                self.closed = True
        stream = Stream()
        self.streams.append(stream)
        return stream


def guard_output() -> FeedbackGuard:
    guard = FeedbackGuard(FeedbackConfig(narrator_device_index=9))
    guard.select_output(5, {5, 9}, {5: 'Game', 9: 'Narrator'})
    return guard


def loader(path: Path) -> tuple[np.ndarray, int]:
    return np.ones((2400, 1), dtype=np.float32), 24000


@pytest.mark.parametrize('fallback', [False, True])
def test_player_routing_confirmation_and_fallback(fallback: bool) -> None:
    guard = guard_output()
    backend = Backend(guard)
    backend.fail_open = fallback
    player = Player(guard=guard, backend=backend, loader=loader)
    try:
        player.play(Path('voice'))
        player.wait()
        assert backend.attempts == [0]  # wybrane wyjście albo cisza, nigdy samowolne domyślne
        assert backend.states == [] if fallback else (backend.states and all(backend.states))
        assert fallback or backend.streams[0].closed
        assert not guard.state()[0]  # Po zamknięciu znów obowiązuje ogon.
    finally:
        player.close()


def test_player_interrupt_queue_bound_and_restart() -> None:
    """interrupt_on_new=True (opcja, NIE domyślne zachowanie od 2026-09-11) -
    nowa kwestia przerywa aktualnie odtwarzaną, zamiast czekać w kolejce."""
    backend = Backend()
    backend.block = True
    loaded = []
    def load(path: Path) -> tuple[np.ndarray, int]:
        loaded.append(path.name)
        return loader(path)
    player = Player(backend=backend, loader=load,
                    config=PlayerConfig(queue_size=2, interrupt_on_new=True))
    try:
        player.play(Path('first'))
        assert backend.entered.wait(2)
        for name in ['dropped', 'second', 'third']:
            player.play(Path(name))
        backend.release.set()
        player.wait()
        assert loaded == ['first', 'second', 'third']
        assert backend.streams[0].aborted
        player.stop()
        player.play(Path('restart'))
        player.wait()
        assert loaded[-1] == 'restart'
    finally:
        backend.release.set()
        player.close()


def test_player_default_does_not_interrupt_queued_playback() -> None:
    """Real bug 2026-09-11 (user: "z kolejką nadal jest problem bo szybko
    przeskakuje na aktualny tekst") - domyślnie (interrupt_on_new=False) nowa
    kwestia NIE przerywa aktualnie odtwarzanej, czeka w kolejce - inaczej
    kolejkowanie do 20 audio nie miałoby sensu (i tak by zawsze skakało na
    najnowszą)."""
    backend = Backend()
    loaded = []
    def load(path: Path) -> tuple[np.ndarray, int]:
        loaded.append(path.name)
        return loader(path)
    player = Player(backend=backend, loader=load, config=PlayerConfig(queue_size=5))
    try:
        player.play(Path('first'))
        player.play(Path('second'))
        player.play(Path('third'))
        player.wait()
        assert loaded == ['first', 'second', 'third']  # wszystkie, w kolejności
        assert not any(stream.aborted for stream in backend.streams)  # żadna nie przerwana
    finally:
        player.close()


def test_player_set_volume_scales_written_blocks() -> None:
    """User (2026-09-11): głośność lektora, zmienialna w locie. Sprawdzamy, że
    Player faktycznie skaluje amplitudę zapisywaną do strumienia, nie tylko
    przyjmuje wartość bez efektu."""
    written: list[np.ndarray] = []

    class Stream:
        device = None
        def start(self) -> None: pass
        def write(self, data: np.ndarray) -> bool:
            written.append(data.copy())
            return False
        def stop(self) -> None: pass
        def abort(self) -> None: pass
        def close(self) -> None: pass

    class VolumeBackend:
        def OutputStream(self, **kwargs: Any) -> Any:
            return Stream()

    def two_blocks(path: Path) -> tuple[np.ndarray, int]:
        return np.ones((C.PLAYER_BLOCK_FRAMES * 2, 1), dtype=np.float32), 24000

    player = Player(backend=VolumeBackend(), loader=two_blocks, config=PlayerConfig(fade_ms=0))
    player.set_volume(0.5)
    assert player.get_volume() == 0.5
    try:
        player.play(Path('voice'))
        player.wait()
    finally:
        player.close()

    assert written
    assert all(np.allclose(block, 0.5) for block in written)


def test_apply_fade_ramps_start_and_end_leaves_middle_untouched() -> None:
    """User (2026-09-11): "płynne przejścia między jednym audio a drugim" -
    fade-in/fade-out (declick) na granicach klipu, środek bez zmian."""
    rate = 24000
    data = np.ones((rate, 1), dtype=np.float32)  # 1s klipu
    faded = _apply_fade(data, rate, fade_ms=20)
    fade_samples = int(rate * 20 / 1000)

    assert faded[0, 0] == 0.0  # start od ciszy...
    assert 0.0 < faded[fade_samples // 2, 0] < 1.0  # ...płynnie rośnie...
    assert np.isclose(faded[fade_samples, 0], 1.0, atol=1e-3)  # ...i dochodzi do pełnej głośności
    assert np.allclose(faded[fade_samples:-fade_samples], 1.0)  # środek nietknięty
    assert np.isclose(faded[-fade_samples - 1, 0], 1.0, atol=1e-3)
    assert faded[-1, 0] == 0.0  # koniec wygasa do ciszy


def test_apply_fade_is_raised_cosine_not_linear() -> None:
    """Real bug 2026-09-12 (user, po prawdziwym przejściu gry): "50ms
    ustawione, a i tak słychać mocno jak się odpala" - rampa LINIOWA brzmi
    dla ucha jak nagłe wejście (głośność jest odbierana logarytmicznie).
    Raised-cosine rośnie WOLNIEJ na starcie niż liniowa - sprawdzamy, że
    faktycznie tak jest, nie że rampa istnieje w ogóle."""
    rate = 24000
    data = np.ones((rate, 1), dtype=np.float32)
    faded = _apply_fade(data, rate, fade_ms=20)
    fade_samples = int(rate * 20 / 1000)

    quarter = fade_samples // 4
    linear_equivalent = quarter / fade_samples  # 0,25 - gdzie byłaby liniowa rampa w tym miejscu
    assert faded[quarter, 0] < linear_equivalent  # raised-cosine w 1/4 drogi jest CISZEJ niż liniowa


def test_apply_fade_short_clip_no_crash() -> None:
    """Klip krótszy niż 2x fade nie powinien wywalić się na ujemnej/zerowej długości."""
    data = np.ones((5, 1), dtype=np.float32)
    faded = _apply_fade(data, rate=24000, fade_ms=20)
    assert faded.shape == data.shape


def test_player_config_fade_ms_flows_through_to_playback() -> None:
    """User: fade w GUI ma być konfigurowalny per sesja - sprawdzamy, że
    PlayerConfig.fade_ms faktycznie steruje tym, co trafia do strumienia,
    nie tylko istnieje jako pole bez efektu."""
    written: list[np.ndarray] = []

    class Stream:
        device = None
        def start(self) -> None: pass
        def write(self, data: np.ndarray) -> bool:
            written.append(data.copy())
            return False
        def stop(self) -> None: pass
        def abort(self) -> None: pass
        def close(self) -> None: pass

    class FadeBackend:
        def OutputStream(self, **kwargs: Any) -> Any:
            return Stream()

    def one_block(path: Path) -> tuple[np.ndarray, int]:
        return np.ones((C.PLAYER_BLOCK_FRAMES, 1), dtype=np.float32), 24000

    player = Player(backend=FadeBackend(), loader=one_block, config=PlayerConfig(fade_ms=0))
    try:
        player.play(Path('voice'))
        player.wait()
    finally:
        player.close()

    assert written and np.allclose(written[0], 1.0)  # fade_ms=0 - bez rampy


def test_read_volume_commands_applies_valid_lines_and_ignores_junk(monkeypatch: Any) -> None:
    import io
    player = Player(backend=Backend(), loader=loader)
    stdin = io.StringIO("garbage\nVOLUME 0.3\nVOLUME not-a-number\nVOLUME 1.7\n")
    monkeypatch.setattr('sys.stdin', stdin)
    try:
        _read_volume_commands(player)  # nie jest wątkiem tu - stdin się wyczerpuje i funkcja wraca
        assert player.get_volume() == 1.7
    finally:
        player.close()


def test_player_set_volume_rejects_out_of_range() -> None:
    player = Player(backend=Backend(), loader=loader)
    try:
        with pytest.raises(ValueError):
            player.set_volume(C.PLAYER_VOLUME_MAX + 0.1)
        with pytest.raises(ValueError):
            player.set_volume(C.PLAYER_VOLUME_MIN - 0.1)
        assert player.get_volume() == C.PLAYER_VOLUME_DEFAULT  # odrzucone - bez zmian
    finally:
        player.close()


def test_player_error_cleanup() -> None:
    guard = guard_output()
    backend = Backend(guard)
    backend.fail_write = True
    player = Player(guard=guard, backend=backend, loader=loader)
    try:
        player.play(Path('voice'))
        with pytest.raises(RuntimeError, match='write'):
            player.wait()
        assert backend.streams[0].closed
        assert guard._playing == 0
    finally:
        player.close()


def test_mapping_ambiguous_and_guard_owns_selection() -> None:
    guard = guard_output()
    backend = Backend()
    assert map_output(guard, backend.query_devices()*2, backend.query_hostapis()) is None
    assert map_output(guard, backend.query_devices(), [{'name': 'MME'}]) is None
    with pytest.raises(ValueError):
        Player('Other', guard=guard)
    with pytest.raises(ValueError):
        PlayerConfig(queue_size=C.PLAYER_QUEUE_MAX + 1)


class Volume:
    def __init__(self, level: float) -> None:
        self.level = level
        self.values: list[float] = []
        self.fail = False
    def GetMasterVolume(self) -> float:
        return self.level
    def SetMasterVolume(self, value: float, _: Any) -> None:
        if self.fail:
            raise RuntimeError('volume')
        self.level = value
        self.values.append(value)


def session(name: str, level: float, pid: int) -> Any:
    return SimpleNamespace(Process=SimpleNamespace(name=lambda: name, pid=pid),
                           SimpleAudioVolume=Volume(level))


@pytest.mark.parametrize('only_game', [True, False])
def test_ducking_scope_fade_restore(only_game: bool) -> None:
    from os import getpid
    sessions = [session('GAME.exe', .8, -1), session('Discord.exe', .6, -2),
                session('Narrator.exe', .9, getpid())]
    sleeps = []
    ducker = Ducker(only_game, sessions=lambda: nullcontext(sessions), sleeper=sleeps.append)
    ducker.duck('game.exe')
    assert sessions[0].SimpleAudioVolume.level == pytest.approx(.8*C.DUCKING_LEVEL)
    assert sessions[1].SimpleAudioVolume.level == pytest.approx(.6*(1 if only_game else C.DUCKING_LEVEL))
    assert sessions[2].SimpleAudioVolume.level == .9
    ducker.duck('game.exe')
    assert sum(sleeps) == pytest.approx(C.DUCKING_FADE_S)
    ducker.unduck('game.exe')
    assert [s.SimpleAudioVolume.level for s in sessions] == [.8, .6, .9]
    assert sum(sleeps) == pytest.approx(2*C.DUCKING_FADE_S)


def test_ducking_disappearing_session_restores_others() -> None:
    sessions = [session('game.exe', .8, -1), session('game.exe', .6, -2)]
    ducker = Ducker(sessions=lambda: nullcontext(sessions), sleeper=lambda _: None)
    ducker.duck('game.exe')
    sessions[0].SimpleAudioVolume.fail = True
    with pytest.raises(RuntimeError):
        ducker.unduck('game.exe')
    assert sessions[1].SimpleAudioVolume.level == .6
    assert ducker._context is None
    with pytest.raises(ValueError):
        ducker.duck('')


class Keys:
    def __init__(self) -> None:
        self.handles: dict[int, Any] = {}
        self.next = 0
    def add_hotkey(self, key: str, callback: Any, suppress: bool) -> int:
        if key == 'invalid':
            raise ValueError('invalid')
        self.next += 1
        self.handles[self.next] = callback
        return self.next
    def remove_hotkey(self, handle: int) -> None:
        del self.handles[handle]


def test_hotkeys_debounce_reconfigure_rollback_stop() -> None:
    backend = Keys()
    now = [0.]
    called = []
    keys = Hotkeys({'stop': lambda: called.append('stop'), 'quit': lambda: called.append('quit')},
                   backend=backend, clock=lambda: now[0])
    keys.configure(HotkeyConfig(bindings={'stop': 'ctrl+a', 'quit': 'ctrl+b'}))
    old = list(backend.handles.values())
    old[0](); old[0](); old[1]()
    assert called == ['stop', 'quit']
    now[0] = C.HOTKEY_DEBOUNCE_MS/C.MS_PER_SECOND
    old[0]()
    assert called[-1] == 'stop' and len(called) == 3
    with pytest.raises(ValueError):
        keys.configure(HotkeyConfig(bindings={'stop': 'ctrl+c', 'quit': 'invalid'}))
    assert len(backend.handles) == 2
    keys.configure(HotkeyConfig(bindings={'stop': 'ctrl+d'}))
    old[0]()
    assert len(called) == 3
    callback = next(iter(backend.handles.values()))
    callback()
    assert len(called) == 4
    keys.stop()
    callback()
    assert len(called) == 4 and not backend.handles


def test_hotkeys_invalid_configuration() -> None:
    with pytest.raises(ValueError):
        HotkeyConfig(bindings={'a': 'ctrl+x', 'b': 'CTRL+X'})
    with pytest.raises(ValueError):
        Hotkeys({}, backend=Keys()).configure(HotkeyConfig(bindings={'unknown': 'x'}))

def test_arbiter_source_failure_and_start_rollback() -> None:
    class BrokenSource(Source):
        def events(self) -> Iterator[LineHit]:
            raise RuntimeError('source failed')
            yield  # pragma: no cover
    broken = BrokenSource('bad', 1, [])
    arbiter = Arbiter([broken], lambda h: None)
    arbiter.start()
    with pytest.raises(RuntimeError, match='source failed'):
        arbiter.wait()
    arbiter.stop()
    assert broken.stopped
    class StartFailure(Source):
        def start(self) -> None:
            raise RuntimeError('start failed')
    first = Source('first', 1, [])
    second = StartFailure('second', 1, [])
    arbiter = Arbiter([first, second], lambda h: None)
    with pytest.raises(RuntimeError, match='start failed'):
        arbiter.start()
    assert first.stopped and second.stopped


def test_player_stop_discards_pending_and_restores_ducking() -> None:
    sessions = [session('game.exe', .8, -1)]
    ducker = Ducker(sessions=lambda: nullcontext(sessions), sleeper=lambda _: None)
    backend = Backend()
    backend.block = True
    player = Player(backend=backend, loader=loader, ducker=ducker, game_process_name='game.exe')
    try:
        player.play(Path('one'))
        assert backend.entered.wait(2)
        assert sessions[0].SimpleAudioVolume.level == pytest.approx(.8*C.DUCKING_LEVEL)
        player.play(Path('pending'))
        player.stop()
        backend.release.set()
        player.wait()
        assert len(backend.streams) == 1 and backend.streams[0].aborted
        assert sessions[0].SimpleAudioVolume.level == .8
    finally:
        backend.release.set()
        player.close()
    with pytest.raises(RuntimeError):
        player.play(Path('closed'))


def test_player_default_open_failure_and_decode_failure() -> None:
    class BrokenBackend(Backend):
        def OutputStream(self, **kwargs: Any) -> Any:
            raise RuntimeError('open failed')
    guard = FeedbackGuard(FeedbackConfig())  # bez wybranego wyjścia błąd domyślnego idzie wyżej
    guard.select_output(5, {5}, {5: 'Narrator'})
    player = Player(guard=guard, backend=BrokenBackend(), loader=loader)
    try:
        player.play(Path('one'))
        with pytest.raises(RuntimeError, match='open failed'):
            player.wait()
        assert guard._playing == 0
    finally:
        player.close()
    def bad_loader(path: Path) -> tuple[np.ndarray, int]:
        raise ValueError('decode failed')
    player = Player(backend=Backend(), loader=bad_loader)
    try:
        player.play(Path('bad'))
        with pytest.raises(ValueError, match='decode failed'):
            player.wait()
    finally:
        player.close()


def test_guard_restart_requires_new_confirmation() -> None:
    guard = guard_output()
    guard.confirm_output(9)
    guard.playback_started()
    assert guard.state()[0]
    guard.select_output(5, {5, 9}, {5: 'Game', 9: 'Narrator'})
    assert not guard.state()[0]
    guard.playback_stopped()


def test_play_hit_database_integration(tmp_path: Path, caplog: Any) -> None:
    from runtime.playback import play_hit
    from shared.db import connect
    from shared.pack import audio_path
    content_hash = 'abc123'
    conn = connect(tmp_path / 'lines.db')
    conn.execute("INSERT INTO lines(id,source_text,normalized,audio_hash) VALUES(1,'a','a',?)",
                 (content_hash,))
    conn.commit()
    conn.close()
    path = audio_path(tmp_path, content_hash)
    path.parent.mkdir(parents=True)
    path.write_bytes(b'mock audio')
    backend = Backend()
    player = Player(backend=backend, loader=loader)
    found = []
    def on_line(event: LineHit) -> None:
        found.append(event)
        play_hit(tmp_path, player, event)
    arbiter = Arbiter([Source('mock', 1, [hit(1), hit(1)])], on_line)
    try:
        arbiter.start()
        arbiter.wait()
        player.wait()
        assert len(found) == 1 and len(backend.streams) == 1
        play_hit(tmp_path, player, hit(99))
        assert 'brak gotowego audio' in caplog.text
    finally:
        arbiter.stop()
        player.close()


def test_play_hit_requests_overlay_when_screen_box_and_translation_present(tmp_path: Path) -> None:
    """User (2026-09-12): nakładka AR - rysuje tłumaczenie tam, gdzie był
    oryginalny napis. play_hit musi poprosić overlay o pokazanie TYLKO gdy
    ma obie rzeczy: pozycję na ekranie (tylko źródło OCR ją zna) i gotowe
    tłumaczenie w bazie."""
    from runtime.playback import play_hit
    from shared.db import connect
    conn = connect(tmp_path / 'lines.db')
    conn.execute("INSERT INTO lines(id,source_text,normalized,translation) VALUES(1,'a','a','Uważaj!')")
    conn.execute("INSERT INTO lines(id,source_text,normalized) VALUES(2,'b','b')")  # brak tłumaczenia
    conn.commit()
    conn.close()
    player = Player(backend=Backend(), loader=loader)

    class FakeOverlay:
        def __init__(self) -> None:
            self.calls: list[tuple[Any, str]] = []
        def request_show(self, box: Any, text: str) -> None:
            self.calls.append((box, text))

    overlay = FakeOverlay()
    try:
        with_box = LineHit(1, .9, 10., 'ocr', None, None, screen_box=(10, 20, 110, 60))
        play_hit(tmp_path, player, with_box, overlay=overlay)
        assert overlay.calls == [((10, 20, 110, 60), 'Uważaj!')]

        no_box = LineHit(1, .9, 10., 'ocr', None, None, screen_box=None)
        play_hit(tmp_path, player, no_box, overlay=overlay)
        assert len(overlay.calls) == 1  # brak screen_box - nie prosi nakładki

        untranslated = LineHit(2, .9, 10., 'ocr', None, None, screen_box=(0, 0, 10, 10))
        play_hit(tmp_path, player, untranslated, overlay=overlay)
        assert len(overlay.calls) == 1  # brak tłumaczenia w bazie - nie prosi nakładki
    finally:
        player.close()


def test_hotkey_failed_removal_never_reactivates_stale_callbacks() -> None:
    class FlakyKeys(Keys):
        fail = True
        def remove_hotkey(self, handle: int) -> None:
            if self.fail:
                raise RuntimeError('remove')
            super().remove_hotkey(handle)
    backend = FlakyKeys()
    calls = []
    keys = Hotkeys({'a': lambda: calls.append('a'), 'b': lambda: calls.append('b')}, backend=backend)
    with pytest.raises(CleanupError):
        keys.configure(HotkeyConfig(bindings={'a': 'x', 'b': 'invalid'}))
    stale = next(iter(backend.handles.values()))
    keys.configure(HotkeyConfig(bindings={'b': 'y'}))
    stale()
    assert calls == []
    backend.fail = False
    keys.stop()
    assert not backend.handles


def test_dialog_budget_counts_loader_delay_and_preserves_pitch() -> None:
    now = [10.0]
    written: list[np.ndarray] = []
    class RecordingBackend(Backend):
        def OutputStream(self, **kwargs: Any) -> Any:
            stream = super().OutputStream(**kwargs)
            def write(data: np.ndarray) -> bool:
                written.append(data.copy())
                return False
            stream.write = write
            return stream
    def load_dialog(path: Path) -> tuple[np.ndarray, int]:
        now[0] += 0.05
        rate = 24000
        return np.sin(2*np.pi*440*np.arange(rate)/rate).astype(np.float32), rate
    player = Player(backend=RecordingBackend(), loader=load_dialog,
                    clock=lambda: now[0], config=PlayerConfig(fade_ms=0))
    try:
        player.play(Path('voice'), finish_by=11.0)
        player.wait()
        audio = np.concatenate(written)[:, 0]
        assert len(audio) == round(0.95 * 24000)
        middle = audio[2048:-2048]
        peak = np.fft.rfftfreq(len(middle), 1/24000)[np.argmax(abs(np.fft.rfft(middle)))]
        assert abs(peak - 440) < 3
    finally:
        player.close()


@pytest.mark.parametrize('expire_during_load', [False, True])
def test_expired_dialog_plays_complete_with_mild_speedup(expire_during_load: bool) -> None:
    now = [18.0 if expire_during_load else 20.0]
    written: list[np.ndarray] = []
    class RecordingBackend(Backend):
        def OutputStream(self, **kwargs: Any) -> Any:
            stream = super().OutputStream(**kwargs)
            stream.write = lambda data: written.append(data.copy()) or False
            return stream
    def load_dialog(path: Path) -> tuple[np.ndarray, int]:
        now[0] = 20.0
        return np.ones(24000, dtype=np.float32), 24000
    backend = RecordingBackend()
    player = Player(backend=backend, loader=load_dialog, clock=lambda: now[0],
                    config=PlayerConfig(fade_ms=0))
    try:
        player.play(Path('voice'), finish_by=19.0)
        player.wait()
        assert len(backend.streams) == 1
        assert sum(len(x) for x in written) == round(24000 / C.TEMPO_MAX_RATIO)
    finally:
        player.close()


def test_dialog_too_long_is_warned_without_cutting_words(caplog: Any) -> None:
    written: list[np.ndarray] = []
    class RecordingBackend(Backend):
        def OutputStream(self, **kwargs: Any) -> Any:
            stream = super().OutputStream(**kwargs)
            stream.write = lambda data: written.append(data.copy()) or False
            return stream
    player = Player(backend=RecordingBackend(), clock=lambda: 0.0,
                    loader=lambda path: (np.ones(24000, dtype=np.float32), 24000),
                    config=PlayerConfig(fade_ms=0))
    try:
        player.play(Path('voice'), finish_by=0.5)
        player.wait()
        assert sum(len(x) for x in written) == round(24000 / C.TEMPO_MAX_RATIO)
        assert 'DIALOG ZA DŁUGI' in caplog.text
    finally:
        player.close()


def test_dialog_expired_while_in_queue_still_plays() -> None:
    now = [0.0]
    backend = Backend()
    backend.block = True
    loaded: list[str] = []
    def load(path: Path) -> tuple[np.ndarray, int]:
        loaded.append(path.name)
        return loader(path)
    player = Player(backend=backend, loader=load, clock=lambda: now[0])
    try:
        player.play(Path('first'))
        assert backend.entered.wait(2)
        player.play(Path('queued'), finish_by=1.0)
        now[0] = 2.0
        backend.release.set()
        player.wait()
        assert loaded == ['first', 'queued']
        assert len(backend.streams) == 2
    finally:
        backend.release.set()
        player.close()
