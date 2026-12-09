# brownfield-factory-profiles — Archive Summary

- **Archived**: 2026-12-09
- **Original Created**: 2026-12-09
- **Quality Grade**: S
- **Issue**: #30

## User Story

作為接管既有 Python 服務的後端開發者，我希望用選用範例驗證路由 profile、runtime 資源與設定相容性，以便每次啟用新功能時辨認受影響的契約。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | 選用範例與操作指引 | 提供固定的 OpenAPI method／path、Runtime 建構簽章及有範圍限制的設定範例。 |
| example | Copier 驗收 | 將相同範例與測試置於隔離的生成服務，執行 pytest 及原有 strict typecheck。 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-023 | ADDED | 驗證既有、單一增量與全開的路由 profile，保留既有位置式建構並驗證選用 resource 與設定。 |

## Completion

- **Tasks**: 6/6 實作任務（100%），1/1 驗證任務。
- **Acceptance Criteria**: 4/4。

## Review & Verify

- **Review**: 2 輪，0 項 critical、2 項 major，皆已修正。缺省值測試隔離混合大小寫的環境變數，export 回應測試以兩個設定值偵測固定回傳。
- **Verify**: Grade S。任務、規格、Constitution、Knowledge 與測試皆通過，介面設計比對不適用。Python 3.13.12 的 root `make check` 通過，kernel 481/481、example 492/492。隔離 Copier path 產物的範例 pytest 12/12，strict `make typecheck` 為 0 errors。首次 root 執行在 Docker fixture teardown 收到 404，最終通過的執行以程序環境設定 `RYUK_RECONNECTION_TIMEOUT=30m`。
- **Quality Log**: 初次 Plan 缺少實測 typecheck 基準與既有 factory 的重用判斷，補齊後通過。Tasks 提醒任務數低於建議範圍，保留 7 項可獨立驗收的工作。初次 Verify 因混合大小寫環境變數使缺省測試失敗而記 Grade C，另發現 404 缺少結構化 Problem 格式。兩項均修正，複驗確認 4/4 驗收情境、7/7 條 Constitution 規則通過。

## Knowledge Update

- template 的維護指引與模組範圍已納入選用範例。
- example 的 Copier 驗收由既有模組範圍涵蓋。template 與 example 的 freshness 均已確認。
