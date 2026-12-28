"""Settings, MCP: access, activity and the command in the terminal."""

import json
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

from datapyn_runtime import agent_activity, agent_command
from datapyn_runtime.agent_access import FILE_NAME, read_access
from datapyn_runtime.agent_settings import METHODS, dispatch


class Registry:
    """A PATH that belongs to the test, never the one of this computer."""
    HKEY_CURRENT_USER, KEY_SET_VALUE, REG_SZ, REG_EXPAND_SZ, REG_BINARY = "HKCU", 2, 1, 2, 3

    def __init__(self, value=None, kind=2):
        self.values = {} if value is None else {"Path": (value, kind)}

    def OpenKey(self, root, name, *access):
        assert (root, name) == ("HKCU", "Environment")
        return self

    def __enter__(self):
        return self

    def __exit__(self, *failure):
        return False

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name]

    def SetValueEx(self, key, name, reserved, kind, value):
        self.values[name] = value, kind


@pytest.fixture
def windows(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows compares paths its own way")

    def start(value=None, kind=2, program=r"C:\Apps\DataPyn Tauri\bin\datapyn.exe"):
        registry, announced = Registry(value, kind), []
        monkeypatch.setitem(sys.modules, "winreg", registry)
        monkeypatch.setattr(agent_command, "_announce", lambda: announced.append(True))
        monkeypatch.setenv("DATAPYN_CLI_COMMAND", json.dumps([program]))
        return registry, announced
    return start


@pytest.fixture
def unix(monkeypatch, tmp_path):
    monkeypatch.setattr(agent_command, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(agent_command.Path, "home", lambda: tmp_path)
    monkeypatch.setenv("DATAPYN_CLI_COMMAND", json.dumps([sys.executable, "-c", "import sys; print(sys.argv[1:])"]))
    return tmp_path / ".local" / "bin" / "datapyn"


def test_the_screen_reads_and_saves_what_agents_may_do(tmp_path, monkeypatch):
    monkeypatch.delenv("DATAPYN_CLI_COMMAND", raising=False)
    first = dispatch("agents.settings.get", {}, tmp_path)
    assert first == {"enabled": False, "connections": [], "max_rows": 5_000_000, "timeout_seconds": 600, "command": None,
                     "limits": {"max_rows": {"min": 1, "max": 5_000_000}, "timeout_seconds": {"min": 1, "max": 86_400}}}
    assert not (tmp_path / FILE_NAME).exists()
    saved = dispatch("agents.settings.set", {"enabled": True, "connections": ["a", "b", "a"], "locale": "en-US", "other": 1}, tmp_path)
    assert saved["enabled"] is True and saved["connections"] == ["a", "b"] and saved["locale"] == "en-US" and "other" not in saved
    dispatch("agents.settings.set", {"max_rows": 5}, tmp_path)
    assert read_access(tmp_path) == {"enabled": True, "connections": ["a", "b"], "max_rows": 5, "timeout_seconds": 600, "locale": "en-US"}
    with pytest.raises(ValueError):
        dispatch("agents.settings.set", {"max_rows": 0}, tmp_path)
    assert read_access(tmp_path)["max_rows"] == 5


def test_a_damaged_file_shows_access_off_and_can_be_repaired(tmp_path):
    (tmp_path / FILE_NAME).write_text('{"enabled": true, "connections": 3}', encoding="utf-8")
    shown = dispatch("agents.settings.get", {}, tmp_path)
    assert shown["enabled"] is False and shown["connections"] == [] and shown["max_rows"] == 5_000_000
    assert dispatch("agents.settings.set", {"connections": ["a"]}, tmp_path)["enabled"] is False
    assert read_access(tmp_path)["connections"] == ["a"]


def test_the_language_of_the_app_is_no_choice_about_access(tmp_path):
    settings = tmp_path / FILE_NAME
    assert dispatch("agents.settings.set", {"locale": "en-US"}, tmp_path)["enabled"] is False
    assert not settings.exists()
    settings.write_text("{", encoding="utf-8")
    dispatch("agents.settings.set", {"locale": "en-US"}, tmp_path)
    assert settings.read_text(encoding="utf-8") == "{"
    dispatch("agents.settings.set", {"enabled": True, "connections": ["a"]}, tmp_path)
    dispatch("agents.settings.set", {"locale": "en-US"}, tmp_path)
    assert read_access(tmp_path) == {"enabled": True, "connections": ["a"], "max_rows": 5_000_000, "timeout_seconds": 600, "locale": "en-US"}


def test_the_activity_is_shown_and_cleared(tmp_path):
    assert dispatch("agents.activity.list", {}, tmp_path) == {"entries": []}
    for index in range(60):
        agent_activity.record(tmp_path, channel="cli", action="query", sql=f"SELECT {index}")
    entries = dispatch("agents.activity.list", {}, tmp_path)["entries"]
    assert len(entries) == 50 and entries[0]["sql"] == "SELECT 59"
    assert len(dispatch("agents.activity.list", {"limit": 3}, tmp_path)["entries"]) == 3
    assert dispatch("agents.activity.clear", {}, tmp_path) == {"entries": []}
    assert dispatch("agents.activity.list", {}, tmp_path) == {"entries": []}


@pytest.mark.parametrize("path, after", [
    (None, r"C:\Apps\DataPyn Tauri\bin"),
    ("", r"C:\Apps\DataPyn Tauri\bin"),
    (r"%USERPROFILE%\bin;C:\Outro;", r"%USERPROFILE%\bin;C:\Outro;C:\Apps\DataPyn Tauri\bin")])
def test_windows_gets_one_entry_in_the_path_of_the_user(windows, path, after):
    registry, announced = windows(path)
    assert agent_command.status()["in_terminal"] is False
    for _ in range(2):
        assert agent_command.install()["in_terminal"] is True
    assert registry.values["Path"] == (after, registry.REG_EXPAND_SZ) and announced == [True]
    for _ in range(2):
        assert agent_command.remove()["in_terminal"] is False
    assert registry.values["Path"][0] == (path or "").rstrip(";") and announced == [True, True]


def test_windows_recognizes_the_entry_in_other_spellings(windows, monkeypatch):
    monkeypatch.setenv("APPS_DO_TESTE", r"C:\Apps")
    registry, announced = windows(r'C:\A;"%APPS_DO_TESTE%\datapyn tauri\BIN\";;C:\B', kind=1)
    assert agent_command.install()["in_terminal"] is True and announced == []
    agent_command.remove()
    assert registry.values["Path"] == (r"C:\A;;C:\B", registry.REG_SZ)
    registry.values["Path"] = b"\x00", registry.REG_BINARY
    with pytest.raises(ValueError):
        agent_command.install()
    assert registry.values["Path"] == (b"\x00", registry.REG_BINARY)


def test_the_uninstaller_takes_the_command_out_of_the_path(windows, monkeypatch):
    from datapyn_runtime.__main__ import main
    registry, announced = windows(r"C:\A;C:\Apps\DataPyn Tauri\bin;C:\B", program=r"C:\Outro\datapyn.exe")
    monkeypatch.setattr(sys, "argv", ["datapyn-runtime", "--forget-command", r"C:\Apps\DataPyn Tauri\bin\datapyn.exe"])
    assert main() == 0
    assert registry.values["Path"][0] == r"C:\A;C:\B" and announced == [True]


def test_other_systems_get_a_script_that_keeps_the_arguments(unix):
    assert agent_command.status() == {"program": sys.executable, "arguments": ["-c", "import sys; print(sys.argv[1:])"],
                                      "in_terminal": False, "folder": str(unix.parent)}
    assert agent_command.install()["in_terminal"] is True
    if os.name == "posix":
        result = subprocess.run([str(unix), "query", "a b", "$HOME *", "'"], capture_output=True, text=True, timeout=20)
        assert result.stdout.strip() == repr(["query", "a b", "$HOME *", "'"])
    assert agent_command.remove()["in_terminal"] is False and not unix.exists()


def test_a_script_of_another_program_is_left_alone(unix):
    unix.parent.mkdir(parents=True)
    unix.write_text("#!/bin/sh\necho outro\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Já existe"):
        agent_command.install()
    agent_command.remove()
    assert unix.read_text(encoding="utf-8").endswith("echo outro\n")
    # An older installation of DataPyn, in another folder, is replaced.
    unix.write_text(f"#!/bin/sh\n{agent_command.MARK}\nexec /antigo \"$@\"\n", encoding="utf-8")
    assert agent_command.status()["in_terminal"] is False
    assert agent_command.install()["in_terminal"] is True and "/antigo" not in unix.read_text(encoding="utf-8")


@pytest.mark.parametrize("value", [None, "", "{", "[]", "[1]", '"datapyn"', '[""]'])
def test_without_the_command_nothing_is_offered(monkeypatch, tmp_path, value):
    if value is None:
        monkeypatch.delenv("DATAPYN_CLI_COMMAND", raising=False)
    else:
        monkeypatch.setenv("DATAPYN_CLI_COMMAND", value)
    monkeypatch.setitem(sys.modules, "winreg", None)
    assert dispatch("agents.settings.get", {}, tmp_path)["command"] is None
    with pytest.raises(ValueError, match="não está disponível"):
        dispatch("agents.command.install", {}, tmp_path)


def test_the_app_reaches_these_methods_in_the_open_workspace(tmp_path, monkeypatch):
    from datapyn_runtime.supervisor import RuntimeErrorResponse, Supervisor
    monkeypatch.setenv("DATAPYN_RUNTIME_STATE_PATH", str(tmp_path))
    monkeypatch.delenv("DATAPYN_CLI_COMMAND", raising=False)
    supervisor = Supervisor(lambda message: None)
    try:
        assert supervisor.dispatch("agents.settings.set", {"enabled": True}, 1)["enabled"] is True
        assert (tmp_path / FILE_NAME).is_file()
        assert supervisor.dispatch("agents.activity.list", {}, 2) == {"entries": []}
        with pytest.raises(RuntimeErrorResponse):
            supervisor.dispatch("agents.unknown", {}, 3)
    finally:
        supervisor.close()
    assert all(method.startswith("agents.") for method in METHODS)
