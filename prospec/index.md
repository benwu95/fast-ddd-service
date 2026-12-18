# AI Knowledge Index

> This file is the entry point for AI assistants, located at `prospec/index.md`.
> Read this first, then load specific module READMEs or load-on-demand conventions as needed.

<!-- prospec:auto-start -->
## Conventions

**Core Conventions (L1)**
These files are NOT auto-loaded. The AI MUST actively read them at the start of a task if not already in context:
- `prospec/ai-knowledge/_conventions.md`
- `prospec/ai-knowledge/_diagram-conventions.md`
- `prospec/ai-knowledge/_glossary.md`

**Load-on-Demand Conventions**
Load these specific convention files only when their topics are relevant to the task:
- `prospec/ai-knowledge/_lessons-ledger.md`
- `prospec/ai-knowledge/_module-readme-conventions.md`
- `prospec/ai-knowledge/_playbook.md`
- `prospec/ai-knowledge/_status-lifecycle.md`

## Modules

| Module | Keywords | Aliases | Status | Description | Rationale | Depends On |
| --- | --- | --- | --- | --- | --- | --- |
| **example** | Invoice, InvoiceController, billing, bootstrap, wiring, consumer, task_worker | 參考服務, 發票, 組裝 | Active | 可執行的 billing 參考服務，組裝 HTTP、MQ、task 與 cron 三種程序 | 獨立 workspace member，示範服務如何使用 kernel 實作單一 bounded context | kernel, template, plugin |
| **kernel** | fast_ddd, fast_ddd_adapter, fast_ddd_port, JWKS, JwksCache, fast_ddd_devtools, SessionProvider, RepositoryBase, MessageModel, Problem, TaskRegistry, push_after_commit, mount_realtime | 共用核心, 交易, 租戶隔離, 訊息契約, 即時推播 | Active | 可安裝的 DDD 共用套件，提供 core、adapter、port 與 devtools | 單一發佈套件集中處理跨服務基礎行為，四個 Python package 由 import contracts 分層 | — |
| **template** | Copier, copy, update, recopy, drift, Docker, Redis cache, Prometheus, resource visibility | 服務骨架, 客製化, 漂移檢查 | Active | 產生可直接客製化的單服務骨架，驗證更新合併與框架 example 漂移 | 將生成與驗收工具獨立於服務業務與 kernel runtime，外層程式歸各服務擁有 | kernel |
| **plugin** | fast-ddd-init, marketplace, plugin.json, SKILL.md, openai.yaml | 三家 plugin, 建立服務, 手動觸發 | Active | 以 Claude Code、Codex 與 agy 共用的 plugin 交付只能手動呼叫的 fast-ddd-init | repo 根目錄即 plugin（source "./"），以三份 manifest 對應各 host，只暴露建立服務的 skill | template |

_Table format: Module | Keywords | Aliases | Status | Description | Rationale | Depends On_

_Optional grouping: when modules have categories and fall into ≥2 primary domain categories, they are automatically grouped under `### {Category}` sub-headings (each sub-table reuses the columns above; a module appears under its primary category only). Projects without categories keep one flat table._
<!-- prospec:auto-end -->

## Project Info

- **Project**: fast-ddd-service
- **Tech Stack**: python
- **Knowledge Base**: `prospec/ai-knowledge`

<!-- prospec:user-start -->
<!-- Add custom project notes here. This section is preserved on regeneration. -->
<!-- prospec:user-end -->

## Progressive Knowledge Loading Strategy

| Layer | Files | When to Load | Token Budget |
|-------|-------|-------------|-------------|
| **L0** | `AGENTS.md` / `CLAUDE.md` | Every conversation (auto-injected via agent config) | Agent-injected — out of `knowledge-size` scope |
| **L1** | `prospec/index.md` + Core Conventions + Context-specific artifacts | At startup (acts as entry point and current task context) | ≤ 1800 tokens per file |
| **L2** | `prospec/ai-knowledge/modules/{name}/README.md` (plus linked sub-module and supplementary docs) | When Skill identifies related modules from L1 keywords | ≤ 1000 tokens per module file — module Markdown files, including linked documents; also ≤ 100 lines |
| **Spec** | `prospec/specs/features/**/*.md` + `prospec/specs/product.md` | When Skill identifies related features | ≤ 5000 tokens per spec file — a slice under `features/{feature}/` is measured alike |
| **Demand** | Demand Conventions (lessons ledger, playbook, …) | When their topic is relevant — read in slices, never whole | ≤ 10000 tokens per file |
| **L3** | Source code files | When Agent needs implementation details | No limit (read on demand) |

> Every budget below L0 comes from `.prospec.yaml` `knowledge.token_budget` (this project's values; defaults when unset). Over-budget files WARN via `prospec check` `knowledge-size` (from 0.85 of the limit, a pressure signal), never a build breaker; each finding names its convergence path. L0 is agent-injected config, out of scope.

**Principles:**
1. L0 answers "how to use skills" — L1 answers "where to look" and "what to do" — L2 answers "what it does" (Feature Spec) and "how to modify" (Module README) — L3 answers "how to write"
2. Each layer must NOT duplicate information available in a lower layer
3. Use README.md as the module knowledge entry point, linking sub-module and supplementary docs.
4. Sub-modules are an L2 sub-layer reached via the README's `## Sub-Modules` links — never listed in `prospec/index.md`
