"""Zakładka pierwszego testu: GUI -> runtime.playback -> gotowe audio.

Cienka nakładka na CLI (sekcja 6, 11), jak reszta Studio - uruchamia
`python -m runtime.playback ...` jako osobny proces, więc GUI nigdy nie
blokuje się na obliczeniach audio. QProcess nie ma w PySide6 sposobu na
dopisanie CREATE_NEW_PROCESS_GROUP (potrzebne do czystego CTRL_BREAK_EVENT),
więc główny proces idzie przez `subprocess.Popen` w osobnym `QThread`
(czytanie stdout jest blokujące, ale w wątku roboczym - Qt loop nie stoi).

Zgodnie z `docs/CLAUDE_GUI_FIRST_TEST_HANDOFF.md`:
- kontrola packa PRZED Start (brak audio ma być widoczny, nie udawany jako
  brak rozpoznania),
- Stop wysyła CTRL_BREAK_EVENT (proces kończy `with ExitStack()` w
  `runtime.playback.main()` - przywraca głośność, zamyka źródła/gracza/
  skróty), z awaryjnym kill() dopiero po `GUI_RUNTIME_STOP_GRACE_MS`,
- Start drugi raz na już działający proces jest zablokowany,
- domyślnie ducking tylko procesu gry (`--all-apps` wymaga świadomego
  zaznaczenia).
"""
from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QSlider, QSpinBox, QVBoxLayout, QWidget,
)

from runtime.device_list import list_wasapi_outputs
from shared import constants as C
from shared.pack import DB_FILENAME, check_pack
from studio.mods_install import find_target, install
from studio.ocr_index.build_index import build_index
from studio.ui.widgets import FORM_MAX_WIDTH, CollapsibleSection, card, page_header

_WINDOWS = sys.platform == "win32"
_LABEL_WIDTH = 160  # wspólna kolumna etykiet w karcie, jak w formularzach CliRunnerTab
# Akcje skrótów w kolejności wyświetlania; stop/quit mają własne flagi CLI.
_HOTKEY_LABELS = {
    'volume_up': "Głośniej", 'volume_down': "Ciszej", 'speed_up': "Szybciej", 'speed_down': "Wolniej",
    'repeat': "Powtórz ostatnią kwestię", 'stop': "Pomiń bieżącą kwestię",
    'mute': "Wycisz / włącz lektora", 'quit': "Zakończ lektora",
}
_DEFAULT_MARK = "  [domyślne]"
_DEFAULT_HOTKEYS = {**C.M3_CONTROL_HOTKEYS, 'stop': C.M3_STOP_HOTKEY, 'quit': C.M3_QUIT_HOTKEY}
# Linie z runtime.playback (_log_volume/_log_speed) - suwaki nadążają za skrótami.
_VOLUME_LINE = re.compile(r"Głośność lektora: (\d+)%")
_SPEED_LINE = re.compile(r"Tempo lektora: (\d+(?:\.\d+)?)")


def _speed_text(percent: int) -> str:
    return f"Tempo lektora: {percent / C.PERCENT_SCALE:.2f}".replace(".", ",") + "×"


class _ProcessWorker(QObject):
    """Żyje w osobnym QThread; blokujące czytanie stdout nie dotyka pętli Qt."""

    line_received = Signal(str)
    process_finished = Signal(int)

    def __init__(self, argv: list[str]) -> None:
        super().__init__()
        self._argv = argv
        self.process: subprocess.Popen[str] | None = None

    def run(self) -> None:
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        # CREATE_NO_WINDOW: GUI może być odpalone przez pythonw (bez własnej
        # konsoli, studio_gui.bat, user 2026-09-11: "bez konsoli") - bez tej flagi
        # Windows tworzyłby NOWĄ, widoczną konsolę dla tego procesu potomnego,
        # zamieniając "jedno okno konsoli GUI" w "mrugającą konsolę przy każdym
        # Start". CREATE_NEW_PROCESS_GROUP zostaje - potrzebne do CTRL_BREAK_EVENT.
        creationflags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if _WINDOWS else 0
        try:
            self.process = subprocess.Popen(
                self._argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.PIPE,
                text=True, encoding="utf-8", bufsize=1, env=env, creationflags=creationflags,
            )
        except OSError as exc:
            self.line_received.emit(f"Nie udało się uruchomić procesu: {exc}")
            self.process_finished.emit(-1)
            return
        assert self.process.stdout is not None
        for raw_line in self.process.stdout:
            self.line_received.emit(raw_line.rstrip("\n"))
        self.process_finished.emit(self.process.wait())


class RuntimeTestTab(QWidget):
    def __init__(self, settings_path: Path | None = None) -> None:
        super().__init__()
        self._settings_path = Path(settings_path or C.RUNTIME_SETTINGS_PATH)
        self._thread: QThread | None = None
        self._worker: _ProcessWorker | None = None
        self._sample_process: QProcess | None = None

        self.pack_field = QLineEdit()
        self.pack_field.setToolTip("Katalog z gotowym audio lektora (opus + baza) - to co wyszło z kroku Synteza.")
        pack_browse = QPushButton("Wybierz…")
        pack_browse.clicked.connect(self._browse_pack)
        pack_row = QHBoxLayout()
        pack_row.addWidget(QLabel("Folder voice packa"))
        pack_row.addWidget(self.pack_field)
        pack_row.addWidget(pack_browse)

        self.source_combo = QComboBox()
        self.source_combo.addItem("Fingerprint audio (gra MA dubbing)", "fingerprint")
        self.source_combo.addItem("OCR napisów (gra BEZ dubbingu)", "ocr")
        self.source_combo.addItem("Mod gry - najdokładniej (Unreal 4/5, Borderlands 2)", "mod")
        self.source_combo.addItem("Znacznik z moda (Bloodborne)", "marker")
        self.source_combo.setToolTip("Fingerprint dopasowuje odtwarzany dźwięk gry do bazy - wymaga oryginalnego "
                                     "dubbingu w grze. OCR czyta napisy z ekranu - użyj tego, jeśli gra nie ma "
                                     "żadnego głosu (tylko wtedy fingerprint nigdy niczego nie wykryje).")
        self.source_combo.currentIndexChanged.connect(self._on_source_changed)
        source_row = QHBoxLayout()
        source_row.addWidget(QLabel("Źródło synchronizacji"))
        source_row.addWidget(self.source_combo, stretch=1)

        self.region_field = QLineEdit()
        self.region_field.setToolTip("Plik region.json zapisany przez zakładkę \"Region OCR\" - określa gdzie "
                                     "na ekranie pojawiają się napisy.")
        region_browse = QPushButton("Wybierz…")
        region_browse.clicked.connect(self._browse_region)
        self.region_row_widget = QWidget()
        region_row = QHBoxLayout(self.region_row_widget)
        region_row.setContentsMargins(0, 0, 0, 0)
        region_row.addWidget(QLabel("Region napisów"))
        region_row.addWidget(self.region_field)
        region_row.addWidget(region_browse)
        self.region_row_widget.setVisible(False)

        # Mod gry (2026-10-28): gra sama mówi, która kwestia leci - bez zgadywania z dźwięku.
        self.game_dir_field = QLineEdit()
        self.game_dir_field.setToolTip("Główny folder gry (tam, gdzie jest jej .exe albo folder Binaries).")
        game_dir_browse = QPushButton("Wybierz…")
        game_dir_browse.clicked.connect(self._browse_game_dir)
        install_mod = QPushButton("Zainstaluj mod w grze")
        install_mod.setToolTip("Kopiuje mod Narratora do gry. Wymaga raz zainstalowanego loadera modów: "
                               "PythonSDK (Borderlands 2) albo UE4SS (gry Unreal 4/5).")
        install_mod.clicked.connect(self._install_mod)
        self.offline_check = QCheckBox("Gram offline / w trybie jednoosobowym")
        self.offline_check.setToolTip("Mody tylko w grze offline - w sieci mogą złamać zasady gry. Narrator "
                                      "i tak odmówi pracy, jeśli wykryje anty-cheat.")
        self.mod_row_widget = QWidget()
        mod_layout = QVBoxLayout(self.mod_row_widget)
        mod_layout.setContentsMargins(0, 0, 0, 0)
        game_dir_row = QHBoxLayout()
        game_dir_row.addWidget(QLabel("Folder gry"))
        game_dir_row.addWidget(self.game_dir_field)
        game_dir_row.addWidget(game_dir_browse)
        game_dir_row.addWidget(install_mod)
        mod_layout.addLayout(game_dir_row)
        mod_layout.addWidget(self.offline_check)
        self.also_ocr_check = QCheckBox("Czytaj też notatki i kartki z ekranu (OCR)")
        self.also_ocr_check.setToolTip("Mod czyta dialogi, a OCR pilnuje wskazanego obszaru ekranu i rozpoznaje "
                                       "notatki z paczki. Wskaż obszar, na którym gra pokazuje kartkę.")
        self.also_ocr_check.toggled.connect(lambda _checked: self._on_source_changed())
        mod_layout.addWidget(self.also_ocr_check)
        self.mod_row_widget.setVisible(False)

        self.stability_spin = QSpinBox()
        self.stability_spin.setRange(1, 5)
        self.stability_spin.setValue(C.OCR_STABILITY_FRAMES)
        self.stability_spin.setToolTip("Ile kolejnych identycznych odczytów OCR zanim dopasujemy - user "
                                       "2026-09-11: \"da się przyśpieszyć dopasowania?\". Niżej = szybsza "
                                       "reakcja, ale większe ryzyko złapania jeszcze dopisującego się "
                                       "(animowanego) tekstu i złego dopasowania.")
        self.stability_row_widget = QWidget()
        stability_row = QHBoxLayout(self.stability_row_widget)
        stability_row.setContentsMargins(0, 0, 0, 0)
        stability_row.addWidget(QLabel("Stabilizacja OCR (klatki, niżej = szybciej)"))
        stability_row.addWidget(self.stability_spin)
        stability_row.addStretch(1)
        self.stability_row_widget.setVisible(False)

        self.overlay_check = QCheckBox("Nakładka AR - tłumaczenie na ekranie w miejscu napisu")
        self.overlay_check.setToolTip("Zamiast (albo obok) głosu - rysuje polskie tłumaczenie dokładnie tam, "
                                      "gdzie stoi oryginalny napis, jak Google Tłumacz w aparacie. "
                                      "Eksperymentalne, wymaga PySide6 (jest w tym samym środowisku co GUI).")
        self.overlay_check.setVisible(False)
        self.overlay_check.toggled.connect(lambda checked: self.overlay_display_row_widget.setVisible(
            checked and self.source_combo.currentData() == "ocr"))

        self.overlay_display_spin = QSpinBox()
        self.overlay_display_spin.setRange(1, int(C.OVERLAY_DISPLAY_S_MAX))
        self.overlay_display_spin.setValue(int(C.OVERLAY_DISPLAY_S))
        self.overlay_display_spin.setSuffix(" s")
        self.overlay_display_spin.setToolTip("Jak długo tłumaczenie zostaje na ekranie, jeśli nie nadejdzie "
                                             "kolejna kwestia - user 2026-09-12: \"znikanie daj do ustawienia "
                                             "przez gracza\".")
        self.overlay_display_row_widget = QWidget()
        overlay_display_row = QHBoxLayout(self.overlay_display_row_widget)
        overlay_display_row.setContentsMargins(0, 0, 0, 0)
        overlay_display_row.addWidget(QLabel("Czas wyświetlania nakładki"))
        overlay_display_row.addWidget(self.overlay_display_spin)
        overlay_display_row.addStretch(1)
        self.overlay_display_row_widget.setVisible(False)

        self.game_process_field = QComboBox()
        self.game_process_field.setEditable(True)  # user: "lista procesów... aby nie wpisywać całości" -
                                                     # ale zostaw możliwość wpisania ręcznie (gra jeszcze nie działa)
        self.game_process_field.lineEdit().setPlaceholderText("np. Borderlands.exe")
        self.game_process_field.setToolTip("Nazwa procesu gry (z Menedżera zadań) - do wyciszania TYLKO jej, "
                                           "nie całego systemu, kiedy gra lektor. Odśwież listę, jeśli gra "
                                           "właśnie działa - albo wpisz nazwę ręcznie.")
        refresh_processes = QPushButton("Odśwież procesy")
        refresh_processes.clicked.connect(self._refresh_processes)
        game_row = QHBoxLayout()
        game_row.addWidget(QLabel("Proces gry"))
        game_row.addWidget(self.game_process_field, stretch=1)
        game_row.addWidget(refresh_processes)

        self.device_combo = QComboBox()
        self.device_combo.setToolTip("Na które urządzenie audio ma iść głos lektora - wybierz konkretne, "
                                     "nie 'domyślne', jeśli chcesz mieć pewność które to urządzenie.")
        refresh_devices = QPushButton("Odśwież urządzenia")
        refresh_devices.clicked.connect(self._refresh_devices)
        device_row = QHBoxLayout()
        device_row.addWidget(QLabel("Wyjście lektora"))
        device_row.addWidget(self.device_combo, stretch=1)
        device_row.addWidget(refresh_devices)

        self.verify_waveform_check = QCheckBox("Dokładniejsze rozpoznawanie (porównanie fali, wolniej)")
        self.verify_waveform_check.setToolTip("Dodatkowo porównuje kształt fali audio, nie tylko odcisk - "
                                              "dokładniejsze rozpoznawanie kosztem wolniejszego startu.")
        self.prefix_field = QLineEdit()
        self.prefix_field.setToolTip("Opcjonalny plik .npz przyspieszający rozpoznawanie początków kwestii - "
                                     "zostaw puste, jeśli go nie masz.")
        prefix_browse = QPushButton("Wybierz…")
        prefix_browse.clicked.connect(self._browse_prefix)
        prefix_row = QHBoxLayout()
        prefix_row.addWidget(QLabel("Indeks początków"))
        prefix_row.addWidget(self.prefix_field)
        prefix_row.addWidget(prefix_browse)

        self.all_apps_check = QCheckBox("Ściszaj WSZYSTKIE aplikacje, nie tylko grę")
        self.all_apps_check.setToolTip("Domyślnie wycisza tylko proces gry na czas kwestii lektora - "
                                       "zaznacz tylko jeśli świadomie chcesz wyciszyć cały system (np. Discord, przeglądarkę).")

        self.no_ducking_check = QCheckBox("Nie ściszaj gry, gdy mówi lektor")
        self.no_ducking_check.setToolTip("Domyślnie gra jest ściszana, gdy mówi lektor (żeby się nie nakładały). "
                                         "Zaznacz, jeśli chcesz słyszeć grę i lektora naraz na pełnej głośności.")
        self.no_ducking_check.toggled.connect(
            lambda checked: self.all_apps_check.setEnabled(not checked))

        self.fade_spin = QSpinBox()
        self.fade_spin.setRange(0, int(C.PLAYER_FADE_MS_MAX))
        self.fade_spin.setValue(int(C.PLAYER_FADE_MS))
        self.fade_spin.setSuffix(" ms")
        self.fade_spin.setToolTip("Fade-in/fade-out (płynne narastanie/wygaszanie) na granicy każdej kwestii - "
                                  "usuwa kliknięcia przy przejściu z jednej linii na drugą. 0 = wyłączony.")
        self.queue_spin = QSpinBox()
        self.queue_spin.setRange(C.PLAYER_QUEUE_MIN, C.PLAYER_QUEUE_MAX)
        self.queue_spin.setValue(C.PLAYER_QUEUE_MAX)
        self.queue_spin.setToolTip("Ile kwestii może czekać w kolejce, zanim gra dopisuje kolejne szybciej niż "
                                   "lektor zdąży je wypowiedzieć - za mało i najstarsze oczekujące kwestie "
                                   "cicho się nadpisują bez odtworzenia.")
        self.save_hits_check = QCheckBox("Zapisuj, co Narrator usłyszał przy każdym rozpoznaniu")
        self.save_hits_check.setChecked(True)
        self.save_hits_check.setToolTip("Do folderu diagnostyka_trafien w paczce trafia 1,5 s dźwięku, który dał "
                                        "rozpoznanie - po fałszywym trafieniu odsłuchasz, co go zmyliło. "
                                        "Plik ~50 KB na trafienie.")
        self.fit_original_check = QCheckBox("Przyspieszaj lektora, by kończył razem z oryginałem")
        self.fit_original_check.setToolTip("Lektor startuje po rozpoznaniu, czyli z opóźnieniem. Ta opcja nadrabia "
                                           "je przyspieszaniem, kosztem jakości głosu. Domyślnie wyłączona.")
        self.interrupt_check = QCheckBox("Nowa kwestia przerywa bieżącą")
        self.interrupt_check.setToolTip("Domyślnie WYŁĄCZONE: nowa kwestia czeka w kolejce, aktualna dogrywa "
                                        "się do końca - dzięki temu kolejkowanie ma sens (słychać wszystko po "
                                        "kolei). Zaznacz, jeśli wolisz żeby lektor zawsze \"doganiał\" "
                                        "najnowszy tekst kosztem ucinania poprzedniej kwestii w połowie.")
        fade_queue_row = QHBoxLayout()
        fade_queue_row.addWidget(QLabel("Wygaszanie"))
        fade_queue_row.addWidget(self.fade_spin)
        fade_queue_row.addWidget(QLabel("Kolejka kwestii"))
        fade_queue_row.addWidget(self.queue_spin)
        fade_queue_row.addStretch(1)

        self.volume_slider = QSlider(Qt.Orientation.Horizontal)
        self.volume_slider.setRange(0, int(C.PLAYER_VOLUME_MAX * C.PERCENT_SCALE))
        self.volume_slider.setValue(int(C.PLAYER_VOLUME_DEFAULT * C.PERCENT_SCALE))
        self.volume_slider.setToolTip("Głośność lektora - działa NA ŻYWO, nawet w trakcie "
                                      "trwania bieżącej kwestii, nie dopiero od następnej. "
                                      "100% = bez zmian, ponad 100% wzmacnia (ryzyko przesteru).")
        self.volume_label = QLabel("Głośność lektora: 100%")
        self.volume_slider.valueChanged.connect(self._on_volume_changed)
        volume_row = QHBoxLayout()
        volume_row.addWidget(self.volume_label)
        volume_row.addWidget(self.volume_slider, stretch=1)

        self.speed_slider = QSlider(Qt.Orientation.Horizontal)
        self.speed_slider.setRange(int(C.PLAYER_SPEED_MIN * C.PERCENT_SCALE), int(C.PLAYER_SPEED_MAX * C.PERCENT_SCALE))
        self.speed_slider.setSingleStep(int(C.PLAYER_SPEED_STEP * C.PERCENT_SCALE))
        self.speed_slider.setPageStep(int(C.PLAYER_SPEED_STEP * C.PERCENT_SCALE))
        self.speed_slider.setValue(int(C.PLAYER_SPEED_DEFAULT * C.PERCENT_SCALE))
        self.speed_slider.setMaximumWidth(200)
        self.speed_slider.setToolTip("Jak szybko mówi lektor - od następnej kwestii. Gdy kwestie czekają "
                                     "w kolejce, lektor sam lekko przyspiesza, żeby nadrobić "
                                     f"(do {C.PLAYER_CATCHUP_MAX:.1f}×)".replace(".", ",") + ".")
        self.speed_label = QLabel(_speed_text(self.speed_slider.value()))
        self.speed_slider.valueChanged.connect(self._on_speed_changed)
        volume_row.addSpacing(16)
        volume_row.addWidget(self.speed_label)
        volume_row.addWidget(self.speed_slider, stretch=1)

        self.tones_check = QCheckBox("Krótki dźwięk po każdym skrócie")
        self.tones_check.setChecked(True)
        self.tones_check.setToolTip("W pełnym ekranie gry nie widać Narratora - dźwięk potwierdza, że skrót "
                                    "zadziałał (wyższy = w górę, niższy = w dół, pojedynczy niski = koniec skali).")
        self.tones_device_combo = QComboBox()
        self.tones_device_combo.setToolTip("Na które wyjście idą krótkie dźwięki skrótów.")
        self.hotkey_fields: dict[str, QLineEdit] = {}
        hotkeys = CollapsibleSection("Skróty klawiszowe w grze")
        hotkeys.setMaximumWidth(FORM_MAX_WIDTH)
        hotkeys_hint = QLabel("Działają w każdej grze, także w pełnym ekranie. Zapis jak \"ctrl+alt+up\" "
                              "(strzałki: up/down/left/right). Puste pole wyłącza skrót. "
                              "Zmiany działają od następnego Startu.")
        hotkeys_hint.setObjectName("tabDescription")
        hotkeys_hint.setWordWrap(True)
        hotkeys.body_layout.addWidget(hotkeys_hint)
        for action, label_text in _HOTKEY_LABELS.items():
            field = QLineEdit(_DEFAULT_HOTKEYS[action])
            field.setPlaceholderText("wyłączony")
            self.hotkey_fields[action] = field
            row = QHBoxLayout()
            label = QLabel(label_text)
            label.setFixedWidth(_LABEL_WIDTH + 40)
            row.addWidget(label)
            row.addWidget(field, stretch=1)
            hotkeys.body_layout.addLayout(row)
        reset_hotkeys = QPushButton("Przywróć domyślne skróty")
        reset_hotkeys.clicked.connect(lambda: [field.setText(_DEFAULT_HOTKEYS[action])
                                               for action, field in self.hotkey_fields.items()])
        tones_device_row = QHBoxLayout()
        tones_device_label = QLabel("Dźwięki skrótów grają na")
        tones_device_label.setFixedWidth(_LABEL_WIDTH + 40)
        tones_device_row.addWidget(tones_device_label)
        tones_device_row.addWidget(self.tones_device_combo, stretch=1)
        hotkeys.body_layout.addLayout(tones_device_row)
        reset_row = QHBoxLayout()
        reset_row.addWidget(self.tones_check)
        reset_row.addStretch(1)
        reset_row.addWidget(reset_hotkeys)
        hotkeys.body_layout.addLayout(reset_row)

        check_button = QPushButton("Sprawdź pack")
        check_button.clicked.connect(self._run_check)
        pack_row.addWidget(check_button)
        self.check_status = QLabel("Pack nie sprawdzony.")
        self.check_status.setObjectName("tabDescription")
        self.check_status.setWordWrap(True)

        sample_button = QPushButton("Odtwórz próbkę")
        sample_button.setToolTip("Krótki fragment z packa na wybranym wyjściu - sprawdza, czy lektor "
                                 "gra na właściwym urządzeniu, zanim odpalisz grę.")
        sample_button.clicked.connect(self._play_sample)
        sample_stop_button = QPushButton("Zatrzymaj próbkę")
        sample_stop_button.clicked.connect(self._stop_sample)
        sample_row = QHBoxLayout()
        sample_row.addWidget(sample_button)
        sample_row.addWidget(sample_stop_button)
        sample_row.addStretch(1)

        self.start_button = QPushButton("Start")
        self.start_button.setObjectName("runButton")
        self.start_button.setToolTip("F5")
        self.start_button.clicked.connect(self.start)
        self.stop_button = QPushButton("Stop")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.setToolTip("F6")
        self.stop_button.clicked.connect(self.stop)
        self.stop_button.setEnabled(False)
        self.volume_slider.setMaximumWidth(260)
        control_row = QHBoxLayout()
        control_row.addWidget(self.start_button)
        control_row.addWidget(self.stop_button)
        control_row.addSpacing(24)
        control_row.addLayout(volume_row)
        control_row.addStretch(1)

        self.status_label = QLabel("Zatrzymany.")
        self.status_label.setObjectName("sectionLabel")
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(C.GUI_RUNTIME_LOG_MAX_BLOCKS)
        self.log.setMaximumWidth(FORM_MAX_WIDTH)
        self.log.setPlaceholderText("Tu pojawi się przebieg po kliknięciu Start.")

        for row in (pack_row, source_row, region_row, game_dir_row, stability_row, game_row, device_row,
                    prefix_row):
            label = row.itemAt(0).widget()
            label.setFixedWidth(_LABEL_WIDTH)
            label.setWordWrap(True)
        self.check_status.setContentsMargins(_LABEL_WIDTH + 6, 0, 0, 0)

        main_card, main_layout = card()
        main_layout.addLayout(pack_row)
        main_layout.addWidget(self.check_status)
        main_layout.addLayout(source_row)
        main_layout.addWidget(self.region_row_widget)
        main_layout.addWidget(self.mod_row_widget)
        main_layout.addWidget(self.stability_row_widget)
        main_layout.addWidget(self.overlay_check)
        main_layout.addWidget(self.overlay_display_row_widget)
        main_layout.addLayout(game_row)
        main_layout.addLayout(device_row)

        # Rzadko zmieniane - domyślne wartości są sprawdzone, user 2026-10-13: "uprościć".
        more = CollapsibleSection()
        more.setMaximumWidth(FORM_MAX_WIDTH)
        more.body_layout.addLayout(sample_row)
        more.body_layout.addWidget(self.no_ducking_check)
        more.body_layout.addWidget(self.all_apps_check)
        more.body_layout.addWidget(self.interrupt_check)
        more.body_layout.addWidget(self.fit_original_check)
        more.body_layout.addWidget(self.save_hits_check)
        more.body_layout.addLayout(fade_queue_row)
        more.body_layout.addWidget(self.verify_waveform_check)
        more.body_layout.addLayout(prefix_row)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        page_header(layout, "Test w grze",
                    "Lektor na żywo obok uruchomionej gry: wskaż folder voice packa (z kroku Synteza), "
                    "sprawdź go, wybierz grę i wyjście audio, potem Start. Gra powinna być już otwarta.")
        layout.addWidget(main_card)
        layout.addWidget(more)
        layout.addWidget(hotkeys)
        layout.addLayout(control_row)
        layout.addWidget(self.status_label)
        layout.addWidget(self.log, stretch=1)

        self._refresh_devices()
        self._refresh_processes()
        self._load_settings()

    def _load_settings(self) -> None:
        """Głośność, tempo i skróty zapamiętane z poprzedniego uruchomienia; zepsuty plik = domyślne."""
        try:
            data = json.loads(self._settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        if isinstance(data.get("volume"), (int, float)):
            self.volume_slider.setValue(round(data["volume"] * C.PERCENT_SCALE))
        if isinstance(data.get("speed"), (int, float)):
            self.speed_slider.setValue(round(data["speed"] * C.PERCENT_SCALE))
        if isinstance(data.get("tones"), bool):
            self.tones_check.setChecked(data["tones"])
        self._restore_device(self.device_combo, data.get("output"))
        self._restore_device(self.tones_device_combo, data.get("tones_output"))
        saved = data.get("hotkeys")
        if isinstance(saved, dict):
            for action, field in self.hotkey_fields.items():
                if isinstance(saved.get(action), str):
                    field.setText(saved[action])

    def _save_settings(self) -> None:
        data = {"volume": self.volume_slider.value() / C.PERCENT_SCALE,
                "speed": self.speed_slider.value() / C.PERCENT_SCALE,
                "tones": self.tones_check.isChecked(),
                "output": self._device_key(self.device_combo),
                "tones_output": self._device_key(self.tones_device_combo),
                "hotkeys": self._hotkeys()}
        try:
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            self._settings_path.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
        except OSError as exc:
            self._append_log(f"Nie udało się zapisać ustawień lektora: {exc}")

    def _device_key(self, combo: QComboBox) -> str:
        """Zapisujemy nazwę, nie indeks - indeksy zmieniają się po podłączeniu sprzętu."""
        return combo.currentText().removesuffix(_DEFAULT_MARK)

    def _restore_device(self, combo: QComboBox, saved: object) -> None:
        if not isinstance(saved, str) or not saved:
            return
        for index in range(combo.count()):
            if combo.itemText(index).removesuffix(_DEFAULT_MARK) == saved:
                combo.setCurrentIndex(index)
                return
        self._append_log(f"Zapisane wyjście \"{saved}\" jest teraz niedostępne - wybierz je ponownie.")

    def _hotkeys(self) -> dict[str, str]:
        return {action: field.text().strip().lower() for action, field in self.hotkey_fields.items()}

    def configure(self, pack: Path, *, ocr: bool, game_process: str, region: Path | None = None) -> None:
        """Kreator "Nowa gra" -> przycisk Graj: ustawia pola zamiast klikania ich przez laika."""
        self.pack_field.setText(str(pack))
        self.source_combo.setCurrentIndex(self.source_combo.findData("ocr" if ocr else "fingerprint"))
        self.region_field.setText(str(region) if region is not None else "")
        self.game_process_field.setCurrentText(game_process)
        self._run_check()

    # --- pomocnicze ---

    def _browse_pack(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Folder voice packa")
        if path:
            self.pack_field.setText(path)

    def _on_source_changed(self) -> None:
        is_ocr = self.source_combo.currentData() == "ocr"
        is_mod = self.source_combo.currentData() == "mod"
        self.region_row_widget.setVisible(is_ocr or (is_mod and self.also_ocr_check.isChecked()))
        self.stability_row_widget.setVisible(is_ocr)
        self.overlay_check.setVisible(is_ocr)
        self.overlay_display_row_widget.setVisible(is_ocr and self.overlay_check.isChecked())
        self.mod_row_widget.setVisible(is_mod)

    def _ensure_ocr_index(self, pack: Path) -> None:
        """Paczka gry z dubbingiem nie miała dotąd indeksu OCR; budowa to chwila."""
        db = pack / DB_FILENAME
        connection = sqlite3.connect(db)
        try:
            empty = connection.execute("SELECT 1 FROM ngrams LIMIT 1").fetchone() is None
        finally:
            connection.close()
        if empty:
            self._append_log("Buduję indeks OCR tej paczki...")
            build_index(db)

    def _browse_game_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Folder gry")
        if path:
            self.game_dir_field.setText(path)

    def _install_mod(self) -> None:
        text = self.game_dir_field.text().strip()
        target = find_target(Path(text)) if text else None
        if target is None:
            QMessageBox.warning(self, "Mod gry", "Nie rozpoznano gry w tym folderze. Mod jest na razie dla gier "
                                "Unreal Engine 4/5 i Borderlands 2 / Pre-Sequel - wskaż główny folder gry.")
            return
        try:
            destination = install(target)
        except FileNotFoundError:
            QMessageBox.information(self, "Mod gry", f"Ta gra potrzebuje loadera modów {target.loader}, "
                                    f"którego jeszcze w niej nie ma. Zainstaluj go raz według instrukcji:\n"
                                    f"{target.loader_url}\n\nPotem kliknij tu ponownie.")
            return
        except OSError as exc:
            QMessageBox.warning(self, "Mod gry", f"Nie udało się skopiować moda: {exc}")
            return
        self._append_log(f"Mod Narratora zainstalowany: {destination}")
        QMessageBox.information(self, "Mod gry", "Mod zainstalowany. Uruchom grę i kliknij Start.")

    def _browse_region(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Region OCR (.json)", "", "JSON (*.json)")
        if path:
            self.region_field.setText(path)

    def _browse_prefix(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Indeks początków (.npz)")
        if path:
            self.prefix_field.setText(path)

    def _refresh_processes(self) -> None:
        # user: "lista procesów... aby nie wpisywać całości za każdym razem".
        # setEditable(True) zostawia możliwość wpisania ręcznie (gra jeszcze
        # nie działa w momencie konfigurowania) - to tylko wygoda, nie wymóg.
        current = self.game_process_field.currentText()
        self.game_process_field.clear()
        try:
            import psutil
            names = sorted({p.info["name"] for p in psutil.process_iter(["name"]) if p.info["name"]},
                           key=str.casefold)
        except Exception as exc:
            self._append_log(f"Nie udało się odczytać listy procesów: {exc}")
            names = []
        self.game_process_field.addItems(names)
        self.game_process_field.setCurrentText(current)  # zachowaj to, co user już wpisał/wybrał

    def _refresh_devices(self) -> None:
        chosen, chosen_tones = self._device_key(self.device_combo), self._device_key(self.tones_device_combo)
        self.device_combo.clear()
        self.device_combo.addItem("Domyślne wyjście systemowe (automatyczne)", None)
        self.tones_device_combo.clear()
        self.tones_device_combo.addItem("Tak samo jak lektor", None)
        self.tones_device_combo.addItem("Domyślne wyjście systemowe", -1)
        try:
            devices = list_wasapi_outputs()
        except Exception as exc:  # PyAudioWPatch niedostępne / brak sprzętu WASAPI
            self._append_log(f"Nie udało się odczytać listy urządzeń: {exc}")
            return
        for device in devices:
            label = device.name + (_DEFAULT_MARK if device.is_default else "")
            self.device_combo.addItem(label, device.index)
            self.tones_device_combo.addItem(label, device.index)
            if device.is_default:
                self.device_combo.setCurrentIndex(self.device_combo.count() - 1)
        # Odświeżenie listy nie może cofnąć wyboru użytkownika.
        self._restore_device(self.device_combo, chosen)
        self._restore_device(self.tones_device_combo, chosen_tones)

    def _selected_device(self) -> int | None:
        return self.device_combo.currentData()

    def _pack_path(self) -> Path | None:
        text = self.pack_field.text().strip()
        return Path(text) if text else None

    def _run_check(self) -> bool:
        pack = self._pack_path()
        if pack is None or not pack.is_dir():
            self.check_status.setText("Wskaż istniejący folder voice packa.")
            return False
        prefix_text = self.prefix_field.text().strip()
        prefix = Path(prefix_text) if prefix_text else None
        result = check_pack(pack, verify_waveform=self.verify_waveform_check.isChecked(), prefix_index=prefix)
        lines = [f"Linii w bazie: {result.lines_total}, z gotowym audio: {result.lines_with_audio}, "
                f"z voice_ref: {result.lines_with_voice_ref}"]
        lines += [f"BŁĄD: {e}" for e in result.errors]
        lines += [f"Uwaga: {w}" for w in result.warnings]
        self.check_status.setText("\n".join(lines))
        return result.ready

    def _append_log(self, text: str) -> None:
        self.log.appendPlainText(text)

    def _on_worker_line(self, text: str) -> None:
        # Bug 2026-09-11: status_label utykał na "Uruchamianie..." przez cały
        # czas działania - user widział to jako "zawieszone", mimo że proces
        # w tle faktycznie nasłuchiwał normalnie (log pokazywał GOTOWE).
        if "GOTOWE" in text:
            self.status_label.setText("Działa - nasłuch aktywny.")
        # Skrót klawiszowy zmienił głośność/tempo - suwak bez odsyłania wartości z powrotem.
        for pattern, slider, scale in ((_VOLUME_LINE, self.volume_slider, 1),
                                       (_SPEED_LINE, self.speed_slider, C.PERCENT_SCALE)):
            match = pattern.search(text)
            if match:
                slider.blockSignals(True)
                slider.setValue(round(float(match.group(1)) * scale))
                slider.blockSignals(False)
                self.volume_label.setText(f"Głośność lektora: {self.volume_slider.value()}%")
                self.speed_label.setText(_speed_text(self.speed_slider.value()))
        self._append_log(text)

    # --- próbka (krótki jednorazowy proces, bez ducking/głośności do przywrócenia) ---

    def _play_sample(self) -> None:
        pack = self._pack_path()
        if pack is None or not pack.is_dir():
            QMessageBox.warning(self, "Próbka", "Wskaż najpierw folder voice packa.")
            return
        device = self._selected_device()
        if device is None:
            QMessageBox.warning(self, "Próbka",
                                "Wybierz konkretne wyjście WASAPI z listy (nie \"domyślne\") - "
                                "próbka ma potwierdzić, że lektor gra na właściwym urządzeniu.")
            return
        if self._sample_process is not None and self._sample_process.state() != QProcess.ProcessState.NotRunning:
            return
        argv = [sys.executable, "-X", "utf8", "-u", "-m", "runtime.sample_play", str(pack),
               "--narrator-device", str(device)]
        self._append_log("$ " + " ".join(argv))
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        process.readyReadStandardOutput.connect(lambda: self._append_log(
            bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace").rstrip()))
        process.finished.connect(lambda code, _status: self._append_log(f"[próbka zakończona, kod {code}]"))
        process.start(argv[0], argv[1:])
        self._sample_process = process

    def _stop_sample(self) -> None:
        if self._sample_process is not None and self._sample_process.state() != QProcess.ProcessState.NotRunning:
            self._sample_process.kill()

    # --- główny proces runtime.playback ---

    def start(self) -> None:
        if self._worker is not None and self._worker.process is not None and self._worker.process.poll() is None:
            return  # już działa - nie odpalaj drugi raz na siebie
        pack = self._pack_path()
        if pack is None or not pack.is_dir():
            QMessageBox.warning(self, "Start", "Wskaż istniejący folder voice packa.")
            return
        game_process = self.game_process_field.currentText().strip()
        if not game_process:
            QMessageBox.warning(self, "Start", "Podaj nazwę procesu gry (np. Borderlands.exe) - "
                                "ducking wymaga jej jawnie.")
            return
        if not self._run_check():
            QMessageBox.warning(self, "Start", "Pack nie przeszedł kontroli - zobacz sekcję "
                                "\"Sprawdź pack\" powyżej.")
            return
        source = self.source_combo.currentData()
        region_text = self.region_field.text().strip()
        also_ocr = source == "mod" and self.also_ocr_check.isChecked()
        if (source == "ocr" or also_ocr) and not region_text:
            QMessageBox.warning(self, "Start", "Wybrano OCR - wskaż plik region.json "
                                "(zakładka \"Region OCR\" go zapisuje).")
            return
        hotkeys = self._hotkeys()
        used = [key for key in hotkeys.values() if key]
        if len(used) != len(set(used)):
            QMessageBox.warning(self, "Start", "Ten sam skrót jest przypisany do dwóch akcji - popraw "
                                "sekcję \"Skróty klawiszowe w grze\".")
            return
        game_dir_text = self.game_dir_field.text().strip()
        if source == "mod" and (not game_dir_text or not self.offline_check.isChecked()):
            QMessageBox.warning(self, "Start", "Mod gry: wskaż folder gry i potwierdź, że grasz offline.")
            return
        if self.all_apps_check.isChecked() and not self.no_ducking_check.isChecked():
            if QMessageBox.question(
                self, "Start", "--all-apps wyciszy WSZYSTKIE aplikacje na czas wypowiedzi lektora, "
                "nie tylko grę. Kontynuować?",
            ) != QMessageBox.StandardButton.Yes:
                return

        argv = [sys.executable, "-X", "utf8", "-u", "-m", "runtime.playback", str(pack),
               "--game-process", game_process]
        if source == "ocr":
            argv += ["--source", "ocr", "--region-file", region_text,
                    "--ocr-stability-frames", str(self.stability_spin.value())]
            if self.overlay_check.isChecked():
                argv += ["--overlay", "--overlay-display-s", str(self.overlay_display_spin.value())]
        elif source == "marker":
            argv += ["--source", "marker"]
        elif source == "mod":
            argv += ["--source", "mod", "--game-dir", game_dir_text, "--confirm-offline"]
            if also_ocr:
                argv += ["--also-ocr", "--region-file", region_text]
                self._ensure_ocr_index(pack)
        device = self._selected_device()
        if device is not None:
            argv += ["--narrator-device", str(device)]
        if self.verify_waveform_check.isChecked():
            argv.append("--verify-waveform")
        prefix_text = self.prefix_field.text().strip()
        if prefix_text:
            argv += ["--prefix-index", prefix_text]
        if self.no_ducking_check.isChecked():
            argv.append("--no-ducking")
        elif self.all_apps_check.isChecked():
            argv.append("--all-apps")
        argv += ["--fade-ms", str(self.fade_spin.value()), "--queue-size", str(self.queue_spin.value())]
        if self.interrupt_check.isChecked():
            argv.append("--interrupt-current")
        if self.fit_original_check.isChecked():
            argv.append("--fit-original")
        if source == "fingerprint" and self.save_hits_check.isChecked():
            argv += ["--save-hits", str(pack / C.DIAGNOSTIC_HITS_DIRNAME)]
        argv += ["--volume", str(self.volume_slider.value() / C.PERCENT_SCALE),
                 "--speed", str(self.speed_slider.value() / C.PERCENT_SCALE),
                 "--stop-hotkey", hotkeys["stop"], "--quit-hotkey", hotkeys["quit"]]
        argv += [f"--hotkey={action}={key}" for action, key in hotkeys.items()
                 if action in C.M3_CONTROL_HOTKEYS and key != C.M3_CONTROL_HOTKEYS[action]]
        if not self.tones_check.isChecked():
            argv.append("--no-tones")
        elif self.tones_device_combo.currentData() is not None:
            argv += ["--tones-device", str(self.tones_device_combo.currentData())]
        self._save_settings()

        self._append_log("$ " + " ".join(argv))
        thread = QThread(self)
        worker = _ProcessWorker(argv)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.line_received.connect(self._on_worker_line)
        worker.process_finished.connect(self._on_finished)
        worker.process_finished.connect(thread.quit)
        thread.finished.connect(thread.deleteLater)
        thread.start()
        self._thread, self._worker = thread, worker
        self.status_label.setText("Uruchamianie...")
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)

    def _on_volume_changed(self, percent: int) -> None:
        self.volume_label.setText(f"Głośność lektora: {percent}%")
        self._send_command(f"VOLUME {percent / C.PERCENT_SCALE}")

    def _on_speed_changed(self, percent: int) -> None:
        self.speed_label.setText(_speed_text(percent))
        self._send_command(f"SPEED {percent / C.PERCENT_SCALE}")

    def _send_command(self, command: str) -> None:
        process = self._worker.process if self._worker is not None else None
        if process is None or process.poll() is not None or process.stdin is None:
            return  # nic nie działa - suwak tylko zapamiętuje wartość na start (--volume/--speed)
        try:
            process.stdin.write(command + "\n")
            process.stdin.flush()
        except OSError as exc:
            self._append_log(f"Nie udało się wysłać ustawienia do procesu: {exc}")

    def stop(self) -> None:
        if self._worker is None or self._worker.process is None or self._worker.process.poll() is not None:
            return
        self.status_label.setText("Zatrzymywanie (CTRL_BREAK)...")
        self._append_log("Wysyłam żądanie zatrzymania (CTRL_BREAK_EVENT) - proces sam przywraca głośność.")
        self._send_stop_signal()
        QTimer.singleShot(C.GUI_RUNTIME_STOP_GRACE_MS, self._force_stop_if_still_running)

    def _send_stop_signal(self) -> None:
        process = self._worker.process if self._worker is not None else None
        if process is None:
            return
        if _WINDOWS:
            process.send_signal(signal.CTRL_BREAK_EVENT)
        else:
            process.terminate()

    def _force_stop_if_still_running(self) -> None:
        process = self._worker.process if self._worker is not None else None
        if process is not None and process.poll() is None:
            self._append_log("Proces nie odpowiedział na czas - zabijam awaryjnie "
                            "(głośność mogła NIE zostać przywrócona, sprawdź ręcznie).")
            process.kill()

    def _on_finished(self, code: int) -> None:
        self._save_settings()  # głośność/tempo zmienione skrótami w trakcie gry
        self._append_log(f"[runtime.playback zakończony, kod {code}]")
        self.status_label.setText(f"Zatrzymany (kod {code}).")
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._worker = None

    def shutdown(self) -> None:
        """Wywołać przy zamknięciu GUI - nie zostawiaj procesu z wyciszoną grą."""
        process = self._worker.process if self._worker is not None else None
        if process is None or process.poll() is not None:
            return
        self._send_stop_signal()
        try:
            process.wait(timeout=C.GUI_RUNTIME_STOP_GRACE_MS / C.MS_PER_SECOND)
        except subprocess.TimeoutExpired:
            process.kill()
