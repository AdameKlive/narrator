"""Główne okno Studio - cienka nakładka na CLI (sekcja 6, 11) + edytor korekty (sekcja 6.3).

`python -m studio.ui [lines.db]` - argument bazy jest opcjonalny, można go
też wybrać z poziomu okna (na razie: podaj przy starcie, patrz `__main__.py`).

Zakładki są ponumerowane w kolejności typowego przebiegu pracy nad grą:
Ekstrakcja -> Tłumaczenie -> Korekta -> Synteza -> testy/narzędzia pomocnicze.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow

from shared import constants as C
from shared.proc import NO_WINDOW
from shared.db import connect
from studio.translate.glossary import Glossary
from studio.ui.cli_runner import ArgSpec, CliRunnerTab
from studio.ui.presets_tab import PresetsTab
from studio.ui.review_tab import ReviewTab
from studio.ui.runtime_test_tab import RuntimeTestTab
from studio.ui.sidebar_nav import SidebarNav
from studio.ui.wizard_page import WizardPage
from studio.wizard.project import WizardProject

# Gra nad którą aktualnie pracujemy (2026-09-09) - domyślna baza w każdej
# zakładce, żeby nie wpisywać tej samej ścieżki 5 razy. Zmień/wyczyść ręcznie
# w polu jeśli testujesz inną grę.
_ACTIVE_DB = r"D:\Narrator\artifacts\gas_station\lines.db"

# Spójny wygląd zamiast gołego Qt (user 2026-09-11: "coś w stylu chaos deck,
# niekoniecznie takie kolory, ale tak przyjemne dla oka") - wzorce przeniesione
# z ChaosDecka (project_chaosdeck_ui_wzorce.md), tam gdzie mają sens w Qt:
# płaskie przyciski bez cieni/gradientów (odzew przez jasność, nie głębię),
# hover = tło, nie tylko obwódka, karty (QGroupBox) zamiast gołych sekcji,
# boczna nawigacja zamiast paska zakładek (SidebarNav).
_ACCENT = "#5a8fd8"
_STYLESHEET = f"""
QMainWindow {{ background: #1e1f24; }}
QWidget {{ background: #1e1f24; color: #e6e6ea; font-size: 13px; }}

QListWidget#sidebarList {{
    background: #191a1f; border: none; border-right: 1px solid #2c2d34;
    padding: 8px 0; outline: none;
}}
QListWidget#sidebarList::item {{
    padding: 8px 16px; margin: 1px 6px; border-radius: 5px; color: #9a9aa4;
}}
QListWidget#sidebarList::item:disabled {{
    color: #5f6068; font-size: 11px; font-weight: 600; margin-top: 10px;
    padding-bottom: 2px;
}}
QListWidget#sidebarList::item:hover {{ background: #232429; color: #e6e6ea; }}
QListWidget#sidebarList::item:selected {{
    background: #2a3f5c; color: #ffffff; border-left: 3px solid {_ACCENT};
}}

QLabel#pageTitle {{ font-size: 20px; font-weight: 600; color: #f0f0f4; padding-top: 2px; }}
QLabel#tabDescription {{ color: #9a9aa4; padding: 0 0 6px 0; }}
QLabel#sectionLabel {{ color: #8a8b94; font-size: 11px; font-weight: 600; padding-top: 6px; }}
QFrame#card {{ background: #232429; border: 1px solid #2f3037; border-radius: 8px; }}
QFrame#card QWidget {{ background: transparent; }}
QFrame#card QLineEdit, QFrame#card QComboBox, QFrame#card QSpinBox {{ background: #1b1c21; }}
QFrame#card QPushButton {{ background: #33343c; }}
QFrame#card QPushButton:hover {{ background: #3d3e47; }}
QToolButton#sectionToggle {{
    background: transparent; border: none; color: #9a9aa4; padding: 4px 0; font-weight: 600;
}}
QToolButton#sectionToggle:hover {{ color: #e6e6ea; }}
QPlainTextEdit#log {{
    background: #17181c; border: 1px solid #2c2d34; border-radius: 6px;
    font-family: Consolas, "Cascadia Mono", monospace; font-size: 12px; color: #c8c8d0;
}}

QGroupBox {{
    background: #232429; border: 1px solid #33343c; border-radius: 6px;
    margin-top: 14px; padding: 14px 10px 10px 10px; font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin; left: 10px; padding: 0 4px; color: #c4c4cc;
}}

QLineEdit, QTextEdit, QPlainTextEdit {{
    background: #26272e; border: 1px solid #3a3b44; border-radius: 4px;
    padding: 5px 7px; color: #e6e6ea; selection-background-color: #4a6fa5;
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus {{ border: 1px solid {_ACCENT}; }}

QComboBox, QSpinBox {{
    background: #26272e; border: 1px solid #3a3b44; border-radius: 4px;
    padding: 4px 7px; color: #e6e6ea;
}}
QComboBox:focus, QSpinBox:focus {{ border: 1px solid {_ACCENT}; }}
QComboBox::drop-down {{ border: none; width: 20px; }}
QComboBox QAbstractItemView {{
    background: #26272e; color: #e6e6ea; selection-background-color: #3a5a8a;
    border: 1px solid #3a3b44; outline: none;
}}

QSlider::groove:horizontal {{ height: 4px; background: #33343c; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {_ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    background: #e6e6ea; width: 14px; height: 14px; margin: -5px 0; border-radius: 7px;
}}
QSlider::handle:horizontal:hover {{ background: {_ACCENT}; }}

QPushButton {{
    background: #33343c; border: 1px solid #45464f; border-radius: 4px;
    padding: 5px 14px; color: #e6e6ea;
}}
QPushButton:hover {{ background: #3d3e47; }}
QPushButton:pressed {{ background: #2c2d33; }}
QPushButton:disabled {{ color: #5a5a63; background: #2a2b31; border: 1px solid #33343c; }}
QPushButton#runButton {{
    background: #2f6d3f; border: 1px solid #3d8a52; font-weight: 600; padding: 7px 28px;
}}
QPushButton#runButton:hover {{ background: #368049; }}
QPushButton#runButton:disabled {{ background: #2a2b31; border: 1px solid #3a3b44; }}
QPushButton#stopButton {{ background: #7a2f2f; border: 1px solid #8a3d3d; padding: 7px 20px; }}
QPushButton#stopButton:hover {{ background: #8a3737; }}
QPushButton#stopButton:disabled {{ background: #2a2b31; border: 1px solid #3a3b44; }}

QCheckBox {{ spacing: 6px; }}
QRadioButton {{ spacing: 8px; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border-radius: 8px; border: 2px solid #5f6068; background: #1b1c21; }}
QRadioButton::indicator:checked {{ border: 2px solid {_ACCENT}; background: {_ACCENT}; }}
QRadioButton::indicator:disabled {{ border: 2px solid #3a3b44; }}

QTableView {{
    background: #1b1c21; alternate-background-color: #202127; gridline-color: #2a2b31;
    border: 1px solid #2f3037; border-radius: 6px; selection-background-color: #2a3f5c;
}}
QHeaderView::section {{
    background: #232429; color: #9a9aa4; border: none; border-bottom: 1px solid #33343c;
    padding: 6px 8px; font-weight: 600;
}}
QTableCornerButton::section {{ background: #232429; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #3a3b44; border-radius: 5px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: #4a4b55; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #3a3b44; border-radius: 5px; min-width: 30px; }}

QStatusBar {{ background: #191a1f; border-top: 1px solid #2c2d34; }}
QLabel#shortcutHint {{ color: #6b6c74; font-size: 11px; padding: 2px 8px; }}
QLabel#helpBadge {{
    background: #2a2b31; border: 1px solid #3f4049; border-radius: 10px;
    color: #8a8b94; font-size: 11px; font-weight: 600;
}}
QToolTip {{
    background: #33343c; color: #e6e6ea; border: 1px solid {_ACCENT}; padding: 4px 6px;
}}

QLabel#gameTitle {{ color: {_ACCENT}; font-size: 15px; font-weight: 600; }}
QLabel#cardTitle {{ font-size: 15px; font-weight: 600; color: #f0f0f4; }}
QLabel#bigText {{ font-size: 15px; color: #f0f0f4; }}
QLabel#factText {{ color: #d4d4dc; }}
QLabel#okText {{ color: #7fc48f; }}
QLabel#warnText {{ color: #e0a85a; }}
QLabel#fixText {{ color: #e0a85a; padding-left: 2px; }}
QLabel#dotOk {{ color: #5fb873; }}
QLabel#dotWarn {{ color: #e0a85a; }}
QPushButton#wizardStep {{
    background: transparent; border: none; border-bottom: 2px solid #33343c; border-radius: 0;
    padding: 6px 14px; color: #6b6c74; font-weight: 600;
}}
QPushButton#wizardStep[state="done"] {{ color: #b8b8c0; border-bottom: 2px solid #3d8a52; }}
QPushButton#wizardStep[state="done"]:hover {{ color: #ffffff; }}
QPushButton#wizardStep[state="current"] {{ color: #ffffff; border-bottom: 2px solid {_ACCENT}; }}
QPushButton#bigButton {{
    background: #2f6d3f; border: 1px solid #3d8a52; font-size: 15px; font-weight: 600; padding: 10px 36px;
}}
QPushButton#bigButton:hover {{ background: #368049; }}
QPushButton#bigButton:disabled {{ background: #2a2b31; border: 1px solid #3a3b44; }}
QFrame#card QPushButton#bigButton, QFrame#card QPushButton#runButton {{ background: #2f6d3f; }}
QFrame#card QPushButton#bigButton:hover, QFrame#card QPushButton#runButton:hover {{ background: #368049; }}
QFrame#card QPushButton#runButton:disabled {{ background: #2a2b31; }}
QFrame#card QPushButton#stopButton {{ background: #7a2f2f; }}
QFrame#card QPushButton#deleteButton {{ background: transparent; border: 1px solid #6a3434; color: #e09a9a; }}
QFrame#card QPushButton#deleteButton:hover {{ background: #4a2626; color: #ffd0d0; }}
QProgressBar {{ background: #1b1c21; border: 1px solid #2f3037; border-radius: 6px; }}
QProgressBar::chunk {{ background: {_ACCENT}; border-radius: 5px; }}
QListWidget#gameGrid, QListWidget#recentList {{ background: transparent; border: none; outline: none; }}
QListWidget#gameGrid::item {{ color: #c4c4cc; border-radius: 6px; padding: 4px; }}
QListWidget#gameGrid::item:hover {{ background: #2c2d34; }}
QListWidget#gameGrid::item:selected {{ background: #2a3f5c; color: #ffffff; }}
QListWidget#recentList::item {{ padding: 0; border-radius: 4px; }}  /* wiersz ma własne marginesy */
QListWidget#recentList::item:hover {{ background: #2c2d34; }}
QWidget#voiceRow {{ background: #1b1c21; border: 1px solid #2f3037; border-radius: 6px; }}
"""


_DEVICES = (("cuda", "Karta graficzna (CUDA)"), ("cpu", "Procesor (wolno)"))
_DEVICE_HELP = "Karta graficzna NVIDIA jest wielokrotnie szybsza. Procesor tylko jeśli nie masz GPU."
_DB_HELP = "Plik lines.db danej gry - powstaje w kroku Ekstrakcja."
# Silniki z klonowaniem z próbki - kolejność = kolejność na liście. Po ślepym
# teście 2026-10-13 zostały tylko dwa najlepsze (user 2026-10-23: "zostawić same
# lepsze"); Piper/XTTS/Chatterbox usunięte z programu.
_CLONE_BACKENDS = (
    ("omnivoice", "OmniVoice - lokalnie, zalecany"),
    ("voxcpm2", "VoxCPM2 - lokalnie, wolniejszy"),
)


def _extract_tab() -> CliRunnerTab:
    return CliRunnerTab("studio.extract", [
        ArgSpec("Folder gry", "--game", is_path=True, is_dir=True,
               help="Katalog instalacji gry (ten z plikiem .exe), nie plik."),
        ArgSpec("Zapisz do", "--output", is_path=True, is_dir=True,
               help="Gdzie zapisać result.json + lines.db - zwykle artifacts/<nazwa_gry>."),
        ArgSpec("Silnik gry", "--extractor", choices=(
            ("", "Rozpoznaj automatycznie"), ("rpgmaker", "RPG Maker"), ("unreal3", "Unreal Engine 3"), ("unreal", "Unreal Engine 4/5"),
            ("unity", "Unity"), ("wwise_fmod", "Wwise / FMOD"), ("generic", "Ogólny")),
               help="Zwykle wystarcza automatyczne rozpoznanie - próbuje po kolei znanych formatów."),
        ArgSpec("Język źródłowy (Unity I2)", "--language", advanced=True,
               help="Kod języka do wyciągnięcia, np. 'en' - tylko gry Unity z I2/Localization."),
        ArgSpec("umodel_64.exe (UE3)", "--umodel", is_path=True, advanced=True,
               help="Tylko gry na Unreal Engine 3 - narzędzie do wypakowania audio z .upk."),
        ArgSpec("vgmstream-cli (Wwise/FMOD)", "--vgmstream", is_path=True, advanced=True,
               default=r"D:\ClaudeCode\vgmstream\vgmstream-cli.exe",
               help="Gry z Wwise/FMOD i UE5 z Wwise (np. Hellraiser) - zamienia nagrania gry na WAV."),
    ], title="Ekstrakcja", switch_flag="",
       description="Wyciąga tekst i (jeśli gra ma dubbing) klipy audio z plików gry do lines.db. "
                   "Zacznij tutaj dla nowej gry.")


def _fingerprint_tab() -> CliRunnerTab:
    return CliRunnerTab("studio.fingerprint", [
        ArgSpec("Folder z klipami audio", None, is_path=True, is_dir=True,
               help="Folder z wypakowanymi klipami audio oryginalnego dubbingu (z Ekstrakcji)."),
        ArgSpec("Baza gry", "--db", is_path=True, default=_ACTIVE_DB, help=_DB_HELP),
    ], title="Indeks odcisku",
       description="Tylko gry Z dubbingiem: buduje odcisk akustyczny klipów, żeby lektor na żywo "
                   "rozpoznawał, która kwestia gra się teraz w grze.")


def _ocr_index_tab() -> CliRunnerTab:
    return CliRunnerTab("studio.ocr_index.build_index", [
        ArgSpec("Baza gry", None, is_path=True, default=_ACTIVE_DB, help=_DB_HELP),
    ], title="Indeks OCR",
       description="Tylko gry BEZ dubbingu: buduje indeks tekstu, żeby odczytane z ekranu napisy "
                   "dopasowały się do właściwej linii.")


def _pick_region_tab() -> CliRunnerTab:
    return CliRunnerTab("tools.pick_screen_region", [
        ArgSpec("Zapisz region do", "--out", is_path=True, default="region.json",
               help="Plik ze współrzędnymi {x,y,width,height} - wskażesz go potem w 'Test w grze'."),
    ], title="Region OCR",
       description="Z grą widoczną w tle: kliknij i przeciągnij prostokąt wokół miejsca, gdzie "
                   "pojawiają się napisy dialogowe. Esc anuluje.")


def _voice_style_tab() -> CliRunnerTab:
    return CliRunnerTab("tools.test_voice_style", [
        ArgSpec("Silnik", "--backend", default="omnivoice", choices=_CLONE_BACKENDS,
               help="OmniVoice wygrał odsłuch 2026-10-06 (barwa, dykcja, ~1,5 s na kwestię)."),
        ArgSpec("Głos", "--voice", is_path=True, voice_picker=True, default=C.DEFAULT_VOICE,
               help="Nagranie głosu do sklonowania - kilka-kilkanaście sekund czystej mowy, WAV lub MP3. "
                    "Tylko własny głos albo taki, na który masz zgodę."),
        ArgSpec("Zapisz próbkę do", "--out", is_path=True, default="voice_style_sample.wav",
               help="Plik WAV z próbką - otworzy się sam po wygenerowaniu."),
        ArgSpec("Obliczenia na", "--device", default="cuda", choices=_DEVICES, show_for=("omnivoice",),
               advanced=True, help=_DEVICE_HELP),
    ], title="Próbka głosu",
       description="Czyta stały ~10-sekundowy tekst wybranym głosem i od razu go odtwarza - "
                   "szybkie porównanie głosów i silników na słuch, bez całej bazy.")


def _synthesize_tab() -> CliRunnerTab:
    return CliRunnerTab("studio.synthesize", [
        ArgSpec("Baza gry", "--db", is_path=True, default=_ACTIVE_DB, help=_DB_HELP),
        ArgSpec("Silnik", "--backend", default="omnivoice", choices=_CLONE_BACKENDS + (
            ("elevenlabs", "ElevenLabs - chmura, płatny"),),
               help="Lokalne silniki są darmowe i działają na karcie graficznej. ElevenLabs liczy koszt "
                    "przed startem."),
        ArgSpec("Głos", "--voice", is_path=True, voice_picker=True, default=C.DEFAULT_VOICE,
               help="OmniVoice/VoxCPM2: nagranie do sklonowania (własny głos albo za zgodą). "
                    "ElevenLabs: ID głosu z ich panelu."),
        ArgSpec("Klucz API ElevenLabs", "--api-key", is_secret=True, show_for=("elevenlabs",),
               help="Pusty = zmienna środowiskowa ELEVENLABS_API_KEY."),
        ArgSpec("Potwierdzam orientacyjny koszt", "--confirmed", is_flag=True, show_for=("elevenlabs",),
               help="Bez tego program tylko pokaże koszt i nic nie wygeneruje - zabezpieczenie przed "
                    "przypadkowym wydaniem pieniędzy."),
        ArgSpec("Obliczenia na", "--device", default="cuda", choices=_DEVICES, show_for=("omnivoice",),
               advanced=True, help=_DEVICE_HELP),
    ], title="Synteza",
       description="Generuje audio lektora dla wszystkich przetłumaczonych linii w bazie - to jest "
                   "gotowy produkt dla gry bez dubbingu. Przerwane zadanie wznawia się od miejsca "
                   "przerwania.")


def _translate_tab() -> CliRunnerTab:
    return CliRunnerTab("studio.translate", [
        ArgSpec("Baza gry", None, is_path=True, default=_ACTIVE_DB, help=_DB_HELP),
        ArgSpec("Tłumacz", "--backend", default="ollama", choices=(
            ("ollama", "Ollama (Bielik) - lokalnie, darmowy"), ("claude", "Claude - chmura, płatny")),
               help="Claude daje wyższą jakość, ale kosztuje."),
        ArgSpec("Glosariusz", "--glossary", is_path=True, default="glossary.json",
               help="Wymuszone tłumaczenia konkretnych nazw/terminów - osobny plik JSON."),
        ArgSpec("Karty postaci", "--characters", is_path=True, default="characters.json",
               help="Styl mówienia postaci (per pan/ty, przekleństwa, tiki językowe)."),
        ArgSpec("Model", "--model", advanced=True,
               help="Puste = sprawdzony domyślny model z constants.py."),
        ArgSpec("Redakcja drugim modelem", "--edit-backend", advanced=True, choices=(
            ("", "Bez redakcji"), ("ollama", "Ollama"), ("claude", "Claude")),
               help="Drugie przejście poprawia tylko linie oflagowane przez kontrolę jakości."),
        ArgSpec("Równoległe zapytania", "--parallel", advanced=True,
               help="Puste = 4 (~2x szybciej niż 1). Wpisz 1 dla trybu po kolei."),
    ], title="Tłumaczenie",
       description="Tłumaczy na polski wszystkie linie bez tłumaczenia. Można bezpiecznie przerwać "
                   "i wznowić tym samym przyciskiem.")


def _video_tab() -> CliRunnerTab:
    return CliRunnerTab("studio.video", [
        ArgSpec("Film", None, is_path=True,
               help="Plik .mkv/.mp4. Napisy wbudowane wybiorą się same (polskie, potem angielskie)."),
        ArgSpec("Osobne napisy", "--subs", is_path=True,
               help="Plik .srt/.ass/.vtt obok filmu. Puste = napisy wbudowane w film."),
        ArgSpec("Napisy wypalone w obraz", "--burned", is_flag=True,
               help="Napisy są częścią obrazu (np. anime z CDA). Odczyt OCR Windows przed startem - "
                    "kilka minut na odcinek, czasy co do klatki. Wynik w burned_cues.json, można "
                    "poprawić literówki i uruchomić ponownie."),
        ArgSpec("Silnik", "--backend", default="omnivoice", choices=_CLONE_BACKENDS,
               help="Ten sam silnik co w Syntezie."),
        ArgSpec("Głos", "--voice", is_path=True, voice_picker=True, default=C.DEFAULT_VOICE,
               help="Nagranie lektora do sklonowania - tylko własny głos albo taki, na który masz zgodę."),
        ArgSpec("Tłumacz", "--translator", default="ollama", choices=(
            ("ollama", "Ollama (Bielik) - lokalnie, darmowy"), ("claude", "Claude - chmura, płatny"),
            ("none", "Bez tłumaczenia")),
               help="Polskie napisy są czytane wprost, bez tłumaczenia - wybór tu się wtedy nie liczy."),
        ArgSpec("Lektor jako domyślna ścieżka", "--default-track", is_flag=True,
               help="Odtwarzacz włączy od razu lektora zamiast oryginału."),
        # Nie "Zapisz do" - kreator wpisuje w pola o tej nazwie folder gry.
        ArgSpec("Plik wynikowy", "--output", is_path=True,
               help="Puste = obok filmu, <nazwa>.lektor.mkv."),
        ArgSpec("Napisy są po polsku", "--subtitle-lang", advanced=True, choices=(
            ("auto", "Rozpoznaj"), ("pl", "Tak"), ("obcy", "Nie - tłumacz")),
               help="Rozpoznanie patrzy na język ścieżki i polskie znaki."),
        ArgSpec("Numer ścieżki napisów", "--subtitle-stream", advanced=True,
               help="Od 0, licząc tylko napisy. Puste = wybór automatyczny."),
        ArgSpec("Wysokość pasa napisów", "--burned-band", advanced=True,
               help="Tylko wypalone napisy: od której wysokości kadru szukać tekstu (0 = góra, 1 = dół). "
                    "Puste = 0.72, czyli dolne ~28%."),
        ArgSpec("Numer ścieżki audio", "--audio-stream", advanced=True,
               help="Od 0, licząc tylko audio - ta ścieżka jest ściszana pod lektorem."),
        ArgSpec("Obliczenia na", "--device", default="cuda", choices=_DEVICES, advanced=True, help=_DEVICE_HELP),
    ], title="Film z napisami",
       description="Dokłada do filmu ścieżkę \"Polski - lektor\": tłumaczy napisy, czyta je w czasie "
                   "kwestii i ścisza pod nimi oryginał. Obraz i oryginalne ścieżki zostają bez zmian. "
                   "Przerwane zadanie wznawia się od miejsca przerwania.")


def build_main_window(db_path: Path | None, autoload_wizard: bool = True) -> QMainWindow:
    window = QMainWindow()
    window.setWindowTitle(C.GUI_WINDOW_TITLE)
    window.resize(1200, 820)  # start dość duże - "1. 2. 4. ?" bug: user musiał ręcznie
                              # rozciągać, żeby zobaczyć wszystkie zakładki na pasku
    tabs = SidebarNav()  # boczny panel zamiast paska zakładek (user: "jak chaos deck")
    cli_tabs: list[CliRunnerTab] = []

    # Kreator pierwszy - laik nie musi znać kolejności zakładek (2026-10-20).
    tabs.add_section("Start")
    wizard = WizardPage(autoload=autoload_wizard)
    wizard_index = tabs.addTab(wizard, "Nowa gra")
    tabs.setTabToolTip(wizard_index, "Polski lektor do gry krok po kroku - zacznij tutaj")

    # Numerowane pozycje głównego przebiegu pracy - policzone DYNAMICZNIE
    # (enumerate), nie na sztywno wpisane "1./2./3./4." w tekście. Real bug
    # zgłoszony przez usera: bez wczytanej bazy Korekta znika i numeracja
    # skakała 1, 2, 4 (bez 3) - myliło, wyglądało jak brakująca pozycja.
    workflow: list[tuple[object, str, str]] = [
        (_extract_tab(), "Ekstrakcja", "Wyciąga tekst/audio z plików gry do lines.db"),
        (_translate_tab(), "Tłumaczenie", "Tłumaczy wszystkie linie w bazie na polski"),
    ]
    if db_path is not None:
        conn = connect(db_path)
        glossary_path = db_path.parent / "glossary.json"
        glossary = Glossary.load(glossary_path)
        workflow.append((ReviewTab(conn, glossary), "Korekta",
                         "Ręczny przegląd i poprawki tłumaczeń oflagowanych przez QA"))
    workflow.append((_synthesize_tab(), "Synteza", "Generuje pliki audio lektora z przetłumaczonych linii"))
    tabs.add_section("Tryb zaawansowany")
    for step, (tab, label, tooltip) in enumerate(workflow, start=1):
        if isinstance(tab, CliRunnerTab):
            cli_tabs.append(tab)
        index = tabs.addTab(tab, f"{step}. {label}")
        tabs.setTabToolTip(index, tooltip)

    # Filmy idą osobną, jednokrokową drogą - napisy dają tekst i czasy naraz.
    tabs.add_section("Filmy")
    video_tab = _video_tab()
    cli_tabs.append(video_tab)
    video_index = tabs.addTab(video_tab, "Film z napisami")
    tabs.setTabToolTip(video_index, "Lektor do filmu/anime z napisów - nowa ścieżka audio w .mkv")

    # Reszta - narzędzia pomocnicze, bez numeracji (nie są krokiem w liniowym przebiegu).
    tabs.add_section("Narzędzia")
    extra_tabs = (
        (_voice_style_tab(), "Próbka głosu", "Szybki odsłuch głosu i silnika na stałym tekście próbnym"),
        (_fingerprint_tab(), "Indeks odcisku", "Tylko gry Z dubbingiem: buduje odcisk audio do rozpoznawania kwestii"),
        (_ocr_index_tab(), "Indeks OCR", "Tylko gry BEZ dubbingu: buduje indeks tekstu do dopasowania napisów"),
        (_pick_region_tab(), "Region OCR", "Zaznacz myszką obszar ekranu z napisami dialogowymi"),
    )
    for tab, label, tooltip in extra_tabs:
        cli_tabs.append(tab)
        index = tabs.addTab(tab, label)
        tabs.setTabToolTip(index, tooltip)

    tabs.add_section("Na żywo")
    runtime_tab = RuntimeTestTab()
    runtime_index = tabs.addTab(runtime_tab, "Test w grze")
    tabs.setTabToolTip(runtime_index, "Odpala runtime.playback na żywo, obok uruchomionej gry "
                                      "(skróty: F5 Start, F6 Stop)")
    presets_index = tabs.addTab(PresetsTab(), "Presety")
    tabs.setTabToolTip(presets_index, "Zapisane konfiguracje głosu/synchronizacji per gra")
    window.setCentralWidget(tabs)
    window.runtime_test_tab = runtime_tab  # type: ignore[attr-defined]
    window.cli_tabs = cli_tabs  # type: ignore[attr-defined]
    window.wizard = wizard  # type: ignore[attr-defined]

    def _sync_advanced(project: WizardProject) -> None:
        for tab in cli_tabs:
            tab.set_value("Baza gry", str(project.db_path))
            tab.set_value("Folder gry", str(project.game_dir))
            tab.set_value("Zapisz do", str(project.work_dir))
            tab.set_value("Folder z klipami audio", str(project.audio_dir))

    def _play(project: WizardProject) -> None:
        region = project.region_file or project.work_dir / "region.json"
        runtime_tab.configure(project.work_dir, ocr=not project.has_dubbing,
                              game_process=project.game_process or "",
                              region=None if project.has_dubbing else region)
        tabs.setCurrentIndex(runtime_index)
        runtime_tab.start()

    wizard.project_opened.connect(_sync_advanced)
    wizard.play_requested.connect(_play)

    _install_shortcuts(window, tabs, runtime_tab, runtime_index)
    hint = QLabel("Skróty: Ctrl+1…9 nawigacja  ·  F5 / F6 Start / Stop (Test w grze)  ·  Ctrl+Q zamknij")
    hint.setObjectName("shortcutHint")
    window.statusBar().addPermanentWidget(hint)
    return window


def _install_shortcuts(window: QMainWindow, tabs: SidebarNav, runtime_tab: RuntimeTestTab,
                       runtime_index: int) -> None:
    """Skróty klawiszowe (user 2026-09-11, odłożone z poprzedniej rozmowy):
    Ctrl+1..9 skacze po bocznym panelu (kolejność = kolejność pozycji, nie
    ich numer roboczy - "Test stylu głosu" może więc siedzieć pod Ctrl+3).
    F5/F6 na Start/Stop w "Test w grze" - global shortcut (nie wymaga
    fokusu), ale działa TYLKO gdy ta pozycja jest akurat widoczna, żeby
    przypadkowe F5 na innej zakładce nie odpaliło lektora w tle."""
    for n in range(1, min(9, tabs.count()) + 1):
        QShortcut(QKeySequence(f"Ctrl+{n}"), window,
                 activated=lambda index=n - 1: tabs.setCurrentIndex(index))

    def _start_if_visible() -> None:
        if tabs.currentIndex() == runtime_index:
            runtime_tab.start()

    def _stop_if_visible() -> None:
        if tabs.currentIndex() == runtime_index:
            runtime_tab.stop()

    QShortcut(QKeySequence("F5"), window, activated=_start_if_visible)
    QShortcut(QKeySequence("F6"), window, activated=_stop_if_visible)
    QShortcut(QKeySequence("Ctrl+Q"), window, activated=window.close)


def _kill_ollama() -> None:
    """Ollama to osobny, niezależny proces (`ollama serve`) - Narrator go tylko
    odpytuje przez HTTP, nigdy nie uruchamia ani nie trzyma uchwytu procesu,
    więc zwykłe 'zabij to co wystartowałeś' go nie obejmuje. User jawnie chce
    żeby zamknięcie Narratora sprzątało też to (2026-09-09) - best-effort,
    cicho nic nie robi jeśli Ollama nie działa albo taskkill zawiedzie."""
    try:
        subprocess.run(["taskkill", "/IM", "ollama.exe", "/F", "/T"],
                       capture_output=True, timeout=C.GUI_RUNTIME_STOP_GRACE_MS / C.MS_PER_SECOND,
                       creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        pass


def main() -> None:
    db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    app = QApplication(sys.argv[:1])
    app.setStyleSheet(_STYLESHEET)
    window = build_main_window(db_path)
    # Nie zostawiaj żadnego uruchomionego procesu (runtime.playback z
    # wyciszoną grą, albo zwykłe zadanie CLI) po zamknięciu GUI.
    app.aboutToQuit.connect(window.runtime_test_tab.shutdown)  # type: ignore[attr-defined]
    app.aboutToQuit.connect(window.wizard.shutdown)  # type: ignore[attr-defined]
    for cli_tab in window.cli_tabs:  # type: ignore[attr-defined]
        app.aboutToQuit.connect(cli_tab.stop)
    app.aboutToQuit.connect(_kill_ollama)
    window.showMaximized()  # real bug: domyślny rozmiar wymagał ręcznego rozciągania okna
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
