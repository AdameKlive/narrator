"""Rekonfigurowalne skróty keyboard; własne rejestracje i debounce per akcja."""
from __future__ import annotations

from collections.abc import Callable
from threading import RLock
from time import monotonic
from typing import Any

from pydantic import BaseModel, Field, field_validator
from runtime.errors import CleanupError
from shared import constants as C


class HotkeyConfig(BaseModel):
    bindings: dict[str, str] = Field(default_factory=dict)

    @field_validator('bindings')
    @classmethod
    def validate_bindings(cls, value: dict[str, str]) -> dict[str, str]:
        normalized = {action: key.strip().lower() for action, key in value.items()}
        if any(not action.strip() or not key for action, key in normalized.items()):
            raise ValueError('Pusta akcja lub skrót')
        if len(set(normalized.values())) != len(normalized):
            raise ValueError('Powtórzony skrót')
        return normalized


class Hotkeys:
    def __init__(self, actions: dict[str, Callable[[], None]], *, backend: Any = None,
                 clock: Callable[[], float] = monotonic) -> None:
        self.actions = dict(actions)
        self._backend, self.clock = backend, clock
        self._lock = RLock()
        self._generation = object()
        self._handles: list[Any] = []
        self._retired: list[Any] = []
        self._last: dict[str, float] = {}
        self.config = HotkeyConfig()
        self.error: Exception | None = None

    def configure(self, config: HotkeyConfig) -> None:
        config = HotkeyConfig.model_validate(config.model_dump())
        if set(config.bindings)-self.actions.keys():
            raise ValueError('Nieznana akcja hotkey')
        if self._backend is None:
            import keyboard
            self._backend = keyboard
        with self._lock:
            generation = object()
            pending: list[Any] = []
            try:
                for action, key in config.bindings.items():
                    pending.append(self._backend.add_hotkey(
                        key, self._callback(action, generation), suppress=False))
            except Exception as original:
                errors: list[Exception] = [original]
                for handle in pending:
                    try:
                        self._backend.remove_hotkey(handle)
                    except Exception as exc:
                        self._retired.append(handle)
                        errors.append(exc)
                if len(errors) > 1:
                    raise CleanupError('Rejestracja skrótów i sprzątanie', errors)
                raise
            old = self._handles
            self._handles = pending
            self._generation = generation
            self._last.clear()
            self.config = config
            removal_errors: list[Exception] = []
            for handle in old:
                try:
                    self._backend.remove_hotkey(handle)
                except Exception as exc:
                    self._retired.append(handle)
                    removal_errors.append(exc)
            if removal_errors:
                raise CleanupError('Nowe skróty aktywne, błąd usunięcia starych', removal_errors)

    def _callback(self, action: str, generation: object) -> Callable[[], None]:
        def invoke() -> None:
            with self._lock:
                if generation is not self._generation:
                    return
                now = self.clock()
                last = self._last.get(action)
                if last is not None and now-last < C.HOTKEY_DEBOUNCE_MS/C.MS_PER_SECOND:
                    return
                self._last[action] = now
                try:
                    self.actions[action]()
                except Exception as exc:
                    self.error = exc
        return invoke

    def stop(self) -> None:
        with self._lock:
            self._generation = object()
            handles = self._handles + self._retired
            self._handles, self._retired = [], []
            self._last.clear()
            errors: list[Exception] = []
            for handle in handles:
                try:
                    self._backend.remove_hotkey(handle)
                except Exception as exc:
                    self._retired.append(handle)
                    errors.append(exc)
            if errors:
                raise CleanupError('Nie udało się usunąć skrótów', errors)
