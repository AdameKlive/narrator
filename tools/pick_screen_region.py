"""Interaktywny wybór ScreenRegion do OCR (M7) - brakujące narzędzie
wskazane w docs/M7_REPORT.md ("Skonfigurować ScreenRegion na prawdziwym
ekranie z prawdziwą grą" - nic tego dotąd nie robiło).

Uruchom z grą widoczną w tle, zaznacz myszką prostokąt wokół miejsca gdzie
pojawiają się napisy/dialogi, puść przycisk - okno się zamknie i wypisze
współrzędne (opcjonalnie zapisze do pliku JSON).

    python -m tools.pick_screen_region [--out region.json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget


class RegionPicker(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                            | Qt.WindowType.Tool)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)
        # Real bug 2026-09-11: showFullScreen() pokrywa TYLKO ekran, na którym
        # żyje okno (zwykle ten, gdzie odpalone GUI) - jeśli gra jest na innym
        # monitorze, overlay się tam nie pojawia i nie da się nic zaznaczyć.
        # Rozciągamy okno na sumę geometrii WSZYSTKICH ekranów zamiast fullscreen
        # na jednym; współrzędne myszy liczymy globalnie (globalPosition), bo
        # mss oczekuje bezwzględnych współrzędnych wirtualnego pulpitu, nie
        # lokalnych względem lewego górnego rogu tego okna.
        virtual_geometry = QRect()
        for screen in QGuiApplication.screens():
            virtual_geometry = virtual_geometry.united(screen.geometry())
        self.setGeometry(virtual_geometry)
        self.show()
        self._start: QPoint | None = None
        self._current: QPoint | None = None
        self.result: QRect | None = None

    def paintEvent(self, event) -> None:  # noqa: N802 - nazwa metody Qt
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 60))
        if self._start is not None and self._current is not None:
            rect = QRect(self._start, self._current).normalized()
            painter.setPen(QPen(QColor(255, 60, 60), 2))
            painter.fillRect(rect, QColor(255, 60, 60, 40))
            painter.drawRect(rect)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._start = event.position().toPoint()
        self._current = self._start

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._start is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._start is not None:
            # Lokalne współrzędne (dla rysowania) + przesunięcie tego okna względem
            # (0,0) wirtualnego pulpitu = bezwzględne współrzędne, jakich chce mss.
            offset = self.geometry().topLeft()
            local_rect = QRect(self._start, event.position().toPoint()).normalized()
            self.result = local_rect.translated(offset)
        self._finish()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Esc anuluje
        if event.key() == Qt.Key.Key_Escape:
            self.result = None
            self._finish()

    def _finish(self) -> None:
        # Real bug 2026-09-11: Qt.WindowType.Tool NIE liczy się do "ostatnie okno
        # zamknięte = koniec aplikacji" - close() sam z siebie chowa okno, ale
        # app.exec() nigdy nie wraca. Proces wisiał w nieskończoność po
        # zaznaczeniu, user widział tylko "Przerwij" i nic więcej w logu GUI.
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Zapisz {x,y,width,height} do pliku JSON")
    args = parser.parse_args()

    app = QApplication([])
    picker = RegionPicker()
    app.exec()

    if picker.result is None or picker.result.width() < 1 or picker.result.height() < 1:
        print("Anulowano (Esc albo zbyt mały prostokąt) - nic nie zapisano.")
        return
    region = {"x": picker.result.x(), "y": picker.result.y(),
             "width": picker.result.width(), "height": picker.result.height()}
    print(json.dumps(region))
    if args.out:
        args.out.write_text(json.dumps(region, indent=2), encoding="utf-8")
        print(f"Zapisano do {args.out}")


if __name__ == "__main__":
    main()
