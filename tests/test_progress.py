"""Postęp i ETA (user 2026-10-23: "dać wszędzie ETA"), okna konsoli, wykrywanie BL2."""
from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from shared import constants as C  # noqa: E402
from shared import progress as P  # noqa: E402


def test_reporter_throttles_but_always_prints_last(capsys, monkeypatch):
    clock = iter([0.0, 0.1, 0.2, 5.0, 5.1])
    monkeypatch.setattr(P.time, "monotonic", lambda: next(clock))
    report = P.Reporter("synteza", 4)
    for done in (1, 2, 3):
        report(done)
    report(4)
    lines = capsys.readouterr().out.splitlines()
    assert lines == ["@postep synteza 1 4", "@postep synteza 4 4"]  # 2 i 3 za szybko po 1


def test_parse_and_eta_text():
    assert P.parse("@postep nagrania 12 400") == ("nagrania", 12, 400)
    assert P.parse("12/400 | coś") is None
    eta = P.Eta()
    assert eta.update("synteza", 0, 100, now=0.0) == "Nagrywanie lektora: 0 / 100 (0%)"
    early = eta.update("synteza", 5, 100, now=C.PROGRESS_ETA_MIN_S / 2)
    assert "zostało" not in early  # za wcześnie na szacunek
    later = eta.update("synteza", 50, 100, now=600.0)  # 50 linii w 10 min -> zostało ~10 min
    assert later.endswith("zostało ~10 min") and "(50%)" in later
    assert eta.update("synteza", 100, 100, now=900.0).endswith("gotowe")
    assert "zostało" not in eta.update("odcisk", 1, 50, now=901.0)  # nowy etap liczy od nowa
    assert P.format_eta(3 * 3600 + 5 * 60) == "~3 h 5 min" and P.format_eta(20) == "mniej niż minuta"


def test_cli_runner_shows_progress_and_hides_progress_lines():
    from PySide6.QtWidgets import QApplication
    from studio.ui.cli_runner import ArgSpec, CliRunnerTab
    QApplication.instance() or QApplication([])
    tab = CliRunnerTab("studio.synthesize", [ArgSpec("Baza", "--db")])
    tab._handle_lines(["1: plik.opus", "@postep synteza 3 10", "2: plik2.opus"])
    assert tab.progress_bar.value() == 3 and tab.progress_bar.maximum() == 10
    assert tab.progress_label.text().startswith("Nagrywanie lektora: 3 / 10")
    assert "@postep" not in tab.output.toPlainText() and "2: plik2.opus" in tab.output.toPlainText()


def test_every_subprocess_in_studio_and_shared_has_no_window_flag():
    """Real bug 2026-10-23: okna cmd przy filmie. Każde subprocess.run/Popen w kodzie
    Studio/shared musi mieć creationflags (NO_WINDOW) - ten test łapie nowe wywołania."""
    missing = []
    for root in ("studio", "shared"):
        for path in Path(root).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                        and node.func.attr in ("run", "Popen") and getattr(node.func.value, "id", "") == "subprocess"
                        and not any(k.arg == "creationflags" for k in node.keywords)):
                    missing.append(f"{path}:{node.lineno}")
    assert not missing, missing


def test_unreal3_detects_borderlands2_cookedpcconsole(tmp_path: Path):
    from studio.extract.unreal3 import Unreal3Extractor
    game = tmp_path / "Borderlands 2"
    (game / "WillowGame" / "CookedPCConsole").mkdir(parents=True)
    localization = game / "WillowGame" / "Localization" / "INT"
    localization.mkdir(parents=True)
    (localization / "Test_VO.int").write_text('[Dialog_1 DialogData]\nSpokenText="Hello there, vault hunter."\n',
                                              encoding="utf-8")
    extractor = Unreal3Extractor()
    assert extractor.detect(game) == 1
    assert [line.text for line in extractor.extract_text(game)] == ["Hello there, vault hunter."]
    assert list(extractor.extract_audio(game)) == []  # bez paczek Wwise .pck nie ma czego czytać


def test_generic_skips_media_and_binaries(tmp_path: Path):
    from studio.extract.common import ExtractConfig
    from studio.extract.generic import GenericExtractor
    (tmp_path / "intro.bik").write_bytes(b"This text is inside a movie file and must be skipped")
    (tmp_path / "engine.dll").write_bytes(b"This text is inside a library and must be skipped")
    (tmp_path / "dialog.dat").write_bytes(b"\x00\x01Where did the truck go?\x00")
    extractor = GenericExtractor(ExtractConfig(output=tmp_path / "out"))
    assert [line.text for line in extractor.extract_text(tmp_path)] == ["Where did the truck go?"]


def test_extract_rebuilds_database_when_extractor_changes(tmp_path: Path, monkeypatch, capsys):
    """Real bug 2026-10-23: BL2 najpierw przez "generic" (śmieci), potem przez UE3 - baza od nowa."""
    import sys
    from shared.db import connect
    from studio.extract import __main__ as extract_cli
    game, out = tmp_path / "Borderlands 2", tmp_path / "out"
    (game / "WillowGame" / "CookedPCConsole").mkdir(parents=True)
    localization = game / "WillowGame" / "Localization" / "INT"
    localization.mkdir(parents=True)
    (localization / "VO.int").write_text('[D_1 DialogData]\nSpokenText="Hello there."\n', encoding="utf-8")
    (game / "junk.dat").write_bytes(b"Junk string from a binary file here")
    for extractor in ("generic", "auto"):
        monkeypatch.setattr(sys, "argv", ["extract", "--game", str(game), "--output", str(out),
                                          "--extractor", extractor, "--text-only"])
        extract_cli.main()
    assert "stara baza usunięta" in capsys.readouterr().out
    conn = connect(out / "lines.db")
    assert [row[0] for row in conn.execute("SELECT source_text FROM lines")] == ["Hello there."]
    conn.close()


def test_fingerprint_hit_window_saved_for_diagnostics(tmp_path: Path):
    """User 2026-10-26 (BL2 menu): rozpoznanie, którego "nie było" - zapis okna do odsłuchu."""
    import numpy as np
    import soundfile as sf
    from types import SimpleNamespace
    from runtime.sources.fingerprint import LiveMatcher
    matcher = LiveMatcher.__new__(LiveMatcher)
    matcher.save_hits_dir = tmp_path / C.DIAGNOSTIC_HITS_DIRNAME
    samples = np.full(C.FINGERPRINT_SAMPLE_RATE_HZ, .1, dtype=np.float32)
    matcher._save_hit(samples, SimpleNamespace(line_id=8443, votes=57, confidence=0.036))
    (saved,) = matcher.save_hits_dir.glob("*.wav")
    assert "linia8443_glosy57_pewnosc0.036" in saved.name
    assert sf.info(saved).samplerate == C.FINGERPRINT_SAMPLE_RATE_HZ
