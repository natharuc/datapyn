"""Optional relational metadata reflected on the explorer's owning connection."""

from __future__ import annotations

import logging

from sqlalchemy.exc import SQLAlchemyError

from src.services.entity_metadata_types import reflected_column_metadata

from .entity_metadata_scope import optional_metadata_scope


logger = logging.getLogger(__name__)

_SECTIONS = {
    "primary_key": ("get_pk_constraint", None),
    "foreign_keys": ("get_foreign_keys", []),
    "unique_constraints": ("get_unique_constraints", []),
    "check_constraints": ("get_check_constraints", []),
}


def unavailable_sections(*, indexes=False):
    result = {}
    for section, (_, empty) in _SECTIONS.items():
        result[section] = [] if isinstance(empty, list) else None
        result[f"{section}_supported"] = False
    result.update({"comment": None, "comment_supported": False})
    if indexes:
        result.update({"indexes": [], "indexes_supported": False})
    return result


def _read(inspector, method, name, schema, recover=None):
    callback = getattr(inspector, method, None)
    if not callable(callback):
        return False, None
    try:
        return True, callback(name, schema=schema or None)
    except Exception as exc:
        # Reflection support varies across providers and user permissions.
        # A broken socket must still reach the normal connection error handler.
        if getattr(exc, "connection_invalidated", False):
            raise
        if recover is not None and isinstance(exc, SQLAlchemyError):
            recover()
        logger.debug("Optional entity metadata unavailable: %s (%s)", method, type(exc).__name__)
        return False, None


def reflect_entity_details(inspector, name, schema, *, indexes=False, columns=False, recover=None):
    """Read only catalog metadata; never query the relation's application rows."""
    result = unavailable_sections(indexes=indexes)
    for section, (method, _) in _SECTIONS.items():
        supported, value = _read(inspector, method, name, schema, recover)
        result[f"{section}_supported"] = supported
        if supported:
            result[section] = value
    supported, comment = _read(inspector, "get_table_comment", name, schema, recover)
    result.update({"comment_supported": supported, "comment": comment.get("text") if isinstance(comment, dict) else None})
    if indexes:
        supported, value = _read(inspector, "get_indexes", name, schema, recover)
        result.update({"indexes_supported": supported, "indexes": value or []})
    if columns:
        supported, value = _read(inspector, "get_columns", name, schema, recover)
        if supported:
            result["columns"] = [reflected_column_metadata(column, index) for index, column in enumerate(value or [], 1)]
    return result


def merge_column_details(columns, reflected):
    by_name = {column["name"]: column for column in reflected}
    for column in columns:
        details = by_name.get(column["name"], {})
        for key, value in details.items():
            if value is not None and (column.get(key) is None or key in {"identity", "computed", "autoincrement", "comment"}):
                column[key] = value


def add_entity_details(explorer, result, name, schema, *, indexes=False, columns=False):
    manual_postgres = explorer.db_type == "postgresql" and getattr(explorer.connector, "automatic_transactions", True) is False
    try:
        with explorer._inspector() as inspector:
            with optional_metadata_scope(inspector, enabled=manual_postgres) as recover:
                details = reflect_entity_details(inspector, name, schema, indexes=indexes, columns=columns, recover=recover)
    except Exception as exc:
        if getattr(exc, "connection_invalidated", False) or manual_postgres and isinstance(exc, SQLAlchemyError):
            raise
        logger.debug("Entity reflection unavailable (%s)", type(exc).__name__)
        details = unavailable_sections(indexes=indexes)
    reflected_columns = details.pop("columns", None)
    if reflected_columns is not None and (result.get("temporary") or not result.get("columns")):
        result["columns"] = reflected_columns
    else:
        merge_column_details(result.get("columns", []), reflected_columns or [])
    result.update(details)
