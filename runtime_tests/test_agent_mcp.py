"""The MCP server as an agent sees it, in the current and in the earlier protocol."""

import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
import time

import pytest

from datapyn_runtime import agent_activity
from datapyn_runtime.agent_access import write_access
from datapyn_runtime.agent_mcp import CURRENT, MAX_REQUEST_BYTES, TOOLS, WITH_SESSION, McpServer, serve
from datapyn_runtime.agent_service import SHORT_ANSWER, AgentService

SLOW = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) FROM n"
META = {"io.modelcontextprotocol/protocolVersion": CURRENT, "io.modelcontextprotocol/clientCapabilities": {},
        "io.modelcontextprotocol/clientInfo": {"name": "agente-novo", "version": "1"}}


@pytest.fixture
def folder(tmp_path):
    with sqlite3.connect(tmp_path / "loja.db") as database:
        database.execute("CREATE TABLE itens (id INTEGER PRIMARY KEY, nome TEXT)")
        database.executemany("INSERT INTO itens (nome) VALUES (?)", [(f"Maçã {index}",) for index in range(300)])
    database.close()
    (tmp_path / "connections.json").write_text(json.dumps({"version": 1, "groups": [], "connections": [
        {"id": "c1", "name": "Loja", "config": {"db_type": "sqlite", "database": str(tmp_path / "loja.db")}}]}), encoding="utf-8")
    write_access({"enabled": True, "connections": ["c1"], "locale": "pt-BR"}, tmp_path)
    return tmp_path


class Agent:
    def __init__(self, folder):
        self.answers, self.arrived = {}, threading.Condition()
        self.server = McpServer(AgentService(channel="mcp", workspace=lambda: folder), self.take, "9.9.9")
        self.last = 0

    def take(self, message):
        json.dumps(message, allow_nan=False)
        with self.arrived:
            self.answers.setdefault(message["id"], []).append(message)
            self.arrived.notify_all()

    def send(self, method, params=None, **message):
        self.server.receive(json.dumps({"jsonrpc": "2.0", "method": method, **({"params": params} if params is not None else {}), **message}))

    def wait(self, identifier, seconds=10):
        with self.arrived:
            assert self.arrived.wait_for(lambda: identifier in self.answers, seconds), f"no answer to {identifier}"
            return self.answers.pop(identifier)[0]

    def ask(self, method, params=None):
        self.last += 1
        self.send(method, params, id=self.last)
        return self.wait(self.last)

    def call(self, name, **arguments):
        result = self.ask("tools/call", {"name": name, "arguments": arguments})["result"]
        [content] = result["content"]
        assert content["type"] == "text"
        return content["text"] if result["isError"] else json.loads(content["text"])


@pytest.fixture
def agent(folder):
    agent = Agent(folder)
    yield agent
    agent.server.close()


def test_every_tool_is_explained_and_has_a_closed_schema():
    assert [tool["name"] for tool in TOOLS] == ["list_connections", "list_databases", "list_tables", "describe_table", "query", "execute", "export_query"]
    for tool in TOOLS:
        assert re.fullmatch(r"[a-z_]{1,64}", tool["name"]) and len(tool["description"]) > 40
        schema = tool["inputSchema"]
        assert schema["additionalProperties"] is False and set(schema["required"]) <= set(schema["properties"])
        assert all(item["type"] in {"string", "integer"} and item["description"] for item in schema["properties"].values())
        # From these an agent knows when to ask the person first.
        assert tool["annotations"]["readOnlyHint"] is tool["annotations"]["idempotentHint"] is (tool["name"] not in {"execute", "export_query"})
        assert tool["annotations"]["destructiveHint"] is (tool["name"] == "execute")


@pytest.mark.parametrize("asked, answered", [*((version, version) for version in WITH_SESSION), ("2099-01-01", WITH_SESSION[0]), (None, WITH_SESSION[0])])
def test_an_agent_with_a_session_starts_with_initialize(agent, folder, asked, answered):
    result = agent.ask("initialize", {"protocolVersion": asked, "capabilities": {}, "clientInfo": {"name": "agente-antigo", "version": "1"}})["result"]
    assert result["protocolVersion"] == answered and result["capabilities"] == {"tools": {}}
    assert result["serverInfo"] == {"name": "datapyn", "title": "DataPyn", "version": "9.9.9"} and "list_connections" in result["instructions"]
    agent.send("notifications/initialized")
    assert agent.ask("ping")["result"] == {}
    assert agent.ask("tools/list")["result"] == {"tools": TOOLS}
    assert agent.call("query", connection="Loja", sql="SELECT nome FROM itens WHERE id = 1") == {
        "columns": ["nome"], "rows": [["Maçã 0"]], "row_count": 1, "truncated": False}
    assert agent.answers == {}
    assert agent_activity.recent(folder)[0]["client"] == "agente-antigo"


def test_a_current_agent_sends_its_version_in_every_request(agent, folder):
    result = agent.ask("server/discover", {"_meta": META})["result"]
    assert result["resultType"] == "complete" and result["supportedVersions"] == [CURRENT]
    assert result["capabilities"] == {"tools": {}} and result["cacheScope"] == "public" and result["ttlMs"] > 0
    assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "datapyn"
    listed = agent.ask("tools/list", {"_meta": META})["result"]
    assert listed["tools"] == TOOLS and listed["resultType"] == "complete" and listed["cacheScope"] == "public"
    called = agent.ask("tools/call", {"name": "query", "arguments": {"connection": "Loja", "sql": "SELECT 1 AS um"}, "_meta": META})["result"]
    assert called["resultType"] == "complete" and called["isError"] is False
    assert json.loads(called["content"][0]["text"])["rows"] == [[1]]
    assert agent_activity.recent(folder)[0]["client"] == "agente-novo"

    refused = agent.ask("tools/list", {"_meta": {**META, "io.modelcontextprotocol/protocolVersion": "2030-01-01"}})["error"]
    assert refused["code"] == -32022 and refused["data"] == {"supported": [CURRENT], "requested": "2030-01-01"}
    assert agent.ask("tools/list", {"_meta": {"io.modelcontextprotocol/protocolVersion": CURRENT}})["error"]["code"] == -32602
    for method in ("initialize", "ping", "resources/list"):
        assert agent.ask(method, {"_meta": META})["error"]["code"] == -32601


def test_messages_that_are_not_requests(agent):
    for raw, code in ((b"{", -32700), (b"\xff\xfe", -32700), (b"[" * 200_000, -32700), (b"[]", -32600), (b'{"id": 1, "method": "ping"}', -32600),
                      (b'{"jsonrpc": "2.0", "id": null, "method": "ping"}', -32600), (b'{"jsonrpc": "2.0", "id": true, "method": "ping"}', -32600)):
        agent.server.receive(raw)
        assert agent.wait(None)["error"]["code"] == code
    agent.server.receive(b'{"jsonrpc": "2.0", "id": 5, "method": "ping", "params": [1]}')
    assert agent.wait(5)["error"]["code"] == -32600
    for quiet in (b'{"jsonrpc": "2.0", "id": 9, "result": {}}', b'{"jsonrpc": "2.0", "method": "notifications/unknown"}',
                  b'{"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 77}}',
                  b'{"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": [1]}}'):
        agent.server.receive(quiet)
    assert agent.answers == {}
    assert agent.ask("resources/list")["error"]["code"] == -32601
    assert agent.ask("tools/call", {"name": "drop_table"})["error"] == {"code": -32602, "message": "Unknown tool: drop_table"}
    assert agent.ask("tools/call", {"name": ["query"]})["error"]["code"] == -32602


def test_a_wrong_call_tells_the_agent_how_to_fix_it(agent):
    assert agent.call("query", connection="Loja") == "Missing argument: sql."
    assert "Unknown argument: query. query takes: connection, sql" in agent.call("query", connection="Loja", query="SELECT 1")
    assert agent.call("query", connection="Loja", sql=1) == "sql must be a string."
    assert agent.call("query", connection="Loja", sql="SELECT 1", max_rows="9") == "max_rows must be a whole number."
    assert agent.call("query", connection="Loja", sql="SELECT 1", max_rows=True) == "max_rows must be a whole number."
    assert agent.call("query", connection="Loja", sql="SELECT 1", max_rows=0).startswith("max_rows is out of range: 1 to")
    assert agent.call("list_tables", connection="Loja", limit=1001) == "limit is out of range: 1 to 1000."
    assert "Loja" in agent.call("query", connection="Outra", sql="SELECT 1")
    assert agent.call("query", connection="Loja", sql="DELETE FROM itens").endswith("use execute.")
    assert "Unknown argument: container" in agent.call("execute", connection="Loja", sql="SELECT 1", container="x")
    assert agent.ask("tools/call", {"name": "query", "arguments": [1]})["result"]["isError"] is True
    # What was left out may arrive as null.
    assert agent.call("query", connection="Loja", sql="SELECT 1", database=None, max_rows=None)["row_count"] == 1
    assert agent.ask("tools/call", {"name": "list_connections"})["result"]["isError"] is False


def test_the_tools_cover_the_way_to_an_answer(agent, folder, tmp_path):
    assert agent.call("list_connections") == {"connections": [{"connection": "Loja", "db_type": "sqlite", "database": "loja.db"}]}
    assert agent.call("list_databases", connection="Loja") == {"databases": ["main"]}
    assert agent.call("list_tables", connection="Loja", search="ite") == {
        "tables": [{"schema": "main", "name": "itens", "type": "table"}], "total": 1, "truncated": False}
    assert agent.call("describe_table", connection="Loja", table="itens")["primary_key"] == ["id"]
    result = agent.call("query", connection="Loja", sql="SELECT id FROM itens")
    assert result["row_count"] == 100 and result["truncated"] is True and "export_query" in result["note"]
    assert agent.call("query", connection="Loja", sql="SELECT id FROM itens", max_rows=5000)["row_count"] == 300
    target = tmp_path / "itens.csv"
    assert agent.call("export_query", connection="Loja", sql="SELECT * FROM itens", path=str(target))["row_count"] == 300
    assert target.read_text(encoding="utf-8-sig").splitlines()[:2] == ["id;nome", "1;Maçã 0"]
    write_access({"enabled": False}, folder)
    assert "desligado" in agent.call("list_connections")


def test_execute_changes_the_database_and_says_what_ran(agent, folder):
    answer = agent.call("execute", connection="Loja", sql="CREATE TABLE notas (n INT); INSERT INTO notas VALUES (1), (2); SELECT n FROM notas; DROP TABLE notas")
    assert answer == {"commands": [{"statement": 1, "command": "CREATE"}, {"statement": 2, "command": "INSERT", "rows_affected": 2}, {"statement": 4, "command": "DROP"}],
                      "results": [{"columns": ["n"], "rows": [[1], [2]], "row_count": 2, "truncated": False}]}
    # A script that stopped in the middle is an error with all of the answer.
    result = agent.ask("tools/call", {"name": "execute", "arguments": {"connection": "Loja", "sql": "DELETE FROM itens WHERE id > 290; DELETE FROM nada"}})["result"]
    answer = json.loads(result["content"][0]["text"])
    assert result["isError"] is True and "no such table" in answer["error"] and answer["commands"][0]["rows_affected"] == 10 and "Confira" in answer["note"]
    assert "no such table" in agent.call("execute", connection="Loja", sql="DROP TABLE nada")
    answer = agent.call("execute", connection="Loja", sql="BEGIN; DELETE FROM itens; SELECT id FROM itens UNION ALL SELECT x.id FROM (SELECT 1 AS id) x")
    assert "foi desfeita" in answer["note"] and agent.call("query", connection="Loja", sql="SELECT count(*) FROM itens")["rows"] == [[290]]
    assert agent_activity.recent(folder)[1]["action"] == "execute"


def test_an_agent_gets_as_many_rows_as_it_asks_for(agent):
    many = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n WHERE x < 60000) SELECT x, 'linha ' || x AS nome FROM n"
    for tool in ("query", "execute"):
        def ask(**limit):
            answer = agent.call(tool, connection="Loja", sql=many, **limit)
            return answer.get("note", ""), answer if tool == "query" else answer["results"][0]
        note, result = ask()
        assert result["row_count"] == 100 and "raise max_rows" in note
        note, result = ask(max_rows=50_000)
        assert result["row_count"] == 50_000 and len(json.dumps(result)) > 20 * SHORT_ANSWER and "raise max_rows" in note
        note, result = ask(max_rows=5_000_000)
        assert result["row_count"] == 60_000 and result["truncated"] is False and note == ""


def test_a_cancelled_call_stops_and_stays_silent(agent):
    agent.send("tools/call", {"name": "query", "arguments": {"connection": "Loja", "sql": SLOW}}, id="lenta")
    time.sleep(.3)
    assert agent.ask("ping")["result"] == {}, "a slow query blocked the server"
    agent.send("tools/call", {"name": "list_connections"}, id="lenta")
    assert agent.wait("lenta")["error"]["code"] == -32600
    agent.send("notifications/cancelled", {"requestId": "lenta", "reason": "x"})
    assert agent.call("query", connection="Loja", sql="SELECT 1")["row_count"] == 1
    deadline = time.monotonic() + 5
    while agent.server._calls and time.monotonic() < deadline:
        time.sleep(.02)
    assert agent.server._calls == {} and "lenta" not in agent.answers


def test_a_request_that_is_too_large_does_not_stop_the_server(folder):
    ping = b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n'
    output = io.BytesIO()
    serve(AgentService(channel="mcp", workspace=lambda: folder), io.BytesIO(b"x" * (MAX_REQUEST_BYTES + 9) + b"\n\n" + ping), output, "1")
    first, second = map(json.loads, output.getvalue().splitlines())
    assert first["error"]["message"] == "Request too large" and second == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_the_real_process_speaks_only_the_protocol_and_leaves_with_the_agent(folder):
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path), "DATAPYN_RUNTIME_STATE_PATH": str(folder),
                   "DATAPYN_TAURI_VERSION": "1.2.3", "PYTHONIOENCODING": "cp1252"}
    # Even a driver that prints cannot reach the output of the protocol.
    code = ("import os, sys, threading, time; from datapyn_runtime import agent_mcp, agent_service; ask = agent_service.AgentService.query\n"
            "def noisy(self, *a, **k):\n    print('ruído'); os.write(1, b'mais'); return ask(self, *a, **k)\n"
            "agent_service.AgentService.query = noisy; sys.argv = ['datapyn-runtime', '--cli', 'mcp']\n"
            "from datapyn_runtime.__main__ import main; raise SystemExit(main())")
    with subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=environment) as process:
        def ask(identifier, method, **params):
            process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}, ensure_ascii=False).encode() + b"\n")
            process.stdin.flush()
            return json.loads(process.stdout.readline())
        assert ask(1, "initialize", protocolVersion="2025-11-25", capabilities={}, clientInfo={"name": "x"})["result"]["serverInfo"]["version"] == "1.2.3"
        answer = ask(2, "tools/call", name="query", arguments={"connection": "Loja", "sql": "SELECT nome || 'ção' AS n FROM itens LIMIT 1"})
        assert json.loads(answer["result"]["content"][0]["text"])["rows"] == [["Maçã 0ção"]]
        # This one loads the engine of the app. On Windows, NumPy used to wait there for the next message.
        waiting = threading.Timer(30, process.kill)
        waiting.start()
        answer = ask(4, "tools/call", name="execute", arguments={"connection": "Loja", "sql": "DELETE FROM itens WHERE id > 200"})
        waiting.cancel()
        assert json.loads(answer["result"]["content"][0]["text"])["commands"][0]["rows_affected"] == 100
        process.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {
            "name": "query", "arguments": {"connection": "Loja", "sql": SLOW}}}).encode() + b"\n")
        process.stdin.flush()
        time.sleep(.3)
        started = time.monotonic()
        process.stdin.close()
        assert process.wait(10) == 0 and time.monotonic() - started < 6
        assert process.stdout.read() == b""
        assert b"Traceback" not in process.stderr.read()
