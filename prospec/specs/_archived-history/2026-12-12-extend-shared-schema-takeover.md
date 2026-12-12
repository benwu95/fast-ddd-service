# extend-shared-schema-takeover — Archive Summary

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12
- **Quality Grade**: A
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/72

## User Story

在多條 Alembic 路徑共用 PostgreSQL schema 時，沿用主線既有歷史並保留其他路徑的業務資料、物件及版本。

## Affected Modules

| Module | Changes |
| --- | --- |
| template | 擴充接管步驟、角色與完整匯出檢查，失敗時釋放 engine，更新參考清單及 ownership。 |
| example | 加入兩條獨立歷史與三路徑的既有庫、重建、回退、拒絕測試。 |

## Requirements

| Requirement | Feature | Change |
| --- | --- | --- |
| REQ-TEMPLATE-015 | service-template | 共用 schema 的接管邊界與隔離生成服務驗收。 |

## Completion

- **Tasks**: 6/6 (100%)，另完成 2/2 整合驗證。
- **Acceptance Criteria**: 5/5

## Review & Verify

- **Review**: 2 輪。修正 1 major，為共用資料來源加上獨立斷言，逐一移除副路徑 INSERT 時攔下 2/2 個變異。末輪無新增問題。
- **Verify**: Grade A，任務、規格、Constitution、測試通過。PostgreSQL 16 共用測具 12/12，含 owner、ACL、角色、模型、版本與目標 drift。須有維護時段、獨立角色及可重播的受信任歷史。Knowledge 因既有 kernel、plugin 過期而 WARN，無設計來源。make check 18/18，pytest 1222/1222。
- **Quality Log**: Plan 審查提醒同步 glossary 與四項前提，並以獨立的副路徑取代會寫入主線的舊 seed。 Tasks 建議分開正常往返與拒絕測試，已拆分。
