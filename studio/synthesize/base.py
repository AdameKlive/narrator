"""Interfejs TTS (sekcja 6.4). Backend zwraca kompletny WAV PCM.

Po syntezie: dopasowanie tempa do original_duration_ms (pitch-preserving,
zakres TEMPO_MIN_RATIO-TEMPO_MAX_RATIO) i normalizacja do TARGET_LOUDNESS_LUFS
- to dzieje się poza tym interfejsem, w warstwie post-processingu.
"""
from __future__ import annotations

from typing import Protocol

from shared.models import VoiceConfig


class TTSBackend(Protocol):
    name: str

    def synthesize(self, text: str, voice: VoiceConfig) -> bytes: ...

    def supports_streaming(self) -> bool: ...
