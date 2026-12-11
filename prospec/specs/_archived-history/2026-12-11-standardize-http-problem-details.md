# standardize-http-problem-details 歸檔摘要

- **Archived**: 2026-12-11
- **Original Created**: 2026-12-11
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/57
- **Plan Decision**: option-a (graded_by: in-session)

## User Story

串接 API 或維護探針的開發者可用共用 Problem Details 契約解析自有 HTTP 入口的錯誤，依原有 HTTP status 與協定 headers 處理重試、認證、快取與探針。接管既有服務時，服務擁有者先核准格式與端點，再以保存的決策維護 client 與 OpenAPI 契約。

## Affected Modules

| Module | Impact | Description |
| --- | --- | --- |
| kernel | High | API 與 realtime mount 使用共用 Problem renderer，OpenAPI 呈現實際錯誤契約。 |
| example | High | API、consumer、worker 的錯誤與探針契約，以及生成服務的驗收。 |
| template | High | 三角色入口、HTTP 升級指引與 brownfield 接管決策。 |

## Requirements

| REQ ID | Status | Description |
| --- | --- | --- |
| REQ-KERNEL-018 | ADDED | 自有 HTTP 錯誤統一採用 Problem Details，保留 HTTP status、協定 headers 與安全診斷。 |
| REQ-EXAMPLE-001 | MODIFIED | 參考服務與 Copier 產物沿用各角色的探針 status 與成功回應，錯誤採用共用格式。 |
| REQ-KERNEL-014 | MODIFIED | 自有 realtime mount 的 HTTP 錯誤採用 Problem Details，維持 WebSocket 與 Socket.IO 協定。 |
| REQ-TEMPLATE-019 | MODIFIED | Brownfield 接管先保存擁有者核准的格式與端點，按決策保留原契約或採用 RFC 9457。 |

## Completion

- **Tasks**: 15/15 (100%)，另完成兩項驗證任務。
- **Acceptance Criteria**: 7/7，凍結版本 1。

## Review & Verify

- **Review**: 兩輪、八個面向。三項 critical 與四項 major，其中六項修正，未決 critical 與 major 各為零。修正涵蓋 OpenAPI 參照與預設回應、舊 body digest、header 比對、CORS、Git pin 驗收及發行指引。使用者確認現行交付入口的範圍，自訂 FastAPI 父層掛載需在子 app 明訂 `root_path` 才能解析帶掛載前綴的同文件 OpenAPI response 參照。
- **Verify**: Grade S。任務、Delta Spec、Constitution、Knowledge、測試皆 PASS，Design Conformance 不適用。Python 3.13.12 的 root `make check` 通過 kernel 491/491（95% coverage）、example 568/568（99% coverage）、strict Pyright 與 template drift。Git pin／path × 三角色通過 6/6，HTTP 對照矩陣自 `0bda0fb` 的 47/80 提升至 80/80。
- **Quality Log**: Plan 初審 FAIL 涉及 HEAD 語意、生成服務 Git 相依與驗收矩陣，修訂後 PASS。Review 第一輪 WARN 涉及 OpenAPI response 參照、Problem schema，及置換 body 後的摘要，第二輪 PASS。已登錄成功的 `make check`，執行上限由 30 分鐘調為 45 分鐘，命令相同。

## Knowledge Update

Kernel、example 與 template 的 Knowledge 均已同步，含 HTTP port、realtime、三角色執行入口及服務內 skill。
