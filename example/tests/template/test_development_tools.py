import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from copier import run_copy

from scripts.check import FILES, SUITES, TEMPLATE_ARGS, main
from scripts.check_template import PROSPEC_PATH
from tests.template.support import (
    ROOT,
    git,
    isolated_environment,
    run,
    service_copy,
    venv_entries,
)

KERNEL_VERSION_SCRIPT = "template/.agents/skills/fast-ddd/scripts/check_kernel_version.py"
CHECK = "uv run --frozen --all-packages --all-groups python scripts/check.py"


def test_framework_check_runs_template_tools_and_drift() -> None:
    targets = (
        "tooling",
        "merge-conflict",
        "template-check",
        "template-ownership",
        "template-references",
    )
    for target in targets:
        result = run(ROOT, "make", "-n", target, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
    check = run(ROOT, "make", "--no-print-directory", "-n", "check").stdout.strip()
    assert check == CHECK
    kernel = run(ROOT / "kernel", "make", "--no-print-directory", "-n", "check").stdout
    assert kernel.splitlines().count("uv run --frozen coverage run -m pytest") == 1
    version = run(ROOT / "example", "make", "--no-print-directory", "-n", "kernel-version")
    assert version.stdout.strip() == (
        "uv run --no-project --python 3.13 python -I "
        ".agents/skills/fast-ddd/scripts/check_kernel_version.py"
    )
    commands = run(ROOT, "make", "-n", "tooling", "template-check").stdout.splitlines()
    assert [
        line.rsplit("python ", 1)[1]
        for line in commands
        if "python scripts/check_template.py" in line
    ] == ["scripts/check_template.py --snapshot"]
    gates = (
        f"ruff format --check scripts template {KERNEL_VERSION_SCRIPT}",
        f"ruff check scripts template {KERNEL_VERSION_SCRIPT}",
        f"pyright --project example/pyrightconfig.json scripts {KERNEL_VERSION_SCRIPT}",
        'pre-commit run check-merge-conflict --files"',
        "python scripts/check_versions.py",
        "python scripts/check_template.py --snapshot",
    )
    positions = [
        [index for index, line in enumerate(commands) if line.endswith(gate)] for gate in gates
    ]
    assert [len(found) for found in positions] == [1] * len(gates)
    assert [index for found in positions for index in found] == sorted(
        index for found in positions for index in found
    )
    (gate,) = positions[3]
    assert commands[gate].startswith("bash -o pipefail -c ")
    assert "git ls-files -z -- ':(exclude)prospec' | xargs -0r " in commands[gate]


def test_ci_requires_every_local_suite_and_propagates_failure(tmp_path: Path) -> None:
    jobs = yaml.safe_load((ROOT / ".github/workflows/check.yml").read_text())["jobs"]
    assert jobs["suite"]["strategy"]["max-parallel"] == 8
    assert jobs["suite"]["strategy"]["matrix"] == {"name": list(SUITES)}
    assert set(SUITES) == {"kernel", "example", "tooling", *TEMPLATE_ARGS}
    assert SUITES["kernel"] == [["make", "-C", "kernel", "check"]]
    assert SUITES["tooling"] == [["make", "tooling", "template-check"]]
    assert SUITES["example"] == [
        ["make", "kernel-version", "lockcheck", "lint", "typecheck", "imports"],
        ["coverage", "run", "-m", "pytest", "--ignore=tests/template"],
        ["coverage", "report"],
    ]
    assert jobs["suite"]["steps"][-1]["run"] == "make check-${{ matrix.name }}"
    assert jobs["quality"]["needs"] == "suite"
    assert jobs["quality"]["if"] == "always()"
    assert jobs["quality"]["steps"] == [{"run": 'test "${{ needs.suite.result }}" = success'}]
    shutil.copy2(ROOT / "Makefile", tmp_path)
    for suite in SUITES:
        (tmp_path / f"check-{suite}").mkdir()
        command = run(
            tmp_path, "make", "--no-print-directory", "-n", f"check-{suite}"
        ).stdout.strip()
        assert command == f'{CHECK} -- "$CHECK_SUITE"'
        result = run(tmp_path, "make", "--no-print-directory", "-s", "CHECK=echo", f"check-{suite}")
        assert result.stdout.strip() == f"-- {suite}"


def test_check_rejects_option_as_suite() -> None:
    result = run(
        ROOT, "make", f"CHECK={sys.executable} scripts/check.py", "check---help", check=False
    )
    assert result.returncode != 0
    assert "invalid choice" in result.stderr


def test_core_ignores_inherited_make_filters(tmp_path: Path) -> None:
    uv = tmp_path / "uv"
    uv.write_text('#!/bin/sh\ntest -z "$PYTEST_ADDOPTS" || exit 42\necho "${PWD##*/} $*"\n')
    uv.chmod(0o755)
    environment = isolated_environment(
        PATH=f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        MAKEFLAGS="PYTEST_ADDOPTS=--collect-only",
    )
    result = run(ROOT, "make", "--no-print-directory", "-s", "test-core", environment=environment)
    assert result.stdout.splitlines() == [
        f"{workspace} run --frozen python -m pytest -q tests/core"
        for workspace in ("kernel", "example")
    ]


def test_check_runs_every_suite_without_inherited_filters(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PYTEST_ADDOPTS", "--collect-only")
    monkeypatch.setenv("MAKEFLAGS", "PYTEST_ADDOPTS=--collect-only")
    for suite in SUITES:
        monkeypatch.setitem(SUITES, suite, [])
    probe = "import os, sys; sys.exit(0 if 'PYTEST_ADDOPTS' in os.environ else 42)"
    makefile = tmp_path / "Makefile"
    makefile.write_text('probe:\n\t@test -z "$$PYTEST_ADDOPTS"\n')
    SUITES["kernel"] = [
        ["make", "-f", str(makefile), "probe"],
        [sys.executable, "-c", probe],
    ]
    assert main(["kernel"]) == 42
    assert main([]) == 1
    SUITES["kernel"] = []
    assert main([]) == 0


@pytest.mark.parametrize("omit_tools", [True, False])
def test_check_rejects_incomplete_matrix(tmp_path: Path, omit_tools: bool) -> None:
    workflow = Path(".github/workflows/check.yml")
    config = yaml.safe_load((ROOT / workflow).read_text())
    matrix = config["jobs"]["suite"]["strategy"]["matrix"]
    if omit_tools:
        matrix["name"].remove("tools")
    else:
        matrix["exclude"] = [{"name": "kernel"}]
    (tmp_path / workflow).parent.mkdir(parents=True)
    (tmp_path / workflow).write_text(yaml.safe_dump(config))
    with (
        patch("scripts.check.ROOT", tmp_path),
        patch("scripts.check._run", return_value=0) as execute,
    ):
        assert main(["kernel"]) != 0
        execute.assert_not_called()


def test_template_suites_cover_new_files_and_disjoint_partitions() -> None:
    paths = [f"tests/template/test_{file}.py" for files in FILES.values() for file in files]
    assert len(paths) == len(set(paths))
    assert all((ROOT / "example" / path).is_file() for path in paths)
    assert TEMPLATE_ARGS["contracts"] == ["tests/template", *(f"--ignore={p}" for p in paths)]
    for name, files in FILES.items():
        expected = [f"tests/template/test_{file}.py" for file in files]
        if name in TEMPLATE_ARGS:
            assert TEMPLATE_ARGS[name] == expected
        else:
            positive = TEMPLATE_ARGS[f"{name}-a"]
            assert positive[:-1] == [*expected, "-k"]
            assert TEMPLATE_ARGS[f"{name}-b"] == [*expected, "-k", f"not ({positive[-1]})"]


def _merge_conflict_gate(directory: Path) -> subprocess.CompletedProcess[str]:
    environment = isolated_environment(
        PATH=f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        GIT_CEILING_DIRECTORIES=str(directory.parent),
        LC_ALL="C",
    )
    return run(directory, "make", "merge-conflict", "UV=", check=False, environment=environment)


def test_prospec_exclusion_follows_prospec_config() -> None:
    config = yaml.safe_load((ROOT / ".prospec.yaml").read_text())
    base_dir = config["paths"]["base_dir"]
    assert config["test_evidence"] == {"exclude_knowledge": True}
    assert base_dir == PROSPEC_PATH
    gate = run(ROOT, "make", "-n", "merge-conflict").stdout
    assert f"git ls-files -z -- ':(exclude){base_dir}'" in gate


def test_merge_conflict_gate_skips_prospec_only(tmp_path: Path) -> None:
    for name in ("Makefile", ".pre-commit-config.yaml"):
        shutil.copy2(ROOT / name, tmp_path / name)
    outside = _merge_conflict_gate(tmp_path)
    assert outside.returncode != 0
    assert "not a git repository" in outside.stderr

    git(tmp_path, "init", "-b", "main")
    for name in ("prospec/ai-knowledge/notes.md", "prospec/specs/feature.md"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("Heading\n=======\n")
    (tmp_path / "service notes.md").write_text("clean\n")
    git(tmp_path, "add", ".")
    passed = _merge_conflict_gate(tmp_path)
    assert passed.returncode == 0, passed.stdout + passed.stderr

    (tmp_path / "service notes.md").write_text("<<<<<<< HEAD\n")
    failed = _merge_conflict_gate(tmp_path)
    assert failed.returncode != 0
    assert "service notes.md:1: Merge conflict string '<<<<<<<' found" in failed.stdout


def test_standalone_tools_run_from_the_service_root(
    template_repository: Path, tmp_path: Path
) -> None:
    run_copy(str(template_repository), tmp_path, defaults=True, vcs_ref="HEAD")
    result = run(tmp_path, "make", "--no-print-directory", "-n", "check", check=False)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0].endswith(
        "uv run --no-project --python 3.13 python -I "
        ".agents/skills/fast-ddd/scripts/check_kernel_version.py"
    )
    assert "make -C kernel" not in result.stdout
    assert "make -C example" not in result.stdout
    assert "coverage run -m pytest" in result.stdout
    hooks = yaml.safe_load((tmp_path / ".pre-commit-config.yaml").read_text())
    all_hooks = [hook for repo in hooks["repos"] for hook in repo["hooks"]]
    merge = next(hook for hook in all_hooks if hook["id"] == "check-merge-conflict")
    assert merge["args"] == ["--assume-in-merge"]
    workflow = yaml.safe_load((tmp_path / ".github/workflows/check.yml").read_text())
    commands = [step.get("run", "") for step in workflow["jobs"]["quality"]["steps"]]
    assert "make check" in commands
    assert any("check-merge-conflict --all-files" in command for command in commands)
    migration = run(tmp_path, "make", "-n", "migration", "name=add a field").stdout
    assert "--head service@head" in migration
    assert "--version-path alembic/versions" in migration


def test_standalone_ruff_skips_the_skill_reference_copy(
    template_repository: Path, tmp_path: Path
) -> None:
    run_copy(str(template_repository), tmp_path, defaults=True, vcs_ref="HEAD")
    unformatted = "import os\nx=1\n"
    reference = tmp_path / ".agents/skills/fast-ddd/references/example/app/sample.py"
    reference.parent.mkdir(parents=True, exist_ok=True)
    reference.write_text(unformatted)
    for command in (("check", "."), ("format", "--check", ".")):
        result = run(tmp_path, sys.executable, "-m", "ruff", *command, check=False)
        assert result.returncode == 0, result.stdout + result.stderr
    (tmp_path / "app/sample.py").write_text(unformatted)
    for command in (("check", "."), ("format", "--check", ".")):
        result = run(tmp_path, sys.executable, "-m", "ruff", *command, check=False)
        assert result.returncode == 1, result.stdout + result.stderr


def test_first_pre_commit_run_leaves_the_service_unchanged(
    generated_service: Path, tmp_path: Path
) -> None:
    before = venv_entries(generated_service)
    service = service_copy(generated_service, tmp_path / "service")
    git(service, "add", "--all", "--", ".", ":(exclude).venv")

    hooks = run(
        service,
        "uv",
        "run",
        "--frozen",
        "pre-commit",
        "run",
        "--all-files",
        check=False,
        timeout=300,
    )

    assert hooks.returncode == 0, hooks.stdout + hooks.stderr
    changed = run(service, "git", "diff", "--stat", "--exit-code", check=False)
    assert changed.returncode == 0, changed.stdout
    # A clean run alone cannot tell fixed content from hooks that no longer see the files.
    corrupted: set[str] = set()
    for name in git(service, "ls-files", "-z").split("\0"):
        path = service / name
        if name and not path.is_symlink() and b"\0" not in path.read_bytes():
            path.write_bytes(path.read_bytes() + b" \n\n")
            corrupted.add(name)
    for hook in ("trailing-whitespace", "end-of-file-fixer"):
        fixed = run(
            service, "uv", "run", "--frozen", "pre-commit", "run", hook, "--all-files", check=False
        )
        assert fixed.returncode == 1, fixed.stdout + fixed.stderr
        assert {
            line.removeprefix("Fixing ")
            for line in fixed.stdout.splitlines()
            if line.startswith("Fixing ")
        } == corrupted
    assert venv_entries(generated_service) == before
