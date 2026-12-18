# Service Skill

> `fast-ddd` recipes、參考副本與版本檢查。

<!-- prospec:module-readme-format 2026-09-01 -->

<!-- prospec:auto-start -->

## Key Files

| File | Purpose |
|------|---------|
| `template/.agents/skills/` | `.claude/skills` symlink 目標。見 `fast-ddd/SKILL.md` 與 `references/` 的 workflows、rules、decisions、example、recipes |
| `example/tests/template/test_service_skill_contract.py` | 結構、引用、產物的授權指引與副本 |
| `example/tests/template/test_http_sql_recipe.py` | 對生成服務套用 HTTP／PostgreSQL recipe，驗證 migrations、認證、資料庫故障與資源關閉 |
| `example/tests/template/test_legacy_identity_recipe.py` | 對生成服務套用 legacy identity recipe，執行服務 `make check`，並驗證三種刻意差異使指名的服務測試失敗 |
| `example/tests/template/brownfield_prometheus/` | 授權 scrape、worker 計數、雙程序及 pool 驗收 |
| `example/tests/template/brownfield_http_policy/` | HTTP policy 的 ASGI 驗收來源 |
| `example/tests/template/brownfield_read_projection/` | scalar／DTO 投影、SQL 診斷與 A/A + A/B 基準來源 |
| `example/tests/template/brownfield_redis_cache/` | Redis cache 混合版本驗收 |
| `example/tests/template/atomic_parent_child_batch/`、`redis_stream_consumer/` | 父子批次、Stream 換手與 ACK。recovery.py 示範提交結果不明時，依租戶事件鍵恢復必要 XADD，接收端唯一入帳，生成驗收見 `test_redis_recipes.py` |
| `example/tests/template/brownfield_transaction_side_effects/` | 交易副作用接管驗收 |
| `example/tests/template/` | `durable_multi_step_dispatch/` 派送恢復、`brownfield_sqs_worker/` 重送與停機驗收 |
| `example/tests/template/brownfield_write_verification/` | Alembic、asyncpg 寫入與雙版 writer 鎖驗收來源 |
| `example/tests/template/write_function_rollout/` | PostgreSQL 寫入函式接管驗收 |
| `example/tests/template/test_kernel_version_check.py` | 版本檢查腳本的行為與 `make` 介面 |

## Public API

- `make template-references`（`--sync-references`）— 產生參考副本、recopy example、登記 ownership。
- 服務的 `make kernel-version` — `make check` 首先比對 SKILL.md 版本與 lock。以正規化套件名稱找單一 Git source；完整 rev 另核對 resolved commit。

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
7. 改資源可見性 → `rules/security.md`、`rules/testing.md` 與對應 workflow → Invoice 逐條權限、共享與限本人測試。

## Pitfalls

- Copier 9.19.1 update 會刪除 template 退役的追蹤檔，服務修改過也無衝突（如 `.claude/settings.json`）；服務已有實體 `.claude/skills` 目錄時 update 失敗。
- 複製產物做 update 測試時保留 symlink（`copytree(symlinks=True)`），否則 `.claude/skills` 被展開成目錄。
- `make` 在 recipe 失敗時一律 exit 2，skill 以固定前綴辨識檢查失敗；`-d kernel_version` 覆寫只供框架測試，服務以覆寫值建立後 update 會在 SKILL.md 產生衝突。
- template 的 `ruff.toml` 排除 `.agents`；參考副本不進服務的 ruff、pyright、pytest、coverage 與 import-linter。
- `legacy-identity.md` 的「Rules that still apply」表由 contract test 對照規則檔的 `##` heading 與引號內的 bullet 文字；改 `references/rules/` 的 heading 或被引用的 bullet 時同步該表。

<!-- prospec:auto-end -->

<!-- prospec:user-start -->
<!-- prospec:user-end -->
