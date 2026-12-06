# exclude-prospec-from-checks — Archive Summary

- **Archived**: 2026-12-06
- **Original Created**: 2026-12-06T15:24:17.922Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/44

## User Story

**US-1：根目錄 make check 不讀 prospec/ [P0]** — 身為透過 prospec workflow 交付變更的框架開發者，希望根目錄 `make check` 的結果不受 `prospec/**` 的內容或路徑影響，讓 archive 改寫 Feature Spec、archived history 與 Knowledge 之後，不必為沒有程式變動的 commit 重跑完整 `make check`。

驗收情境：`prospec/specs/` 含單獨一行 `=======` 與外連 symlink 時 `make check` exit 0；`prospec/` 以外 tracked 檔含衝突標記時 gate 失敗並指出檔案與行號；`prospec/` 以外的外連 symlink 在快照寫入前拒絕；快照不複製 `prospec/` 的 tracked 與 untracked 檔案；`.prospec.yaml` 註解說明 `make check` 不讀 `prospec/`。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | Modified | `Makefile` 與 `scripts/check_template.py` 的排除常數改為 `PROSPEC_PATH = prospec`；`.prospec.yaml` 註解、`docs/template-operations.md` 同步 |
| example | Modified | `example/tests/template/` 的 gate、快照與設定綁定測試改以 `prospec/` 為單位，並固定 `.prospec.yaml`、`prospec-report.json` 不被排除 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-016 | MODIFIED | 框架品質檢查不讀取 prospec 文件（排除範圍由 `prospec/ai-knowledge` 擴大為 `prospec/`） |

## Completion

- **Tasks**: 7/7 code (100%)；[V] T9、T10 完成；[M] T8 於 archive 站完成（`service-template.md` Edge Case 改為「`prospec/` 以外的外部路徑」，REQ-TEMPLATE-016 標題與內文已由 CLI 同步）

## Review & Verify

- **Review**: 4 round(s), 0 critical / 0 major, 3 minor — R1-F1（correctness）`prospec/` 以外指向 `prospec/` 的 symlink 在快照中懸空：第 1 輪加入的 lexical guard 引入誤判（R2-F1），使用者 2026-12-07 決定收窄範圍、只寫文件，guard 撤除，R1-F1 為 dropped，限制寫入 `docs/template-operations.md:15` 與 template README Pitfalls；R2-F1 隨 guard 移除而 fixed；R3-F1（docs-claims）ruff format 後 example Knowledge 戳記過期，重新戳記後 fixed。第 3 輪 fix-induced ratio 66.7% 觸發 circuit breaker，使用者以 break-glass 授權第 4 輪收尾（理由見 Escalation History），第 4 輪無新 finding；graded_by fresh-subagent。
- **Verify**: Grade S — task-completion PASS、knowledge PASS、tests PASS（machine）；delta-spec-compliance PASS（REQ-TEMPLATE-016 AC1–AC5）、constitution PASS（7 條規則，4 條不適用）、design not-applicable（fresh-subagent）。測試 evidence：attempt b498e071，root `make check` exit 0（kernel 477 passed、example 422 passed、template drift 一致）；T10 另以 `prospec/specs` 含 `=======` 與外連 symlink 執行完整 `make check` exit 0，還原後 test-provenance PASS。
- **Quality Log**: prospec-plan WARN（4 則 verifier 建議已併入：補 `template-ownership` 與 pre-commit hook 共用路徑、標題同步風險、測試改名）；prospec-tasks WARN（6 則建議已併入：fixture 加 `.prospec.yaml`、mutation 兩常數各自驗證、T8／T10 註明偏離理由）；review 第 3 輪 circuit breaker 與 escalation WARN 已由 break-glass 收尾；其餘 new-story、review、verify PASS。

## Knowledge Update

Module documentation to check:
- `prospec/ai-knowledge/modules/template/README.md`（`make merge-conflict` API、Pitfalls 兩條）、`prospec/ai-knowledge/_conventions.md` Testing 段（已同步並以 `prospec knowledge verify template example` 戳記）

<!-- prospec:escalation-history -->
## Escalation History

Lifetime events: 1. Overrides: 1. Completeness: complete.

| Ordinal | Station | Trigger | Event | State |
|---|---|---|---|---|
| 1 | prospec-review | fix_induced_threshold_exceeded | review:3 | not pending |

| Event | Station | Reason | Usage |
|---|---|---|---|
| review:3 | prospec-review | 不穩定修補已依使用者決定撤回並收窄範圍，R2-F1、R3-F1 已修正，R1-F1 改為文件限制 | consumed by prospec-review:9b8c5a3d5f29d1a11effff0c7c5c8a5e82d3adadef288695eb5ae4728df52034 |
<!-- prospec:escalation-history-end -->
