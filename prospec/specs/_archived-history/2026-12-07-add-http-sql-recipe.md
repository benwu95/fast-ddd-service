# add-http-sql-recipe — 封存摘要

- **Archived**: 2026-12-07
- **Original Created**: 2026-12-07
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/24

## User Story

作為使用 `fast-ddd` 建立 HTTP API 的後端開發者，我要依 opt-in recipe 組裝獨立的 Uvicorn factory，以便部署只需要 PostgreSQL 或已有其他 transport 的服務。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| template | Low | 提供可套用的 HTTP／PostgreSQL 組裝 patch，登記服務 skill 的 Recipes 索引與生成路徑。 |
| example | Low | 同步生成的 skill 與 recipe，從乾淨生成的服務執行真實 HTTP／SQL 與資源生命週期驗收。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-TEMPLATE-013 | MODIFIED | 將 HTTP／PostgreSQL 獨立組裝加入服務 skill 的非預設 recipe 索引。 |
| REQ-TEMPLATE-017 | ADDED | 透過既有 migrations 與 kernel 介面組裝無 broker 的 HTTP API，驗證 JWT、SQL、readiness、shutdown 與預設三角色相容性。 |

## Completion

- **Tasks**: 8／8 code 任務完成，另完成 1／1 驗證任務。
- **Acceptance Criteria**: 4／4 凍結驗收情境符合。

## Review & Verify

- **Review**: 2 輪，0 critical、2 項 major 均已修正。故障注入確認移除 `wire_http()` 或讓 ASGI shutdown 拋出例外時，端到端測試會失敗。
- **Verify**: Grade S。task-completion、knowledge、tests、delta-spec-compliance、constitution 通過，design 不適用。兩條需求及七項 Constitution 規則均通過。`make check` exit 0，kernel 477／477、example 428／428，template drift 通過。測試紀錄為 `353b148b-6e43-4e04-a85f-5245872daa7d`，Python 3.13.12。
- **Quality Log**: Plan WARN 指出同步副本須使用含變更的 snapshot，且永久需求須列明 SQL HTTP 200／401。Tasks WARN 指出需獨立 PostgreSQL fixture、清楚辨識正常與故障情境，以及任務數低於建議區間。Review 首輪 WARN 指出服務自訂路由與 ASGI shutdown 的測試缺口，複審通過。未記錄 FAIL。

## Knowledge Update

- `prospec/ai-knowledge/modules/template/service-skill.md` 已更新 recipe 與驗收入口。
- `template` 與 `example` 的 Knowledge freshness 已確認。
