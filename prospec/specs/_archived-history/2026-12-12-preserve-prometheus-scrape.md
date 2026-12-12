# preserve-prometheus-scrape — Archive Summary

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/41

## User Story

維運者接管既有 HTTP 服務或 worker 時，透過授權 scrape 核對原有 dashboard 與 alert 依賴的指標。維護者可驗證同程序多個 app 與多程序的 registry 範圍，並以獨立探針確認 pool 已釋放連線。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| template | 選用功能 | 新增 Prometheus 配方、Recipes 入口、驗收副本及 ownership。預設服務及 kernel OpenTelemetry 介面維持原狀。 |
| example | 開發與測試 | 固定 prometheus-client 開發相依，提供驗收原始碼並在隔離生成服務重跑。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-TEMPLATE-033 | ADDED | 驗證授權、gzip、業務計數、middleware、程序生命週期及連線池即時狀態。 |
| REQ-TEMPLATE-013 | MODIFIED | 使用者要求時經 Recipes 表找到接管配方。 |

## Completion

- **Tasks**: 13/13（100%），另完成 1 項驗證。
- **Acceptance Criteria**: 6/6。合成基準的 19 次嘗試產生 DONE 16 次、FAILED 1 次和耗時觀測 17 筆。兩個 worker 的進行中請求數從 2 歸零，單程序 SQLite QueuePool 借出數依序為 1、0、0。未連線到下游部署。

## Review & Verify

- **Review**: 2 輪。首輪修正 1 個 critical（掛載路徑使 scrape 自計）及 3 個 major（收集與壓縮阻塞 event loop、樣本截斷小數、失敗重試漏測）。第二輪無未解決項目。
- **Verify**: Grade S。任務、Knowledge、測試、需求 2/2 與 Constitution 7/7 均通過，無 UI。Python 3.13.12 執行 `make check`，kernel 491/491、example 632/632 通過，coverage 分別為 95% 與 99%。strict Pyright 零錯誤，template snapshot 通過。
- **Quality Log**: tasks 首輪將 Knowledge 同步誤列為純驗證，改由 implement 收尾執行後複審通過。無其他 WARN 或 FAIL。
