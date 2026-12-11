# Service Skill

> 服務內 `fast-ddd` skill 的 template 來源：recipe、example 參考副本與 kernel 版本檢查。

<!-- prospec:module-readme-format 2026-09-01 -->

<!-- prospec:auto-start -->

## Key Files

| File | Purpose |
|------|---------|
| `template/.agents/skills/` | 服務內 skill（目前為 `fast-ddd/`）；`template/.claude/skills` 是指向整個 `../.agents/skills` 的 symlink |
| `template/.agents/skills/fast-ddd/` | SKILL.md 索引、`references/`（workflows、rules、decisions、example 副本）與 `scripts/check_kernel_version.py` |
| `template/.agents/skills/fast-ddd/references/recipes/` | 由 SKILL.md 的 Recipes 表索引的 opt-in recipe |
| `example/tests/template/test_service_skill_contract.py` | skill 結構、引用與參考副本檢查 |
| `example/tests/template/test_http_sql_recipe.py` | 對生成服務套用 HTTP／PostgreSQL recipe，驗證 migrations、認證、資料庫故障與資源關閉 |
| `example/tests/template/test_legacy_identity_recipe.py` | 對生成服務套用 legacy identity recipe，執行服務 `make check`，並驗證三種刻意差異使指名的服務測試失敗 |
| `example/tests/template/brownfield_http_policy/` | 接管 HTTP policy 的 ASGI 契約驗收，為 recipe Python 檔的 canonical 來源 |
| `example/tests/template/brownfield_read_projection/` | 既有 schema scalar／DTO 投影、SQL／`EXPLAIN ANALYZE` 診斷與 A/A + A/B 基準套件的 canonical 來源 |
| `example/tests/template/brownfield_redis_cache/` | Redis 混合版本驗收來源 |
| `example/tests/template/atomic_parent_child_batch/` | 父子批次的 PostgreSQL／Redis 驗收來源 |
| `example/tests/template/brownfield_transaction_side_effects/` | 交易副作用接管驗收 |
| `example/tests/template/brownfield_write_verification/` | 原 Alembic revision、asyncpg 寫入與兩版 writer 鎖配對驗證的 canonical 來源 |
| `example/tests/template/write_function_rollout/` | PostgreSQL 寫入函式接管驗收 |
| `example/tests/template/test_kernel_version_check.py` | 版本檢查腳本的行為與 `make` 介面 |

## Public API

- `make template-references`（`--sync-references`）— 產生參考副本、recopy example、登記 ownership。
- 服務的 `make kernel-version` — 比對 SKILL.md 的 `Kernel version` 與指定 lock。依 Python 套件名稱正規化查找服務的單一 Git source，宣告完整 rev 時再比對 lock 的 resolved commit。這是服務 `make check` 的第一步。

## Dependencies

**Depends on:** template 的 Copier 生成；`scripts/check_template.py` 的 `REFERENCE_SOURCES` 決定 example 參考副本的來源檔。
**Used by:** 生成服務內的 agent host（Claude、Codex、agy 經 `.agents/skills`）；服務的 `make check`。

## Modification Guide

1. 改服務 skill → `make template-references` 同步副本與 ownership → `test_service_skill_contract.py`。保留 symlink 與原 answers 的 `_commit`。
2. 改 recipe → 只引用參考副本或該 recipe 自身 diff 定義的測試名稱，kernel 呼叫寫出所屬模組；改 `.importlinter` 時同步 `app-lib.md` 的 diff；改 `alembic.ini`、`alembic/env.py`、`ruff.toml`、`.pre-commit-config.yaml`、`models.py` 或 `tests/runtime/` 時重產 `brownfield-migration.md` 的 diff；改 `app/wiring.py`、`models.py`、`tests/conftest.py`、`tests/support.py` 或 kernel 的 auth／commands API 時重產 `legacy-identity.md` 的 diff。
3. 接管 HTTP policy 時先保存服務擁有者核准的格式。改 `brownfield_http_policy/` fixture 後同步參考副本，分別比對固定 OpenAPI 與 wire。
4. 改 read projection 範例 → `example/tests/template/brownfield_read_projection/` → `make template-references` 同步兩份副本 → 以 `postgres:18` 驗證 SQL `NULL`／JSON `null`、快照隔離、`EXPLAIN ANALYZE` 與無探針 A/A + A/B，並在隔離生成服務以 `-c pytest.ini` 重跑。
5. 改 PostgreSQL 寫入驗證 → `example/tests/template/brownfield_write_verification/` → 同步兩份 skill 副本 → 依 `references/rules/testing.md` 連結的指引驗證原 migrations、實際 bind、scope 與反向 writer 競爭。
6. 改版本檢查 → `check_kernel_version.py` → `test_kernel_version_check.py`（含經 `make` 執行與非 UTF-8 locale）；腳本不在服務 lint 範圍，由根目錄 `tooling` 明確傳入 ruff 與 pyright。

## Pitfalls

- Copier 9.19.1 update 會刪除 template 退役的追蹤檔，服務修改過也無衝突（如 `.claude/settings.json`）；服務已有實體 `.claude/skills` 目錄時 update 失敗。
- 複製產物做 update 測試時保留 symlink（`copytree(symlinks=True)`），否則 `.claude/skills` 被展開成目錄。
- `make` 在 recipe 失敗時一律 exit 2，skill 以固定前綴辨識檢查失敗；`-d kernel_version` 覆寫只供框架測試，服務以覆寫值建立後 update 會在 SKILL.md 產生衝突。
- template 的 `ruff.toml` 排除 `.agents`；參考副本不進服務的 ruff、pyright、pytest、coverage 與 import-linter。
- `legacy-identity.md` 的「Rules that still apply」表由 contract test 對照規則檔的 `##` heading 與引號內的 bullet 文字；改 `references/rules/` 的 heading 或被引用的 bullet 時同步該表。

<!-- prospec:auto-end -->

<!-- prospec:user-start -->
<!-- prospec:user-end -->
