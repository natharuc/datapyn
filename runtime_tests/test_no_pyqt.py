"""The packaged app has no PyQt6. A module that asks for it only fails on the computer of the person."""

import ast
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "source"
# The same that scripts/tauri/runtime.spec leaves out.
LEFT_OUT = {"PyQt6", "PyQt5", "PySide6", "PySide2", "qtawesome", "qt_material", "tkinter", "IPython"}
# The app shares files with these, but only the old interface runs the lines that need PyQt6.
ONLY_THE_OLD_INTERFACE = {
    "src.core.parameter_settings", "src.services.copilot.mcp_server", "src.services.copilot.mcp_tools",
    "src.services.entity_metadata_worker", "src.services.pynia.acp.attachments", "src.services.pynia.acp.catalog",
    "src.services.pynia.acp.mcp_host"}


def _files():
    for path in SOURCE.rglob("*.py"):
        parts = path.relative_to(SOURCE).with_suffix("").parts
        yield ".".join(parts[:-1] if parts[-1] == "__init__" else parts), path


def _imports(module, path):
    """Every name that the file imports, also the ones inside functions."""
    package = module.split(".") if path.name == "__init__.py" else module.split(".")[:-1]
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    never_run = {node for block in ast.walk(tree) if isinstance(block, ast.If) and ast.unparse(block.test).endswith("TYPE_CHECKING")
                 for statement in block.body for node in ast.walk(statement)}
    for node in ast.walk(tree):
        if node in never_run:
            continue
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else []
            origin = ".".join([*base, *filter(None, [node.module])])
            yield origin
            yield from (f"{origin}.{alias.name}" for alias in node.names)


def test_nothing_that_the_app_runs_asks_for_pyqt():
    files = dict(_files())
    pending = [module for module in files if module.split(".")[0] == "datapyn_runtime"]
    assert len(pending) > 50
    reached, asking = set(pending), {}
    while pending:
        module = pending.pop()
        for name in _imports(module, files[module]):
            parts = name.split(".")
            if parts[0] in LEFT_OUT:
                asking.setdefault(module, name)
            # Importing a.b.c also runs a and a.b.
            for known in {".".join(parts[:size]) for size in range(1, len(parts) + 1)} & files.keys() - reached:
                reached.add(known)
                pending.append(known)
    assert "src.database.database_connector" in reached
    assert asking.keys() == ONLY_THE_OLD_INTERFACE, asking
