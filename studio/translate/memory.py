"""Translation memory - identyczne zdanie źródłowe zawsze dostaje to samo
tłumaczenie (sekcja 6.3). Trwałość w tabeli `translation_memory` z M6.
"""
from __future__ import annotations

import sqlite3


def lookup(conn: sqlite3.Connection, normalized: str) -> str | None:
    row = conn.execute(
        "SELECT translation FROM translation_memory WHERE normalized=?", (normalized,)
    ).fetchone()
    return row[0] if row else None


def remember(conn: sqlite3.Connection, normalized: str, translation: str) -> None:
    conn.execute(
        "INSERT INTO translation_memory(normalized, translation) VALUES(?,?) "
        "ON CONFLICT(normalized) DO UPDATE SET translation=excluded.translation",
        (normalized, translation),
    )
