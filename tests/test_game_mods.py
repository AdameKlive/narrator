"""Mody gier (user 2026-10-28: "zacznij od ue"): mod UE4SS/PythonSDK wysyła nazwę zdarzenia
dialogu, Narrator dopasowuje ją do kwestii paczki bez ręcznego mapowania w Studio."""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

from runtime.sources.engine_pipe import EnginePipeEvent, EnginePipeSource, LineResolver, WindowsNamedPipeListener
from shared import constants as C
from shared.db import connect


def make_db(path: Path, rows: list[tuple]) -> None:
    conn = connect(path)
    for ref, text, *kind in rows:
        conn.execute("INSERT INTO lines(source_text, normalized, source_ref, speaker, kind) VALUES(?,?,?,?,?)",
                     (text, text, ref, "NPC", kind[0] if kind else "dialog"))
    conn.commit()
    conn.close()


def resolve(path: Path, event_id: str, text: str | None = None, via: str | None = None) -> int | None:
    conn = sqlite3.connect(path)
    try:
        row = LineResolver(conn).resolve(EnginePipeEvent(event_id=event_id, text=text, via=via))
    finally:
        conn.close()
    return None if row is None else row[0]


def test_resolver_matches_key_tail_and_text(tmp_path: Path) -> None:
    db = tmp_path / "lines.db"
    make_db(db, [
        ("ST_VO_Mission05/VX_Mission05_01Pavillion_BrunoBetaHalfHealth_5305_Keller", "I might turn you into a statue."),
        ("Anemone_VO_ECHO_Assault_00100_HECTOR", "Now that Hyperion's gone..."),
        ("ST_A/VX_Same", "First"), ("ST_B/VX_Same", "Second"),  # ten sam człon w dwóch tabelach
        (None, "Hello there, vault hunter."), (None, "Duplicate"), (None, "duplicate!"),
    ])
    assert resolve(db, "Anemone_VO_ECHO_Assault_00100_HECTOR") == 2  # dokładny klucz (BL2)
    assert resolve(db, "VX_Mission05_01Pavillion_BrunoBetaHalfHealth_5305_Keller") == 1  # nazwa assetu (UE5)
    assert resolve(db, "Dialog.Anemone_VO_ECHO_Assault_00100_HECTOR") == 2  # pakiet UE3 przed nazwą
    assert resolve(db, "ST_A/VX_Same") == 3 and resolve(db, "VX_Same") is None  # niejednoznaczny człon
    assert resolve(db, "Subtitle_42", text="hello there vault hunter") == 5  # napis bez klucza
    assert resolve(db, "x", text="Duplicate") == 6  # ten sam tekst = ta sama kwestia
    assert resolve(db, "Footstep_Concrete") is None


@pytest.mark.skipif(sys.platform != "win32", reason="named pipe Windows")
def test_mod_source_reconnects_after_game_restart(tmp_path: Path) -> None:
    """Prawdziwy pipe: gra (klient) łączy się, rozłącza (restart gry) i łączy ponownie."""
    import win32file
    db = tmp_path / "lines.db"
    make_db(db, [("Anemone_VO_ECHO_Diary_00100_CAPTAIN_FLYNT", "Dear diary.")])
    pipe = rf"\\.\pipe\narrator-test-{uuid.uuid4().hex}"
    source = EnginePipeSource(C.MOD_SOURCE_PRIORITY, pipe, user_confirmed_offline=True, db_path=str(db),
                              listener=WindowsNamedPipeListener(pipe), anticheat_scan=lambda: [], reconnect=True)
    source.start()
    hits = []
    reader = threading.Thread(target=lambda: hits.extend(h for _, h in zip(range(2), source.events())))
    reader.start()

    def game_session(payload: dict) -> None:
        for _ in range(100):
            try:
                handle = win32file.CreateFile(pipe, win32file.GENERIC_WRITE, 0, None, win32file.OPEN_EXISTING, 0, None)
                break
            except Exception:
                time.sleep(0.05)
        else:
            raise RuntimeError("brak pipe'a")
        win32file.WriteFile(handle, (json.dumps(payload) + "\n").encode("utf-8"))
        time.sleep(0.2)
        win32file.CloseHandle(handle)

    try:
        game_session({"event_id": "Footstep"})  # nieznane - pominięte
        game_session({"event_id": "Pkg.Anemone_VO_ECHO_Diary_00100_CAPTAIN_FLYNT", "via": "Dialog:Play"})
        game_session({"event_id": "Anemone_VO_ECHO_Diary_00100_CAPTAIN_FLYNT"})
        reader.join(10)
    finally:
        source.stop()
    assert [hit.line_id for hit in hits] == [1, 1] and all(h.source == "engine_pipe" for h in hits)


def test_playback_mod_source_requires_game_dir_and_offline(monkeypatch, tmp_path: Path) -> None:
    from runtime import playback
    monkeypatch.setattr(sys, "argv", ["playback", str(tmp_path), "--game-process", "x.exe", "--source", "mod"])
    with pytest.raises(SystemExit):
        playback.main()


def test_mod_files_use_the_runtime_pipe_name() -> None:
    pipe = C.PIPE_NAME_TEMPLATE.format(game_id=C.MOD_PIPE_GAME_ID)
    root = Path(__file__).resolve().parent.parent / "mods"
    lua = (root / "ue4ss" / "NarratorHook" / "Scripts" / "main.lua").read_text(encoding="utf-8")
    python = (root / "bl2_sdk" / "narrator_hook" / "__init__.py").read_text(encoding="utf-8")
    assert f"[[{pipe}]]" in lua and f'r"{pipe}"' in python
    compile(python, "narrator_hook", "exec")  # składnia (sam unrealsdk istnieje tylko w grze)


def test_find_target_and_install_for_both_engines(tmp_path: Path) -> None:
    from studio.mods_install import find_target, install
    bl2 = tmp_path / "Borderlands 2"
    (bl2 / "Binaries" / "Win32").mkdir(parents=True)
    (bl2 / "Binaries" / "Win32" / "Borderlands2.exe").write_bytes(b"")
    target = find_target(bl2)
    assert target.loader == "PythonSDK" and not target.loader_installed
    with pytest.raises(FileNotFoundError):
        install(target)
    (bl2 / "sdk_mods").mkdir()
    assert (install(find_target(bl2)) / "__init__.py").is_file()

    ue5 = tmp_path / "Hellraiser Revival"
    win64 = ue5 / "Hellraiser" / "Binaries" / "Win64"
    (win64 / "ue4ss").mkdir(parents=True)
    (win64 / "Hellraiser-Win64-Shipping.exe").write_bytes(b"")
    (win64 / "ue4ss" / "UE4SS.dll").write_bytes(b"")
    installed = install(find_target(ue5))
    assert installed == win64 / "ue4ss" / "Mods" / "NarratorHook"
    assert (installed / "Scripts" / "main.lua").is_file() and (installed / "enabled.txt").is_file()
    assert find_target(tmp_path / "nieznana") is None


def test_bl2_mod_is_pure_ascii() -> None:
    """Real bug 2026-11-04: menedzer modow SDK czyta __init__.py w cp1250, polski znak w UTF-8
    wywrocil start calego SDK - zaden mod sie nie wczytal, a gra ruszyla bez bledu."""
    path = Path(__file__).resolve().parent.parent / "mods" / "bl2_sdk" / "narrator_hook" / "__init__.py"
    assert path.read_bytes().isascii()


def test_resolver_reads_dialogue_and_notes_but_not_interface(tmp_path: Path) -> None:
    """User 2026-11-06: "naciśnij W aby chodzić", całe inventory i odgłosy w lektorze."""
    db = tmp_path / "lines.db"
    note = "Upon the hill stands a wych elm, and beneath it the founders sleep."
    make_db(db, [
        ("ST_VO_Generic/VX_Yes_Aidan", "Yes."),
        ("ST_VO_Generic/VX_Pain_Aidan", "[painful groan]"),
        ("Tutorials.Tooltip/Move", "Press W to walk", "ui"),
        ("Item.Description/Item_Key.Description", "A rusty key that opens something in the old cellar.", "desc"),
        ("LoreInfo/LoreWychElm.Description", f"<Highlight>The Elm</>\r\n{note}", "desc"),
        ("ST_UI_ArtLoc/flawed", "OUR FORM IS FLAWED", "ui"),
    ])
    widget = "/Script/UMG.TextBlock:SetText@TextBlock /Engine/Transient.W_Inventory_C.Name"
    subtitles = "/Script/UMG.RichTextBlock:SetText@RichTextBlock /Game/UI.W_Subtitle_C.Text"
    assert resolve(db, "Press W to walk", text="Press W to walk") is None
    assert resolve(db, "x", text="A rusty key that opens something in the old cellar.", via=widget) is None
    assert resolve(db, "x", text="[painful groan]") is None
    assert resolve(db, "x", text="Yes.", via=widget) is None  # przycisk, nie kwestia
    assert resolve(db, "x", text="Yes.", via=subtitles) == 1
    assert resolve(db, "x", text=f"<Highlight>The Elm</>\n{note}", via=widget) == 5  # notatka
    assert resolve(db, "x", text="OUR FORM IS FLAWED", via="/Script/Project.UIAPI:ShowArtTextSubtitle") == 6


def test_ocr_notes_mode_joins_screen_lines_and_ignores_interface(tmp_path: Path) -> None:
    """User 2026-11-06: kartka z tekstem przez OCR obok moda. RapidOCR daje blok na wiersz."""
    import numpy as np
    from runtime.sources.ocr import OcrSource, ScreenRegion
    from studio.ocr_index.build_index import build_index
    db = tmp_path / "lines.db"
    note = "Upon the hill stands a wych elm and beneath it the founders sleep without any dreams"
    make_db(db, [("LoreInfo/Elm.Description", note, "desc"),
                 ("ST_UI_Common/inventory", "Open your inventory and pick the rusty key", "ui")])
    conn = connect(db)
    conn.execute("UPDATE lines SET normalized=lower(source_text)")
    conn.commit()
    conn.close()
    build_index(db)
    pages = [["Open your inventory and pick the rusty key"],
             ["Upon the hill stands a wych elm", "and beneath it the founders", "sleep without any dreams"]]

    class Capture:
        def __init__(self) -> None:
            self.frame = 0

        def grab(self):
            self.frame += 1
            value = 0 if self.frame <= C.OCR_STABILITY_FRAMES + 2 else 255
            return np.full((32, 32, 3), value, dtype=np.uint8)

        def close(self) -> None:
            pass

    class Engine:
        def recognize(self, processed):
            page = pages[0] if processed.mean() < 128 else pages[1]
            return [(text, 0.99, (0, i, 10, i + 1)) for i, text in enumerate(page)]

    source = OcrSource(1, str(db), ScreenRegion(x=0, y=0, width=32, height=32), capture=Capture(), engine=Engine(),
                       notes_only=True)
    source.start()
    try:
        hit = next(iter(source.events()))
    finally:
        source.stop()
    assert hit.line_id == 1
