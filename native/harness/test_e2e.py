"""Testuje wyłącznie własny EXE, prawdziwy pipe i mapowanie Runtime."""
from __future__ import annotations
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import closing

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from runtime.sources.engine_pipe import EnginePipeSource, WindowsNamedPipeListener
from shared.constants import PIPE_NAME_TEMPLATE

EXPECTED = ["4471", "9002", "4294967295", "event:/dialog/hello",
            'event:/dialog/quote"\\\n', "voice_001.wav", "voice_002.wav"]
TIMEOUT_S = 10
EXE = ROOT / "native/build/narrator_harness.exe"

class RecordingListener(WindowsNamedPipeListener):
    def __init__(self, name):
        super().__init__(name)
        self.lines = []
        self.connected = threading.Event()
    def open(self):
        # Sandbox ma restricted token: domyślny DACL pipe'a odmawia zapisu
        # nawet klientowi z tego samego konta. Tylko fixture: ACL sesji logowania.
        import win32api
        import win32pipe
        import win32security
        import pywintypes
        import ntsecuritycon
        from unittest.mock import patch
        token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
        try:
            groups = win32security.GetTokenInformation(token, win32security.TokenGroups)
            logon = next(sid for sid, flags in groups
                         if flags & win32security.SE_GROUP_LOGON_ID == win32security.SE_GROUP_LOGON_ID)
        finally:
            token.Close()
        acl = win32security.ACL()
        acl.AddAccessAllowedAce(win32security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, logon)
        descriptor = win32security.SECURITY_DESCRIPTOR()
        descriptor.SetSecurityDescriptorDacl(1, acl, 0)
        attributes = pywintypes.SECURITY_ATTRIBUTES()
        attributes.SECURITY_DESCRIPTOR = descriptor
        create = win32pipe.CreateNamedPipe
        def create_fixture(*args):
            return create(*args[:-1], attributes)
        with patch.object(win32pipe, "CreateNamedPipe", create_fixture):
            super().open()
            self.connected.set()
    def close(self):
        # Fixture budzi oczekujący ConnectNamedPipe przed zamknięciem przy awarii EXE.
        if not self.connected.is_set() and self._handle is not None:
            import win32file
            import pywintypes
            try:
                handle = win32file.CreateFile(self.pipe_name, win32file.GENERIC_WRITE, 0,
                                             None, win32file.OPEN_EXISTING, 0, None)
                win32file.CloseHandle(handle)
            except pywintypes.error:
                pass
        super().close()
    def read_line(self):
        line = super().read_line()
        if line is not None:
            self.lines.append(line)
        return line

def environment(game_id):
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("NARRATOR_"):
            del env[key]
    env.update(NARRATOR_GAME_ID=game_id, NARRATOR_WWISE_EXPORT="HarnessPostEvent")
    return env

def main():
    if sys.platform != "win32":
        raise SystemExit("Ten test wymaga Windows")
    with tempfile.TemporaryDirectory(prefix="narrator-native-") as directory:
        db = Path(directory) / "lines.db"
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript("CREATE TABLE lines(id INTEGER PRIMARY KEY, original_ms INTEGER, speaker TEXT);"
                               "CREATE TABLE engine_events(event_id TEXT PRIMARY KEY, line_id INTEGER);")
            conn.executemany("INSERT INTO lines VALUES (?, 1234, 'Harness')", [(i,) for i in range(1, 8)])
            conn.executemany("INSERT INTO engine_events VALUES (?, ?)", [(event, i) for i, event in enumerate(EXPECTED, 1)])
            conn.commit()
        game_id = "harness_" + uuid.uuid4().hex
        listener = RecordingListener(PIPE_NAME_TEMPLATE.format(game_id=game_id))
        # Potwierdzenie dotyczy naszego offline harnessu; prawdziwy skan pozostaje aktywny.
        source = EnginePipeSource(10, listener.pipe_name, True, db_path=str(db),
                                  game_path=EXE.parent, listener=listener)
        hits, errors = [], []
        def collect():
            try:
                for hit in source.events():
                    hits.append(hit)
            except BaseException as exc:
                errors.append(exc)
        source.start()
        reader = threading.Thread(target=collect, daemon=True)
        reader.start()
        process = subprocess.Popen([str(EXE)], cwd=EXE.parent, env=environment(game_id),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + TIMEOUT_S
            while len(hits) < len(EXPECTED) and not errors and time.monotonic() < deadline:
                if process.poll() is not None:
                    break
                time.sleep(0.02)
            # Dopiero po mapowaniu ostatniej linii kończymy odczyt Runtime.
            source.stop()
            reader.join(TIMEOUT_S)
            stdout, stderr = process.communicate("\n", timeout=TIMEOUT_S)
            assert process.returncode == 0, (process.returncode, stdout, stderr)
            assert not reader.is_alive() and not errors, errors
            assert [json.loads(line) for line in listener.lines] == [{"event_id": e} for e in EXPECTED], listener.lines
            assert [h.line_id for h in hits] == list(range(1, 8)), hits
            assert all(h.source == "engine_pipe" and h.original_duration_ms == 1234 and h.speaker == "Harness" for h in hits)
            print(stdout.strip())
            print("PASS: 7 JSON -> 7 EnginePipeSource LineHit, kolejność i metadane")
            for line in listener.lines:
                print(line)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=TIMEOUT_S)
            source.stop()
        # Brak Runtime nie może zmienić oryginalnych wywołań ani zawiesić procesu.
        process = subprocess.Popen([str(EXE)], cwd=EXE.parent,
                                   env=environment("absent_" + uuid.uuid4().hex),
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(0.5)
            stdout, stderr = process.communicate("\n", timeout=TIMEOUT_S)
            assert process.returncode == 0, (stdout, stderr)
            print("PASS: nieobecny serwer, oryginalne funkcje i zakończenie")
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate(timeout=TIMEOUT_S)

if __name__ == "__main__":
    main()
