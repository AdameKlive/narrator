"""M9: dymny test GUI Studio - offscreen (bez prawdziwego ekranu), sekcja 11
mówi że GUI nie potrzebuje testów jednostkowych na zachowanie, ale "czy się
w ogóle konstruuje" to tania, wartościowa asekuracja.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from shared.db import connect  # noqa: E402
from shared.models import Preset, VoiceConfig  # noqa: E402
from studio.ui.app import build_main_window  # noqa: E402
from studio.ui.cli_runner import ArgSpec, CliRunnerTab  # noqa: E402
from studio.ui.presets_tab import PresetsTab  # noqa: E402
from studio.ui.review_model import COLUMNS, ReviewTableModel  # noqa: E402
from studio.ui.runtime_test_tab import RuntimeTestTab  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def db(tmp_path: Path):
    conn = connect(tmp_path / "lines.db")
    yield conn
    conn.close()


def insert_translated(conn, *, source_text: str, translation: str,
                      original_ms: int | None = None, reviewed: int = 0,
                      translation_alt: str | None = None) -> int:
    cursor = conn.execute(
        "INSERT INTO lines(source_text, normalized, translation, original_ms, reviewed, translation_alt) "
        "VALUES(?,?,?,?,?,?)",
        (source_text, source_text, translation, original_ms, reviewed, translation_alt),
    )
    conn.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def test_build_main_window_without_db(qapp):
    window = build_main_window(None)
    tabs = window.centralWidget()
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    assert not any("Korekta" in label for label in labels)  # bez bazy nie ma czego pokazać
    assert (any("Ekstrakcja" in label for label in labels) and "Presety" in labels
           and "Test w grze" in labels)
    assert window.runtime_test_tab is not None


def test_build_main_window_with_db_adds_review_tab(qapp, tmp_path: Path):
    db_path = tmp_path / "lines.db"
    connect(db_path).close()
    window = build_main_window(db_path)
    tabs = window.centralWidget()
    labels = [tabs.tabText(i) for i in range(tabs.count())]
    assert any("Korekta" in label for label in labels)


def test_review_model_shows_only_translated_lines(qapp, db):
    insert_translated(db, source_text="A", translation="a")
    db.execute("INSERT INTO lines(source_text, normalized) VALUES('B','B')")  # brak tłumaczenia
    db.commit()
    model = ReviewTableModel(db)
    assert model.rowCount() == 1


def test_review_model_edit_translation_reflags_and_resets_reviewed(qapp, db):
    line_id = insert_translated(db, source_text="Hello {PLAYER}", translation="Cześć {PLAYER}",
                                original_ms=5000, reviewed=1)
    model = ReviewTableModel(db)
    index = model.index(0, COLUMNS.index("translation"))
    model.setData(index, "Bez placeholdera")  # gubi {PLAYER} - QA powinno to złapać
    flags = db.execute("SELECT qa_flags, reviewed FROM lines WHERE id=?", (line_id,)).fetchone()
    assert json.loads(flags[0]) == ["qa:placeholder"]
    assert flags[1] == 0  # edycja resetuje zatwierdzenie


def test_review_model_approve_sets_reviewed(qapp, db):
    insert_translated(db, source_text="X", translation="x", reviewed=0)
    model = ReviewTableModel(db)
    model.approve(0)
    reviewed = db.execute("SELECT reviewed FROM lines").fetchone()[0]
    assert reviewed == 1


def test_review_model_translation_alt_shown_as_dash_when_absent(qapp, db):
    insert_translated(db, source_text="A", translation="a")
    model = ReviewTableModel(db)
    index = model.index(0, COLUMNS.index("translation_alt"))
    assert model.data(index) == "-"


def test_review_model_use_alt_swaps_translation_and_clears_alt(qapp, db):
    line_id = insert_translated(db, source_text="Hi", translation="Cześć",
                                translation_alt="Hej")
    model = ReviewTableModel(db)
    assert model.use_alt(0) is True
    row = db.execute("SELECT translation, translation_alt FROM lines WHERE id=?", (line_id,)).fetchone()
    assert row == ("Hej", None)
    assert model.data(model.index(0, COLUMNS.index("translation_alt"))) == "-"


def test_review_model_use_alt_returns_false_when_no_alt(qapp, db):
    insert_translated(db, source_text="Hi", translation="Cześć")
    model = ReviewTableModel(db)
    assert model.use_alt(0) is False
    assert db.execute("SELECT translation FROM lines").fetchone()[0] == "Cześć"


def test_review_model_delete_removes_row_and_related_tables(qapp, db):
    """User 2026-09-12: linie-śmieci (polecenie UI złapane jako dialog, audio
    z artefaktem) mają dać się usunąć całkowicie, nie tylko ukryć - i nie
    zostawić osieroconych wpisów w tabelach rozpoznawania."""
    line_id = insert_translated(db, source_text="Click X to run", translation="Kliknij X aby uruchomić")
    db.execute("INSERT INTO ngrams(gram, line_id) VALUES('cli', ?)", (line_id,))
    db.execute("INSERT INTO fingerprints(hash, line_id, offset_ms) VALUES(1, ?, 0)", (line_id,))
    db.commit()

    model = ReviewTableModel(db)
    assert model.rowCount() == 1
    model.delete(0)

    assert model.rowCount() == 0
    assert db.execute("SELECT COUNT(*) FROM lines WHERE id=?", (line_id,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM ngrams WHERE line_id=?", (line_id,)).fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM fingerprints WHERE line_id=?", (line_id,)).fetchone()[0] == 0


def test_review_model_load_more_paginates(qapp, db, monkeypatch):
    import shared.constants as C
    monkeypatch.setattr(C, "GUI_REVIEW_PAGE_SIZE", 2)
    for i in range(5):
        insert_translated(db, source_text=f"L{i}", translation=f"t{i}")
    model = ReviewTableModel(db)
    assert model.rowCount() == 2
    loaded = model.load_more()
    assert loaded == 2
    assert model.rowCount() == 4
    model.load_more()
    assert model.rowCount() == 5


def test_cli_runner_build_argv_skips_empty_fields(qapp):
    tab = CliRunnerTab("studio.extract", [
        ArgSpec("Gra", "--game", default="D:/gra"),
        ArgSpec("Ekstraktor", "--extractor"),
    ])
    argv = tab.build_argv()
    assert "--game" in argv and "D:/gra" in argv
    assert "--extractor" not in argv  # puste pole -> pominięte, nie "--extractor ''"


def test_cli_runner_positional_argument_has_no_flag(qapp):
    tab = CliRunnerTab("studio.fingerprint", [ArgSpec("Katalog", None, default="tests/fixtures/audio")])
    argv = tab.build_argv()
    assert argv[-1] == "tests/fixtures/audio"
    assert "None" not in argv


def test_cli_runner_flag_checkbox_appears_only_when_checked(qapp):
    spec = ArgSpec("Potwierdzam koszt", "--confirmed", is_flag=True)
    tab = CliRunnerTab("studio.synthesize", [spec])
    assert "--confirmed" not in tab.build_argv()
    tab._checks[spec].setChecked(True)
    assert "--confirmed" in tab.build_argv()
    assert tab.build_argv().count("--confirmed") == 1  # sama flaga, bez wartości obok


def test_cli_runner_secret_field_masked_in_displayed_command(qapp):
    spec = ArgSpec("Klucz API", "--api-key", is_secret=True)
    tab = CliRunnerTab("studio.synthesize", [spec])
    tab._fields[spec].setText("sk-tajny-klucz")
    argv = tab.build_argv()
    assert "sk-tajny-klucz" in argv  # naprawdę trafia do procesu
    displayed = tab._display_command(argv)
    assert "sk-tajny-klucz" not in displayed and "***" in displayed


def test_cli_runner_voice_picker_fills_field_from_library(qapp, monkeypatch):
    """User (2026-09-17): "niech będzie wybór" - dropdown z nazwanymi głosami
    zamiast wpisywania ścieżki, obok pola tekstowego."""
    from PySide6.QtWidgets import QComboBox
    monkeypatch.setattr("studio.ui.cli_runner.load_voice_library",
                        lambda: {"Lektor": r"D:\Narrator\lektor.wav", "Lektor 3": r"D:\Narrator\lektor3.wav"})
    spec = ArgSpec("Głos (WAV)", "--voice", is_path=True, voice_picker=True)
    tab = CliRunnerTab("studio.synthesize", [spec])
    field = tab._fields[spec]
    assert field.text() == ""

    combos = tab.findChildren(QComboBox)
    assert len(combos) == 1, "spodziewano się dokładnie jednego dropdownu wyboru głosu"
    combo = combos[0]
    assert combo.count() == 3  # placeholder + 2 głosy z (zmockowanej) biblioteki
    index = combo.findText("Lektor 3")
    assert index != -1
    combo.setCurrentIndex(index)
    assert field.text() == r"D:\Narrator\lektor3.wav"


def test_cli_runner_choice_passes_value_not_label(qapp):
    spec = ArgSpec("Silnik gry", "--extractor", choices=(("", "Automatycznie"), ("unity", "Unity")))
    tab = CliRunnerTab("studio.extract", [spec], switch_flag="")
    assert "--extractor" not in tab.build_argv()  # "" = domyślne CLI, bez flagi
    tab._choices[spec].setCurrentIndex(1)
    argv = tab.build_argv()
    assert argv[argv.index("--extractor") + 1] == "unity"


def test_cli_runner_hidden_fields_not_in_command(qapp):
    """User 2026-10-13 "uprościć": pola innego silnika znikają z formularza
    i nie trafiają do polecenia (np. temperatura XTTS przy OmniVoice)."""
    backend = ArgSpec("Silnik", "--backend", default="omnivoice",
                      choices=(("omnivoice", "OmniVoice"), ("xtts", "XTTS")))
    temperature = ArgSpec("Styl", "--temperature", default="0.35", show_for=("xtts",))
    flag = ArgSpec("Koszt", "--confirmed", is_flag=True, show_for=("xtts",))
    tab = CliRunnerTab("studio.synthesize", [backend, temperature, flag])
    tab._checks[flag].setChecked(True)
    assert tab._rows[temperature].isHidden()
    assert "--temperature" not in tab.build_argv() and "--confirmed" not in tab.build_argv()
    tab._choices[backend].setCurrentIndex(1)
    assert not tab._rows[temperature].isHidden()
    assert "--temperature" in tab.build_argv() and "--confirmed" in tab.build_argv()


def test_cli_runner_keeps_argument_order_across_widget_types(qapp):
    tab = CliRunnerTab("studio.translate", [
        ArgSpec("Baza", None, default="lines.db"),
        ArgSpec("Tłumacz", "--backend", default="ollama", choices=(("ollama", "Ollama"),)),
        ArgSpec("Glosariusz", "--glossary", default="glossary.json"),
    ])
    assert tab.build_argv()[-5:] == ["lines.db", "--backend", "ollama", "--glossary", "glossary.json"]


def test_synthesize_tab_defaults_to_omnivoice(qapp):
    from studio.ui.app import _synthesize_tab
    argv = _synthesize_tab().build_argv()
    assert argv[argv.index("--backend") + 1] == "omnivoice"
    assert "--model-dir" not in argv and "--temperature" not in argv  # pola XTTS ukryte


def test_video_tab_builds_valid_cli_command(qapp, tmp_path: Path):
    from studio.ui.app import _video_tab
    from studio.video.__main__ import _parser
    tab = _video_tab()
    film = next(spec for spec in tab.args if spec.flag is None)
    tab._fields[film].setText(str(tmp_path / "film.mkv"))
    argv = tab.build_argv()
    assert argv[argv.index("-m") + 1] == "studio.video"
    args = _parser().parse_args(argv[argv.index("-m") + 2:])  # GUI nie może zbudować polecenia, którego CLI nie przyjmie
    assert args.backend == "omnivoice" and args.translator == "ollama" and args.audio_stream == 0
    assert not args.burned
    burned = next(spec for spec in tab.args if spec.flag == "--burned")
    tab._checks[burned].setChecked(True)
    assert _parser().parse_args(tab.build_argv()[argv.index("-m") + 2:]).burned


def test_main_window_has_video_tab(qapp):
    window = build_main_window(None, autoload_wizard=False)  # bez referencji Qt kasuje okno z zakładkami
    tabs = window.centralWidget()
    assert "Film z napisami" in [tabs.tabText(i) for i in range(tabs.count())]


def test_presets_tab_save_then_load_roundtrip(qapp, tmp_path: Path, monkeypatch):
    preset = Preset(schema_version=1, game_id="test-game", active_sources=[],
                    voice=VoiceConfig(backend="omnivoice", voice_id="pl_darkman"))
    tab = PresetsTab()
    tab.editor.setPlainText(preset.model_dump_json())

    target = tmp_path / "preset.json"
    monkeypatch.setattr("studio.ui.presets_tab.QFileDialog.getSaveFileName", lambda *a, **k: (str(target), ""))
    tab.save_preset()
    assert target.is_file()

    tab2 = PresetsTab()
    monkeypatch.setattr("studio.ui.presets_tab.QFileDialog.getOpenFileName", lambda *a, **k: (str(target), ""))
    tab2.load_preset()
    restored = Preset.model_validate_json(tab2.editor.toPlainText())
    assert restored == preset


def test_runtime_test_tab_constructs(qapp):
    # list_wasapi_outputs() może rzucić bez sprzętu WASAPI - _refresh_devices łapie wyjątek.
    tab = RuntimeTestTab()
    assert tab.device_combo.count() >= 1  # zawsze jest wpis "domyślne automatyczne"
    assert tab.device_combo.itemData(0) is None


def test_runtime_test_tab_check_reports_missing_pack(qapp, tmp_path: Path):
    tab = RuntimeTestTab()
    tab.pack_field.setText(str(tmp_path / "brak"))
    assert tab._run_check() is False
    assert "Wskaż istniejący folder" in tab.check_status.text()


def test_runtime_test_tab_check_ready_for_valid_pack(qapp, tmp_path: Path):
    from shared.pack import audio_content_hash, audio_path

    conn = connect(tmp_path / "lines.db")
    voice = VoiceConfig(backend="omnivoice", voice_id="pl_darkman")
    content_hash = audio_content_hash("Uważaj!", voice)
    conn.execute(
        "INSERT INTO lines(source_text, normalized, translation, audio_hash) VALUES(?,?,?,?)",
        ("Watch out!", "watch out", "Uważaj!", content_hash),
    )
    conn.commit()
    conn.close()
    (tmp_path / "audio" / content_hash[:2]).mkdir(parents=True)
    audio_path(tmp_path, content_hash).write_bytes(b"fake-opus")

    tab = RuntimeTestTab()
    tab.pack_field.setText(str(tmp_path))
    assert tab._run_check() is True
    assert "BŁĄD" not in tab.check_status.text()


def test_runtime_test_tab_start_refuses_without_game_process(qapp, tmp_path: Path, monkeypatch):
    tab = RuntimeTestTab()
    tab.pack_field.setText(str(tmp_path))
    warned: list[str] = []
    monkeypatch.setattr("studio.ui.runtime_test_tab.QMessageBox.warning",
                        lambda *a, **k: warned.append(a[-1]))
    tab.start()
    assert warned  # brak nazwy procesu gry - Start ma się zatrzymać z ostrzeżeniem
    assert tab._worker is None


def test_review_measured_duration_budget_and_audio_invalidation(qapp, db):
    line_id = insert_translated(db, source_text="Hello", translation="Witaj", original_ms=10000)
    db.execute("UPDATE lines SET duration_ms=9200, audio_hash='old' WHERE id=?", (line_id,))
    db.commit()
    model = ReviewTableModel(db)
    assert model.data(model.index(0, COLUMNS.index("lektor_s"))) == 9.2
    assert model.data(model.index(0, COLUMNS.index("dialogue_budget_s"))) == 9.7
    assert model.setData(model.index(0, COLUMNS.index("translation")), "Nowy tekst")
    assert db.execute("SELECT duration_ms, audio_hash FROM lines WHERE id=?", (line_id,)).fetchone() == (None, None)
    assert model.data(model.index(0, COLUMNS.index("lektor_s"))) < 1.0
