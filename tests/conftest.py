"""Wspólne dla wszystkich testów."""
from __future__ import annotations

import pytest

from shared import constants as C


@pytest.fixture(autouse=True)
def _isolated_runtime_settings(tmp_path_factory, monkeypatch):
    """Zakładka "Test w grze" zapamiętuje ustawienia na dysku - testy nie mogą
    czytać ani nadpisywać prawdziwego pliku użytkownika."""
    path = tmp_path_factory.mktemp("ustawienia") / "ustawienia_lektora.json"
    monkeypatch.setattr(C, "RUNTIME_SETTINGS_PATH", str(path))
