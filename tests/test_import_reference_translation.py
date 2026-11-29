"""tools/import_reference_translation.py: wsadzić gotowe (np. fanowskie)
tłumaczenie do lines.db bez puszczania modelu - patrz moduł po co."""
from __future__ import annotations

from pathlib import Path

import pytest

from shared.db import connect
from tools.import_reference_translation import import_translations


@pytest.fixture
def db(tmp_path: Path):
    conn = connect(tmp_path / "lines.db")
    yield conn
    conn.close()


def insert_line(conn, *, text: str, original_ms: int | None = None) -> int:
    cursor = conn.execute(
        "INSERT INTO lines(source_text, normalized, original_ms) VALUES(?,?,?)",
        (text, text, original_ms),
    )
    conn.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def test_import_writes_translation_for_matching_id(db):
    line_id = insert_line(db, text="Hello there")
    imported, missing, skipped = import_translations(
        db, [{"line_id": line_id, "pl_reference": "Witaj"}],
        id_field="line_id", text_field="pl_reference", overwrite=False,
    )
    assert (imported, missing, skipped) == (1, 0, 0)
    row = db.execute("SELECT translation, reviewed FROM lines WHERE id=?", (line_id,)).fetchone()
    assert row == ("Witaj", 0)


def test_import_skips_missing_line_id(db):
    imported, missing, skipped = import_translations(
        db, [{"line_id": 9999, "pl_reference": "Witaj"}],
        id_field="line_id", text_field="pl_reference", overwrite=False,
    )
    assert (imported, missing, skipped) == (0, 1, 0)


def test_import_does_not_overwrite_existing_translation_by_default(db):
    line_id = insert_line(db, text="Hi")
    db.execute("UPDATE lines SET translation=? WHERE id=?", ("Ręczne tłumaczenie", line_id))
    db.commit()

    imported, missing, skipped = import_translations(
        db, [{"line_id": line_id, "pl_reference": "Fanowskie"}],
        id_field="line_id", text_field="pl_reference", overwrite=False,
    )
    assert (imported, missing, skipped) == (0, 0, 1)
    assert db.execute("SELECT translation FROM lines WHERE id=?", (line_id,)).fetchone()[0] == "Ręczne tłumaczenie"


def test_import_overwrite_replaces_existing_translation(db):
    line_id = insert_line(db, text="Hi")
    db.execute("UPDATE lines SET translation=? WHERE id=?", ("Stare", line_id))
    db.commit()

    imported, missing, skipped = import_translations(
        db, [{"line_id": line_id, "pl_reference": "Nowe"}],
        id_field="line_id", text_field="pl_reference", overwrite=True,
    )
    assert (imported, missing, skipped) == (1, 0, 0)
    assert db.execute("SELECT translation FROM lines WHERE id=?", (line_id,)).fetchone()[0] == "Nowe"


def test_import_skips_empty_reference_text(db):
    line_id = insert_line(db, text="Hi")
    imported, missing, skipped = import_translations(
        db, [{"line_id": line_id, "pl_reference": "   "}],
        id_field="line_id", text_field="pl_reference", overwrite=False,
    )
    assert imported == 0
    assert db.execute("SELECT translation FROM lines WHERE id=?", (line_id,)).fetchone()[0] is None


def test_import_flags_placeholder_loss_same_as_pipeline(db):
    line_id = insert_line(db, text="You got {ITEM}")
    imported, _, _ = import_translations(
        db, [{"line_id": line_id, "pl_reference": "Dostałeś przedmiot"}],  # gubi {ITEM}
        id_field="line_id", text_field="pl_reference", overwrite=False,
    )
    assert imported == 1
    qa_flags = db.execute("SELECT qa_flags FROM lines WHERE id=?", (line_id,)).fetchone()[0]
    assert qa_flags is not None
