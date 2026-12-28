"""What agents asked for, kept on this computer for the person to review.

Several agents may write at the same time, each in its own process, so this is
a small SQLite file and not a text log.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3

FILE_NAME = "agent_activity.sqlite3"
KEEP = 500
MAX_SQL = 4_000
FIELDS = ("at", "channel", "client", "action", "connection", "sql", "row_count", "truncated", "duration_ms", "error")
_SECRET = r"(?:pass(?:word|wd|phrase)|pwd|senha|secret|token|(?:account|access|api|private)_?key)"
# PASSWORD = 'x', PASSWORD 'x', PASSWORD FOR ana = 'x', IDENTIFIED BY 'x', IDENTIFIED WITH plugin AS 'x', 'password' = 'x'.
_QUOTED_SECRET = re.compile(
    rf"(\b(?:\w*{_SECRET}\w*['\"`\]]?\s*(?:for\s+[^=;]+=|:?=|,)?"
    r"|identified\s+(?:with\s+\S+\s+)?(?:by|as)(?:\s+password)?)\s*N?)"
    r"('(?:[^'\\]|\\.|'')*'?|\"(?:[^\"\\]|\\.|\"\")*\"?|0x[0-9a-f]+)", re.IGNORECASE | re.DOTALL)
# The ones inside a text, such as 'host=x;password=y'.
_INNER_SECRET = re.compile(rf"(\b\w*{_SECRET}\s*=\s*)(?!N?['\"])[^\s;'\"]+", re.IGNORECASE)


def _open(folder):
    connection = sqlite3.connect(Path(folder) / FILE_NAME, timeout=2, isolation_level=None)
    connection.execute(
        "CREATE TABLE IF NOT EXISTS activity (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, channel TEXT, "
        "client TEXT, action TEXT, connection TEXT, sql TEXT, row_count INTEGER, truncated INTEGER, "
        "duration_ms INTEGER, error TEXT)")
    return connection


def without_secrets(text):
    return _INNER_SECRET.sub(r"\1***", _QUOTED_SECRET.sub(r"\1'***'", text))


def record(folder, **entry):
    values = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **entry}
    for field in ("sql", "error"):  # The error of a server may repeat a part of the statement.
        if values.get(field):
            values[field] = without_secrets(values[field][:2 * MAX_SQL])[:MAX_SQL]
    with closing(_open(folder)) as connection:
        cursor = connection.execute(
            f"INSERT INTO activity ({', '.join(FIELDS)}) VALUES ({', '.join('?' * len(FIELDS))})",
            [values.get(field) for field in FIELDS])
        connection.execute("DELETE FROM activity WHERE id <= ?", (cursor.lastrowid - KEEP,))


def recent(folder, limit=100):
    """The newest first. Nothing is created when no agent ever asked for anything."""
    if not (Path(folder) / FILE_NAME).is_file():
        return []
    with closing(_open(folder)) as connection:
        rows = connection.execute(
            f"SELECT id, {', '.join(FIELDS)} FROM activity ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), KEEP)),))
        entries = [dict(zip(("id", *FIELDS), row)) for row in rows]
    for entry in entries:
        entry["truncated"] = bool(entry["truncated"])
    return entries


def clear(folder):
    if (Path(folder) / FILE_NAME).is_file():
        with closing(_open(folder)) as connection:
            connection.execute("DELETE FROM activity")
            connection.execute("VACUUM")
