# bound-jwks-refresh — Archive Summary

- **Archived**: 2026-12-18
- **Original Created**: 2026-12-18T04:37:17.942Z
- **Quality Grade**: A
- **Issue**: #79
- **Plan Decision**: option-b (graded_by: human)

## User Story

維運 JWT API 的工程師需要限制每個驗證器向 IdP 取得 JWKS 的頻率，讓並行驗證、未知 kid 或短暫故障不會造成重複下載，同時讓預先發布的新金鑰按期生效。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| kernel | 高 | 同一快取共用更新。成功後至少間隔 5 秒與 TTL 的較小值，失敗或整輪取消後退避 5 秒。拒絕非正 TTL。 |
| template | 中 | 說明升級、重試、部署流量上限與新舊金鑰重疊期間。 |
| example | 中 | 同步操作指引，以新建及升級測試驗收生成結果。 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-KERNEL-005 | MODIFIED | 未知 kid 僅在間隔屆滿後按需更新。保留逐一驗簽、claims、權限與 tenant 邊界。 |

## Completion

- **Tasks**: 11/11 (100%)。另完成驗證工作 1/1。
- **Acceptance Criteria**: 5/5。離線模擬每組 8 次查詢，冷啟動、到期、未知 kid 和 HTTP 503 各傳送 1 次，逾時傳送 3 次。未量測實際 IdP 負載。

## Review & Verify

- **Review**: 3 輪，共 2 項 critical、0 項 major。短 TTL 到期與更新間隔改用同一完成時間。下載前取消時由更新 Task 計時，避免較晚執行的回呼延長退避。兩項皆有回歸測試與變異驗證，第三輪無未解決項目。
- **Verify**: Grade A。任務、規格 1/1、Constitution 7/7 及測試通過，設計不適用。受影響模組 3/3 已同步，既有 plugin 文件過期使全庫 Knowledge 為 WARN。Python 3.13.12 的 `make check` 通過 18/18 組、1,292/1,292 個測試。
- **Quality Log**: 規劃與任務階段提醒補強取消順序、可用 kid、連續查無金鑰的傳送次數，以及 gateway 責任說明。前兩輪審查指出的時間邊界問題已修正。無 FAIL。
