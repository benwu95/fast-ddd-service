# add-legacy-socketio-recipe — 封存摘要

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12T01:31:17.984Z
- **Quality Grade**: A
- **Issue**: https://github.com/benwu95/fast-ddd-service/issues/38

## User Story

接管既有 Socket.IO 用戶端的後端開發者，可依選用 recipe 保留 namespace、room、事件、資料與傳輸，使用服務自有的驗證及 sender，並沿用 kernel 的外層提交時點。

## Affected Modules

| Module | Impact | Description |
| --- | --- | --- |
| template | Recipe 分發 | `fast-ddd` 提供索引、實作步驟、可移植的 strict typing 邊界及參考副本。 |
| example | 執行驗收 | 真實 client、Redis PUBLISH、HTTP／PostgreSQL 交易、資源關閉及隔離 Copier 服務驗收。 |

## Requirements

| REQ ID | Status | Description |
| --- | --- | --- |
| REQ-TEMPLATE-031 | ADDED | 分別驗證 producer 結果與 client 收件，涵蓋 8 組 transport／worker／PUBLISH、交易與關閉。 |
| REQ-TEMPLATE-013 | MODIFIED | Recipes 表由 17 份增為 18 份，新增既有 Socket.IO 協定接管入口。 |

## Completion

- **Tasks**: 19/19（100%），驗證工作 3/3。
- **Acceptance Criteria**: 6/6。

## Review & Verify

- **Review**: 兩輪獨立審查、八個面向。兩項 critical 均修正，0 項未解決、0 major、0 minor。修正 endpoint 關閉後殘留的 Engine.IO heartbeat，以及認證失敗、取消或離線後殘留的 namespace 狀態。五個回歸斷言由失敗轉為通過。
- **Verify**: Grade A，機械維度 3/3 通過，Delta Spec 符合 2/2。Constitution 的 Structured API errors 有一項 WARN。範例 HTTP 入口遇到非預期例外時回傳純文字 500。Design 不適用。
- **Tests**: Python 3.13.12 執行 root `make check`，kernel 491/491（含既有 realtime 與 SDK 契約 83/83）、example 653/653，strict Pyright、import contracts 與 template drift 通過。Socket.IO 5.18.1、Engine.IO 4.15.1、Redis client 7.4.0、Redis Server 7.2.17、PostgreSQL 18.6 下，canonical 套件 28/28 通過。隔離 Copier 服務從生成參考副本重跑相同套件與 strict Pyright。
- **Quality Log**: 計畫初審要求發送及關閉時限、歸檔驗收完整性與 payload owner。任務初審調整生成與分發驗收順序，複審均通過。Review 的兩項 critical 已關閉。Verify 唯一 WARN 為非預期 HTTP 例外的 500 格式。
- **驗收範圍**: 使用合成協定和兩個獨立 ASGI server，驗證鎖定 SDK 的真實本機與 Redis 收件。採用服務依 recipe 對各自部署版本與 client 建立基準。

## Knowledge Update

`template` 的 Service Skill 說明新增 recipe，Modification Guide 記載 canonical 範例及隔離生成驗收。`template` 與 `example` 的 source digest 均已核對。
