# require-aggregate-authorization — Archive Summary

- **Archived**: 2026-12-18
- **Original Created**: 2026-12-17T09:09:01.973Z
- **Quality Grade**: A
- **Issue**: #77
- **Plan Decision**: plan (graded_by: human)

## User Story

服務開發者在新增 aggregate、domain 指令或批次操作前，逐項決定權限、資料範圍與拒絕結果。測試維護者可從新服務取得可執行的 Invoice 授權案例，驗證操作權限與同組織內的資源可見性。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | High | 三個工作流程在產生程式碼前先釐清共享政策，交付規則、驗收方式與同步的參考測試。 |
| example | High | 驗證七項操作的權限，對照組織共享及限本人資料，確認被拒寫入不改變內容、版本與事件。 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-011 | MODIFIED | 明訂資源可見性、同組織的兩種政策驗收及逐條操作的授權測試。 |

## Completion

- **Tasks**: 6/6 (100%)
- **Acceptance Criteria**: 5/5

## Review & Verify

- **Review**: 兩輪。首輪 1 critical、1 major。還原 4 個匿名請求先回 401 的案例，保留逐條權限驗收。補強產物檢查，刪除規則或清空預期行為的 8 種變異都會讓測試失敗。第二輪確認兩項均已修正。
- **Verify**: Grade A。任務、規格及 Constitution（7/7）通過，設計驗證不適用。`make check` 通過 18/18 組、1,273/1,273 個測試。Knowledge 有一項警告。
- **Quality Log**: 規劃時將一般 403 的 1/7 與僅缺指定權限的 0/7 基線分開。任務審查建議將 Knowledge 同步與驗證分列。兩個受影響模組已在完整測試前同步。首輪審查的測試缺口已補齊。全庫 kernel、plugin 的 Knowledge 仍待核對，沒有 FAIL。

billing 維持組織共享。限本人案例使用固定測試資料，採用此政策的服務需自行實作可信任的歸屬判斷。
