# add-brownfield-transaction-side-effects — 封存摘要

- **Archived**: 2026-12-11
- **Original Created**: 2026-12-11T14:19:09.830Z
- **Quality Grade**: S
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/35

## User Story

接管既有批次 command 的後端開發者，可依 opt-in recipe 逐項保留外部通知的執行階段、失敗傳播、取消與中止行為，並從獨立 PostgreSQL 連線核對哪些資料已提交。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| template | Recipe | 在生成服務的 fast-ddd skill 索引交易副作用接管 recipe，並交付可重跑的參考副本。 |
| example | 驗收 | 提供 canonical 範例與 PostgreSQL 驗收，從隔離生成服務重跑副本並檢查型別。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-TEMPLATE-028 | ADDED | 驗證提交前通知、需傳播的提交後通知與 kernel hook 的既有語意，含 SAVEPOINT、rollback、commit 失敗、取消及連線歸還。 |
| REQ-TEMPLATE-013 | MODIFIED | Recipes 表由 14 份增為 15 份，新增交易副作用接管入口。 |

## Completion

- **Tasks**: 10/10（100%），另完成 2/2 驗證工作。
- **Acceptance Criteria**: 5/5。

## Review & Verify

- **Review**: 1 輪獨立審查，0 critical、0 major、0 minor。
- **Verify**: Grade S。五個適用維度均通過，兩項規格皆符合，Design 為不適用。
- **Tests**: Python 3.13.12 執行 `make check`，kernel 491/491、example 586/586，strict Pyright、import contracts 與 template drift 通過。PostgreSQL 18.6 的 recipe 案例在框架與隔離生成服務各通過 15/15。
- **Quality Log**: 初次計畫審查要求以三步通知驗證第二步失敗後的中止、區分 commit 與 close 失敗、限制取消握手的等待時間，以及核對 recipe 基準數量與 SQLAlchemy 文件版本。初次任務審查要求先完成 canonical 測試再生成副本。修正後兩次複審皆通過。
- **驗收範圍**: 範例使用合成通知 callback 與真實 PostgreSQL。下游 SDK 的實際呼叫結果由採用服務依部署版本另行測量。

## Knowledge Update

template 的 Service Skill 說明已記錄驗收套件。template 與 example 的 source freshness 均與實作一致。
