# guard-legacy-socketio — Archive Summary

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12
- **Quality Grade**: A
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/71

## User Story

既有服務在接受流量前檢查 Socket.IO manager 能力，並驗證授權 join、交易、通知、斷線與清理。

## Affected Modules

| Module | Changes |
| --- | --- |
| template | 新增 SDK 能力檢查、遷移和回退步驟及完整驗收範例。 |
| example | 合併 HTTP 與真實 worker 收件矩陣並同步 recipe。 |

## Requirements

| Requirement | Feature | Change |
| --- | --- | --- |
| REQ-TEMPLATE-031 | service-template | 檢查同步 is_pre_connected、交叉 16 組案例與實際 namespace 接管。 |

## Completion

- **Tasks**: 5/5 (100%)，另完成 3/3 整合驗證。
- **Acceptance Criteria**: 5/5

## Review & Verify

- **Review**: 2 輪。修正 2 critical，啟動時實測同步布林回傳，擷取未傳到 root 的 ASGI 錯誤。修正 1 major，分開原 lock、隔離升級與固定版本範例。末輪無新增問題。
- **Verify**: Grade A，任務、規格、Constitution、測試通過。上游 44/44，含完整矩陣 16/16。採用服務 Participant 4 組環境各 16/16，兩個實例共用 event loop，跨租戶用不同個人 ID，kernel 0.2.0 採原始碼覆蓋。Knowledge 因既有 kernel、plugin 過期而 WARN，無設計來源。make check 18/18，pytest 1237/1237。
- **Quality Log**: Plan 初審缺少完整矩陣實測，補入兩端基準及清理風險。複審提醒區分未測與實測失敗，已修正。Tasks 提醒分列三項驗收，已拆分。
