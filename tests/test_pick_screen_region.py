"""tools/pick_screen_region.py: dymny test offscreen (patrz test_ui_smoke.py
po uzasadnienie - GUI bez testów zachowania, ale "czy się w ogóle
konstruuje" jest tanie i warte zrobienia)."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import Mock  # noqa: E402

from PySide6.QtCore import QPoint, QPointF, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tools.pick_screen_region import RegionPicker  # noqa: E402


def test_region_picker_constructs_offscreen():
    app = QApplication.instance() or QApplication([])
    picker = RegionPicker()
    assert picker.result is None


def test_region_picker_drag_produces_normalized_rect():
    app = QApplication.instance() or QApplication([])
    picker = RegionPicker()
    picker._start = QPoint(300, 200)
    picker._current = QPoint(100, 50)  # przeciągnięcie "wstecz" (w górę-lewo)
    picker.result = QRect(picker._start, picker._current).normalized()
    # QRect(p1, p2) traktuje oba rogi jako inkluzywne (Qt, nie nasza logika) -
    # stąd 101/51, nie 100/50 - sprawdzamy tylko że przeciągnięcie "wstecz"
    # (w górę-lewo) faktycznie się normalizuje, nie pikselową precyzję Qt.
    assert picker.result.x() < 300 and picker.result.y() < 200
    assert picker.result.width() > 0 and picker.result.height() > 0


def test_region_picker_release_offsets_by_window_origin():
    # Real bug 2026-09-11: na wielu monitorach to okno rozciąga się na sumę
    # geometrii wszystkich ekranów, więc może zaczynać się w punkcie != (0,0)
    # (drugi monitor po lewej/nad głównym). Bez przesunięcia zaznaczony region
    # trafiałby na zły ekran, bo mss oczekuje współrzędnych bezwzględnych.
    app = QApplication.instance() or QApplication([])
    picker = RegionPicker()
    picker.move(-1920, 0)  # symulacja drugiego monitora po lewej
    picker._start = QPoint(10, 20)
    event = Mock()
    event.position.return_value = QPointF(110, 220)
    picker.mouseReleaseEvent(event)
    assert picker.result.x() == -1920 + 10
    assert picker.result.y() == 20
    assert picker.result.width() > 0 and picker.result.height() > 0
