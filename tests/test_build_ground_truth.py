"""Testy tools/build_ground_truth.py - dopasowanie transkrypcji Whisper do lines.db."""
from __future__ import annotations

import json
from pathlib import Path

from shared.db import connect
from tools.build_ground_truth import build


def insert_line(conn, *, source_text: str) -> int:
    cursor = conn.execute(
        "INSERT INTO lines(source_text, normalized) VALUES(?,?)", (source_text, source_text)
    )
    conn.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def write_transcript(path: Path, segments: list[dict]) -> None:
    path.write_text(json.dumps(segments), encoding="utf-8")


def test_build_matches_close_transcript_to_line(tmp_path: Path):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    line_id = insert_line(conn, source_text="Watch out behind you, bandit incoming!")
    conn.close()

    transcript = tmp_path / "t.json"
    write_transcript(transcript, [
        {"start": 1.0, "end": 3.5, "text": "Watch out behind you bandit incoming"},
    ])

    confident, uncertain = build(transcript, db_path, threshold=70.0)
    assert len(confident) == 1
    assert confident[0].line_id == line_id
    assert confident[0].start_s == 1.0 and confident[0].end_s == 3.5
    assert uncertain == []


def test_build_sends_weak_match_to_review_not_ground_truth(tmp_path: Path):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    insert_line(conn, source_text="A completely unrelated sentence about spaceships")
    conn.close()

    transcript = tmp_path / "t.json"
    write_transcript(transcript, [{"start": 0.0, "end": 2.0, "text": "Hello there general"}])

    confident, uncertain = build(transcript, db_path, threshold=70.0)
    assert confident == []
    assert len(uncertain) == 1
    assert uncertain[0]["text"] == "Hello there general"


def test_build_skips_segments_when_db_has_no_text_lines(tmp_path: Path):
    db_path = tmp_path / "lines.db"
    connect(db_path).close()  # pusta baza, bez żadnych linii
    transcript = tmp_path / "t.json"
    write_transcript(transcript, [{"start": 0.0, "end": 1.0, "text": "Anything"}])

    confident, uncertain = build(transcript, db_path, threshold=70.0)
    assert confident == [] and uncertain == []


def test_build_ignores_empty_text_lines(tmp_path: Path):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    insert_line(conn, source_text="")  # klip bez potwierdzonego tekstu (M4 unmatched)
    conn.close()
    transcript = tmp_path / "t.json"
    write_transcript(transcript, [{"start": 0.0, "end": 1.0, "text": "Some spoken words"}])

    confident, uncertain = build(transcript, db_path, threshold=70.0)
    assert confident == [] and uncertain == []


def test_main_writes_both_output_files(tmp_path: Path, monkeypatch, capsys):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    insert_line(conn, source_text="Exact matching phrase here")
    conn.close()
    transcript = tmp_path / "t.json"
    write_transcript(transcript, [{"start": 0.0, "end": 1.0, "text": "Exact matching phrase here"}])

    output = tmp_path / "gt.json"
    review = tmp_path / "review.json"
    monkeypatch.setattr(
        "sys.argv",
        ["build_ground_truth.py", str(transcript), "--db", str(db_path),
         "--output", str(output), "--review-output", str(review)],
    )
    from tools.build_ground_truth import main
    main()
    assert output.is_file() and review.is_file()
    assert json.loads(output.read_text(encoding="utf-8"))[0]["start_s"] == 0.0


def test_same_words_do_not_select_arbitrary_audio_take(tmp_path: Path) -> None:
    db_path = tmp_path / 'lines.db'
    conn = connect(db_path)
    first = insert_line(conn, source_text='Just tell me if you need anything.')
    second = insert_line(conn, source_text='Just tell me if you need anything.')
    conn.close()
    transcript = tmp_path / 't.json'
    write_transcript(transcript, [{'start': 1, 'end': 30, 'text': 'Just tell me if you need anything.'}])
    confident, uncertain = build(transcript, db_path, threshold=70)
    assert confident == []
    assert uncertain[0]['reason'] == 'ambiguous_audio_variant'
    assert uncertain[0]['candidate_line_ids'] == [first, second]
