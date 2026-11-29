"""Interfejs tłumacza (sekcja 6.3). Implementacja: M6.

Backendy: Claude API / OpenAI / Ollama. Wymagane: batching, retry,
checkpointing (przerwane tłumaczenie 30 tys. linii musi dać się wznowić).
Tłumaczymy scenami (okno 10-30 linii), nie pojedynczymi liniami - stąd
translate_scene, nie translate_line.
"""
from __future__ import annotations

from typing import Protocol

from shared.models import RawLine


class TranslatedLine(Protocol):
    source: RawLine
    translation: str


class Translator(Protocol):
    name: str

    def translate_scene(
        self,
        lines: list[RawLine],
        glossary: dict[str, str],
        characters: dict[str, dict],
    ) -> list[TranslatedLine]: ...
