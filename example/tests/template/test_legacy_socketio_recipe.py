from pathlib import Path
from shutil import copytree

import pytest

from tests.template.support import run, service_copy, venv_entries


@pytest.mark.parametrize("generated_service", ["path"], indirect=True)
def test_legacy_socketio_recipe_in_generated_service(
    generated_service: Path, tmp_path: Path
) -> None:
    assert {"socketio", "engineio", "redis"}.isdisjoint(venv_entries(generated_service))
    service = service_copy(generated_service, tmp_path / "service")
    (service / ".venv").unlink()
    package = tmp_path / "legacy_socketio"
    source = service / ".agents/skills/fast-ddd/references/example/tests/template" / package.name
    copytree(source, package)

    run(
        service,
        "uv",
        "add",
        "--dev",
        "python-socketio[asyncio-client]==5.18.1",
        "python-engineio==4.15.1",
        "redis==7.4.0",
        "wsproto==1.3.2",
    )
    run(service, "make", "kernel-version")
    run(
        service, "uv", "run", "--frozen", "pyright", "--project", "pyrightconfig.json", str(package)
    )
    run(
        service,
        "uv",
        "run",
        "--frozen",
        "python",
        "-m",
        "pytest",
        "-c",
        "pytest.ini",
        str(package),
        timeout=240,
    )
