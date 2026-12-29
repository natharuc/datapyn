"""Opens a DatabaseConnector from the saved settings of a connection."""

from __future__ import annotations

import logging
from typing import Optional

from src.database.database_connector import DatabaseConnector

logger = logging.getLogger(__name__)


def connect_connector_from_config(
    config: dict,
    *,
    password: str = "",
    database: Optional[str] = None,
    database_context: Optional[str] = None,
) -> DatabaseConnector:
    connector = DatabaseConnector()
    db_type = str(config.get("db_type", "")).lower()
    initial_db = database or config.get("database", "")
    # PostgreSQL: chip/context is schema (search_path); always connect to the real DB.
    if db_type == "postgresql":
        initial_db = config.get("database", "") or initial_db
    initial_schema = config.get("schema") or config.get("databricks_schema") or ""
    if db_type == "postgresql":
        initial_schema = database_context or initial_schema or "public"
    try:
        connector.connect(
            db_type=config["db_type"],
            host=config["host"],
            port=config["port"],
            database=initial_db,
            username=config.get("username", ""),
            password=password or config.get("password", ""),
            use_windows_auth=config.get("use_windows_auth", False),
            sqlserver_auth_mode=config.get("sqlserver_auth_mode", ""),
            trust_server_certificate=config.get("trust_server_certificate", False),
            http_path=config.get("http_path", ""),
            schema=initial_schema,
        )
    except Exception as exc:
        logger.warning(
            "Connector connect failed (%s on %s): %s",
            initial_db,
            config.get("host", ""),
            exc,
        )
        try:
            connector.disconnect()
        except Exception:
            pass
        return connector

    target_context = database_context
    if (
        not target_context
        and database
        and database != config.get("database", "")
        and db_type not in ("databricks", "postgresql")
    ):
        target_context = database
    if target_context and connector.is_connected():
        try:
            connector.change_database(target_context)
        except Exception as exc:
            logger.warning("Failed to set block database context %s: %s", target_context, exc)
    return connector
