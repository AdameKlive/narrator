"""Zakładka edytora korekty (sekcja 6.3, "obowiązkowy"). Cienki widok nad `review_model.py`."""
from __future__ import annotations

import sqlite3

from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QMessageBox, QPushButton, QTableView, QVBoxLayout, QWidget,
)

from studio.translate.glossary import Glossary
from studio.ui.review_model import COLUMNS, ReviewTableModel
from studio.ui.widgets import page_header


class ReviewTab(QWidget):
    def __init__(self, conn: sqlite3.Connection, glossary: Glossary | None = None) -> None:
        super().__init__()
        self.model = ReviewTableModel(conn, glossary)

        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(
            COLUMNS.index("source_text"), QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            COLUMNS.index("translation"), QHeaderView.ResizeMode.Stretch)

        self.approve_button = QPushButton("Zatwierdź zaznaczone")
        self.approve_button.setToolTip("Oznacza zaznaczone wiersze jako sprawdzone ręcznie (reviewed=1) - "
                                       "zostają przy tłumaczeniu z kolumny 'Tłumaczenie'.")
        self.approve_button.clicked.connect(self._approve_selected)
        self.use_alt_button = QPushButton("Użyj wariantu 2 dla zaznaczonych")
        self.use_alt_button.setToolTip("Podmienia tłumaczenie na 'Wariant 2' - drugie przejście, "
                                       "wygenerowane tylko dla linii oflagowanych przez QA.")
        self.use_alt_button.clicked.connect(self._use_alt_selected)
        self.load_more_button = QPushButton("Załaduj więcej")
        self.load_more_button.setToolTip("Doładowuje kolejną porcję wierszy - lista pokazuje na "
                                         "raz ograniczoną liczbę, żeby nie zamrozić GUI na dużej bazie.")
        # Bez lambdy Qt przekazałoby bool `checked` z sygnału clicked() jako `limit` -
        # load_more(False) ładowałoby zero wierszy za każdym kliknięciem.
        self.load_more_button.clicked.connect(lambda: self.model.load_more())
        self.delete_button = QPushButton("Usuń zaznaczone")
        self.delete_button.setObjectName("stopButton")  # czerwony akcent - akcja niszcząca
        self.delete_button.setToolTip("Usuwa linię CAŁKOWICIE z bazy (tekst, audio, dopasowywanie) - np. "
                                      "polecenie UI złapane jako dialog, albo linia z artefaktem audio. "
                                      "Nieodwracalne, pyta o potwierdzenie.")
        self.delete_button.clicked.connect(self._delete_selected)

        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)  # ID jest już w pierwszej kolumnie

        buttons = QHBoxLayout()
        buttons.addWidget(self.approve_button)
        buttons.addWidget(self.use_alt_button)
        buttons.addWidget(self.load_more_button)
        buttons.addStretch(1)
        buttons.addWidget(self.delete_button)  # niszcząca akcja z dala od pozostałych

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        page_header(layout, "Korekta",
                    "Ręczne poprawki tłumaczeń oflagowanych przez automatyczną kontrolę (zgubiony "
                    "placeholder, liczba, zbyt długi tekst). Kliknij dwukrotnie komórkę, żeby edytować. "
                    "Zaznacz wiersze i zatwierdź albo użyj wariantu 2, jeśli jest.")
        layout.addWidget(self.table, stretch=1)
        layout.addLayout(buttons)

    def _approve_selected(self) -> None:
        for index in self.table.selectionModel().selectedRows():
            self.model.approve(index.row())

    def _use_alt_selected(self) -> None:
        """Wiersze bez wariantu 2 (`use_alt` zwraca False) są po cichu pomijane -
        zaznaczenie mieszanki wierszy z i bez wariantu jest normalne, nie błędem."""
        for index in self.table.selectionModel().selectedRows():
            self.model.use_alt(index.row())

    def _delete_selected(self) -> None:
        rows = sorted((index.row() for index in self.table.selectionModel().selectedRows()), reverse=True)
        if not rows:
            return
        answer = QMessageBox.question(
            self, "Usuń zaznaczone",
            f"Usunąć TRWALE {len(rows)} lini(ę/e) z bazy? Tekst, tłumaczenie, audio i dopasowywanie "
            "znikną - tego nie da się cofnąć.")
        if answer != QMessageBox.StandardButton.Yes:
            return
        # Malejąco, żeby usunięcie jednego wiersza nie przesunęło indeksów pozostałych.
        for row in rows:
            self.model.delete(row)
