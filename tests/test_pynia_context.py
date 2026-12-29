"""What Pynia receives with a message: the block in focus, the attached references and its tools."""

from src.services.pynia.focus_context import attached_references_directive, start_here_directive
from src.services.pynia.tools.definitions import pynia_tool_definitions


def test_start_here_directive_names_block():
    text = start_here_directive({"name": "home_ui", "language": "python", "lines": 400, "hints": []})
    assert "home_ui" in text
    assert "START HERE" in text


def test_attached_references_directive_prioritizes_refs():
    text = attached_references_directive([
        {"ok": True, "type": "block", "name": "gecon", "language": "sql", "lines": 94},
        {"ok": False, "type": "block", "reference": "#block9", "error": "Block not found."},
        {"ok": True, "type": "tab", "title": "GECON x SUN.dpw"},
    ])
    assert "gecon" in text
    assert "GECON x SUN.dpw" in text
    assert "highest priority" in text
    assert "#block9" not in text

    assert attached_references_directive([]) == ""
    assert attached_references_directive(None) == ""
    assert attached_references_directive([{"ok": False, "type": "block"}]) == ""


def test_consolidated_tools():
    names = [t["name"] for t in pynia_tool_definitions()]
    assert names == [
        "datapyn_snapshot",
        "datapyn_inspect",
        "datapyn_query",
        "datapyn_run",
        "datapyn_edit",
        "datapyn_blocks",
        "datapyn_database",
        "datapyn_chart",
        "datapyn_notify",
    ]
