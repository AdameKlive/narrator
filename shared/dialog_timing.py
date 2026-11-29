"""Budżet gotowego lektora po uwzględnieniu startu rozpoznawania (M1/M5)."""
from __future__ import annotations
from shared import constants as C


def dialogue_budget_ms(original_ms: int | None) -> int | None:
    if original_ms is None:
        return None
    if original_ms <= 0:
        raise ValueError('Czas oryginału musi być dodatni')
    reserve = min(C.DIALOG_START_RESERVE_MS, int(original_ms * C.DIALOG_START_RESERVE_FRACTION))
    return original_ms - reserve
