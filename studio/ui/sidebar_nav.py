"""Boczny panel nawigacji zamiast paska zakładek u góry (user 2026-09-11:
"coś w stylu chaos deck") - kategorie po lewej, jak w panelu ChaosDecka
(project_chaosdeck_ui_wzorce.md: "Ustawienia to... kategorie w bocznym panelu
po LEWEJ"). Na ~11 pozycji nie potrzeba szukajki - to już rozwiązuje "gdzie
to jest", a więcej niż to byłoby kolejnym sposobem na to samo.

API świadomie kompatybilne z częścią `QTabWidget` (`addTab`, `setTabToolTip`,
`count`, `tabText`, `setCurrentIndex`) - reszta programu (testy, `app.py`)
używa tego jak zakładek, zmienia się tylko WYGLĄD, nie trzeba przepisywać
wywołań dookoła.
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QStackedWidget, QWidget

_SIDEBAR_WIDTH = 230


class SidebarNav(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._list = QListWidget()
        self._list.setObjectName("sidebarList")
        self._list.setFixedWidth(_SIDEBAR_WIDTH)
        self._list.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # klik/strzałki tak, Tab nie zabiera fokusu formularzom
        self._stack = QStackedWidget()
        # Wiersz listy -> indeks w stosie; None dla nagłówków sekcji (nie da
        # się ich wybrać, ale wciąż zajmują wiersz listy - inaczej numeracja
        # by się rozjechała).
        self._row_to_stack: list[int | None] = []
        self._list.currentRowChanged.connect(self._on_row_changed)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._list)
        layout.addWidget(self._stack, stretch=1)

    def add_section(self, title: str) -> None:
        item = QListWidgetItem(title.upper())
        item.setFlags(Qt.ItemFlag.NoItemFlags)  # nagłówek - nieklikalny, nieaktywny
        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, "section")
        self._list.addItem(item)
        self._row_to_stack.append(None)

    def addTab(self, widget: QWidget, label: str) -> int:  # noqa: N802 - zgodność z QTabWidget
        stack_index = self._stack.addWidget(widget)
        self._list.addItem(QListWidgetItem(label))
        self._row_to_stack.append(stack_index)
        if self._list.currentRow() < 0:
            self._select_first_selectable()
        return stack_index

    def _select_first_selectable(self) -> None:
        for row, stack_index in enumerate(self._row_to_stack):
            if stack_index is not None:
                self._list.setCurrentRow(row)
                return

    def _on_row_changed(self, row: int) -> None:
        if 0 <= row < len(self._row_to_stack) and self._row_to_stack[row] is not None:
            self._stack.setCurrentIndex(self._row_to_stack[row])

    def setTabToolTip(self, index: int, tooltip: str) -> None:  # noqa: N802
        self._list.item(self._row_to_stack.index(index)).setToolTip(tooltip)

    def count(self) -> int:
        return self._stack.count()

    def tabText(self, index: int) -> str:  # noqa: N802
        return self._list.item(self._row_to_stack.index(index)).text()

    def currentIndex(self) -> int:  # noqa: N802
        row = self._list.currentRow()
        if not 0 <= row < len(self._row_to_stack):
            return -1
        stack_index = self._row_to_stack[row]
        return stack_index if stack_index is not None else -1

    def setCurrentIndex(self, index: int) -> None:  # noqa: N802
        self._list.setCurrentRow(self._row_to_stack.index(index))
