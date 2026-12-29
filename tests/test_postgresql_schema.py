"""In PostgreSQL the person changes the schema and stays in the same database."""

from __future__ import annotations

from unittest.mock import MagicMock, patch


def test_postgresql_change_database_keeps_real_database():
    from src.database.database_connector import DatabaseConnector

    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    connector.engine = MagicMock()
    connector.connection_params = {
        "database": "azdo_metrics",
        "postgresql_schema": "public",
    }

    conn_cm = MagicMock()
    conn = MagicMock()
    conn_cm.__enter__.return_value = conn
    conn_cm.__exit__.return_value = None
    connector.engine.connect.return_value = conn_cm

    assert connector.change_database("metrics") is True
    assert connector.connection_params["database"] == "azdo_metrics"
    assert connector.connection_params["postgresql_schema"] == "metrics"
    assert connector.get_current_schema() == "metrics"
    conn.execute.assert_called()
    executed = str(conn.execute.call_args[0][0])
    assert "search_path" in executed.lower()
    assert "metrics" in executed


def test_connect_connector_from_config_postgresql_uses_real_db_and_schema():
    from src.database.block_connector_pool import connect_connector_from_config

    connector = MagicMock()
    connector.is_connected.return_value = True
    config = {
        "db_type": "postgresql",
        "host": "localhost",
        "port": 5432,
        "database": "azdo_metrics",
        "username": "u",
        "password": "",
        "schema": "public",
    }

    with patch(
        "src.database.block_connector_pool.DatabaseConnector", return_value=connector
    ):
        connect_connector_from_config(
            config,
            database="metrics",  # must not become connect database
            database_context="metrics",
        )

    kwargs = connector.connect.call_args.kwargs
    assert kwargs["database"] == "azdo_metrics"
    assert kwargs["schema"] == "metrics"


def test_postgresql_change_database_ignores_real_database_name():
    from src.database.database_connector import DatabaseConnector

    connector = DatabaseConnector()
    connector.db_type = "postgresql"
    connector.engine = MagicMock()
    connector.connection_params = {
        "database": "azdo_metrics",
        "postgresql_schema": "public",
    }

    assert connector.change_database("azdo_metrics") is True
    assert connector.connection_params["postgresql_schema"] == "public"
    connector.engine.connect.assert_not_called()


def test_get_connector_switch_chip_value_postgresql_is_schema():
    from src.database.database_connector import get_connector_switch_chip_value

    connector = MagicMock()
    connector.db_type = "postgresql"
    connector.get_current_schema.return_value = "metrics"
    connector.get_current_database_context.return_value = "azdo_metrics"
    connector.get_current_database.return_value = "azdo_metrics"

    assert get_connector_switch_chip_value(connector) == "metrics"


def test_postgresql_search_path_sql_quotes_ident():
    from src.database.database_connector import DatabaseConnector

    assert DatabaseConnector._postgresql_search_path_sql("metrics") == 'SET search_path TO "metrics"'
    assert DatabaseConnector._postgresql_search_path_sql('a"b') == 'SET search_path TO "a""b"'


def test_postgresql_connection_string_includes_search_path():
    from src.database.database_connector import DatabaseConnector

    connector = DatabaseConnector()
    _url, connect_args = connector._build_connection_string(
        "postgresql",
        "localhost",
        5432,
        "azdo_metrics",
        "user",
        "pass",
        schema="metrics",
    )
    assert "search_path=metrics" in str(connect_args.get("options") or "")
