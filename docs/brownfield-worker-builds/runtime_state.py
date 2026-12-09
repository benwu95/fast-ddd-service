import json
import sys
from collections.abc import Generator
from contextlib import contextmanager
from http import HTTPStatus
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from types import FrameType
from typing import override

API_PORT = 8080
WORKER_HEALTH_PORT = 8081


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/health":
            self._reply(HTTPStatus.OK, b'{"status":"ready"}', "application/json")
        else:
            self.send_error(HTTPStatus.NOT_FOUND)

    @override
    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        body = json.dumps(
            {"type": "about:blank", "title": HTTPStatus(code).phrase, "status": code}
        ).encode()
        self._reply(code, body, "application/problem+json")

    def _reply(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)


def stop_on_sigterm(_signum: int, _frame: FrameType | None) -> None:
    raise SystemExit(0)


@contextmanager
def role_workspace(role: str) -> Generator[Path]:
    with TemporaryDirectory(prefix=f"brownfield-{role}-") as directory:
        yield Path(directory)


def serve_health(port: int) -> None:
    with HTTPServer(("127.0.0.1", port), HealthHandler) as server:
        server.serve_forever()


def _probe_health(port: int) -> None:
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/health")
        response = connection.getresponse()
        if response.status != 200 or response.read() != b'{"status":"ready"}':
            raise SystemExit("Role not ready")
    finally:
        connection.close()


if __name__ == "__main__":
    _probe_health(int(sys.argv[1]))
