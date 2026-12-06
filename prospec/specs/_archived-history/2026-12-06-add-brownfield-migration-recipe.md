# add-brownfield-migration-recipe — Archive Summary

- **Archived**: 2026-12-06
- **Original Created**: 2026-12-06T06:53:23.945Z
- **Quality Grade**: A
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/23

## User Story

- US-1：作為在 fast-ddd 服務中工作的 coding agent，我要從 `fast-ddd` skill 找到 brownfield migration recipe（前提、盤點、接管設定、分階段登錄 models、schema 對照與比對邊界），以便接手既有資料庫時不重跑既有 DDL、不越過原 rollback floor。
- US-2：作為框架維護者，我要 CI 以多 schema 的 legacy fixture 套用 recipe 的 patch，驗證接管、rollback floor 與往返。
- US-3：作為框架維護者，我要刻意的 model 或 revision 差異使服務的 migration 測試失敗，證明 schema 對照會抓到 Alembic check 的盲點。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | High | 新增 brownfield-migration recipe（含 worked-example patch）與 SKILL 索引、testing 規則、template-operations 同步 |
| example | Medium | 新增 recipe 驗收測試與 legacy fixture（`example/tests/template/brownfield/`），擴充 skill 契約測試 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-015 | ADDED | brownfield migration recipe 的接管與 CI 驗收 |
| REQ-TEMPLATE-013 | MODIFIED | skill 的非預設功能 recipe |

## Completion

- **Tasks**: 17/17 (100%), 4/4 [M]/[V] (not counted)
- **Acceptance Criteria**: REQ-TEMPLATE-015 AC1–AC8、REQ-TEMPLATE-013 皆由 fresh-context grader 判定 PASS
- **Commit**: `b701ed2` docs(template): add a brownfield postgresql migration recipe

## Review & Verify

- **Review**: 5 輪（含 break-glass 後新 loop 的 2 輪），累計 1 critical / 3 major / 8 minor。R-1（接管 default schema 時 include_name、nextval 與 PK 測試失效）、R-2（pg_dump --schema 未加引號）、R-3（env.py 在 configure 前未 commit）等 R-1～R-11 皆已修正。R-12 critical（`.prospec.yaml` 的 `test_evidence.exclude_knowledge: true` 依據不成立：`Makefile:16` 的 check-merge-conflict --all-files 掃描 Knowledge）在 review.md 仍標 open，處置為還原設定，後續另開 issue #44。
- **Verify**: Grade A；1/5 task-completion、4/5 knowledge-health、5/5 test-provenance 為 machine PASS；3/5 constitution 7 條全 PASS；2/5 grader 判兩條 REQ PASS，但 CLI 記為 not-adjudicated（acceptance baseline late-capture）；6 design not-applicable。根目錄 `make check` 通過（kernel 477、example 418，attempt a1f66e0f）。
- **Quality Log**: prospec-plan WARN（AC2 封閉清單、範圍前提、oracle 獨立性等，已於 plan 修訂）；prospec-tasks 一次 FAIL 後 WARN（T15 行數、Summary 行數）；prospec-review 第 3 輪 circuit breaker（fix_induced_threshold_exceeded，54.5%），以 Manual override「只剩 minor 文件修正，繼續 verify」放行；最後一輪 WARN 為 R-12；verify WARN：template README 997 tokens 接近 1000 預算、late-capture。

## Knowledge Update

- `prospec/ai-knowledge/modules/template/README.md`（八份 recipe、Modification Guide 第 7 條）
- `prospec/ai-knowledge/_glossary.md`（接管 schema、接管點、rollback floor）

<!-- prospec:escalation-history -->
## Escalation History

Lifetime events: 1. Overrides: 1. Completeness: legacy-partial.

| Ordinal | Station | Trigger | Event | State |
|---|---|---|---|---|
| 1 | prospec-review | fix_induced_threshold_exceeded | review:3 | not pending |

| Event | Station | Reason | Usage |
|---|---|---|---|
| review:3 | prospec-review | 只剩 minor 文件修正，繼續 verify | consumed by prospec-review:cf6c2929142ac0a43a2a120fda55bc9cd8da22a284d83b8ea15120effddd6c95 |
<!-- prospec:escalation-history-end -->
