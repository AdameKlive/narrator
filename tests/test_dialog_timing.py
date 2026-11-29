import pytest
from shared.dialog_timing import dialogue_budget_ms


def test_reserve_caps_short_and_long_dialogues() -> None:
    assert dialogue_budget_ms(10000) == 9700
    assert dialogue_budget_ms(1000) == 900
    assert dialogue_budget_ms(1) == 1
    assert dialogue_budget_ms(None) is None
    with pytest.raises(ValueError):
        dialogue_budget_ms(0)
