import sqlite3

from shared.constants import DB_SCHEMA_VERSION
from shared.db import connect, current_version


def test_connect_creates_schema(tmp_path):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    assert {"lines", "fingerprints", "engine_events", "ngrams", "schema_meta"} <= tables
    assert current_version(conn) == DB_SCHEMA_VERSION
    conn.close()


def test_connect_is_idempotent(tmp_path):
    db_path = tmp_path / "lines.db"
    connect(db_path).close()
    conn = connect(db_path)  # nie powinno rzucić przy ponownym otwarciu
    assert current_version(conn) == DB_SCHEMA_VERSION
    conn.close()


def test_lines_table_accepts_row(tmp_path):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    conn.execute(
        "INSERT INTO lines (source_text, normalized, kind) VALUES (?, ?, ?)",
        ("Watch out!", "watch out", "dialog"),
    )
    conn.commit()
    row = conn.execute("SELECT source_text, kind FROM lines").fetchone()
    assert row == ("Watch out!", "dialog")
    conn.close()


def test_fingerprints_index_exists(tmp_path):
    db_path = tmp_path / "lines.db"
    conn = connect(db_path)
    indexes = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        ).fetchall()
    }
    assert "idx_fp" in indexes
    assert "idx_ngram" in indexes
    conn.close()
