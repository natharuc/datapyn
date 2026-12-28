"""The packaged app has no PyQt6, so its tests must not find it either."""

import os
import sys

import pytest

# These compare files with the ones that the old PyQt application writes.
WITH_THE_OLD_APPLICATION = {"test_configuration_compatibility", "test_configuration_defaults", "test_font_configuration_roundtrip",
                            "test_pyqt_global_transfer"}


@pytest.fixture(autouse=True)
def as_in_the_packaged_app(request, monkeypatch):
    if request.module.__name__ not in WITH_THE_OLD_APPLICATION:
        for name in ["PyQt6", *(name for name in sys.modules if name.startswith("PyQt6."))]:
            monkeypatch.setitem(sys.modules, name, None)
    workspace = os.environ.get("DATAPYN_WORKSPACE_PATH")
    yield
    # An agent chooses the workspace of its whole process.
    if workspace is None:
        os.environ.pop("DATAPYN_WORKSPACE_PATH", None)
    else:
        os.environ["DATAPYN_WORKSPACE_PATH"] = workspace
