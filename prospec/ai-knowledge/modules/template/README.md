# Service Template

> 以 Copier 產生可客製化的單服務 repo，驗證更新與框架 example 漂移。
<!-- prospec:module-readme-format 2026-09-01 -->

<!-- prospec:auto-start -->

## Key Files

| File | Purpose |
|------|---------|
| `copier.yml` | 來源、初始化保護與 answers；隱藏欄位 `kernel_version` 隨 template revision 渲染，`kernel_git_rev` 選用完整 Git commit |
| `template/` | 三角色、工具與通用測試起始實作 |
| `scripts/check.py` | root 與 CI 共用分組，example coverage 與生成服務驗收分開執行 |
| `scripts/check_template.py` | snapshot、唯一漂移判定與 skill 參考副本清單（`REFERENCE_SOURCES`） |
| `scripts/template-ownership.json` | 框架歷史受管路徑，保留退役偵測 |
| `scripts/check_versions.py` | plugin manifest、SKILL.md、template、kernel 五個版本來源一致性 |
| `example/tests/template/` | 分發、更新、程序與容器驗收 |
| `docs/template-operations.md` | 框架維護入口，連結 [API／worker 建置](../../../../docs/brownfield-worker-builds/README.md) 與 [分階段接管 factory profiles](../../../../docs/brownfield-factory-profiles/README.md) |

## Public API

- `copier copy`／`update` — 建立服務與合併可選更新。
- `main(argv)`、`snapshot_repository(source, destination)` — 框架 drift CLI 與隔離輸入。
- `make template-check` — 含未提交修改與參考副本的隔離漂移檢查。
- `make template-ownership` — 原子更新歷史受管路徑聯集，不動 example。
- `make merge-conflict` — 以 pre-commit 檢查 `prospec/` 以外 tracked 檔案的衝突標記，由 `tooling` 呼叫。
- `read_versions(root)`、`main(argv)`（`check_versions`）— 各來源版本與錯誤，由 `make check` 的 `tooling` 呼叫。

## Dependencies

**Depends on:** `kernel` 提供安裝套件；Copier、uv、Git、Docker 提供驗收環境。
**Used by:** `example` 的生成與框架品質檢查；`plugin` 的 SKILL.md 記載與 `copier.yml` 預設值一致的版本與來源；下游服務自行持有產物。
`scripts/check_versions.py` 讀 plugin 的 manifest 與 SKILL.md、`scripts/check_template.py` 讀 example 的參考清單檔案，只為比對或產生副本，不列為 module 相依（避免 `plugin → template` 循環）。

## Modification Guide

1. 改外層預設 → `template/` → generator 同步 example → root `make check`（含生成服務首次 pre-commit）。
2. 改初始化規則 → copier.yml → 兩版更新／刪除重建／migration tests。改接管流程 → `brownfield-migration.md` 與 `example/tests/template/brownfield/` → 同步參考副本 → `test_brownfield_migration_recipe.py` 驗收獨立及共用 schema。
3. 改角色 HTTP／runtime → `template/tests/runtime/` 與操作指引；測試子程序先以 `environment_without_jwt()` 排除宿主 JWT 設定。維持 `runtime_cases.json`，以完整 Git pin 與 path 生成產物驗收。
4. 改 drift → checker／snapshot owner → committed 差異、退役路徑與 dirty refusal 分別驗證；新增／退役骨架先更新 ownership 清單。
5. 改驗收環境 → `support.PYTHON_VERSION` 與共享 fixtures → Git／path／容器回歸。
6. 改既有服務的容器 recipe → 固定 lock 與附件 → 重跑 `check-lock.sh` 和兩平台 `smoke.sh` → 更新實測矩陣。
7. 改 factory profiles 範例 → 固定路由清冊與建構契約 → 在隔離 Copier 服務執行範例 pytest 及 strict `make typecheck`。
8. 改分組 → 同步 `scripts/check.py` 與 Check matrix，用 `make check-tools` 核對。未分類的 template 測試由 `contracts` 收集。
9. 改既有 Socket.IO 接管與 manager 啟動檢查 → `example/tests/template/legacy_socketio/` → `make template-references` → 從隔離生成服務重跑 16 組連線、交易與通知驗收與 strict Pyright。

## Pitfalls

- 外層皆可修改；下游用 update 合併，recopy 覆寫只用於框架同步／隔離驗收。
- example answers 使用 `..`、workspace、baseline=false；baseline 不由來源重算。
- 僅初始化路徑刪除後可能重建；kernel tag、rev 或 path 升級皆手動改服務相依並重鎖。Git pin 保存於服務的 `pyproject.toml`，重建缺檔時重新提供 `kernel_git_rev`。
- Copier exit 0 仍可能有衝突；Git unmerged、merge-conflict gate 與完整品質皆須通過。
- HTTP Git 僅綁 loopback；host／Linux builder 沿用同一 URL 與 lock，finally 清理。
- root `make check` 不讀 `prospec/`（snapshot、`make merge-conflict` 皆排除），`exclude_knowledge` 依此成立，archive 改寫 spec 也不需重跑；新 gate 同樣排除。
- snapshot 將內部 symlink 重定位到副本；`prospec/` 以外的來源外連結、逃離副本或 repo 的 example 連結皆拒絕；`prospec/` 以外不應以 symlink 指向 `prospec/`，快照不複製其目標，連結會懸空。
- 清單只供框架使用，永久保留歷史；Copier 的 skip matcher 排除初始化檔，CI 不更新清單或自動刪檔。
- 通用測試不依賴 root 業務 helpers；驗收測試不進子服務，避免遞迴。

## Sub-Modules

- [Service Skill](./service-skill.md) — 服務內 `fast-ddd` 的資源授權、opt-in recipe（含 Stream 必要派送）、JWKS 升級指引、生成驗收與 kernel 版本檢查。

<!-- prospec:auto-end -->

<!-- prospec:user-start -->
<!-- Add module-specific notes, detailed modification guides, and pitfalls here. This section is preserved on regeneration. -->
<!-- prospec:user-end -->
