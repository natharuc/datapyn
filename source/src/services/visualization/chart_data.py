"""Colors, labels and limits of the charts."""

from __future__ import annotations

from typing import Any

from .chart_style import resolve_palette


def valid_chart_color(value: Any, fallback: str = "") -> str:
    color = str(value or "").strip()
    if not color:
        return fallback
    try:
        from matplotlib.colors import is_color_like

        return color if is_color_like(color) else fallback
    except Exception:
        return color if color.startswith("#") else fallback


def chart_color(config: dict, key: str, fallback: str) -> str:
    return valid_chart_color(config.get(key, ""), fallback)


def safe_chart_label(value: Any) -> str:
    text = str(value)
    text = "".join(char if char.isprintable() else " " for char in text).strip()
    if len(text) > 36:
        text = text[:33] + "..."
    return text or " "


def chart_max_points(config: dict) -> int:
    chart_type = str(config.get("type", "bar") or "bar")
    if chart_type == "pie":
        return 24
    if chart_type in {"line", "scatter", "area"}:
        return 500
    return 120


def chart_palette(config: dict, count: int) -> list[str]:
    try:
        from matplotlib.colors import is_color_like
    except Exception:
        is_color_like = lambda color: isinstance(color, str) and bool(str(color).strip())

    return resolve_palette(config, count, is_color_like=is_color_like)
