"""Cienka nakładka na CLI (sekcja 6, 11: "Każdy krok ma CLI i zakładkę w GUI.
CLI pierwsze, GUI jest cienką nakładką na CLI."). Jeden widget = jeden moduł."""
from __future__ import annotations

import sys
from dataclasses import dataclass

from PySide6.QtCore import Qt, QProcess
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QProgressBar, QPushButton,
    QVBoxLayout, QWidget,
)

from shared import progress as P
from shared.voice_library import load_voice_library
from studio.ui.widgets import FORM_MAX_WIDTH, CollapsibleSection, card, page_header

_LABEL_WIDTH = 200  # wyrównanie kolumn formularza - bez tego pola "skaczą" wg długości etykiety


@dataclass(frozen=True)
class ArgSpec:
    """Jeden argument formularza -> jedna flaga CLI (`--nazwa wartość`, albo goła wartość jeśli positional,
    albo sama flaga bez wartości jeśli is_flag - np. `--confirmed`)."""

    label: str
    flag: str | None  # None = argument pozycyjny (bez --flagi)
    is_path: bool = False
    is_dir: bool = False  # is_path=True + is_dir=True -> wybór KATALOGU, nie pliku
    is_flag: bool = False  # checkbox -> `--flag` bez wartości, gdy zaznaczone
    is_secret: bool = False  # pole hasła/klucza API - maskowane w GUI
    voice_picker: bool = False  # dropdown z shared/voice_library.py obok pola (user: "niech będzie wybór")
    default: str = ""
    help: str = ""  # dymek podpowiedzi (hover) - co to pole robi/czego oczekuje
    # Lista wyboru zamiast wpisywania: (wartość CLI, napis w GUI). Wartość ""
    # = nie przekazuj flagi (domyślne CLI).
    choices: tuple[tuple[str, str], ...] = ()
    # Pokaż pole tylko dla tych wartości przełącznika zakładki (np. backend);
    # ukryte pole nie trafia do polecenia. Puste = zawsze widoczne.
    show_for: tuple[str, ...] = ()
    advanced: bool = False  # chowane pod "Więcej opcji"


class _VoiceCombo(QComboBox):
    """Lista głosów z folderu głosów (shared/voice_library.py) - odświeżana przy każdym
    rozwinięciu, więc nowo wrzucony albo przemianowany plik widać bez restartu programu."""

    def __init__(self, field: QLineEdit) -> None:
        super().__init__()
        self._field = field
        self.setToolTip("Głosy z folderu glosy - wybór wypełnia pole ścieżką. Wrzuć nagranie do folderu, "
                        "a pojawi się tu po rozwinięciu listy.")
        self.reload()
        self.currentIndexChanged.connect(self._apply)

    def reload(self) -> None:
        self.blockSignals(True)
        self.clear()
        self.addItem("Z biblioteki…", None)
        for name, path in load_voice_library().items():
            self.addItem(name, path)
        self.blockSignals(False)

    def showPopup(self) -> None:  # noqa: N802 - nazwa z Qt
        self.reload()
        super().showPopup()

    def _apply(self, index: int) -> None:
        path = self.itemData(index)
        if path:
            self._field.setText(path)


class CliRunnerTab(QWidget):
    """Formularz + przycisk "Uruchom" wywołujący `python -m <module> ...` przez QProcess."""

    def __init__(self, module: str, args: list[ArgSpec], description: str = "",
                 title: str = "", switch_flag: str = "--backend") -> None:
        super().__init__()
        self.module = module
        self.args = args
        self._fields: dict[ArgSpec, QLineEdit] = {}
        self._checks: dict[ArgSpec, QCheckBox] = {}
        self._choices: dict[ArgSpec, QComboBox] = {}
        self._rows: dict[ArgSpec, QWidget] = {}
        self._switch: QComboBox | None = None
        self._switch_flag = switch_flag
        self._process: QProcess | None = None
        self._pending = ""  # niedokończony wiersz z poprzedniego kawałka wyjścia procesu
        self._eta = P.Eta()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        page_header(layout, title, description)
        main_card, main_layout = card()
        self._advanced = CollapsibleSection()
        for spec in args:
            row = self._build_row(spec)
            self._rows[spec] = row
            (self._advanced.body_layout if spec.advanced else main_layout).addWidget(row)
        layout.addWidget(main_card)
        if any(spec.advanced for spec in args):
            self._advanced.setMaximumWidth(FORM_MAX_WIDTH)
            layout.addWidget(self._advanced)
        if self._switch is not None:
            self._switch.currentIndexChanged.connect(self._apply_visibility)
        self._apply_visibility()

        self.run_button = QPushButton("Uruchom")
        self.run_button.setObjectName("runButton")
        self.run_button.clicked.connect(self.run)
        self.stop_button = QPushButton("Przerwij")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)
        buttons_row = QHBoxLayout()
        buttons_row.addWidget(self.run_button)
        buttons_row.addWidget(self.stop_button)
        buttons_row.addStretch(1)
        layout.addLayout(buttons_row)

        # Pasek i ETA z wierszy "@postep" (shared/progress.py) - user 2026-10-23:
        # "dać wszędzie ETA". Ukryte, dopóki zadanie nie zgłosi postępu.
        self.progress_bar = QProgressBar()
        self.progress_bar.setMaximumWidth(FORM_MAX_WIDTH)
        self.progress_bar.setTextVisible(False)
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("tabDescription")
        for widget in (self.progress_bar, self.progress_label):
            widget.setVisible(False)
            layout.addWidget(widget)

        log_title = QLabel("Wynik")
        log_title.setObjectName("sectionLabel")
        layout.addWidget(log_title)
        self.output = QPlainTextEdit()
        self.output.setObjectName("log")
        self.output.setReadOnly(True)
        self.output.setPlaceholderText("Tu pojawi się przebieg zadania po kliknięciu Uruchom.")
        self.output.setMaximumWidth(FORM_MAX_WIDTH)
        layout.addWidget(self.output, stretch=1)

    def _build_row(self, spec: ArgSpec) -> QWidget:
        row_widget = QWidget()
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        if spec.is_flag:
            check = QCheckBox(spec.label)
            if spec.help:
                check.setToolTip(spec.help)
            self._checks[spec] = check
            row.addWidget(check)
            row.addWidget(self._help_button(spec.help))
            row.addStretch(1)
            return row_widget
        label = QLabel(spec.label)
        label.setFixedWidth(_LABEL_WIDTH)
        label.setWordWrap(True)
        if spec.help:
            label.setToolTip(spec.help)
        row.addWidget(label)
        if spec.choices:
            combo = QComboBox()
            for value, text in spec.choices:
                combo.addItem(text, value)
            combo.setCurrentIndex(max(combo.findData(spec.default), 0))
            if spec.help:
                combo.setToolTip(spec.help)
            self._choices[spec] = combo
            if spec.flag == self._switch_flag:
                self._switch = combo
            row.addWidget(combo, stretch=1)
            row.addWidget(self._help_button(spec.help))
            return row_widget
        field = QLineEdit(spec.default)
        if spec.is_secret:
            field.setEchoMode(QLineEdit.EchoMode.Password)
        if spec.help:
            field.setToolTip(spec.help)
        self._fields[spec] = field
        row.addWidget(field, stretch=1)
        if spec.voice_picker:
            row.addWidget(self._voice_picker(field))
        if spec.is_path:
            browse = QPushButton("Wybierz…")
            if spec.is_dir:
                browse.clicked.connect(lambda _checked=False, f=field: self._browse_dir(f))
            else:
                browse.clicked.connect(lambda _checked=False, f=field: self._browse(f))
            row.addWidget(browse)
        row.addWidget(self._help_button(spec.help))
        return row_widget

    def _is_active(self, spec: ArgSpec) -> bool:
        if not spec.show_for or self._switch is None:
            return True
        return self._switch.currentData() in spec.show_for

    def _apply_visibility(self) -> None:
        for spec, row in self._rows.items():
            row.setVisible(self._is_active(spec))

    def _help_button(self, text: str) -> QLabel:
        # User 2026-09-12: zamiast klikać "?" i czytać w okienku, samo najechanie
        # ma pokazać wyjaśnienie - goły dymek (jak w ChaosDecku: `<span data-tip>`),
        # bez okna do zamykania. "?" widoczne przy KAŻDYM polu, żeby dało się
        # samemu ogarnąć bez pytania - sam dymek jest niewidoczny bez najechania.
        badge = QLabel("?")
        badge.setObjectName("helpBadge")
        badge.setFixedSize(20, 20)
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setToolTip(text or "Brak dodatkowego opisu - nazwa pola mówi wszystko.")
        return badge

    def _voice_picker(self, field: QLineEdit) -> QComboBox:
        return _VoiceCombo(field)

    def _browse(self, field: QLineEdit) -> None:
        path, _ = QFileDialog.getOpenFileName(self)
        if path:
            field.setText(path)

    def _browse_dir(self, field: QLineEdit) -> None:
        # Real bug 2026-09-09: getOpenFileName (plik) na polu, ktore chce
        # KATALOG (np. "Katalog z klipami audio") - user nie mial jak
        # "wybrac" folderu, dialog wymagal zaznaczenia pliku w nim.
        path = QFileDialog.getExistingDirectory(self)
        if path:
            field.setText(path)

    def set_value(self, label: str, value: str) -> bool:
        """Kreator wpisuje bazę/folder wybranej gry do zakładek trybu zaawansowanego."""
        for spec, field in self._fields.items():
            if spec.label == label:
                field.setText(value)
                return True
        return False

    def build_argv(self) -> list[str]:
        # -u: bez tego print() buforuje się w potoku QProcess i GUI pokazuje
        # "nic" przez cały czas długiego zadania (np. tłumaczenie 3995 linii).
        # -X utf8: bez tego dziecko pisze w domyślnej stronie kodowej Windows
        # (cp1250/852), a _on_output dekoduje jako UTF-8 - polskie znaki -> "�".
        argv = [sys.executable, "-X", "utf8", "-u", "-m", self.module]
        values = [(spec, field.text().strip()) for spec, field in self._fields.items()]
        values += [(spec, str(combo.currentData() or "")) for spec, combo in self._choices.items()]
        for spec, value in sorted(values, key=lambda item: self.args.index(item[0])):
            if not value or not self._is_active(spec):
                continue
            if spec.flag is None:
                argv.append(value)
            else:
                argv.extend([spec.flag, value])
        for spec, check in self._checks.items():
            if check.isChecked() and self._is_active(spec):
                assert spec.flag is not None  # is_flag zawsze ma flagę, nie jest pozycyjny
                argv.append(spec.flag)
        return argv

    def _display_command(self, argv: list[str]) -> str:
        """Klucze/hasła (is_secret) trafiają do argv naprawdę, ale nigdy do logu w GUI."""
        secrets = {field.text().strip() for spec, field in self._fields.items()
                  if spec.is_secret and field.text().strip()}
        return " ".join("***" if token in secrets else token for token in argv)

    def run(self) -> None:
        if self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning:
            return  # już działa - nie odpalaj drugi raz na siebie
        argv = self.build_argv()
        self.output.appendPlainText("$ " + self._display_command(argv))
        self._pending, self._eta = "", P.Eta()
        self.progress_bar.setVisible(False)
        self.progress_label.setVisible(False)
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(lambda: self._on_output(process))
        process.finished.connect(self._on_finished)
        process.start(argv[0], argv[1:])
        self._process = process
        self.run_button.setEnabled(False)
        self.stop_button.setEnabled(True)

    def stop(self) -> None:
        # Zadania tu (ekstrakcja/tłumaczenie/synteza/indeksy) checkpointują co
        # kilka scen/linii do bazy - zwykły kill() nic nie psuje, tracimy co
        # najwyżej bieżącą, niedokończoną partię, nie stan audio/głośności
        # jak w runtime.playback (tamto ma osobną, czystą ścieżkę Stop).
        if self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning:
            self._process.kill()

    def _on_finished(self, code: int, _status: object) -> None:
        if self._pending:
            self._handle_lines([self._pending])
            self._pending = ""
        self.output.appendPlainText(f"[zakończono, kod {code}]")
        self.run_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._process = None

    def _on_output(self, process: QProcess) -> None:
        text = self._pending + bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace")
        lines = text.replace("\r\n", "\n").split("\n")
        self._pending = lines.pop()  # ostatni kawałek może być urwanym wierszem
        self._handle_lines(lines)

    def _handle_lines(self, lines: list[str]) -> None:
        shown = []
        for line in lines:
            parsed = P.parse(line)
            if parsed is None:
                shown.append(line)
                continue
            stage, done, total = parsed
            self.progress_bar.setMaximum(max(total, 1))
            self.progress_bar.setValue(min(done, total))
            self.progress_label.setText(self._eta.update(stage, done, total))
            self.progress_bar.setVisible(True)
            self.progress_label.setVisible(True)
        if shown:
            self.output.appendPlainText("\n".join(shown))
