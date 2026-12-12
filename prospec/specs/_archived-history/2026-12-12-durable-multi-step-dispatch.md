# durable-multi-step-dispatch — 封存摘要

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-11T18:21:12.968Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/37

## User Story

服務開發者需要在業務提交後讀回首次命令結果，並從已確認的進度接續有序派送。Recipe 示範同交易保存結果、原始輸入與派送意圖，由 TaskQueue 喚醒 worker，並以有期限的 lease 管理接手。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| template | 中 | 交付 opt-in recipe、skill 索引與生成服務的參考副本。 |
| example | 中 | 提供 PostgreSQL 與真實 TaskQueue 的 canonical 驗收，並在隔離 Copier 服務重跑。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-TEMPLATE-030 | ADDED | 示範首次結果重讀、原子排程、步驟重送及 lease 接手。 |
| REQ-TEMPLATE-013 | MODIFIED | 由 Recipes 表導向可恢復的多步驟派送 recipe。 |

## Completion

- **Tasks**: 程式工作 15/15（100%），驗證工作 2/2。
- **Acceptance Criteria**: 凍結情境 4/4，Delta Spec 需求 2/2。

## Review & Verify

- **Review**: 兩輪獨立審查涵蓋八個面向，共 0 critical、3 major。復原入口授權、具名 transport payload 與 Steps 區段的 kernel API 契約均已修正，結案時 0 項未解。
- **Verify**: Grade S。Task completion、Delta Spec、Constitution 7/7、Knowledge 與 test provenance 均 PASS。Design 為不適用。
- **Tests**: Python 3.13.12 的 root `make check` 通過 kernel 491/491、example 622/622、strict Pyright 與 template drift，證據 attempt 為 `b880c3b2-dff3-4a80-8f0f-f134f156cdff`。目標套件通過 81/81，包含 PostgreSQL 派送 11/11、skill 契約 69/69 及隔離 Copier 入口 1/1。失去回執時的遠端效果由替身記錄。
- **Quality Log**: Plan 首輪指出 worker wrapper 的 ambient transaction、量化基準與驗收追溯問題。後續將派送狀態改用獨立短交易，補上固定 digest 的 PostgreSQL 18.6 合成基準，並限縮去重效果為替身觀測。Tasks 首輪指出 Copier 驗收依賴生成副本，已調整順序並通過複核。Review 的三項 WARN 已在第二輪結案。

## Knowledge Update

- template 的 Service Skill 文件列入新驗收來源，template 與 example 的來源指紋均通過 Knowledge freshness。
- Redis 回執保存及在途工作交接由 recipe 提供採用指引，實際 SDK 去重與 Redis failover 由採用服務驗證。
