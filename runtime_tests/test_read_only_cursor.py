"""The read-only session as the servers see it, with the real drivers.

Small PostgreSQL and MySQL endpoints on loopback speak enough of each protocol
to show which statements arrive, how many rows leave and what a stop does.
"""

import itertools
import json
import os
import re
import socketserver
import struct
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from datapyn_runtime import read_only_cursor as module
from datapyn_runtime.agent_access import write_access
from datapyn_runtime.agent_service import AgentError, AgentService, AgentTimeout
from datapyn_runtime.connection_catalog import ConnectionCatalog
from datapyn_runtime.database import connect
from datapyn_runtime.read_only_cursor import WriteRefusedError, read_only_cursor


class Wire(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, handler, refuse=None):
        self.statements, self.sent, self.sessions = [], 0, 0
        self.interrupted, self.dropped = threading.Event(), threading.Event()
        self.refuse = refuse or {}
        super().__init__(("127.0.0.1", 0), handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self):
        return self.server_address[1]

    def close(self):
        self.interrupted.set()
        self.shutdown()
        self.server_close()

    def handle_error(self, request, client_address):
        """A driver that hangs up is part of these tests."""
        self.dropped.set()


class PostgresHandler(socketserver.StreamRequestHandler):
    def send(self, kind, payload=b""):
        self.wfile.write(kind + struct.pack("!I", len(payload) + 4) + payload)

    def done(self, tag):
        self.send(b"C", tag.encode() + b"\0")

    def rows(self, names, rows):
        self.send(b"T", struct.pack("!h", len(names)) + b"".join(
            name.encode() + b"\0" + struct.pack("!IhIhih", 0, 0, 25, -1, -1, 0) for name in names))
        for row in rows:
            values = [str(value).encode() for value in row]
            self.send(b"D", struct.pack("!h", len(values)) + b"".join(struct.pack("!i", len(value)) + value for value in values))
        self.done(f"SELECT {len(rows)}")

    def handle(self):
        while True:
            size, code = struct.unpack("!II", self.rfile.read(8))
            if code == 80877103:
                self.wfile.write(b"N")
            elif code == 80877102:
                self.server.interrupted.set()
                return
            else:
                self.rfile.read(size - 8)
                break
        self.server.sessions += 1
        self.send(b"R", struct.pack("!I", 0))
        for name, value in {"server_version": "16.2", "server_encoding": "UTF8", "client_encoding": "UTF8",
                            "DateStyle": "ISO, MDY", "integer_datetimes": "on", "standard_conforming_strings": "on"}.items():
            self.send(b"S", f"{name}\0{value}\0".encode())
        self.send(b"K", struct.pack("!II", 7, 7))
        state, position = b"I", 0
        self.send(b"Z", state)
        while self.rfile.read(1) == b"Q":
            sql = self.rfile.read(struct.unpack("!I", self.rfile.read(4))[0] - 4)[:-1].decode()
            self.server.statements.append(sql)
            low = " ".join(sql.lower().split()).rstrip(";")
            failed = next((error for part, error in self.server.refuse.items() if part in low), None)
            if low.startswith("begin"):
                state = b"T"
                self.done("BEGIN")
            elif low in {"rollback", "commit"}:
                state = b"I"
                self.done(low.upper())
            elif failed:
                state = b"E"
                self.send(b"E", b"".join(part.encode() + b"\0" for part in ("SERROR", *failed)) + b"\0")
            elif low.startswith("set "):
                self.done("SET")
            elif low.startswith("declare"):
                self.slow = "pg_sleep" in low
                self.done("DECLARE CURSOR")
            elif low.startswith("fetch forward"):
                if self.slow:
                    self.server.interrupted.wait(20)
                    state = b"E"
                    self.send(b"E", b"SERROR\0C57014\0Mcanceling statement due to user request\0\0")
                else:
                    count = min(int(low.split()[2]), 1_000 - position)
                    self.rows(["id", "nome"], [(index, f"Item {index}") for index in range(position, position + count)])
                    position += count
                    self.server.sent += count
            elif low.startswith("close"):
                position = 0
                self.done("CLOSE CURSOR")
            elif low.startswith("explain"):
                self.rows(["QUERY PLAN"], [["Seq Scan on itens"]])
            elif "version()" in low:
                self.rows(["version"], [["PostgreSQL 16.2, compiled for tests"]])
            elif "isolation level" in low or "standard_conforming_strings" in low or low.startswith("select"):
                self.rows(["value"], [] if "pg_type" in low else [["read committed" if "isolation" in low else "on"]])
            else:
                raise AssertionError(sql)
            self.send(b"Z", state)


class MySQLHandler(socketserver.StreamRequestHandler):
    def packet(self, payload):
        self.wfile.write(struct.pack("<I", len(payload))[:3] + bytes([self.sequence]) + payload)
        self.sequence = (self.sequence + 1) % 256

    def command(self):
        header = self.rfile.read(4)
        self.sequence = header[3] + 1 if len(header) == 4 else 0
        return self.rfile.read(int.from_bytes(header[:3], "little"))

    def ok(self):
        self.packet(b"\x00\x00\x00\x02\x00\x00\x00")

    def error(self, number, message):
        self.packet(b"\xff" + struct.pack("<H", number) + b"#HY000" + message.encode())

    def rows(self, names, rows):
        def text(value):
            data = str(value).encode()
            return bytes([len(data)]) + data
        self.packet(bytes([len(names)]))
        for name in names:
            self.packet(b"\x03def\x00\x00\x00" + text(name) + text(name) + b"\x0c" + struct.pack("<HIBHBH", 45, 255, 253, 0, 0, 0))
        self.packet(b"\xfe\x00\x00\x02\x00")
        for row in rows:
            self.packet(b"".join(map(text, row)))
        self.packet(b"\xfe\x00\x00\x02\x00")

    def handle(self):
        self.server.sessions += 1
        self.sequence, capabilities = 0, 0x000F_A20D
        self.packet(b"\x0a8.0.36\x00" + struct.pack("<I", 7) + b"12345678\x00" + struct.pack("<H", capabilities & 0xFFFF) + b"\x2d\x02\x00"
                    + struct.pack("<H", capabilities >> 16) + b"\x15" + bytes(10) + b"901234567890\x00mysql_native_password\x00")
        self.command()
        self.ok()
        while (command := self.command()) and command[:1] != b"\x01":
            if command[:1] != b"\x03":
                self.ok()
                continue
            sql = command[1:].decode()
            self.server.statements.append(sql)
            low = " ".join(sql.lower().split())
            failed = next((error for part, error in self.server.refuse.items() if part in low), None)
            if failed:
                self.error(*failed)
            elif low.startswith("kill"):
                self.server.interrupted.set()
                self.ok()
            elif "sleep(" in low:
                self.server.interrupted.wait(20)
                self.error(1317, "Query execution was interrupted")
            elif "from itens" in low:
                total = int(re.search(r"limit (\d+)", low)[1]) if "limit" in low else None
                self.server.dropped.clear()

                def generate():
                    for index in itertools.count() if total is None else range(total):
                        self.server.sent += 1
                        yield index, f"Item {index} " + "x" * 200
                self.rows(["id", "nome"], generate())
            elif low.startswith("select"):
                self.rows(["value"], [[7 if "connection_id" in low else 0 if "lower_case" in low else
                                       "8.0.36" if "version" in low else "REPEATABLE-READ"]])
            else:
                self.ok()


@pytest.fixture
def server():
    opened = []

    def start(handler, **options):
        opened.append(Wire(handler, **options))
        return opened[-1]
    yield start
    for wire in opened:
        wire.close()


@pytest.fixture
def ask(tmp_path):
    """The service with one released connection, which really opens the endpoint."""
    services = []

    def start(wire, db_type, seconds=10):
        catalog = ConnectionCatalog(tmp_path / "connections.json")
        saved = catalog.save_connection({"name": "Base", "config": {
            "db_type": db_type, "host": "127.0.0.1", "port": wire.port, "username": "leitor", "database": "loja"}})
        write_access({"enabled": True, "connections": [saved["id"]], "timeout_seconds": seconds, "locale": "pt-BR"}, tmp_path)
        services.append(AgentService(channel="mcp", connect=lambda config: connect({**config, "password": "x"}), workspace=lambda: tmp_path))
        return services[-1]
    yield start
    for service in services:
        service.close(wait=5)


def after_connect(wire, first):
    position = next(index for index, sql in enumerate(wire.statements) if sql.startswith(first))
    return wire.statements[position:]


def test_postgres_reads_through_a_cursor_in_a_read_only_transaction(server, ask):
    wire = server(PostgresHandler)
    service = ask(wire, "postgresql", seconds=9)
    result = service.query("Base", "SELECT id, nome FROM itens", max_rows=3)
    assert result == {"columns": ["id", "nome"], "rows": [["0", "Item 0"], ["1", "Item 1"], ["2", "Item 2"]],
                      "row_count": 3, "truncated": True}
    assert after_connect(wire, "SET TRANSACTION READ ONLY") == [
        "SET TRANSACTION READ ONLY", "SET LOCAL standard_conforming_strings = on", "SET LOCAL statement_timeout = 14000",
        'DECLARE "datapyn_agent" CURSOR WITHOUT HOLD FOR SELECT id, nome FROM itens',
        'FETCH FORWARD 4 FROM "datapyn_agent"', 'CLOSE "datapyn_agent"', "ROLLBACK"]
    assert wire.sent == 4
    # The same session serves the next one. EXPLAIN cannot be the query of a cursor.
    assert service.query("Base", "EXPLAIN SELECT 1")["rows"] == [["Seq Scan on itens"]]
    assert wire.sessions == 1 and wire.statements[-1] == "ROLLBACK"
    # With execute, a query is as light, and what the server still lets it do is kept.
    assert service.execute("Base", "SELECT id FROM itens", max_rows=1)["results"][0]["row_count"] == 1
    assert wire.statements[-3:] == ['FETCH FORWARD 2 FROM "datapyn_agent"', 'CLOSE "datapyn_agent"', "COMMIT"] and wire.sessions == 1


def test_postgres_stops_a_slow_query_on_the_server(ask):
    # psycopg2 keeps the interpreter for itself while it cancels, so this
    # endpoint only answers from another process.
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    with subprocess.Popen([sys.executable, __file__], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                          env=environment) as process:
        service = ask(SimpleNamespace(port=int(process.stdout.readline())), "postgresql", seconds=1)
        started = time.monotonic()
        with pytest.raises(AgentTimeout):
            service.query("Base", "SELECT pg_sleep(60)")
        assert time.monotonic() - started < 8
        assert service.query("Base", "SELECT id FROM itens", max_rows=1)["row_count"] == 1
        process.stdin.close()
        seen = json.loads(process.stdout.readline())
    assert seen == {"interrupted": True, "sessions": 1}


def test_a_postgres_error_reaches_the_agent_without_the_statement(server, ask):
    wire = server(PostgresHandler, refuse={"from sumiu": ("C42P01", 'Mrelation "sumiu" does not exist', "P15")})
    service = ask(wire, "postgresql")
    with pytest.raises(AgentError, match='relation "sumiu" does not exist') as caught:
        service.query("Base", "SELECT 'segredo' FROM sumiu")
    assert "segredo" not in str(caught.value)
    assert wire.statements[-1] == "ROLLBACK"
    assert service.query("Base", "SELECT 1", max_rows=1)["row_count"] == 1 and wire.sessions == 1


def test_a_function_that_writes_is_refused_and_runs_only_with_execute(server, ask):
    class OnlyInReading(dict):
        def items(self):
            return super().items() if any(sql == "SET TRANSACTION READ ONLY" for sql in wire.statements[-4:]) else ()
    wire = server(PostgresHandler)
    wire.refuse = OnlyInReading({"from grava()": ("C25006", "Mcannot execute INSERT in a read-only transaction")})
    service = ask(wire, "postgresql")
    with pytest.raises(AgentError, match="Esta consulta altera dados, e aqui só se lê. Para rodar, use execute."):
        service.query("Base", "SELECT 1 FROM grava()")
    assert service.execute("Base", "SELECT 1 FROM grava()")["results"][0]["rows"] == [["on"]]
    # It runs once, in a session of its own and with no transaction around it.
    own = wire.statements[len(wire.statements) - wire.statements[::-1].index("ROLLBACK"):]
    assert own[-1] == "SELECT 1 FROM grava()" and own.count("SELECT 1 FROM grava()") == 1 and "BEGIN" not in own
    # And the one that reads is still there, and still only reads.
    sessions = wire.sessions
    assert service.query("Base", "SELECT 1", max_rows=1)["row_count"] == 1
    assert "SET TRANSACTION READ ONLY" in wire.statements[-7:] and wire.statements[-1] == "ROLLBACK" and wire.sessions == sessions


def test_mysql_stops_the_download_with_the_rows_it_wants(server, ask):
    wire = server(MySQLHandler)
    service = ask(wire, "mysql", seconds=9)
    started = time.monotonic()
    result = service.query("Base", "SELECT id, nome FROM itens", max_rows=2)
    assert [row[0] for row in result["rows"]] == ["0", "1"] and result["truncated"] is True
    assert time.monotonic() - started < 8, "it tried to read an endless result to the end"
    assert wire.dropped.wait(5), "the endless result kept coming"
    assert after_connect(wire, "SET SESSION") == [
        "SET SESSION MAX_EXECUTION_TIME = 14000", "START TRANSACTION READ ONLY", "SELECT id, nome FROM itens"]
    # A complete result keeps the session, and nothing stays open in it.
    sessions = wire.sessions
    for _ in range(2):
        assert service.query("Base", "SELECT id FROM itens LIMIT 2", max_rows=5)["row_count"] == 2
    assert wire.sessions == sessions + 1 and wire.statements[-1] == "ROLLBACK"


def test_mysql_kills_a_slow_query(server, ask):
    wire = server(MySQLHandler)
    service = ask(wire, "mysql", seconds=1)
    with pytest.raises(AgentTimeout):
        service.query("Base", "SELECT sleep(60)")
    assert "KILL QUERY 7" in wire.statements


def test_older_and_mariadb_servers_have_their_own_statements(server, ask):
    wire = server(MySQLHandler, refuse={"max_execution_time": (1193, "Unknown system variable 'MAX_EXECUTION_TIME'"),
                                        "read only": (1064, "You have an error in your SQL syntax")})
    assert ask(wire, "mariadb", seconds=9).query("Base", "SELECT id FROM itens LIMIT 1")["row_count"] == 1
    assert after_connect(wire, "SET SESSION") == [
        "SET SESSION MAX_EXECUTION_TIME = 14000", "SET SESSION max_statement_time = 14", "START TRANSACTION READ ONLY",
        "START TRANSACTION", "SELECT id FROM itens LIMIT 1", "ROLLBACK"]


def test_nothing_runs_when_mysql_refuses_the_read_only_transaction(server, ask):
    wire = server(MySQLHandler, refuse={"read only": (1290, "Not allowed")})
    with pytest.raises(AgentError, match="Not allowed"):
        ask(wire, "mysql").query("Base", "SELECT id FROM itens LIMIT 1")
    assert not any("from itens" in sql.lower() for sql in wire.statements)


class Cursor:
    description = [("a", None)]

    def __init__(self, events, rows):
        self.events, self.left = events, rows

    def execute(self, sql, *parameters):
        self.events.append(sql)
        if "falha" in sql:
            raise ValueError("falha")

    def fetchmany(self, size):
        taken = min(size, self.left)
        self.left -= taken
        return [(1,)] * taken

    def close(self):
        self.events.append("close")


def connector(driver, rows=5, lost=False):
    """The parts of a connector whose driver has no endpoint here."""
    events = []
    raw = SimpleNamespace(invalidate=lambda: events.append("invalidate"))
    cursor = Cursor(events, rows)

    def raise_if_lost(error):
        if lost:
            raise ConnectionError("lost") from error
    fake = SimpleNamespace(
        db_type="databricks" if driver == "databricks" else "sqlserver", _query_lock=threading.Lock(), _query_owner=None,
        engine=SimpleNamespace(dialect=SimpleNamespace(driver=driver)),
        validate_connection_for_execution=lambda: events.append("validate"),
        _begin_cancellable_raw_query=lambda: (raw, cursor), _raise_if_connection_lost=raise_if_lost,
        _execute_sqlserver_cursor=lambda cursor, sql, parameters: cursor.execute(sql, *parameters),
        _end_cancellable_raw_query=lambda raw, cursor: events.append("end"))
    return fake, events


@pytest.mark.parametrize("driver, stopped", [
    ("pyodbc", ["close"]), ("datapyn_tds", ["invalidate"]), ("databricks", ["close"])])
def test_the_other_drivers_end_a_partial_read_their_own_way(driver, stopped):
    fake, events = connector(driver)
    with read_only_cursor(fake, "SELECT a FROM t", 5) as reader:
        assert reader.fetch(2) == [(1,), (1,)] and reader.complete is False and reader.columns == ["a"]
        assert fake._query_lock.locked() and fake._query_owner == threading.get_ident()
    assert events == ["validate", "SELECT a FROM t", *stopped, "end"]
    assert not fake._query_lock.locked() and fake._query_owner is None

    fake, events = connector(driver)
    with read_only_cursor(fake, "SELECT a FROM t") as reader:
        assert len(reader.fetch(9)) == 5 and reader.complete is True and reader.fetch(9) == []
    assert "invalidate" not in events


@pytest.mark.parametrize("db_type, error, refused", [
    ("mysql", (1792, "Cannot execute statement in a READ ONLY transaction."), True), ("mariadb", (1792, "x"), True),
    ("mysql", (1064, "syntax"), False), ("sqlserver", (1792, "x"), False)])
def test_only_the_refusal_of_a_change_sends_to_execute(db_type, error, refused):
    assert module._refused_a_write(SimpleNamespace(db_type=db_type), Exception(*error)) is refused
    assert WriteRefusedError.code == "read_only_sql"


@pytest.mark.parametrize("fails", [False, True])
def test_a_sqlserver_query_ends_in_a_rollback(fails):
    """That server has no read-only session, so what a statement did must never be confirmed."""
    from sqlalchemy import create_engine
    from src.database.database_connector import DatabaseConnector, build_sqlalchemy_engine_kwargs
    events, options = [], {}
    session = SimpleNamespace(cursor=lambda: Cursor(events, 5), rollback=lambda: events.append("rollback"),
                              commit=lambda: events.append("commit"), close=lambda: None, closed=False)

    def connect(*_, **given):
        options.update(given)
        return session
    driver = SimpleNamespace(connect=connect, paramstyle="qmark", version="5.2.0", Error=Exception, Cursor=Cursor)
    connector = DatabaseConnector()
    connector.db_type = "sqlserver"
    connector.engine = create_engine("mssql+pyodbc://servidor/loja?driver=x", module=driver, _initialize=False,
                                     **build_sqlalchemy_engine_kwargs("sqlserver", "servidor"))
    try:
        with read_only_cursor(connector, "SELECT falha" if fails else "SELECT a FROM t") as reader:
            assert len(reader.fetch(2)) == 2
    except ValueError:
        assert fails
    assert events[-1] == "rollback" and "commit" not in events
    assert not options.get("autocommit")  # Which pyodbc keeps off unless asked.


def test_a_failure_frees_the_connection_and_a_lost_one_is_named():
    for lost, expected in ((False, ValueError), (True, ConnectionError)):
        fake, events = connector("pyodbc", lost=lost)
        with pytest.raises(expected):
            with read_only_cursor(fake, "SELECT falha"):
                raise AssertionError("must not get here")
        assert events[-1] == "end" and not fake._query_lock.locked()
    from src.database.database_connector import QueryBusyError
    fake, events = connector("pyodbc")
    with fake._query_lock, pytest.raises(QueryBusyError):
        with read_only_cursor(fake, "SELECT 1"):
            pass
    assert events == []


def test_only_queries_go_through_a_postgres_cursor():
    for sql in ("SELECT 1", "with a as (select 1) select * from a", "((VALUES (1)))", "TABLE itens", "\n select 1"):
        assert module._RETURNS_ROWS.match(sql)
    for sql in ("SHOW server_version", "EXPLAIN SELECT 1", "SELECTED"):
        assert not module._RETURNS_ROWS.match(sql)


if __name__ == "__main__":
    endpoint = Wire(PostgresHandler)
    print(endpoint.port, flush=True)
    sys.stdin.read()
    print(json.dumps({"interrupted": endpoint.interrupted.is_set(), "sessions": endpoint.sessions}), flush=True)
