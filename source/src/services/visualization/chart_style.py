"""Palettes of the charts."""

from __future__ import annotations


def chart_palettes() -> dict[str, list[str]]:
    return {
        "default": ["#5b8def", "#3ddc97", "#f6c343", "#f472b6", "#a78bfa", "#38bdf8", "#fb923c"],
        "categorical": ["#60a5fa", "#34d399", "#fbbf24", "#f87171", "#c084fc", "#22d3ee"],
        "teal": ["#2dd4bf", "#14b8a6", "#38bdf8", "#5b8def", "#818cf8", "#a5b4fc"],
        "warm": ["#fb923c", "#f59e0b", "#f472b6", "#ef4444", "#c026d3", "#a855f7"],
        "ocean": ["#0ea5e9", "#06b6d4", "#14b8a6", "#3b82f6", "#6366f1", "#8b5cf6"],
    }


def resolve_palette(config: dict, count: int, *, is_color_like) -> list[str]:
    custom = [
        color
        for color in config.get("custom_colors", []) or []
        if isinstance(color, str) and is_color_like(color)
    ]
    if custom:
        base = custom
    else:
        palettes = chart_palettes()
        key = str(config.get("palette", "default") or "default")
        base = palettes.get(key, palettes["default"])
    return [base[index % len(base)] for index in range(max(1, count))]
