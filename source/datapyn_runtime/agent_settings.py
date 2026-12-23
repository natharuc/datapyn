"""What Settings, MCP shows and changes: access, the command and the activity."""

from __future__ import annotations

from . import agent_activity, agent_command
from .agent_access import LIMITS, read_access, write_access

METHODS = frozenset({"agents.settings.get", "agents.settings.set", "agents.command.install", "agents.command.remove",
                     "agents.activity.list", "agents.activity.clear"})


def dispatch(method, params, folder):
    if method == "agents.settings.set":
        return _settings(write_access(params, folder))
    if method == "agents.activity.list":
        return {"entries": agent_activity.recent(folder, params.get("limit", 50))}
    if method == "agents.activity.clear":
        agent_activity.clear(folder)
        return {"entries": []}
    if method == "agents.command.install":
        return {"command": agent_command.install()}
    if method == "agents.command.remove":
        return {"command": agent_command.remove()}
    try:
        return _settings(read_access(folder))
    except ValueError:
        # Agents get nothing from a damaged file. Saving again repairs it.
        return _settings({"enabled": False, "connections": [], **{name: limit[2] for name, limit in LIMITS.items()}})


def _settings(access):
    return {**access, "limits": {name: {"min": limit[0], "max": limit[1]} for name, limit in LIMITS.items()},
            "command": agent_command.status()}
