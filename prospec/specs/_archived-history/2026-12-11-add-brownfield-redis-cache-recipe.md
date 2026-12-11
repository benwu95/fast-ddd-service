# add-brownfield-redis-cache-recipe — Archive Summary

- **Archived**: 2026-12-11
- **Original Created**: 2026-12-11T06:45:35.680Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/34

## User Story

維護既有 Redis cache 的開發者需要可重跑的新舊版本驗收，確認交錯部署與 rollback 期間維持 key、raw bytes、TTL、失效、授權與 HTTP 契約。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| template | 中 | 新增 opt-in recipe、skill 索引與可從生成服務重跑的參考副本。 |
| example | 中 | 提供 Redis／PostgreSQL／ASGI 合成雙版本 fixture、失效順序測試與 HTTP 錯誤契約。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-TEMPLATE-027 | ADDED | 交付既有 Redis cache 混合版本接管 recipe，驗證雙向讀寫、失效、rollback、scope 與 fallback。 |
| REQ-TEMPLATE-013 | MODIFIED | Recipes 表增列 Redis cache 接管入口，共十四份 opt-in recipe。 |

## Completion

- **Tasks**: 12/12 項實作任務與 2/2 項驗證任務完成。
- **Acceptance Criteria**: 4/4 個凍結情境及 2/2 項需求通過。

## Review & Verify

- **Review**: 2 輪已記錄的獨立審查，最後一輪涵蓋 8 個面向。3 項 major 均修正，未解 critical、major、minor 為 0。測試從獨立 PostgreSQL 連線在 Redis DEL 前觀察提交結果，Recipe 將 lookup 型別及 protocol 放在 use case 所在層，並標明新版 fallback 與已部署舊版的驗收基準。
- **Verify**: Grade S，任務、需求、Constitution、Knowledge 與測試均 PASS。Python 3.13.12 的完整 `make check` 通過 kernel 481/481、example 561/561、Pyright strict 與 template drift。參考套件使用 Redis 7.2.17、PostgreSQL 18.6、redis-py 7.4.0，在框架與隔離生成服務各通過 23/23。
- **Quality Log**: Plan 首輪要求建立可重跑基準並確認既有 SQL 計數器，複審補齊 controller 邊界後通過。Tasks 的 sizing WARN 來自 14 項任務，controller 與 ASGI port 共用同一驗收項。先前的 HTTP 錯誤格式 WARN 已以兩版共用 RFC 9457 Problem Details 修正。全專案 HTTP 入口的契約統一由 #57 追蹤。

## Knowledge Update

- `template` 的 Service Skill 指引涵蓋 recipe 索引與 canonical 驗收套件的分發。
- `example` 指引涵蓋真實服務驗收套件及 Redis 測試相依。兩個模組的 source digest 已確認。
