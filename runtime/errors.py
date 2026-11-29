"""Błędy sprzątania zachowują wszystkie przyczyny, także na interpreterze testowym 3.10."""
from __future__ import annotations


class CleanupError(RuntimeError):
    def __init__(self, message: str, errors: list[Exception]) -> None:
        self.errors = tuple(errors)
        super().__init__(message + ': ' + '; '.join(str(error) for error in errors))
