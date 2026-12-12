import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = "tests/template"
FILES = {
    "tools": ("development_tools", "service_skill_contract", "kernel_version_check"),
    "migration": ("brownfield_migration_recipe",),
    "processes": ("processes",),
    "container": ("container",),
    "quality": ("quality_contract",),
    "conflicts": ("update_conflicts",),
    "bootstrap": ("migration_bootstrap", "runtime_collection", "runtime_generation"),
    "identity": ("legacy_identity_recipe", "app_lib_recipe"),
    "recipes": (
        "atomic_parent_child_batch_recipe",
        "brownfield_factory_profiles",
        "durable_multi_step_dispatch_recipe",
        "http_sql_recipe",
        "transaction_side_effects_recipe",
    ),
    "generation": ("configuration", "generation", "skill_directory"),
    "updates": ("updates",),
    "drift": ("drift",),
}
TEMPLATE_ARGS = {
    name: [f"{TEMPLATE}/test_{file}.py" for file in files] for name, files in FILES.items()
}
TEMPLATE_ARGS["contracts"] = [
    TEMPLATE,
    *(f"--ignore={path}" for paths in TEMPLATE_ARGS.values() for path in paths),
]
# Each pair partitions one expensive file, including any cases added later.
for name, keyword in (("updates", "git"), ("drift", "ownership or reference")):
    paths = TEMPLATE_ARGS.pop(name)
    TEMPLATE_ARGS[f"{name}-a"] = [*paths, "-k", keyword]
    TEMPLATE_ARGS[f"{name}-b"] = [*paths, "-k", f"not ({keyword})"]

SUITES = {
    "kernel": [["make", "-C", "kernel", "check"]],
    "example": [
        ["make", "kernel-version", "lockcheck", "lint", "typecheck", "imports"],
        ["coverage", "run", "-m", "pytest", f"--ignore={TEMPLATE}"],
        ["coverage", "report"],
    ],
    "tooling": [["make", "tooling", "template-check"]],
    **{
        name: [["python", "-m", "pytest", "-p", "no:cacheprovider", "--durations=5", *args]]
        for name, args in TEMPLATE_ARGS.items()
    },
}


def _run(name: str) -> int:
    started = time.monotonic()
    print(f"[{name}] starting", flush=True)
    with tempfile.TemporaryDirectory(prefix="fast-ddd-") as directory:
        env = dict(os.environ, PYTEST_DEBUG_TEMPROOT=directory)
        # A nested make can restore pytest filters from command-line overrides.
        for key in ("PYTEST_ADDOPTS", "MAKEFLAGS", "GNUMAKEFLAGS", "MFLAGS", "MAKEOVERRIDES"):
            env.pop(key, None)
        cwd = ROOT if name in {"kernel", "tooling"} else ROOT / "example"
        for command in SUITES[name]:
            result = subprocess.run(
                command,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            print(f"[{name}] {' '.join(command)}\n{result.stdout}", flush=True)
            if result.returncode:
                print(f"[{name}] failed in {time.monotonic() - started:.1f}s", flush=True)
                return result.returncode
    print(f"[{name}] passed in {time.monotonic() - started:.1f}s", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", nargs="?", choices=SUITES)
    args = parser.parse_args(argv)
    workflow = yaml.safe_load((ROOT / ".github/workflows/check.yml").read_text())
    if workflow["jobs"]["suite"]["strategy"]["matrix"] != {"name": list(SUITES)}:
        print("Check matrix must run every suite exactly once", file=sys.stderr)
        return 1
    # Avoid starting Apple's /usr/bin/git launcher for every file Copier renders.
    if sys.platform == "darwin" and shutil.which("git") == "/usr/bin/git":
        git_dir = subprocess.check_output(["git", "--exec-path"], text=True).strip()
        os.environ["PATH"] = os.pathsep.join((git_dir, os.environ["PATH"]))
    if args.suite:
        return _run(args.suite)
    jobs = int(os.environ.get("CHECK_JOBS", min(6, os.process_cpu_count() or 1)))
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        # Start long Copier and service checks early so short suites can fill the tail.
        slow = {
            "processes",
            "quality",
            "conflicts",
            "migration",
            "updates-a",
            "updates-b",
            "drift-a",
            "drift-b",
        }
        order = sorted(SUITES, key=lambda suite: suite not in slow)
        results = list(pool.map(_run, order))
        return int(any(results))


if __name__ == "__main__":
    sys.exit(main())
