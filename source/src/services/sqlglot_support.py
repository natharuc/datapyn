"""Limits and quiet logs for everything that reads SQL with sqlglot."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Iterator

# Large scripts: a full sqlglot parse of thousands of T-SQL statements takes too
# long to follow the typing. The limits are low on purpose, because a migration
# of about 2,000 lines of IF/INSERT is already slow.
LARGE_SQL_LINE_LIMIT = 2000
LARGE_SQL_CHAR_LIMIT = 150_000


def sql_document_line_count(code: str) -> int:
    """Return 1-based line count without allocating a full split list when empty."""
    text = code or ""
    if not text:
        return 0
    return text.count("\n") + 1


def is_large_sql_document(code: str) -> bool:
    """True when the full sqlglot analysis should be skipped."""
    text = code or ""
    if len(text) >= LARGE_SQL_CHAR_LIMIT:
        return True
    return sql_document_line_count(text) >= LARGE_SQL_LINE_LIMIT


@contextmanager
def _silence_sqlglot_warnings() -> Iterator[None]:
    """Raise sqlglot logger level so unsupported-syntax WARNINGs do not flood I/O."""
    sqlglot_logger = logging.getLogger("sqlglot")
    previous = sqlglot_logger.level
    sqlglot_logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        sqlglot_logger.setLevel(previous)
