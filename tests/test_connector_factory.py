"""A connector opened from the saved settings of a connection."""

from unittest.mock import MagicMock, patch

from src.database.connector_factory import connect_connector_from_config


def test_connect_connector_from_config_applies_database_context():
    connector = MagicMock()
    connector.is_connected.return_value = True
    config = {
        "db_type": "sqlserver",
        "host": "localhost",
        "port": 1433,
        "database": "master",
        "username": "u",
        "password": "",
    }

    with patch("src.database.connector_factory.DatabaseConnector", return_value=connector):
        connect_connector_from_config(config, database_context="other_db")

    connector.connect.assert_called_once()
    connector.change_database.assert_called_once_with("other_db")
