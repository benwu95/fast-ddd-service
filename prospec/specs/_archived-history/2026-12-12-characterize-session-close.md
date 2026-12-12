# characterize-session-close — Archive Summary

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12T03:36:51.849Z
- **Quality Grade**: S
- **Issue**: #42

## User Story

kernel 維護者需要在固定的 PostgreSQL、SDK、pool 與 SQL 下比較 direct 和 shielded close，分辨請求時間、task 排程與伺服器等鎖，並確認交易結束期間取消 task 時的資料、例外和資源狀態。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| kernel | 低 | 新增 PostgreSQL 回歸、獨立量測與操作文件，SessionProvider 維持 direct close。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-KERNEL-019 | ADDED | 四種負載的交錯量測、跨模式請求與 SQL 對照、三個交易邊界的取消驗證。 |

## Completion

- **Tasks**: 11/11（100%），另完成 2/2 項驗證。
- **Acceptance Criteria**: 3/3，涵蓋 4/4 個凍結情境。
- **量測**：`docs/session-close/results.jsonl` 保存 32 組分布。3,200/3,200 次成功寫入在 close 前已歸還連線。同鍵寫入有 3/4 輪的 shielded HTTP p95 較低，單請求則為 0/4 輪。伺服器等鎖為取樣結果，無法據此判定延遲的成因。
- **範圍**：HTTP 走 in-process ASGI，取消發生在方法入口的等待點，未測試傳輸中斷或 commit 結果不明的情況。

## Review & Verify

- **Review**: 3 輪，1 critical、1 major，均已修正。量測沿用 session_factory 清表，接續 rollback 回歸由 1/2 改為 2/2 通過。拆分量測、請求與取消檢查後，38 個函式的巢狀深度皆不超過 3 層。
- **Verify**: Grade S。任務、規格、Constitution（7/7）、Knowledge（4/4）與測試均 PASS，設計檢查不適用。Python 3.13.12 的 `make check` 通過，kernel 503/503、example 622/622，coverage 分別為 95% 與 99%。
- **Quality Log**: 規劃階段 WARN 指出封存用的 Spec 未明列交錯輪數及兩模式的取消矩陣，已補入並經 verify 核對。無 FAIL。
