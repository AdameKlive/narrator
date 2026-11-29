"""Interfejs pluginowy ekstrakcji per silnik gry (sekcja 6.1). Implementacja: M4.

Nie da się zrobić uniwersalnej ekstrakcji (sekcja 12) - każdy silnik to
osobny plugin implementujący ten Protocol, nic ponad ten interfejs nie jest
generalizowane.

link() jest kluczowy dla źródła A - musi ustalić, który plik audio odpowiada
której linii tekstu (konwencja nazw / ID lokalizacyjne / mapowanie w
archiwum; fallback: transkrypcja Whisper + fuzzy match).
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterator, Protocol

from shared.models import RawLine, RawVoiceClip


class Extractor(Protocol):
    name: str

    def detect(self, game_path: Path) -> float:
        """Zwraca pewność 0.0-1.0, że game_path to gra obsługiwana przez ten Extractor."""
        ...

    def extract_text(self, game_path: Path) -> Iterator[RawLine]: ...

    def extract_audio(self, game_path: Path) -> Iterator[RawVoiceClip]: ...

    def link(
        self, lines: Iterator[RawLine], clips: Iterator[RawVoiceClip]
    ) -> Iterator[tuple[RawLine, RawVoiceClip]]: ...
