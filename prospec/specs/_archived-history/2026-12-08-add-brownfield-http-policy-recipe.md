# add-brownfield-http-policy-recipe — 封存摘要

- **Archived**: 2026-12-08
- **Original Created**: 2026-12-08T07:10:15.594Z
- **Quality Grade**: A
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/27

## User Story

維護既有 FastAPI 服務的工程師可以先固定 HTTP 與 OpenAPI 契約，再以服務自有的 CORS、認證順序、錯誤、request body 與回應政策組裝 kernel 交易和遙測。

## Affected Modules

| Module | 影響 | 變更 |
|---|---|---|
| template | 中 | 交付 opt-in HTTP policy recipe、skill 路由、可執行的 ASGI reference 與固定的 OpenAPI 基準。 |
| example | 中 | 執行 ASGI 契約驗收及 skill contract，並同步交付副本。 |

## Requirements

| REQ ID | 狀態 | 行為 |
|---|---|---|
| REQ-TEMPLATE-013 | MODIFIED | 使用者要求保留既有 HTTP policy 時，從 Recipes 表找到組裝範例。 |
| REQ-TEMPLATE-019 | ADDED | 以合成基準與接管 app 驗證 HTTP、OpenAPI、audit、交易故障與資源關閉。 |

## Completion

- **Tasks**: 15／15 項實作及 2／2 項驗收任務完成。
- **Acceptance Criteria**: 5／5 項凍結情境通過。

## Review & Verify

- **Review**: 3 輪。1 項 critical 修正非 ASCII 路徑 ID 寫入回應 header 時的 500，1 項 major 以實際 ASGI 回應釘住重複 `Vary` 的多值比較。最終複審無未解 finding。
- **Verify**: Grade A。2／2 項需求、任務、Knowledge、測試證據通過。Constitution 的 SHOULD 警告來自合成服務沿用的 FastAPI 404 JSON 格式。Design 不適用。
- **Tests**: 最終 `make check` exit 0，kernel 481／481、example 466／466，包含 recipe 27／27 與 skill contract 55／55。Template drift 通過。測試紀錄 `95f3a725-f975-4600-8176-395da613e11a`。
- **Quality Log**: Plan 提醒同步 Story 與 Requirement 的 recipe 數量。Tasks 提醒固定無效／過期 JWT 與 malformed JSON 同時出現時的認證順序。Review 提出上述兩項並透過回歸案例確認修正。首次 verify 因兩個 app 同時改變 OpenAPI component 時漏檢而評為 C。加入獨立固定基準及雙方同步漂移的控制案例後，重新完成 review 與 verify，結果為 A。

## Knowledge Update

- `template` 的 Service Skill 文件涵蓋兩項 REQ 的 recipe 路由、參考副本、固定基準與驗收入口。
- `example` 的測試與生成副本依 template 指引使用。兩個模組的 Knowledge freshness 均已確認。
