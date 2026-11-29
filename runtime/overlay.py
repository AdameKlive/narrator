"""Nakładka AR - rysuje polskie tłumaczenie na ekranie DOKŁADNIE tam, gdzie
stoi oryginalny napis (user 2026-09-12: "zamiast lektora to tłumaczenie on
screan za pomocą lektora się pokazuje tam gdzie jest tekst - takie AR
tłumaczenie jak ma google tłumacz w telefonach na aparacie").

Współrzędne przychodzą z `LineHit.screen_box` (tylko źródło OCR je wypełnia -
zna pozycję tekstu na ekranie, patrz `runtime/sources/ocr.py`). Okno jest:
- bezramkowe, zawsze na wierzchu, przezroczyste tło (tylko box z tłumaczeniem
  jest nieprzezroczysty - ma ZASŁONIĆ oryginalny napis pod spodem, nie tylko
  dopisać obok),
- "przezroczyste dla wejścia" (WindowTransparentForInput) - klik/scroll
  przechodzi przez nią prosto do gry, okno nigdy nie przeszkadza w graniu.

Osobny, samodzielny moduł (jak `runtime/sources/ocr.py`) - `runtime/`
zostaje bez zależności od `studio/`, cienka nakładka GUI wpina to później
tak jak resztę CLI (sekcja 6, 11).
"""
from __future__ import annotations

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from shared import constants as C

# Ile dodatkowego marginesu dookoła bezwzględnego boxa OCR - sam box bywa
# ciasno przycięty do liter (RapidOCR), bez zapasu polskie tłumaczenie
# (zwykle dłuższe niż angielski oryginał) ucinałoby się na krawędziach.
_BOX_PADDING_PX = 6
_MIN_FONT_PT = 10
_MAX_FONT_PT = 28


class TranslationOverlay(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._text = ""

    def show_translation(self, box: tuple[int, int, int, int], text: str) -> None:
        """box = (left, top, right, bottom) bezwzględne na ekranie (LineHit.screen_box)."""
        left, top, right, bottom = box
        pad = _BOX_PADDING_PX
        self.setGeometry(left - pad, top - pad, (right - left) + 2 * pad, (bottom - top) + 2 * pad)
        self._text = text
        self.show()
        self.update()

    def clear(self) -> None:
        self._text = ""
        self.hide()

    def paintEvent(self, event) -> None:  # noqa: N802 - nazwa metody Qt
        if not self._text:
            return
        painter = QPainter(self)
        rect = self.rect()
        # Nieprzezroczysty box - MA zasłonić oryginalny napis pod spodem
        # (na tym polega "AR tłumaczenie", nie na dopisywaniu obok).
        painter.fillRect(rect, QColor(15, 15, 18, 235))
        painter.setPen(QColor(255, 255, 255))
        font = painter.font()
        font.setPointSize(self._fit_font_size(rect.width(), rect.height(), font))
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._text)

    def _fit_font_size(self, width: int, height: int, font) -> int:
        """Zgrubne dopasowanie do wysokości boxa - żaden Blockbench-owy
        pomiar znak-po-znaku jak w ChaosDecku, wystarczy prosta proporcja
        do pierwszej wersji."""
        return max(_MIN_FONT_PT, min(_MAX_FONT_PT, int(height * 0.35)))




class OverlayController(QObject):
    """Bezpieczny most wątek-roboczy -> wątek GUI.

    `runtime.playback` woła `request_show()` z wątku dyspozytora Arbitra
    (`runtime/arbiter.py`), nie z wątku GUI - Qt widgety wolno dotykać tylko
    z wątku, na którym żyją. Sygnał Qt (emitowany z DOWOLNEGO wątku, nawet
    zwykłego `threading.Thread`, nie tylko `QThread`) kolejkuje wywołanie na
    wątek odbiorcy automatycznie (Qt::AutoConnection) - to jedyne miejsce
    w module, gdzie granica wątków jest bezpiecznie przekraczana.
    """

    show_requested = Signal(int, int, int, int, str)

    def __init__(self, overlay: TranslationOverlay, display_s: float = C.OVERLAY_DISPLAY_S) -> None:
        super().__init__()
        self.overlay = overlay
        self.display_s = display_s
        self.show_requested.connect(self._on_show_requested)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(overlay.clear)

    def request_show(self, box: tuple[int, int, int, int], text: str) -> None:
        left, top, right, bottom = box
        self.show_requested.emit(left, top, right, bottom, text)

    def _on_show_requested(self, left: int, top: int, right: int, bottom: int, text: str) -> None:
        self.overlay.show_translation((left, top, right, bottom), text)
        self._hide_timer.start(int(self.display_s * 1000))
