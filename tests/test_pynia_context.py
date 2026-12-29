"""What Pynia receives with a message: the block in focus and its tools."""

from src.services.pynia.focus_context import start_here_directive
from src.services.pynia.tools.definitions import pynia_tool_definitions


def test_start_here_directive_names_block():
    text = start_here_directive({"name": "home_ui", "language": "python", "lines": 400, "hints": []})
    assert "home_ui" in text
    assert "START HERE" in text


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
