"""Dystrybucja presetów (sekcja 12: "Architektura ma wspierać dystrybucję
samych presetów... Format presetu ma być mały i samowystarczalny.").

Surowy edytor JSON walidowany przez `Preset` (pydantic) - presety są małe
i czytelne, nie potrzeba tu bogatszego formularza niż podgląd/edycja tekstu
z walidacją przy zapisie.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError
from PySide6.QtWidgets import (
    QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QTextEdit, QVBoxLayout, QWidget,
)

from shared import constants as C
from shared.models import Preset
from studio.ui.widgets import FORM_MAX_WIDTH, page_header


class PresetsTab(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.status = QLabel("Brak wczytanego presetu.")
        self.status.setObjectName("sectionLabel")
        self.editor = QTextEdit()
        self.editor.setObjectName("log")  # ten sam wygląd co logi - to też surowy tekst
        self.editor.setMaximumWidth(FORM_MAX_WIDTH)
        self.editor.setPlaceholderText('{"schema_version": 1, "game_id": "...", ...}')

        load_button = QPushButton("Wczytaj preset…")
        load_button.clicked.connect(self.load_preset)
        save_button = QPushButton("Zapisz preset jako…")
        save_button.setObjectName("runButton")
        save_button.setToolTip("Waliduje JSON przed zapisem - odmówi zapisania niepoprawnego presetu.")
        save_button.clicked.connect(self.save_preset)
        buttons = QHBoxLayout()
        buttons.addWidget(load_button)
        buttons.addWidget(save_button)
        buttons.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        page_header(layout, "Presety",
                    "Preset to mały plik JSON z konfiguracją głosu i synchronizacji dla jednej gry - "
                    "do udostępnienia albo szybkiego wczytania następnym razem.")
        layout.addLayout(buttons)
        layout.addWidget(self.status)
        layout.addWidget(self.editor, stretch=1)

    def load_preset(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Wczytaj preset", "", C.PRESET_FILE_FILTER)
        if not path:
            return
        text = Path(path).read_text(encoding="utf-8")
        try:
            preset = Preset.model_validate_json(text)
        except ValidationError as exc:
            QMessageBox.warning(self, "Nieprawidłowy preset", str(exc))
            return
        self.editor.setPlainText(preset.model_dump_json(indent=2))
        self.status.setText(f"Wczytano: {path}")

    def save_preset(self) -> None:
        try:
            preset = Preset.model_validate_json(self.editor.toPlainText())
        except ValidationError as exc:
            QMessageBox.warning(self, "Nieprawidłowy preset", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Zapisz preset jako", "", C.PRESET_FILE_FILTER)
        if not path:
            return
        Path(path).write_text(preset.model_dump_json(indent=2), encoding="utf-8")
        self.status.setText(f"Zapisano: {path}")
