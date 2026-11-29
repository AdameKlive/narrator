"""TranslationOverlay: nakładka AR rysująca tłumaczenie w miejscu oryginału."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from runtime.overlay import OverlayController, TranslationOverlay  # noqa: E402


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_show_translation_positions_window_at_box_with_padding():
    _app()
    overlay = TranslationOverlay()
    overlay.show_translation((300, 500, 400, 530), "Uważaj!")
    geometry = overlay.geometry()
    # Padding dookoła (żeby dłuższe polskie tłumaczenie miało zapas) - nie
    # 1:1 z boxem OCR.
    assert geometry.x() < 300
    assert geometry.y() < 500
    assert geometry.width() > (400 - 300)
    assert geometry.height() > (530 - 500)


def test_show_translation_makes_window_visible():
    _app()
    overlay = TranslationOverlay()
    assert not overlay.isVisible()
    overlay.show_translation((0, 0, 100, 30), "Test")
    assert overlay.isVisible()


def test_clear_hides_window():
    _app()
    overlay = TranslationOverlay()
    overlay.show_translation((0, 0, 100, 30), "Test")
    overlay.clear()
    assert not overlay.isVisible()
    assert overlay._text == ""


def test_fit_font_size_stays_within_bounds():
    _app()
    overlay = TranslationOverlay()
    from PySide6.QtGui import QFont
    font = QFont()
    assert overlay._fit_font_size(width=50, height=10, font=font) >= 10  # _MIN_FONT_PT
    assert overlay._fit_font_size(width=50, height=1000, font=font) <= 28  # _MAX_FONT_PT


def test_window_is_transparent_for_input_and_frameless():
    """Kluczowe dla AR-nakładki: klik MUSI przechodzić do gry pod spodem,
    okno nigdy nie może przeszkadzać w graniu."""
    from PySide6.QtCore import Qt
    _app()
    overlay = TranslationOverlay()
    flags = overlay.windowFlags()
    assert flags & Qt.WindowType.WindowTransparentForInput
    assert flags & Qt.WindowType.FramelessWindowHint


def test_overlay_controller_request_show_updates_widget():
    """request_show() musi być bezpieczne wołać z wątku roboczego (Arbiter)
    - sprawdzamy tu tylko efekt końcowy (widget się zaktualizował), sama
    bezpieczna mechanika wątków to standardowe Qt Signal/Slot."""
    _app()
    overlay = TranslationOverlay()
    controller = OverlayController(overlay)
    controller.request_show((10, 20, 110, 60), "Uważaj!")
    assert overlay.isVisible()
    assert overlay._text == "Uważaj!"


def test_overlay_controller_auto_hides_after_display_duration():
    _app()
    overlay = TranslationOverlay()
    controller = OverlayController(overlay, display_s=0.05)
    controller.request_show((0, 0, 50, 20), "Test")
    assert overlay.isVisible()
    # Pompujemy pętlę zdarzeń, żeby QTimer (singleShot) faktycznie odpalił.
    from PySide6.QtCore import QEventLoop, QTimer
    loop = QEventLoop()
    QTimer.singleShot(150, loop.quit)
    loop.exec()
    assert not overlay.isVisible()
