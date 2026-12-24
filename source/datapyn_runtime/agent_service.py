"""The saved connections and the catalog of the app, read-only, for AI agents.

The command line and the MCP server share this service. It reads the settings
of agent access on every request, opens only released connections and never
returns the address, the user or the password of one.
"""

from __future__ import annotations

from concurrent.futures import Future, TimeoutError as NotReady
from contextlib import closing, contextmanager
from dataclasses import dataclass
import difflib
import hashlib
import json
import os
from pathlib import Path
import queue
import threading
import time
import unicodedata

from . import agent_activity
from .agent_access import AgentAccessError, active_workspace, read_access, text, use_language
from .agent_privacy import without_address
from .agent_sql import read_only_sql
from .connection_catalog import ConnectionCatalog
from .database_capabilities import DOCUMENT_DATABASES
from .values import document_value, scalar

CONNECT_SECONDS = 120  # The person may have to sign in through the browser.
IDLE_SECONDS = 300
MAX_CONNECTIONS = 8
CATALOG_SECONDS = 60
EXPORT_SECONDS = 600  # A large file takes longer than any query meant to be read.
EXPORT_FORMATS = {".csv": "csv", ".parquet": "parquet", ".xlsx": "xlsx"}
EXCEL_ROWS = 1_048_575
CSV_OPTIONS = {"sep": ";", "encoding": "utf-8-sig"}  # The same file that the app exports.
CHUNK = 5_000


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


class AgentCall:
    """One request, which the server or Ctrl+C can stop from another thread."""

    def __init__(self):
        self.cancelled = False
        self.timed_out = 0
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
    """Own one connection. Some drivers only accept the thread that opened them."""

    def __init__(self, opener):
        super().__init__(name="agent-connection", daemon=True)
        self.opener = opener
        self.jobs = queue.SimpleQueue()
        self.pending = 0
        self.used = time.monotonic()
        self.session = None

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
            if self.session is None:
                self.session = Session(self.opener())
            try:
                with call.limit(self.session.connector, seconds):
                    return operation(self.session)
            except ConnectionLostError:
                # The server closed an idle connection. Everything here only
                # reads, so asking again on a new one is safe.
                self._disconnect()
                if last_try:
                    raise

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


def _column_names(names):
    """SQL Server leaves a calculated column without a name."""
    return [name or f"column_{index}" for index, name in enumerate(names, 1)]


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
    indexes = [{"name": index.get("name"), "columns": list(index.get("columns") or index.get("column_names") or []),
                "unique": bool(index.get("unique"))} for index in details.get("indexes") or []]
    primary = (details.get("primary_key") or {}).get("constrained_columns") or next(
        (index.get("columns") or index.get("column_names") for index in details.get("indexes") or []
         if index.get("primary")), None)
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
        config.update(automatic_transactions=True, _ssh_trust_path=str(target.folder / "ssh_known_hosts.json"),
                      _ssh_catalog_path=str(catalog.path))
        if target.db_type in DOCUMENT_DATABASES:
            config["query_timeout"] = read_access(target.folder)["timeout_seconds"]
        connect = self._connect
        if connect is None:
            from .database import connect
        return connect(config)

    def _thread(self, target):
        with self._lock:
            self._close(lambda other: other.identifier == target.identifier and other.version != target.version)
            thread = self._threads.get(target)
            if thread is None:
                idle = sorted((item for item in self._threads.items() if not item[1].pending), key=lambda item: item[1].used)
                if len(self._threads) >= MAX_CONNECTIONS and idle:
                    self._threads.pop(idle[0][0]).stop()
                thread = self._threads[target] = ConnectionThread(lambda: self._open(target))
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
        deadline = time.monotonic() + CONNECT_SECONDS + seconds + 20
        try:
            while True:
                try:
                    # Short waits let Ctrl+C through on Windows.
                    return future.result(timeout=.1)
                except NotReady:
                    if future.done():
                        raise  # The driver itself raised a TimeoutError.
                    if call.cancelled and future.cancel():
                        call.check()  # It was still waiting for its turn.
                    if time.monotonic() < deadline:
                        continue
                    # The driver ignored the interruption. Leave it behind.
                    with self._lock:
                        if self._threads.get(target) is thread:
                            self._threads.pop(target).stop()
                    call.timed_out = call.timed_out or seconds
                    call.check()
        finally:
            with self._lock:
                thread.pending -= 1
                thread.used = time.monotonic()

    def _message(self, error, target):
        """What went wrong, without the address or the user of the connection."""
        if isinstance(error, (AgentError, AgentAccessError)):
            return str(error)
        if getattr(error, "code", "") == "connection_unavailable":
            return text("O servidor desta conexão não atendeu. Confira se o serviço está no ar e verifique o endereço e a rede.",
                        "The server of this connection did not answer. Check that the service is running, and check the address and the network.")
        from .errors import format_error
        try:
            config = self._catalog(target.folder)._find("connections", target.identifier)["config"]
        except KeyError:
            config = {}
        return without_address(format_error(error)["message"], config)

    def _ask(self, action, target, operation, *, call=None, seconds, sql=""):
        """Run in the thread of the connection, and note it for the person."""
        call, started, failure, result = call or AgentCall(), time.monotonic(), None, {}
        try:
            result = self._run(target, operation, call, seconds)
            return result
        except KeyboardInterrupt:
            call.cancel()
            failure = "cancelled"
            raise
        except (AgentError, AgentAccessError) as error:
            failure = str(error)
            raise
        except Exception as error:
            failure = self._message(error, target)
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
        limit = min(max_rows or access["max_rows"], access["max_rows"])
        longest = 4_000 if max_characters else None

        def read(session):
            columns, rows, more = _read_rows(session, checked, limit, access["timeout_seconds"])
            names = _column_names(columns)
            shown, size = [], 0
            for row in rows:
                values = [cell(value, longest) for value in row]
                if max_characters:
                    size += len(json.dumps(values, ensure_ascii=False)) + 1
                    if size > max_characters and shown:
                        more = True
                        break
                shown.append(values)
            return {"columns": names, "rows": shown, "row_count": len(shown), "truncated": more}
        return self._ask("query", target, read, call=call, seconds=access["timeout_seconds"], sql=checked)

    def export(self, connection, sql, path, *, database=None, container=None, call=None):
        """Write every row to a new file. An existing file is never replaced."""
        target, access = self._target(connection, database, container)
        destination, export_format = _destination(path)
        checked = self._checked("export", target, sql)

        seconds = max(EXPORT_SECONDS, access["timeout_seconds"])

        def write(session):
            return _export(session, checked, destination, export_format, seconds)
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


def _read_rows(session, sql, limit, seconds):
    if not session.documents:
        from .read_only_cursor import read_only_cursor
        with read_only_cursor(session.connector, sql, seconds) as reader:
            rows = reader.fetch(limit + 1)
            return reader.columns, rows[:limit], len(rows) > limit
    from .document_connector import converted
    documents = []
    with closing(session.connector.iter_batches(sql)) as batches:
        for batch in batches:
            documents.extend(converted(item) for item in batch)
            if len(documents) > limit:
                break
    columns = session.connector.columns or list(dict.fromkeys(name for item in documents[:limit] for name in item))
    return columns, [[item.get(name) for name in columns] for item in documents[:limit]], len(documents) > limit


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


def _export(session, sql, destination, export_format, seconds):
    with destination.open("xb"):
        pass  # Reserve the name. Nobody else can take it while the rows arrive.
    partial = destination.with_name(f".{destination.name}.partial{destination.suffix}")
    try:
        rows = _write_export(session, sql, partial, export_format, seconds)
        os.replace(partial, destination)
    except BaseException:
        partial.unlink(missing_ok=True)
        destination.unlink(missing_ok=True)
        raise
    return {"path": str(destination), "format": export_format, "row_count": rows, "bytes": destination.stat().st_size,
            **({"delimiter": CSV_OPTIONS["sep"]} if export_format == "csv" else {})}


def _write_export(session, sql, partial, export_format, seconds):
    if session.documents and export_format != "xlsx":
        written = session.connector.stream_query_to_files(sql, base_path=partial, export_format=export_format,
                                                          csv_options=CSV_OPTIONS)
        return sum(written.row_counts)
    if export_format == "xlsx":
        return _write_excel(session, sql, partial, seconds)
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


def _write_excel(session, sql, partial, seconds):
    import pandas as pd
    from .export_control import ExportControl
    from .export_formats import write_file
    columns, rows, more = _read_rows(session, sql, EXCEL_ROWS, seconds)
    if more:
        raise AgentError(text("O resultado não cabe em uma planilha do Excel. Use .csv ou .parquet.",
                              "The result does not fit in an Excel sheet. Use .csv or .parquet."))
    frame = pd.DataFrame([list(row) for row in rows], columns=_column_names(columns), dtype=object)
    write_file(frame, partial, "xlsx", {}, ExportControl(len(frame)))
    return len(frame)
