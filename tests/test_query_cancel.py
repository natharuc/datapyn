"""Tests for non-blocking SQL query cancellation."""

from unittest.mock import MagicMock, patch

import pytest

from src.database.database_connector import DatabaseConnector, OperationCancelled, QueryBusyError
from src.database.block_connector_pool import BlockConnectorPool


def test_request_cancel_sets_flag_only():
    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    connector._active_raw_conn = MagicMock()

    connector.request_cancel()

    assert connector._cancelled is True
    connector._active_raw_conn.cancel.assert_not_called()


def test_interrupt_query_calls_driver_not_flag():
    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    raw_conn = MagicMock()
    connector._active_raw_conn = raw_conn
    connector._cancelled = False

    connector.interrupt_query()

    raw_conn.cancel.assert_called_once()
    assert connector._cancelled is False


def test_cancel_query_sets_flag_and_interrupts():
    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    raw_conn = MagicMock()
    connector._active_raw_conn = raw_conn

    connector.cancel_query()

    assert connector._cancelled is True
    raw_conn.cancel.assert_called_once()


def test_query_busy_raises_when_lock_held():
    connector = DatabaseConnector()
    connector.engine = MagicMock()
    connector.db_type = "postgresql"
    connector._query_lock.acquire()

    try:
        with pytest.raises(QueryBusyError):
            connector.execute_query("SELECT 1")
    finally:
        connector._query_lock.release()


def test_generic_execute_sets_active_raw_conn_and_cursor():
    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    connector.engine = MagicMock()

    raw_conn = MagicMock()
    cursor = MagicMock()
    cursor.description = [("value",)]
    cursor.fetchmany.side_effect = [[(1,)], []]
    raw_conn.cursor.return_value = cursor
    connector.engine.raw_connection.return_value = raw_conn

    connector._execute_generic_query("SELECT 1")

    raw_conn.cursor.assert_called_once()
    raw_conn.close.assert_called_once()
    assert connector._active_raw_conn is None
    assert connector._active_cursor is None


def test_generic_execute_raises_operation_cancelled_when_flag_set():
    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    connector.engine = MagicMock()

    raw_conn = MagicMock()
    cursor = MagicMock()

    def _mark_cancelled(*_args, **_kwargs):
        connector._cancelled = True

    cursor.execute.side_effect = _mark_cancelled
    raw_conn.cursor.return_value = cursor
    connector.engine.raw_connection.return_value = raw_conn

    with pytest.raises(OperationCancelled):
        connector._execute_generic_query("SELECT 1")


def test_interrupt_query_postgresql_uses_active_raw_conn_cancel():
    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    raw_conn = MagicMock()
    connector._active_raw_conn = raw_conn

    connector.interrupt_query()

    raw_conn.cancel.assert_called_once()


def test_interrupt_query_mysql_kill_query_fallback():
    connector = DatabaseConnector()
    connector.db_type = "mysql"
    connector._active_mysql_thread_id = 42

    admin = MagicMock()
    admin_raw = MagicMock()
    admin_cursor = MagicMock()
    admin_raw.cursor.return_value = admin_cursor

    with patch.object(connector, "_spawn_admin_connection", return_value=(admin, admin_raw)):
        connector.interrupt_query()

    admin_cursor.execute.assert_called_once_with("KILL QUERY 42")
    admin_raw.close.assert_called_once()
    admin.disconnect.assert_called_once()


def test_interrupt_query_mysql_kill_access_denied_silent(caplog):
    connector = DatabaseConnector()
    connector.db_type = "mariadb"
    connector._active_mysql_thread_id = 7

    with patch.object(
        connector,
        "_spawn_admin_connection",
        side_effect=Exception("Access denied for user"),
    ):
        with caplog.at_level("DEBUG"):
            connector.interrupt_query()

    assert not any(record.levelname == "WARNING" for record in caplog.records)


def test_execute_query_rejects_abandoned_connection():
    connector = DatabaseConnector()
    connector.engine = MagicMock()
    connector._abandoned = True

    with pytest.raises(QueryBusyError, match="blocked after a query failed to cancel"):
        connector.execute_query("SELECT 1")


def test_force_disconnect_disposes_engine():
    connector = DatabaseConnector()
    engine = MagicMock()
    connector.engine = engine
    connector._abandoned = True

    connector.force_disconnect()

    engine.dispose.assert_called_once()
    assert connector.engine is None
    assert connector._abandoned is False


def test_block_connector_pool_does_not_reuse_abandoned_connector():
    pool = BlockConnectorPool()
    connector = MagicMock()
    connector.is_connected.return_value = True
    connector._abandoned = True
    pool.register("block-1", "", "conn-1", connector)

    assert pool.peek_connected("block-1", "", "conn-1") is None


def test_block_connector_pool_reconnects_after_abandoned_connector():
    pool = BlockConnectorPool()
    abandoned = MagicMock()
    abandoned.is_connected.return_value = True
    abandoned._abandoned = True
    replacement = MagicMock()
    replacement.is_connected.return_value = True
    pool.register("block-1", "", "conn-1", abandoned)

    with patch(
        "src.database.block_connector_pool.connect_connector_from_config",
        return_value=replacement,
    ) as connect:
        result = pool.get(
            "block-1",
            "",
            "conn-1",
            {"db_type": "sqlite", "host": "", "port": 0, "database": ""},
        )

    assert result is replacement
    connect.assert_called_once()


def test_fetch_rows_chunked_raises_on_cancel_and_drops_rows():
    from src.database.database_connector import fetch_rows_chunked

    cursor = MagicMock()
    cancelled = {"v": False}
    calls = {"n": 0}

    def fetchmany(_size):
        calls["n"] += 1
        if calls["n"] >= 3:
            cancelled["v"] = True
        return [(calls["n"],)] * 10

    cursor.fetchmany.side_effect = fetchmany

    with pytest.raises(OperationCancelled):
        fetch_rows_chunked(cursor, chunk_size=10, is_cancelled=lambda: cancelled["v"])


def test_cursor_to_dataframe_stops_mid_fetch_on_cancel():
    connector = DatabaseConnector()
    connector._cancelled = False
    cursor = MagicMock()
    cursor.description = [("id",)]
    calls = {"n": 0}

    def fetchmany(_size):
        calls["n"] += 1
        if calls["n"] >= 3:
            connector._cancelled = True
        return [(calls["n"],)] * 50

    cursor.fetchmany.side_effect = fetchmany

    with pytest.raises(OperationCancelled):
        connector._cursor_to_dataframe(cursor)


def test_mssql_dataframe_fetch_stops_on_cancel():
    connector = DatabaseConnector()
    connector.db_type = "sqlserver"
    connector.engine = MagicMock()
    connector.connection_params = {"database": ""}
    connector._sqlserver_supports_use = MagicMock(return_value=False)

    raw_conn = MagicMock()
    cursor = MagicMock()
    cursor.description = [("id",)]
    cursor.nextset.return_value = False
    calls = {"n": 0}

    def fetchmany(_size):
        calls["n"] += 1
        if calls["n"] >= 3:
            connector._cancelled = True
        return [(calls["n"],)] * 20

    cursor.fetchmany.side_effect = fetchmany
    raw_conn.cursor.return_value = cursor
    connector.engine.raw_connection.return_value = raw_conn

    with pytest.raises(OperationCancelled):
        connector._execute_mssql_batches(["SELECT * FROM venda"])
