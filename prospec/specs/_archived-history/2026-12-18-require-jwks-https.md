# require-jwks-https — Archive Summary

- **Archived**: 2026-12-18
- **Original Created**: 2026-12-18T02:14:57.328Z
- **Quality Grade**: A
- **Issue**: #78
- **Plan Decision**: option-a (graded_by: human)

## User Story

維運人員在啟動前發現無效的 JWKS 位置。服務開發者使用受信任的 HTTPS 端點驗證 JWT，並能依服務隨附的指引遷移既有設定。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| kernel | High | 兩種設定來源與快取建構共用驗證。下載不跟隨轉址，保留 TLS、簽章與 claims 驗證。 |
| template | Medium | 補充信任來源、設定遷移及版本更新順序，隔離測試環境的 JWT 設定。 |
| example | Medium | 同步指引與測試，驗收生成服務、角色啟動及 HTTP SQL 的本機 TLS 連線。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-KERNEL-005 | MODIFIED | 要求有效的絕對 HTTPS 金鑰位置，驗證憑證與主機名稱，禁止降級。 |
| REQ-TEMPLATE-003 | MODIFIED | 三角色啟動前驗證設定。維運文件與服務 skill 說明如何遷移並更新 kernel。 |

## Completion

- **Tasks**: 10/10 (100%), 1/1 [M]/[V] (not counted)
- **Acceptance Criteria**: 5/5

## Review & Verify

- **Review**: 三輪，0 critical、1 major。測試程序繼承混合大小寫的 JWT 環境變數會覆蓋指定位置。改用共用過濾函式並隔離 kernel 設定測試，第三輪確認已修正。
- **Verify**: Grade A。任務、規格 2/2、Constitution 7/7 與測試通過。完整 make check 通過 18/18 組、1,319/1,319 個測試。設計驗證不適用。
- **Quality Log**: 已驗證 IPv6、IDNA、預設埠與無效主機。入站 gateway 和程序停止時限的責任不變。三個受影響模組已同步，未修改的 plugin 仍有 Knowledge 過期警告。

既有部署先核對 issuer 和最終 HTTPS 位置，替換 HTTP 設定，再更新 kernel 與 lock。自訂 client 必須保留 TLS 驗證。此變更不發版。
