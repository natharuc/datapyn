"""Let the person type `datapyn` in a terminal, only when they ask for it.

Windows gets one entry in the PATH of the user, which leads to a folder with
nothing but this command. The other systems get a small script in ~/.local/bin.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import sys

MARK = "# Created by DataPyn"


def command():
    """The program and its first arguments, as the desktop app found them."""
    try:
        value = json.loads(os.environ.get("DATAPYN_CLI_COMMAND", ""))
    except ValueError:
        return None
    if not isinstance(value, list) or not value or any(not isinstance(item, str) or not item for item in value):
        return None
    return value


def status():
    value = command()
    return value and {"program": value[0], "arguments": value[1:], "in_terminal": _is_installed(value),
                      "folder": str(_script().parent) if sys.platform != "win32" else ""}


def install():
    value = command()
    if value is None:
        raise ValueError("O comando datapyn não está disponível nesta instalação.")
    if sys.platform == "win32":
        if not _is_installed(value):
            path, kind = _user_path()
            _save_user_path(";".join(filter(None, (path.rstrip(";"), str(Path(value[0]).parent)))), kind)
    elif not _is_installed(value):
        script = _script()
        if script.exists() and not _is_ours(script):
            raise ValueError("Já existe outro comando datapyn em ~/.local/bin. Remova-o primeiro.")
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(_script_text(value), encoding="utf-8")
        script.chmod(0o755)
    return status()


def remove():
    value = command()
    if sys.platform == "win32":
        if value and _is_installed(value):
            directory = _normal(str(Path(value[0]).parent))
            path, kind = _user_path()
            _save_user_path(";".join(entry for entry in path.split(";") if _normal(entry) != directory), kind)
    elif _is_ours(_script()):
        _script().unlink()
    return status()


def _is_installed(value):
    if sys.platform == "win32":
        return _normal(str(Path(value[0]).parent)) in map(_normal, _user_path()[0].split(";"))
    script = _script()
    return script.is_file() and script.read_text(encoding="utf-8", errors="replace") == _script_text(value)


def _script():
    return Path.home() / ".local" / "bin" / "datapyn"


def _script_text(value):
    return f'#!/bin/sh\n{MARK}\nexec {shlex.join(value)} "$@"\n'


def _is_ours(script):
    return script.is_file() and MARK in script.read_text(encoding="utf-8", errors="replace")


def _normal(entry):
    return os.path.normcase(os.path.normpath(os.path.expandvars(entry.strip().strip('"')))) if entry.strip() else ""


def _user_path():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            value, kind = winreg.QueryValueEx(key, "Path")
        except FileNotFoundError:
            return "", winreg.REG_EXPAND_SZ
    if kind not in {winreg.REG_SZ, winreg.REG_EXPAND_SZ}:
        raise ValueError("O PATH do Windows tem um formato inesperado e não foi alterado.")
    return value, kind


def _save_user_path(path, kind):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, kind, path)
    _announce()


def _announce():
    """New terminals then read the change without a new session of the person."""
    import ctypes
    HWND_BROADCAST, WM_SETTINGCHANGE, SMTO_ABORTIFHUNG = 0xFFFF, 0x1A, 2
    ctypes.windll.user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, "Environment", SMTO_ABORTIFHUNG, 1000, None)
