import json
from pathlib import Path
from shutil import copytree
from typing import cast

import pytest

from tests.template.support import run, service_copy


@pytest.mark.parametrize("generated_service", ["path"], indirect=True)
@pytest.mark.parametrize("recipe", ["atomic_parent_child_batch", "redis_stream_consumer"])
def test_redis_recipe_in_generated_service(
    generated_service: Path, tmp_path: Path, recipe: str
) -> None:
    service = service_copy(generated_service, tmp_path / "service")
    package = tmp_path / recipe
    source = service / ".agents/skills/fast-ddd/references/example/tests/template" / package.name
    copytree(source, package)

    overlay = ("uv", "run", "--frozen", "--with", "redis==7.4.0")
    run(service, "make", "kernel-version")
    run(service, *overlay, "python", "-m", "pytest", "-c", "pytest.ini", str(package))

    config = cast(dict[str, object], json.loads((service / "pyrightconfig.json").read_text()))
    del config["venvPath"]
    del config["venv"]
    overlay_config = service / "pyrightconfig.overlay.json"
    overlay_config.write_text(json.dumps(config))
    run(
        service,
        *overlay,
        "python",
        "-c",
        """
import runpy
import sys

sys.argv[1:1] = ["--pythonpath", sys.executable]
runpy.run_module("pyright", run_name="__main__", alter_sys=True)
""",
        "--project",
        str(overlay_config),
        str(package),
    )
