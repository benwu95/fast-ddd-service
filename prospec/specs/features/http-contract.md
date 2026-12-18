---
feature: http-contract
status: active
last_updated: 2026-12-18
story_count: 1
req_count: 3
---

# http-contract

## Who & Why

**Target users**: 串接 API 的前端開發者及維護服務的 Python 開發者。

**Problem solved**: client 需要與 runtime 一致的 schema、錯誤、認證及並行更新規則。

**Why it matters**: 透過 OpenAPI 即可處理 CRUD／batch 結果，不必猜測錯誤格式或承擔跨 tenant 資料外洩。

## User Stories & Behavior Specifications

### US-1: 可依公開 contract 使用的 Invoice API [P0]

作為串接 API 的前端開發者及維護服務的 Python 開發者，
我要透過具認證、權限與版本保護的 API 操作 Invoice，
以便 client 能依 OpenAPI 正確處理成功、逐筆失敗與重試判斷。

**Acceptance Scenarios:**
- WHEN client 執行 CRUD、void、batch-void 或列表搜尋，THEN 狀態碼、JSON、headers 與公開 schema 一致。
- WHEN token、權限或組織不符合存取條件，THEN 回傳對應 401／403／404，保護受限制欄位。
- WHEN 執行有前置條件的更新，THEN 依 428／400 → 404 → 412 順序處理，PATCH 保留省略與 null 的差異。

#### REQ-KERNEL-004: 可由 client 使用的 HTTP、OpenAPI 與錯誤 contract

參考服務提供 CRUD、void、batch-void 與列表搜尋，client 能依 OpenAPI 取得與實際一致的成功、錯誤與並行修改結果。

- WHEN client 呼叫 CRUD、batch-void 或列表，THEN 建立為 201＋Location，刪除為 204，其他單筆成功為 200；batch-void 全成功或混合結果皆為 207，逐筆結果依輸入順序排列；列表具 total／items、分頁排序搜尋及設計上限。
- WHEN 請求格式不符或操作發生錯誤，THEN JSON 語法錯誤為 400、path ID 不符路由為 404、method 不支援為 405、非 JSON body 為 415、schema／重複 batch ID 為 422；INVALID 為 422、CONFLICT／ALREADY_EXISTS／lock conflict 為 409、NOT_FOUND 為 404、PRECONDITION_FAILED 為 412、未預期系統錯誤為 500，不回傳內部例外內容。
- WHEN client 執行 PATCH 或帶前置條件的操作，THEN PATCH 區分省略、null 與巢狀值的設計語意；必要 If-Match 缺少為 428、不接受的格式為 400，這兩項先於資源載入。header 有效後，資源不可見為 404，先於版本不符的 412；header／body ETag 相同，批次各筆檢查版本。
- WHEN client 依 OpenAPI 或 CORS 處理回應，THEN 七個 invoice operation 的適用 Problem 回應 model 與 application/problem+json 均列入 OpenAPI；成功／207、If-Match 與相關 headers 宣告和實際 HTTP 結果一致；CORS 支援寫入 preflight，允許來源可讀取含 X-Trace-Id 的 500。

---

#### REQ-KERNEL-005: 認證、權限與 API tenant 保護
每個非明確公開的 API 在可信身份及權限下存取資料；身份設定缺失時服務拒絕啟動。

- WHEN 請求需要身份或權限驗證，THEN JWT 驗證簽章、issuer、audience、到期／生效時間及允許演算法；缺少／無效 token 為對應 401 與 WWW-Authenticate，權限不足為 403，公開 health／文件依設定例外。
- WHEN 載入身份設定，THEN claim 名稱／格式需明確設定，缺少必要設定不以預設身份啟動。JWKS 快取有效秒數預設 300，設定與直接建構快取都拒絕非正秒數。
- WHEN 同一快取冷啟動、超過有效期或查詢未知 kid，THEN 依更新間隔非阻塞取得並快取 JWKS，同時需要更新的查詢共用一次邏輯更新。有效命中不等候更新，各驗證器獨立計算，不按查無的 kid 累積紀錄。
- WHEN 更新成功，THEN 整批替換金鑰，從完成起經過 5 秒與快取有效秒數的較小值後，第一個需要更新的查詢可再更新。期間查無金鑰不重新下載、不延後時限，依無效 token 處理。
- WHEN 更新失敗或整輪更新遭取消，THEN 從結束起退避 5 秒，不延長舊金鑰有效期。有效命中仍可用，其他需要更新的查詢在退避期間按上游故障處理，HTTP 回 500，Socket.IO 拒絕連線。退避結束後依需求重試。
- WHEN 同一輪仍有其他等待者，THEN 任一請求取消（含發起者）只結束自己的等待。最後一位離開時取消尚未完成的更新並等待清理，期間不啟動另一輪。
- WHEN 使用預設 HTTP transport 取得 JWKS，THEN 每次邏輯更新因網路錯誤或逾時最多傳送三次，收到 HTTP 失敗回應不因狀態碼重試。
- WHEN 供應者發布新 kid 且可取得最新 JWKS，THEN 到達可更新時間後的第一次必要更新即可採用新金鑰。每個 token 均需通過簽章與 claims 驗證，缺失或過期金鑰不建立 principal。
- WHEN 生成服務操作文件，THEN 說明更新及退避間隔、在途時間與下一次需求、各程序及部署上限、預先發布與重疊保留金鑰、非正有效秒數的遷移，以及更新 kernel 和 lock 的步驟。
- WHEN 已驗證身份操作組織資源，THEN tenant 來自已驗證身份，body 不得覆寫 organization、doer、creator、status 等受保護欄位；跨組織資源回 404，batch 沿用對應單筆權限。
- WHEN 部署服務的對外入口，THEN body 大小、TLS 與 rate limit 保持設計的 gateway 責任，測試與文件標明此部署前提，不虛構本服務已提供 gateway 保護。
- WHEN 以 JWT JSON 或 JWT__JWKS_URL 載入有效的絕對 HTTPS 金鑰位置，THEN 保留其主機、有效連接埠、路徑與查詢參數。
- WHEN 設定的 jwks_url 為 HTTP（含 loopback）、相對位置、主機或連接埠無效、含內嵌帳密或片段，THEN 讀取設定失敗，錯誤文字指出 jwks_url 並隱藏輸入，驗證過程不發出網路請求。
- WHEN 建立 JWKS 快取，THEN 對金鑰位置套用與設定相同的 HTTPS 限制。
- WHEN 服務以預設 HTTP client 下載 JWKS，THEN 驗證 TLS 憑證與主機名稱，驗證失敗時不採用該次金鑰或改用明文。金鑰下載請求停用自動轉址，收到轉址時不更新快取。

---

#### REQ-KERNEL-018: 自有 HTTP 錯誤採用共用 Problem Details
Client 可用共用的 Problem Details 契約處理 API、角色探針與自有 HTTP 掛載的錯誤。適用情境及升級差異見[服務操作指引](../../../template/docs/template-operations.md)。下游使用自訂 FastAPI parent mount 時，在子 app 明訂 `root_path` 為掛載前綴，使 OpenAPI 能解析使用該前綴的同文件 response 參照。

- WHEN API 產生 routing、method、request validation、認證、已支援的業務錯誤、`HTTPException` 或 route 直接送出的普通 HTTP 4xx／5xx，THEN 錯誤內容使用 `application/problem+json` 與穩定的 `type`、`title`、`status`。Body 的 `status` 等於 HTTP status，沿用既有 Problem 擴充格式，保留 `WWW-Authenticate`、`Allow`、`Retry-After`、適用的 trace／CORS 與其他協定 headers。
- WHEN Starlette 因 origin、method、request headers 或 private network 拒絕 CORS preflight，THEN 保留原有 400、`Vary` 與適用 CORS headers，body 採用 Problem。允許的 preflight 及一般成功回應保持原有 status、headers 與 body。
- WHEN 自有 HTTP 入口在 response start 之前遇到非預期例外，THEN 回安全且穩定的 Problem 500 並記錄內部診斷。若已送出 response start，則依既有流程終止並記錄適用診斷，每次請求最多送一次 response start。
- WHEN 公開 operation 宣告適用的 HTTP 錯誤（包括有宣告的 429），THEN OpenAPI 表達相符的 `application/problem+json`、Problem schema 及協定 headers。Health、preflight 與非 operation 的 routing 結果由 HTTP 矩陣記載。
- WHEN 普通 4xx／5xx 由共用入口改寫為 Problem，THEN GET 與 HEAD 移除原內容的 ETag，HEAD 不傳本文。成功回應、原生 Problem、`HTTPException` 和 `HttpProblem` 明確提供的 ETag 保留，包含 412。
- WHEN OpenAPI 將只宣告普通錯誤內容的回應改成 Problem，THEN 移除舊 ETag 宣告，保留明訂 Problem 或僅以 header 宣告的資源版本。

---

## Edge Cases

- 資源不存在的 404 優先於有效 header 的版本不符 412；缺少或格式錯誤 header 的 428／400 仍先於載入資源。
- 允許來源可讀取含 X-Trace-Id 的 500，錯誤內容不得洩漏內部例外。

## Success Criteria

- **SC-1**: 七個 Invoice operations 的適用成功／Problem／header 宣告與實際回應一致。
- **SC-2**: JWT／JWKS、BOLA、PATCH、ETag 與 CORS contract tests 可獨立執行。

## Maintenance Rules

1. **Replace-in-Place**：MODIFIED Story 與 REQ 直接取代原版本。
2. **Functional Grouping**：需求置於對應的 User Story。
3. **No Inline Provenance**：變更歸屬只記錄於 Change History。
4. **Deprecation over Deletion**：移除需求保留於 Deprecated Requirements。

## Deprecated Requirements

無。

## Change History

| Date | Change | Impact | Stories/REQs |
|------|--------|--------|-------------|
| 2026-12-18 | bound-jwks-refresh | MODIFIED REQ-KERNEL-005 | REQ-KERNEL-005 |
| 2026-12-18 | require-jwks-https | MODIFIED REQ-KERNEL-005 | REQ-KERNEL-005 |
| 2026-12-12 | fix-problem-etag | MODIFIED REQ-KERNEL-018 | REQ-KERNEL-018 |
| 2026-12-11 | standardize-http-problem-details | ADDED REQ-KERNEL-018 | REQ-KERNEL-018 |
| 2026-10-17 | replan-phase-one | 建立已驗收能力基準 | US-1, REQ-KERNEL-004, REQ-KERNEL-005 |
