"""
Focused block context for Pynia — the block the user was editing when they sent chat.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


def start_here_directive(focus: Optional[Dict[str, Any]]) -> str:
    if not focus:
        return (
            "**START HERE**: No block had editor focus. Ask which block to use or use "
            "`datapyn_snapshot` action=blocks once."
        )
    name = focus.get("name", "")
    lang = focus.get("language", "")
    lines = focus.get("lines", 0)
    hints = ", ".join(focus.get("hints") or []) or "none"
    return (
        f"**START HERE**: The user was focused on block `{name}` ({lang}, {lines} lines, hints: {hints}). "
        f"Treat `{name}` as the primary target. Its code and `structure_summary` are in "
        f"`focused_block_detail` below — do not call `datapyn_inspect` or `datapyn_snapshot` on `{name}`. "
        f"For edits or logic changes, use `datapyn_edit` on `{name}` immediately (one tool round)."
    )
