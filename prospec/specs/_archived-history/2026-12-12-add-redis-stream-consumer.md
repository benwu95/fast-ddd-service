# add-redis-stream-consumer — Archive Summary

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12T03:36:14.673Z
- **Quality Grade**: S
- **Issue**: #40

## User Story

接管既有 Redis Stream worker 的開發者可從服務內的 fast-ddd skill 找到可執行的範例，驗證換手、重送與關機時保留未確認的工作，且不重複寫入業務資料。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | 高 | 從 Recipes 與 MQ workflow 導向服務自有的接管流程，隨生成服務交付可執行的參考套件。 |
| example | 高 | 以真實 Redis 和 PostgreSQL 驗證兩個 consumer 的換手，分開觀察交易提交、publisher 替身與 PEL。 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-013 | MODIFIED | 只在要求接管既有 Redis Stream worker 時採用此 recipe。 |
| REQ-TEMPLATE-032 | ADDED | 驗證群組生命週期、分頁接管、heartbeat、條件 ACK、冪等重送與關機。 |

## Completion

- **Tasks**: 13/13 (100%)，另完成 2/2 項驗證。
- **Acceptance Criteria**: 5/5

## Review & Verify

- **Review**: 3 輪，0 critical，2 項 major 均已修正。固定投遞次數單獨驗證 owner，並以不同事件 ID 驗證同一租戶的事件可分別入帳。
- **Verify**: Grade S。任務、Knowledge、測試、delta-spec 與 Constitution 均通過，設計不適用。make check 通過 kernel 491/491、example 635/635。外部 publisher 使用替身，未執行下游 SDK。
- **Quality Log**: plan 初審 FAIL，補列 MessageModel 與 inbox 的適用邊界後通過。前兩輪 review WARN，補足 owner 與去重測試，並分開無效與有效事件的 ID，第三輪 PASS。
