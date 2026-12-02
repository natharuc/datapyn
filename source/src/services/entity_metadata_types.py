"""Normalize declared column types without inspecting application data."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def first_value(info: Mapping[str, Any], *keys: str) -> Any:
    """Select a supplied value, preserving zero and False from database catalogs."""
    for key in keys:
        value = info.get(key)
        if value is not None and not (isinstance(value, str) and value == ""):
            if isinstance(value, float) and math.isnan(value):
                continue
            return value
    return None


def int_or_none(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        try:
            return int(float(value))
        except (TypeError, ValueError, OverflowError):
            return None


def build_display_data_type(column_info: Mapping[str, Any], db_type: str) -> str:
    info = {str(key).lower(): value for key, value in column_info.items()}
    raw_type = str(first_value(info, "display_type", "full_data_type", "data_type", "type") or "").strip()
    if not raw_type or any(token in raw_type for token in ("(", "<", "[]")):
        return raw_type
    normalized_type = raw_type.lower()
    base_type = {"character varying": "varchar", "character": "char"}.get(normalized_type, normalized_type)
    if (db_type or "").lower() == "postgresql":
        udt_name = str(info.get("udt_name") or "").strip()
        if normalized_type == "array" and udt_name.startswith("_"):
            return f"{udt_name[1:]}[]"
        if normalized_type == "user-defined" and udt_name:
            return udt_name
    length = int_or_none(first_value(info, "character_maximum_length", "max_length", "character_length"))
    precision = int_or_none(first_value(info, "numeric_precision", "precision"))
    scale = int_or_none(first_value(info, "numeric_scale", "scale"))
    datetime_precision = int_or_none(info.get("datetime_precision"))
    if base_type in {"varchar", "nvarchar", "char", "nchar", "string", "varbinary", "binary"} and length is not None:
        return f"{base_type}({'max' if length < 0 else length})"
    if base_type in {"decimal", "numeric", "number"} and precision is not None:
        return f"{base_type}({precision})" if scale is None else f"{base_type}({precision},{scale})"
    if base_type in {"datetime2", "datetimeoffset", "time", "timestamp"} and datetime_precision is not None:
        return f"{base_type}({datetime_precision})"
    return base_type


def column_metadata(info: Mapping[str, Any], db_type: str) -> dict[str, Any]:
    """Keep catalog limits separate from any observed values in a result set."""
    info = {str(key).lower(): value for key, value in info.items()}
    data_type = str(first_value(info, "data_type", "type") or "")
    length = int_or_none(first_value(info, "character_maximum_length", "max_length", "character_length"))
    binary = any(token in data_type.lower() for token in ("binary", "blob", "bytea", "image"))
    result = {
        "name": str(first_value(info, "column_name", "name") or ""),
        "data_type": data_type,
        "display_type": build_display_data_type(info, db_type),
        "nullable": first_value(info, "is_nullable", "nullable"),
        "default": first_value(info, "column_default", "default_value", "default"),
        "ordinal_position": int_or_none(info.get("ordinal_position")) or 0,
        "character_maximum_length": length,
        "max_length_unit": ("bytes" if binary else "characters") if length is not None else None,
        "numeric_precision": int_or_none(first_value(info, "numeric_precision", "precision")),
        "numeric_precision_radix": int_or_none(info.get("numeric_precision_radix")),
        "numeric_scale": int_or_none(first_value(info, "numeric_scale", "scale")),
        "datetime_precision": int_or_none(info.get("datetime_precision")),
    }
    for key in ("identity", "is_identity", "computed", "autoincrement", "comment"):
        if key in info:
            result[key] = info[key]
    return result


def reflected_column_metadata(column: Mapping[str, Any], ordinal: int = 0) -> dict[str, Any]:
    """Convert a SQLAlchemy ReflectedColumn into the runtime's JSON contract."""
    reflected_type = column.get("type")
    precision = getattr(reflected_type, "precision", None)
    radix = first_value(column, "numeric_precision_radix")
    if radix is None:
        radix = getattr(reflected_type, "precision_radix", None)
    if precision is not None and radix is None:
        from sqlalchemy.sql.sqltypes import Float, Numeric
        # FLOAT precision is provider-specific (MySQL also has FLOAT(M,D));
        # only the catalog/dialect may identify its radix authoritatively.
        radix = 10 if isinstance(reflected_type, Numeric) and not isinstance(reflected_type, Float) else None
    info = {
        **column,
        "type": str(reflected_type or ""),
        "ordinal_position": ordinal,
        "character_maximum_length": getattr(reflected_type, "length", None),
        "numeric_precision": precision,
        "numeric_precision_radix": radix,
        "numeric_scale": getattr(reflected_type, "scale", None),
    }
    result = column_metadata(info, "")
    result.update({"type": info["type"], "dtype": info["type"]})
    # Some dialects return Decimal identity bounds; protocol serialization must
    # not depend on a custom JSON encoder or expose SQLAlchemy objects.
    for key in ("identity", "computed"):
        if isinstance(result.get(key), Mapping):
            result[key] = {
                name: value if value is None or isinstance(value, (str, bool, int, float)) else str(value)
                for name, value in result[key].items()
            }
    return result
