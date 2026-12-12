UV := uv run --frozen --package example-service
KERNEL_VERSION_SCRIPT := template/.agents/skills/fast-ddd/scripts/check_kernel_version.py
PROSPEC_PATH := prospec

.PHONY: check test-core tooling merge-conflict template-check template-ownership template-references

CHECK := uv run --frozen --all-packages --all-groups python scripts/check.py

check:
	$(CHECK)

.PHONY: FORCE
FORCE:

export CHECK_SUITE
check-%: override CHECK_SUITE = $*
check-%: FORCE
	$(CHECK) -- "$$CHECK_SUITE"

test-core:
	cd kernel && env -u PYTEST_ADDOPTS uv run --frozen python -m pytest -q tests/core
	cd example && env -u PYTEST_ADDOPTS uv run --frozen python -m pytest -q tests/core

tooling:
	$(UV) ruff format --check scripts template $(KERNEL_VERSION_SCRIPT)
	$(UV) ruff check scripts template $(KERNEL_VERSION_SCRIPT)
	$(UV) pyright --project example/pyrightconfig.json scripts $(KERNEL_VERSION_SCRIPT)
	$(MAKE) merge-conflict
	$(UV) python scripts/check_versions.py

merge-conflict:
	bash -o pipefail -c "git ls-files -z -- ':(exclude)$(PROSPEC_PATH)' | xargs -0r $(UV) pre-commit run check-merge-conflict --files"

template-check:
	$(UV) python scripts/check_template.py --snapshot

template-ownership:
	$(UV) python scripts/check_template.py --update-ownership

template-references:
	$(UV) python scripts/check_template.py --sync-references
