"""The dashboard of a throwaway QA stack: the normal dashboard with a stand-in runner.

The stand-in listens on a loopback port inside the dashboard process and answers with an empty
run list and the built-in engine names, so no click of a scenario can reach the live runner.
It ends with the process, which is what the QA stack kills.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from ahawr_runner.engine_builtins import BUILTIN_ADAPTERS

RUNNER_URL_ENV = "DASHBOARD_RUNNER_URL"
STUB_HOST = "127.0.0.1"


def stub_answer(method: str, path: str) -> tuple[int, dict[str, Any]]:
    """The status and body of one request to the stand-in runner."""
    if (method, path) == ("GET", "/v1/providers"):
        return 200, {"providers": [], "engines": [name for name, _ in BUILTIN_ADAPTERS]}
    if (method, path) == ("GET", "/v1/providers/env-proposals"):
        return 200, {"providers": []}
    if (method, path) in (("GET", "/v1/runs"), ("POST", "/v1/runs/batch")):
        return 200, {"runs": []}
    return 404, {"detail": "the QA stand-in runner has no such route"}


class _StubHandler(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        status, body = stub_answer(self.command, urlsplit(self.path).path)
        data = json.dumps(body).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = _answer
    do_POST = _answer

    def log_message(self, format: str, *args: Any) -> None:
        return None


def start_stub_runner() -> str:
    """Serve the stand-in runner on a free loopback port; returns its base URL."""
    server = ThreadingHTTPServer((STUB_HOST, 0), _StubHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://{STUB_HOST}:{server.server_address[1]}"


def main(argv: list[str] | None = None) -> int:
    os.environ[RUNNER_URL_ENV] = start_stub_runner()
    from ahawr_runner.dashboard import main as dashboard_main

    return int(dashboard_main(sys.argv[1:] if argv is None else argv) or 0)


if __name__ == "__main__":
    sys.exit(main())
