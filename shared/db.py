"""Schemat SQLite i migracje. Sekcja 7 briefu.

Każda gra ma swój lines.db wewnątrz voice packa (sekcja 6.5).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from shared.constants import DB_SCHEMA_VERSION

SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_meta (
    version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS lines (
    id            INTEGER PRIMARY KEY,
    source_text   TEXT NOT NULL,
    normalized    TEXT NOT NULL,
    translation   TEXT,
    speaker       TEXT,
    context_id    TEXT,
    kind          TEXT,                 -- dialog | ui | item | desc
    voice_ref     TEXT,                 -- oryginalny plik głosowy, jeśli istnieje
    original_ms   INTEGER,
    audio_hash    TEXT,
    duration_ms   INTEGER,
    qa_flags      TEXT,
    reviewed      INTEGER DEFAULT 0,
    translation_alt TEXT,  -- drugi wariant, tylko dla linii oflagowanych przez QA (sekcja 6.3)
    source_ref    TEXT,    -- klucz lokalizacyjny gry (RawLine.source_ref); jedyny stabilny
                            -- identyfikator dla linii BEZ audio (gry bez dubbingu, sekcja 6.1)
    start_ms      INTEGER  -- tryb wideo: początek kwestii w filmie (z napisów)
);

CREATE TABLE IF NOT EXISTS fingerprints (   -- źródło A
    hash      INTEGER NOT NULL,
    line_id   INTEGER NOT NULL,
    offset_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fp ON fingerprints(hash);

CREATE TABLE IF NOT EXISTS fingerprint_clips (
    voice_ref TEXT PRIMARY KEY,
    signature TEXT NOT NULL,
    line_id INTEGER NOT NULL REFERENCES lines(id)
);

CREATE TABLE IF NOT EXISTS engine_events (  -- źródła B i C
    event_id  TEXT PRIMARY KEY,
    line_id   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ngrams (         -- źródło D
    gram TEXT, line_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_ngram ON ngrams(gram);

CREATE TABLE IF NOT EXISTS translation_memory (   -- M6: identyczny tekst -> to samo tłumaczenie
    normalized  TEXT PRIMARY KEY,
    translation TEXT NOT NULL
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    """Otwiera (lub tworzy) bazę linii i stosuje schemat, jeśli pusty."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    # CREATE TABLE IF NOT EXISTS nie dokłada kolumn do juz istniejacej tabeli
    # (znany pulapka projektu, patrz project_sqlite_plugin_pulapki) - dogrywka
    # dla baz z przed wprowadzenia translation_alt. ALTER TABLE ADD COLUMN nie
    # wspiera IF NOT EXISTS (w odroznieniu od CREATE TABLE/INDEX) - stad try/except.
    for column_sql in ("ALTER TABLE lines ADD COLUMN translation_alt TEXT",
                       "ALTER TABLE lines ADD COLUMN source_ref TEXT",
                       "ALTER TABLE lines ADD COLUMN start_ms INTEGER"):
        try:
            conn.execute(column_sql)
        except sqlite3.OperationalError as exc:
            if "duplicate column name" not in str(exc):
                raise
    row = conn.execute("SELECT version FROM schema_meta").fetchone()
    if row is None:
        conn.execute("INSERT INTO schema_meta (version) VALUES (?)", (DB_SCHEMA_VERSION,))
        conn.commit()


def current_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT version FROM schema_meta").fetchone()
    return row[0] if row else 0


# Miejsce na przyszłe migracje: funkcja migrate(conn) wybierająca kroki
# wg current_version() -> DB_SCHEMA_VERSION, gdy schemat się zmieni po M0.
