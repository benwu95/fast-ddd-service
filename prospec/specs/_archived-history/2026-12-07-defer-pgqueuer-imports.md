# defer-pgqueuer-imports — 封存摘要

- **Archived**: 2026-12-07
- **Original Created**: 2026-12-07T08:50:22.531Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/25

## User Story

只配置 HTTP 與 PostgreSQL 的下游服務，可匯入 kernel 並建構最小 HTTP app，讓 PgQueuer 與 croniter 由背景工作路徑載入。

## Affected Modules

| 模組 | 影響 |
|------|------|
| kernel | 將 `TaskQueue` Protocol 移至 `fast_ddd_adapter.task_queue`。Infrastructure 直接匯入，`fast_ddd_adapter.tasks.TaskQueue` 保留相容匯出。 |

## Requirements

採 `quick`。實際 diff 調整 runtime import 邊界。背景工作的 enqueue 與 worker、HTTP／PostgreSQL recipe 的既有規格行為沿用（REQ-KERNEL-007、REQ-KERNEL-008、REQ-TEMPLATE-017），本次無需更新 Feature Spec 需求。

## Completion

- 程式任務 2/2，驗證任務 1/1。凍結驗收情境達成 3/3。
- Python 3.13.12 的獨立行程驗證兩個匯入入口與最小 HTTP factory，共 3/3。修正前均捕捉到 croniter 的子行程嘗試。修正後 PgQueuer 與 croniter 均未載入，網路、資料庫連線與子行程探針均未觸發。
- 舊匯入路徑與 runtime 型別解析共 1 項測試通過。

## Review & Verify

- **Review**：獨立審查 1 輪，0 critical、0 major，審查基準已記錄。
- **Verify**：Grade S。task-completion、Knowledge、tests 通過機械判定。Constitution 經獨立審查通過 7/7。Delta Spec 驗證與 UI 設計驗證不適用。
- **Test evidence**：`make check` exit 0，kernel 481/481、example 428/428，template snapshot 一致。測試紀錄 `1f27912d-970b-4432-b381-2c01b1ae93dc`。
- **Quality Log**：無 WARN／FAIL。

## Knowledge Update

已同步 kernel 的 adapter 文件與 source digest。新增的 Protocol 路徑與相容匯出說明位於 `prospec/ai-knowledge/modules/kernel/adapter.md`。
