# parallelize-checks — 縮短框架完整驗收時間

- **Archived**: 2026-12-12
- **Original Created**: 2026-12-12
- **Quality Grade**: S

## User Story

框架維護者需要在交付前執行完整回歸，日常開發則需要快速重跑核心測試或單一失敗群組。兩種入口都須保留原本的失敗訊號。

## Affected Modules

| 模組 | 影響 | 變更 |
|---|---|---|
| template | 高 | 根目錄 Makefile 與 Check 共用分組，本機限制平行度，CI 由 quality 彙整。 |
| example | 中 | 驗證分組完整性、巢狀 make、環境篩選與失敗傳遞。 |
| plugin | 低 | 根目錄 README 說明完整與局部驗證的使用時機。 |

## Requirements

| REQ ID | 狀態 | 內容 |
|---|---|---|
| REQ-TEMPLATE-007 | MODIFIED | 保留原有產物驗收與品質門檻，要求每個案例恰好執行一次、漏跑或失敗可辨識，以及分開比較完整驗收耗時。 |

## Completion

- **Tasks**: 實作工作 9/9（100%），含驗證與手動操作共 16/16。
- **Acceptance Criteria**: 6/6 個情境符合。十倍為效能期望，本機和 CI 均未達到。
- [原始 Check](https://github.com/benwu95/fast-ddd-service/actions/runs/48913126797) 與 [修正後 Check](https://github.com/benwu95/fast-ddd-service/actions/runs/48939793540) 均成功。從建立到完成由 805 秒降至 115 秒，快 7 倍。各 job 時間合計由 802 秒增至 1,241 秒。
- 本機以 12 核、24 GiB 執行，預設最多 6 組。歷史紀錄估計約 1,417 秒，兩次完整成功驗收分別為 302 秒（含 Prospec 記錄）及 274 秒（含資源取樣），約快 4.7–5.2 倍。局部 `make test-core` 共 30 項，耗時 2.73 秒。

## Review & Verify

- **Review**: 共 4 輪。4 個不同的 critical、2 個 major 與 1 個 minor 均已修正。加強命令驗證、拒絕未知組名、檢查完整 matrix，並攔截直接或經巢狀 make 繼承的 pytest 篩選。最後一輪無新增問題。
- **Verify**: S。工作完成度、規格、Constitution、Knowledge 與測試通過，無 UI 變更。原有 1,113 項均保留，新增 7 項。本機 1,120/1,120 通過，kernel 與 example coverage 分別為 95% 和 99%。
- **Quality Log**: 規劃階段警示十倍期望缺乏實測支持、歷史基準僅為估算，以及失敗群組須可辨識。已補上比較方式與診斷條件。初次工作拆解錯把 Knowledge 同步列為手動操作，改列實作工作後通過。
- 額外取樣時有一輪 API 容器退出後主機 port 仍可連線。相同設定完整重跑與單獨重跑均通過，原因未確定。失敗輪次不納入加速比較。
