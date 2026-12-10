# add-brownfield-read-projection-recipe — Archive Summary

- **Archived**: 2026-12-10
- **Original Created**: 2026-12-09T07:44:24.491Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/31

## User Story

作為接管既有 FastAPI 與 PostgreSQL 服務的後端開發者，我要依 `fast-ddd` 的 brownfield read projection recipe 建立只選取所需欄位的 scalar／DTO projection，並執行 SQL 診斷、計畫驗證與前後效能對照，以便在不改動共用 ORM metadata 的情況下保留既有授權、排序、分頁、NULL 與快照語意，並以可重現數據判斷是否出現效能回歸。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | High | 新增 `brownfield-read-projection.md`、`SKILL.md.jinja` 12 份清單、`check_template.py` 與同步參考副本 |
| example | High | 新增 `brownfield_read_projection` PostgreSQL 參考驗證套件與 `test_service_skill_contract.py` 契約測試 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-024 | ADDED | service-owned read projection recipe 與可重跑診斷量測套件 |
| REQ-TEMPLATE-013 | MODIFIED | `SKILL.md` Recipes 表擴充至十二份 recipe（納入 `brownfield-read-projection`） |

## Completion

- **Tasks**: 14/14 (100%) code tasks, 2 `[V]` tasks covered via isolated generated service + `make check`
- **Acceptance Criteria**: 4/4 (US-1.1–US-1.4)

## Review & Verify

- **Review**: 4 round(s), 4 critical / 7 major (cumulatively F-1..F-13) — 第 4 輪獨立審查確認全部 `fixed`、0 新增問題
- **Verify**: Grade S (`result: PASS`), Machine 1/5·4/5·5/5 PASS + Judgment `delta-spec-compliance`/`constitution` PASS (7/7 rules), `design` not-applicable; `prospec check --record-tests` `make check` exit 0 (kernel 481 + example 504 passed, 99% coverage, SC-003 隔離生成服務 9/9 passed)
- **Quality Log**: `prospec-plan` WARN (7), `prospec-tasks` FLAWS→PASS, `prospec-review` r1–r3 WARN→r4 PASS, `prospec-verify` Grade S PASS

## Knowledge Update

- `prospec/ai-knowledge/modules/template/service-skill.md`
- `prospec/ai-knowledge/modules/example/README.md`
- `prospec/ai-knowledge/module-map.yaml`
