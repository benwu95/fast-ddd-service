# pin-kernel-git-revisions — 封存摘要

- **Archived**: 2026-12-08
- **Original Created**: 2026-12-08T09:15:14.152Z
- **Quality Grade**: S
- **Issue**: #28

## User Story

進行接管實驗的後端開發者可分別指定 template 和 kernel 的 Git commit，並從 lock 查核實際安裝的 kernel 來源與重建所用的 lock。

## Affected Modules

| Module | 影響 | 變更 |
|---|---|---|
| template | 中 | Copier 選用 `kernel_git_rev`、完整 Git commit 的版本閘門、重建與升級指引。 |
| example | 中 | 同步版本閘門及指引，驗證真實 Git refs、frozen sync、版本閘門和更新保留規則。 |

## Requirements

| REQ ID | 狀態 | 行為 |
|---|---|---|
| REQ-TEMPLATE-001 | MODIFIED | Git 模式可指定完整 commit，預設 release tag、path 與 workspace 保留。 |
| REQ-TEMPLATE-004 | MODIFIED | 記錄 template SHA、resolved kernel SHA 與 lock SHA-256，服務自行更新 rev 並重鎖。 |
| REQ-TEMPLATE-009 | MODIFIED | 套件版本照常檢查，完整 Git rev 另比對 lock 的 resolved commit。 |

## Completion

- **Tasks**: 10／10 項實作、1／1 項驗收完成。
- **Acceptance Criteria**: 4／4 項凍結情境通過。

## Review & Verify

- **Review**: 2 輪，1 項 critical 已修正，0 項 major，無未解 critical。檢查器依 Python 套件名稱規則找到 kernel 來源，回歸案例涵蓋兩種等價拼法與錯誤 lock。
- **Verify**: Grade S。任務、Knowledge 與測試證據通過，獨立驗證確認 3／3 項規格及 7／7 條 Constitution 規則。Design 不適用。
- **Tests**: 最終 `make check` exit 0，kernel 481／481、example 491／491，coverage 分別為 95% 與 99%，strict typing 與 template drift 通過。測試紀錄 `9fa322af-620d-4176-ab4a-42aa5c14c302`。
- **Quality Log**: Plan 對本機 HEAD recopy 的來源提出提醒，隔離驗證後通過。Tasks 就 11 項任務的粒度與 SHA 大小寫案例提供建議。Review 的同版本 Git lock 漏檢已補正規化與回歸案例，第二輪通過。

## Knowledge Update

- `template` Knowledge 同步 3 項規格，涵蓋來源、版本閘門及手動升級。
- `example` 以整合測試驗收 3 項規格，生成副本同步。兩個模組的 Knowledge freshness 均已確認。
