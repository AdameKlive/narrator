"""Modele danych wspólne dla studio/ i runtime/.

Runtime nie importuje niczego z studio/ - ale oba importują z shared/.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, Field


class LineKind(str, Enum):
    DIALOG = "dialog"
    UI = "ui"
    ITEM = "item"
    DESC = "desc"


class RawLine(BaseModel):
    """Linia tekstu wyciągnięta z gry, przed normalizacją (sekcja 6.1)."""

    text: str
    speaker: str | None = None
    context_id: str | None = None
    kind: LineKind | None = None
    source_ref: str | None = None  # klucz lokalizacyjny / plik źródłowy w archiwach gry
    translation: str | None = None  # gotowe polskie tłumaczenie z samej gry (np. spolszczenie)


class RawVoiceClip(BaseModel):
    """Oryginalny plik głosowy wyciągnięty z gry, przed powiązaniem z linią (sekcja 6.1)."""

    path: Path
    line_ref: str | None = None  # klucz łączący z RawLine, jeśli wynika z konwencji/archiwum
    duration_ms: int | None = None


@dataclass(frozen=True)
class LineHit:
    """Zdarzenie emitowane przez każde SyncSource - wspólny format dla A/B/C/D (sekcja 2)."""

    line_id: int
    confidence: float          # 0.0-1.0
    detected_at: float         # monotonic
    source: str
    original_duration_ms: int | None
    speaker: str | None
    # (left, top, right, bottom) w bezwzględnych pikselach ekranu - tylko źródło
    # OCR je wypełnia (zna pozycję tekstu na ekranie); fingerprint/inne źródła
    # zostają na domyślnym None. Nakładka AR (2026-09-12) rysuje tłumaczenie
    # dokładnie w tym miejscu, gdzie stał oryginalny napis.
    screen_box: tuple[int, int, int, int] | None = None
    # Pozycja końca rozpoznanego okna w oryginale; tylko znane audio (M1/M3).
    original_elapsed_ms: int | None = None


class VoiceConfig(BaseModel):
    """Konfiguracja głosu lektora dla danej gry/presetu."""

    backend: str                # "omnivoice", "voxcpm2" albo "elevenlabs"
    voice_id: str
    speed: float = 1.0
    pitch_preserving: bool = True


class SyncSourceConfig(BaseModel):
    """Wpis w presecie włączający jedno źródło synchronizacji z jego priorytetem."""

    name: str
    priority: int
    enabled: bool = True
    options: dict = Field(default_factory=dict)


class Preset(BaseModel):
    """Preset gry - jedyna rzecz dystrybuowana między użytkownikami (sekcja 12: prawo autorskie)."""

    schema_version: int
    game_id: str
    game_version: str | None = None
    active_sources: list[SyncSourceConfig]
    voice: VoiceConfig


class Manifest(BaseModel):
    """manifest.json w voice packu (sekcja 6.5)."""

    game_id: str
    game_version: str | None = None
    game_files_hash: str
    active_sources: list[str]
    voice: VoiceConfig
    schema_version: int
