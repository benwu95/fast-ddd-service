# add-atomic-parent-child-batch — 封存摘要

- **Archived**: 2026-12-11
- **Original Created**: 2026-12-11T16:04:55.489Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/36

## User Story

服務開發者需要在一筆最外層交易建立共同父項、子項與結果列，成功時回傳單一父項，任一 DML 或 commit 失敗時復原整組。Recipe 示範 PostgreSQL 同鍵序列化與 replay、短效 Redis 嘗試標記，以及提交後通知的執行範圍。

## Affected Modules

| Module | Impact | Description |
|--------|--------|-------------|
| template | 中 | 增加 opt-in recipe、雙向引用、Copier 參考副本與 ownership |
| example | 中 | 增加 PostgreSQL／Redis fixture 與生成服務驗收 |

## Requirements

| REQ ID | Status | Description |
|--------|--------|-------------|
| REQ-TEMPLATE-029 | ADDED | 父子項原子批次建立、同鍵 replay、Redis 與通知邊界，以及獨立生成驗收 |
| REQ-TEMPLATE-013 | MODIFIED | 依共同父項契約從 Recipes 表導向新 recipe，以完整條目檢查取代固定份數 |

## Completion

- **Tasks**: 程式工作 14/14（100%），驗證工作 2/2。
- **Acceptance Criteria**: 凍結情境 4/4，Delta Spec 需求 2/2。

## Review & Verify

- **Review**: 一輪獨立審查涵蓋八個面向，critical 0、major 0，沒有 findings。Reviewer 在隔離快照重跑 83 個測試。
- **Verify**: Grade S。Task completion、Delta Spec、Constitution 7/7、Knowledge freshness 及 test provenance 均 PASS。未宣告 Design Source。
- **Tests**: Python 3.13.12 的 root `make check` 通過 kernel 491/491、example 608/608、strict Pyright 與 template drift。PostgreSQL 18／Redis 7.2 的 18 個案例在 repo 及隔離生成服務各通過 18/18。
- **Quality Log**: Plan 首輪要求隔離 Redis 開發相依並補齊兩種批次契約。Tasks 首輪要求修正 RED、生成副本的依賴順序及 Knowledge stamp 的任務種類。後續 WARN 由同一 uv overlay 內的 pytest／Pyright 驗收及副本同步後的契約測試處理。

## Knowledge Update

- `prospec/ai-knowledge/modules/template/README.md`、`prospec/ai-knowledge/modules/template/service-skill.md` 與 `prospec/ai-knowledge/modules/example/README.md` 已同步，template 與 example 的來源指紋通過 Knowledge freshness。
