# fix-first-run-pre-commit — Archive Summary

- **Archived**: 2026-12-05
- **Original Created**: 2026-12-05T07:42:18.614Z
- **Quality Grade**: A
- **Issue**: #22

## User Story

As a 以 template 建立新服務的 Python 開發者,
I want 剛產生並安裝好的服務第一次執行全部 pre-commit-stage hooks 就通過且不改寫檔案,
So that 初始化後的第一個 commit 不會被 hooks 擋下，也不會出現非自己造成的變更。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | Low | `pyproject.toml.jinja`、`.copier-answers.yml.jinja` 檔尾 whitespace control；`recipes/app-lib.md` 的空白 context line 改為空行；README Modification Guide 1 註明首次 pre-commit 驗收 |
| example | Low | recipe 副本經 recopy 同步；`example/tests/template/` 新增首次 hooks 測試、共用 `service_copy`／`venv_entries`、修正 update fixture 的 answers 檔尾 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-005 | MODIFIED | 新增：git／path 生成服務首次執行全部 pre-commit hooks 回傳 0 且工作樹無變更，hooks 設定不為此排除生成檔 |

## Completion

- **Tasks**: 5/5 code tasks (100%)；5/5 [V] 驗證任務亦完成（不計入分母）
- **Acceptance Criteria**: 3/3（首次 hooks 通過、recipe diff 仍可套用並維持四個 contracts、三種模式檔尾單一換行且內容不變）

## Review & Verify

- **Review**: 4 round(s), 0 critical / 2 major — F-1（test-quality）測試無法區分「生成內容已修正」與「hooks 設定排除生成檔」，第 3 輪改為行為 sentinel 修正整個類別；F-4（maintainability，第 3 輪 fix-induced）sentinel 的 end-of-file-fixer 期望依賴 hook 順序；另 2 minor（F-2 tasks 描述與 README 不符、F-3 update fixture 多寫換行）。全部 fixed，第 4 輪 review-clean，graded_by fresh-subagent。
- **Verify**: Grade A — task-completion PASS、delta-spec-compliance PASS（fresh-subagent）、constitution PASS（7 條規則：4 PASS、3 API 相關 not-applicable）、tests PASS、design not-applicable、knowledge WARN；root `make check` exit 0（kernel 477 passed、example 401 passed、template drift 一致）。
- **Quality Log**: prospec-plan WARN（verifier 10 則建議已併入 plan／delta-spec／proposal）；prospec-tasks WARN（verifier 5 則建議已併入 tasks.md）；prospec-review 第 1～3 輪 WARN（F-1、F-4 待修）、第 4 輪 PASS；prospec-verify knowledge WARN 來自 plugin module 於 main commit `91d4766`（root README credit）既有的 stale，非本 change 造成。

## Knowledge Update

Module documentation to check:
- `prospec/ai-knowledge/modules/template/README.md`（已同步並以 `prospec knowledge verify` 戳記）
- `prospec/ai-knowledge/modules/plugin/README.md`（既有 stale，需另行確認後戳記）
