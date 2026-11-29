"""Testy M8 (Python-side): skan anty-cheatu i protokół pipe'a źródeł B/C.

Kod natywny (proxy DLL C++, plugin BepInEx C#) NIE jest częścią tych testów -
patrz docs/M8_REPORT.md. To co tu jest testowane to strona Runtime (Python).
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

import pytest

from shared.db import connect
from shared.models import LineHit
from runtime.sources.engine_pipe import (
    AntiCheatDetectedError,
    EnginePipeSource,
    WindowsNamedPipeListener,
    scan_for_anticheat,
)


@pytest.fixture
def db(tmp_path: Path):
    conn = connect(tmp_path / "lines.db")
    yield conn
    conn.close()


def insert_line_with_event(conn, *, event_id: str, source_text: str,
                           original_ms: int | None = None, speaker: str | None = None) -> int:
    cursor = conn.execute(
        "INSERT INTO lines(source_text, normalized, original_ms, speaker) VALUES(?,?,?,?)",
        (source_text, source_text, original_ms, speaker),
    )
    assert cursor.lastrowid is not None
    line_id = cursor.lastrowid
    conn.execute("INSERT INTO engine_events(event_id, line_id) VALUES(?,?)", (event_id, line_id))
    conn.commit()
    return line_id


# --- scan_for_anticheat ---

def test_scan_for_anticheat_clean_dir_and_processes(tmp_path: Path):
    (tmp_path / "game.exe").write_bytes(b"")
    assert scan_for_anticheat(tmp_path, processes=["explorer.exe", "steam.exe"]) == []


def test_scan_for_anticheat_detects_marker_file(tmp_path: Path):
    (tmp_path / "BEService.exe").write_bytes(b"")
    found = scan_for_anticheat(tmp_path, processes=[])
    assert any("beservice.exe" in item.casefold() for item in found)


def test_scan_for_anticheat_detects_marker_file_case_insensitive(tmp_path: Path):
    (tmp_path / "easyanticheat_x64.DLL").write_bytes(b"")
    found = scan_for_anticheat(tmp_path, processes=[])
    assert found


def test_scan_for_anticheat_detects_running_process(tmp_path: Path):
    found = scan_for_anticheat(tmp_path, processes=["EasyAntiCheat_Launcher.exe"])
    assert any("proces" in item for item in found)


def test_scan_for_anticheat_ignores_files_beyond_depth(tmp_path: Path):
    deep = tmp_path
    for i in range(10):
        deep = deep / f"lvl{i}"
    deep.mkdir(parents=True)
    (deep / "BEService.exe").write_bytes(b"")
    assert scan_for_anticheat(tmp_path, processes=[]) == []


def test_scan_for_anticheat_missing_dir_only_checks_processes(tmp_path: Path):
    missing = tmp_path / "nope"
    found = scan_for_anticheat(missing, processes=["battleye.exe"])
    assert any("proces" in item for item in found)


# --- EnginePipeSource: reguły bezpieczeństwa ---

def test_start_blocked_without_offline_confirmation(tmp_path: Path):
    scan_calls = []
    source = EnginePipeSource(
        1, r"\\.\pipe\test", user_confirmed_offline=False,
        anticheat_scan=lambda: scan_calls.append(1) or [],
    )
    with pytest.raises(PermissionError):
        source.start()
    assert scan_calls == []  # gate offline jest PRZED skanem - taniej i pierwsze


def test_start_blocked_when_anticheat_detected(tmp_path: Path):
    source = EnginePipeSource(
        1, r"\\.\pipe\test", user_confirmed_offline=True,
        anticheat_scan=lambda: ["proces: BEService.exe"],
    )
    with pytest.raises(AntiCheatDetectedError):
        source.start()


def test_engine_pipe_source_has_no_bypass_parameter():
    import inspect
    signature = inspect.signature(EnginePipeSource.start)
    assert list(signature.parameters) == ["self"]  # nie da się przekazać "ignoruj anty-cheat"


# --- EnginePipeSource: pętla zdarzeń na atrapie listenera ---

class FakeListener:
    """Kolejka gotowych linii - bez prawdziwego pipe'a, do testów logiki."""

    def __init__(self, lines: list[str]) -> None:
        self.lines = list(lines)
        self.opened = False
        self.closed = False

    def open(self) -> None:
        self.opened = True

    def read_line(self) -> str | None:
        if self.closed:
            raise EOFError
        if not self.lines:
            return None
        return self.lines.pop(0)

    def close(self) -> None:
        self.closed = True


def test_engine_pipe_source_emits_hit_for_known_event(db, tmp_path: Path):
    line_id = insert_line_with_event(db, event_id="evt-1", source_text="Halt!",
                                     original_ms=1500, speaker="Guard")
    db.close()
    db_path = tmp_path / "lines.db"
    listener = FakeListener([json.dumps({"event_id": "evt-1"})])
    source = EnginePipeSource(1, r"\\.\pipe\test", user_confirmed_offline=True,
                              db_path=str(db_path), listener=listener,
                              anticheat_scan=lambda: [])
    source.start()
    hit = next(iter(source.events()))
    source.stop()

    assert isinstance(hit, LineHit)
    assert hit.line_id == line_id
    assert hit.source == "engine_pipe"
    assert hit.confidence == 1.0
    assert hit.original_duration_ms == 1500
    assert hit.speaker == "Guard"
    assert listener.opened and listener.closed


def test_engine_pipe_source_skips_unknown_event_id(db, tmp_path: Path):
    insert_line_with_event(db, event_id="evt-known", source_text="Znana kwestia")
    db.close()
    db_path = tmp_path / "lines.db"
    listener = FakeListener([
        json.dumps({"event_id": "evt-nieznane"}),
        json.dumps({"event_id": "evt-known"}),
    ])
    source = EnginePipeSource(1, r"\\.\pipe\test", user_confirmed_offline=True,
                              db_path=str(db_path), listener=listener, anticheat_scan=lambda: [])
    source.start()
    hits = []
    for hit in source.events():
        hits.append(hit)
        break
    source.stop()
    assert len(hits) == 1  # nieznane ID pominięte, nie wywaliło źródła


def test_engine_pipe_source_skips_malformed_json(db, tmp_path: Path):
    insert_line_with_event(db, event_id="evt-ok", source_text="Kwestia")
    db.close()
    db_path = tmp_path / "lines.db"
    listener = FakeListener(["{ to nie jest json", json.dumps({"event_id": "evt-ok"})])
    source = EnginePipeSource(1, r"\\.\pipe\test", user_confirmed_offline=True,
                              db_path=str(db_path), listener=listener, anticheat_scan=lambda: [])
    source.start()
    hit = next(iter(source.events()))
    source.stop()
    assert hit.line_id is not None


def test_engine_pipe_source_no_thread_before_start_returns_no_events(tmp_path: Path):
    source = EnginePipeSource(1, r"\\.\pipe\test", user_confirmed_offline=True,
                              anticheat_scan=lambda: [])
    assert list(source.events()) == []


# --- WindowsNamedPipeListener: PRAWDZIWY named pipe Windows, nie mock ---

def _write_pipe_client(pipe_name: str, payload: str, ready: threading.Event) -> None:
    import pywintypes
    import win32file

    ready.wait(timeout=5)
    for _ in range(50):
        try:
            handle = win32file.CreateFile(
                pipe_name, win32file.GENERIC_WRITE, 0, None,
                win32file.OPEN_EXISTING, 0, None,
            )
            break
        except pywintypes.error:
            time.sleep(0.05)
    else:
        raise RuntimeError("Klient testowy nie połączył się z pipe'em")
    try:
        win32file.WriteFile(handle, payload.encode("utf-8"))
    finally:
        win32file.CloseHandle(handle)


def test_real_windows_named_pipe_end_to_end(db, tmp_path: Path):
    line_id = insert_line_with_event(db, event_id="real-evt", source_text="Prawdziwy pipe",
                                     original_ms=900, speaker="NPC")
    db.close()
    db_path = tmp_path / "lines.db"

    pipe_name = rf"\\.\pipe\narrator-test-{uuid.uuid4().hex}"
    source = EnginePipeSource(1, pipe_name, user_confirmed_offline=True,
                              db_path=str(db_path),
                              listener=WindowsNamedPipeListener(pipe_name),
                              anticheat_scan=lambda: [])
    source.start()

    ready = threading.Event()
    ready.set()  # CreateNamedPipe już wykonane synchronicznie w start()->wątku; damy chwilę
    writer = threading.Thread(
        target=_write_pipe_client,
        args=(pipe_name, json.dumps({"event_id": "real-evt"}) + "\n", ready),
    )
    writer.start()
    writer.join(timeout=10)

    hit = next(iter(source.events()))
    source.stop()

    assert hit.line_id == line_id
    assert hit.speaker == "NPC"
