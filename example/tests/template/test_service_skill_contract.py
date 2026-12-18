import importlib
import inspect
import re
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
import yaml
from copier import run_copy

from scripts.check_versions import MARKDOWN_FIELD
from tests.template.support import KERNEL_VERSION, ROOT

SKILL_DIR = ROOT / "template/.agents/skills/fast-ddd"
SERVICE_SKILL = SKILL_DIR / "SKILL.md.jinja"
CODE_WORKFLOWS = (
    "bounded-context",
    "aggregate",
    "domain-command",
    "batch-operation",
    "event-handler",
    "mq-consumer",
    "background-task-and-cron",
)
WORKFLOWS = (*CODE_WORKFLOWS, "secret-protection")
RECIPES = (
    "export",
    "batch-operations",
    "atomic-parent-child-batch",
    "archive-snapshot",
    "operation-history",
    "batch-event-handler",
    "realtime-push",
    "legacy-socketio",
    "app-lib",
    "brownfield-migration",
    "http-sql",
    "legacy-identity",
    "brownfield-http-policy",
    "brownfield-read-projection",
    "staged-postgresql-write-functions",
    "brownfield-redis-cache",
    "redis-stream-consumer",
    "brownfield-transaction-side-effects",
    "durable-multi-step-dispatch",
    "brownfield-prometheus",
    "brownfield-sqs-worker",
)
RECIPE_SECTIONS = ("When to use", "Files to change", "Steps", "Required tests")
RECIPE_KERNEL_APIS = {
    "atomic-parent-child-batch": ("after_commit", "current_session_provider", "execute"),
    "brownfield-http-policy": (
        "build_telemetry",
        "execute",
        "principal_scope",
        "session_provider_scope",
        "trace_scope",
        "unit_of_work_context",
        "verify",
    ),
    "brownfield-read-projection": (
        "current_session_provider",
        "ensure_permission",
        "execute",
        "session_provider_scope",
        "unit_of_work_context",
    ),
    "staged-postgresql-write-functions": ("current_session_provider", "execute"),
    "brownfield-redis-cache": ("count_statements", "execute"),
    "brownfield-transaction-side-effects": ("after_commit", "current_session_provider", "execute"),
    "legacy-socketio": ("after_commit", "current_session_provider", "execute"),
    "legacy-identity": ("execute", "register_constraint_error", "current_principal"),
    "batch-event-handler": ("subscribe_batch", "apply_event_batch"),
    "realtime-push": (
        "create_realtime_emitter",
        "configure_realtime",
        "push_after_commit",
        "mount_realtime",
    ),
}
BROWNFIELD_PREMISES = (
    ("every schema", "only"),
    ("depend",),
    ("default schema", "kernel"),
    ("major",),
)
LEGACY_IDENTITY_PREMISES = (("claim", "JWT"), ("path", "pattern"), ("epoch", "unit"))
BROWNFIELD_READ_PROJECTION_PREMISES = (
    ("Read-only", "snapshot_metadata", "aggregate"),
    ("authorization", "contracts", "operation-history"),
    ("PostgreSQL", "asyncpg", "A/A"),
)
# (rule file, section) pairs that still apply to a table that keeps its legacy identity
LEGACY_IDENTITY_RULES = (
    ("layering", "Dependency rules"),
    ("layering", "Shared code"),
    ("layering", "Layers"),
    ("api", "Status codes"),
    ("api", "Error codes"),
    ("api", "Naming"),
    ("api", "Routing"),
    ("security", "Authentication and authorization"),
    ("security", "Tenant isolation"),
    ("time-and-serialization", "Serialization"),
    ("testing", "Test infrastructure"),
)
RECIPE_STEPS_KERNEL_APIS = {
    "redis-stream-consumer": (
        "after_commit",
        "execute",
        "session_provider_scope",
        "unit_of_work_context",
    ),
    "brownfield-sqs-worker": ("execute", "session_provider_scope", "unit_of_work_context"),
    "durable-multi-step-dispatch": ("build_worker", "enqueue", "execute", "task"),
}
LEGACY_IDENTITY_ROUTE = "references/recipes/legacy-identity.md"
BROWNFIELD_BOUNDARIES = (
    "Split DDL",
    "Composite primary key order",
    "Owned sequence default",
    "Non-owned sequence default",
    "Computed expression",
)
# Each keyword's first step must not come before the previous keyword's first step.
BROWNFIELD_STEP_ORDER = (
    "takeover schemas",
    "rollback floor",
    "takeover point",
    "premises",
    "initialize_service_baseline",
    "SHA-256",
    "takeover_schemas",
    "include_name",
    "pg_dump",
)
KERNEL_NAME = re.compile(r"\bfast_ddd(?:_adapter|_port|_devtools)?(?:\.\w+)+")
CALL_NAME = re.compile(r"\b(\w+)\(")
CODE_WORKFLOW_SECTIONS = ("Files to change", "Rules to load", "Reference code", "Required tests")
RULE_SECTIONS = {
    "layering": ("Layers", "Dependency rules", "Shared code"),
    "time-and-serialization": ("Time", "Serialization"),
    "api": ("Routing", "Status codes", "Error codes", "Naming"),
    "security": ("Tenant isolation", "Authentication and authorization"),
    "testing": ("Required tests per aggregate", "Test infrastructure"),
}
DECISIONS = (
    "Where shared code lives",
    "Why domain events store tracing context",
    "When to enable archive snapshots",
    "When to use an event handler instead of calling a use case",
    "Nested SessionProvider use",
    "Writing a batch use case",
    "Domain command or PATCH",
    "409 or 422",
    "When a repository may use the global tenant scope",
    "Why organization_id comes from the aggregate",
)
SECRET_PROTECTION_STEPS = (
    "Identify the host.",
    "Read the current documentation.",
    "Propose user-level settings.",
    "Wait for approval.",
    "Apply.",
    "Verify with probes.",
    "Run make check.",
    "Report gaps.",
)
REFERENCE_PATH = re.compile(r"`(references/[^`\s]+)`")
ENVIRONMENT_NAMES = "python3 -c 'import os; print(sorted(os.environ))'"
NEVER_MODIFY_REPOSITORY = (
    "Never create, modify or delete tracked files or configuration in this repository,"
    " including `.env` files, project-level host settings, `.gitignore` or the"
    " template-tracked skill; the only expected writes are the ignored build and test"
    " artifacts that `make check` itself produces (`.venv/`, `.coverage`, `.pytest_cache/`,"
    " `.ruff_cache/`, `__pycache__/`)."
)


def frontmatter(path: Path) -> tuple[dict[str, object], str]:
    _, header, body = path.read_text().split("---\n", 2)
    return yaml.safe_load(header), body


def headings(text: str) -> list[str]:
    return re.findall(r"^## (.+)$", text, re.MULTILINE)


def section(text: str, heading: str) -> str:
    match = re.search(
        rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.MULTILINE | re.DOTALL
    )
    assert match, heading
    body = match.group(1).strip()
    assert body, heading
    return body


def markdown_files() -> list[Path]:
    references = SKILL_DIR / "references"
    return [
        SERVICE_SKILL,
        *sorted(
            path
            for path in references.rglob("*.md")
            if path.relative_to(references).parts[0] != "example"
        ),
    ]


def test_service_skill_uses_portable_frontmatter_and_renders_the_kernel_version() -> None:
    metadata, body = frontmatter(SERVICE_SKILL)
    assert metadata == {"name": "fast-ddd", "description": metadata["description"]}
    assert isinstance(metadata["description"], str)
    assert metadata["description"]
    assert "{{ kernel_version }}" in body
    assert body.count("\n# fast-ddd\n") == 1
    assert "../" not in body.replace("'../uv.lock'", "")
    assert "${CLAUDE_" not in body


@pytest.mark.parametrize(("source", "lock"), [("git", "uv.lock"), ("workspace", "../uv.lock")])
def test_rendered_skill_names_the_kernel_lock_for_each_source(
    template_repository: Path, tmp_path: Path, source: str, lock: str
) -> None:
    run_copy(
        str(template_repository),
        tmp_path,
        defaults=True,
        vcs_ref="HEAD",
        quiet=True,
        data={"kernel_source": source},
    )
    skill = (tmp_path / ".agents/skills/fast-ddd/SKILL.md").read_text()

    assert dict(MARKDOWN_FIELD.findall(skill)) == {
        "Kernel version": KERNEL_VERSION,
        "Kernel lock": lock,
    }


def test_generated_service_orders_jwks_migration_before_kernel_upgrade(
    template_repository: Path, tmp_path: Path
) -> None:
    run_copy(str(template_repository), tmp_path, defaults=True, vcs_ref="HEAD", quiet=True)
    guide = (tmp_path / "docs/template-operations.md").read_text()
    migration = section(guide, "JWKS 來源與升級順序")
    steps = re.findall(r"^\d+\. (.+)$", migration, re.MULTILINE)
    assert [re.findall(r"`([^`]+)`", step) for step in steps] == [
        ["issuer", "jwks_uri"],
        ["JWT", "jwks_url", "JWT__JWKS_URL"],
        ["copier update", "pyproject.toml", "uv.lock"],
        [
            "uv lock --upgrade-package fast-ddd-kernel",
            "uv sync --frozen",
            "make kernel-version",
            "make check",
        ],
    ]
    assert "HTTPS" in steps[0]
    assert "HTTP" in steps[1]
    assert "不跟隨" in migration
    assert "重新導向" in migration
    references = tmp_path / ".agents/skills/fast-ddd/references"
    security = section(
        (references / "rules/security.md").read_text(), "Authentication and authorization"
    )
    rules = [line for line in security.splitlines() if line.startswith("- JWKS source")]
    assert len(rules) == 1
    assert re.findall(r"`([^`]+)`", rules[0]) == [
        "issuer",
        "jwks_uri",
        "JWT",
        "JWT__JWKS_URL",
        "docs/template-operations.md",
    ]
    assert "HTTPS" in rules[0]
    assert "redirects" in rules[0]
    recipe = section((references / "recipes/http-sql.md").read_text(), "Steps")
    assert any(line.startswith("2. ") and "final HTTPS" in line for line in recipe.splitlines())


def test_first_step_stops_on_a_version_mismatch_without_changes() -> None:
    _, body = frontmatter(SERVICE_SKILL)
    assert headings(body)[0] == "Step 1: Check the kernel version"
    step = section(body, "Step 1: Check the kernel version")
    script = (SKILL_DIR / "scripts/check_kernel_version.py").read_text()
    failure = re.search(r'^FAILURE = "([^"]+)"$', script, re.MULTILINE)
    assert failure
    outcomes = re.findall(r"^- (.+?):", step, re.MULTILINE)
    assert outcomes == [
        "The command succeeds",
        f"The output contains `{failure.group(1)}`",
        "It fails without that message",
    ]
    assert "`make kernel-version`" in step
    assert "exit 1" not in step.lower()
    guide = (ROOT / "template/docs/template-operations.md").read_text()
    upgrade = re.search(r'"([^"]+)" in `docs/template-operations.md`', step)
    assert upgrade
    assert f"## {upgrade.group(1)}" in guide


def test_skill_lists_every_workflow_and_rule_file() -> None:
    _, body = frontmatter(SERVICE_SKILL)
    workflows = REFERENCE_PATH.findall(section(body, "Workflows"))
    rules = REFERENCE_PATH.findall(section(body, "Rules"))

    assert workflows == [f"references/workflows/{name}.md" for name in WORKFLOWS]
    assert sorted(
        path.stem for path in (SKILL_DIR / "references/workflows").glob("*.md")
    ) == sorted(WORKFLOWS)
    assert sorted(rules) == sorted(f"references/rules/{name}.md" for name in RULE_SECTIONS)
    assert sorted(path.stem for path in (SKILL_DIR / "references/rules").glob("*.md")) == sorted(
        RULE_SECTIONS
    )
    assert "`references/decisions.md`" in body


@pytest.mark.parametrize("name", CODE_WORKFLOWS)
def test_code_workflow_names_files_rules_reference_code_and_tests(name: str) -> None:
    text = (SKILL_DIR / f"references/workflows/{name}.md").read_text()
    found = headings(text)
    for heading in CODE_WORKFLOW_SECTIONS:
        assert found.count(heading) == 1, (name, heading)
    rules = REFERENCE_PATH.findall(section(text, "Rules to load"))
    assert rules
    assert {path.removeprefix("references/rules/") for path in rules} <= {
        f"{rule}.md" for rule in RULE_SECTIONS
    }
    examples = REFERENCE_PATH.findall(section(text, "Reference code"))
    assert examples
    assert all(path.startswith("references/example/") for path in examples)
    assert section(text, "Required tests")


def test_aggregate_workflow_generates_only_default_crud() -> None:
    text = (SKILL_DIR / "references/workflows/aggregate.md").read_text()
    defaults = re.findall(r"^- `([^`]+)`", section(text, "Generated by default"), re.MULTILINE)

    assert defaults == ["list", "get", "create", "PATCH", "delete"]


def test_generated_authorization_contract(template_repository: Path, tmp_path: Path) -> None:
    run_copy(str(template_repository), tmp_path, defaults=True, vcs_ref="HEAD", quiet=True)
    refs = tmp_path / ".agents/skills/fast-ddd/references"
    for workflow in ("aggregate", "domain-command", "batch-operation"):
        text = (refs / f"workflows/{workflow}.md").read_text()
        steps = section(text, "Steps")
        assert steps.split("1. ", 1)[0].strip() == (
            "Before writing code, resolve the resource visibility policy in "
            "`references/rules/security.md`."
        )
        assert "references/rules/testing.md" in section(text, "Required tests")

    policy = section((refs / "rules/security.md").read_text(), "Resource visibility")
    assert "ask the service owner before generating code" in policy
    assert "| Operation | Required permission | Visible resources | Denial |" in policy
    assert markdown_rows(policy) == [
        ["List and count", "`expense:read`", "Own expenses", "Exclude from items and total"],
        ["Get", "`expense:read`", "Own expenses", "404"],
        ["Update", "`expense:update`", "Own expenses", "404"],
        ["Delete", "`expense:delete`", "Own expenses", "404"],
    ]
    rules = [line for line in policy.splitlines() if line.startswith("- ")]
    assert len(rules) == 4, rules
    for rule, required in zip(
        rules,
        (
            ("tenant filter", "Keep this policy for billing"),
            ("verified principal", "Reject client attempts", "reassignment"),
            ("items and total before pagination", "under lock", "concurrent revocation"),
            ("each batch item", "fallback", "data, version and events unchanged"),
        ),
        strict=True,
    ):
        assert all(term in rule for term in required), rule

    tests = section((refs / "rules/testing.md").read_text(), "Authorization tests")
    expected = {
        "Organization sharing": ("list, count, read and change", "other's shared records"),
        "Owner only": ("items and total", "get, PATCH, DELETE", "stale version"),
        "Mixed batch": ("visible and hidden", "each result", "as its owner"),
        "Missing permission": ("remove only", "403", "auth.permission_denied", "expect success"),
    }
    rows = markdown_rows(tests)
    assert [row[0] for row in rows] == list(expected)
    for case, behavior in rows:
        assert all(term in behavior for term in expected[case]), (case, behavior)
    assert "compare the stored version, content and event history" in tests
    for name in ("test_invoice_api.py", "test_invoice_http_contract.py"):
        path = f"tests/port/{name}"
        assert f"references/example/{path}" in tests
        assert (refs / "example" / path).read_bytes() == (ROOT / "example" / path).read_bytes()


def test_every_referenced_skill_path_exists() -> None:
    missing = [
        (path.relative_to(SKILL_DIR).as_posix(), reference)
        for path in markdown_files()
        for reference in REFERENCE_PATH.findall(path.read_text())
        if not (SKILL_DIR / reference.rstrip("/")).exists()
    ]

    assert missing == []


@pytest.mark.parametrize("rule", RULE_SECTIONS)
def test_rule_files_cover_their_design_topics(rule: str) -> None:
    text = (SKILL_DIR / f"references/rules/{rule}.md").read_text()
    for heading in RULE_SECTIONS[rule]:
        assert headings(text).count(heading) == 1, (rule, heading)
        assert section(text, heading)


def test_jwks_rotation_guidance() -> None:
    security = (SKILL_DIR / "references/rules/security.md").read_text()
    auth = section(security, "Authentication and authorization")
    links = [line for line in auth.splitlines() if "JWKS rotation" in line]
    assert links == [
        "- Before changing the issuer's signing keys or upgrading the kernel, follow "
        "the JWKS rotation instructions in `docs/template-operations.md`."
    ]
    guide = (ROOT / "template/docs/template-operations.md").read_text()
    rotation = section(guide, "JWKS 金鑰輪替")
    steps = re.findall(r"^([0-9]+)\. \*\*(.+?)\*\* (.+)$", rotation, re.MULTILINE)
    assert [(number, title) for number, title, _ in steps] == [
        ("1", "檢查設定"),
        ("2", "估算流量"),
        ("3", "安排輪替"),
        ("4", "升級服務"),
    ]
    settings, limits, rollover, upgrade = [text for _, _, text in steps]
    assert "JWT__JWKS_CACHE_SECONDS" in settings
    assert "正整數" in settings
    assert "每個驗證器" in limits
    assert "5 秒與 TTL 的較小值" in limits
    assert "失敗後退避 5 秒" in limits
    assert "最多傳送 3 次" in limits
    assert "所有程序" in limits
    assert "gateway" in limits
    assert "預先發布" in rollover
    assert "舊 token" in rollover
    assert "在途" in rollover
    assert "下一次" in rollover
    assert "kernel" in upgrade
    assert "uv.lock" in upgrade


def test_decision_records_cover_each_design_decision() -> None:
    text = (SKILL_DIR / "references/decisions.md").read_text()

    assert headings(text) == list(DECISIONS)
    for heading in DECISIONS:
        assert section(text, heading)


def test_secret_protection_requires_approval_and_stays_user_level() -> None:
    text = (SKILL_DIR / "references/workflows/secret-protection.md").read_text()
    steps = re.findall(r"^\d+\. \*\*([^*]+)\*\*", section(text, "Steps"), re.MULTILINE)
    never = section(text, "Never")

    assert steps == list(SECRET_PROTECTION_STEPS)
    assert "managed settings" in never
    assert NEVER_MODIFY_REPOSITORY in re.findall(r"^- (.+)$", never, re.MULTILINE)
    probes = section(text, "Steps").split("6. **Verify with probes.**", 1)[1].split("\n7. ", 1)[0]
    commands = re.findall(r"`([^`]+)`", probes)
    assert ENVIRONMENT_NAMES in commands
    assert "wc -c < .env" in commands
    assert not [command for command in commands if command.split()[:1] in (["env"], ["printenv"])]
    assert "Required tests" not in headings(text)


def test_operations_guide_copy_examples_do_not_override_the_kernel_version() -> None:
    guide = (ROOT / "template/docs/template-operations.md").read_text()
    create = section(guide, "建立服務與環境")

    assert re.findall(r"```(?:sh|bash)?\n(.*?)```", create, re.DOTALL)
    assert "kernel_version=" not in create


def test_cited_test_names_exist_in_the_reference_copy() -> None:
    defined = {
        name
        for path in (SKILL_DIR / "references/example/tests").rglob("*.py")
        for name in re.findall(r"^(?:async )?def (test_\w+)", path.read_text(), re.MULTILINE)
    }
    cited = {
        (path.relative_to(SKILL_DIR).as_posix(), name)
        for path in markdown_files()
        for name in re.findall(r"`(test_\w+)`", path.read_text())
    }
    # A recipe may also cite the tests its own worked example adds.
    patched = {
        (path.relative_to(SKILL_DIR).as_posix(), name)
        for path in markdown_files()
        for name in re.findall(r"^\+(?:async )?def (test_\w+)", path.read_text(), re.MULTILINE)
    }

    assert cited
    assert (
        sorted(
            (path, name)
            for path, name in cited
            if name not in defined and (path, name) not in patched
        )
        == []
    )


def resolve_kernel_name(qualified: str) -> object:
    parts = qualified.split(".")
    for split in range(len(parts), 0, -1):
        try:
            target: object = importlib.import_module(".".join(parts[:split]))
        except ModuleNotFoundError:
            continue
        for attribute in parts[split:]:
            target = getattr(target, attribute)
        return target
    raise AssertionError(qualified)


def kernel_callables(text: str) -> dict[str, list[object]]:
    """Every callable a recipe can reach from the kernel names it mentions, by short name."""
    table: dict[str, list[object]] = {}

    def add(name: str, value: object) -> None:
        if callable(value) and not name.startswith("_"):
            table.setdefault(name, []).append(value)
        if inspect.isclass(value):
            for member, attribute in vars(value).items():
                if not member.startswith("_") and callable(attribute):
                    table.setdefault(member, []).append(attribute)

    for qualified in KERNEL_NAME.findall(text):
        target = resolve_kernel_name(qualified)
        if isinstance(target, ModuleType):
            for name, value in vars(target).items():
                if getattr(value, "__module__", "").startswith("fast_ddd"):
                    add(name, value)
        else:
            add(qualified.rsplit(".", 1)[1], target)
    return table


def top_level_keywords(text: str, start: int) -> set[str]:
    """Keyword names inside the parentheses that open at ``start``, outside nested brackets."""
    depth, index, keywords = 0, start, set[str]()
    while index < len(text):
        char = text[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth == 0:
                return keywords
        elif depth == 1 and not (text[index - 1].isalnum() or text[index - 1] in "_."):
            match = re.match(r"(\w+)=(?!=)", text[index:])
            if match:
                keywords.add(match.group(1))
                index += len(match.group(0))
                continue
        index += 1
    return keywords


def kernel_calls(text: str) -> Iterator[tuple[str, set[str], list[object]]]:
    table = kernel_callables(text)
    for match in CALL_NAME.finditer(text):
        name = match.group(1)
        if name in table:
            yield name, top_level_keywords(text, match.end() - 1), table[name]


def accepts(function: object, keywords: set[str]) -> bool:
    if not callable(function):
        return False
    try:
        parameters = inspect.signature(function).parameters
    except (TypeError, ValueError):
        return False
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return True
    return keywords <= set(parameters)


def recipe(name: str) -> str:
    return (SKILL_DIR / f"references/recipes/{name}.md").read_text()


def test_skill_lists_every_recipe() -> None:
    _, body = frontmatter(SERVICE_SKILL)
    recipes = REFERENCE_PATH.findall(section(body, "Recipes"))

    assert recipes == [f"references/recipes/{name}.md" for name in RECIPES]
    assert sorted(path.stem for path in (SKILL_DIR / "references/recipes").glob("*.md")) == sorted(
        RECIPES
    )


@pytest.mark.parametrize("name", RECIPES)
def test_recipe_names_when_files_steps_and_tests(name: str) -> None:
    text = recipe(name)
    found = headings(text)

    for heading in RECIPE_SECTIONS:
        assert found.count(heading) == 1, (name, heading)
        assert section(text, heading)
    assert REFERENCE_PATH.findall(text)


@pytest.mark.parametrize("name", RECIPES)
def test_recipe_kernel_names_and_keywords_exist(name: str) -> None:
    text = recipe(name)
    checked = {call for call, _, _ in kernel_calls(text)}
    unknown = [
        (call, sorted(keywords))
        for call, keywords, candidates in kernel_calls(text)
        if not any(accepts(candidate, keywords) for candidate in candidates)
    ]

    assert unknown == []
    assert set(RECIPE_KERNEL_APIS.get(name, ())) <= checked
    if required_in_steps := RECIPE_STEPS_KERNEL_APIS.get(name):
        assert set(required_in_steps) <= {
            call for call, _, _ in kernel_calls(section(text, "Steps"))
        }


def test_mq_workflow_routes_redis_streams_to_the_service_owned_port() -> None:
    workflow = (SKILL_DIR / "references/workflows/mq-consumer.md").read_text()
    assert "references/recipes/redis-stream-consumer.md" in REFERENCE_PATH.findall(
        section(workflow, "When to use")
    )


def test_recipe_kernel_check_rejects_unknown_keywords() -> None:
    text = "Call `push_after_commit(name, 1, data, rooms=[x])` from `fast_ddd_adapter.realtime`."

    assert [
        (call, keywords)
        for call, keywords, candidates in kernel_calls(text)
        if not any(accepts(candidate, keywords) for candidate in candidates)
    ] == [("push_after_commit", {"rooms"})]


def test_export_recipe_bounds_rows_and_writes_text_cells() -> None:
    text = recipe("export")

    assert "MAX_EXPORT_ROWS = 10_000" in text
    assert re.search(r"422[^\n]*export_too_large|export_too_large[^\n]*422", text)
    assert set(re.findall(r"\blimit=(\w+)", text)) == {"MAX_EXPORT_ROWS", "1"}
    steps = section(text, "Steps")
    assert 'data_type = "s"' in steps
    assert "ILLEGAL_CHARACTERS_RE" in steps
    required = section(text, "Required tests")
    assert "tests/test_error_catalog.py" in required
    assert "\\x0b" in required


def test_batch_operations_recipe_covers_each_form() -> None:
    text = recipe("batch-operations")
    steps = section(text, "Steps")

    for form in ("Batch-create", "Batch-update", "Batch-delete"):
        assert f"{form}, use case" in steps
    for name in ("create_batch", "apply_batch", "success_status=201", "success_status=204"):
        assert name in steps


def test_batch_recipes_link_to_each_other() -> None:
    independent = "batch-operations"
    atomic = "atomic-parent-child-batch"
    batch_paths = {f"references/recipes/{name}.md" for name in (independent, atomic)}
    for name, other in ((independent, atomic), (atomic, independent)):
        references = REFERENCE_PATH.findall(section(recipe(name), "When to use"))
        assert [reference for reference in references if reference in batch_paths] == [
            f"references/recipes/{other}.md"
        ]


def markdown_rows(text: str) -> list[list[str]]:
    rows = [
        [cell.strip() for cell in line.strip().strip("|").split("|")]
        for line in text.splitlines()
        if line.startswith("|")
    ]
    return [row for row in rows[2:] if row]


def numbered_items(text: str) -> list[str]:
    return [item.strip() for item in re.split(r"^\d+\. ", text, flags=re.MULTILINE)[1:]]


def test_brownfield_recipe_lists_each_premise_with_its_check() -> None:
    premises = numbered_items(section(recipe("brownfield-migration"), "When to use"))

    assert len(premises) == len(BROWNFIELD_PREMISES), premises
    for premise, words in zip(premises, BROWNFIELD_PREMISES, strict=True):
        assert all(word in premise for word in words), (words, premise)
        assert "Check:" in premise, premise


def test_brownfield_recipe_names_each_boundary_and_its_check() -> None:
    text = recipe("brownfield-migration")
    rows = markdown_rows(section(text, "Comparison boundaries"))

    assert [row[0] for row in rows] == list(BROWNFIELD_BOUNDARIES)
    assert all(len(row) == 3 and row[1] and row[2] for row in rows), rows
    computed = next(row for row in rows if row[0] == "Computed expression")
    assert "filterwarnings" in " ".join(computed)
    pitfalls = section(text, "Pitfalls")
    for word in ("transaction_per_migration", "ownership", "privileges"):
        assert word in pitfalls, word


def test_brownfield_recipe_steps_follow_the_takeover_order() -> None:
    steps = numbered_items(section(recipe("brownfield-migration"), "Steps"))
    first = [
        next((i for i, step in enumerate(steps) if word in step), -1)
        for word in BROWNFIELD_STEP_ORDER
    ]

    assert -1 not in first, dict(zip(BROWNFIELD_STEP_ORDER, first, strict=True))
    assert first == sorted(first), dict(zip(BROWNFIELD_STEP_ORDER, first, strict=True))
    assert "version_table_schema" in "".join(steps)
    assert "recursive_version_locations" in "".join(steps)


def test_legacy_identity_recipe_lists_each_premise_with_its_check() -> None:
    when = section(recipe("legacy-identity"), "When to use")
    premises = numbered_items(when)

    assert len(premises) == len(LEGACY_IDENTITY_PREMISES), premises
    for premise, words in zip(premises, LEGACY_IDENTITY_PREMISES, strict=True):
        assert all(word in premise for word in words), (words, premise)
        assert "Check:" in premise, premise
    assert "`references/recipes/brownfield-migration.md`" in when
    assert "`references/workflows/aggregate.md`" in when


def test_brownfield_read_projection_recipe_lists_each_premise_with_its_check() -> None:
    when = section(recipe("brownfield-read-projection"), "When to use")
    premises = numbered_items(when)

    assert len(premises) == len(BROWNFIELD_READ_PROJECTION_PREMISES), premises
    for premise, words in zip(premises, BROWNFIELD_READ_PROJECTION_PREMISES, strict=True):
        assert all(word in premise for word in words), (words, premise)
        assert "Check:" in premise, premise
    for ref in (
        "`references/workflows/aggregate.md`",
        "`references/recipes/legacy-identity.md`",
        "`references/recipes/brownfield-migration.md`",
        "`references/recipes/brownfield-http-policy.md`",
        "`references/recipes/operation-history.md`",
    ):
        assert ref in when, ref


def test_legacy_identity_whitelist_names_existing_rule_sections() -> None:
    rows = markdown_rows(section(recipe("legacy-identity"), "Rules that still apply"))
    listed: list[tuple[str, str]] = []

    for path, scope, exceptions in rows:
        rule = re.fullmatch(r"`references/rules/([\w-]+)\.md`", path)
        assert rule, path
        heading = scope.split(":", 1)[0]
        listed.append((rule.group(1), heading))
        rule_section = section(
            (SKILL_DIR / f"references/rules/{rule.group(1)}.md").read_text(), heading
        )
        for quoted in re.findall(r'"([^"]+)"', scope + exceptions):
            assert quoted in rule_section, (path, heading, quoted)

    assert listed == list(LEGACY_IDENTITY_RULES)


def test_legacy_identity_tables_are_routed_away_from_the_aggregate_workflow() -> None:
    _, body = frontmatter(SERVICE_SKILL)
    workflow = (SKILL_DIR / "references/workflows/bounded-context.md").read_text()
    routes = [
        line
        for text in (section(body, "How to use this skill"), section(workflow, "When to use"))
        for line in text.splitlines()
        if "the unit is the table" in line
    ]

    assert len(routes) == 2, routes
    for route in routes:
        assert LEGACY_IDENTITY_ROUTE in route, route
        assert "instead of `references/workflows/aggregate.md`" in route, route
        assert "three premises" in route, route
    no_aggregate = [
        line
        for line in section(workflow, "When to use").splitlines()
        if "A context with no aggregate" in line
    ]
    assert len(no_aggregate) == 1, no_aggregate
    for text in (no_aggregate[0], *(section(workflow, h) for h in ("Steps", "Required tests"))):
        assert LEGACY_IDENTITY_ROUTE in text, text
    assert "legacy identity" in section(workflow, "Rules to load")
