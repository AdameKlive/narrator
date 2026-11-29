"""Sterowanie w grze (user 2026-10-28): skróty głośności/tempa, powtórka, wyciszenie,
nadrabianie kolejki, dźwięki potwierdzenia i zapamiętywanie w GUI."""
from __future__ import annotations

import io
import os
from pathlib import Path
from threading import Event
from typing import Any

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from runtime.player import Player, PlayerConfig  # noqa: E402
from runtime.playback import _parse_hotkey, _read_volume_commands, control_actions  # noqa: E402
from runtime.tempo import prepare_audio  # noqa: E402
from runtime.tones import TONES, TonePlayer, make_tone  # noqa: E402
from shared import constants as C  # noqa: E402

RATE = 24000


class Stream:
    device = None

    def __init__(self, backend: "Backend") -> None:
        self.backend = backend

    def start(self) -> None:
        pass

    def write(self, data: np.ndarray) -> bool:
        self.backend.frames[-1] += len(data)
        self.backend.entered.set()
        if self.backend.block:
            assert self.backend.release.wait(2)
        return False

    def stop(self) -> None:
        pass

    def abort(self) -> None:
        self.backend.aborted += 1

    def close(self) -> None:
        pass


class Backend:
    def __init__(self) -> None:
        self.frames: list[int] = []
        self.aborted = 0
        self.block = False
        self.entered, self.release = Event(), Event()

    def OutputStream(self, **kwargs: Any) -> Stream:
        self.frames.append(0)
        return Stream(self)


def one_second(path: Path) -> tuple[np.ndarray, int]:
    return np.full((RATE, 1), 0.1, dtype=np.float32), RATE


class Tones:
    def __init__(self) -> None:
        self.played: list[str] = []

    def play(self, kind: str) -> None:
        self.played.append(kind)


def test_speed_changes_length_and_has_own_range() -> None:
    data = np.full(RATE, 0.1, dtype=np.float32)
    assert len(prepare_audio(data, RATE, speed=1.5)) == pytest.approx(RATE / 1.5, rel=0.03)
    assert len(prepare_audio(data, RATE, speed=0.8)) == pytest.approx(RATE / 0.8, rel=0.03)
    with pytest.raises(ValueError):
        prepare_audio(data, RATE, speed=C.PLAYER_SPEED_MAX + 0.1)


def test_volume_and_speed_steps_clamp_at_the_ends() -> None:
    player = Player(backend=Backend(), loader=one_second)
    tones = Tones()
    actions = control_actions(player, tones)
    try:
        for _ in range(30):
            actions['speed_up']()
        assert player.get_speed() == C.PLAYER_SPEED_MAX and tones.played[-1] == 'limit'
        actions['speed_down']()
        assert player.get_speed() == pytest.approx(C.PLAYER_SPEED_MAX - C.PLAYER_SPEED_STEP)
        assert tones.played[-1] == 'down'
        player.set_volume(0.05)
        actions['volume_down']()
        assert player.get_volume() == 0.0
        actions['volume_up']()
        assert player.get_volume() == pytest.approx(C.PLAYER_VOLUME_STEP) and tones.played[-1] == 'up'
    finally:
        player.close()


def test_catch_up_speeds_up_while_lines_wait_in_queue() -> None:
    backend = Backend()
    backend.block = True
    player = Player(backend=backend, loader=one_second, config=PlayerConfig(queue_size=5, fade_ms=0))
    try:
        player.play(Path('first'))
        assert backend.entered.wait(2)
        for name in ('second', 'third', 'fourth', 'fifth'):
            player.play(Path(name))
        backend.release.set()
        player.wait()
        # Przy starcie kolejnych kwestii czeka 0, 3, 2, 1, 0 następnych; jedna czekająca bez przyspieszania.
        speeds = [1.0, 1 + 2 * C.PLAYER_CATCHUP_STEP, 1 + C.PLAYER_CATCHUP_STEP, 1.0, 1.0]
        assert backend.frames == [pytest.approx(RATE / s, rel=0.03) for s in speeds]
    finally:
        backend.release.set()
        player.close()


def test_catch_up_never_slows_a_faster_player_speed() -> None:
    player = Player(backend=Backend(), loader=one_second)
    try:
        player.set_speed(1.4)
        player._queue.extend([None, None])  # type: ignore[list-item]
        assert player._playback_speed() == 1.4
        player._queue.clear()
    finally:
        player.close()


def test_repeat_plays_last_line_again_without_deadline() -> None:
    backend = Backend()
    player = Player(backend=backend, loader=one_second, config=PlayerConfig(fade_ms=0))
    try:
        assert not player.replay_last()  # nic jeszcze nie grało
        player.play(Path('line'), finish_by=player.clock() + 0.5)  # termin wymusza przyspieszenie
        player.wait()
        assert player.replay_last()
        player.wait()
        assert backend.frames[1] == RATE and backend.frames[0] < RATE
    finally:
        player.close()


def test_mute_skips_new_lines_but_repeat_still_works() -> None:
    backend = Backend()
    player = Player(backend=backend, loader=one_second)
    tones = Tones()
    actions = control_actions(player, tones)
    try:
        actions['mute']()
        assert player.muted and tones.played == ['mute']
        player.play(Path('line'))
        player.wait()
        assert backend.frames == []  # wyciszony - nic nie zagrało
        actions['repeat']()
        player.wait()
        assert len(backend.frames) == 1  # świadoma powtórka gra mimo wyciszenia
        actions['mute']()
        assert not player.muted and tones.played[-1] == 'unmute'
    finally:
        player.close()


def test_skip_cuts_current_line_but_keeps_queue() -> None:
    backend = Backend()
    backend.block = True
    player = Player(backend=backend, loader=one_second, config=PlayerConfig(queue_size=5))
    try:
        player.play(Path('first'))
        assert backend.entered.wait(2)
        player.play(Path('second'))
        control_actions(player, Tones())['stop']()
        backend.release.set()
        player.wait()
        assert backend.aborted == 1 and len(backend.frames) == 2
    finally:
        backend.release.set()
        player.close()


def test_speed_stdin_command_and_hotkey_argument(monkeypatch: Any) -> None:
    player = Player(backend=Backend(), loader=one_second)
    monkeypatch.setattr('sys.stdin', io.StringIO("SPEED 1.2\nSPEED 9\nVOLUME 0.4\n"))
    try:
        _read_volume_commands(player)
        assert player.get_speed() == 1.2 and player.get_volume() == 0.4
    finally:
        player.close()
    assert _parse_hotkey("repeat=ctrl+shift+r") == ("repeat", "ctrl+shift+r")
    with pytest.raises(Exception):
        _parse_hotkey("unknown=x")


def test_tones_are_short_quiet_and_never_raise() -> None:
    for kind in TONES:
        tone = make_tone(kind)
        assert len(tone) / C.TONE_SAMPLE_RATE_HZ < 0.25 and np.abs(tone).max() <= C.TONE_LEVEL
    assert make_tone('up')[:100].max() < make_tone('up').max()  # wygładzony start, bez kliku

    class Broken:
        def OutputStream(self, **kwargs: Any) -> Any:
            raise RuntimeError('brak urządzenia')

    TonePlayer(backend=Broken())._play(make_tone('skip'))  # tylko ostrzeżenie w logu


def test_gui_remembers_volume_speed_and_hotkeys(tmp_path: Path) -> None:
    from PySide6.QtWidgets import QApplication
    from studio.ui.runtime_test_tab import RuntimeTestTab
    QApplication.instance() or QApplication([])
    settings = tmp_path / "ustawienia.json"
    tab = RuntimeTestTab(settings_path=settings)
    tab.volume_slider.setValue(70)
    tab.speed_slider.setValue(120)
    tab.hotkey_fields['repeat'].setText("ctrl+shift+r")
    tab.tones_check.setChecked(False)
    tab._save_settings()
    again = RuntimeTestTab(settings_path=settings)
    assert again.volume_slider.value() == 70 and again.speed_slider.value() == 120
    assert again.hotkey_fields['repeat'].text() == "ctrl+shift+r" and not again.tones_check.isChecked()
    again._on_worker_line("INFO:root:Tempo lektora: 1.40")
    again._on_worker_line("INFO:root:Głośność lektora: 50%")
    assert again.speed_slider.value() == 140 and again.volume_slider.value() == 50
    assert again.speed_label.text() == "Tempo lektora: 1,40×"
    settings.write_text("{zepsuty", encoding="utf-8")
    assert RuntimeTestTab(settings_path=settings).speed_slider.value() == 100  # zepsuty plik = domyślne


def test_selected_output_gets_device_sample_rate_instead_of_falling_back_to_default() -> None:
    """Real bug 2026-11-06: paczka 24 kHz, Voicemeeter VAIO3 48 kHz - WASAPI odmawiał, lektor na domyślnym."""
    from runtime.sources.feedback import FeedbackConfig, FeedbackGuard
    opened: list[tuple[Any, int]] = []

    class WasapiStream(Stream):
        device = 1

    class Wasapi(Backend):
        def query_devices(self) -> list[dict[str, Any]]:
            common = {'max_output_channels': 2, 'hostapi': 0, 'default_samplerate': 48000.0}
            return [{'name': 'Default', **common}, {'name': 'VAIO3', **common}]

        def query_hostapis(self) -> list[dict[str, str]]:
            return [{'name': 'Windows WASAPI'}]

        def OutputStream(self, **kwargs: Any) -> Stream:
            opened.append((kwargs['device'], kwargs['samplerate']))
            if kwargs['samplerate'] != 48000:
                raise RuntimeError('Invalid sample rate')
            self.frames.append(0)
            return WasapiStream(self)

    guard = FeedbackGuard(FeedbackConfig(narrator_device_index=9))
    guard.select_output(5, {5, 9}, {5: 'Default', 9: 'VAIO3'})
    backend = Wasapi()
    player = Player(guard=guard, backend=backend, loader=one_second, config=PlayerConfig(fade_ms=0))
    try:
        player.play(Path('line'))
        player.wait()
    finally:
        player.close()
    assert opened == [(1, 48000)]  # od razu wybrane wyjście, bez przejścia na domyślne
    assert backend.frames == [48000]  # sekunda audio zostaje sekundą


def test_mod_source_selects_output_without_audio_capture(monkeypatch: Any) -> None:
    from types import SimpleNamespace
    from runtime import playback
    from runtime.sources.feedback import FeedbackConfig, FeedbackGuard
    monkeypatch.setattr(playback, 'list_wasapi_outputs', lambda: [
        SimpleNamespace(index=54, name='Input', is_default=True), SimpleNamespace(index=60, name='VAIO3', is_default=False)])
    guard = FeedbackGuard(FeedbackConfig(narrator_device_index=60))
    playback.select_output(guard)
    assert guard.selected_output == 60 and guard.output_names[60] == 'VAIO3'


def test_chosen_output_never_falls_back_to_default(caplog: Any) -> None:
    """User 2026-11-06: "abym to ja decydował o wyjściu" - cisza z komunikatem zamiast domyślnego."""
    from runtime.sources.feedback import FeedbackConfig, FeedbackGuard
    opened: list[Any] = []

    class Broken(Backend):
        def query_devices(self) -> list[dict[str, Any]]:
            return [{'name': 'VAIO3', 'max_output_channels': 2, 'hostapi': 0}]

        def query_hostapis(self) -> list[dict[str, str]]:
            return [{'name': 'Windows WASAPI'}]

        def OutputStream(self, **kwargs: Any) -> Stream:
            opened.append(kwargs['device'])
            raise RuntimeError('zajęte')

    guard = FeedbackGuard(FeedbackConfig(narrator_device_index=9))
    guard.select_output(5, {5, 9}, {5: 'Default', 9: 'VAIO3'})
    player = Player(guard=guard, backend=Broken(), loader=one_second)
    try:
        player.play(Path('line'))
        player.wait()
    finally:
        player.close()
    assert opened == [0] and player.error is None and 'WYJŚCIE' in caplog.text

    gone = FeedbackGuard(FeedbackConfig(narrator_device_index=9))
    gone.select_output(5, {5}, {5: 'VAIO3'})  # urządzenie odłączone
    opened.clear()
    player = Player(guard=gone, backend=Broken(), loader=one_second)
    try:
        player.play(Path('line'))
        player.wait()
    finally:
        player.close()
    assert opened == []


def test_gui_remembers_chosen_outputs_by_name(tmp_path: Path, monkeypatch: Any) -> None:
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication
    from studio.ui import runtime_test_tab as R
    QApplication.instance() or QApplication([])
    devices = [SimpleNamespace(index=54, name='Input', is_default=True),
               SimpleNamespace(index=60, name='VAIO3', is_default=False)]
    monkeypatch.setattr(R, 'list_wasapi_outputs', lambda: devices)
    settings = tmp_path / 'ustawienia.json'
    tab = R.RuntimeTestTab(settings_path=settings)
    tab.device_combo.setCurrentIndex(tab.device_combo.findData(60))
    tab.tones_device_combo.setCurrentIndex(tab.tones_device_combo.findData(-1))
    tab._refresh_devices()
    assert tab.device_combo.currentData() == 60  # odświeżenie nie cofa wyboru
    tab._save_settings()
    devices[1] = SimpleNamespace(index=70, name='VAIO3', is_default=False)  # indeks zmienił się po restarcie
    again = R.RuntimeTestTab(settings_path=settings)
    assert again.device_combo.currentData() == 70 and again.tones_device_combo.currentData() == -1


def test_late_fingerprint_hit_plays_at_normal_tempo_unless_asked(tmp_path: Path) -> None:
    """Real bug 2026-11-06: rozpoznanie w połowie kwestii wymuszało tempo 1,15 i robotyczny głos."""
    from shared.db import connect
    from shared.models import LineHit
    from runtime import playback
    conn = connect(tmp_path / playback.DB_FILENAME)
    conn.execute("INSERT INTO lines(source_text, normalized, translation, audio_hash) VALUES('a','a','b','abcd')")
    conn.commit()
    conn.close()
    path = playback.audio_path(tmp_path, 'abcd')
    path.parent.mkdir(parents=True)
    path.write_bytes(b'x')

    class Recorder:
        calls: list[dict[str, Any]] = []

        def play(self, audio: Path, **kwargs: Any) -> None:
            self.calls.append(kwargs)

    hit = LineHit(1, 0.5, 100.0, 'fingerprint', 2600, None, original_elapsed_ms=1500)
    playback.play_hit(tmp_path, Recorder(), hit)
    assert 'finish_by' not in Recorder.calls[-1]
    playback.play_hit(tmp_path, Recorder(), hit, fit_original=True)
    assert Recorder.calls[-1]['finish_by'] == 101.1
