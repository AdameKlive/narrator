"""Odtwarzacz z ograniczoną kolejką i wspólnym routingiem FeedbackGuard."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, replace
import logging
from math import gcd
from pathlib import Path
from time import monotonic
from math import isfinite
from threading import Condition, Event, Lock, Thread
from typing import Any

import numpy as np
import soundfile as sf
from numpy.typing import NDArray
from pydantic import BaseModel, Field
from scipy.signal import resample_poly

from runtime.ducking import Ducker
from runtime.sources.feedback import FeedbackGuard
from runtime.tempo import prepare_audio
from shared import constants as C


class PlayerConfig(BaseModel):
    queue_size: int = Field(default=C.PLAYER_QUEUE_MIN, ge=C.PLAYER_QUEUE_MIN,
                            le=C.PLAYER_QUEUE_MAX)
    # User (2026-09-11): "dawaj fade in/out ... do gui aby użytkownik to mógł
    # wybierać i dostosowywać" - konfigurowalne per sesja, nie sztywna stała.
    fade_ms: float = Field(default=C.PLAYER_FADE_MS, ge=0, le=C.PLAYER_FADE_MS_MAX)
    # Real bug 2026-09-11: "z kolejką nadal jest problem bo szybko przeskakuje
    # na aktualny tekst" - play() ustawiał _cancel przy KAŻDYM nowym zdarzeniu,
    # więc każda nowa kwestia przerywała aktualnie odtwarzaną (zawsze "skakał"
    # na najnowszą). Sensowne dla fingerprint (gra faktycznie poszła dalej,
    # stary lektor nieaktualny), ale kłóci się z kolejkowaniem historii OCR
    # (chcemy odtworzyć WSZYSTKO po kolei). User: "daj to jako opcję do
    # decyzji użytkownikowi" - domyślnie WYŁĄCZONE (graj kolejkę do końca).
    interrupt_on_new: bool = False


@dataclass(frozen=True)
class PlaybackRequest:
    path: Path
    tempo: float
    original_duration_ms: int | None
    finish_by: float | None = None


def map_output(guard: FeedbackGuard, devices: list[dict[str, Any]],
               hosts: list[dict[str, Any]]) -> int | None:
    """Indeksy backendów są różne; akceptujemy tylko jednoznaczną nazwę WASAPI."""
    selected = guard.selected_output
    name = guard.output_names.get(selected) if selected is not None else None
    if name is None or list(guard.output_names.values()).count(name) != 1:
        return None
    matches = [i for i, device in enumerate(devices)
               if device['name'] == name and device['max_output_channels'] > 0
               and hosts[device['hostapi']]['name'] == 'Windows WASAPI']
    return matches[0] if len(matches) == 1 else None


def match_device_rate(backend: Any, device: int | None, data: NDArray[np.float32],
                      rate: int) -> tuple[NDArray[np.float32], int]:
    """Real bug 2026-11-06 (user: "wybrane jest na vaio3 a daje na input domyślny"): WASAPI w trybie
    współdzielonym przyjmuje tylko częstotliwość urządzenia. Paczka 24 kHz na wyjściu 48 kHz nie
    otwierała strumienia i lektor po cichu lądował na domyślnym."""
    if device is None or not hasattr(backend, 'query_devices'):
        return data, rate
    target = int(list(backend.query_devices())[device].get('default_samplerate') or rate)
    if target == rate:
        return data, rate
    divisor = gcd(target, rate)
    return resample_poly(data, target // divisor, rate // divisor, axis=0).astype(np.float32), target


def _apply_fade(data: NDArray[np.float32], rate: int, fade_ms: float) -> NDArray[np.float32]:
    """Krótki fade-in/fade-out (declick) na starcie/końcu klipu.

    User (2026-09-11): "fajnie jakby się też dało jakoś płynne przejścia
    zrobić między jednym audio a drugim". To NIE jest prawdziwy crossfade
    (wymagałby trzymania jednego strumienia otwartego między liniami i
    nakładania dwóch klipów naraz w czasie - dużo bardziej ryzykowna zmiana
    architektury kolejki/duckingu, który dziś działa per-linia). Fade usuwa
    za to słyszalne kliknięcia na granicy każdej kwestii, więc kolejne linie
    zagrane zaraz po sobie (typowy przypadek: zdanie podzielone na 2 kwestie
    w bazie) brzmią wyraźnie płynniej, nie jak urwane cięcia.
    """
    fade_samples = min(int(rate * fade_ms / C.MS_PER_SECOND), len(data) // 2)
    if fade_samples <= 0:
        return data
    # Real bug 2026-09-12 (user, po prawdziwym przejściu gry): "50ms ustawione,
    # a i tak słychać mocno jak się odpala" - RAMPA LINIOWA (np.linspace) jest
    # matematycznie płynna, ale ucho słyszy głośność logarytmicznie, nie
    # liniowo - liniowy fade-in dobija do "słyszalnie głośno" już w pierwszych
    # ~10-20% swojego czasu, więc nawet 50ms brzmi jak nagłe wejście. Do tego
    # rampa liniowa ma NIECIĄGŁE nachylenie w punkcie, gdzie fade się kończy
    # (kątowe załamanie) - też słyszalne jako mikro-kliknięcie. Raised-cosine
    # (połowa Hanna) ma zerowe nachylenie na obu końcach i rośnie wolniej na
    # starcie - standard w montażu audio na dokładnie ten problem.
    ramp = ((1 - np.cos(np.linspace(0.0, np.pi, fade_samples, dtype=np.float32))) / 2)[:, None]
    data = data.copy()
    data[:fade_samples] *= ramp
    data[-fade_samples:] *= ramp[::-1]
    return data


class Player:
    def __init__(self, output_device: str | None = None, *,
                 guard: FeedbackGuard | None = None, config: PlayerConfig | None = None,
                 ducker: Ducker | None = None, game_process_name: str = '',
                 backend: Any = None,
                 loader: Callable[[Path], tuple[NDArray[np.float32], int]] | None = None,
                 clock: Callable[[], float] = monotonic) -> None:
        if guard is not None and output_device is not None:
            raise ValueError('Wyjście lektora wybiera wyłącznie FeedbackGuard')
        self.output_device = output_device
        self.guard, self.ducker = guard, ducker
        self.game_process_name = game_process_name
        self.config = config or PlayerConfig()
        self._backend = backend
        self._loader = loader or self._load
        self.clock = clock
        self._condition = Condition()
        self._queue: deque[PlaybackRequest] = deque(maxlen=self.config.queue_size)
        self._cancel = Event()
        self._closing = False
        self._busy = False
        self._thread: Thread | None = None
        self.error: Exception | None = None
        self._volume_lock = Lock()
        self._volume = C.PLAYER_VOLUME_DEFAULT
        # Sterowanie w grze (user 2026-10-28): tempo gracza, wyciszenie bez zatrzymania
        # rozpoznawania i powtórka ostatniej kwestii - wszystko pod _volume_lock.
        self._speed = C.PLAYER_SPEED_DEFAULT
        self._muted = False
        self._last_request: PlaybackRequest | None = None

    def set_volume(self, volume: float) -> None:
        """Zmienia głośność lektora w locie - działa też w trakcie trwania
        bieżącej kwestii (aplikowane per blok w _play_request)."""
        if not C.PLAYER_VOLUME_MIN <= volume <= C.PLAYER_VOLUME_MAX:
            raise ValueError('Głośność poza zakresem')
        with self._volume_lock:
            self._volume = volume

    def get_volume(self) -> float:
        with self._volume_lock:
            return self._volume

    def adjust_volume(self, delta: float) -> float:
        """Skrót klawiszowy: krok w górę/dół, przycięty do zakresu (bez wyjątku na końcu skali)."""
        with self._volume_lock:
            self._volume = round(min(C.PLAYER_VOLUME_MAX, max(C.PLAYER_VOLUME_MIN, self._volume + delta)), 2)
            return self._volume

    def set_speed(self, speed: float) -> None:
        """Tempo gracza - działa od następnej kwestii (bieżąca jest już rozciągnięta)."""
        if not C.PLAYER_SPEED_MIN <= speed <= C.PLAYER_SPEED_MAX:
            raise ValueError('Tempo poza zakresem')
        with self._volume_lock:
            self._speed = speed

    def get_speed(self) -> float:
        with self._volume_lock:
            return self._speed

    def adjust_speed(self, delta: float) -> float:
        with self._volume_lock:
            self._speed = round(min(C.PLAYER_SPEED_MAX, max(C.PLAYER_SPEED_MIN, self._speed + delta)), 2)
            return self._speed

    @property
    def muted(self) -> bool:
        with self._volume_lock:
            return self._muted

    def toggle_mute(self) -> bool:
        """Wyciszony lektor ucina bieżącą kwestię i pomija nowe; rozpoznawanie działa dalej,
        więc po włączeniu lektor od razu łapie następną kwestię gry."""
        with self._volume_lock:
            self._muted = not self._muted
            muted = self._muted
        if muted:
            self.stop()
        return muted

    def replay_last(self) -> bool:
        """Powtórka ostatniej kwestii na początek kolejki - bez terminu, bo oryginał
        dawno minął. Działa też przy wyciszeniu (to świadoma prośba gracza)."""
        with self._volume_lock:
            last = self._last_request
        if last is None:
            return False
        self._enqueue(replace(last, finish_by=None), front=True)
        return True

    def _playback_speed(self) -> float:
        """Tempo gracza, a przy zaległej kolejce szybciej (krok na każdą czekającą
        kwestię, do PLAYER_CATCHUP_MAX) - nigdy wolniej niż ustawił gracz."""
        speed = self.get_speed()
        with self._condition:
            pending = len(self._queue)
        extra = pending - C.PLAYER_CATCHUP_MIN_PENDING + 1
        if extra <= 0:
            return speed
        return max(speed, min(C.PLAYER_CATCHUP_MAX, speed + C.PLAYER_CATCHUP_STEP * extra))

    @staticmethod
    def _load(path: Path) -> tuple[NDArray[np.float32], int]:
        data, rate = sf.read(path, dtype='float32', always_2d=True)
        return data, rate

    def play(self, audio_path: Path, *, tempo: float = 1.0,
             original_duration_ms: int | None = None, finish_by: float | None = None) -> None:
        if finish_by is not None and not isfinite(finish_by):
            raise ValueError("Termin zakończenia musi być skończony")
        if not C.TEMPO_MIN_RATIO <= tempo <= C.TEMPO_MAX_RATIO:
            raise ValueError('Tempo poza zakresem')
        if original_duration_ms is not None and original_duration_ms <= 0:
            raise ValueError('Czas oryginału musi być dodatni')
        request = PlaybackRequest(Path(audio_path), tempo, original_duration_ms, finish_by)
        with self._volume_lock:
            self._last_request = request
            muted = self._muted
        if muted:
            logging.info('WYCISZONY - pomijam %s', request.path.name)
            return
        self._enqueue(request, interrupt=self.config.interrupt_on_new)

    def _enqueue(self, request: PlaybackRequest, *, front: bool = False, interrupt: bool = False) -> None:
        with self._condition:
            if self._closing:
                raise RuntimeError('Player jest zamknięty')
            if front:
                self._queue.appendleft(request)
            else:
                self._queue.append(request)
            if interrupt:
                self._cancel.set()
            if self._thread is None:
                self._thread = Thread(target=self._run, daemon=True)
                self._thread.start()
            self._condition.notify_all()

    def stop(self) -> None:
        """Przerywa bieżącą kwestię i usuwa oczekujące; można ponownie play()."""
        with self._condition:
            self._queue.clear()
            self._cancel.set()
            self._condition.notify_all()

    def skip(self) -> None:
        """Ucina tylko bieżącą kwestię - kolejka gra dalej (skrót "pomiń")."""
        with self._condition:
            if self._busy:
                self._cancel.set()

    def wait(self, timeout: float = C.LIVE_STOP_TIMEOUT_S) -> None:
        with self._condition:
            if not self._condition.wait_for(lambda: not self._busy and not self._queue, timeout):
                raise TimeoutError('Odtwarzacz nie zakończył pracy')
            if self.error is not None:
                raise self.error

    def close(self) -> None:
        with self._condition:
            self.stop()
            self._closing = True
            self._condition.notify_all()
        if self._thread is not None:
            self._thread.join(C.LIVE_STOP_TIMEOUT_S)
            if self._thread.is_alive():
                raise TimeoutError('Backend audio nie odpowiada')

    def _run(self) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closing or bool(self._queue))
                if self._closing:
                    return
                request = self._queue.popleft()
                self._cancel.clear()
                self._busy = True
                self.error = None
            try:
                self._play_request(request)
            except Exception as exc:
                with self._condition:
                    self.error = exc
                    self._queue.clear()
            finally:
                with self._condition:
                    self._busy = False
                    self._condition.notify_all()

    def _play_request(self, request: PlaybackRequest) -> None:
        data, rate = self._loader(request.path)
        speed = self._playback_speed()
        if speed != self.get_speed():
            logging.info('NADRABIAM kolejkę - tempo %.2f', speed)
        if request.finish_by is None:
            data = prepare_audio(data, rate, tempo=request.tempo,
                                 original_duration_ms=request.original_duration_ms, speed=speed)
        else:
            remaining = request.finish_by - self.clock()
            # Spóźniony dialog także odtwarzamy w całości; najwyżej lekko szybciej.
            needed = len(data) / rate / remaining if remaining > 0 else C.TEMPO_MAX_RATIO * speed
            ratio = max(request.tempo, min(C.TEMPO_MAX_RATIO, needed / speed))
            # Cały tekst pozostaje słyszalny; nadmiar wymaga korekty packa (M5).
            data = prepare_audio(data, rate, tempo=ratio, speed=speed)
            if len(data) / rate > remaining:
                logging.warning('DIALOG ZA DŁUGI: %s; dostępne=%.3fs audio=%.3fs tempo=%.3f; '
                                'skróć tłumaczenie lub wygeneruj krótszą interpretację',
                                request.path.name, remaining, len(data) / rate, ratio * speed)
            logging.info('SYNCHRONIZACJA: %s; dostępne=%.3fs tempo=%.3f',
                         request.path.name, remaining, ratio * speed)
        if self._cancel.is_set() or not len(data):
            return
        if data.ndim == 1:
            data = data[:, None]
        data = _apply_fade(data, rate, self.config.fade_ms)
        if self._backend is None:
            import sounddevice
            self._backend = sounddevice
        backend = self._backend
        mapped = None
        selected = None
        if self.guard:
            self.guard.revoke_output()
            selected = self.guard.selected_output
            mapped = map_output(self.guard, list(backend.query_devices()),
                                list(backend.query_hostapis()))
        device = mapped if self.guard else self.output_device
        # User 2026-11-06: "abym to ja decydował o wyjściu" - wybrane urządzenie albo cisza
        # z komunikatem, nigdy samowolne domyślne. Bez wyboru gramy na systemowym jak dotąd.
        requested = self.guard.config.narrator_device_index if self.guard else None
        if requested is not None and (selected != requested or mapped is None):
            logging.error('WYJŚCIE: wybrane urządzenie #%s jest niedostępne - pomijam kwestię %s',
                          requested, request.path.name)
            return
        data, rate = match_device_rate(backend, device, data, rate)
        stream = None
        with self.guard.playback() if self.guard else nullcontext():
            try:
                try:
                    stream = backend.OutputStream(device=device, samplerate=rate,
                                                  channels=data.shape[1], dtype='float32')
                except Exception as exc:
                    if requested is None:
                        raise
                    logging.error('WYJŚCIE: nie udało się otworzyć "%s" (%s) - pomijam kwestię %s',
                                  self.guard.output_names.get(selected, mapped), exc, request.path.name)
                    return
                if (self.guard and mapped is not None and stream.device == mapped
                        and selected is not None and self.guard.selected_output == selected):
                    self.guard.confirm_output(selected)
                if self.ducker:
                    self.ducker.duck(self.game_process_name)
                stream.start()
                # Log diagnostyczny 2026-09-11 (user: "głośność lektora nie działa") -
                # pokazuje REALNĄ wartość zaaplikowaną przy odtwarzaniu, żeby dało się
                # zweryfikować czy suwak faktycznie dociera aż tutaj, zamiast zgadywać.
                logging.info('Odtwarzam z głośnością=%.0f%%', self.get_volume() * C.PERCENT_SCALE)
                for offset in range(0, len(data), C.PLAYER_BLOCK_FRAMES):
                    if self._cancel.is_set():
                        stream.abort()
                        break
                    block = data[offset:offset+C.PLAYER_BLOCK_FRAMES]
                    volume = self.get_volume()
                    if volume != 1.0:
                        block = (block * volume).astype(np.float32, copy=False)
                    if stream.write(block):
                        raise RuntimeError('Niedopełnienie bufora odtwarzania')
                else:
                    stream.stop()
            finally:
                try:
                    if stream is not None:
                        stream.close()
                finally:
                    if self.guard:
                        self.guard.revoke_output()
                    if self.ducker:
                        self.ducker.unduck(self.game_process_name)
