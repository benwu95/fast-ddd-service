import re
from pathlib import Path

import pytest

from tests.template.support import ROOT, isolated_environment, run, service_copy, venv_entries

RECIPE = ROOT / "template/.agents/skills/fast-ddd/references/recipes/legacy-identity.md"
MODEL = "app/adapter/repository/roster/student_group_model.py"
REPOSITORY = "app/adapter/repository/roster/student_group_repository.py"
ROSTER_TESTS = (
    "tests/core/test_student_group.py",
    "tests/adapter/test_student_group_repository.py",
    "tests/port/test_student_group_api.py",
)
# file, text, replacement, tests that must fail
DIFFERENCES = {
    "primary key order": (
        MODEL,
        'PrimaryKeyConstraint("school_id", "term_code", "group_code")',
        'PrimaryKeyConstraint("school_id", "group_code", "term_code")',
        {"test_model_primary_key_matches_the_database_order"},
    ),
    "milliseconds": (
        REPOSITORY,
        'func.floor(extract("epoch", moment))',
        'func.floor(extract("epoch", moment) * 1000)',
        {
            "test_created_at_is_the_transaction_start_in_whole_seconds",
            "test_epoch_seconds_round_down",
        },
    ),
    "no tenant condition": (
        REPOSITORY,
        "    return StudentGroupModel.school_id == school_id\n",
        "    return StudentGroupModel.school_id == StudentGroupModel.school_id\n",
        {
            "test_a_duplicate_key_in_the_same_school_already_exists",
            "test_a_school_without_groups_lists_nothing",
            "test_another_school_gets_not_found_and_changes_nothing",
            "test_another_school_reads_and_writes_nothing",
            "test_update_changes_only_its_own_school",
        },
    ),
}

pytestmark = pytest.mark.parametrize("generated_service", ["path"], indirect=True)


@pytest.fixture(scope="module")
def service(generated_service: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    service = service_copy(generated_service, tmp_path_factory.mktemp("legacy") / "service")
    blocks = re.findall(r"^```diff\n(.*?)^```$", RECIPE.read_text(), re.MULTILINE | re.DOTALL)
    assert len(blocks) == 1
    patch = service.parent / "legacy-identity.diff"
    patch.write_text(blocks[0])
    run(service, "git", "apply", str(patch))
    return service


def test_recipe_patch_passes_the_service_quality_gate(
    generated_service: Path, service: Path
) -> None:
    before = venv_entries(generated_service)

    checked = run(
        service, "make", "check", check=False, timeout=300, environment=isolated_environment()
    )

    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert venv_entries(generated_service) == before


def roster_results(service: Path) -> tuple[int, set[str], set[str], str]:
    """Return code, failed and passed test names, and the report of the roster tests."""
    result = run(
        service,
        str(service / ".venv/bin/python"),
        "-m",
        "pytest",
        *ROSTER_TESTS,
        "-p",
        "no:cacheprovider",
        "-rA",
        check=False,
        timeout=300,
    )
    report = result.stdout + result.stderr
    failed = set(re.findall(r"^(?:FAILED|ERROR) \S+::(test_\w+)", report, re.MULTILINE))
    passed = set(re.findall(r"^PASSED \S+::(test_\w+)", report, re.MULTILINE))
    return result.returncode, failed, passed, report


@pytest.mark.parametrize("difference", DIFFERENCES)
def test_differences_fail_the_named_service_tests(service: Path, difference: str) -> None:
    path, original, replacement, failing = DIFFERENCES[difference]
    target = service / path
    source = target.read_text()
    assert source.count(original) == 1
    target.write_text(source.replace(original, replacement))
    try:
        returncode, failed, passed, report = roster_results(service)
    finally:
        target.write_text(source)

    assert returncode != 0, report
    assert failed == failing, report
    assert passed, report
    assert not passed & failing, report
