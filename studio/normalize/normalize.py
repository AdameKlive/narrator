"""Normalizacja i segmentacja tekstu (sekcja 6.2). Implementacja: M4/M6.

- usuwanie tagów formatowania (<color=...>, {PLAYER}, %s, kody klawiszy)
- placeholdery zachowane jako tokeny - muszą przetrwać tłumaczenie i wrócić
  na miejsce
- sklejanie kwestii rozbitych na kilka ekranów, deduplikacja
- klasyfikacja dialog / ui / item / desc - reguły plus jedno przejście LLM
  na wątpliwych
"""
from __future__ import annotations

from shared.models import LineKind, RawLine


def normalize_text(text: str) -> tuple[str, dict[str, str]]:
    """Zwraca (znormalizowany tekst z tokenami placeholderów, mapa token -> oryginał)."""
    raise NotImplementedError("Implementacja w M4 - patrz BRIEF sekcja 6.2")


def classify_kind(line: RawLine) -> LineKind:
    raise NotImplementedError("Implementacja w M4 - patrz BRIEF sekcja 6.2")
