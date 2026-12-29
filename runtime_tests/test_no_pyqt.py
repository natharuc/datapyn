"""The app has no PyQt6 since 1.4.1. A module that is missing only fails on the computer of the person."""

import ast
import symtable
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "source"
FILES = sorted(SOURCE.rglob("*.py"))
OURS = {"src", "datapyn_runtime"}
# The same that scripts/tauri/runtime.spec leaves out.
LEFT_OUT = {"PyQt6", "PyQt5", "PySide6", "PySide2", "qtawesome", "qt_material", "tkinter", "IPython"}


def _imports(path):
    """Every import of the file, also the ones inside functions, as (module, names)."""
    package = path.relative_to(SOURCE).parent.parts
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from ((alias.name, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[:len(package) - node.level + 1] if node.level else ()
            yield ".".join([*base, *filter(None, [node.module])]), [alias.name for alias in node.names]


def _file(module):
    path = SOURCE.joinpath(*module.split("."))
    return next((file for file in (path.with_suffix(".py"), path / "__init__.py") if file.is_file()), None)


def _has(module, name):
    """A module of the package, or something that its file defines."""
    if _file(f"{module}.{name}"):
        return True
    text = _file(module).read_text(encoding="utf-8")
    table = symtable.symtable(text, module, "exec")
    if name not in table.get_identifiers():
        return False
    symbol = table.lookup(name)
    return symbol.is_assigned() or symbol.is_imported() or symbol.is_namespace()


def test_nothing_asks_for_what_the_package_leaves_out():
    assert len(FILES) > 80
    asking = {path.name: module for path in FILES for module, _ in _imports(path) if module.split(".")[0] in LEFT_OUT}
    assert asking == {}


def test_every_module_that_the_app_imports_exists():
    missing = []
    for path in FILES:
        for module, names in _imports(path):
            if module.split(".")[0] not in OURS:
                continue
            if _file(module) is None:
                missing.append(f"{path.name}: {module}")
            else:
                missing += [f"{path.name}: {module}.{name}" for name in names if not _has(module, name)]
    assert missing == []
