import json
import sys
from importlib.metadata import distribution, distributions
from pathlib import Path
from platform import machine, python_version
from tomllib import loads

COMMON = frozenset({"fast-ddd-kernel", "httpx2", "httpcore2", "h11"})
WORKER = frozenset({"httpx", "httpcore", "pillow"})
DEV = frozenset({"pytest"})
ROLE_PACKAGES = {"api": COMMON, "worker": COMMON | WORKER, "dev": COMMON | WORKER | DEV}


def _main(role: str, lock_path: Path) -> None:
    lock = loads(lock_path.read_text(encoding="utf-8"))
    packages = {package["name"]: package for package in lock["package"]}
    installed = {item.metadata["Name"].lower(): item.version for item in distributions()}
    expected = {name: packages[name]["version"] for name in ROLE_PACKAGES[role]}
    actual = {name: installed[name] for name in (COMMON | WORKER | DEV) & installed.keys()}
    if actual != expected:
        raise SystemExit(f"{role}: expected {expected}, installed {actual}")

    source = distribution("fast-ddd-kernel").read_text("direct_url.json")
    if source is None:
        raise SystemExit("Missing installed kernel Git provenance")
    revision = json.loads(source)["vcs_info"]["commit_id"]
    locked_revision = packages["fast-ddd-kernel"]["source"]["git"].rsplit("#", 1)[1]
    if revision != locked_revision:
        raise SystemExit(f"Installed kernel {revision} differs from lock {locked_revision}")

    print(
        json.dumps(
            {
                "role": role,
                "python": python_version(),
                "machine": machine(),
                "kernelRevision": revision,
                "packages": actual,
            },
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    _main(sys.argv[1], Path(sys.argv[2]))
