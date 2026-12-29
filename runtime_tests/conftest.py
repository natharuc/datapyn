"""An agent chooses the language and the workspace of its whole process. No choice reaches the next test."""

import os

import pytest

from datapyn_runtime import agent_access


@pytest.fixture(autouse=True)
def the_choices_of_an_agent_end_with_the_test(monkeypatch):
    monkeypatch.setattr(agent_access, "_locale", agent_access._locale)
    workspace = os.environ.get("DATAPYN_WORKSPACE_PATH")
    yield
    if workspace is None:
        os.environ.pop("DATAPYN_WORKSPACE_PATH", None)
    else:
        os.environ["DATAPYN_WORKSPACE_PATH"] = workspace
