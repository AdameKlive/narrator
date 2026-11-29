"""Wspólny interfejs źródeł synchronizacji (sekcja 2).

Wszystkie źródła (A - odcisk audio, B - hook silnika, C - mod silnika,
D - OCR) produkują ten sam LineHit i karmią ten sam odtwarzacz. Preset gry
wybiera aktywne źródła; kilka może działać naraz, arbiter rozstrzyga po
priority/confidence (patrz runtime/arbiter.py).
"""
from __future__ import annotations

from typing import Iterator, Protocol

from shared.models import LineHit


class SyncSource(Protocol):
    name: str
    priority: int              # wyższy wygrywa przy równoczesnych trafieniach

    def start(self) -> None: ...

    def stop(self) -> None: ...

    def events(self) -> Iterator[LineHit]: ...
