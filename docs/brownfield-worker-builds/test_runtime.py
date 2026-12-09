import json
import os
import subprocess
import tempfile
from http.client import HTTPConnection
from http.server import HTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import MagicMock, Mock

import pytest
import runtime_state
from runtime_state import HealthHandler, role_workspace, stop_on_sigterm


def test_workspace_is_cleaned_on_failed_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def fail_startup() -> None:
        with role_workspace("worker") as work:
            (work / "fixture.json").write_text("{}", encoding="utf-8")
            raise ValueError("fixture failed")

    with pytest.raises(ValueError, match="fixture failed"):
        fail_startup()
    assert list(tmp_path.iterdir()) == []


def test_sigterm_handler_requests_normal_exit():
    with pytest.raises(SystemExit) as exit_info:
        stop_on_sigterm(15, None)
    assert exit_info.value.code == 0


def test_serve_health_binds_loopback_and_runs_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    server = MagicMock(spec=HTTPServer)
    server.__enter__.return_value = server
    server_factory = Mock(return_value=server)
    monkeypatch.setattr(runtime_state, "HTTPServer", server_factory)

    runtime_state.serve_health(8081)

    server_factory.assert_called_once_with(("127.0.0.1", 8081), HealthHandler)
    server.serve_forever.assert_called_once_with()


@pytest.mark.parametrize(
    ("method", "path", "status", "content_type", "body"),
    [
        ("GET", "/health", 200, "application/json", {"status": "ready"}),
        (
            "GET",
            "/missing",
            404,
            "application/problem+json",
            {"type": "about:blank", "title": "Not Found", "status": 404},
        ),
        (
            "POST",
            "/health",
            501,
            "application/problem+json",
            {"type": "about:blank", "title": "Not Implemented", "status": 501},
        ),
    ],
)
def test_health_http_contract(
    method: str, path: str, status: int, content_type: str, body: dict[str, int | str]
) -> None:
    with HTTPServer(("127.0.0.1", 0), HealthHandler) as server:
        server.timeout = 3
        handler = Thread(target=server.handle_request)
        handler.start()
        connection = HTTPConnection("127.0.0.1", server.server_port, timeout=3)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            assert response.status == status
            assert response.getheader("Content-Type") == content_type
            assert json.loads(response.read()) == body
        finally:
            connection.close()
            handler.join(timeout=3)
            assert not handler.is_alive()


def test_lock_check_isolates_the_callers_uv_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    overrides = ("UV_PROJECT", "UV_PROJECT_ENVIRONMENT", "UV_WORKING_DIR", "VIRTUAL_ENV")
    settings = "".join(f"${{{name}+x}}" for name in overrides)
    uv = tmp_path / "uv"
    uv.write_text(
        "#!/bin/sh\n"
        f'if [ -n "{settings}" ]; then\n'
        '    echo "Caller path settings reached uv" >&2\n'
        "    exit 70\n"
        "fi\n"
        "pwd -P\n"
        "exit 42\n",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    for name in overrides:
        monkeypatch.setenv(name, str(tmp_path / "outside"))
    result = subprocess.run(
        ["bash", str(Path(__file__).with_name("check-lock.sh"))],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert result.returncode == 42, result.stderr
    project = Path(result.stdout.strip())
    assert project.name == "service"
    assert project.parent.parent == tmp_path.resolve()
