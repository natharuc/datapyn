"""Catalog, schema and database that a connection or a block points to."""

from __future__ import annotations

from dataclasses import dataclass

CATALOG_PREFIX = "CATALOG:"
SCHEMA_PREFIX = "SCHEMA:"


@dataclass(frozen=True)
class NamespaceContext:
    """Parsed execution context for a connection."""

    catalog: str = ""
    schema: str = ""
    database: str = ""
    catalog_only: bool = False
    schema_only: bool = False


def lookup_ci(mapping: dict | None, key: str, default=None):
    """Case-insensitive dict lookup preserving the original mapped value."""
    if not mapping:
        return default
    if key in mapping:
        return mapping[key]
    needle = str(key or "").lower()
    if not needle:
        return default
    for existing, value in mapping.items():
        if str(existing).lower() == needle:
            return value
    return default


def is_known_catalog(name: str, catalogs: list | None = None, catalog_schemas: dict | None = None) -> bool:
    needle = str(name or "").strip().lower()
    if not needle:
        return False
    for catalog in catalogs or []:
        if str(catalog).lower() == needle:
            return True
    for catalog in (catalog_schemas or {}):
        if str(catalog).lower() == needle:
            return True
    return False


def schemas_for_catalog(catalog_schemas: dict | None, catalog: str) -> list[str]:
    values = lookup_ci(catalog_schemas, catalog, []) or []
    result = []
    seen = set()
    for schema_name in values:
        text = str(schema_name or "").strip()
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        result.append(text)
    return result


def parse_context(
    db_type: str,
    value: str | None,
    *,
    current_catalog: str = "",
    current_schema: str = "",
    current_database: str = "",
) -> NamespaceContext:
    """Parse a block/OE/USE context string.

    Databricks accepts ``catalog.schema``, ``CATALOG:`` / ``SCHEMA:`` prefixes,
    or a bare name (treated as a catalog switch that keeps the current schema).
    Other engines keep a single database name.
    """
    raw = str(value or "").strip()
    engine = str(db_type or "").lower()
    current_catalog = str(current_catalog or "").strip()
    current_schema = str(current_schema or "").strip()
    current_database = str(current_database or "").strip()

    if engine != "databricks":
        return NamespaceContext(database=raw or current_database)

    if not raw:
        return NamespaceContext(
            catalog=current_catalog,
            schema=current_schema,
        )

    if raw.upper().startswith(CATALOG_PREFIX):
        catalog = raw[len(CATALOG_PREFIX):].strip()
        return NamespaceContext(
            catalog=catalog,
            schema=current_schema,
            catalog_only=True,
        )
    if raw.upper().startswith(SCHEMA_PREFIX):
        schema = raw[len(SCHEMA_PREFIX):].strip()
        return NamespaceContext(
            catalog=current_catalog,
            schema=schema,
            schema_only=True,
        )

    parts = [part.strip() for part in raw.split(".") if part.strip()]
    if len(parts) >= 2:
        return NamespaceContext(catalog=parts[0], schema=parts[1])
    return NamespaceContext(
        catalog=parts[0] if parts else current_catalog,
        schema=current_schema,
        catalog_only=True,
    )
