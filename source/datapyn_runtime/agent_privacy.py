"""Keep where a connection goes, and who opens it, out of what agents read."""

from __future__ import annotations

import re
from urllib.parse import unquote

LONGEST = 4_000
_IPV4 = r"\b\d{1,3}(?:\.\d{1,3}){3}\b"
_IPV6 = (r"(?<![\w:])(?:(?:[0-9a-f]{1,4}:){7}[0-9a-f]{1,4}"
         r"|(?:[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)?::[0-9a-f]{1,4}(?::[0-9a-f]{1,4})*)(?![\w:])")
_ADDRESS = re.compile(f"{_IPV4}|{_IPV6}", re.IGNORECASE)
# Windows sign-in saves no user, but the server still names it: user 'DOMAIN\ana'.
_USER = re.compile(r"(\b(?:user|account|usu[aá]rio|conta)\s+)(['\"“])([^'\"”]{1,256})(['\"”])(?:@(['\"])[^'\"]{1,256}\5)?",
                   re.IGNORECASE)


def _whole(value):
    """Not inside a longer word: the user "postgres" is no part of "PostgreSQL"."""
    return (r"(?<!\w)" if value[0].isalnum() else "") + re.escape(value) + (r"(?!\w)" if value[-1].isalnum() else "")


def _servers_and_users(config):
    # SQL Server also takes tcp:server\instance,port.
    host = re.sub(r"^(?:tcp|np|lpc|admin):", "", str(config.get("host") or "").strip(), flags=re.IGNORECASE)
    servers, users = [re.split(r"[\\,]", host)[0]], [str(config.get("username") or "")]
    authority = re.split(r"[/?#]", str(config.get("mongodb_uri") or "").partition("://")[2], maxsplit=1)[0]
    credentials, _, cluster = authority.rpartition("@")
    servers += [server.partition(":")[0] for server in cluster.split(",")]
    users.append(unquote(credentials.partition(":")[0]))
    return host, servers, users


def without_address(message, config, written=""):
    """The message of a server or driver, without the address and the user of the connection.

    What the agent has written in its SQL stays: another user, or a table with the name of this one.
    """
    message = message[:2 * LONGEST]
    host, servers, users = _servers_and_users(config)
    known = {host, *servers, *users, str(config.get("http_path") or ""), str(config.get("mongodb_uri") or "")}
    patterns = [_whole(value) for value in sorted(known, key=len, reverse=True) if len(value) > 2]
    for server in servers:
        name, _, domain = server.partition(".")
        if "." in domain and not _ADDRESS.fullmatch(server):
            # The other servers of a cluster, and the short name that Azure shows in quotes.
            patterns += [rf"(?<![\w.-])[\w-]+(?:\.[\w-]+)*\.{re.escape(domain)}(?![\w-])",
                         rf"(?<=['\"“]){re.escape(name)}(?=['\"”])"]
    for pattern in patterns:
        if not re.search(pattern, written, flags=re.IGNORECASE):
            message = re.sub(pattern, "***", message, flags=re.IGNORECASE)
    message = _USER.sub(lambda found: found[0] if found[3] in written else f"{found[1]}{found[2]}***{found[4]}", message)
    return _ADDRESS.sub(lambda found: found[0] if found[0] in written else "***", message)[:LONGEST]
