# brownfield-sqs-worker — 封存摘要

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12T03:35:42.599Z
- **Quality Grade**: S
- **Issue**: #39

## User Story

接管既有 SQS 服務的開發者需要保留 primary 與 DLQ 的部署設定，讓確認反映已提交的業務結果，並在停止輪詢後等候在途交易與續期結束，再關閉資源。

## Affected Modules

| Module | Impact | Description |
|---|---|---|
| template | 中 | 透過 service skill 索引、MQ workflow 與選用配方交付可執行範例。 |
| example | 中 | 以本機 SQS 替身及 PostgreSQL 18 驗收 worker，並在隔離的 Copier 服務重跑。 |

## Requirements

| REQ ID | Status | Description |
|---|---|---|
| REQ-TEMPLATE-034 | ADDED | 保留 queue 身分與 redrive 設定，驗證交易、重送、競爭、續期及停機。 |
| REQ-TEMPLATE-013 | MODIFIED | 從 Recipes 表導向 SQS worker 接管配方。 |

## Completion

- **Tasks**: 程式工作 17/17（100%），驗證工作 1/1。
- **Acceptance Criteria**: 凍結情境 7/7，Delta Spec 需求 2/2。

## Review & Verify

- **Review**: 三輪獨立審查，首輪 1 critical、2 major、1 minor，均已修正。SDK 等待被取消時，heartbeat 現在會阻止確認。測試會驗證連續續期，並區分續期失敗與資料庫鎖逾時。配方已說明續期間隔從前次完成起算。第三輪複核需求編號調整，無新增問題。
- **Verify**: Grade S。任務、需求、Constitution 7/7、Knowledge 及測試均 PASS。設計比對不適用。
- **Tests**: Python 3.13.12、uv 0.13.1 執行根目錄 `make check`，kernel 491/491、example 657/657 通過，含 SQS 32/32、生成服務驗收及既有 RabbitMQ 測試。strict Pyright 與 template snapshot 通過。需求重新編號後，Prospec 確認測試輸入一致，沿用成功紀錄 `6a8f27f3-ff07-4b29-92d6-c24958f60c20`。實際 AWS 權限、網路、visibility 到期、redrive 與程序訊號仍需部署環境驗證。
- **Quality Log**: 無 WARN 或 FAIL。

## Knowledge Update

template 的 service-skill 文件已登記驗收套件，template 與 example 的來源指紋均與實作一致。
