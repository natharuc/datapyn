"""Use a packaged `datapyn` command as a terminal and as an AI agent would."""
from __future__ import annotations

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
# Codex gives up on an MCP server that takes longer than this to answer.
AGENT_PATIENCE = 10


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--executable", required=True)
    parser.add_argument("arguments", nargs="*", help="Arguments that come before the command, such as -- --cli")
    options = parser.parse_args()
    command = [str(Path(options.executable).resolve()), *options.arguments]
    with tempfile.TemporaryDirectory(prefix="datapyn-command-smoke-") as folder:
        state = Path(folder)
        with closing(sqlite3.connect(state / "shop.sqlite")) as database:
            database.execute("CREATE TABLE orders (city TEXT, total REAL)")
            database.execute("INSERT INTO orders VALUES ('São Paulo', 12.5)")
            database.commit()
        (state / "connections.json").write_text(json.dumps({"version": 1, "groups": [], "connections": [
            {"id": "shop", "name": "Shop", "config": {"db_type": "sqlite", "database": str(state / "shop.sqlite")}},
            {"id": "warehouse", "name": "Warehouse", "config": {
                "db_type": "databricks", "host": "smoke.invalid", "port": 443, "database": "main", "http_path": "/sql/1.0/warehouses/a"}},
            {"id": "server", "name": "Server", "config": {
                "db_type": "sqlserver", "host": "smoke.database.windows.net", "port": 1433, "database": "main",
                "sqlserver_auth_mode": "entra_mfa", "driver": "ODBC Driver 18 for SQL Server"}}]}), encoding="utf-8")
        # Nothing of the app or of the build may help the command: a terminal has none of it.
        # Only a package that was unpacked, and not installed, has to say where it is.
        environment = {name: value for name, value in os.environ.items()
                       if not name.startswith("DATAPYN_") or name == "DATAPYN_TAURI_SEED_ROOT"}
        environment["DATAPYN_RUNTIME_STATE_PATH"] = folder

        def run(*arguments, code=0):
            done = subprocess.run([*command, *arguments], env=environment, cwd=folder, capture_output=True, encoding="utf-8", timeout=120)
            assert done.returncode == code, (arguments, done.returncode, done.stdout, done.stderr)
            return done.stderr if code else done.stdout

        version = run("--version").strip()
        if not Path(command[0]).name.startswith("datapyn-runtime"):  # Which learns the version from the command.
            assert version == f"DataPyn {json.loads((ROOT / 'desktop/package.json').read_text(encoding='utf-8'))['version']}", version
        run("connections", code=1)  # Access starts off.
        (state / "agent_access.json").write_text(json.dumps(
            {"version": 1, "enabled": True, "connections": ["shop", "warehouse", "server"], "locale": "en-US"}), encoding="utf-8")
        assert json.loads(run("query", "Shop", "SELECT city, total FROM orders", "--json"))["rows"] == [["São Paulo", 12.5]]
        run("export", "Shop", "orders.xlsx", "SELECT * FROM orders")
        assert (state / "orders.xlsx").stat().st_size > 1_000
        run("query", "Shop", "DELETE FROM orders", code=1)
        assert json.loads(run("execute", "Shop", "CREATE TABLE notes (n INT); INSERT INTO notes VALUES (1), (2)", "--json"))["commands"][1][
            "rows_affected"] == 2

        # Two that sign in through the browser. Nothing gets past this closed proxy, so none opens here.
        # The command must have everything that it needs until there.
        environment["HTTPS_PROXY"] = "http://127.0.0.1:1"
        for connection in ("Warehouse", "Server"):
            answer = run("query", connection, "SELECT 1", code=1)
            assert "No module named" not in answer, answer

        started = time.monotonic()
        with subprocess.Popen([*command, "mcp"], env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8") as server:
            # One that hangs must fail here, and not at the time limit of the whole build.
            patience = threading.Timer(120, server.kill)
            patience.daemon = True
            patience.start()

            def ask(identifier, method, params):
                server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}) + "\n")
                server.stdin.flush()
                return json.loads(server.stdout.readline())["result"]
            hello = ask(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}})
            answered = time.monotonic() - started
            assert hello["serverInfo"]["name"] == "datapyn", hello
            assert {"query", "execute"} <= {tool["name"] for tool in ask(2, "tools/list", {})["tools"]}
            rows = ask(3, "tools/call", {"name": "query", "arguments": {"connection": "Shop", "sql": "SELECT count(*) AS n FROM orders"}})
            assert json.loads(rows["content"][0]["text"])["rows"] == [[1]], rows
            # It loads the engine of the app, which must not wait for the next message.
            changed = ask(4, "tools/call", {"name": "execute", "arguments": {"connection": "Shop", "sql": "DELETE FROM notes"}})
            assert json.loads(changed["content"][0]["text"])["commands"][0]["rows_affected"] == 2, changed
            server.stdin.close()
            assert server.wait(timeout=30) == 0
            patience.cancel()
        # The other systems still unpack one file at every start.
        assert sys.platform != "win32" or answered < AGENT_PATIENCE, f"The MCP server took {answered:.1f} s to answer"
        print(json.dumps({"status": "passed", "version": version, "mcp_first_answer_ms": round(answered * 1000)}))


if __name__ == "__main__":
    main()
