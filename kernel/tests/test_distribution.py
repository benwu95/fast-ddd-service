import json
import os
import subprocess
import sys
from pathlib import Path
from typing import get_type_hints
from zipfile import ZipFile

import pytest

from fast_ddd_adapter.infrastructure import KernelInfrastructure, configure, task_queue


def test_wheel_contains_runtime_types_and_migrations_without_test_branch(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[1]
    environment = dict(os.environ)
    for key in ("PYTHONPATH", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"):
        environment.pop(key, None)

    def run(*command: str) -> str:
        result = subprocess.run(
            command, cwd=tmp_path, env=environment, capture_output=True, text=True, timeout=180
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    run("uv", "build", "--wheel", "--out-dir", str(tmp_path), str(root))
    (wheel,) = tmp_path.glob("*.whl")
    packages = ("fast_ddd", "fast_ddd_adapter", "fast_ddd_port", "fast_ddd_devtools")
    with ZipFile(wheel) as archive:
        names = set(archive.namelist())
    assert {f"{package}/py.typed" for package in packages} <= names
    migrations = {
        path.name for path in (root / "src/fast_ddd_adapter/migrations/versions").glob("*.py")
    }
    assert {f"fast_ddd_adapter/migrations/versions/{name}" for name in migrations} <= names
    assert not any("tests/" in name or "test_" in name for name in names)
    with ZipFile(wheel) as archive:
        (metadata,) = (name for name in names if name.endswith(".dist-info/METADATA"))
        requires = [
            line.removeprefix("Requires-Dist: ")
            for line in archive.read(metadata).decode().splitlines()
            if line.startswith("Requires-Dist: ")
        ]
    realtime = [line for line in requires if line.startswith(("python-socketio", "aio-pika"))]
    assert len(realtime) == 2
    assert all(line.endswith("extra == 'realtime'") for line in realtime), realtime
    run("uv", "venv", "--python", "3.13", str(tmp_path / ".venv"))
    python = str(tmp_path / ".venv/bin/python")
    run("uv", "pip", "install", "--python", python, "--no-deps", str(wheel))
    output = run(
        python,
        "-I",
        "-c",
        """
import json, sys
from importlib.resources import files
from importlib.metadata import distribution
packages = ('fast_ddd', 'fast_ddd_adapter', 'fast_ddd_port', 'fast_ddd_devtools')
assert all(files(package).joinpath('py.typed').is_file() for package in packages)
assert all(str(files(package)).startswith(sys.prefix) for package in packages)
resource = files('fast_ddd_adapter').joinpath('migrations/versions')
assert resource.joinpath('fastddd_0003_pgqueuer.py').is_file()
direct = json.loads(distribution('fast-ddd-kernel').read_text('direct_url.json'))
assert not direct.get('dir_info', {}).get('editable', False)
print(json.dumps(sorted(path.name for path in resource.iterdir() if path.name.endswith('.py'))))
""",
    )
    assert set(json.loads(output)) == migrations


_WITHOUT_SOCKETIO = """
import importlib, pkgutil, sys
sys.modules['socketio'] = None
sys.modules['engineio'] = None
import fast_ddd, fast_ddd_adapter, fast_ddd_port
realtime = {'fast_ddd_adapter.realtime', 'fast_ddd_port.realtime'}
imported = []
for package in (fast_ddd, fast_ddd_adapter, fast_ddd_port):
    for module in pkgutil.walk_packages(package.__path__, package.__name__ + '.'):
        if module.name not in realtime:
            importlib.import_module(module.name)
            imported.append(module.name)
for name in sorted(realtime):
    try:
        importlib.import_module(name)
    except ImportError as error:
        print(name, error)
    else:
        raise AssertionError(name + ' imported without socketio')
print(len(imported))
"""


def test_runtime_packages_import_without_the_realtime_extra() -> None:
    result = subprocess.run(
        [sys.executable, "-I", "-c", _WITHOUT_SOCKETIO],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    *errors, count = result.stdout.splitlines()
    assert int(count) > 20
    assert [line.split(" ", 1)[0] for line in errors] == [
        "fast_ddd_adapter.realtime",
        "fast_ddd_port.realtime",
    ]
    assert all("install fast-ddd-kernel[realtime]" in line for line in errors)


_HTTP_SQL_IMPORT_PROBE = """
import asyncio
import importlib
import sys

effects = []
forbidden_events = {
    "socket.connect", "socket.getaddrinfo", "subprocess.Popen",
    "os.exec", "os.fork", "os.forkpty", "os.posix_spawn", "os.spawn", "os.system",
}

def reject_effect(event, args):
    if event in forbidden_events:
        effects.append(event)
        raise AssertionError(f"Unexpected audit event: {event}")

sys.addaudithook(reject_effect)

def create_app():
    from fastapi import FastAPI

    from fast_ddd.event_bus import EventBus
    from fast_ddd_adapter.http_client import create_http_client
    from fast_ddd_adapter.infrastructure import (
        configure, create_engine, create_session_factory, infrastructure,
    )
    from fast_ddd_port.auth import JwtVerifier
    from fast_ddd_port.http import install_kernel
    from fast_ddd_port.settings import JwtSettings, KernelSettings

    settings = KernelSettings(
        service_name="http-sql-probe",
        database_url="postgresql+asyncpg://probe:probe@127.0.0.1:1/probe",
        jwt=JwtSettings(
            issuer="probe", audience="probe", jwks_url="https://127.0.0.1:1/jwks.json",
            user_id_claim="sub", organization_id_claim="org", permissions_claim="scope",
            permissions_format="space_separated",
        ),
    )
    engine = create_engine(settings.database_url, application_name=settings.service_name)
    session_factory = create_session_factory(engine)
    configure(session_factory=session_factory, event_bus=EventBus())
    assert infrastructure().task_queue is None

    async def compose():
        try:
            async with create_http_client("jwks", base_url="", timeout=5.0) as client:
                app = FastAPI()
                install_kernel(
                    app, settings=settings, verifier=JwtVerifier(settings.jwt, client),
                    engine=engine, session_factory=session_factory,
                )
                return app
        finally:
            await engine.dispose()

    return asyncio.run(compose())

target = sys.argv[1]
if target == "http-factory":
    create_app()
else:
    importlib.import_module(target)

loaded = sorted(name for name in sys.modules if name.partition(".")[0] in {"pgqueuer", "croniter"})
assert not loaded, f"Unexpected task queue modules: {loaded}"
assert not effects, effects
"""


@pytest.mark.parametrize(
    "target", ["fast_ddd_port.auth", "fast_ddd_adapter.infrastructure", "http-factory"]
)
def test_http_sql_composition_does_not_load_pgqueuer_or_start_io(target: str) -> None:
    result = subprocess.run(
        [sys.executable, "-I", "-c", _HTTP_SQL_IMPORT_PROBE, target],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_legacy_task_queue_import_resolves_to_infrastructure_protocol() -> None:
    from fast_ddd_adapter.tasks import TaskQueue

    assert get_type_hints(KernelInfrastructure)["task_queue"] == TaskQueue | None
    assert get_type_hints(configure)["task_queue"] == TaskQueue | None
    assert get_type_hints(task_queue)["return"] is TaskQueue
