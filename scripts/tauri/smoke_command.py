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
            {"id": "shop", "name": "Shop", "config": {"db_type": "sqlite", "database": str(state / "shop.sqlite")}}]}), encoding="utf-8")
        environment = {**os.environ, "DATAPYN_RUNTIME_STATE_PATH": folder}

        def run(*arguments, code=0):
            done = subprocess.run([*command, *arguments], env=environment, cwd=folder, capture_output=True, encoding="utf-8", timeout=120)
            assert done.returncode == code, (arguments, done.returncode, done.stdout, done.stderr)
            return done.stdout

        version = run("--version").strip()
        if not Path(command[0]).name.startswith("datapyn-runtime"):  # Which learns the version from the command.
            assert version == f"DataPyn {json.loads((ROOT / 'desktop/package.json').read_text(encoding='utf-8'))['version']}", version
        run("connections", code=1)  # Access starts off.
        (state / "agent_access.json").write_text(json.dumps({"version": 1, "enabled": True, "connections": ["shop"], "locale": "en-US"}), encoding="utf-8")
        assert json.loads(run("query", "Shop", "SELECT city, total FROM orders", "--json"))["rows"] == [["São Paulo", 12.5]]
        run("export", "Shop", "orders.xlsx", "SELECT * FROM orders")
        assert (state / "orders.xlsx").stat().st_size > 1_000
        run("query", "Shop", "DELETE FROM orders", code=1)

        started = time.monotonic()
        with subprocess.Popen([*command, "mcp"], env=environment, stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8") as server:
            def ask(identifier, method, params):
                server.stdin.write(json.dumps({"jsonrpc": "2.0", "id": identifier, "method": method, "params": params}) + "\n")
                server.stdin.flush()
                return json.loads(server.stdout.readline())["result"]
            hello = ask(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "smoke", "version": "1"}})
            answered = time.monotonic() - started
            assert hello["serverInfo"]["name"] == "datapyn", hello
            assert "query" in {tool["name"] for tool in ask(2, "tools/list", {})["tools"]}
            rows = ask(3, "tools/call", {"name": "query", "arguments": {"connection": "Shop", "sql": "SELECT count(*) AS n FROM orders"}})
            assert json.loads(rows["content"][0]["text"])["rows"] == [[1]], rows
            server.stdin.close()
            assert server.wait(timeout=30) == 0
        # The other systems still unpack one file at every start.
        assert sys.platform != "win32" or answered < AGENT_PATIENCE, f"The MCP server took {answered:.1f} s to answer"
        print(json.dumps({"status": "passed", "version": version, "mcp_first_answer_ms": round(answered * 1000)}))


if __name__ == "__main__":
    main()
