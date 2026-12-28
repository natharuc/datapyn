"""With execute, agents run what the user of the connection may run, and learn what was saved."""

from contextlib import closing
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pandas as pd
import pytest

from datapyn_runtime import agent_activity, agent_service
from datapyn_runtime.agent_access import AgentAccessError, write_access
from datapyn_runtime.agent_service import AgentCall, AgentCancelled, AgentError, AgentService, AgentTimeout
from datapyn_runtime.read_only_cursor import WriteRefusedError
from src.database.connection_recovery import ConnectionLostError

NUMBERS = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < {}) SELECT x FROM n"
ENDLESS = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n"
UNDONE = "A transação aberta foi desfeita. Só o que rodou fora dela pode ter ficado gravado."
CHECK = "O que rodou antes do erro pode já estar gravado. Confira antes de repetir."


@pytest.fixture
def folder(tmp_path):
    with closing(sqlite3.connect(tmp_path / "loja.db")) as database:
        database.executescript("CREATE TABLE itens (id INTEGER PRIMARY KEY, nome TEXT); INSERT INTO itens VALUES (1, 'a'), (2, 'b'), (3, 'c')")
    (tmp_path / "connections.json").write_text(json.dumps({"version": 1, "groups": [], "connections": [
        {"id": "c1", "name": "Loja", "config": {"db_type": "sqlite", "database": str(tmp_path / "loja.db")}},
        {"id": "c2", "name": "ERP", "config": {"db_type": "sqlserver", "host": "db.interno.test", "username": "erp_app", "database": "erp"}},
        {"id": "c3", "name": "Notas", "config": {"db_type": "mongodb", "host": "db.interno.test", "database": "notas"}},
        {"id": "c4", "name": "Folha", "config": {"db_type": "sqlite", "database": str(tmp_path / "loja.db")}}]}), encoding="utf-8")
    write_access({"enabled": True, "connections": ["c1", "c2", "c3"], "locale": "pt-BR"}, tmp_path)
    return tmp_path


@pytest.fixture
def start(folder):
    services = []

    def start(connect=None):
        services.append(AgentService(channel="mcp", client="teste", connect=connect, workspace=lambda: folder))
        return services[-1]
    yield start
    for service in services:
        service.close(wait=5)


@pytest.fixture
def service(start):
    return start()


@pytest.fixture
def saved(folder):
    """What anyone else sees in the file."""
    def saved(sql="SELECT id FROM itens ORDER BY id"):
        with closing(sqlite3.connect(folder / "loja.db")) as database:
            rows = database.execute(sql).fetchall()
        return [row[0] if len(row) == 1 else row for row in rows]
    return saved


class Server:
    """A session in a server. run(sql) does what the test wants and gives the frames of the results."""
    db_type = "sqlserver"

    def __init__(self, run, commands=()):
        self.run, self.commands, self.result_reader = run, commands, None

    def execute_query(self, sql):
        return self.run(sql)

    def get_last_command_results(self):
        return [{"statement_index": index, "command": command, "rows_affected": rows} for index, (command, rows) in enumerate(self.commands, 1)]

    def get_transaction_state(self):
        return {"pending": False}

    def disconnect(self):
        pass


def test_every_change_is_saved_and_counted(service, saved):
    for sql, command, rows in (("INSERT INTO itens (nome) VALUES ('d'), ('e')", "INSERT", 2), ("UPDATE itens SET nome = 'z' WHERE id > 3", "UPDATE", 2),
                               ("DELETE FROM itens WHERE id = 1", "DELETE", 1), ("DELETE FROM itens WHERE id = 1", "DELETE", 0)):
        assert service.execute("Loja", sql) == {"commands": [{"statement": 1, "command": command, "rows_affected": rows}], "results": []}
    assert saved("SELECT id, nome FROM itens ORDER BY id") == [(2, "b"), (3, "c"), (4, "z"), (5, "z")]
    for sql, command in (("CREATE TABLE notas (n INT)", "CREATE"), ("ALTER TABLE notas ADD texto TEXT", "ALTER"), ("CREATE INDEX i ON notas (n)", "CREATE"),
                         ("DROP TABLE itens", "DROP"), ("VACUUM", "VACUUM")):
        assert service.execute("Loja", sql) == {"commands": [{"statement": 1, "command": command}], "results": []}
    # What the reading session knew about the tables is read again.
    assert [table["name"] for table in service.tables("Loja")["tables"]] == ["notas"]
    service.execute("Loja", "CREATE TABLE outra (a)")
    assert [table["name"] for table in service.tables("Loja")["tables"]] == ["notas", "outra"]
    with pytest.raises(AgentAccessError, match="não está liberada"):
        service.execute("Folha", "DROP TABLE notas")
    with pytest.raises(AgentError, match="Escreva o comando"):
        service.execute("Loja", " ")


def test_a_script_gives_every_result_and_what_ran(service, saved):
    script = """INSERT INTO itens VALUES (4, 'd'); INSERT INTO itens VALUES (5, 'e');
        SELECT id FROM itens WHERE id > 3; UPDATE itens SET nome = 'x' RETURNING id AS mudou; DROP TABLE itens"""
    assert service.execute("Loja", script) == {
        "commands": [{"statement": 1, "command": "INSERT", "until": 2, "rows_affected": 2}, {"statement": 4, "command": "UPDATE", "rows_affected": 5},
                     {"statement": 5, "command": "DROP"}],
        "results": [{"columns": ["id"], "rows": [[4], [5]], "row_count": 2, "truncated": False},
                    {"columns": ["mudou"], "rows": [[1], [2], [3], [4], [5]], "row_count": 5, "truncated": False}]}
    assert saved("SELECT count(*) FROM sqlite_master") == [0]


def test_a_script_of_thousands_of_commands_has_a_short_answer(service, saved):
    script = "BEGIN;" + "".join(f"INSERT INTO itens VALUES ({index}, 'x'); DELETE FROM itens WHERE id = {index};" for index in range(100, 400)) + "COMMIT"
    commands = service.execute("Loja", script)["commands"]
    assert len(commands) == 101 and commands[50] == {"omitted": 502} and commands[0]["command"] == "BEGIN" and commands[-1]["command"] == "COMMIT"
    assert saved() == [1, 2, 3]


def test_an_error_says_what_may_be_saved(service, saved):
    answer = service.execute("Loja", "INSERT INTO itens VALUES (4, 'd'); SELECT 1 AS um; INSERT INTO itens VALUES (1, 'x'); INSERT INTO itens VALUES (5, 'e')")
    assert "UNIQUE" in answer["error"] and answer["note"] == CHECK
    assert answer["commands"] == [{"statement": 1, "command": "INSERT", "rows_affected": 1}] and answer["results"][0]["rows"] == [[1]]
    assert saved() == [1, 2, 3, 4]
    # Alone, a statement that failed changed nothing.
    for sql, message in (("INSERT INTO itens VALUES (9, 'x'), (1, 'x')", "UNIQUE"), ("DROP TABLE nada", "no such table"), ("SELECT * FROM nada", "no such table")):
        with pytest.raises(AgentError, match=message) as caught:
            service.execute("Loja", sql)
        assert "gravado" not in str(caught.value)
    assert saved() == [1, 2, 3, 4]


def test_a_transaction_left_open_is_undone(service, saved):
    answer = service.execute("Loja", "BEGIN; DELETE FROM itens")
    assert answer["commands"][1] == {"statement": 2, "command": "DELETE", "rows_affected": 3}
    assert answer["note"].startswith("A transação ficou aberta e foi desfeita.") and "error" not in answer
    answer = service.execute("Loja", "INSERT INTO itens VALUES (4, 'd'); BEGIN; DELETE FROM itens; INSERT INTO nada VALUES (1); COMMIT")
    assert "no such table" in answer["error"] and answer["note"] == UNDONE
    assert saved() == [1, 2, 3, 4]
    assert "note" not in service.execute("Loja", "BEGIN; DELETE FROM itens WHERE id > 1; COMMIT")
    assert saved() == [1]


def test_every_call_has_a_session_of_its_own(service, saved):
    assert service.execute("Loja", "CREATE TEMP TABLE rascunho (a); INSERT INTO rascunho VALUES (1); SELECT a FROM rascunho")["results"][0]["rows"] == [[1]]
    with pytest.raises(AgentError, match="no such table"):
        service.execute("Loja", "INSERT INTO rascunho VALUES (2)")
    service.execute("Loja", "PRAGMA foreign_keys = OFF")
    # query stays unable to write, whatever ran before it.
    with pytest.raises(ValueError, match="use execute"):
        service.query("Loja", "DELETE FROM itens")
    assert service.query("Loja", "SELECT count(*) FROM itens")["rows"] == [[3]]


def test_the_rows_nobody_asked_for_stay_in_the_database(service, folder):
    assert service.execute("Loja", NUMBERS.format(10 ** 12), max_rows=2) == {
        "commands": [], "results": [{"columns": ["x"], "rows": [[1], [2]], "row_count": 2, "truncated": True}]}
    write_access({"max_rows": 3}, folder)
    answer = service.execute("Loja", f"{NUMBERS.format(10 ** 12)}; SELECT id FROM itens; UPDATE itens SET nome = 'x'", max_rows=50)
    assert [(result["row_count"], result["truncated"]) for result in answer["results"]] == [(3, True), (3, False)]
    assert answer["commands"] == [{"statement": 3, "command": "UPDATE", "rows_affected": 3}]
    short = service.execute("Loja", "SELECT id, hex(zeroblob(9000)) AS x FROM itens; SELECT 1", max_characters=9_000)
    assert [result["row_count"] for result in short["results"]] == [1, 0], "all the results share the size of the answer"


def test_a_slow_script_stops_at_the_limit_and_says_what_stayed(service, folder, saved):
    write_access({"timeout_seconds": 1}, folder)
    started = time.monotonic()
    answer = service.execute("Loja", f"INSERT INTO itens VALUES (4, 'd'); {ENDLESS}; INSERT INTO itens VALUES (5, 'e')")
    assert answer["error"].startswith("O comando passou do limite de 1 s e foi interrompido.") and answer["note"] == CHECK
    assert answer["commands"] == [{"statement": 1, "command": "INSERT", "rows_affected": 1}]
    with pytest.raises(AgentTimeout, match="limite de 1 s"):
        service.execute("Loja", ENDLESS)
    assert time.monotonic() - started < 12 and saved() == [1, 2, 3, 4]


def test_a_script_can_be_cancelled(service, saved):
    call, errors = AgentCall(), []

    def ask():
        try:
            service.execute("Loja", f"INSERT INTO itens VALUES (4, 'd'); {ENDLESS}; INSERT INTO itens VALUES (5, 'e')", call=call)
        except Exception as error:
            errors.append(type(error))
    thread = threading.Thread(target=ask)
    thread.start()
    time.sleep(.5)
    call.cancel()
    thread.join(10)
    assert errors == [AgentCancelled] and saved() == [1, 2, 3, 4]
    assert service.execute("Loja", "DELETE FROM itens WHERE id = 4")["commands"][0]["rows_affected"] == 1


def test_changes_wait_for_their_turn_and_the_wait_is_not_counted(start, folder, monkeypatch):
    monkeypatch.setattr(agent_service, "CONNECT_SECONDS", -20)  # So a call has only the time of the settings.
    running, finish, order, answers = threading.Event(), threading.Event(), [], []

    def run(sql):
        order.append(sql)
        if sql == "primeiro":
            running.set()
            assert finish.wait(20)
        return pd.DataFrame()
    service = start(lambda config: Server(run, [("UPDATE", 1)]))
    ask = [threading.Thread(target=lambda sql=sql: answers.append(service.execute("ERP", sql))) for sql in ("primeiro", "segundo")]
    ask[0].start()
    assert running.wait(20)
    write_access({"timeout_seconds": 1}, folder)
    ask[1].start()
    time.sleep(1.5)
    assert order == ["primeiro"]
    finish.set()
    for thread in ask:
        thread.join(20)
    assert order == ["primeiro", "segundo"] and [answer["commands"][0]["command"] for answer in answers] == ["UPDATE", "UPDATE"]


def test_a_call_whose_connection_was_closed_before_it_started_never_runs(start, folder):
    running, finish, order, failures = threading.Event(), threading.Event(), [], []

    def run(sql):
        order.append(sql)
        running.set()
        assert finish.wait(20)
        return pd.DataFrame()

    def ask(sql):
        try:
            service.execute("ERP", sql)
        except AgentError as error:
            failures.append(str(error))
    service = start(lambda config: Server(run))
    first, second = (threading.Thread(target=ask, args=(sql,)) for sql in ("primeiro", "segundo"))
    first.start()
    assert running.wait(20)
    second.start()
    time.sleep(.3)
    write_access({"connections": ["c1"]}, folder)
    service.connections()  # Any request applies the new choice.
    second.join(10)
    assert order == ["primeiro"] and "nada rodou" in failures[0]
    finish.set()
    first.join(10)


@pytest.mark.parametrize("submitted", [True, False])
def test_a_lost_connection_never_repeats_what_may_have_run(start, submitted):
    opened = []

    def connect(config):
        # The server saves each statement as it runs.
        assert config["automatic_transactions"] is False
        opened.append(config)

        def run(sql):
            if len(opened) == 1:
                raise ConnectionLostError(submitted=submitted)
            return pd.DataFrame()
        return Server(run, [("UPDATE", 1)])
    service = start(connect)
    if submitted:
        with pytest.raises(AgentError, match="O comando não foi repetido"):
            service.execute("ERP", "UPDATE t SET a = 1")
        assert len(opened) == 1
    else:
        assert service.execute("ERP", "UPDATE t SET a = 1")["commands"][0]["rows_affected"] == 1
        assert len(opened) == 2


def test_an_idle_session_never_keeps_a_database_in_use(service):
    service.query("Loja", "SELECT 1")
    [reader] = service._threads.values()
    assert reader.session is not None
    service.execute("Loja", "UPDATE itens SET nome = 'x'")
    assert reader.is_alive()
    with pytest.raises(AgentError, match="syntax"):
        service.execute("Loja", "DROP DATABASE loja")
    assert not reader.is_alive() and reader.session is None


def test_a_query_that_writes_runs_as_a_change(service, saved, monkeypatch):
    # A function may write inside a SELECT, and only the server knows it.
    def refuse(session, sql, *_, **__):
        raise WriteRefusedError("Esta consulta altera dados, e aqui só se lê. Para rodar, use execute.")
    monkeypatch.setattr(agent_service, "_read", refuse)
    with pytest.raises(AgentError, match="use execute"):
        service.query("Loja", "SELECT grava()")
    assert service.execute("Loja", "SELECT 7 AS n")["results"][0]["rows"] == [[7]]


def test_documents_are_only_read(start):
    asked = []

    def read(sql):
        asked.append(sql)
        yield [{"a": 1}, {"a": 2, "b": 3}]

    def connect(config):
        assert config["automatic_transactions"] is True
        return SimpleNamespace(db_type="mongodb", columns=None, iter_batches=read, disconnect=lambda: None)
    assert start(connect).execute("Notas", "SELECT * FROM notas") == {
        "commands": [], "results": [{"columns": ["a", "b"], "rows": [[1, None], [2, 3]], "row_count": 2, "truncated": False}]}
    assert asked == ["SELECT * FROM notas"]


def test_documents_stop_with_the_size_of_the_answer(start):
    given = []

    def read(sql):
        while True:
            given.append(1)
            yield [{"id": len(given) * 100 + index, "texto": "x" * 9_000, "campo": {"a": index}} for index in range(100)]
    service = start(lambda config: SimpleNamespace(db_type="mongodb", columns=None, iter_batches=read, disconnect=lambda: None))
    result = service.query("Notas", "SELECT * FROM notas", max_rows=5_000_000, max_characters=2_000_000)
    assert result["truncated"] is True and 480 < result["row_count"] < 500 and len(given) == 5
    assert len(json.dumps(result["rows"])) <= 2_100_000 and result["rows"][-1][1].endswith("… (+5000)")
    del given[:]
    assert service.query("Notas", "SELECT * FROM notas", max_rows=250)["row_count"] == 250 and len(given) == 3


def test_a_long_result_goes_out_in_parts(service, saved):
    parts = []
    call = AgentCall(lambda result, rows: parts.append((result["columns"], len(rows), rows[:1], threading.current_thread())))
    answer = service.execute("Loja", f"{NUMBERS.format(12_000)}; UPDATE itens SET nome = 'x'; SELECT id FROM itens WHERE id < 0", call=call)
    here = threading.current_thread()
    assert parts == [(["x"], 5_000, [[1]], here), (["x"], 5_000, [[5_001]], here), (["x"], 2_000, [[10_001]], here), (["id"], 0, [], here)]
    assert answer["results"] == [{"columns": ["x"], "row_count": 12_000, "truncated": False}, {"columns": ["id"], "row_count": 0, "truncated": False}]
    assert saved("SELECT DISTINCT nome FROM itens") == ["x"]


def test_a_receiver_that_fails_stops_the_script(service, saved):
    def fail(result, rows):
        raise OSError("cano fechado")
    call, started = AgentCall(fail), time.monotonic()
    with pytest.raises(AgentError, match="cano fechado"):
        service.execute("Loja", f"{NUMBERS.format(10 ** 12)}; DELETE FROM itens", call=call)
    assert call.cancelled and time.monotonic() - started < 10
    assert service.execute("Loja", "SELECT count(*) FROM itens")["results"][0]["rows"] == [[3]]
    assert saved() == [1, 2, 3]


def test_the_person_sees_what_changed_but_no_password(service, folder):
    service.execute("Loja", "INSERT INTO itens (nome) VALUES ('d'), ('e')")
    with pytest.raises(AgentError):
        service.execute("Loja", "CREATE USER ana IDENTIFIED BY 'segredo1'")
    service.execute("Loja", "INSERT INTO itens (nome) VALUES ('f'); INSERT INTO nada VALUES ('g')")
    failed, refused, worked = agent_activity.recent(folder)
    assert worked["action"] == "execute" and worked["row_count"] == 2 and worked["error"] is None and worked["client"] == "teste"
    assert refused["sql"] == "CREATE USER ana IDENTIFIED BY '***'" and "syntax" in refused["error"]
    assert failed["row_count"] == 1 and "no such table" in failed["error"]


@pytest.mark.parametrize("sql, shown", [
    ("CREATE LOGIN ana WITH PASSWORD = N'a''b', CHECK_POLICY = OFF", "CREATE LOGIN ana WITH PASSWORD = N'***', CHECK_POLICY = OFF"),
    ("ALTER LOGIN ana WITH PASSWORD = 0x0200AB HASHED", "ALTER LOGIN ana WITH PASSWORD = '***' HASHED"),
    ("ALTER ROLE ana PASSWORD 'abc' VALID UNTIL '2030-01-01'", "ALTER ROLE ana PASSWORD '***' VALID UNTIL '2030-01-01'"),
    ("CREATE USER ana IDENTIFIED WITH caching_sha2_password BY 'abc'", "CREATE USER ana IDENTIFIED WITH caching_sha2_password BY '***'"),
    ('SET PASSWORD FOR ana = "abc"', "SET PASSWORD FOR ana = '***'"),
    ("CREATE CREDENTIAL c WITH IDENTITY = 'u', SECRET = 'abc'", "CREATE CREDENTIAL c WITH IDENTITY = 'u', SECRET = '***'"),
    ("OPTIONS (user 'u', password 'abc')", "OPTIONS (user 'u', password '***')"),
    ("SELECT dblink('host=h password=abc dbname=d', 'SELECT 1')", "SELECT dblink('host=h password=*** dbname=d', 'SELECT 1')"),
    ("UPDATE usuarios SET senha = 'abc' WHERE id = 1", "UPDATE usuarios SET senha = '***' WHERE id = 1"),
    ("CREATE USER ana PASSWORD 'cortad", "CREATE USER ana PASSWORD '***'"),
    ("SELECT password, token FROM t WHERE nome = 'ana'", "SELECT password, token FROM t WHERE nome = 'ana'"),
])
def test_the_record_hides_passwords(sql, shown):
    assert agent_activity.without_secrets(sql) == shown


def test_hiding_passwords_is_quick():
    started = time.monotonic()
    for sql in ("password = '" + "\\" * 4_000 + "x" * 4_000, "password" * 1_000, "password for " * 600, "a_" * 4_000, "identified with " * 500):
        agent_activity.without_secrets(sql)
    assert time.monotonic() - started < 8
