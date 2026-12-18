import sys
from pathlib import Path

from copier import run_copy

from tests.template.support import run

FACTORY_CHECK = """
import asyncio
import os
import json
import traceback
from pydantic import ValidationError
from unittest.mock import patch
os.environ.update(SERVICE_NAME="empty", DATABASE_URL="postgresql+asyncpg://localhost/test",
    RABBITMQ_URL="amqp://guest:guest@localhost/", JWT=json.dumps(dict(
    issuer="test", audience="test", jwks_url="https://localhost/jwks", user_id_claim="sub",
    organization_id_claim="org", permissions_claim="scope", permissions_format="list")))
from app import bootstrap, main, consumer, task_worker
from app.settings import Settings
settings = Settings()
with (
    patch.dict(os.environ, JWT__JWKS_URL="http://localhost/keys?token=private-value"),
    patch.object(main, "build_runtime") as api,
    patch.object(main, "create_http_client") as client,
    patch.object(consumer, "build_runtime") as broker,
    patch.object(task_worker, "run_worker") as worker,
):
    for start in (main.create_app, consumer.create_app, lambda: asyncio.run(task_worker.main())):
        try:
            start()
        except ValidationError as error:
            assert error.errors()[0]["loc"] == ("jwt", "jwks_url")
            assert "private-value" not in traceback.format_exc()
        else:
            raise AssertionError("expected invalid JWKS configuration to stop startup")
    for factory in (api, client, broker, worker):
        factory.assert_not_called()
with patch.object(task_worker, "run_worker") as worker:
    asyncio.run(task_worker.main())
    worker.assert_awaited_once_with(settings)
with patch.object(bootstrap, "wire_resources", side_effect=RuntimeError("assembly")):
    for module in (main, consumer):
        with patch.object(module, "configure_process") as telemetry:
            try:
                module.create_app()
            except RuntimeError as error:
                assert str(error) == "assembly"
            else:
                raise AssertionError("assembly failure was swallowed")
            telemetry.assert_not_called()
app = main.create_app()
assert app.openapi()["paths"] == {}
assert consumer.create_app() is not None
"""


def test_generated_factories_preserve_synchronous_assembly_ownership(
    template_repository: Path, tmp_path: Path
) -> None:
    run_copy(str(template_repository), tmp_path, defaults=True, vcs_ref="HEAD")
    run(tmp_path, sys.executable, "-c", FACTORY_CHECK)


def test_generated_worker_exposes_the_plain_dsn_and_empty_registry(
    template_repository: Path, tmp_path: Path
) -> None:
    run_copy(str(template_repository), tmp_path, defaults=True, vcs_ref="HEAD")
    run(
        tmp_path,
        sys.executable,
        "-c",
        """
from unittest.mock import Mock, patch
from app import task_worker
assert task_worker.driver_dsn("postgresql+asyncpg://user:password@localhost/test") == "postgresql://user:password@localhost/test"
with patch.object(task_worker, "build_worker") as build:
    runtime = Mock()
    connection = Mock()
    assert task_worker.build_task_worker(runtime, connection) is build.return_value
    registry = build.call_args.args[1]
    assert not registry.tasks and not registry.schedules
""",
    )
