"""The check of the packaged command runs only at the end of a long build. What it needs is checked here."""
import json
import os
from pathlib import Path
import subprocess
import sys

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/tauri/smoke_command.py"


def test_the_command_gets_only_what_a_terminal_has_and_the_place_of_an_unpacked_package(tmp_path):
    program = tmp_path / "program.py"
    program.write_text("import json, os, sys\n"
                       "print(json.dumps(sorted(name for name in os.environ if name.startswith('DATAPYN_'))))\n"
                       "sys.exit(3)\n", encoding="utf-8")
    environment = {**os.environ, "DATAPYN_WORKSPACE_PATH": str(tmp_path), "DATAPYN_TAURI_SEED_ROOT": str(tmp_path)}
    done = subprocess.run([sys.executable, str(SCRIPT), "--executable", sys.executable, "--", str(program)],
                          env=environment, capture_output=True, encoding="utf-8", timeout=60)
    assert json.dumps(["DATAPYN_RUNTIME_STATE_PATH", "DATAPYN_TAURI_SEED_ROOT"]) in done.stderr, done.stderr
