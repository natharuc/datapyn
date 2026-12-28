"""The saved connections and the catalog of the app, for AI agents.

The command line and the MCP server share this service. It reads the settings
of agent access on every request, opens only released connections and never
returns the address, the user or the password of one.

query only reads, so a person can let an agent use it without asking each time.
execute runs anything, with every right that the user of the connection has.
"""

from __future__ import annotations

from concurrent.futures import Future
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from functools import cache
import difflib
import hashlib
from itertools import islice
import json
import math
import os
from pathlib import Path
import queue
import re
import threading
import time
import unicodedata

from . import agent_activity
from .agent_access import AgentAccessError, active_workspace, read_access, text, use_language
from .agent_privacy import without_address
from .agent_sql import read_only_sql
from .connection_catalog import ConnectionCatalog
from .database_capabilities import DOCUMENT_DATABASES
from .values import JS_SAFE_INTEGER, document_value, scalar

CONNECT_SECONDS = 120  # The server may still be starting.
SIGN_IN_SECONDS = 120  # The person may be away when the browser opens.
IDLE_SECONDS = 300
MAX_CONNECTIONS = 8
CATALOG_SECONDS = 60
EXPORT_SECONDS = 600  # A large file takes longer than any query meant to be read.
EXPORT_FORMATS = {".csv": "csv", ".parquet": "parquet", ".xlsx": "xlsx"}
EXCEL_ROWS = 1_048_575
CSV_OPTIONS = {"sep": ";", "encoding": "utf-8-sig"}  # The same file that the app exports.
CHUNK = 5_000
SHORT_ANSWER = 40_000  # Up to this many characters, an answer has every value complete.
LONG_VALUE = 4_000  # What a longer answer keeps of each text or document.
MOST_COMMANDS = 100


class AgentError(RuntimeError):
    code = "agent_error"


class AgentTimeout(AgentError):
    code = "timeout"


class AgentCancelled(AgentError):
    code = "cancelled"


class ReadOnlyCatalog(ConnectionCatalog):
    """The file of the app, which stays its only writer."""

    def _migrate_inline_tunnels(self):
        """The app converts old entries. Until then they are read as they are."""

    def _save(self):
        raise RuntimeError("Agents never change the saved connections")


@dataclass(frozen=True)
class Target:
    """One released connection, in the database that the agent asked for."""
    identifier: str
    reference: str
    db_type: str
    database: str
    container: str
    folder: Path
    version: str
    writes: bool = False


class AgentCall:
    """One request, which the server or Ctrl+C can stop from another thread.

    With receive, the rows are not in the answer. They go to receive(result, rows)
    in parts, in the thread that asked, so a long result never has to fit in memory.
    """

    def __init__(self, receive=None):
        self.cancelled = False
        self.timed_out = 0
        self.sign_in_ends = None  # Until when the person may still sign in through the browser.
        self.receive = receive
        self.started = False  # Some rows are already on their way.
        self._parts = queue.Queue(maxsize=4)
        self._lock = threading.Lock()
        self._wake = threading.Event()

    def cancel(self):
        with self._lock:
            self.cancelled = True
            self._wake.set()

    def check(self):
        if self.cancelled:
            raise AgentCancelled(text("Consulta cancelada.", "Query cancelled.")) from None
        if self.timed_out:
            raise AgentTimeout(text(
                f"A consulta passou do limite de {self.timed_out} s e foi interrompida. Filtre mais, ou aumente "
                "o limite em Configurações → MCP.",
                f"The query went over the limit of {self.timed_out} s and was stopped. Filter more, or raise "
                "the limit in Settings → MCP.")) from None

    def hand_over(self, result, rows):
        """Leave some rows for the thread that asked, and wait while it is behind."""
        self.started = True
        while True:
            self.check()
            try:
                return self._parts.put((result, rows), timeout=.2)
            except queue.Full:
                pass

    def deliver(self, wait=0):
        """Give out what hand_over left. Returns whether there was something."""
        try:
            part = self._parts.get(wait > 0, wait)
        except queue.Empty:
            return False
        if part:
            try:
                self.receive(*part)
            except BaseException:
                self.cancel()
                raise
        return True

    def wake(self, _=None):
        """End the wait of deliver: no more rows are coming."""
        try:
            self._parts.put_nowait(None)
        except queue.Full:
            pass  # It is not waiting.

    @contextmanager
    def limit(self, connector, seconds):
        """Interrupt the connector when the time ends or someone cancels."""
        from .read_only_cursor import interrupt
        finished, guard = threading.Event(), threading.Lock()
        with self._lock:
            self._wake = wake = threading.Event()
            if self.cancelled:
                wake.set()

        def watch():
            if not wake.wait(seconds):
                self.timed_out = seconds
            # The first signal may arrive just before the statement starts.
            for pause in (.2, .5, 1, 2, 4, 8):
                with guard:  # A late signal must never reach the next statement.
                    if finished.is_set():
                        return
                    try:
                        interrupt(connector)
                    except Exception:
                        pass  # The statement may have just ended.
                if finished.wait(pause):
                    return

        threading.Thread(target=watch, name="agent-limit", daemon=True).start()
        try:
            self.check()
            yield
        except Exception:
            self.check()
            raise
        finally:
            with guard:
                finished.set()
            wake.set()


@cache
def _notice_sign_ins():
    """Know when a connection opens the browser. The system still chooses it and opens the page."""
    import webbrowser

    class Notice(webbrowser.BaseBrowser):
        def open(self, url, new=0, autoraise=True):
            call = getattr(threading.current_thread(), "call", None)
            if call:
                call.sign_in_ends = time.monotonic() + SIGN_IN_SECONDS
            return False
    webbrowser.register("datapyn-agent", None, Notice("datapyn-agent"), preferred=True)


class Session:
    """An open connection and what is already known about its catalog."""

    def __init__(self, connector):
        from .document_explorer import explorer_for
        self.connector = connector
        self.explorer = explorer_for(connector)
        self._tables = {}

    @property
    def documents(self):
        return self.connector.db_type in DOCUMENT_DATABASES

    def forget(self):
        """Read the catalog again next time, because something may have changed it."""
        self._tables.clear()
        self.explorer.cache.clear()
        self.explorer.column_cache.clear()

    def undo_open_transaction(self):
        """Whether there was one. It would keep its locks, and nobody could finish it later."""
        try:
            pending = self.connector.get_transaction_state()["pending"]
            if pending is not False:  # None: the state could not be read.
                self.connector.execute_query("ROLLBACK")
            return bool(pending)
        except Exception:
            return False  # The session closes next, and that also undoes it.

    def tables(self, database=""):
        """Every table and view as (schema, name, type)."""
        known = self._tables.get(database)
        if known and time.monotonic() - known[0] < CATALOG_SECONDS:
            return known[1]
        if self.documents:
            node = {"kind": "database", "name": database or self.explorer.context()["database"]}
            found = [("", item["name"], item.get("object_type", "table"))
                     for item in self.explorer.list({"node": node, "refresh": True})["nodes"]]
        else:
            found = [tuple(str(value or "") for value in row) for row in self._read_tables()]
        self._tables[database] = time.monotonic(), found
        return found

    def _read_tables(self):
        from .read_only_cursor import read_only_cursor
        statement = _TABLES[self.connector.db_type]
        try:
            with read_only_cursor(self.connector, statement) as rows:
                return rows.fetch(100_000)
        except Exception:
            if self.connector.db_type != "databricks":
                raise
        # Catalogs outside Unity Catalog have no information_schema.
        context = self.explorer.context()
        from .explorer import quote
        with read_only_cursor(self.connector, f"SHOW TABLES IN {quote('databricks', context['schema'])}") as rows:
            return [(row[0], row[1], "table") for row in rows.fetch(100_000)]


_TABLES = {
    "sqlserver": "SELECT s.name, o.name, CASE o.type WHEN 'V' THEN 'view' ELSE 'table' END FROM sys.objects o "
                 "JOIN sys.schemas s ON s.schema_id = o.schema_id WHERE o.type IN ('U', 'V') AND o.is_ms_shipped = 0 "
                 "ORDER BY s.name, o.name",
    "postgresql": "SELECT n.nspname, c.relname, CASE c.relkind WHEN 'v' THEN 'view' WHEN 'm' THEN 'materialized view' "
                  "WHEN 'f' THEN 'foreign table' ELSE 'table' END FROM pg_catalog.pg_class c "
                  "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN ('r', 'p', 'v', 'm', 'f') "
                  "AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_(toast|temp)' "
                  "ORDER BY 1, 2",
    "mysql": "SELECT table_schema, table_name, CASE table_type WHEN 'VIEW' THEN 'view' ELSE 'table' END "
             "FROM information_schema.tables WHERE table_schema = DATABASE() OR (DATABASE() IS NULL AND table_schema "
             "NOT IN ('information_schema', 'mysql', 'performance_schema', 'sys')) ORDER BY 1, 2",
    "databricks": "SELECT table_schema, table_name, CASE table_type WHEN 'VIEW' THEN 'view' ELSE 'table' END "
                  "FROM information_schema.tables WHERE table_schema <> 'information_schema' ORDER BY 1, 2",
    "sqlite": "SELECT 'main', name, type FROM sqlite_master WHERE type IN ('table', 'view') "
              "AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name",
}
_TABLES["mariadb"] = _TABLES["mysql"]


class ConnectionThread(threading.Thread):
    """Own one connection. Some drivers only accept the thread that opened them.

    A thread that writes opens a session for each call, so that a setting, another
    database or an open transaction of one never surprises the next.
    """

    def __init__(self, opener, writes=False):
        super().__init__(name="agent-connection", daemon=True)
        self.opener = opener
        self.writes = writes
        self.jobs = queue.SimpleQueue()
        self.pending = 0
        self.call = None
        self.used = time.monotonic()
        self.session = None
        self.outdated = False

    def submit(self, operation, call, seconds):
        future = Future()
        self.jobs.put((future, operation, call, seconds))
        return future

    def stop(self):
        self.jobs.put(None)

    def run(self):
        while True:
            try:
                job = self.jobs.get(timeout=IDLE_SECONDS if self.session else None)
            except queue.Empty:
                self._disconnect()
                continue
            if job is None:
                break
            future, operation, call, seconds = job
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(self._perform(operation, call, seconds))
            except BaseException as error:
                future.set_exception(error)
        self._disconnect()

    def _perform(self, operation, call, seconds):
        from src.database.connection_recovery import ConnectionLostError
        for last_try in (False, True):
            call.check()
            outdated, self.outdated = self.outdated, False
            if self.session is None:
                self.call = call
                self.session = Session(self.opener())
                self.call = call.sign_in_ends = None
            elif outdated:
                self.session.forget()
            try:
                with call.limit(self.session.connector, seconds):
                    result = operation(self.session)
                return {**result, "undone": self.session.undo_open_transaction()} if self.writes else result
            except ConnectionLostError as error:
                # The server closed an idle connection. Reading again on a new
                # one is safe. What may already have written never runs again.
                self._disconnect()
                if last_try or call.started or self.writes and error.details["submitted"]:
                    raise
            finally:
                if self.writes:
                    self._disconnect()

    def _disconnect(self):
        session, self.session = self.session, None
        if session is not None:
            try:
                session.connector.disconnect()
            except Exception:
                pass


def _plain(value):
    decomposed = unicodedata.normalize("NFKD", str(value).casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def cell(value, longest=None):
    """One value as JSON, short enough for the agent to read."""
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
        if longest and len(data) > 32:
            return f"0x{data[:32].hex()}… ({len(data)} bytes)"
        return "0x" + data.hex()
    if isinstance(value, (dict, list, tuple)):
        value = document_value(value)
        if not longest or len(json.dumps(value, ensure_ascii=False)) <= longest:
            return value
        value = json.dumps(value, ensure_ascii=False)
    else:
        value = scalar(value)
    if longest and isinstance(value, str) and len(value) > longest:
        return f"{value[:longest]}… (+{len(value) - longest})"
    return value


# The usual types, straight to what cell() gives for them: a result may have millions of rows.
_USUAL = {
    type(None): None, bool: None, str: None,  # These stay as they are.
    int: lambda value: value if -JS_SAFE_INTEGER <= value <= JS_SAFE_INTEGER else str(value),
    float: lambda value: value if math.isfinite(value) else None,
    Decimal: str, datetime: datetime.isoformat, date: date.isoformat}


def _column_names(names):
    """SQL Server leaves a calculated column without a name."""
    return [name or f"column_{index}" for index, name in enumerate(names, 1)]


def _characters(value):
    return len(json.dumps(value, ensure_ascii=False)) + 1


class Answer:
    """The results of a call, read in parts and no further than the agent asked.

    With most, all the results together also stop at that many characters.
    """

    def __init__(self, call, rows, most=None):
        self.call, self.rows, self.most = call, rows, most
        self.results, self.size = [], 0

    def take(self, columns, fetch):
        """Read one result. fetch gives up to so many rows, and none after the last one."""
        result, taken = None, 0
        while True:
            self.call.check()
            rows = fetch(min(CHUNK, self.rows + 1 - taken))
            first = result is None
            if first:  # PostgreSQL only knows the columns from here on.
                result = {"columns": _column_names(columns()), **({} if self.call.receive else {"rows": []}),
                          "row_count": 0, "truncated": False}
                self.results.append(result)
            shown = self._shown(rows[:self.rows - taken])
            taken += len(shown)
            result.update(row_count=taken, truncated=len(shown) < len(rows))
            if not self.call.receive:
                result["rows"] += shown
            elif shown or first:
                self.call.hand_over(result, shown)
            if not rows or result["truncated"]:
                return

    def _shown(self, rows):
        if self.most is None:
            return [[value if (change := _USUAL.get(type(value), cell)) is None else change(value) for value in row] for row in rows]
        shown = []
        for row in rows:
            values = [cell(value, SHORT_ANSWER) for value in row]
            size = _characters(values)
            if self.size + size > SHORT_ANSWER:
                # The first row always comes, so its long values share the whole answer.
                long = sum(_characters(value) > LONG_VALUE for value in values) or 1
                longest = LONG_VALUE if self.size else max(LONG_VALUE, SHORT_ANSWER // long)
                values = [cell(value, longest) for value in row]
                size = _characters(values)
            if self.size and self.size + size > self.most:
                break
            self.size += size
            shown.append(values)
        return shown


def _commands(completed):
    """What ran, in order. The same command in a row is one entry: a script may repeat it thousands of times."""
    shown = []
    for item in completed:
        index, command, rows = item["statement_index"], item["command"], item["rows_affected"]
        last = shown[-1] if shown else {}
        if last.get("command") == command and last.get("until", last["statement"]) + 1 == index:
            last["until"] = index
        else:
            last = {"statement": index, "command": command}
            shown.append(last)
        # MySQL also counts zero rows for what has none, such as CREATE.
        if rows or rows == 0 and command in {"INSERT", "UPDATE", "DELETE", "MERGE", "REPLACE"}:
            last["rows_affected"] = last.get("rows_affected", 0) + rows
    if len(shown) > MOST_COMMANDS:
        half = MOST_COMMANDS // 2
        shown[half:-half] = [{"omitted": len(shown) - 2 * half}]
    return shown


# Alone, one of these either ends or changes nothing.
_WHOLE = frozenset("""SELECT WITH INSERT UPDATE DELETE MERGE REPLACE CREATE ALTER DROP TRUNCATE GRANT REVOKE DENY
    USE SET SHOW EXPLAIN DESCRIBE DESC""".split())
_CHANGES_DATABASE = re.compile(r"\b(?:DROP|ALTER|RESTORE)\s+DATABASE\b|\bsp_rename(?:db)?\b", re.IGNORECASE)
# SQL Server takes statements without a semicolon between them.
_STEP = re.compile(r"(?:^|;)\s*(?:INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE|DENY|EXEC|EXECUTE)\b",
                   re.IGNORECASE | re.MULTILINE)


def _has_steps(sql, db_type):
    """Whether some of it may be saved when it fails, as in a script, a procedure or a block."""
    from .sql_commands import command_label
    from .sql_context import sql_code_mask, sql_statements
    code = sql_code_mask(sql, db_type, identifiers=True)
    return (len(sql_statements(sql, db_type)) != 1 or len(_STEP.findall(code)) > 1
            or command_label(sql, db_type) not in _WHOLE)


def _outcome(results, commands, error=None, undone=False, partial=False):
    """The answer of execute. row_count and truncated are only for the list of recent queries."""
    note = None
    if error and undone:
        note = text("A transação aberta foi desfeita. Só o que rodou fora dela pode ter ficado gravado.",
                    "The open transaction was undone. Only what ran outside it may have been saved.")
    elif error and (partial or commands or results):
        note = text("O que rodou antes do erro pode já estar gravado. Confira antes de repetir.",
                    "What ran before the error may already be saved. Check before running it again.")
    elif error:
        raise AgentError(error)
    elif undone:
        note = text("A transação ficou aberta e foi desfeita. Para gravar, ponha o COMMIT na mesma chamada.",
                    "The transaction was left open and was undone. To save it, put the COMMIT in the same call.")
    elif commands and {item.get("command") for item in commands} <= {"USE", "SET"}:
        note = text("USE e SET só valem dentro da mesma chamada. Escolha o banco no parâmetro database.",
                    "USE and SET only last for the same call. Choose the database in the database parameter.")
    counts = [item["rows_affected"] for item in commands if "rows_affected" in item] or [item["row_count"] for item in results]
    return {**({"error": error} if error else {}), "commands": commands, "results": results,
            **({"note": note} if note else {}),
            "row_count": sum(counts) if counts else None, "truncated": any(item["truncated"] for item in results)}


def _reasons(error):
    """In a script of SQL Server, each batch goes on after the failure of another."""
    from .errors import format_error
    failures = getattr(error, "_datapyn_provider_errors", None) or [error]
    batches = re.findall(r"^(Batch \d+/(\d+)): ", str(error), re.MULTILINE)
    if len(batches) > len(failures):
        return str(error)[:8_192]
    if not batches or batches[0][1] == "1":
        return format_error(failures[0])["message"]
    return "\n".join(f"{batch}: {format_error(failure)['message']}" for (batch, _), failure in zip(batches, failures))


def _description(details, documents):
    columns = []
    for column in details.get("columns") or []:
        kind = column.get("display_type") or column.get("type") or column.get("dtype") or ""
        item = {"name": column["name"], "type": str(kind)}
        if not documents:
            item["nullable"] = str(column.get("nullable")).upper() not in {"NO", "FALSE", "0"}
        for source in ("default", "comment"):
            if column.get(source) not in (None, ""):
                item[source] = str(column[source])
        columns.append(item)
    result = {"columns": columns}
    if documents:
        # Read from a sample: a document may have other fields.
        result["partial"] = bool(details.get("metadata_partial"))
        return result
    if details.get("comment"):
        result["comment"] = str(details["comment"])
    rows = details.get("row_count")
    if rows is None:
        rows = details.get("row_count_estimated")
    if isinstance(rows, (int, float)) and not isinstance(rows, bool) and rows >= 0:
        result["approximate_rows"] = int(rows)
    # columns is one text with all of them, for the screen.
    indexes = [{"name": index.get("name"), "columns": list(index.get("column_names") or []), "unique": bool(index.get("unique"))}
               for index in details.get("indexes") or []]
    primary = (details.get("primary_key") or {}).get("constrained_columns") or next(
        (index.get("column_names") for index in details.get("indexes") or [] if index.get("primary")), None)
    if primary:
        result["primary_key"] = list(primary)
    if details.get("foreign_keys"):
        result["foreign_keys"] = [
            {"columns": list(key.get("constrained_columns") or []),
             "references": ".".join(filter(None, (key.get("referred_schema"), key.get("referred_table")))),
             "referenced_columns": list(key.get("referred_columns") or [])} for key in details["foreign_keys"]]
    if indexes:
        result["indexes"] = indexes
    if details.get("kind") != "table" and details.get("definition"):
        result["definition"] = str(details["definition"])
    return result


class AgentService:
    def __init__(self, *, channel, client="", connect=None, workspace=active_workspace):
        self.channel = channel
        self.client = client
        self._connect = connect
        self._workspace = workspace
        self._lock = threading.RLock()
        self._threads = {}
        self._catalogs = {}

    # Settings and saved connections.

    def _access(self):
        folder = Path(self._workspace())
        access = read_access(folder)
        use_language(access.get("locale"))
        if not access["enabled"]:
            self._close(lambda target: True)
            raise AgentAccessError(text(
                "O acesso de agentes está desligado. No DataPyn, ligue em Configurações → MCP.",
                "Agent access is off. In DataPyn, turn it on in Settings → MCP."))
        self._close(lambda target: target.identifier not in access["connections"] or target.folder != folder)
        return folder, access

    def _catalog(self, folder):
        path = folder / "connections.json"
        try:
            state = path.stat()
            version = state.st_mtime_ns, state.st_size
        except FileNotFoundError:
            version = None
        with self._lock:
            known = self._catalogs.get(folder)
            if not known or known[0] != version:
                known = self._catalogs[folder] = version, ReadOnlyCatalog(path)
            return known[1]

    def _released(self):
        """The released connections, by the reference that an agent should use."""
        folder, access = self._access()
        catalog = self._catalog(folder)
        data = catalog.list()
        groups = {group["id"]: group["name"] for group in data["groups"]}
        identifiers = set(access["connections"])
        allowed = [item for item in data["connections"] if item["id"] in identifiers]
        names = [_plain(item["name"]) for item in allowed]
        released = {}
        for item in allowed:
            group = groups.get(item.get("group_id"), "")
            short = names.count(_plain(item["name"])) == 1
            reference = item["name"] if short or not group else f"{group}/{item['name']}"
            released[reference if reference not in released else item["id"]] = item, group
        return folder, access, data, released

    def _target(self, connection, database=None, container=None):
        folder, access, data, released = self._released()
        wanted = _plain(connection).strip() if isinstance(connection, str) else ""
        matches = [(reference, item) for reference, (item, group) in released.items()
                   if wanted in {_plain(reference), _plain(item["name"]), _plain(f"{group}/{item['name']}"), item["id"]}]
        if len(matches) != 1:
            available = ", ".join(sorted(released)) or text("nenhuma", "none")
            if len(matches) > 1:
                options = ", ".join(sorted(reference for reference, _ in matches))
                raise AgentError(text(f"Há mais de uma conexão com esse nome. Use uma destas: {options}.",
                                      f"More than one connection has this name. Use one of these: {options}."))
            if wanted and any(wanted == _plain(item["name"]) for item in data["connections"]):
                raise AgentAccessError(text(
                    f"A conexão “{connection}” não está liberada para agentes. No DataPyn, libere em Configurações → MCP.",
                    f"The connection “{connection}” is not released to agents. In DataPyn, release it in Settings → MCP."))
            raise AgentError(text(f"Conexão não encontrada. Liberadas: {available}.",
                                  f"Connection not found. Released: {available}."))
        reference, item = matches[0]
        config = item["config"]
        db_type = str(config.get("db_type") or "").lower()
        if db_type in {"sqlite", "elasticsearch"}:
            database = None  # The connection already is the whole database.
        version = hashlib.sha256(json.dumps(item, sort_keys=True, default=str).encode()).hexdigest()
        target = Target(item["id"], reference, db_type, str(database or config.get("database") or ""),
                        str(container or config.get("container") or ""), folder, version)
        return target, access

    # Open connections.

    def _open(self, target):
        catalog = self._catalog(target.folder)
        config = catalog.config(target.identifier)
        if target.db_type == "sqlite":
            path = config.get("database") or ":memory:"
            if path != ":memory:" and not Path(path).is_file():
                # SQLite would create an empty file in its place.
                raise AgentError(text("O arquivo deste banco não foi encontrado.", "The file of this database was not found."))
        elif target.database != str(config.get("database") or ""):
            # The saved schema belongs to the saved database.
            for field in ("schema", "postgresql_schema", "databricks_schema"):
                config.pop(field, None)
            config["database"] = target.database
        if target.container:
            config["container"] = target.container
        # To write, the server saves each statement as it runs, like the tools of each
        # database do. SQL Server only accepts some, such as CREATE DATABASE, that way.
        config.update(automatic_transactions=not target.writes, _ssh_catalog_path=str(catalog.path),
                      _ssh_trust_path=str(target.folder / "ssh_known_hosts.json"))
        if target.db_type == "sqlserver":
            import pyodbc
            pyodbc.pooling = False  # The driver would keep a closed session, and its database in use, for a while.
        if target.db_type in DOCUMENT_DATABASES:
            config["query_timeout"] = read_access(target.folder)["timeout_seconds"]
        # A sign-in through the browser belongs to one workspace. This is where the app leaves it.
        os.environ["DATAPYN_WORKSPACE_PATH"] = str(target.folder)
        if target.db_type in {"sqlserver", "databricks", "cosmosdb"}:
            _notice_sign_ins()
        connect = self._connect
        if connect is None:
            from .database import connect
        return connect(config)

    def _thread(self, target):
        with self._lock:
            self._close(lambda other: other.identifier == target.identifier and other.version != target.version)
            thread = self._threads.get(target)
            if thread is None:
                idle = sorted((item for item in self._threads.items() if not item[1].pending),
                              key=lambda item: (item[1].session is not None, item[1].used))
                if len(self._threads) >= MAX_CONNECTIONS and idle:
                    self._threads.pop(idle[0][0]).stop()
                thread = self._threads[target] = ConnectionThread(lambda: self._open(target), target.writes)
                thread.start()
            thread.pending += 1
            return thread

    def _close(self, unwanted):
        with self._lock:
            threads = [self._threads.pop(target) for target in list(self._threads) if unwanted(target)]
        for thread in threads:
            thread.stop()
        return threads

    def close(self, wait=0):
        """Close the connections, waiting at most this many seconds for the servers."""
        deadline = time.monotonic() + wait
        for thread in self._close(lambda target: True):
            thread.join(max(0, deadline - time.monotonic()))

    def _run(self, target, operation, call, seconds):
        thread = self._thread(target)
        future = thread.submit(operation, call, seconds)
        future.add_done_callback(call.wake)
        deadline = None
        try:
            while not future.done():
                # Short waits let Ctrl+C through on Windows.
                if call.deliver(wait=.1):
                    continue
                if call.cancelled and future.cancel():
                    call.check()
                if not future.running():
                    # Its turn comes after the calls before it, unless the thread was left behind.
                    if self._threads.get(target) is not thread and future.cancel():
                        raise AgentError(text("A conexão foi fechada antes de o comando começar, e nada rodou. Tente de novo.",
                                              "The connection was closed before the statement started, and nothing ran. Try again."))
                    continue
                deadline = deadline or time.monotonic() + CONNECT_SECONDS + seconds + 20
                sign_in_ends = call.sign_in_ends
                if time.monotonic() >= (sign_in_ends or deadline):
                    # Nobody signed in, or the driver ignored the interruption. Leave it behind.
                    with self._lock:
                        if self._threads.get(target) is thread:
                            self._threads.pop(target).stop()
                    if sign_in_ends:
                        call.timed_out = SIGN_IN_SECONDS  # A sign-in after this is kept, but the statement never runs.
                        raise AgentError(text(
                            f"A conexão pede login no navegador e não abriu em {SIGN_IN_SECONDS} s. Nada rodou. "
                            "Abra essa conexão no DataPyn, faça o login e tente de novo.",
                            f"The connection signs in through the browser and did not open in {SIGN_IN_SECONDS} s. Nothing ran. "
                            "Open this connection in DataPyn, sign in and try again."))
                    call.timed_out = call.timed_out or seconds
                    call.check()
            while call.deliver():
                pass
            return future.result()
        finally:
            with self._lock:
                thread.pending -= 1
                thread.used = time.monotonic()

    def _message(self, error, target, sql):
        """What went wrong, without the address or the user of the connection."""
        code = getattr(error, "code", "")
        if isinstance(error, (AgentError, AgentAccessError)) or code == "read_only_sql":
            return str(error)
        if code == "connection_unavailable":
            return text("O servidor desta conexão não atendeu. Confira se o serviço está no ar e verifique o endereço e a rede.",
                        "The server of this connection did not answer. Check that the service is running, and check the address and the network.")
        if code == "connection_lost":
            return text("A conexão com o banco caiu.", "The connection to the database was lost.") + (text(
                " O comando não foi repetido. Confira o que ficou gravado antes de rodar de novo.",
                " The statement was not repeated. Check what was saved before running it again.")
                if target.writes and error.details["submitted"] else "")
        try:
            config = self._catalog(target.folder)._find("connections", target.identifier)["config"]
        except KeyError:
            config = {}
        return without_address(_reasons(error), config, sql)

    def _ask(self, action, target, operation, *, call=None, seconds, sql=""):
        """Run in the thread of the connection, and note it for the person."""
        call = call or AgentCall()
        return self._noted(action, target, lambda: self._run(target, operation, call, seconds), call, sql)

    def _noted(self, action, target, run, call, sql):
        started, failure, result = time.monotonic(), None, {}
        try:
            result = run()
            failure = result.get("error")
            return result
        except KeyboardInterrupt:
            call.cancel()
            failure = "cancelled"
            raise
        except (AgentError, AgentAccessError) as error:
            failure = str(error)
            raise
        except Exception as error:
            failure = self._message(error, target, sql)
            raise AgentError(failure) from None
        finally:
            try:
                agent_activity.record(
                    target.folder, channel=self.channel, client=self.client, action=action, connection=target.reference,
                    sql=sql, row_count=result.get("row_count"), truncated=result.get("truncated"), error=failure,
                    duration_ms=int((time.monotonic() - started) * 1000))
            except Exception:
                pass  # A locked log must not stop the work.

    # What agents can ask for.

    def connections(self):
        _, _, _, released = self._released()
        return {"connections": [
            {"connection": reference, "db_type": str(item["config"].get("db_type") or ""),
             "database": _public_database(item["config"]), **({"group": group} if group else {})}
            for reference, (item, group) in released.items()]}

    def databases(self, connection, *, call=None):
        target, access = self._target(connection)

        def read(session):
            names = session.explorer.databases()
            return {"databases": names, "row_count": len(names)}
        result = self._ask("databases", target, read, call=call, seconds=access["timeout_seconds"])
        return {"databases": result["databases"]}

    def tables(self, connection, *, database=None, schema=None, search=None, limit=200, call=None):
        target, access = self._target(connection, database)

        def read(session):
            found = session.tables(target.database)
            if schema:
                found = [item for item in found if _plain(item[0]) == _plain(schema)]
            if search:
                words = _plain(search).split()
                found = [item for item in found if all(word in _plain(f"{item[0]}.{item[1]}") for word in words)]
            tables = [{**({"schema": item[0]} if item[0] else {}), "name": item[1], "type": item[2]} for item in found[:limit]]
            return {"tables": tables, "total": len(found), "truncated": len(found) > limit, "row_count": len(tables)}
        result = self._ask("tables", target, read, call=call, seconds=access["timeout_seconds"], sql=search or "")
        result.pop("row_count")
        return result

    def describe(self, connection, table, *, database=None, schema=None, call=None):
        target, access = self._target(connection, database)
        if not isinstance(table, str) or not table.strip():
            raise AgentError(text("Informe a tabela.", "Inform the table."))

        def read(session):
            found_schema, name, kind = _find_table(session, table.strip(), schema, target.database)
            details = session.explorer.details({"name": name, "schema": found_schema, "database": target.database,
                                                "kind": "view" if "view" in kind else "table"})
            described = _description({**details, "kind": kind}, session.documents)
            return {**({"schema": found_schema} if found_schema else {}), "table": name, "type": kind, **described}
        return self._ask("describe", target, read, call=call, seconds=access["timeout_seconds"], sql=table.strip())

    def query(self, connection, sql, *, database=None, container=None, max_rows=None, max_characters=None, call=None):
        """At most max_rows rows. With max_characters, also stop before the answer gets too long."""
        target, access = self._target(connection, database, container)
        checked = self._checked("query", target, sql)
        call, seconds = call or AgentCall(), access["timeout_seconds"]

        def read(session):
            answer = Answer(call, min(max_rows or access["max_rows"], access["max_rows"]), max_characters)
            _read(session, checked, answer, seconds)
            return answer.results[0]
        return self._ask("query", target, read, call=call, seconds=seconds, sql=checked)

    def execute(self, connection, sql, *, database=None, max_rows=None, max_characters=None, call=None):
        """Run anything that the user of the connection may run: one statement or a whole script.

        A failure is part of the answer, next to what ran before it and may be saved.
        The limits are for each result that comes back, and not for what is changed.
        """
        target, access = self._target(connection, database)
        if not isinstance(sql, str) or not sql.strip():
            raise AgentError(text("Escreva o comando SQL.", "Write the SQL statement."))
        call, seconds, writer = call or AgentCall(), access["timeout_seconds"], replace(target, writes=True)
        rows = min(max_rows or access["max_rows"], access["max_rows"])

        def read(session, query):
            answer = Answer(call, rows, max_characters)
            _read(session, query, answer, seconds, save=True)
            return _outcome(answer.results, [])

        def write(session):
            answer = Answer(call, rows, max_characters)
            error = _write(session.connector, sql, answer)
            return {"results": answer.results, "commands": _commands(session.connector.get_last_command_results()), "error": error}

        def run():
            query = _query_of(sql, target.db_type)
            if query:
                try:
                    return self._run(target, lambda session: read(session, query), call, seconds)
                except Exception as error:
                    # A function of the query writes, and the server only told while it ran.
                    if getattr(error, "code", "") != "read_only_sql" or call.started:
                        raise
            if _CHANGES_DATABASE.search(sql):
                # The idle sessions of this process would keep the database in use.
                for thread in self._close(lambda other: other.identifier == target.identifier and not self._threads[other].pending):
                    thread.join(5)
            try:
                done = self._run(writer, write, call, seconds)
            except AgentTimeout:
                raise AgentTimeout(text(
                    f"O comando passou do limite de {seconds} s e o banco não confirmou a interrupção. Ele pode ainda "
                    "estar rodando: confira antes de repetir.",
                    f"The statement went over the limit of {seconds} s and the database did not confirm that it "
                    "stopped. It may still be running: check before running it again.")) from None
            finally:
                self._outdate(target.identifier)
            error = self._message(done["error"], writer, sql) if done["error"] else None
            if call.cancelled:
                raise AgentCancelled(error or text("Comando cancelado.", "Statement cancelled."))
            return _outcome(**{**done, "error": error}, partial=bool(call.timed_out) or _has_steps(sql, target.db_type))
        result = self._noted("execute", writer, run, call, sql)
        return {name: value for name, value in result.items() if name not in {"row_count", "truncated"}}

    def _outdate(self, identifier):
        """The catalog that the other sessions of the connection know may have changed."""
        with self._lock:
            for target, thread in self._threads.items():
                if target.identifier == identifier:
                    thread.outdated = True

    def export(self, connection, sql, path, *, database=None, container=None, call=None):
        """Write every row to a new file. An existing file is never replaced."""
        target, access = self._target(connection, database, container)
        destination, export_format = _destination(path)
        checked = self._checked("export", target, sql)
        call, seconds = call or AgentCall(), max(EXPORT_SECONDS, access["timeout_seconds"])

        def write(session):
            return _export(session, checked, destination, export_format, seconds, call)
        return self._ask("export", target, write, call=call, seconds=seconds, sql=checked)

    def _checked(self, action, target, sql):
        try:
            return read_only_sql(sql, target.db_type)
        except ValueError as error:
            # A refused statement is what the person most wants to see later.
            try:
                agent_activity.record(target.folder, channel=self.channel, client=self.client, action=action,
                                      connection=target.reference, sql=str(sql), error=str(error), duration_ms=0)
            except Exception:
                pass
            raise


def _public_database(config):
    database = str(config.get("database") or "")
    # The folder of a SQLite file says who the person is. The name is enough.
    return os.path.basename(database.replace("\\", "/")) if config.get("db_type") == "sqlite" else database


def _find_table(session, name, schema, database):
    tables = session.tables(database)
    if not schema and not session.documents and not any(item[1] == name for item in tables):
        from src.services.entity_metadata_identifiers import split_qualified_name
        try:
            parts = split_qualified_name(name)
        except ValueError:
            parts = [name]
        name = parts[-1] if parts else name
        schema = parts[-2] if len(parts) > 1 else schema
    same = [item for item in tables if _plain(item[1]) == _plain(name) and (not schema or _plain(item[0]) == _plain(schema))]
    exact = [item for item in same if item[1] == name] or same
    if len(exact) > 1:
        current = session.explorer.context().get("schema", "")
        exact = [item for item in exact if item[0] == current] or exact
    if len(exact) == 1:
        return exact[0]
    if exact:
        options = ", ".join(f"{item[0]}.{item[1]}" for item in exact[:20])
        raise AgentError(text(f"Há mais de uma tabela com esse nome. Informe o schema: {options}.",
                              f"More than one table has this name. Inform the schema: {options}."))
    close = difflib.get_close_matches(_plain(name), {_plain(item[1]): None for item in tables}, n=5, cutoff=.6)
    similar = [f"{item[0]}.{item[1]}".strip(".") for item in tables if _plain(item[1]) in close][:5]
    raise AgentError(text(f"Tabela “{name}” não encontrada.", f"Table “{name}” was not found.") + (
        text(f" Parecidas: {', '.join(similar)}.", f" Similar: {', '.join(similar)}.") if similar else ""))


def _read(session, sql, answer, seconds, save=False):
    if session.documents:
        columns, rows = _documents(session, sql, answer.rows, answer.call, answer.most)
        rows = iter(rows)
        return answer.take(lambda: columns, lambda size: list(islice(rows, size)))
    from .read_only_cursor import read_only_cursor
    with read_only_cursor(session.connector, sql, seconds, save) as reader:
        answer.take(lambda: reader.columns, reader.fetch)


def _query_of(sql, db_type):
    """The statement, when it only reads. Otherwise None.

    The engine of the app loads every row of a result. Read as a query, the rows
    that nobody asked for stay in the server.
    """
    if db_type in DOCUMENT_DATABASES:
        return sql  # They take nothing else.
    try:
        # The check removes the comments, and /*+ ... */ is a hint to the server.
        return None if "/*+" in sql else read_only_sql(sql, db_type)
    except ValueError:
        return None


def _write(connector, sql, answer):
    """Run it with the engine of the app. Returns the error, if there was one."""
    from src.database.database_connector import OperationCancelled, records_to_dataframe
    from .sql_commands import is_command_frame
    call = answer.call

    def read_result(cursor, columns):
        first = []

        def fetch(size):
            rows = cursor.fetchmany(size)
            first.extend(rows[:2 - len(first)])
            return rows
        try:
            answer.take(lambda: columns, fetch)
            # The other results of a procedure of MySQL wait behind the first one.
            while connector.db_type in {"mysql", "mariadb"} and cursor.nextset():
                if cursor.description:
                    answer.take(lambda: [column[0] for column in cursor.description], cursor.fetchmany)
        except (AgentCancelled, AgentTimeout):
            raise OperationCancelled() from None
        # The engine finds the row count of a change of Databricks in a result of one row.
        return records_to_dataframe(first if len(first) == 1 else [], columns)

    connector.result_reader = read_result
    try:
        frames = connector.execute_query(sql)
    except Exception as error:
        if call.timed_out:
            return AgentTimeout(text(
                f"O comando passou do limite de {call.timed_out} s e foi interrompido. O limite fica em Configurações → MCP.",
                f"The statement went over the limit of {call.timed_out} s and was stopped. The limit is in Settings → MCP."))
        if call.cancelled:
            return AgentCancelled(text("Comando cancelado.", "Statement cancelled."))
        if getattr(error, "code", "") == "connection_lost":
            raise
        return error
    if connector.db_type == "databricks":
        # That count is already with the command.
        frames = frames if isinstance(frames, list) else [frames]
        answer.results = [result for result, frame in zip(answer.results, frames) if not is_command_frame(frame)]
    return None


def _documents(session, sql, limit, call, most=None):
    """Up to one more than the limit, which tells whether there are others.

    With most, no more than an answer with that many characters could take.
    """
    from .document_connector import converted
    documents, size = [], 0
    with closing(session.connector.iter_batches(sql)) as batches:
        for batch in batches:
            call.check()
            batch = [converted(item) for item in batch]
            documents += batch
            if most:
                size += sum(_characters([cell(value, LONG_VALUE) for value in item.values()]) for item in batch)
            if len(documents) > limit or most and size > most:
                break
    # Only all of them together tell the columns: each document may have other fields.
    columns = session.connector.columns or list(dict.fromkeys(name for item in documents[:limit] for name in item))
    return columns, ([item.get(name) for name in columns] for item in documents[:limit + 1])


def _destination(path):
    destination = Path(path).expanduser() if isinstance(path, str) and path.strip() else None
    if destination is None or not destination.is_absolute():
        raise AgentError(text("Informe o caminho completo do arquivo.", "Inform the full path of the file."))
    export_format = EXPORT_FORMATS.get(destination.suffix.lower())
    if export_format is None:
        raise AgentError(text("Use um arquivo .csv, .parquet ou .xlsx.", "Use a .csv, .parquet or .xlsx file."))
    if not destination.parent.is_dir():
        raise AgentError(text(f"A pasta não existe: {destination.parent}", f"The folder does not exist: {destination.parent}"))
    if destination.exists():
        raise AgentError(text(f"O arquivo já existe: {destination}. Escolha outro nome.",
                              f"The file already exists: {destination}. Choose another name."))
    return destination, export_format


def _export(session, sql, destination, export_format, seconds, call):
    with destination.open("xb"):
        pass  # Reserve the name. Nobody else can take it while the rows arrive.
    partial = destination.with_name(f".{destination.name}.partial{destination.suffix}")
    try:
        rows = _write_export(session, sql, partial, export_format, seconds, call)
        os.replace(partial, destination)
    except BaseException:
        partial.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise
    return {"path": str(destination), "format": export_format, "row_count": rows, "bytes": destination.stat().st_size,
            **({"delimiter": CSV_OPTIONS["sep"]} if export_format == "csv" else {})}


def _write_export(session, sql, partial, export_format, seconds, call):
    if session.documents and export_format != "xlsx":
        written = session.connector.stream_query_to_files(sql, base_path=partial, export_format=export_format,
                                                          csv_options=CSV_OPTIONS)
        return sum(written.row_counts)
    if export_format == "xlsx":
        return _write_excel(session, sql, partial, seconds, call)
    from src.database.query_stream_exporter import stream_result_set_to_file
    from .read_only_cursor import read_only_cursor
    with read_only_cursor(session.connector, sql, seconds) as reader:
        first = reader.fetch(CHUNK)
        columns = _column_names(reader.columns)

        def chunks():
            rows = first
            while rows:
                yield columns, rows
                rows = [] if reader.complete else reader.fetch(CHUNK)
        return stream_result_set_to_file(columns, chunks(), path=partial, export_format=export_format, csv_options=CSV_OPTIONS)


def _write_excel(session, sql, partial, seconds, call):
    import pandas as pd
    from .export_control import ExportControl
    from .export_formats import write_file
    if session.documents:
        columns, rows = _documents(session, sql, EXCEL_ROWS, call)
        rows = list(rows)
    else:
        from .read_only_cursor import read_only_cursor
        rows = []
        with read_only_cursor(session.connector, sql, seconds) as reader:
            while len(rows) <= EXCEL_ROWS and (part := reader.fetch(CHUNK)):
                rows += part
            columns = reader.columns
    if len(rows) > EXCEL_ROWS:
        raise AgentError(text("O resultado não cabe em uma planilha do Excel. Use .csv ou .parquet.",
                              "The result does not fit in an Excel sheet. Use .csv or .parquet."))
    frame = pd.DataFrame([list(row) for row in rows], columns=_column_names(columns), dtype=object)
    write_file(frame, partial, "xlsx", {}, ExportControl(len(frame)))
    return len(frame)
