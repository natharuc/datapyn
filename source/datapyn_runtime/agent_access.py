"""What AI agents may reach through the DataPyn command line and MCP server.

Access starts off. The person turns it on and picks each connection in
Settings, MCP. Both entry points read this file on every request, so a change
applies at once, even to a server that an agent left running.
"""

from __future__ import annotations

import json
import locale as system_locale
from pathlib import Path

from .interface_language import LOCALES

FILE_NAME = "agent_access.json"
MAX_FILE_BYTES = 256 * 1024
# name: (lowest, highest, default)
LIMITS = {"max_rows": (1, 5_000_000, 5_000_000), "timeout_seconds": (1, 86_400, 600)}
# The first version of the file always had both limits, chosen or not. These were
# its defaults, and the highest number of rows that it took.
_FORMER = {"max_rows": (1_000, 10_000), "timeout_seconds": (60,)}

_locale = None


class AgentAccessError(PermissionError):
    code = "agent_access_denied"


def active_workspace():
    """Find the workspace open in the app, without creating files for it."""
    from .paths import state_root
    if not (state_root() / "workspace_profiles.json").is_file():
        return state_root()
    from .profiles import profile_path
    return profile_path()


def _limit(name, value):
    lowest, highest, default = LIMITS[name]
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int) or not lowest <= value <= highest:
        raise ValueError(f"{name} must be a whole number between {lowest} and {highest}")
    return value


def _normalized(value):
    if not isinstance(value, dict) or not isinstance(value.get("enabled", False), bool):
        raise ValueError("Agent access settings are invalid")
    connections = value.get("connections", [])
    if not isinstance(connections, list) or any(not isinstance(item, str) or not item for item in connections):
        raise ValueError("connections must be a list of connection identifiers")
    result = {"enabled": value.get("enabled", False), "connections": list(dict.fromkeys(connections)),
              **{name: _limit(name, value.get(name)) for name in LIMITS}}
    if value.get("locale") in LOCALES:
        result["locale"] = value["locale"]
    return result


def read_access(folder=None):
    """A missing file means that access is off. A damaged one is an error, never a yes."""
    path = Path(folder or active_workspace()) / FILE_NAME
    if not path.is_file():
        return _normalized({})
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise ValueError
        value = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(value, dict) and value.get("version") == 1:
            value = {name: item for name, item in value.items() if item not in _FORMER.get(name, ())}
        return _normalized(value)
    except ValueError:  # Not JSON, not UTF-8 or not these settings.
        raise ValueError(text(
            "As permissões de agentes estão danificadas. No DataPyn, abra Configurações → MCP e escolha de novo.",
            "The permissions of agents are damaged. In DataPyn, open Settings → MCP and choose again.")) from None


def write_access(changes, folder=None):
    from .data_tools import atomic_destination
    if not isinstance(changes, dict):
        raise ValueError("Agent access settings are invalid")
    path = Path(folder or active_workspace()) / FILE_NAME
    known = {"enabled", "connections", "locale", *LIMITS}
    try:
        current = read_access(folder)
    except ValueError:
        current = {}  # Saving again repairs a damaged file.
    value = _normalized({**current, **{key: item for key, item in changes.items() if key in known}})
    if changes.keys() <= {"locale"} and not (current and path.is_file()):
        return value  # The app sends its language at every start. That alone is no choice about access.
    # A limit that nobody changed is left out, so that it follows the default of the app.
    chosen = {name: item for name, item in value.items() if name not in LIMITS or item != LIMITS[name][2]}
    path.parent.mkdir(parents=True, exist_ok=True)
    with atomic_destination(path) as temporary:
        temporary.write_text(json.dumps({"version": 2, **chosen}, ensure_ascii=False, indent=2), encoding="utf-8")
    return value


def use_language(locale=None):
    """Follow the language of the app, or of the system before the app saved one."""
    global _locale
    if locale not in LOCALES:
        try:
            system = system_locale.getlocale()[0] or ""
        except ValueError:
            system = ""
        locale = "pt-BR" if system.lower().startswith(("pt", "portuguese")) else "en-US"
    _locale = locale
    return locale


def text(portuguese, english):
    return english if _locale == "en-US" else portuguese
