"""Ducking sesji gry; uchwyty COM żyją w wątku wywołującym duck/unduck."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from os import getpid
from time import sleep
from typing import Any

from pydantic import BaseModel, Field
from shared import constants as C


class DuckingConfig(BaseModel):
    level: float = Field(default=C.DUCKING_LEVEL, ge=0, le=1)
    fade_s: float = Field(default=C.DUCKING_FADE_S, ge=0)


@contextmanager
def audio_sessions() -> Iterator[list[Any]]:
    import comtypes
    from pycaw.pycaw import AudioUtilities
    comtypes.CoInitialize()
    try:
        yield AudioUtilities.GetAllSessions()
    finally:
        comtypes.CoUninitialize()


class Ducker:
    def __init__(self, target_process_only: bool = True, *,
                 config: DuckingConfig | None = None,
                 sessions: Callable[[], AbstractContextManager[list[Any]]] = audio_sessions,
                 sleeper: Callable[[float], None] = sleep) -> None:
        self.target_process_only = target_process_only
        self.config = config or DuckingConfig()
        self._sessions, self._sleep = sessions, sleeper
        self._context: AbstractContextManager[list[Any]] | None = None
        self._saved: list[tuple[Any, float]] = []

    def duck(self, game_process_name: str) -> None:
        if self._context is not None:
            return  # Powtórne duck nie nadpisuje oryginalnych poziomów.
        if self.target_process_only and not game_process_name.strip():
            raise ValueError('Ducking gry wymaga nazwy procesu')
        context = self._sessions()
        sessions = context.__enter__()
        self._context = context
        try:
            for session in sessions:
                process = session.Process
                if process is None or process.pid == getpid():
                    continue
                if self.target_process_only and process.name().casefold() != game_process_name.casefold():
                    continue
                volume = session.SimpleAudioVolume
                self._saved.append((volume, volume.GetMasterVolume()))
            self._fade([(v, level, level*self.config.level) for v, level in self._saved])
        except Exception:
            self.unduck(game_process_name)
            raise

    def _fade(self, values: list[tuple[Any, float, float]]) -> None:
        if not values:
            return
        for step in range(1, C.DUCKING_FADE_STEPS+1):
            self._sleep(self.config.fade_s/C.DUCKING_FADE_STEPS)
            for volume, start, end in values:
                volume.SetMasterVolume(start+(end-start)*step/C.DUCKING_FADE_STEPS, None)

    def unduck(self, game_process_name: str) -> None:
        if self._context is None:
            return
        error: Exception | None = None
        try:
            try:
                self._fade([(v, v.GetMasterVolume(), original) for v, original in self._saved])
            except Exception as exc:
                error = exc
            # Błąd jednej sesji nie może zablokować przywrócenia pozostałych.
            for volume, original in self._saved:
                try:
                    volume.SetMasterVolume(original, None)
                except Exception as exc:
                    error = error or exc
        finally:
            self._saved.clear()
            context, self._context = self._context, None
            context.__exit__(None, None, None)
        if error is not None:
            raise error
