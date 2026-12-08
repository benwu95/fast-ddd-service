# add-legacy-identity-recipe — 封存摘要

- **Archived**: 2026-12-08
- **Original Created**: 2026-12-08
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/26

## User Story

作為接手既有系統資料表的後端開發者，我要依 opt-in recipe 保留資料表既有的字串 ID、composite key、JWT 內的字串 tenant claim 與 epoch-second 時間，同時沿用 kernel 的 `execute()` 交易邊界與 JWT 驗證，以便不先轉換資料就能以 `fast-ddd` 服務接管；不符 recipe 前提時，skill 判定不適用並指引改走 aggregate 工作流程。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| template | Medium | 新增 `legacy-identity.md` recipe（封閉前提、放棄的 kernel 能力、轉換規則、規則白名單、worked example），並在 SKILL.md 與 bounded-context workflow 加入路由。 |
| example | Low | 同步 skill 副本；新增框架驗收 `test_legacy_identity_recipe.py` 與 skill contract 的前提、白名單、路由檢查。 |
| plugin | Low | 根目錄 README 的 recipe 清單加入本 recipe。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-TEMPLATE-013 | MODIFIED | Recipes 表擴充為十份，保留 legacy 身分的需求經 Recipes 表找到 REQ-TEMPLATE-018。 |
| REQ-TEMPLATE-018 | ADDED | legacy 身分、tenant 與時間對應 recipe：round trip、tenant 授權與隔離、409／422／404 邊界、不適用判定、路由與框架 CI 刻意差異。 |

## Completion

- **Tasks**: 17／17 code 任務完成，另完成 1／1 manual 與 2／2 驗證任務。
- **Acceptance Criteria**: 8／8 凍結驗收情境符合（verify grader 的 scenario_findings 為空）。

## Review & Verify

- **Review**: 4 輪（含 verify 前因 Knowledge stamp 重新進入的 1 輪），共 11 項 finding：1 critical、7 major、3 minor；10 項已修正，F-8（`docs/design.md` recipe 清單）延後由使用者決定。critical F-1 為 ID pattern 接受 `.`／`..`，建立後的資料列被 HTTP client 的 dot-segment 正規化而無法存取；經獨立 verifier 確認，以 `test_invalid_ids_are_rejected` 的 fail-then-pass pin 修正。其他修正包括 update 的 tenant 隔離測試、確定性的時鐘 oracle（`pg_sleep` 後比對交易開始時間）、patch 套用改以 `git apply --check`／`--exclude` 處理非全新服務。
- **Verify**: Grade S。task-completion、knowledge、tests、delta-spec-compliance、constitution 通過，design 不適用；2／2 需求與 7 項 Constitution 規則通過，評分為 fresh-subagent。`make check` exit 0，kernel 481／481、example 437／437，template drift 通過；測試紀錄 `1b183618-bb68-43dd-ba09-1923e1dce043`。
- **Quality Log**: Plan 兩輪 FAIL 指出 worked example 與 skill 規則檔衝突，經使用者決定改為白名單路由後第三輪 WARN 通過。Tasks WARN 指出 [V] 任務混入產出與任務過大，已拆分。Review WARN 皆為 F-8 延後；round 3 後的修正由 re-entry review 複審。

## Knowledge Update

- `prospec/ai-knowledge/modules/template/service-skill.md` 已更新 recipe、框架驗收入口與白名單同步的 Pitfall。
- `template`、`example` 與 `plugin` 的 Knowledge freshness 已確認。
