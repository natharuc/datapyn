"""Big scripts skip the full analysis, and sqlglot stays quiet about the rest."""

import logging
import time

import sqlglot

from src.services.sql_autocomplete_service import SqlAutoCompleteService
from src.services.sqlglot_support import LARGE_SQL_LINE_LIMIT, _silence_sqlglot_warnings, is_large_sql_document

BLOCK = "IF NOT EXISTS (SELECT 1 FROM T WHERE ID = {i})\nBEGIN\n    INSERT INTO T (ID) VALUES ({i});\nEND\n"


def test_is_large_sql_document_by_lines():
    # LARGE_SQL_LINE_LIMIT lines => count("\n")+1 >= limit
    big = "SELECT 1;\n" * LARGE_SQL_LINE_LIMIT
    assert is_large_sql_document(big)
    assert not is_large_sql_document("SELECT 1;\n" * 600)


def test_get_completions_large_script_is_fast():
    sql = "".join(BLOCK.format(i=i) for i in range(LARGE_SQL_LINE_LIMIT // 2 + 50))
    assert is_large_sql_document(sql)

    service = SqlAutoCompleteService()
    lines = sql.split("\n")
    t0 = time.perf_counter()
    completions = service.get_completions(sql, len(lines) - 1, len(lines[-1]))
    elapsed = time.perf_counter() - t0
    assert isinstance(completions, list)
    assert elapsed < 1.0


def test_sqlglot_does_not_flood_the_logs(caplog):
    """T-SQL IF/BEGIN makes sqlglot warn about each statement."""
    sql = "".join(BLOCK.format(i=i) for i in range(20))
    with caplog.at_level(logging.WARNING, logger="sqlglot"):
        with _silence_sqlglot_warnings():
            sqlglot.parse(sql, dialect="tsql")
        assert caplog.records == []
        sqlglot.parse(sql, dialect="tsql")
        assert caplog.records
