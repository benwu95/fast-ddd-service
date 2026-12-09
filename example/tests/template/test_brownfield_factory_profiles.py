from pathlib import Path
from shutil import copyfile

import pytest

from tests.template.support import ROOT, isolated_environment, run, service_copy

SAMPLE = ROOT / "docs/brownfield-factory-profiles"


@pytest.mark.parametrize("generated_service", ["path"], indirect=True)
def test_factory_profiles_in_generated_service(generated_service: Path, tmp_path: Path) -> None:
    service = service_copy(generated_service, tmp_path / "service")
    copyfile(SAMPLE / "factory_profiles.py", service / "app/factory_profiles.py")
    copyfile(SAMPLE / "test_factory_profiles.py", service / "tests/test_factory_profiles.py")

    run(
        service,
        "uv",
        "run",
        "--frozen",
        "python",
        "-m",
        "pytest",
        "tests/test_factory_profiles.py",
        environment=isolated_environment(Adoption_Export_Limit="25"),
    )
    run(service, "make", "typecheck")
