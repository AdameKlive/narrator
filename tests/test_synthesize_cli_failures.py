"""CLI syntezy: jedna zła linia nie zatrzymuje całej gry (real crash 2026-10-13)."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio.synthesize import __main__ as cli


def test_failed_line_is_skipped_flagged_and_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    db = tmp_path / 'lines.db'
    conn = sqlite3.connect(db)
    conn.execute('CREATE TABLE lines (id INTEGER, translation TEXT, original_ms INTEGER, '
                 'audio_hash TEXT, duration_ms INTEGER, qa_flags TEXT)')
    conn.executemany('INSERT INTO lines VALUES (?,?,NULL,?,?,?)', [
        (1, 'Dobra linia.', None, None, None),
        (2, 'D) ▼▼', 'stary_hash', 900, json.dumps(['qa:length', 'synthesis_tempo_out_of_range'])),
        (3, 'Kolejna dobra.', None, None, None)])
    conn.commit()
    conn.close()

    def fake_line(conn, line_id, cache, backend, voice):
        if line_id == 2:
            raise ValueError('Audio jest nieme lub zbyt krótkie do pomiaru LUFS')
        return SimpleNamespace(path=f'{line_id}.opus', duration_ms=1000, cached=False)

    monkeypatch.setattr(cli, 'synthesize_line', fake_line)
    monkeypatch.setattr(cli, 'OmniVoiceBackend', lambda config: SimpleNamespace())
    with pytest.raises(SystemExit) as exit_info:
        cli.main(['--db', str(db), '--backend', 'omnivoice', '--voice', 'glos.wav'])
    assert exit_info.value.code == 1
    out = capsys.readouterr().out
    assert '1: 1.opus' in out and '3: 3.opus' in out  # linia po złej też przeszła
    assert '2: POMINIĘTO' in out and 'Bez audio: 1' in out
    row = sqlite3.connect(db).execute('SELECT audio_hash, duration_ms, qa_flags FROM lines WHERE id=2').fetchone()
    assert row[:2] == (None, None)  # stary hash z innego silnika nie może wskazywać na brak pliku
    assert json.loads(row[2]) == ['qa:length', 'synthesis_failed']
