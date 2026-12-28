"""Read one query in a read-only session, no further than the caller asks.

The app itself reads whole results into a DataFrame. An agent usually wants a
few rows of a table that may have millions, so here the server sends the rows
in parts and the statement ends in a rollback.
"""

from __future__ import annotations

from contextlib import contextmanager
import re
import threading

from .agent_access import text
from .database import SQLiteConnector

_RETURNS_ROWS = re.compile(r"[\s(]*(?:SELECT|WITH|VALUES|TABLE)\b", re.IGNORECASE)
_MYSQL = frozenset({"mysql", "mariadb"})
# The caller stops the query at its own limit. The one in the server is for when
# this process is closed before that.
_SERVER_MARGIN = 5


class WriteRefusedError(RuntimeError):
    """The query calls something that writes, such as a function, and the server did not let it."""
    code = "read_only_sql"


class RowReader:
    def __init__(self, cursor):
        self.cursor = cursor
        self.complete = False

    def fetch(self, size):
        """Up to this many rows. None are left when there are fewer."""
        if self.complete:
            return []
        rows = self.cursor.fetchmany(size)
        self.complete = len(rows) < size
        return rows

    @property
    def columns(self):
        """PostgreSQL only knows them after the first fetch."""
        return [str(column[0]) for column in self.cursor.description or ()]


def interrupt(connector):
    """Stop what is running, from any thread. Document databases stop at their own time limit."""
    if isinstance(connector, SQLiteConnector):
        connector.connection.interrupt()
    elif callable(getattr(connector, "cancel_query", None)):
        connector.cancel_query()


def _limit_mysql_time(cursor, seconds):
    # The two servers name the same limit differently, and old ones have none.
    for statement in (f"SET SESSION MAX_EXECUTION_TIME = {seconds * 1000}",
                      f"SET SESSION max_statement_time = {seconds}"):
        try:
            cursor.execute(statement)
            return
        except Exception as error:
            if not error.args or error.args[0] != 1193:  # Unknown system variable.
                raise


def _start_mysql(cursor):
    try:
        cursor.execute("START TRANSACTION READ ONLY")
    except Exception as error:
        if not error.args or error.args[0] != 1064:  # Servers before MySQL 5.6 reject the syntax.
            raise
        cursor.execute("START TRANSACTION")


def _open(connector, raw, cursor, sql, seconds):
    physical = getattr(raw, "driver_connection", raw)
    if connector.db_type == "postgresql":
        cursor.execute("SET TRANSACTION READ ONLY")
        # The check of the query relies on this standard way to read strings.
        cursor.execute("SET LOCAL standard_conforming_strings = on")
        if seconds:
            cursor.execute(f"SET LOCAL statement_timeout = {(seconds + _SERVER_MARGIN) * 1000}")
        if _RETURNS_ROWS.match(sql):
            cursor = physical.cursor(name="datapyn_agent")
    elif connector.db_type in _MYSQL:
        from pymysql.cursors import SSCursor
        if seconds:
            _limit_mysql_time(cursor, seconds + _SERVER_MARGIN)
        _start_mysql(cursor)
        cursor = physical.cursor(SSCursor)
    if connector.db_type == "sqlserver":
        connector._execute_sqlserver_cursor(cursor, sql, [])
    else:
        connector._query_submitted = True
        cursor.execute(sql)
    return cursor


def _refused_a_write(connector, error):
    return getattr(error, "pgcode", None) == "25006" or connector.db_type in _MYSQL and error.args[:1] == (1792,)


def _finish(connector, raw, reader):
    """End the statement without downloading the rows nobody asked for."""
    downloads_rest = connector.db_type in _MYSQL or connector.engine.dialect.driver == "datapyn_tds"
    if reader.complete or not downloads_rest:
        reader.cursor.close()
        return
    raw.invalidate()
    result = getattr(reader.cursor, "_result", None)
    if result is not None:
        # PyMySQL would still try to read the rest from the closed socket.
        result.unbuffered_active = False


@contextmanager
def read_only_cursor(connector, sql, seconds=None, save=False):
    """Give a RowReader for a statement already accepted by agent_sql.

    With save, keep what a read-only session still lets a query do, such as the
    notice that a function of PostgreSQL sends.
    """
    if isinstance(connector, SQLiteConnector):
        connector.connection.execute("PRAGMA query_only = ON")
        cursor = connector.connection.execute(sql)
        try:
            yield RowReader(cursor)
        finally:
            cursor.close()
            connector.connection.rollback()
        return

    if not connector._query_lock.acquire(blocking=False):
        from src.database.database_connector import QueryBusyError
        raise QueryBusyError("A query is still running on this connection")
    raw = cursor = reader = None
    try:
        connector._query_owner = threading.get_ident()
        connector._query_submitted = False
        connector.validate_connection_for_execution()
        raw, cursor = connector._begin_cancellable_raw_query()
        reader = RowReader(_open(connector, raw, cursor, sql, seconds))
        yield reader
        if save:
            opened, reader = reader, None
            _finish(connector, raw, opened)
            if raw.is_valid:
                connector._commit_automatic(raw)
    except Exception as error:
        connector._raise_if_connection_lost(error)
        if _refused_a_write(connector, error):
            raise WriteRefusedError(text(
                "Esta consulta altera dados, e aqui só se lê. Para rodar, use execute.",
                "This query changes data, and this only reads. To run it, use execute.")) from error
        raise
    finally:
        try:
            if reader is not None:
                try:
                    _finish(connector, raw, reader)
                except Exception:
                    # A broken session goes away; its own error is already on the way.
                    raw.invalidate()
        finally:
            # The pool rolls the transaction back as it takes the session.
            connector._end_cancellable_raw_query(raw, cursor)
            connector._query_owner = None
            connector._query_lock.release()
