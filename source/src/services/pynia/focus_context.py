"""
Focused block context for Pynia — the block the user was editing when they sent chat.
"""

from __future__ import annotations

from typing import Any, Dict, Optional


def attached_references_directive(refs) -> str:
    """Directive for #block/#tab references the user typed in the chat.

    Explicit attachments outrank the focused block as the target.
    """
    if not refs:
        return ""
    labels = []
    for ref in refs:
        if not isinstance(ref, dict) or not ref.get("ok"):
            continue
        if ref.get("type") == "block":
            labels.append(
                f"block `{ref.get('name', '?')}` "
                f"({ref.get('language', '?')}, {ref.get('lines', 0)} lines)"
            )
        elif ref.get("type") == "tab":
            labels.append(f"tab `{ref.get('title', '?')}`")
    if not labels:
        return ""
    return (
        "**USER ATTACHMENTS (highest priority)**: the user explicitly referenced "
        + ", ".join(labels)
        + ". Their full content is in `active_references` in the context JSON — "
        "treat them as the primary targets, above the focused block, and do not "
        "re-inspect them."
    )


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
