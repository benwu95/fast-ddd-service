from pathlib import Path
from shutil import copytree

import pytest

from tests.template.support import run, service_copy


@pytest.mark.parametrize("generated_service", ["path"], indirect=True)
def test_transaction_side_effects_recipe_in_generated_service(
    generated_service: Path, tmp_path: Path
) -> None:
    service = service_copy(generated_service, tmp_path / "service")
    package = tmp_path / "brownfield_transaction_side_effects"
    source = service / ".agents/skills/fast-ddd/references/example/tests/template" / package.name
    copytree(source, package)

    run(service, "make", "kernel-version")
    run(
        service, "uv", "run", "--frozen", "python", "-m", "pytest", "-c", "pytest.ini", str(package)
    )
    run(
        service, "uv", "run", "--frozen", "pyright", "--project", "pyrightconfig.json", str(package)
    )
