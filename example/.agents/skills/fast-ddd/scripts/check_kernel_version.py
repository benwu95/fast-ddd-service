import argparse
import re
import sys
import tomllib
from pathlib import Path
from typing import cast

SKILL = Path(".agents/skills/fast-ddd/SKILL.md")
# Same field format as the framework's scripts/check_versions.py, which services do not ship.
MARKDOWN_FIELD = re.compile(r"^- ([^:`]+): `([^`]*)`$", re.MULTILINE)
UPGRADE_GUIDE = "docs/template-operations.md"
FAILURE = "fast-ddd kernel version check failed"
GIT_COMMIT = re.compile(r"[0-9a-fA-F]{40}")


class CheckError(Exception):
    pass


def skill_fields(skill: Path) -> dict[str, list[str]]:
    try:
        text = skill.read_text(encoding="utf-8")
    except OSError as error:
        raise CheckError(f"cannot read {SKILL}: {error.strerror}") from error
    fields: dict[str, list[str]] = {}
    for name, value in MARKDOWN_FIELD.findall(text):
        fields.setdefault(name, []).append(value)
    return fields


def skill_field(fields: dict[str, list[str]], name: str) -> str:
    found = fields.get(name, [])
    if len(found) != 1:
        raise CheckError(f"{SKILL} must contain exactly one `{name}` field")
    return found[0]


def _commit_sha(value: object) -> str | None:
    return value.lower() if isinstance(value, str) and GIT_COMMIT.fullmatch(value) else None


def _pinned_kernel_commit(root: Path) -> str | None:
    name = "pyproject.toml"
    try:
        source: object = tomllib.loads((root / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise CheckError(f"cannot read {name}: {error}") from error
    for key in ("tool", "uv", "sources"):
        if not isinstance(source, dict):
            return None
        source = cast(dict[str, object], source).get(key)
    if not isinstance(source, dict):
        return None
    sources = cast(dict[str, object], source)
    kernel_source = next(
        (
            value
            for name, value in sources.items()
            if re.sub(r"[-_.]+", "-", name).lower() == "fast-ddd-kernel"
        ),
        None,
    )
    if not isinstance(kernel_source, dict):
        return None
    entry = cast(dict[str, object], kernel_source)
    if not isinstance(entry.get("git"), str):
        return None
    return _commit_sha(entry.get("rev"))


def locked_kernel(root: Path, lock_name: str) -> tuple[str, str | None]:
    try:
        data = tomllib.loads((root / lock_name).read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise CheckError(f"{lock_name} does not exist; create it with `uv lock`") from error
    except (OSError, UnicodeError, tomllib.TOMLDecodeError) as error:
        raise CheckError(f"cannot read {lock_name}: {error}") from error
    packages: object = data.get("package", [])
    matches: list[dict[str, object]] = []
    for package in cast(list[object], packages) if isinstance(packages, list) else []:
        if isinstance(package, dict):
            entry = cast(dict[str, object], package)
            if entry.get("name") == "fast-ddd-kernel":
                matches.append(entry)
    version = matches[0].get("version") if len(matches) == 1 else None
    if not isinstance(version, str):
        raise CheckError(f"{lock_name} has no fast-ddd-kernel package with a version")
    source = matches[0].get("source")
    url = cast(dict[str, object], source).get("git") if isinstance(source, dict) else None
    commit = _commit_sha(url.partition("#")[2]) if isinstance(url, str) else None
    return version, commit


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the locked fast-ddd-kernel version and any Git commit pin"
    )
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[4])
    root = cast(Path, parser.parse_args(argv).root)
    problems: list[str] = []
    version = lock_name = locked = None
    locked_commit = None
    try:
        fields = skill_fields(root / SKILL)
    except CheckError as error:
        problems.append(str(error))
        fields = {}
    if fields or not problems:
        try:
            version = skill_field(fields, "Kernel version")
        except CheckError as error:
            problems.append(str(error))
        try:
            lock_name = skill_field(fields, "Kernel lock")
        except CheckError as error:
            problems.append(str(error))
    if lock_name is not None:
        try:
            locked, locked_commit = locked_kernel(root, lock_name)
        except CheckError as error:
            problems.append(str(error))
    try:
        pinned_commit = _pinned_kernel_commit(root)
    except CheckError as error:
        problems.append(str(error))
    else:
        if pinned_commit is not None and pinned_commit != locked_commit:
            actual_commit = f"`{locked_commit}`" if locked_commit is not None else "unknown"
            problems.append(
                f"pyproject.toml expects commit `{pinned_commit}`; resolved {actual_commit}"
            )
    if not problems and locked == version:
        print(f"fast-ddd-kernel {version} matches {lock_name}")
        return 0
    expected = f"`{version}`" if version else "unknown"
    actual = f"`{locked}`" if locked else "unknown"
    details = "".join(f"; {problem}" for problem in problems)
    print(
        f"{FAILURE}: skill expects fast-ddd-kernel {expected}; lock {lock_name or 'unknown'} "
        f"has {actual}{details}. Update the template and the kernel together; "
        f"see {UPGRADE_GUIDE}.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
