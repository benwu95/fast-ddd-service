# exclude-knowledge-from-checks — Archive Summary

- **Archived**: 2026-12-06
- **Original Created**: 2026-12-06T12:49:37.909Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/44

## User Story

As a 維護 fast-ddd-service 並透過 prospec workflow 交付變更的框架開發者,
I want 根目錄 `make check` 的結果不受 `prospec/ai-knowledge/**` 的內容或路徑影響,
So that 可以開啟 `test_evidence.exclude_knowledge`，Knowledge-only 的 commit 沿用既有 test evidence，不再重跑完整 `make check`。

（US-2：`.prospec.yaml` 宣告 `test_evidence.exclude_knowledge: true` 並寫明依據，Knowledge 同步後 `test-provenance` 仍為 PASS。）

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | Medium | `Makefile` 新增 `merge-conflict` target（`bash -o pipefail`，`git ls-files` 排除 `prospec/ai-knowledge` 後交給 pre-commit），`tooling` 改呼叫它；`scripts/check_template.py` 的 `snapshot_repository()` 以 pathspec 排除 Knowledge；`.prospec.yaml` 開啟 `test_evidence.exclude_knowledge`；`docs/template-operations.md` 同步；README 預算不足，服務內 skill 內容原樣拆到 `modules/template/service-skill.md`（使用者決定） |
| example | Low | `example/tests/template/` 新增 gate 行為、快照排除、untracked 外連拒絕與 `.prospec.yaml` 綁定測試，更新 `make -n check` 命令斷言 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-016 | ADDED | 框架 root `make check` 不讀 `prospec/ai-knowledge`；衝突標記 gate 與 template 快照排除 Knowledge，其他路徑保護不變，列舉失敗時 gate 失敗 |

## Completion

- **Tasks**: 8/8 code tasks (100%)；[V] 3/3 完成；[M] T9（Edge Case 補 Knowledge 例外）於本 archive 完成，T13（PR 描述的 `make check` 輸入列舉）於 PR 完成
- **Acceptance Criteria**: 7/7 frozen scenarios（Knowledge Markdown 加 `=======` 與 Knowledge 外連 symlink 時完整 `make check` 皆 exit 0；非 Knowledge 衝突標記失敗；非 Knowledge 外連路徑仍拒絕；Knowledge-only 修改 `test-provenance` PASS、非 Knowledge 修改 FAIL；設定註解說明依據）

## Review & Verify

- **Review**: 2 round(s), 0 critical / 0 major — 第 1 輪 3 minor：R1-F1（test-quality）gate 測試斷言 git 英文訊息未固定 locale；R1-F2（docs-claims）template README 未補 snapshot 的 Knowledge 例外；R1-F3（maintainability）排除路徑未綁定 `.prospec.yaml` 的 `paths.base_dir`。三項皆修正（新增 `test_knowledge_exclusion_follows_prospec_config`，mutation 驗證改動任一常數即轉紅），第 2 輪 review-clean，graded_by fresh-subagent。
- **Verify**: Grade S — task-completion PASS、knowledge PASS、tests PASS（machine）；delta-spec-compliance PASS、constitution PASS（7 條規則，3 條 API 相關不適用）、design not-applicable（fresh-subagent）；root `make check` exit 0（kernel 477 passed、example 422 passed、template drift 一致）。
- **Quality Log**: prospec-plan WARN（verifier 8 則建議已併入 plan／delta-spec，含 gate 改用 `bash -o pipefail` 避免 fail-open）；prospec-tasks WARN（verifier 8 則建議已併入 tasks.md）；其餘 new-story、review 兩輪、verify 皆 PASS。

## Knowledge Update

Module documentation to check:
- `prospec/ai-knowledge/modules/template/README.md`、`prospec/ai-knowledge/modules/template/service-skill.md`、`prospec/ai-knowledge/_conventions.md`（已同步並以 `prospec knowledge verify` 戳記）

## Open Scope Question

archive commit 同時修改 `prospec/specs/**`、`prospec/index.md`，仍屬 test 輸入，需重跑 `make check`；本 change 只保證 `prospec/ai-knowledge/**`-only commit 沿用 evidence。
