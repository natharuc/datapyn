"""NDJSON entry point: python -m datapyn_runtime (PYTHONPATH=source)."""

from __future__ import annotations

import json
import multiprocessing
import os
import queue
import sys
import threading

MAX_REQUEST_BYTES = 24 * 1024 * 1024


class ProtocolWriter:
    """Keep the request/control thread independent of stdout transport writes."""

    def __init__(self, stream):
        self.stream = stream
        self._queue = queue.Queue(maxsize=2048)
        self._broken = threading.Event()
        self._thread = threading.Thread(target=self._run, name="protocol-writer", daemon=True)
        self._thread.start()

    def emit(self, message):
        if self._broken.is_set():
            return
        try:
            self._queue.put_nowait(message)
        except queue.Full:
            # Output events are expendable under transport backpressure;
            # terminal events/responses must never silently disappear.
            if message.get("event") == "execution.output":
                return
            try:
                self._queue.put(message, timeout=1)
            except queue.Full:
                self._broken.set()

    def _run(self):
        while True:
            message = self._queue.get()
            try:
                if message is None:
                    return
                self.stream.write(json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n")
                self.stream.flush()
            except (BrokenPipeError, OSError, ValueError):
                self._broken.set()
                return
            finally:
                self._queue.task_done()

    def close(self):
        try:
            self._queue.put(None, timeout=1)
        except queue.Full:
            return
        self._thread.join(timeout=2)


def _report_startup_stage(stage: str):
    stream = sys.stderr
    if stream is None:
        return
    try:
        stream.write(f"DATAPYN_STARTUP:{stage}\n")
        stream.flush()
    except (OSError, ValueError):
        # Diagnostics must never prevent the protocol from starting.
        pass


def main():
    multiprocessing.freeze_support()
    if sys.argv[1:2] == ["--forget-command"]:  # The Windows uninstaller.
        from . import agent_command
        os.environ["DATAPYN_CLI_COMMAND"] = json.dumps(sys.argv[2:])
        agent_command.remove()
        return 0
    if sys.argv[1:2] == ["--cli"]:
        from .agent_cli import main as cli_main
        return cli_main(sys.argv[2:])
    if "--mcp-stdio" in sys.argv[1:]:
        from .mcp_stdio import main as mcp_main
        return mcp_main()
    _report_startup_stage("python_entry")
    from .supervisor import Supervisor
    from .stdio import detach_child_stdin
    _report_startup_stage("imports_ready")

    child_stdin = detach_child_stdin()
    # Windows stdio defaults must not corrupt Unicode protocol data.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="strict")
    writer = ProtocolWriter(sys.stdout)
    supervisor = Supervisor(writer.emit)
    _report_startup_stage("supervisor_ready")
    awaiting_handshake = True
    try:
        while not supervisor.closing and not writer._broken.is_set():
            raw = sys.stdin.buffer.readline(MAX_REQUEST_BYTES + 1)
            if not raw:
                break
            if len(raw) > MAX_REQUEST_BYTES:
                while raw and not raw.endswith(b"\n"):
                    raw = sys.stdin.buffer.readline(MAX_REQUEST_BYTES + 1)
                writer.emit({"id": None, "error": {"code": "request_too_large", "message": "Request exceeds 24 MiB"}})
                continue
            try:
                request = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                writer.emit({"id": None, "error": {"code": "parse_error", "message": "Invalid UTF-8 JSON request"}})
                continue
            if awaiting_handshake and isinstance(request, dict) and request.get("method") == "system.info":
                _report_startup_stage("handshake_received")
                awaiting_handshake = False
            supervisor.receive(request)
    except KeyboardInterrupt:
        pass
    finally:
        supervisor.close()
        writer.close()
        if child_stdin is not None:
            child_stdin.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
