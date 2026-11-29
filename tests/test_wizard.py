"""Kreator "Nowa gra": biblioteka Steam, stan projektu, plan i postęp, dymny test GUI."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from shared.db import connect  # noqa: E402
from studio.wizard import project as P  # noqa: E402
from studio.wizard.steam import find_cover, list_installed_games, parse_vdf  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _fake_steam(root: Path) -> Path:
    library = root / "lib2"
    (root / "steamapps").mkdir(parents=True)
    (library / "steamapps" / "common" / "Gra Testowa").mkdir(parents=True)
    (root / "steamapps" / "common" / "Narzedzie").mkdir(parents=True)
    lib_path = str(library).replace("\\", "\\\\")
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n "0" {{ "path" "{lib_path}" "apps" {{ "10" "1" }} }}\n}}\n', encoding="utf-8")
    (library / "steamapps" / "appmanifest_10.acf").write_text(
        '"AppState"\n{\n "appid" "10"\n "name" "Gra Testowa"\n "installdir" "Gra Testowa"\n}\n', encoding="utf-8")
    (root / "steamapps" / "appmanifest_228980.acf").write_text(
        '"AppState" { "appid" "228980" "name" "Steamworks Common Redistributables" "installdir" "Narzedzie" }',
        encoding="utf-8")
    (library / "steamapps" / "appmanifest_99.acf").write_text(  # odinstalowana - brak folderu
        '"AppState" { "appid" "99" "name" "Brak" "installdir" "Brak" }', encoding="utf-8")
    cover = root / "appcache" / "librarycache" / "10" / "abc"
    cover.mkdir(parents=True)
    (cover / "library_600x900.jpg").write_bytes(b"jpg")
    return root


def test_parse_vdf_nested_and_escaped():
    data = parse_vdf('"a" { "path" "D:\\\\Gry" "b" { "c" "1" } }')
    assert data == {"a": {"path": "D:\\Gry", "b": {"c": "1"}}}


def test_list_installed_games_skips_tools_and_uninstalled(tmp_path: Path):
    root = _fake_steam(tmp_path)
    games = list_installed_games(root)
    assert [game.name for game in games] == ["Gra Testowa"]
    assert games[0].cover is not None and games[0].cover.name == "library_600x900.jpg"
    assert find_cover(root, "404") is None


def test_project_for_game_reuses_existing_folder(tmp_path: Path):
    game = tmp_path / "gra"
    game.mkdir()
    first = P.project_for_game("Zażółć Grę: Edycja", game, "10", artifacts=tmp_path / "art")
    assert first.work_dir.name == "zazolc_gre_edycja"
    first.voice_path = "glos.wav"
    first.save()
    again = P.project_for_game("Inna nazwa", game, artifacts=tmp_path / "art")
    assert again.work_dir == first.work_dir and again.voice_path == "glos.wav"
    assert P.recent_projects(tmp_path / "art")[0].game_name == "Zażółć Grę: Edycja"


def test_advance_never_goes_back(tmp_path: Path):
    project = P.WizardProject(game_name="g", game_dir=tmp_path, work_dir=tmp_path, stage="voice")
    project.advance("extracted")
    assert project.stage == "voice"
    project.advance("ready")
    assert project.reached("building")


def test_summary_and_stage_counts(tmp_path: Path):
    conn = connect(tmp_path / "lines.db")
    conn.executemany("INSERT INTO lines(source_text, normalized, kind, voice_ref, translation, audio_hash) "
                     "VALUES(?,?,?,?,?,?)", [
                         ("Hi", "hi", "dialog", "a.wav", "Cześć", "h1"),
                         ("Bye", "bye", "dialog", "b.wav", "Pa", None),
                         ("Menu", "menu", "ui", None, None, None),
                         ("", "", None, None, None, None),
                     ])
    conn.execute("INSERT INTO fingerprint_clips VALUES('a.wav','sig',1)")
    conn.commit()
    conn.close()
    summary = P.summarize(tmp_path / "lines.db")
    assert (summary.translatable, summary.dialog, summary.with_voice, summary.translated) == (3, 2, 2, 2)
    assert P.stage_counts("translate", summary, 0) == (2, 3)
    assert P.stage_counts("synthesize", summary, 0) == (1, 3)  # tłumaczenie niedokończone -> szacunek
    assert P.stage_counts("fingerprint", summary, 2) == (1, 2)


def test_game_clip_count_ignores_narrator_audio(tmp_path: Path):
    audio = tmp_path / "audio"
    (audio / "ab").mkdir(parents=True)
    (audio / "clip.wav").write_bytes(b"")
    (audio / "ab" / ("ab" + "0" * 62 + ".opus")).write_bytes(b"")
    assert P.game_clip_count(audio) == 1


def test_plan_fingerprint_before_synthesis_and_ocr_without_dubbing(tmp_path: Path):
    project = P.WizardProject(game_name="g", game_dir=tmp_path, work_dir=tmp_path, has_dubbing=True,
                              voice_path="v.wav")
    assert [stage.key for stage in P.build_plan(project)] == ["fingerprint", "translate", "synthesize"]
    project.has_dubbing = False
    assert [stage.key for stage in P.build_plan(project)] == ["translate", "ocr_index", "synthesize"]


def test_guess_game_process_prefers_shipping(tmp_path: Path):
    (tmp_path / "Game" / "Binaries" / "Win64").mkdir(parents=True)
    (tmp_path / "Launcher.exe").write_bytes(b"x" * 100)
    (tmp_path / "Game.exe").write_bytes(b"x" * 10)
    (tmp_path / "Game" / "Binaries" / "Win64" / "Game-Win64-Shipping.exe").write_bytes(b"x")
    assert P.guess_game_process(tmp_path) == "Game-Win64-Shipping.exe"


def test_build_progress_weights_and_eta():
    plan = [P.StagePlan("translate", "t", [], 1.0), P.StagePlan("synthesize", "s", [], 2.0)]
    progress = P.BuildProgress(plan)
    progress.update("translate", 50, 100, now=0.0)
    progress.update("synthesize", 0, 100, now=0.0)
    assert progress.remaining_s() == pytest.approx(50 * 1.0 + 100 * 2.0)
    assert progress.fraction() == pytest.approx(50 / 300)
    progress.update("translate", 60, 100, now=5.0)  # zmierzone 0,5 s/linia
    assert progress.rate("translate") == pytest.approx(0.5)
    assert P.parse_translate_progress("12/400 (3.0%) | 1.00 s/linia") == (12, 400)
    assert P.parse_translate_progress("Do przetłumaczenia: 3 linii") is None
    assert P.format_duration(3 * 3600 + 20 * 60) == "ok. 3 h 20 min"


def test_wizard_page_walks_steps(qapp, tmp_path: Path, monkeypatch):
    from studio.ui.wizard_page import WizardPage
    monkeypatch.setattr("studio.ui.wizard_page.load_voice_library", lambda: {"Lektor": str(tmp_path / "v.wav")})
    (tmp_path / "v.wav").write_bytes(b"RIFF")
    page = WizardPage(autoload=False)
    assert page.stack.currentIndex() == 0 and not page.next_button.isEnabled()

    work = tmp_path / "work"
    work.mkdir()
    conn = connect(work / "lines.db")
    conn.execute("INSERT INTO lines(source_text, normalized, kind) VALUES('Hi','hi','dialog')")
    conn.commit()
    conn.close()
    project = P.WizardProject(game_name="Gra", game_dir=tmp_path, work_dir=work, stage="extracted",
                              has_dubbing=False)
    page.open_project(project)
    assert page.stack.currentIndex() == 2  # analiza już była -> od razu wybór głosu
    radio = page.voice_step._group.buttons()[0]
    radio.setChecked(True)
    assert project.stage == "voice" and page.next_button.isEnabled()
    page.go_to(3)
    assert page.stack.currentIndex() == 3
    assert "Tłumaczenie" in page.build_step.plan_label.text()
    page.go_to(4)
    assert page.stack.currentIndex() == 3  # Graj dopiero po zrobionym lektorze


def test_requirements_rows_render(qapp):
    from studio.ui.wizard_page import _GameStep
    from studio.wizard.requirements import Requirement
    step = _GameStep()
    step.show_requirements([Requirement("Tłumacz (Ollama)", False, "Ollama nie odpowiada.", "Uruchom ją.")])
    assert step._req_rows.count() == 1


def test_runtime_tab_configure_from_wizard(qapp, tmp_path: Path):
    from studio.ui.runtime_test_tab import RuntimeTestTab
    tab = RuntimeTestTab()
    tab.configure(tmp_path, ocr=True, game_process="Gra.exe", region=tmp_path / "region.json")
    assert tab.source_combo.currentData() == "ocr" and tab.game_process_field.currentText() == "Gra.exe"
    assert tab.region_field.text().endswith("region.json")


def _pack(artifacts: Path, name: str, *, project: bool, payload: int = 1000) -> Path:
    folder = artifacts / name
    (folder / "audio").mkdir(parents=True)
    connect(folder / "lines.db").close()
    (folder / "audio" / "a.opus").write_bytes(b"x" * payload)
    if project:
        P.WizardProject(game_name=name.title(), game_dir=artifacts.parent / "gry" / name, work_dir=folder,
                        stage="ready").save()
    return folder


def test_list_packs_includes_manual_packs_and_skips_dev_folders(tmp_path: Path):
    art = tmp_path / "art"
    _pack(art, "kreator", project=True, payload=5000)
    _pack(art, "reczna", project=False)
    (art / "m1_full" / "audio").mkdir(parents=True)  # pomiar deweloperski bez bazy - nie paczka
    packs = {pack.work_dir.name: pack for pack in P.list_packs(art)}
    assert set(packs) == {"kreator", "reczna"}
    assert packs["kreator"].project is not None and packs["kreator"].name == "Kreator"
    assert packs["reczna"].project is None and packs["reczna"].size_bytes >= 1000
    assert packs["kreator"].size_bytes > packs["reczna"].size_bytes


def test_delete_pack_removes_folder_and_refuses_outside_artifacts(tmp_path: Path):
    art = tmp_path / "art"
    folder = _pack(art, "gra", project=True)
    P.delete_pack(folder, art)
    assert not folder.exists() and art.is_dir()
    game = tmp_path / "gry" / "prawdziwa_gra"  # folder gry albo cokolwiek spoza artifacts/
    game.mkdir(parents=True)
    connect(game / "lines.db").close()
    with pytest.raises(ValueError, match="Odmowa"):
        P.delete_pack(game, art)
    with pytest.raises(ValueError, match="Odmowa"):
        P.delete_pack(art, art)  # sam katalog artifacts
    (art / "pomiar").mkdir()
    with pytest.raises(ValueError, match="nie wygląda na paczkę"):
        P.delete_pack(art / "pomiar", art)
    assert game.is_dir() and (art / "pomiar").is_dir()


def test_wizard_deletes_pack_after_confirmation(qapp, tmp_path: Path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from studio.ui import wizard_page as W
    art = tmp_path / "art"
    open_folder = _pack(art, "otwarta", project=True)
    other = _pack(art, "inna", project=False)
    monkeypatch.setattr(W, "list_packs", lambda: P.list_packs(art))
    monkeypatch.setattr(W, "delete_pack", lambda work_dir: P.delete_pack(work_dir, art))
    page = W.WizardPage(autoload=False)
    page.open_project(P.WizardProject.load(open_folder / "narrator_project.json"))
    page.go_to(0)
    assert page.game_step.recent_list.count() == 2

    answers = iter([QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes,
                    QMessageBox.StandardButton.Yes])
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: next(answers))
    pack = next(p for p in P.list_packs(art) if p.work_dir == other)
    page.delete_pack(pack)
    assert other.exists()  # "Nie" niczego nie kasuje
    page.delete_pack(pack)
    assert not other.exists() and page.game_step.recent_list.count() == 1

    page.delete_pack(next(iter(P.list_packs(art))))  # paczka otwartej gry
    assert not open_folder.exists() and page.project is None
    assert page.stack.currentIndex() == 0 and not page.game_step.recent_card.isVisibleTo(page)


def test_night_queue_runs_games_in_order_survives_failure_and_stops_on_pause(tmp_path, monkeypatch):
    """User 2026-11-06: "na noc puścić 3 procesy" - błąd jednej gry nie zatrzymuje reszty."""
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from shared import constants as C
    from studio.ui import wizard_page as W
    from studio.wizard.project import WizardProject
    app = QApplication.instance() or QApplication([])
    awake = []
    monkeypatch.setattr(W, "keep_awake", awake.append)
    monkeypatch.setattr(C, "WIZARD_QUEUE_REPORT", str(tmp_path / "wynik.txt"))
    page = W.WizardPage(autoload=False)
    page.open_project = lambda project: setattr(page, "project", project)
    page.go_to = lambda index: None
    started = []
    outcomes = iter([page.build_step.built.emit, lambda: page.build_step.failed.emit("Ollama"),
                     page.build_step.built.emit])
    page.build_step.start = lambda: (started.append(page.project.game_name), next(outcomes)())
    projects = [WizardProject(game_name=name, game_dir=tmp_path, work_dir=tmp_path / name) for name in "ABC"]
    page.run_queue(projects)
    for _ in range(10):
        app.processEvents()
    assert started == ["A", "B", "C"] and awake == [True, False]
    report = (tmp_path / "wynik.txt").read_text(encoding="utf-8")
    assert "A: gotowe" in report and "B: BŁĄD: Ollama" in report and "C: gotowe" in report

    started.clear()
    page.build_step.start = lambda: (started.append(page.project.game_name), page.build_step.paused.emit())
    page.run_queue(projects)
    for _ in range(10):
        app.processEvents()
    assert started == ["A"]
    assert "B: nie zaczęto" in (tmp_path / "wynik.txt").read_text(encoding="utf-8")
