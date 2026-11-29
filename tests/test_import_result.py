"""Testy mostu extract -> lines.db (studio/extract/import_result.py)."""
from __future__ import annotations

from pathlib import Path

from shared.db import connect
from shared.models import LineKind, RawLine, RawVoiceClip
from studio.extract.__main__ import ExtractionResult
from studio.extract.import_result import import_result


def write_result(path: Path, *, lines=None, links=None, unmatched=None) -> None:
    result = ExtractionResult(
        extractor="unreal3", lines=lines or [], clips=[],
        links=links or [], unmatched_clips=unmatched or [],
    )
    path.write_text(result.model_dump_json(), encoding="utf-8")


def test_import_inserts_linked_lines(tmp_path: Path):
    clip = RawVoiceClip(path=tmp_path / "a.ogg", line_ref="a", duration_ms=1200)
    line = RawLine(text="Halt!", speaker="Guard", context_id="ctx", kind=LineKind.DIALOG)
    result_path = tmp_path / "result.json"
    write_result(result_path, links=[(line, clip)])

    db_path = tmp_path / "lines.db"
    counts = import_result(result_path, db_path)
    assert counts["inserted"] == 1

    conn = connect(db_path)
    row = conn.execute(
        "SELECT source_text, speaker, context_id, kind, original_ms, voice_ref FROM lines"
    ).fetchone()
    assert row == ("Halt!", "Guard", "ctx", "dialog", 1200, str((tmp_path / "a.ogg").resolve()))
    conn.close()


def test_import_updates_existing_line_by_voice_ref(tmp_path: Path):
    clip = RawVoiceClip(path=tmp_path / "a.ogg", line_ref="a", duration_ms=1200)
    line = RawLine(text="Old text")
    result_path = tmp_path / "result.json"
    write_result(result_path, links=[(line, clip)])
    db_path = tmp_path / "lines.db"
    import_result(result_path, db_path)

    write_result(result_path, links=[(RawLine(text="New text"), clip)])
    counts = import_result(result_path, db_path)
    assert counts["updated"] == 1 and counts["inserted"] == 0

    conn = connect(db_path)
    rows = conn.execute("SELECT source_text FROM lines").fetchall()
    assert rows == [("New text",)]  # nie duplikat - ta sama voice_ref
    conn.close()


def test_import_unmatched_clips_get_empty_text(tmp_path: Path):
    clip = RawVoiceClip(path=tmp_path / "b.ogg", line_ref="b", duration_ms=500)
    result_path = tmp_path / "result.json"
    write_result(result_path, unmatched=[clip])
    db_path = tmp_path / "lines.db"
    counts = import_result(result_path, db_path)
    assert counts["unmatched"] == 1

    conn = connect(db_path)
    row = conn.execute("SELECT source_text, voice_ref, original_ms FROM lines").fetchone()
    assert row == ("", str((tmp_path / "b.ogg").resolve()), 500)
    conn.close()


def test_import_is_idempotent_for_reruns(tmp_path: Path):
    clip = RawVoiceClip(path=tmp_path / "a.ogg", line_ref="a", duration_ms=1000)
    line = RawLine(text="Same")
    result_path = tmp_path / "result.json"
    write_result(result_path, links=[(line, clip)])
    db_path = tmp_path / "lines.db"
    import_result(result_path, db_path)
    import_result(result_path, db_path)

    conn = connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM lines").fetchone()[0] == 1
    conn.close()


def test_import_inserts_text_only_lines_without_audio(tmp_path: Path):
    # Gra bez dubbingu (--text-only) - result.links jest pusty, ale lines
    # ma pełną treść. Znaleziony bug 2026-09-09: były po cichu gubione.
    line = RawLine(text="Continue", context_id="UI/en", source_ref="123")
    result_path = tmp_path / "result.json"
    write_result(result_path, lines=[line])
    db_path = tmp_path / "lines.db"
    counts = import_result(result_path, db_path)
    assert counts == {"inserted": 0, "updated": 0, "unmatched": 0, "text_only": 1}

    conn = connect(db_path)
    row = conn.execute("SELECT source_text, context_id, source_ref, voice_ref FROM lines").fetchone()
    assert row == ("Continue", "UI/en", "123", None)
    conn.close()


def test_import_text_only_line_updates_by_source_ref_not_duplicated(tmp_path: Path):
    result_path = tmp_path / "result.json"
    db_path = tmp_path / "lines.db"
    write_result(result_path, lines=[RawLine(text="Old", context_id="UI/en", source_ref="7")])
    import_result(result_path, db_path)

    write_result(result_path, lines=[RawLine(text="New", context_id="UI/en", source_ref="7")])
    counts = import_result(result_path, db_path)
    assert counts["text_only"] == 0 and counts["updated"] == 1

    conn = connect(db_path)
    rows = conn.execute("SELECT source_text FROM lines").fetchall()
    assert rows == [("New",)]  # nie duplikat - ten sam source_ref
    conn.close()


def test_import_does_not_duplicate_line_already_covered_by_links(tmp_path: Path):
    # result.lines zawiera WSZYSTKIE wyekstrahowane linie, także te już
    # obsłużone w result.links (z audio) - nie mogą się zdublować.
    clip = RawVoiceClip(path=tmp_path / "a.ogg", line_ref="a", duration_ms=1000)
    line = RawLine(text="Halt!", context_id="ctx")
    result_path = tmp_path / "result.json"
    write_result(result_path, lines=[line], links=[(line, clip)])
    db_path = tmp_path / "lines.db"
    counts = import_result(result_path, db_path)
    assert counts["inserted"] == 1 and counts["text_only"] == 0

    conn = connect(db_path)
    assert conn.execute("SELECT COUNT(*) FROM lines").fetchone()[0] == 1
    conn.close()


def test_import_audio_attaches_to_existing_text_only_row(tmp_path: Path):
    """Real bug 2026-10-19 (Hellraiser): najpierw ekstrakcja samego tekstu, potem
    z audio - nagranie ma trafić do istniejącego wiersza, nie tworzyć duplikatu."""
    line = RawLine(text="Ahh, a wise question.", context_id="ST_VO_Mission01",
                   kind=LineKind.DIALOG, source_ref="ST_VO_Mission01/VX_Kv1I_Marlowe")
    result_path, db_path = tmp_path / "result.json", tmp_path / "lines.db"
    write_result(result_path, lines=[line])
    import_result(result_path, db_path)
    clip = RawVoiceClip(path=tmp_path / "VX_Kv1I_Marlowe.wav", line_ref="VX_Kv1I_Marlowe", duration_ms=1731)
    write_result(result_path, lines=[line], links=[(line, clip)])
    counts = import_result(result_path, db_path)
    assert counts["inserted"] == 0 and counts["updated"] == 1
    conn = connect(db_path)
    rows = conn.execute("SELECT source_ref, voice_ref, original_ms FROM lines").fetchall()
    conn.close()
    assert rows == [("ST_VO_Mission01/VX_Kv1I_Marlowe", str(clip.path.resolve()), 1731)]


def test_import_game_translation_fills_only_empty(tmp_path: Path):
    # Spolszczenie z gry (RawLine.translation) wypełnia puste pole, ale nie nadpisuje
    # tłumaczenia, które już jest (LLM/ręczne) - ani przy kwestii z nagraniem, ani bez.
    clip = RawVoiceClip(path=tmp_path / "a.wav", line_ref="a")
    voiced = RawLine(text="Hello", source_ref="a", context_id="f/a", translation="Cześć")
    text_only = RawLine(text="Bye", source_ref="b", context_id="f/b", translation="Pa")
    result_path, db_path = tmp_path / "result.json", tmp_path / "lines.db"
    write_result(result_path, lines=[voiced, text_only], links=[(voiced, clip)])
    import_result(result_path, db_path)
    conn = connect(db_path)
    assert dict(conn.execute("SELECT source_ref, translation FROM lines")) == {"a": "Cześć", "b": "Pa"}
    conn.execute("UPDATE lines SET translation='Witaj'")
    conn.commit()
    import_result(result_path, db_path)
    assert dict(conn.execute("SELECT source_ref, translation FROM lines")) == {"a": "Witaj", "b": "Witaj"}
    conn.close()
