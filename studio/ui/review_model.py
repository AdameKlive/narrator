"""Model danych edytora korekty (sekcja 6.3, "obowiązkowy"):
tekst źródłowy | tłumaczenie | flagi | czas oryginału vs szacowany czas
lektora | edycja | zatwierdź.

Bez testów jednostkowych (sekcja 11: "GUI... bez testów jednostkowych -
nie warto") - logika QA/limitu długości, którą ten model tylko wywołuje,
jest już przetestowana w `tests/test_translate.py` (M6).
"""
from __future__ import annotations

import json
import sqlite3

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from shared import constants as C
from shared.dialog_timing import dialogue_budget_ms
from studio.translate.glossary import Glossary
from studio.translate.qa import check_line

COLUMNS = ("id", "source_text", "translation", "translation_alt", "qa_flags",
           "original_s", "lektor_s", "dialogue_budget_s", "reviewed")
HEADERS = ("ID", "Źródło", "Tłumaczenie", "Wariant 2", "Flagi QA",
           "Czas oryg. (s)", "Czas lektora (s)", "Cel lektora (s)", "Zatwierdzone")
_EDITABLE = {"translation", "reviewed"}


class ReviewTableModel(QAbstractTableModel):
    """Strona wierszy z `lines` (tylko przetłumaczone), doładowywana przez `load_more()`."""

    def __init__(self, conn: sqlite3.Connection, glossary: Glossary | None = None) -> None:
        super().__init__()
        self.conn = conn
        self.glossary = glossary or Glossary({})
        self._rows: list[dict] = []
        self._offset = 0
        self.load_more()

    def load_more(self, limit: int | None = None) -> int:
        """Dogrywa kolejną stronę (nieprzejrzane/oflagowane najpierw). Zwraca liczbę doładowanych wierszy.

        `limit` domyślnie None, nie stała jako wartość domyślna parametru - inaczej
        podmiana `C.GUI_REVIEW_PAGE_SIZE` (np. w testach przez monkeypatch) nie miałaby
        żadnego efektu, bo Python wiąże wartości domyślne raz, przy definicji funkcji.
        """
        limit = C.GUI_REVIEW_PAGE_SIZE if limit is None else limit
        cursor = self.conn.execute(
            "SELECT id, source_text, translation, qa_flags, original_ms, duration_ms, reviewed, translation_alt FROM lines "
            "WHERE translation IS NOT NULL ORDER BY reviewed ASC, id ASC LIMIT ? OFFSET ?",
            (limit, self._offset),
        )
        rows = cursor.fetchall()
        if not rows:
            return 0
        self.beginInsertRows(QModelIndex(), len(self._rows), len(self._rows) + len(rows) - 1)
        for row in rows:
            self._rows.append({
                "id": row[0], "source_text": row[1], "translation": row[2],
                "qa_flags": row[3], "original_ms": row[4], "duration_ms": row[5],
                "reviewed": bool(row[6]), "translation_alt": row[7],
            })
        self._offset += len(rows)
        self.endInsertRows()
        return len(rows)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[section]
        return None

    def flags(self, index: QModelIndex) -> Qt.ItemFlags:
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if COLUMNS[index.column()] in _EDITABLE:
            base |= Qt.ItemFlag.ItemIsEditable
        return base

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = COLUMNS[index.column()]
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == "lektor_s":
                return ("Zmierzony czas wygenerowanego audio." if row["duration_ms"] is not None
                        else "Szacunek z tekstu; rzeczywisty czas pojawi się po syntezie.")
            if column == "dialogue_budget_s":
                return "Cel przygotowania audio po odjęciu zapasu na rozpoznanie."
            if column == "qa_flags" and row["qa_flags"] and "synthesis_dialogue_too_long" in json.loads(row["qa_flags"]):
                return "Lektor nie mieści się w celu nawet po przyspieszeniu o 15%. Popraw tekst lub wygeneruj krótsze nagranie."
            return None
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return None
        if column == "qa_flags":
            flags = json.loads(row["qa_flags"]) if row["qa_flags"] else []
            return ", ".join(flags) if flags else "-"
        if column == "translation_alt":
            return row["translation_alt"] or "-"
        if column == "original_s":
            return round(row["original_ms"] / C.MS_PER_SECOND, 2) if row["original_ms"] else "-"
        if column == "dialogue_budget_s":
            target = dialogue_budget_ms(row["original_ms"])
            return round(target / C.MS_PER_SECOND, 2) if target is not None else "-"
        if column == "lektor_s":
            if row["duration_ms"] is not None:
                return round(row["duration_ms"] / C.MS_PER_SECOND, 2)
            text = row["translation"] or ""
            return round(len(text) / C.LEKTOR_CHARS_PER_SECOND, 2)
        if column == "reviewed":
            return "Tak" if row["reviewed"] else "Nie"
        return row[column]

    def setData(self, index: QModelIndex, value, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.EditRole or not index.isValid():
            return False
        row = self._rows[index.row()]
        column = COLUMNS[index.column()]
        if column == "translation":
            new_text = str(value)
            flags = check_line(row["source_text"], new_text, original_ms=row["original_ms"],
                               glossary=self.glossary)
            # Wariant 2 znika po kazdej edycji tlumaczenia (recznej albo przez
            # use_alt) - jest juz "skonsumowany", trzymanie go dalej myliloby.
            self.conn.execute(
                "UPDATE lines SET translation=?, qa_flags=?, reviewed=0, translation_alt=NULL, audio_hash=NULL, duration_ms=NULL WHERE id=?",
                (new_text, json.dumps(flags) if flags else None, row["id"]),
            )
            self.conn.commit()
            row["translation"] = new_text
            row["duration_ms"] = None
            row["qa_flags"] = json.dumps(flags) if flags else None
            row["reviewed"] = False
            row["translation_alt"] = None
            left = self.index(index.row(), COLUMNS.index("translation"))
            right = self.index(index.row(), COLUMNS.index("reviewed"))
            self.dataChanged.emit(left, right)
            return True
        if column == "reviewed":
            reviewed = bool(value)
            self.conn.execute("UPDATE lines SET reviewed=? WHERE id=?", (int(reviewed), row["id"]))
            self.conn.commit()
            row["reviewed"] = reviewed
            self.dataChanged.emit(index, index)
            return True
        return False

    def approve(self, row_index: int) -> None:
        """Zatwierdź wiersz bez zmiany tłumaczenia - skrót zamiast edycji kolumny."""
        self.setData(self.index(row_index, COLUMNS.index("reviewed")), True)

    def use_alt(self, row_index: int) -> bool:
        """Podmienia tłumaczenie na wariant 2, jeśli istnieje - przez setData(),
        żeby QA i translation_memory przeliczyły się tak samo jak przy ręcznej edycji."""
        alt = self._rows[row_index]["translation_alt"]
        if not alt:
            return False
        return self.setData(self.index(row_index, COLUMNS.index("translation")), alt)

    def delete(self, row_index: int) -> None:
        """Usuwa linię CAŁKOWICIE z bazy (user 2026-09-12: linie-śmieci typu
        polecenia UI złapane jako dialog, albo audio z artefaktami, mają
        zniknąć, nie tylko zostać ukryte). Czyści też tabele źródeł
        rozpoznawania (fingerprints/fingerprint_clips/engine_events/ngrams) -
        bez tego zostałyby osierocone wpisy wskazujące na nieistniejącą już
        linię, które match_text/arbiter mogłyby jeszcze próbować dopasować."""
        line_id = self._rows[row_index]["id"]
        self.conn.execute("DELETE FROM lines WHERE id=?", (line_id,))
        self.conn.execute("DELETE FROM fingerprints WHERE line_id=?", (line_id,))
        self.conn.execute("DELETE FROM fingerprint_clips WHERE line_id=?", (line_id,))
        self.conn.execute("DELETE FROM engine_events WHERE line_id=?", (line_id,))
        self.conn.execute("DELETE FROM ngrams WHERE line_id=?", (line_id,))
        self.conn.commit()
        self.beginRemoveRows(QModelIndex(), row_index, row_index)
        del self._rows[row_index]
        self.endRemoveRows()
