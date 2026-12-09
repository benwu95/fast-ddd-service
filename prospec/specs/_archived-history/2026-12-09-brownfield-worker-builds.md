# brownfield-worker-builds — Archive Summary

- **Archived**: 2026-12-09
- **Original Created**: 2026-12-09
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/29

## User Story

作為接管 Python 服務的維運開發者，我要用可重跑的範例驗證相依、建置來源與各角色映像，以便在部署前發現解析、安裝及啟動差異。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | 操作指引 | 提供獨立的既有服務建置 recipe，涵蓋角色相依、容器啟停、附件完整性與來源紀錄。 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-020 | ADDED | 以固定來源檢查同一份 lock，驗證 resolver 負向案例及各角色安裝集合。 |
| REQ-TEMPLATE-021 | ADDED | 驗證 API 與 worker 預設入口、非 root 身分、啟停清理、fixture 與附件 checksum。 |
| REQ-TEMPLATE-022 | ADDED | 提供實測矩陣、來源與映像 digest、重跑命令及 SDK 對照指引。 |

## Completion

- **Tasks**: 12/12（100%），另完成 2/2 項純驗證任務。
- **Acceptance Criteria**: 5/5，涵蓋相依、容器啟停、附件完整性與來源紀錄。

## Review & Verify

- **Review**: 四輪，共 2 項 critical、1 項 major，皆已修正。隔離 uv 呼叫端路徑和 macOS 暫存位置，並確保 Python 最佳化時仍執行 fixture 驗收。
- **Verify**: Grade S。任務、規格、Constitution、Knowledge 與測試皆通過，介面設計比對不適用。`make check` 通過，kernel 481/481、example 491/491。Recipe 測試 7/7，Linux arm64 與模擬 amd64 角色容器 4/4，損毀附件拒絕案例 6/6。
- **Quality Log**: Plan FAIL 指出有時限的 smoke、隔離的 wheel metadata 正負對照、規格溯源及重用依據，修訂後通過。Tasks WARN 指出 dev 集合斷言及任務數建議，實作已驗證 dev 集合並沿用 14 項分法。Review WARN 的三項發現皆已修正。首次 Verify FAIL 指出 HTTP 錯誤格式及公開函式的單元測試缺口，修正後重驗為 Grade S。

## Knowledge Update

- Template Knowledge 已收錄三條需求的操作指引與維護範圍，見 `prospec/ai-knowledge/modules/template/README.md`。
