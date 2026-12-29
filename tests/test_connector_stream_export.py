"""Tests for DatabaseConnector.stream_query_to_files."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from src.database.database_connector import DatabaseConnector
from src.database.query_stream_exporter import StreamExportResult


class TestStreamQueryToFiles:
    def test_delegates_to_stream_generic_for_postgresql(self, tmp_path):
        connector = DatabaseConnector()
        connector.engine = MagicMock()
        connector.db_type = "postgresql"
        expected = StreamExportResult(
            files=[tmp_path / "out.csv"],
            row_counts=[5],
            columns_per_file=[["id"]],
        )
        with patch.object(connector, "_stream_query_unlocked", return_value=expected) as mock_stream:
            result = connector.stream_query_to_files(
                "SELECT 1",
                base_path=tmp_path / "out.csv",
                export_format="csv",
            )

        assert result is expected
        mock_stream.assert_called_once()

    def test_raises_when_not_connected(self):
        connector = DatabaseConnector()
        connector.engine = None
        with pytest.raises(ConnectionError):
            connector.stream_query_to_files(
                "SELECT 1",
                base_path=Path("out.csv"),
                export_format="csv",
            )
