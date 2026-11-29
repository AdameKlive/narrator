"""Wspólne klocki wyglądu Studio: nagłówek strony, karta, zwijana sekcja.

User 2026-10-13: "wizualnie poprawić i uprościć" - rzadko zmieniane opcje
chowają się pod "Więcej opcji", na wierzchu zostaje to, co trzeba ustawić
za każdym razem.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QToolButton, QVBoxLayout, QWidget

FORM_MAX_WIDTH = 920  # pola na pełną szerokość monitora czytały się źle (zrzut 2026-10-13)


def page_header(layout: QVBoxLayout, title: str, description: str) -> None:
    if title:
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
    if description:
        info = QLabel(description)
        info.setWordWrap(True)
        info.setObjectName("tabDescription")
        info.setMaximumWidth(FORM_MAX_WIDTH)
        layout.addWidget(info)


def card() -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("card")
    frame.setMaximumWidth(FORM_MAX_WIDTH)
    inner = QVBoxLayout(frame)
    inner.setContentsMargins(16, 12, 16, 12)
    inner.setSpacing(8)
    return frame, inner


class CollapsibleSection(QWidget):
    """Przycisk "Więcej opcji" + ukryta pod nim karta. Domyślnie zwinięta."""

    def __init__(self, title: str = "Więcej opcji") -> None:
        super().__init__()
        self._title = title
        self.toggle = QToolButton()
        self.toggle.setObjectName("sectionToggle")
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setText(title)
        self.toggle.toggled.connect(self._on_toggled)
        self.body, self.body_layout = card()
        self.body.setVisible(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(self.toggle)
        layout.addWidget(self.body)

    def _on_toggled(self, expanded: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.body.setVisible(expanded)
