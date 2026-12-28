"""Agents reach only what was released, query only reads, and everything leaves a record."""

import csv
import json
from pathlib import Path
import sqlite3
import threading
import time

import pytest

from datapyn_runtime import agent_activity, agent_service
from datapyn_runtime.agent_access import AgentAccessError, read_access, write_access
from datapyn_runtime.agent_service import SHORT_ANSWER, Answer, AgentCall, AgentCancelled, AgentError, AgentService, AgentTimeout, cell
from datapyn_runtime.agent_sql import ReadOnlySqlError

SLOW = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n"


@pytest.fixture
def folder(tmp_path):
    database = tmp_path / "loja.db"
    with sqlite3.connect(database) as connection:
        connection.executescript("""
            CREATE TABLE clientes (id INTEGER PRIMARY KEY, nome TEXT NOT NULL, uf CHAR(2) DEFAULT 'SP');
            CREATE TABLE pedidos (id INTEGER PRIMARY KEY, cliente_id INT NOT NULL REFERENCES clientes(id), valor DECIMAL(10,2));
            CREATE UNIQUE INDEX ux_pedidos ON pedidos (cliente_id, valor);
            CREATE VIEW total_por_cliente AS SELECT cliente_id, sum(valor) AS total FROM pedidos GROUP BY cliente_id;
        """)
        connection.executemany("INSERT INTO clientes (nome) VALUES (?)", [(f"Cliente {index}",) for index in range(1, 31)])
        connection.executemany("INSERT INTO pedidos (cliente_id, valor) VALUES (?, ?)", [(1, 10.5), (1, 20), (2, 7)])
    connection.close()

    def saved(identifier, name, group=None, **config):
        return {"id": identifier, "name": name, "group_id": group, "config": {"db_type": "sqlite", "database": str(database), **config}}
    (tmp_path / "connections.json").write_text(json.dumps({
        "version": 1, "groups": [{"id": "g1", "name": "Produção"}, {"id": "g2", "name": "Testes"}],
        "connections": [saved("c1", "Loja"), saved("c2", "Vendas", "g1"), saved("c3", "Vendas", "g2"),
                        saved("c4", "Folha", "g1"), saved("c5", "Sumiu", database=str(tmp_path / "nao-existe.db"))],
    }), encoding="utf-8")
    write_access({"enabled": True, "connections": ["c1", "c2", "c3", "c5"], "locale": "pt-BR"}, tmp_path)
    return tmp_path


@pytest.fixture
def service(folder):
    service = AgentService(channel="mcp", client="teste", workspace=lambda: folder)
    yield service
    service.close(wait=5)


def test_access_starts_off_and_a_damaged_file_is_never_a_yes(tmp_path):
    service = AgentService(channel="cli", workspace=lambda: tmp_path)
    assert read_access(tmp_path) == {"enabled": False, "connections": [], "max_rows": 5_000_000, "timeout_seconds": 600}
    with pytest.raises(AgentAccessError, match="Configurações → MCP|Settings → MCP"):
        service.connections()
    assert list(tmp_path.iterdir()) == []
    for damaged in ("{", '{"enabled": "yes"}', '{"enabled": true, "connections": "all"}', '[]'):
        (tmp_path / "agent_access.json").write_text(damaged, encoding="utf-8")
        with pytest.raises(ValueError):
            service.connections()


@pytest.mark.parametrize("changes", [{"enabled": 1}, {"max_rows": 0}, {"max_rows": 5_000_001}, {"max_rows": True},
                                     {"timeout_seconds": 1.5}, {"timeout_seconds": 86_401}, {"connections": [1]}, {"connections": [""]}, "x"])
def test_invalid_settings_are_not_saved(tmp_path, changes):
    with pytest.raises(ValueError):
        write_access(changes, tmp_path)
    assert not (tmp_path / "agent_access.json").exists()


@pytest.mark.parametrize("former, current", [
    ({"max_rows": 1_000, "timeout_seconds": 60}, (5_000_000, 600)), ({"max_rows": 10_000, "timeout_seconds": 3_600}, (5_000_000, 3_600)),
    ({"max_rows": 200, "timeout_seconds": 30}, (200, 30)), ({}, (5_000_000, 600))])
def test_the_limits_that_nobody_chose_follow_the_app(tmp_path, former, current):
    path = tmp_path / "agent_access.json"
    path.write_text(json.dumps({"version": 1, "enabled": True, "connections": ["c1"], **former}), encoding="utf-8")
    access = read_access(tmp_path)
    assert (access["max_rows"], access["timeout_seconds"]) == current and access["connections"] == ["c1"] and access["enabled"] is True
    write_access({"max_rows": 1_000}, tmp_path)  # Now this is a choice.
    write_access({"locale": "en-US"}, tmp_path)
    assert (read_access(tmp_path)["max_rows"], read_access(tmp_path)["timeout_seconds"]) == (1_000, current[1])
    assert ("timeout_seconds" in json.loads(path.read_text(encoding="utf-8"))) is (current[1] != 600)


def test_only_released_connections_appear_without_private_details(service, folder):
    assert service.connections() == {"connections": [
        {"connection": "Loja", "db_type": "sqlite", "database": "loja.db"},
        {"connection": "Produção/Vendas", "db_type": "sqlite", "database": "loja.db", "group": "Produção"},
        {"connection": "Testes/Vendas", "db_type": "sqlite", "database": "loja.db", "group": "Testes"},
        {"connection": "Sumiu", "db_type": "sqlite", "database": "nao-existe.db"},
    ]}
    for reference in ("Loja", "loja", "c1", "producao/vendas"):
        assert service.query(reference, "SELECT 1")["rows"] == [[1]]
    with pytest.raises(AgentError, match="Produção/Vendas, Testes/Vendas"):
        service.query("Vendas", "SELECT 1")
    with pytest.raises(AgentAccessError, match="não está liberada"):
        service.query("Folha", "SELECT 1")
    with pytest.raises(AgentError, match="Liberadas: Loja"):
        service.query("Outra", "SELECT 1")
    with pytest.raises(AgentError):
        service.query(None, "SELECT 1")


def test_changes_in_the_settings_apply_at_once(service, folder):
    assert service.query("Loja", "SELECT 1")["row_count"] == 1
    thread = next(iter(service._threads.values()))
    write_access({"connections": ["c2"]}, folder)
    with pytest.raises(AgentAccessError):
        service.query("Loja", "SELECT 1")
    thread.join(5)
    assert not thread.is_alive() and not service._threads
    write_access({"enabled": False}, folder)
    with pytest.raises(AgentAccessError, match="desligado"):
        service.query("Vendas", "SELECT 1")


def test_a_query_reads_only_the_rows_it_returns(service, folder):
    result = service.query("Loja", "SELECT id, nome FROM clientes ORDER BY id", max_rows=2)
    assert result == {"columns": ["id", "nome"], "rows": [[1, "Cliente 1"], [2, "Cliente 2"]], "row_count": 2, "truncated": True}
    assert service.query("Loja", "SELECT id FROM clientes", max_rows=30)["truncated"] is False
    write_access({"max_rows": 5}, folder)
    assert service.query("Loja", "SELECT id FROM clientes", max_rows=30)["row_count"] == 5
    # A short answer has its values complete. A longer one cuts them, before it leaves rows out.
    write_access({"max_rows": 30}, folder)
    wide = "SELECT id, hex(zeroblob(7000)) AS x FROM clientes"
    short = service.query("Loja", wide, max_characters=SHORT_ANSWER)
    assert [len(row[1]) for row in short["rows"]] == [14_000, 14_000, 4_010, 4_010] and short["rows"][2][1].endswith("… (+10000)")
    assert short["truncated"] is True and len(json.dumps(short["rows"])) <= SHORT_ANSWER + 100
    whole = service.query("Loja", wide, max_characters=10 ** 9)
    assert whole["row_count"] == 30 and whole["truncated"] is False
    # One long row is still better than an empty answer.
    [[value]] = service.query("Loja", "SELECT hex(zeroblob(60000))", max_characters=SHORT_ANSWER)["rows"]
    assert value.startswith("0" * SHORT_ANSWER) and value.endswith("… (+80000)")


def test_nothing_changes_the_database_even_past_the_check(service, folder, monkeypatch):
    for sql in ("DELETE FROM clientes", "INSERT INTO clientes (nome) VALUES ('x')"):
        with pytest.raises(ReadOnlySqlError):
            service.query("Loja", sql)
    monkeypatch.setattr(agent_service, "read_only_sql", lambda sql, db_type: sql)
    for sql in ("DELETE FROM clientes", "CREATE TABLE nova (a)", "DROP TABLE clientes"):
        with pytest.raises(AgentError, match="readonly"):
            service.query("Loja", sql)
    assert service.query("Loja", "SELECT count(*) FROM clientes")["rows"] == [[30]]


def test_a_slow_query_stops_at_the_limit_and_the_connection_survives(service, folder):
    write_access({"timeout_seconds": 1}, folder)
    started = time.monotonic()
    with pytest.raises(AgentTimeout, match="limite de 1 s "):
        service.query("Loja", SLOW)
    assert time.monotonic() - started < 10
    assert service.query("Loja", "SELECT 1")["rows"] == [[1]]


def test_a_call_can_be_cancelled_while_it_runs_or_waits(service):
    running, waiting, errors = AgentCall(), AgentCall(), []

    def ask(call):
        try:
            service.query("Loja", SLOW, call=call)
        except Exception as error:
            errors.append(type(error))
    threads = [threading.Thread(target=ask, args=(call,)) for call in (running, waiting)]
    threads[0].start()
    time.sleep(.4)
    threads[1].start()
    time.sleep(.3)
    waiting.cancel()
    threads[1].join(5)
    assert errors == [AgentCancelled] and threads[0].is_alive()
    running.cancel()
    threads[0].join(10)
    assert errors == [AgentCancelled, AgentCancelled]
    assert service.query("Loja", "SELECT 1")["rows"] == [[1]]


def test_tables_are_found_by_part_of_the_name(service):
    everything = service.tables("Loja")
    assert everything["total"] == 3 and everything["truncated"] is False
    assert everything["tables"][0] == {"schema": "main", "name": "clientes", "type": "table"}
    assert service.tables("Loja", search="PÊDIDO")["tables"] == [{"schema": "main", "name": "pedidos", "type": "table"}]
    assert [item["name"] for item in service.tables("Loja", search="cliente total")["tables"]] == ["total_por_cliente"]
    assert service.tables("Loja", limit=1)["truncated"] is True
    assert service.tables("Loja", schema="outro")["tables"] == []
    assert service.databases("Loja") == {"databases": ["main"]}


def test_a_table_description_has_keys_and_types(service):
    described = service.describe("Loja", "PEDIDOS")
    assert described["table"] == "pedidos" and described["schema"] == "main" and described["type"] == "table"
    assert described["columns"][1] == {"name": "cliente_id", "type": "integer", "nullable": False}
    assert described["primary_key"] == ["id"]
    assert described["foreign_keys"] == [{"columns": ["cliente_id"], "references": "main.clientes", "referenced_columns": ["id"]}]
    assert {"name": "ux_pedidos", "columns": ["cliente_id", "valor"], "unique": True} in described["indexes"]
    assert "definition" not in described
    assert service.describe("Loja", 'main."clientes"')["columns"][2]["default"] == "'SP'"
    assert service.describe("Loja", "total_por_cliente")["definition"].startswith("CREATE VIEW")
    with pytest.raises(AgentError, match="Parecidas: main.pedidos"):
        service.describe("Loja", "pedido")


def test_export_writes_a_new_file_and_never_replaces_one(service, folder, tmp_path):
    target = tmp_path / "saida.csv"
    result = service.export("Loja", "SELECT id, nome FROM clientes ORDER BY id", str(target))
    assert result == {"path": str(target), "format": "csv", "row_count": 30, "bytes": target.stat().st_size, "delimiter": ";"}
    with target.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.reader(stream, delimiter=";"))
    assert rows[0] == ["id", "nome"] and rows[30] == ["30", "Cliente 30"]
    before = target.read_bytes()
    with pytest.raises(AgentError, match="já existe"):
        service.export("Loja", "SELECT 1", str(target))
    assert target.read_bytes() == before

    import pandas as pd
    for suffix, reader in ((".parquet", pd.read_parquet), (".xlsx", pd.read_excel)):
        other = tmp_path / f"saida{suffix}"
        assert service.export("Loja", "SELECT id, nome FROM clientes", str(other))["row_count"] == 30
        assert list(reader(other)["nome"])[:1] == ["Cliente 1"]
    for wrong, message in (("saida.csv", "caminho completo"), (str(tmp_path / "x.exe"), ".parquet"),
                           (str(tmp_path / "nada" / "x.csv"), "pasta não existe"), (None, "caminho completo")):
        with pytest.raises(AgentError, match=message):
            service.export("Loja", "SELECT 1", wrong)


def test_a_failed_export_leaves_no_file(service, tmp_path):
    before = sorted(tmp_path.iterdir())
    with pytest.raises(AgentError, match="no such table"):
        service.export("Loja", "SELECT * FROM inexistente", str(tmp_path / "saida.csv"))
    assert sorted(path for path in tmp_path.iterdir() if "activity" not in path.name) == before


def test_the_columns_of_an_index_come_apart(service):
    # The screen gets them as one text.
    key = {"name": "pk", "columns": "loja, número", "column_names": ["loja", "número"], "unique": True, "primary": True}
    described = agent_service._description({"columns": [{"name": "loja", "type": "int"}], "indexes": [key]}, False)
    assert described["indexes"] == [{"name": "pk", "columns": ["loja", "número"], "unique": True}]
    assert described["primary_key"] == ["loja", "número"]


def test_a_missing_sqlite_file_is_not_created(service, folder):
    with pytest.raises(AgentError, match="não foi encontrado"):
        service.query("Sumiu", "SELECT 1")
    assert not (folder / "nao-existe.db").exists()


def test_the_person_sees_what_was_asked(service, folder):
    service.query("Loja", "SELECT id FROM clientes -- comentário", max_rows=3)
    with pytest.raises(ReadOnlySqlError):
        service.query("Loja", "DROP TABLE clientes")
    with pytest.raises(AgentError):
        service.query("Loja", "SELECT * FROM inexistente")
    failed, refused, worked = agent_activity.recent(folder)
    assert worked["client"] == "teste" and worked["channel"] == "mcp" and worked["connection"] == "Loja"
    assert worked["sql"] == "SELECT id FROM clientes" and worked["row_count"] == 3 and worked["truncated"] is True
    assert worked["error"] is None and worked["duration_ms"] >= 0
    assert refused["sql"] == "DROP TABLE clientes" and "leitura" in refused["error"]
    assert "no such table" in failed["error"]
    agent_activity.clear(folder)
    assert agent_activity.recent(folder) == []


def test_the_record_keeps_only_the_latest_requests(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_activity, "KEEP", 5)
    for index in range(8):
        agent_activity.record(tmp_path, action="query", sql=f"SELECT {index}" + "x" * 9_000)
    entries = agent_activity.recent(tmp_path)
    assert [entry["sql"][:8] for entry in entries] == [f"SELECT {index}" for index in (7, 6, 5, 4, 3)]
    assert all(len(entry["sql"]) == agent_activity.MAX_SQL for entry in entries)


def test_errors_never_show_where_the_connection_goes(folder):
    catalog = json.loads((folder / "connections.json").read_text(encoding="utf-8"))
    catalog["connections"].append({"id": "pg", "name": "Remota", "config": {
        "db_type": "postgresql", "host": "db.interno.test", "username": "usuario.app", "database": "vendas"}})
    (folder / "connections.json").write_text(json.dumps(catalog), encoding="utf-8")
    write_access({"connections": ["pg"]}, folder)

    def refuse(config):
        assert config["host"] == "db.interno.test" and config["automatic_transactions"] is True
        raise ConnectionError('connection to server at "db.interno.test" (10.1.2.3), port 5432 failed: '
                              'FATAL: password authentication failed for user "usuario.app" password=segredo123')
    service = AgentService(channel="mcp", connect=refuse, workspace=lambda: folder)
    with pytest.raises(AgentError) as caught:
        service.query("Remota", "SELECT 1")
    message = str(caught.value) + json.dumps(agent_activity.recent(folder), ensure_ascii=False) + json.dumps(service.connections())
    assert "password authentication failed" in message
    for private in ("db.interno.test", "10.1.2.3", "usuario.app", "segredo123"):
        assert private not in message


@pytest.mark.parametrize("locale,message", [
    ("pt-BR", "O servidor desta conexão não atendeu. Confira se o serviço está no ar e verifique o endereço e a rede."),
    ("en-US", "The server of this connection did not answer. Check that the service is running, and check the address and the network."),
])
def test_a_server_that_does_not_answer_is_not_named_to_the_agent(folder, locale, message):
    from datapyn_runtime.database import ConnectionUnavailableError
    catalog = json.loads((folder / "connections.json").read_text(encoding="utf-8"))
    catalog["connections"].append({"id": "pg", "name": "Remota", "config": {
        "db_type": "postgresql", "host": "db.interno.test", "port": 5432, "username": "usuario.app", "database": "vendas"}})
    (folder / "connections.json").write_text(json.dumps(catalog), encoding="utf-8")
    write_access({"connections": ["pg"], "locale": locale}, folder)

    def refuse(config):
        raise ConnectionUnavailableError("O servidor db.interno.test não atendeu na porta 5432.", retryable=False) from OSError("10.1.2.3")
    service = AgentService(channel="mcp", connect=refuse, workspace=lambda: folder)
    with pytest.raises(AgentError) as caught:
        service.query("Remota", "SELECT 1")
    assert str(caught.value) == message
    recorded = json.dumps(agent_activity.recent(folder), ensure_ascii=False)
    assert message in recorded and "db.interno.test" not in recorded and "10.1.2.3" not in recorded


def test_another_database_does_not_inherit_the_saved_schema(folder):
    catalog = json.loads((folder / "connections.json").read_text(encoding="utf-8"))
    catalog["connections"].append({"id": "ms", "name": "ERP", "config": {
        "db_type": "sqlserver", "host": "h", "database": "erp", "schema": "fin"}})
    (folder / "connections.json").write_text(json.dumps(catalog), encoding="utf-8")
    write_access({"connections": ["ms"]}, folder)
    opened = []

    def connect(config):
        opened.append((config["database"], config.get("schema")))
        raise ConnectionError("fim")
    service = AgentService(channel="mcp", connect=connect, workspace=lambda: folder)
    for database in (None, "erp", "outro"):
        with pytest.raises(AgentError):
            service.query("ERP", "SELECT 1", database=database)
    assert opened == [("erp", "fin"), ("erp", "fin"), ("outro", None)]


def test_values_keep_their_meaning_and_a_readable_size():
    from datetime import date
    from decimal import Decimal
    assert cell(Decimal("10.50")) == "10.50" and cell(2 ** 60) == str(2 ** 60) and cell(date(2026, 1, 2)) == "2026-01-02"
    assert cell(None) is None and cell(b"\x01\x02") == "0x0102" and cell({"a": [1, None]}) == {"a": [1, None]}
    assert cell(b"\x00" * 100, 50) == "0x" + "00" * 32 + "… (100 bytes)"
    assert cell("x" * 60, 50) == "x" * 50 + "… (+10)" and cell("x" * 60) == "x" * 60
    assert cell({"a": "x" * 60}, 50).startswith('{"a": "xxx')


def test_the_quick_way_gives_the_same_values():
    from datetime import date, datetime, time as clock, timedelta
    from decimal import Decimal
    from uuid import UUID
    row = (None, True, "a", 7, -(2 ** 53), 2 ** 60, 1.5, float("nan"), float("inf"), Decimal("1.50"), datetime(2026, 1, 2, 3, 4, 5, 6),
           date(2026, 1, 2), clock(1, 2), timedelta(hours=1), b"\x01", bytearray(b"\x02"), {"a": Decimal(1)}, [1, None], UUID(int=1))
    assert Answer(AgentCall(), 10)._shown([row]) == [[cell(value) for value in row]]


def test_the_app_stays_the_only_writer_of_the_connections(folder, service):
    path = Path(folder / "connections.json")
    before = path.read_bytes(), path.stat().st_mtime_ns
    service.query("Loja", "SELECT 1")
    service.tables("Loja")
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before
    with pytest.raises(RuntimeError):
        agent_service.ReadOnlyCatalog(path).save_group({"name": "novo"})
