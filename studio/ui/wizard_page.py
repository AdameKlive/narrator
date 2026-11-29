"""Kreator "Nowa gra" - pierwsza strona Studio, jedna ścieżka dla laika.

1. Gra (biblioteka Steam albo folder) + sprawdzenie komputera, 2. Analiza
(ekstrakcja z podsumowaniem po ludzku), 3. Głos (z odsłuchem), 4. Lektor
(tłumaczenie + odcisk/OCR + synteza jednym przyciskiem, jeden pasek, wznawianie),
5. Graj (ustawia "Test w grze" i startuje). Pod spodem te same CLI co zakładki
trybu zaawansowanego (sekcja 6, 11: GUI to cienka nakładka na CLI).
"""
from __future__ import annotations

from contextlib import closing
import json
import os
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QProcess, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QStackedWidget, QVBoxLayout, QWidget,
)

from shared import constants as C
from shared import progress as P
from shared.voice_library import VOICES_DIR, add_voice, load_voice_library
from studio.translate.pipeline import repair_translations
from studio.ui.widgets import FORM_MAX_WIDTH, CollapsibleSection, card, page_header
from studio.wizard.keep_awake import keep_awake
from studio.wizard.project import (
    BuildProgress, GameSummary, PackInfo, StagePlan, WizardProject, build_plan, delete_pack, extract_argv,
    format_duration, game_clip_count, guess_game_process, list_packs, parse_translate_progress,
    project_for_game, stage_counts, summarize,
)
from studio.wizard.requirements import Requirement, check_all, check_ollama, start_ollama
from studio.wizard.steam import SteamGame, find_steam_root, list_installed_games

_REPO_ROOT = Path(__file__).resolve().parents[2]
_STEP_TITLES = ("Gra", "Analiza", "Głos", "Lektor", "Graj")
_STAGE_LABELS = {
    "new": "wybrana", "extracted": "przeanalizowana", "voice": "głos wybrany",
    "building": "lektor w trakcie - Otwórz, żeby wznowić", "ready": "gotowa do gry",
}
_ENGINE_NAMES = {
    "rpgmaker": "RPG Maker", "unreal3": "Unreal Engine 3", "unreal": "Unreal Engine 4/5", "unity": "Unity",
    "wwise_fmod": "dźwięk Wwise/FMOD", "generic": "nierozpoznany",
}
_STAGE_ERRORS = {
    "translate": "Tłumaczenie się zatrzymało. Najczęściej to Ollama - sprawdź, czy działa "
                 "(ikona lamy przy zegarze), i kliknij Wznów.",
    "synthesize": "Nagrywanie lektora się zatrzymało. Sprawdź, czy plik głosu nadal istnieje, i kliknij Wznów.",
    "fingerprint": "Nie udało się przygotować rozpoznawania nagrań z gry. Kliknij Wznów - jeśli błąd wraca, "
                   "pokaż szczegóły poniżej.",
    "ocr_index": "Nie udało się przygotować czytania napisów. Szczegóły poniżej.",
}


# --- tło: krótkie sprawdzenia (Ollama, nvidia-smi) nie mogą zamrozić okna ---

class _Call(QObject):
    done = Signal(object)


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], object], call: _Call) -> None:
        super().__init__()
        self._fn, self._call = fn, call

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # wynik do pokazania, nie wywrotka wątku
            result = exc
        self._call.done.emit(result)


def run_async(parent: QObject, fn: Callable[[], object], callback: Callable[[object], None]) -> None:
    call = _Call(parent)
    call.done.connect(callback)
    call.done.connect(call.deleteLater)
    QThreadPool.globalInstance().start(_Task(fn, call))


class _Runner(QObject):
    """QProcess z wierszami zamiast kawałków bufora."""

    line = Signal(str)
    finished = Signal(int)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._process: QProcess | None = None
        self._buffer = ""

    def running(self) -> bool:
        return self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning

    def start(self, argv: list[str]) -> None:
        if self.running():
            return
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.setWorkingDirectory(str(_REPO_ROOT))  # `-m studio...` musi widzieć pakiety repo
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._done)
        process.errorOccurred.connect(self._error)
        self._buffer = ""
        self._process = process
        process.start(argv[0], argv[1:])

    def stop(self) -> None:
        # Wszystkie etapy checkpointują do bazy - kill() traci co najwyżej bieżącą partię.
        if self.running():
            assert self._process is not None
            self._process.kill()

    def _read(self) -> None:
        if self._process is None:
            return
        self._buffer += bytes(self._process.readAllStandardOutput()).decode("utf-8", errors="replace")
        *lines, self._buffer = self._buffer.split("\n")
        for text in lines:
            self.line.emit(text.rstrip("\r"))

    def _error(self, error: QProcess.ProcessError) -> None:
        if error == QProcess.ProcessError.FailedToStart:
            self.line.emit("Nie udało się uruchomić procesu.")
            self._process = None
            self.finished.emit(-1)

    def _done(self, code: int, status: QProcess.ExitStatus) -> None:
        self._read()
        if self._buffer:
            self.line.emit(self._buffer)
            self._buffer = ""
        self._process = None
        self.finished.emit(code if status == QProcess.ExitStatus.NormalExit else -1)


def _ollama_ready() -> Requirement:
    result = check_ollama()
    return result if result.ok or "nie odpowiada" not in result.detail else start_ollama()


def _size(size_bytes: int) -> str:
    """Rozmiar po ludzku, po polsku: "183 MB", "1,6 GB"."""
    if size_bytes >= 1024 ** 3:
        return f"{size_bytes / 1024 ** 3:.1f} GB".replace(".", ",")
    return f"{max(1, round(size_bytes / 1024 ** 2))} MB"


def _n(value: int) -> str:
    return f"{value:,}".replace(",", "\u00a0")  # 6 846, spacja nierozdzielająca


def _label(text: str = "", name: str = "", wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(wrap)
    if name:
        label.setObjectName(name)
    return label


def _log_section() -> tuple[CollapsibleSection, QPlainTextEdit]:
    section = CollapsibleSection("Szczegóły techniczne")
    section.setMaximumWidth(FORM_MAX_WIDTH)
    log = QPlainTextEdit()
    log.setObjectName("log")
    log.setReadOnly(True)
    log.setMaximumBlockCount(C.GUI_RUNTIME_LOG_MAX_BLOCKS)
    log.setMinimumHeight(160)
    section.body_layout.addWidget(log)
    return section, log


# --- krok 1: gra ---

class _GameStep(QWidget):
    project_chosen = Signal(object)  # WizardProject
    pack_delete_requested = Signal(object)  # PackInfo
    queue_requested = Signal(object)  # list[WizardProject], w kolejności z listy

    def __init__(self) -> None:
        super().__init__()
        self._games: list[SteamGame] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self.requirements_card, self._req_layout = card()
        req_title = QHBoxLayout()
        req_title.addWidget(_label("Sprawdzenie komputera", "cardTitle"), stretch=1)
        self.recheck_button = QPushButton("Sprawdź ponownie")
        self.recheck_button.clicked.connect(self.check_requirements)
        req_title.addWidget(self.recheck_button)
        self._req_layout.addLayout(req_title)
        self._req_rows = QVBoxLayout()
        self._req_rows.setSpacing(6)
        self._req_layout.addLayout(self._req_rows)
        layout.addWidget(self.requirements_card)

        # User 2026-10-23: paczki do innych gier mają dać się usunąć z GUI - stąd
        # wiersz z przyciskami zamiast "kliknij i otwórz" (klik nie może nic kasować).
        self.recent_card, recent_layout = card()
        recent_layout.addWidget(_label("Twoje paczki lektora", "cardTitle"))
        self.recent_list = QListWidget()
        self.recent_list.setObjectName("recentList")
        self.recent_list.itemActivated.connect(self._open_recent)
        recent_layout.addWidget(self.recent_list)
        self.queue_checks: list[tuple[QCheckBox, WizardProject]] = []
        queue_row = QHBoxLayout()
        self.queue_button = QPushButton("Zrób zaznaczone po kolei")
        self.queue_button.setToolTip("Nocna kolejka: robi lektora dla zaznaczonych gier jedna po drugiej. "
                                     "Komputer nie zaśnie, a błąd w jednej grze nie zatrzyma kolejnych.")
        self.queue_button.clicked.connect(self._start_queue)
        self.queue_button.setEnabled(False)
        queue_row.addWidget(self.queue_button)
        queue_row.addStretch(1)
        recent_layout.addLayout(queue_row)
        self.queue_status = _label("", "tabDescription")
        self.queue_status.setVisible(False)
        recent_layout.addWidget(self.queue_status)
        layout.addWidget(self.recent_card)

        library_card, library_layout = card()
        library_card.setMaximumWidth(16777215)
        title_row = QHBoxLayout()
        title_row.addWidget(_label("Twoje gry ze Steama", "cardTitle"), stretch=1)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Szukaj gry…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(260)
        self.search.textChanged.connect(self._filter)
        title_row.addWidget(self.search)
        library_layout.addLayout(title_row)
        self.library_hint = _label("", "tabDescription")
        library_layout.addWidget(self.library_hint)
        self.game_list = QListWidget()
        self.game_list.setObjectName("gameGrid")
        self.game_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.game_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.game_list.setMovement(QListWidget.Movement.Static)
        self.game_list.setIconSize(QSize(C.WIZARD_COVER_WIDTH, C.WIZARD_COVER_HEIGHT))
        self.game_list.setGridSize(QSize(C.WIZARD_COVER_WIDTH + 24, C.WIZARD_COVER_HEIGHT + 48))
        self.game_list.setWordWrap(True)
        self.game_list.setSpacing(4)
        self.game_list.itemActivated.connect(self._choose_item)
        self.game_list.itemDoubleClicked.connect(self._choose_item)
        library_layout.addWidget(self.game_list, stretch=1)
        bottom = QHBoxLayout()
        manual = QPushButton("Gra spoza Steama - wskaż folder…")
        manual.setToolTip("Folder, w którym zainstalowana jest gra (ten z plikiem .exe).")
        manual.clicked.connect(self._choose_folder)
        bottom.addWidget(manual)
        bottom.addStretch(1)
        self.choose_button = QPushButton("Wybierz tę grę")
        self.choose_button.setObjectName("runButton")
        self.choose_button.setEnabled(False)
        self.choose_button.clicked.connect(lambda: self._choose_item(self.game_list.currentItem()))
        self.game_list.currentItemChanged.connect(
            lambda current, _previous: self.choose_button.setEnabled(current is not None))
        bottom.addWidget(self.choose_button)
        library_layout.addLayout(bottom)
        layout.addWidget(library_card, stretch=1)

    # wymagania
    def check_requirements(self) -> None:
        self.recheck_button.setEnabled(False)
        self._clear_rows()
        self._req_rows.addWidget(_label("Sprawdzam kartę graficzną, dysk i programy…", "tabDescription"))
        run_async(self, check_all, self.show_requirements)

    def _clear_rows(self) -> None:
        while self._req_rows.count():
            item = self._req_rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

    def show_requirements(self, result: object) -> None:
        self.recheck_button.setEnabled(True)
        self._clear_rows()
        if isinstance(result, Exception):
            self._req_rows.addWidget(_label(f"Nie udało się sprawdzić komputera: {result}", "warnText"))
            return
        requirements: list[Requirement] = list(result)  # type: ignore[arg-type]
        problems = [req for req in requirements if not req.ok]
        if not problems:
            # Wszystko w porządku = jedna linia; szczegóły w dymku, miejsce zostaje dla okładek.
            summary = _label("● Wszystko gotowe - " + ", ".join(
                req.detail.rstrip(".") for req in requirements[:2]) + ", tłumacz i głos lektora gotowe.",
                "okText")
            summary.setToolTip("\n".join(f"{req.name}: {req.detail}" for req in requirements))
            self._req_rows.addWidget(summary)
            return
        # Tylko problemy, każdy jednym etykietą (zagnieżdżone layouty nachodziły na siebie,
        # gdy okno ściskało kartę - zrzut 2026-10-21); reszta jedną szarą linią.
        for req in problems:
            row = _label(f"<span style='color:#e0a85a'>●</span> <b>{req.name}</b> - {req.detail}"
                         f"<br><span style='color:#e0a85a'>{req.fix}</span>")
            row.setTextFormat(Qt.TextFormat.RichText)
            row.setToolTip(req.needed_for)
            self._req_rows.addWidget(row)
        fine = [req.name for req in requirements if req.ok]
        if fine:
            self._req_rows.addWidget(_label("W porządku: " + ", ".join(fine) + ".", "tabDescription"))

    # biblioteka
    def load_library(self) -> None:
        root = find_steam_root()
        self._games = list_installed_games(root) if root is not None else []
        self.library_hint.setText(
            f"Znaleziono {len(self._games)} zainstalowanych gier. Kliknij okładkę, a potem \"Wybierz tę grę\"."
            if self._games else "Nie znaleziono Steama na tym komputerze - wskaż folder gry przyciskiem poniżej.")
        self.game_list.clear()
        for game in self._games:
            item = QListWidgetItem(game.name)
            item.setData(Qt.ItemDataRole.UserRole, game)
            item.setToolTip(f"{game.name}\n{game.install_dir}")
            item.setIcon(self._cover_icon(game))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.game_list.addItem(item)

    def _cover_icon(self, game: SteamGame) -> QIcon:
        size = QSize(C.WIZARD_COVER_WIDTH, C.WIZARD_COVER_HEIGHT)
        pixmap = QPixmap(str(game.cover)) if game.cover is not None else QPixmap()
        if pixmap.isNull():
            pixmap = QPixmap(size)
            pixmap.fill(Qt.GlobalColor.darkGray)
        return QIcon(pixmap.scaled(size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                   Qt.TransformationMode.SmoothTransformation).copy(0, 0, size.width(), size.height()))

    def _filter(self, text: str) -> None:
        needle = text.strip().casefold()
        for row in range(self.game_list.count()):
            item = self.game_list.item(row)
            item.setHidden(bool(needle) and needle not in item.text().casefold())

    def load_recent(self) -> None:
        self.recent_list.clear()
        self.queue_checks.clear()
        self.queue_button.setEnabled(False)
        packs = list_packs()
        row_height = 0
        for pack in packs:
            stage = (_STAGE_LABELS.get(pack.project.stage, pack.project.stage) if pack.project
                     else "zrobiona w trybie zaawansowanym")
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, pack)
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(8, 2, 4, 2)
            queue_check = QCheckBox()
            ready_for_queue = pack.project is not None and pack.project.reached("voice") and pack.project.voice_path
            queue_check.setEnabled(bool(ready_for_queue))
            queue_check.setToolTip("Dodaj do nocnej kolejki." if ready_for_queue else
                                   "Najpierw dokończ analizę gry i wybierz głos.")
            queue_check.toggled.connect(lambda _checked: self._update_queue_button())
            row_layout.addWidget(queue_check)
            if ready_for_queue:
                self.queue_checks.append((queue_check, pack.project))
            text = _label(f"<b>{pack.name}</b>  ·  {stage}  ·  {_size(pack.size_bytes)}", wrap=False)
            text.setTextFormat(Qt.TextFormat.RichText)
            text.setToolTip(str(pack.work_dir))
            row_layout.addWidget(text, stretch=1)
            open_button = QPushButton("Otwórz")
            open_button.setEnabled(pack.project is not None)
            open_button.setToolTip("Wróć do tej gry w kreatorze." if pack.project else
                                   "Paczka zrobiona poza kreatorem - użyj jej w \"Test w grze\".")
            open_button.clicked.connect(lambda _checked=False, p=pack: self._open_pack(p))
            row_layout.addWidget(open_button)
            delete_button = QPushButton("Usuń…")
            delete_button.setObjectName("deleteButton")
            delete_button.setToolTip("Usuwa tłumaczenia i nagrania lektora tej gry z dysku. Samej gry nie dotyka.")
            delete_button.clicked.connect(lambda _checked=False, p=pack: self.pack_delete_requested.emit(p))
            row_layout.addWidget(delete_button)
            # sizeHint liczony przed nałożeniem stylu (padding przycisków) - bez
            # wymuszenia polerowania przyciski wychodziły przycięte (zrzut 2026-10-23).
            for widget in (row, text, open_button, delete_button):
                widget.ensurePolished()
            row.adjustSize()
            item.setSizeHint(row.sizeHint())
            row_height = max(row_height, row.sizeHint().height())
            self.recent_list.addItem(item)
            self.recent_list.setItemWidget(item, row)
        self.recent_list.setFixedHeight(min(len(packs), C.WIZARD_PACKS_VISIBLE) * (row_height + 2) + 8)
        self.recent_card.setVisible(bool(packs))

    def _update_queue_button(self) -> None:
        self.queue_button.setEnabled(any(check.isChecked() for check, _ in self.queue_checks))

    def _start_queue(self) -> None:
        self.queue_requested.emit([project for check, project in self.queue_checks if check.isChecked()])

    def _open_pack(self, pack: PackInfo) -> None:
        if pack.project is not None:
            self.project_chosen.emit(pack.project)

    def _open_recent(self, item: QListWidgetItem | None) -> None:
        if item is not None:
            self._open_pack(item.data(Qt.ItemDataRole.UserRole))

    def _choose_item(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        game: SteamGame = item.data(Qt.ItemDataRole.UserRole)
        self.project_chosen.emit(project_for_game(game.name, game.install_dir, game.app_id))

    def _choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Folder z zainstalowaną grą")
        if path:
            folder = Path(path)
            self.project_chosen.emit(project_for_game(folder.name, folder))


# --- krok 2: analiza ---

class _AnalysisStep(QWidget):
    analysed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.project: WizardProject | None = None
        self._runner = _Runner(self)
        self._runner.line.connect(self._on_line)
        self._runner.finished.connect(self._on_finished)
        self._eta = P.Eta()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        main, inner = card()
        self.headline = _label("", "bigText")
        inner.addWidget(self.headline)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        self.busy.setFixedHeight(8)
        inner.addWidget(self.busy)
        self.details = _label("", "tabDescription")
        inner.addWidget(self.details)
        self.facts = QVBoxLayout()
        self.facts.setSpacing(4)
        inner.addLayout(self.facts)
        buttons = QHBoxLayout()
        self.rerun_button = QPushButton("Przeanalizuj ponownie")
        self.rerun_button.setToolTip("Ponowna analiza aktualizuje teksty, ale nie kasuje gotowych tłumaczeń.")
        self.rerun_button.clicked.connect(self.start)
        buttons.addWidget(self.rerun_button)
        buttons.addStretch(1)
        inner.addLayout(buttons)
        layout.addWidget(main)
        self.log_section, self.log = _log_section()
        layout.addWidget(self.log_section)
        layout.addStretch(1)

    def enter(self, project: WizardProject) -> None:
        self.project = project
        if self._runner.running():
            return
        if project.reached("extracted") and project.db_path.is_file():
            self._show_summary(summarize(project.db_path))
        else:
            self.start()

    def start(self) -> None:
        if self.project is None or self._runner.running():
            return
        self._clear_facts()
        self.headline.setText(f"Szukam dialogów w plikach gry {self.project.game_name}…")
        self.details.setText("Zwykle trwa to od kilkunastu sekund do kilku minut. Przy grach z nagranymi "
                             "głosami Narrator kopiuje też nagrania - to najdłuższa część.")
        self.busy.setRange(0, 0)  # do pierwszego wiersza postępu - pasek "pracuję"
        self._eta = P.Eta()
        self.busy.setVisible(True)
        self.details.setVisible(True)
        self.rerun_button.setVisible(False)
        argv = extract_argv(self.project)
        self.log.appendPlainText("$ " + " ".join(argv))
        self._runner.start(argv)

    def stop(self) -> None:
        self._runner.stop()

    def _on_line(self, text: str) -> None:
        parsed = P.parse(text)
        if parsed is not None:
            stage, done, total = parsed
            self.busy.setRange(0, max(total, 1))
            self.busy.setValue(min(done, total))
            self.details.setText(self._eta.update(stage, done, total))
            return
        self.log.appendPlainText(text)
        if self.project is not None and text.startswith("{") and '"extractor"' in text:
            try:
                self.project.extractor = json.loads(text).get("extractor")
            except ValueError:
                pass

    def _on_finished(self, code: int) -> None:
        self.busy.setVisible(False)
        self.rerun_button.setVisible(True)
        project = self.project
        if project is None:
            return
        if code != 0 or not project.db_path.is_file():
            self.headline.setText("Nie udało się przeanalizować gry.")
            self.details.setText("Narrator nie zna jeszcze formatu plików tej gry albo coś przerwało analizę. "
                                 "Rozwiń \"Szczegóły techniczne\" poniżej - przyda się przy zgłoszeniu.")
            self.log_section.toggle.setChecked(True)
            return
        summary = summarize(project.db_path)
        project.has_dubbing = summary.with_voice > 0
        if summary.translatable:
            project.advance("extracted")
        project.save()
        self._show_summary(summary)

    def _clear_facts(self) -> None:
        while self.facts.count():
            item = self.facts.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

    def _fact(self, text: str, name: str = "factText") -> None:
        self.facts.addWidget(_label(text, name))

    def _show_summary(self, summary: GameSummary) -> None:
        assert self.project is not None
        self.busy.setVisible(False)
        self._clear_facts()
        if not summary.translatable:
            self.headline.setText("W tej grze nie znaleziono dialogów.")
            self.details.setText("Gra może trzymać teksty w formacie, którego Narrator jeszcze nie zna. "
                                 "Szczegóły techniczne są poniżej.")
            return
        # User 2026-10-23 (BL2 ze spolszczeniem): "pokazuje że będzie tłumaczyć mimo że wgrałem
        # spolszczenie" - gotowe tłumaczenie (z gry albo wcześniejsze) liczymy jako zrobione.
        remaining = summary.translatable - summary.translated
        if summary.translated:
            self.headline.setText(f"Znaleziono {_n(summary.translatable)} tekstów, z czego {_n(summary.translated)} "
                                  f"ma już polskie tłumaczenie. Do przetłumaczenia: {_n(remaining)}.")
        else:
            self.headline.setText(f"Znaleziono {_n(summary.translatable)} tekstów do przetłumaczenia.")
        self.details.setText("")
        self.details.setVisible(False)
        if summary.dialog:
            self._fact(f"W tym {_n(summary.dialog)} kwestii dialogowych.")
        if self.project.has_dubbing:
            self._fact(f"Gra ma oryginalne nagrania głosów ({_n(summary.with_voice)} kwestii). Lektor będzie "
                       "rozpoznawał po dźwięku, która kwestia właśnie leci.")
        else:
            # User 2026-10-23 (BL2): "każdy borderlands ma dubbing" - brak nagrań w bazie znaczy,
            # że Narrator ich nie odczytał, a nie że gra ich nie ma. Nie twierdzimy więcej, niż wiemy.
            self._fact("Nie odczytano nagranych głosów tej gry - albo ich nie ma, albo są w formacie, którego "
                       "Narrator jeszcze nie obsługuje. Lektor będzie czytał napisy z ekranu - przed grą "
                       "zaznaczysz myszką, gdzie się pojawiają (napisy w grze muszą być włączone).")
        engine = _ENGINE_NAMES.get(self.project.extractor or "", "")
        if engine:
            self._fact(f"Rozpoznany silnik gry: {engine}.", "tabDescription")
        if self.project.extractor == "generic":
            self._fact("Uwaga: format gry nie został rozpoznany, więc część znalezionych tekstów może być "
                       "śmieciami z plików programu.", "warnText")
        if summary.translated:
            self._fact("Polskie tłumaczenie zainstalowane w grze (np. spolszczenie) jest brane od razu - "
                       f"tłumacz zajmie się tylko resztą. Z gotowym lektorem: {_n(summary.with_audio)}.",
                       "tabDescription")
        self.analysed.emit()


# --- krok 3: głos ---

class _VoiceStep(QWidget):
    voice_chosen = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.project: WizardProject | None = None
        self._player = None  # QMediaPlayer tworzony przy pierwszym odsłuchu (offscreen bez audio)
        self._sample = _Runner(self)
        self._sample.finished.connect(self._sample_finished)
        self._group = QButtonGroup(self)
        self._group.buttonToggled.connect(self._on_toggled)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        main, inner = card()
        inner.addWidget(_label("Wybierz głos lektora", "cardTitle"))
        inner.addWidget(_label("Lektor przeczyta polskie tłumaczenie barwą wybranego nagrania. Posłuchaj "
                               "próbek i zaznacz tę, która pasuje do gry.", "tabDescription"))
        inner.addWidget(_label(f"Głosy to nagrania z folderu {VOICES_DIR} - wrzuć tam plik (WAV, MP3, FLAC), "
                               "a pojawi się na liście pod nazwą pliku. Tylko Twój głos albo taki, na który "
                               "masz zgodę.", "tabDescription"))
        self._rows = QVBoxLayout()
        self._rows.setSpacing(6)
        inner.addLayout(self._rows)
        buttons = QHBoxLayout()
        add = QPushButton("Dodaj własny głos…")
        add.setToolTip("Nagranie WAV lub MP3, kilka-kilkanaście sekund czystej mowy. Tylko Twój głos albo "
                       "taki, na który masz zgodę.")
        add.clicked.connect(self._add_voice)
        buttons.addWidget(add)
        open_folder = QPushButton("Otwórz folder z głosami")
        open_folder.setToolTip("Wrzuć tu nagrania lektorów i kliknij \"Odśwież listę\".")
        open_folder.clicked.connect(self._open_folder)
        buttons.addWidget(open_folder)
        refresh = QPushButton("Odśwież listę")
        refresh.clicked.connect(lambda: self._fill(load_voice_library()))
        buttons.addWidget(refresh)
        self.sample_button = QPushButton("Posłuchaj, jak przeczyta polski tekst")
        self.sample_button.setToolTip("Lektor czyta krótki próbny tekst wybranym głosem. Pierwsze "
                                      "uruchomienie trwa do minuty - ładuje się model głosu.")
        self.sample_button.clicked.connect(self._make_sample)
        buttons.addWidget(self.sample_button)
        buttons.addStretch(1)
        inner.addLayout(buttons)
        self.status = _label("", "tabDescription")
        inner.addWidget(self.status)
        layout.addWidget(main)
        layout.addStretch(1)

    def enter(self, project: WizardProject) -> None:
        self.project = project
        self._fill(load_voice_library())

    def stop(self) -> None:
        self._sample.stop()
        if self._player is not None:
            self._player.stop()

    def _fill(self, voices: dict[str, str]) -> None:
        for button in self._group.buttons():
            self._group.removeButton(button)
        while self._rows.count():
            item = self._rows.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        if not voices:
            self._rows.addWidget(_label("Biblioteka głosów jest pusta - dodaj własny głos przyciskiem poniżej.",
                                        "warnText"))
        for name, path in voices.items():
            row = QWidget()
            row.setObjectName("voiceRow")
            line = QHBoxLayout(row)
            line.setContentsMargins(10, 6, 10, 6)
            radio = QRadioButton(name)
            radio.setProperty("voice_path", path)
            missing = not Path(path).is_file()
            radio.setEnabled(not missing)
            radio.setToolTip("Brak pliku: " + path if missing else path)
            self._group.addButton(radio)
            line.addWidget(radio, stretch=1)
            listen = QPushButton("Odsłuchaj nagranie")
            listen.setEnabled(not missing)
            listen.clicked.connect(lambda _checked=False, p=path: self._play(p))
            line.addWidget(listen)
            self._rows.addWidget(row)
            if self.project is not None and self.project.voice_path == path and not missing:
                radio.setChecked(True)

    def _on_toggled(self, button: QRadioButton, checked: bool) -> None:
        if not checked or self.project is None:
            return
        self.project.voice_name = button.text()
        self.project.voice_path = str(button.property("voice_path"))
        self.project.advance("voice")
        self.project.save()
        self.voice_chosen.emit()

    def _play(self, path: str) -> None:
        if self._player is None:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self._player = QMediaPlayer(self)
            self._audio_output = QAudioOutput(self)
            self._player.setAudioOutput(self._audio_output)
        self._player.stop()
        self._player.setSource(QUrl.fromLocalFile(path))
        self._player.play()

    def _make_sample(self) -> None:
        if self.project is None or not self.project.voice_path:
            self.status.setText("Najpierw zaznacz głos na liście.")
            return
        if self._sample.running():
            return
        out = self.project.work_dir / "probka_glosu.wav"
        self.project.work_dir.mkdir(parents=True, exist_ok=True)
        self.status.setText("Lektor przygotowuje próbkę… (pierwszy raz do minuty). Otworzy się sama.")
        self.sample_button.setEnabled(False)
        self._sample.start([sys.executable, "-X", "utf8", "-u", "-m", "tools.test_voice_style",
                            "--backend", C.WIZARD_TTS_BACKEND, "--voice", self.project.voice_path,
                            "--out", str(out)])

    def _sample_finished(self, code: int) -> None:
        self.sample_button.setEnabled(True)
        self.status.setText("" if code == 0 else "Nie udało się zrobić próbki - sprawdź \"Sprawdzenie "
                                                  "komputera\" w kroku 1 (karta graficzna, model głosu).")

    def _open_folder(self) -> None:
        VOICES_DIR.mkdir(parents=True, exist_ok=True)
        os.startfile(VOICES_DIR)  # noqa: S606 - lokalny program, Windows

    def _add_voice(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Nagranie głosu", "",
                                              "Nagrania (*.wav *.mp3 *.flac *.ogg *.m4a)")
        if not path:
            return
        consent = QMessageBox.question(
            self, "Dodaj głos", "Czy to Twój głos albo masz zgodę jego właściciela na użycie go jako lektora?\n\n"
            "Narrator nie klonuje cudzych głosów bez zgody.")
        if consent != QMessageBox.StandardButton.Yes:
            return
        name, ok = QInputDialog.getText(self, "Dodaj głos", "Nazwa głosu na liście:", text=Path(path).stem)
        if not ok or not name.strip():
            return
        copied = add_voice(name.strip(), path)  # kopia w folderze głosów - oryginał zostaje na miejscu
        if self.project is not None:
            self.project.voice_path = copied
        self._fill(load_voice_library())


# --- krok 4: lektor ---

class _BuildStep(QWidget):
    built = Signal()
    failed = Signal(str)
    paused = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.project: WizardProject | None = None
        self._plan: list[StagePlan] = []
        self._queue: list[StagePlan] = []
        self._current: StagePlan | None = None
        self._progress: BuildProgress | None = None
        self._clips = 0
        self._stopping = False
        self._translate_base = 0
        self._synth_partial = False
        self._runner = _Runner(self)
        self._runner.line.connect(self._on_line)
        self._runner.finished.connect(self._on_finished)
        self._timer = QTimer(self)
        self._timer.setInterval(C.WIZARD_PROGRESS_POLL_MS)
        self._timer.timeout.connect(self._poll)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        main, inner = card()
        inner.addWidget(_label("Co się teraz stanie", "cardTitle"))
        self.plan_label = _label("", "factText")
        self.plan_label.setTextFormat(Qt.TextFormat.RichText)
        inner.addWidget(self.plan_label)
        self.estimate_label = _label("", "tabDescription")
        inner.addWidget(self.estimate_label)
        buttons = QHBoxLayout()
        self.start_button = QPushButton("Zrób lektora")
        self.start_button.setObjectName("bigButton")
        self.start_button.clicked.connect(self.start)
        buttons.addWidget(self.start_button)
        self.pause_button = QPushButton("Wstrzymaj")
        self.pause_button.setObjectName("stopButton")
        self.pause_button.setToolTip("Zatrzymuje pracę. Wszystko, co już gotowe, zostaje - Wznów zaczyna od "
                                     "miejsca przerwania.")
        self.pause_button.clicked.connect(self.pause)
        self.pause_button.setVisible(False)
        buttons.addWidget(self.pause_button)
        buttons.addStretch(1)
        inner.addLayout(buttons)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(14)
        inner.addWidget(self.bar)
        self.stage_label = _label("", "bigText")
        inner.addWidget(self.stage_label)
        self.eta_label = _label("", "tabDescription")
        inner.addWidget(self.eta_label)
        self.error_label = _label("", "warnText")
        self.error_label.setVisible(False)
        inner.addWidget(self.error_label)
        inner.addWidget(_label("Możesz w każdej chwili zamknąć program. Przy następnym uruchomieniu kliknij "
                               "tę grę na liście \"Ostatnio\" - praca ruszy od miejsca przerwania.",
                               "tabDescription"))
        layout.addWidget(main)
        self.log_section, self.log = _log_section()
        layout.addWidget(self.log_section)
        layout.addStretch(1)

    def running(self) -> bool:
        return self._runner.running()

    def enter(self, project: WizardProject) -> None:
        self.project = project
        if self.running():
            return
        self._prepare()
        if project.stage == "building":
            self.start_button.setText("Wznów")
        elif project.stage == "ready":
            self.start_button.setText("Uzupełnij brakujące")
            self.start_button.setToolTip("Lektor jest gotowy - ten przycisk dorobi tylko to, czego brakuje.")
        else:
            self.start_button.setText("Zrób lektora")

    def _prepare(self) -> None:
        assert self.project is not None
        self._plan = build_plan(self.project)
        self._progress = BuildProgress(self._plan)
        self._clips = game_clip_count(self.project.audio_dir) if self.project.has_dubbing else 0
        self._refresh_counts()
        assert self._progress is not None
        items = []
        for number, stage in enumerate(self._plan, start=1):
            done, total = self._progress.counts[stage.key]
            state = "gotowe" if done >= total else (f"{_n(done)} z {_n(total)}" if done
                                                    else f"do zrobienia: {_n(total)}")
            items.append(f"{number}. {stage.title} - {state}")
        voice = self.project.voice_name or "wybrany głos"
        self.plan_label.setText("<br>".join(items) + f"<br><span style='color:#8a8b94'>Głos: {voice}. "
                                "Tłumaczy Bielik na Twoim komputerze, za darmo.</span>")
        remaining = self._progress.remaining_s()
        self.estimate_label.setText("Wszystko jest już gotowe." if remaining < 1
                                    else f"Szacowany czas: {format_duration(remaining)} (karta graficzna "
                                         "pracuje cały czas - komputer może być głośniejszy).")
        self._show_progress()

    def _refresh_counts(self) -> None:
        if self.project is None or self._progress is None:
            return
        try:
            summary = summarize(self.project.db_path)
        except Exception:  # baza chwilowo zablokowana przez etap w tle - spróbujemy za chwilę
            return
        for stage in self._plan:
            done, total = stage_counts(stage.key, summary, self._clips)
            if stage.key == "translate" and self._current is stage:
                done = max(done, self._progress.counts.get("translate", (0, 0))[0])
            self._progress.update(stage.key, done, total)
        self._summary = summary

    def start(self) -> None:
        if self.project is None or self.running():
            return
        if not self.project.voice_path or not Path(self.project.voice_path).is_file():
            self._fail("Nie wybrano głosu albo plik głosu zniknął - wróć do kroku \"Głos\".")
            return
        self.error_label.setVisible(False)
        if self.project.db_path.is_file():
            with closing(sqlite3.connect(self.project.db_path)) as conn:
                repair_translations(conn)
        self._prepare()
        assert self._progress is not None
        self._queue = [stage for stage in self._plan
                       if stage.key == "ocr_index" or not self._progress.stage_done(stage.key)]
        if any(stage.key == "translate" for stage in self._queue):
            self.start_button.setEnabled(False)
            self.stage_label.setText("Uruchamiam tłumacza (Ollama)…")
            run_async(self, _ollama_ready, self._after_ollama_check)
        else:
            self._begin()

    def _after_ollama_check(self, result: object) -> None:
        self.start_button.setEnabled(True)
        if isinstance(result, Requirement) and not result.ok:
            self._fail(f"{result.detail} {result.fix}")
            return
        self._begin()

    def _begin(self) -> None:
        assert self.project is not None
        self.project.advance("building")
        self.project.save()
        self._stopping = False
        self.start_button.setVisible(False)
        self.pause_button.setVisible(True)
        self._timer.start()
        self._run_next()

    def _run_next(self) -> None:
        assert self.project is not None and self._progress is not None
        if not self._queue:
            self._finish_all()
            return
        stage = self._queue.pop(0)
        self._current = stage
        self._synth_partial = False
        self._translate_base = self._progress.counts.get("translate", (0, 0))[0]
        self.log.appendPlainText("$ " + " ".join(stage.argv))
        self._runner.start(stage.argv)
        self._show_progress()

    def pause(self) -> None:
        self._stopping = True
        self._runner.stop()

    def stop(self) -> None:
        self.pause()

    def _on_line(self, text: str) -> None:
        if P.parse(text) is not None:
            return
        self.log.appendPlainText(text)
        if self._current is None or self._progress is None:
            return
        if self._current.key == "translate":
            parsed = parse_translate_progress(text)
            if parsed is not None:
                done, pending = parsed
                total = self._progress.counts.get("translate", (0, 0))[1]
                self._progress.update("translate", min(total, self._translate_base + done), total)
                self._show_progress()
        elif self._current.key == "synthesize" and text.startswith("Bez audio:"):
            self._synth_partial = True

    def _poll(self) -> None:
        self._refresh_counts()
        self._show_progress()

    def _show_progress(self) -> None:
        if self._progress is None:
            return
        self.bar.setValue(round(self._progress.fraction() * 1000))
        if self._current is not None and self.running():
            number = self._plan.index(self._current) + 1
            done, total = self._progress.counts.get(self._current.key, (0, 0))
            amount = "" if self._current.key == "ocr_index" else f" - {_n(done)} z {_n(total)}"
            self.stage_label.setText(f"Krok {number} z {len(self._plan)}: {self._current.title}{amount}")
            self.eta_label.setText(f"Zostało {format_duration(self._progress.remaining_s())}. "
                                   "Pierwsze minuty każdego kroku są wolniejsze - ładuje się model.")

    def _on_finished(self, code: int) -> None:
        stage = self._current
        self._refresh_counts()
        if self._stopping or stage is None:
            self._timer.stop()
            self._current = None
            self.pause_button.setVisible(False)
            self.start_button.setVisible(True)
            self.start_button.setText("Wznów")
            self.stage_label.setText("Wstrzymano. Gotowe części zostają - Wznów zacznie od miejsca przerwania.")
            self.eta_label.setText("")
            self._show_progress()
            self.paused.emit()
            return
        if code != 0 and not (stage.key == "synthesize" and code == 1 and self._synth_partial):
            self._timer.stop()
            self._current = None
            self._fail(_STAGE_ERRORS.get(stage.key, "Coś poszło nie tak - szczegóły poniżej."))
            self.log_section.toggle.setChecked(True)
            return
        self._run_next()

    def _fail(self, message: str) -> None:
        self.pause_button.setVisible(False)
        self.start_button.setVisible(True)
        self.start_button.setEnabled(True)
        if self.project is not None and self.project.stage == "building":
            self.start_button.setText("Wznów")
        self.stage_label.setText("")
        self.eta_label.setText("")
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self.failed.emit(message)

    def _finish_all(self) -> None:
        assert self.project is not None
        self._timer.stop()
        self._current = None
        self.project.advance("ready")
        self.project.save()
        self.pause_button.setVisible(False)
        self.start_button.setVisible(True)
        self.start_button.setText("Uzupełnij brakujące")
        self._refresh_counts()
        self.bar.setValue(1000)
        summary = getattr(self, "_summary", GameSummary())
        self.stage_label.setText("Lektor gotowy!")
        notes = []
        if summary.synth_failed:
            notes.append(f"{summary.synth_failed} kwestii nie dało się nagrać (np. same znaki) - gra bez nich.")
        if summary.untranslated:
            notes.append(f"{summary.untranslated} kwestii zostało po angielsku (głównie imiona i okrzyki) - "
                         "lista w Korekcie.")
        self.eta_label.setText(" ".join(notes) or "Przejdź do kroku Graj.")
        self.built.emit()


# --- krok 5: graj ---

class _PlayStep(QWidget):
    play_requested = Signal(object)  # WizardProject

    def __init__(self) -> None:
        super().__init__()
        self.project: WizardProject | None = None
        self._picker = _Runner(self)
        self._picker.finished.connect(self._picked)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        main, inner = card()
        inner.addWidget(_label("Gotowe do gry", "cardTitle"))
        self.intro = _label("", "tabDescription")
        inner.addWidget(self.intro)
        process_row = QHBoxLayout()
        process_label = _label("Program gry", wrap=False)
        process_label.setFixedWidth(150)
        process_row.addWidget(process_label)
        self.process_field = QLineEdit()
        self.process_field.setPlaceholderText("np. Game.exe")
        self.process_field.setToolTip("Nazwa programu gry - tylko on jest ściszany, gdy mówi lektor. "
                                      "Narrator zgadł ją z folderu gry; zmień, jeśli gra nazywa się inaczej "
                                      "w Menedżerze zadań.")
        self.process_field.editingFinished.connect(self._save_process)
        process_row.addWidget(self.process_field, stretch=1)
        inner.addLayout(process_row)
        layout.addWidget(main)

        self.ocr_card, ocr = card()
        ocr.addWidget(_label("Gdzie pojawiają się napisy?", "cardTitle"))
        ocr.addWidget(_label("Uruchom grę i dojdź do miejsca, gdzie widać napis dialogowy. Potem kliknij "
                             "przycisk poniżej i przeciągnij myszką prostokąt wokół napisu (Esc anuluje). "
                             "Wystarczy zrobić to raz.", "tabDescription"))
        region_row = QHBoxLayout()
        self.region_button = QPushButton("Zaznacz napisy na ekranie")
        self.region_button.clicked.connect(self._pick_region)
        region_row.addWidget(self.region_button)
        self.region_status = _label("", "factText")
        region_row.addWidget(self.region_status, stretch=1)
        ocr.addLayout(region_row)
        layout.addWidget(self.ocr_card)

        buttons = QHBoxLayout()
        self.launch_button = QPushButton("Uruchom grę")
        self.launch_button.setToolTip("Otwiera grę przez Steama.")
        self.launch_button.clicked.connect(self._launch_game)
        buttons.addWidget(self.launch_button)
        self.play_button = QPushButton("Graj z lektorem")
        self.play_button.setObjectName("bigButton")
        self.play_button.setToolTip("Włącza lektora w tle. Zatrzymasz go w zakładce \"Test w grze\" (F6).")
        self.play_button.clicked.connect(self._play)
        buttons.addWidget(self.play_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.status = _label("", "warnText")
        layout.addWidget(self.status)
        layout.addStretch(1)

    def enter(self, project: WizardProject) -> None:
        self.project = project
        if not project.game_process:
            project.game_process = guess_game_process(project.game_dir)
            project.save()
        self.process_field.setText(project.game_process or "")
        self.ocr_card.setVisible(not project.has_dubbing)
        self.launch_button.setVisible(bool(project.app_id))
        if project.has_dubbing:
            self.intro.setText("Włącz grę i kliknij \"Graj z lektorem\". Oryginalne głosy zostaną ściszone, "
                               "a polski lektor przeczyta każdą rozpoznaną kwestię.")
        else:
            self.intro.setText("Włącz grę, zaznacz raz miejsce napisów i kliknij \"Graj z lektorem\". "
                               "Lektor przeczyta po polsku każdy napis, który rozpozna.")
        self._show_region()

    def _save_process(self) -> None:
        if self.project is not None:
            self.project.game_process = self.process_field.text().strip() or None
            self.project.save()

    def _region_path(self) -> Path | None:
        assert self.project is not None
        path = self.project.region_file or self.project.work_dir / "region.json"
        return path if path.is_file() else None

    def _show_region(self) -> None:
        region = self._region_path()
        if region is None:
            self.region_status.setText("Jeszcze nie zaznaczono.")
            return
        try:
            data = json.loads(region.read_text(encoding="utf-8"))
            self.region_status.setText(f"Zaznaczono obszar {data['width']} × {data['height']} px.")
        except (OSError, ValueError, KeyError):
            self.region_status.setText("Zaznaczony obszar jest uszkodzony - zaznacz ponownie.")

    def _pick_region(self) -> None:
        if self.project is None or self._picker.running():
            return
        self.project.work_dir.mkdir(parents=True, exist_ok=True)
        self.region_status.setText("Przeciągnij prostokąt wokół napisu…")
        self._picker.start([sys.executable, "-X", "utf8", "-u", "-m", "tools.pick_screen_region",
                            "--out", str(self.project.work_dir / "region.json")])

    def _picked(self, _code: int) -> None:
        if self.project is not None and (self.project.work_dir / "region.json").is_file():
            self.project.region_file = self.project.work_dir / "region.json"
            self.project.save()
        self._show_region()

    def _launch_game(self) -> None:
        if self.project is not None and self.project.app_id and sys.platform == "win32":
            os.startfile(f"steam://rungameid/{self.project.app_id}")  # noqa: S606 - lokalny skrót Steama

    def _play(self) -> None:
        if self.project is None:
            return
        self._save_process()
        if not self.project.game_process:
            self.status.setText("Wpisz nazwę programu gry - bez niej nie da się ściszać oryginału.")
            return
        if not self.project.has_dubbing and self._region_path() is None:
            self.status.setText("Najpierw zaznacz, gdzie na ekranie pojawiają się napisy.")
            return
        self.status.setText("")
        self.play_requested.emit(self.project)


# --- całość ---

class _StepBar(QWidget):
    step_clicked = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        self.buttons: list[QPushButton] = []
        for number, title in enumerate(_STEP_TITLES, start=1):
            button = QPushButton(f"{number}  {title}")
            button.setObjectName("wizardStep")
            button.clicked.connect(lambda _checked=False, index=number - 1: self.step_clicked.emit(index))
            self.buttons.append(button)
            row.addWidget(button)
        row.addStretch(1)

    def update_state(self, current: int, available: int) -> None:
        for index, button in enumerate(self.buttons):
            state = "current" if index == current else ("done" if index <= available else "todo")
            button.setProperty("state", state)
            button.setEnabled(index <= available)
            button.style().unpolish(button)
            button.style().polish(button)


class WizardPage(QWidget):
    play_requested = Signal(object)  # WizardProject - app.py ustawia "Test w grze"
    project_opened = Signal(object)

    def __init__(self, autoload: bool = True) -> None:
        super().__init__()
        self.project: WizardProject | None = None
        self._queue_items: list[WizardProject] = []
        self._queue_total = 0
        self._queue_current: WizardProject | None = None
        self._queue_results: list[str] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        page_header(layout, "Nowa gra", "Polski lektor do gry w pięciu krokach: wybierz grę, Narrator "
                                        "przeanalizuje jej pliki, wybierzesz głos, a resztę zrobi jeden przycisk.")
        self.game_title = _label("", "gameTitle")
        layout.addWidget(self.game_title)
        self.step_bar = _StepBar()
        self.step_bar.step_clicked.connect(self.go_to)
        layout.addWidget(self.step_bar)

        self.game_step = _GameStep()
        self.analysis_step = _AnalysisStep()
        self.voice_step = _VoiceStep()
        self.build_step = _BuildStep()
        self.play_step = _PlayStep()
        self.stack = QStackedWidget()
        for step in (self.game_step, self.analysis_step, self.voice_step, self.build_step, self.play_step):
            self.stack.addWidget(step)
        layout.addWidget(self.stack, stretch=1)

        nav = QHBoxLayout()
        self.back_button = QPushButton("Wstecz")
        self.back_button.clicked.connect(lambda: self.go_to(self.stack.currentIndex() - 1))
        self.next_button = QPushButton("Dalej")
        self.next_button.setObjectName("runButton")
        self.next_button.clicked.connect(lambda: self.go_to(self.stack.currentIndex() + 1))
        nav.addWidget(self.back_button)
        nav.addStretch(1)
        nav.addWidget(self.next_button)
        layout.addLayout(nav)

        self.game_step.project_chosen.connect(self.open_project)
        self.game_step.pack_delete_requested.connect(self.delete_pack)
        self.game_step.queue_requested.connect(self.run_queue)
        self.build_step.built.connect(lambda: self._queue_step("gotowe"))
        self.build_step.failed.connect(lambda message: self._queue_step(f"BŁĄD: {message}"))
        self.build_step.paused.connect(self._queue_paused)
        self.analysis_step.analysed.connect(self._update_nav)
        self.voice_step.voice_chosen.connect(self._update_nav)
        self.build_step.built.connect(self._update_nav)
        self.play_step.play_requested.connect(self.play_requested)
        self._update_nav()
        if autoload:
            self.game_step.check_requirements()
            self.game_step.load_library()
            self.game_step.load_recent()

    def run_queue(self, projects: list[WizardProject]) -> None:
        """Nocna kolejka (user 2026-11-06: "na noc puścić 3 procesy"): gry jedna po drugiej, bo
        Bielik i silnik mowy dzielą kartę graficzną. Błąd gry nie zatrzymuje kolejnych."""
        if self.build_step.running():
            QMessageBox.information(self, "Kolejka", "Trwa robienie lektora - wstrzymaj je przed startem kolejki.")
            return
        self._queue_items = list(projects)
        self._queue_total = len(projects)
        self._queue_current = None
        self._queue_results = []
        keep_awake(True)
        self._queue_next()

    def _queue_next(self) -> None:
        if not self._queue_items:
            self._queue_finish()
            return
        project = self._queue_items.pop(0)
        self._queue_current = project
        self.open_project(project)
        number = self._queue_total - len(self._queue_items)
        self.game_title.setText(f"{project.game_name} (kolejka: {number} z {self._queue_total})")
        self.build_step.start()

    def _queue_step(self, result: str) -> None:
        if self._queue_current is None:
            return
        self._queue_results.append(f"{self._queue_current.game_name}: {result}")
        self._queue_current = None
        # Po powrocie z obsługi etapu - start następnej gry nie może siedzieć w sygnale poprzedniej.
        QTimer.singleShot(0, self._queue_next)

    def _queue_paused(self) -> None:
        if self._queue_current is None:
            return
        self._queue_results.append(f"{self._queue_current.game_name}: wstrzymano")
        self._queue_results += [f"{project.game_name}: nie zaczęto" for project in self._queue_items]
        self._queue_items, self._queue_current = [], None
        self._queue_finish()

    def _queue_finish(self) -> None:
        keep_awake(False)
        report = "\n".join(self._queue_results)
        try:
            Path(C.WIZARD_QUEUE_REPORT).write_text(f"{time.strftime('%Y-%m-%d %H:%M')}\n{report}\n", encoding="utf-8")
        except OSError:
            pass
        self.go_to(0)
        self.game_step.queue_status.setText("Kolejka zakończona:\n" + report)
        self.game_step.queue_status.setVisible(True)

    def _available(self) -> int:
        """Najdalszy krok, do którego wolno przejść - wynika ze stanu projektu."""
        project = self.project
        if project is None:
            return 0
        if not project.reached("extracted"):
            return 1
        if not project.reached("voice") or not project.voice_path:
            return 2
        if not project.reached("ready"):
            return 3
        return 4

    def open_project(self, project: WizardProject) -> None:
        if self.build_step.running():
            QMessageBox.information(self, "Nowa gra", "Trwa robienie lektora - wstrzymaj je przed zmianą gry.")
            return
        self.analysis_step.stop()
        self.project = project
        project.save()
        self.game_title.setText(project.game_name)
        self.project_opened.emit(project)
        self.go_to(min(self._available(), 3))

    def delete_pack(self, pack: PackInfo) -> None:
        is_open = self.project is not None and self.project.work_dir.resolve() == pack.work_dir.resolve()
        if is_open and self.build_step.running():
            QMessageBox.information(self, "Usuń paczkę", "Dla tej gry właśnie robi się lektor - wstrzymaj to "
                                                         "przed usunięciem paczki.")
            return
        answer = QMessageBox.question(
            self, "Usuń paczkę",
            f"Usunąć paczkę lektora „{pack.name}”?\n\n"
            f"Zwolni się {_size(pack.size_bytes)}. Znikną tłumaczenia i nagrania lektora tej gry "
            f"(folder {pack.work_dir}).\nSamej gry to nie dotyka. Tego nie da się cofnąć.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        if is_open:
            self.analysis_step.stop()
            self.voice_step.stop()
        try:
            delete_pack(pack.work_dir)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "Usuń paczkę", f"Nie udało się usunąć paczki: {exc}")
        if is_open:
            self.project = None
            self.game_title.setText("")
        self.go_to(0)

    def go_to(self, index: int) -> None:
        index = max(0, min(index, self._available()))
        steps = (self.game_step, self.analysis_step, self.voice_step, self.build_step, self.play_step)
        self.stack.setCurrentIndex(index)
        if index == 0:
            self.game_step.load_recent()
        elif self.project is not None:
            steps[index].enter(self.project)  # type: ignore[attr-defined]
        self._update_nav()

    def _update_nav(self) -> None:
        current = self.stack.currentIndex()
        available = self._available()
        self.step_bar.update_state(current, available)
        self.back_button.setVisible(current > 0)
        self.next_button.setVisible(current < len(_STEP_TITLES) - 1)
        self.next_button.setEnabled(current < available)

    def shutdown(self) -> None:
        self.analysis_step.stop()
        self.voice_step.stop()
        self.build_step.stop()
        keep_awake(False)
