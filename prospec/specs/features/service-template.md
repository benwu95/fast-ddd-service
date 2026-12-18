---
feature: service-template
status: active
last_updated: 2026-12-18
story_count: 12
req_count: 34
---

# service-template

## Who & Why

**Who it serves**: Python 後端開發者、服務維運者與框架維護者。

**Problem it solves**: 從依賴 workspace 的業務參考服務建立無範例業務、可獨立驗收的單服務 repo。

**Why it matters**: agent 與開發者可沿用已驗證的 DDD kernel，直接修改外層並自行選擇合併骨架更新。

## User Stories & Behavior Specifications

### US-1: 在 repo 外建立可驗收的空服務 [P0]

作為建立 DDD 後端服務的 Python 開發者，我要由已驗證的骨架建立獨立服務，以便開始業務開發前就能驗證環境與品質。

**Acceptance Scenarios:**
- WHEN 在 repo 外以本機 kernel 來源產生服務並依指引初始化環境，THEN 服務使用自己的 lock／venv，完整 `make check` 通過且不借用 repo workspace。
- WHEN 以固定 git tag 的 kernel 來源產生服務，THEN 不需 sibling kernel 目錄即可安裝、通過品質檢查，並能辨識實際使用的 kernel 版本。
- WHEN 檢視剛產生的服務，THEN `app/`、`tests/`、`alembic/` 不含 Invoice／Customer／notification 範例業務，不需填寫 notification 設定即可完成初始化，且不新增假 bounded context。
- WHEN 檢視產生的開發設定與檔案，THEN 不含 agent host 的權限設定，`.gitignore` 排除機密檔案，沒有真實機密被寫入版本控制檔案，lock 可納入版本控制。

#### REQ-TEMPLATE-001: 可獨立驗收的空服務產生
Python 開發者可產生不含範例業務、具有自有環境且不含 agent host 設定的服務；example 保留 workspace 模式。
- WHEN 在 repo 外以 git 或 path kernel 來源建立服務，THEN 兩種產物各使用自己的 lock／venv 通過完整品質檢查；git 不依賴 sibling kernel，無效來源／版本明確失敗。
- WHEN 初始化與檢視服務，THEN `app/`、`tests/`、`alembic/` 沒有 Invoice／Customer／notification 業務或假 bounded context，skill 的參考副本不被 ruff、pyright、pytest、coverage 與 import-linter 檢查或載入；不需 notification 設定，必要 worker 設定與擴充入口可用，不含 agent host 設定，`.gitignore` 排除機密檔案，真實機密不寫入追蹤檔案，lock 可追蹤。
- WHEN example 重新產生骨架，THEN kernel 仍來自同 repo workspace，使用正確環境；版本 pin 使用明確版本，不取模板 commit 字串代替。
- WHEN 以 Git 模式生成服務且未提供 `kernel_git_rev`，THEN Git 來源仍渲染為 `v<kernel_version>` tag。
- WHEN 以 Git 模式提供 40 位十六進位 `kernel_git_rev`，THEN 服務的 `pyproject.toml` 將它渲染為 kernel 的 Git rev，可用對應的 lock 執行 frozen sync；template ref 由操作者另行指定。
- WHEN 提供非空的 pin 且格式無效或來源模式為 path／workspace，THEN Copier 回報輸入錯誤。

---

### US-2: 從空資料庫開始維護服務 schema [P0]

作為維護服務資料庫的 Python 開發者，我要在沒有範例業務表的狀態啟用 migrations，以便建立第一個業務 schema 並持續升級。

**Acceptance Scenarios:**
- WHEN 對新服務的空資料庫套用全部 migrations，THEN kernel 與 service 各有一個 head，沒有 billing tables，schema 檢查無未產生的變更。
- WHEN 新服務建立第一個業務 migration，THEN 文件記載的既有操作指令成功，並可升降版後再次通過 schema 檢查。
- WHEN example 套用或重新產生骨架，THEN 既有 service revision chain 保留，不增加第二個 service root，也不覆寫後續業務 migrations。

#### REQ-TEMPLATE-002: 空服務的 schema 生命週期
服務可從空資料庫接續業務 migrations，kernel 與 service branch 都有可驗證的歷史；kernel `UtcDateTime` 欄位的 autogenerate 輸出不引用 kernel 模組，revision 不需手改即可執行 upgrade／downgrade。
- WHEN 對空服務套用全部 migrations，THEN kernel／service 各有一 head、沒有 billing tables，schema check 無待產生差異。
- WHEN 建立第一個實際業務 migration 並升降版，THEN 操作指引中的指令成功，最後 schema check 通過；測試以正式 migrations 建 DB。
- WHEN model 含 kernel `UtcDateTime` 欄位並執行 `make migration`，THEN 產生的 revision 將該欄位寫成 `sa.DateTime(timezone=True)`、不引用 `fast_ddd_adapter`，不需修改即可升降版。
- WHEN autogenerate 渲染 `UtcDateTime` 以外的型別，THEN 輸出與 alembic 預設相同。
- WHEN 檢視 template 與 example 的 `alembic/env.py`，THEN 兩者內容一致，online 與 offline 的 `context.configure` 都傳入同一渲染 hook。
- WHEN 更新或 recopy 已有 service branch 的 example／服務，THEN 不新增第二個 service root、不覆寫既有 baseline 或後續 migrations，example revision chain 保留。

---

### US-3: 以分發產物操作三種執行角色 [P0]

作為部署服務的維運開發者，我要啟動、檢查與終止空服務的 API／consumer／worker，以便部署時具有與參考服務一致的操作保證。

**Acceptance Scenarios:**
- WHEN PostgreSQL／RabbitMQ 可用且必要設定完整，THEN 三個角色各自完成啟動與 health 檢查，consumer 沒有業務 subscriber、worker 沒有業務 task／cron 時也符合空服務啟動契約。
- WHEN 角色正常終止、啟動失敗或執行元件失敗，THEN health、錯誤回報、已取得資源的清理與有時限的停止行為符合既有角色規格，未完成工作不被誤報為已處理。
- WHEN 使用非 editable kernel 安裝執行服務，THEN 四個 package 的型別資訊與 kernel migrations 可用，不依賴 kernel source checkout。
- WHEN 使用產生的 Dockerfile 建置並操作服務，THEN 容器使用服務 lock、可分別啟動三個角色，且不需要 repo workspace 或主機既有 venv。

#### REQ-TEMPLATE-003: 可分發的三角色 runtime
非 editable 安裝與容器提供可操作的 API／consumer／worker，沿用既有角色規格與資源清理保證。
- WHEN 必要設定與 DB／MQ 可用，THEN 三角色各自啟動、通過角色 health 並可終止；零業務 subscriber／task／cron 仍可操作，不加入假業務 handler。
- WHEN 正常終止、startup 或執行元件失敗，THEN 已取得資源依既有 lifecycle 清理、停止有時限，未完成工作不誤報成功；實際程序 signal 與容器停止測試補充通用故障注入。
- WHEN 安裝 kernel 產物或以服務 lock 建容器，THEN 四個 package 的 py.typed／正式 migrations 可用，test-only branch 不進產物，三角色不依賴 host venv 或 kernel source checkout。
- WHEN 使用要求 HTTPS 金鑰來源的 kernel 啟動 API、consumer 或 worker，THEN 各角色先依 REQ-KERNEL-005 讀取設定，來源無效時停止啟動。
- WHEN 產生服務的維運文件與 fast-ddd 指引，THEN 說明如何依可信供應者資料核對 issuer 與最終 HTTPS 金鑰位置、在升級前遷移 HTTP 設定，並區分 Copier 更新與服務自行更新 kernel 版本及 lock 的步驟。

---

### US-4: 更新骨架並保留服務自主內容 [P0]

作為長期維護服務的 Python 開發者，我要直接客製化外層骨架並自行選擇採用更新，以便沿用共用改善而不遺失服務實作、相依與資料庫歷史。

**Acceptance Scenarios:**
- WHEN 已直接客製化外層 runtime、工具設定與通用測試後更新至下一個 template revision，THEN 可合併的本地修改與上游變更均保留，服務相依、設定、接線、業務測試、lock 與既有 migrations 的自主修改不被覆蓋；template 退役的追蹤檔案例外，依操作文件檢查並由 checkpoint 還原。
- WHEN 新 template 要求升級 kernel，THEN 可取得明確的相依／lock 升級及驗證指引，服務自行加入的相依保留，不將 template 更新成功誤報為 kernel 已升級。
- WHEN 將 coverage 設為合法的較高門檻後 update 或 recopy，THEN 設定與門檻保留；低於 80 或高於 100 的輸入被拒絕，預設門檻為 80。
- WHEN 產生或更新通用測試骨架，THEN 不需 billing／notification fixtures 即可收集及執行通用測試，服務可另外擴充業務測試並維持既定品質門檻。
- WHEN 本地客製化與上游變更無法合併，THEN 明確呈現衝突與雙方內容，由服務維護者處理並驗證，不將未解衝突視為更新完成；退役檔案的移除不產生衝突標記，由操作文件要求更新後以 Git 檢查。

#### REQ-TEMPLATE-004: 骨架更新與服務內容保護
外層程式、工具與測試是服務可直接修改的起點，開發者可自行選擇更新並保留客製化，明確處理衝突、退役檔案與 kernel 升級。
- WHEN 直接修改外層 runtime、工具設定及通用測試後更新至下一個 revision，THEN 本地可合併修改與上游變更均保留；服務相依、設定、接線、業務測試、lock 與既有 migrations 不被覆蓋，客製化不限定於 answers／hooks。
- WHEN 本地與上游變更衝突，THEN 雙方內容及未解狀態明確呈現，由服務維護者處理並驗證；未解衝突不能通過更新驗證，不以正常返回碼宣稱完成。
- WHEN template 退役某個追蹤檔案，THEN 操作文件列出該檔案、說明更新會移除它（包含服務修改過的情況），並要求更新後以 Git 檢查刪除、由更新前 checkpoint 還原要保留的檔案；退役行為由兩版更新測試驗證。
- WHEN 新 template 需要升級 kernel，THEN 指引明訂相依、lock 與品質驗證操作；不覆蓋服務新增相依，不將 template 更新視為 kernel 已升級。
- WHEN 初始化檔刪除後重新產生，THEN 按明訂重建規則處理，不因此建立第二個 migration root；更新失敗可由事前 Git checkpoint 檢視／撤回，生成流程不執行 DB migration。
- WHEN 依操作指引升級客製化服務，THEN 使用合併更新；覆寫重新產生只用於框架 example 同步與隔離驗收，明訂可能覆掉客製化，不作為下游一般升級流程。
- WHEN 使用 kernel commit pin，THEN 指引說明如何記錄精確 template commit、lock 中解析出的 kernel commit 與 lock SHA-256；更新時保留服務相依，手動編輯服務的 rev 並重鎖。

---

#### REQ-TEMPLATE-005: 可持續更新的品質基準
空服務具有獨立通用測試與可擴充業務測試入口，品質設定可提高且可重現。
- WHEN 生成服務並執行通用 tests，THEN 不需 billing／notification fixtures 即可收集／執行，服務可擴充自己的業務 tests，runtime 公開行為有測試。
- WHEN 未指定 coverage 或選擇 80–100，THEN 預設 80，較高值於 update／recopy 後保留；79／101 等範圍外拒絕，不以略過測試／排除 runtime 達門檻。
- WHEN 執行 standalone hooks 或 CI，THEN hooks 跑服務根的靜態／lock，CI 跑完整 make check，含 strict typing、分層、schema、tests、coverage；必要工具缺失失敗。
- WHEN 以 git 或 path kernel 來源產生服務、安裝相依並將檔案加入 Git 後第一次執行 `uv run --frozen pre-commit run --all-files`，THEN 回傳 0 且 `git diff --exit-code` 回傳 0；hooks 設定不為此排除生成檔，框架 CI 以生成驗收測試檢查。

---

### US-5: 在 CI 偵測骨架漂移並保留 Phase 1 保證 [P0]

作為維護架構與後續 skill 的專案擁有者，我要由 CI 偵測 template／example 不一致及既有行為退步，以便使用可追溯的參考架構建立新服務。

**Acceptance Scenarios:**
- WHEN 乾淨 checkout 以目前 template 重新產生 example，THEN 骨架的 tracked／untracked 檔案集合與內容一致，answers 只容許 template commit 改變，workspace 來源保持有效。
- WHEN 在框架 repo 刻意修改 example 的 template 追蹤檔案、加入未同步的骨架檔案或改變其他答案，THEN CI 偵測漂移且保留初始化檔案的修改；此一致性要求不套用至下游客製化服務。
- WHEN 執行 Phase 2 交付驗收，THEN 產生／更新／分發／三角色／migration 驗收與 repo 完整 `make check` 均通過，kernel 與 example 各自 coverage 至少 80%，必要測試零 skip，既有 wire、交易與 lifecycle 保證保留。

#### REQ-TEMPLATE-006: 參考服務的骨架漂移偵測
框架 repo 的 CI 以目前 revision 驗 template／example 追蹤檔案與 answers 的一致性，提供可重現差異證據；不要求下游客製化服務與範本一致。
- WHEN 乾淨 checkout 以 HEAD recopy example，THEN tracked／untracked 集合與內容一致，answers 只容許 _commit 改變，workspace 來源有效。
- WHEN 在框架 example 刻意修改／刪除追蹤檔、新增未同步骨架檔或改非 commit 答案，THEN 偵測差異並失敗退出；初始化修改保留，下游外層修改由更新／衝突測試驗證，不施加此 drift gate。
- WHEN template 移除曾受管檔案，THEN 框架專用歷史 ownership 清單使 example 殘留副本被回報；副本同步移除後可通過。清單更新不遺忘歷史路徑，未登錄新受管路徑失敗；初始化與業務內容保留，check／CI 不自動刪檔或更新清單。

---

#### REQ-TEMPLATE-007: 完整產物驗收與既有行為保留
產生、更新、分發與 regression 由 required CI 驗證，不將局部成功等同交付。
- WHEN 執行交付驗收，THEN git／path 獨立服務、兩版更新、recopy 正負向、migration、非 editable 產物、三角色／容器全部通過，必要案例零 skip。
- WHEN 執行 repo 完整 make check，THEN kernel／example 各 coverage 至少 80%，既有 wire、分層、交易、migration／lifecycle 測試保留；搬移／刪改 tests 有需求與 node ID 對照，不以產物成功取代既有 regression。
- WHEN 本機或 CI 分組執行，THEN 每個頂層 pytest 案例恰好執行一次，新增未分類案例也納入，strict typing、工具、漂移及產物驗收均保留，失敗、取消或漏跑群組不得宣告成功，須能由本機輸出或 CI job 名稱辨認故障群組。
- WHEN 在 Linux 或 macOS 巢狀 make 下帶目錄輸出或存在同名目錄，THEN 仍辨認並執行對應命令，缺失命令須被偵測。
- WHEN 開發者執行 make test-core 或單一分組，THEN 只執行兩個 workspace 的 tests/core 或所選群組，傳遞退出狀態，未知組別拒絕；本機完整回歸可限制平行度。
- WHEN 評估回歸加速，THEN 在 CI 與本機各自比較相同範圍的完整成功檢查，列出總耗時、加速倍率與十倍期望值的差距，排除失敗或僅執行子集的結果。

---

#### REQ-TEMPLATE-016: 框架品質檢查不讀取 prospec 文件
框架 repo 根目錄 `make check` 不讀取 `prospec/**`，`.prospec.yaml` 據此宣告 `test_evidence.exclude_knowledge: true` 並註明依據；服務的 `make check` 與本機 pre-commit 設定不受影響。
- WHEN 只修改 `prospec/` 下的檔案，包含加入單獨一行 `=======` 或新增指向 repo 外的 symlink，THEN 根目錄 `make check` 的結果不變。
- WHEN `prospec/` 以外的 tracked 檔案含衝突標記，THEN 根目錄 `make check` 失敗並列出檔案與行號。
- WHEN 建立 template 快照，THEN 不複製 `prospec/` 的 tracked 與 untracked 檔案；其他路徑解析到 repo 外時在寫入前拒絕。
- WHEN 衝突標記 gate 無法列舉檔案，THEN gate 失敗。

---

### US-6: 三家 host 讀取同一份服務內 skill [P0]

作為以 template 建立服務的開發者，我要讓服務以 `.agents/skills` 提供 repo 層級 skill、`.claude/skills` 以 symlink 指向它，以便 Claude Code、Codex 與 agy 讀到同一份隨 template 更新的 skill。

**Acceptance Scenarios:**
- WHEN 以 template 產生服務，THEN `.agents/skills/fast-ddd/SKILL.md` 含該 template revision 對應的 `kernel_version`，`.copier-answers.yml` 不記錄它，`.claude/skills` 是指向 `../.agents/skills` 的 symlink。
- WHEN 對已產生的服務執行 `copier update`，THEN `.claude/skills` 仍是 symlink，skill 內容合併上游與本地修改，SKILL.md 改為新 revision 的 `kernel_version`；Phase 2 產生的服務更新後新增 symlink。
- WHEN skill 對應的 kernel 版本與 lock 不一致（只更新 template 或只升級 kernel），THEN 服務的 `make check` 失敗，`fast-ddd` 在修改任何檔案前停止並指向升級說明。
- WHEN 框架 repo 執行 example recopy 與 ownership 檢查，THEN 新路徑已登記，example 含 skill 目錄與 symlink，無漂移。

#### REQ-TEMPLATE-008: 三家共用的 repo 層級 skill 目錄
服務以單一 skill 目錄供 Claude、Codex 與 agy 讀取，skill 對應的 kernel 版本隨 template revision 更新。
- WHEN 以 template 產生服務，THEN `.agents/skills/fast-ddd/SKILL.md` 含該 template revision 的 `kernel_version`，`.copier-answers.yml` 不記錄 `kernel_version`，`.claude/skills` 是指向 `../.agents/skills` 的 symlink。
- WHEN 服務以 `copier update` 更新至新的 template revision，THEN SKILL.md 渲染新 revision 的 `kernel_version`，answers 既有的 `kernel_version` 被移除，`.claude/skills` 維持 symlink，skill 內容合併上游與本地修改。
- WHEN copy 時以 `-d kernel_version=...` 指定版本，THEN 依 validator 驗證，只用於該次渲染，不寫入 answers。
- WHEN 框架 example recopy，THEN skill 目錄與 symlink 和 template 一致，新路徑已登記於歷史 ownership。

---


#### REQ-TEMPLATE-009: 服務的 kernel 版本檢查
服務以確定性的檢查比對 skill 對應的 kernel 版本與 lock 中的版本，對完整 Git rev 另比對 resolved SHA。不一致時品質檢查與 skill 都停止。
- WHEN lock 中 `fast-ddd-kernel` 的版本等於 skill 對應的 `kernel_version`，且沒有宣告須比對的完整 Git rev，THEN 版本檢查以 exit 0 結束。
- WHEN 兩者不同、lock 不存在、lock 中沒有 `fast-ddd-kernel`，或無法取得任一邊的版本，THEN 版本檢查以非 0 結束並列出兩邊的值與升級說明，不修改任何檔案。
- WHEN 服務以 workspace 模式取得 kernel，THEN 檢查讀 workspace 根目錄的 `uv.lock`；git 與 path 模式讀服務根目錄的 `uv.lock`。
- WHEN 執行服務的 `make check`，THEN 版本檢查是其中一步。
- WHEN 版本不一致時要求 `fast-ddd` 執行工作流程，THEN skill 在修改任何檔案前停止並指向升級說明。
- WHEN 服務設定完整 Git rev 且套件版本與 resolved SHA 都相符，THEN `make kernel-version` 成功；當 resolved SHA 缺少或不相符，即使版本一致也會以非零結束並列出預期與實際軟體來源 commit。

---

### US-7: 參考程式碼副本與參考服務保持一致 [P0]

作為框架維護者，我要讓 skill 內的參考程式碼副本由 example 產生並由 CI 比對，以便服務 repo 沒有 `example/` 時，agent 仍讀到與參考服務相同的程式碼。

**Acceptance Scenarios:**
- WHEN 副本與 example 一致，THEN repo 根目錄的 `make check` 通過。
- WHEN example 的清單檔案修改後未重新產生副本、副本含清單外的檔案，或來源刪除後副本仍保留舊檔，THEN `make check` 失敗並指出路徑。
- WHEN 以 template 產生服務，THEN `.agents/skills/fast-ddd/references/example/` 含清單檔案，服務的 ruff 不檢查 `.agents/`；example recopy 無漂移，新路徑已登記於 ownership。

#### REQ-TEMPLATE-010: skill 內的參考程式碼副本
框架 repo 把參考服務的固定檔案清單複製進服務 skill，並確保副本與 example 一致。
- WHEN 副本與 example 的清單檔案一致，THEN 一致性檢查通過。
- WHEN 清單檔案在 example 修改後未重新產生、副本含清單外的檔案、清單檔案從 example 刪除後副本仍保留，或清單項目在 example 找不到，THEN repo 根目錄的 `make check` 失敗並指出路徑。
- WHEN 維護者執行副本同步，THEN template 副本、example 的副本與 ownership 清單一起更新，來源已刪除的檔案不留在 example。
- WHEN 以 template 產生服務，THEN `.agents/skills/fast-ddd/references/example/` 含清單檔案，服務的 ruff 不檢查 `.agents/`。
- WHEN 框架 example recopy，THEN 副本隨 skill 同步且不包含 `.agents/`，新路徑已登記於歷史 ownership。

---

### US-8: 以 skill 的工作流程擴充服務 [P0]

作為以 agent 開發服務的後端開發者，我要在服務 repo 中依 `fast-ddd` 的工作流程新增 bounded context、aggregate、domain 指令、批次操作、event handler、MQ consumer、背景工作與 cron，以便產出符合分層規則與必要測試，且 `make check` 通過。

**Acceptance Scenarios:**
- WHEN Claude Code、Codex 或 agy 以自動觸發或手動呼叫載入服務內的 `fast-ddd`，THEN 能讀到相對於 SKILL.md 的 `references/` 檔案。
- WHEN 檢視 skill，THEN 七個程式碼工作流程各自列出要修改的檔案、要載入的規則、參考程式碼與必要測試，規則與決策紀錄涵蓋分層、時間、序列化、路由、status code、錯誤代碼、命名與資安。
- WHEN 要求新增 aggregate 而未指定 domain 指令，THEN 只產生 list、get、create、PATCH、delete，不加入 `status` enum。
- WHEN 在新產生的服務中依工作流程新增 bounded context，THEN 產出含必要測試並通過 `make check`。

#### REQ-TEMPLATE-011: skill 的工作流程與規則
服務內的 `fast-ddd` 依工作流程產生符合分層規則、附必要測試的程式碼。
- WHEN 要求新增 bounded context、aggregate、domain 指令、批次操作、event handler、MQ consumer、背景工作或 cron，THEN skill 依對應工作流程修改檔案、載入 reference，並產生該工作流程規定的測試。
- WHEN 要求新增 aggregate 而未指定 domain 指令，THEN 只產生 list、get、create、PATCH、delete，不加入 `status` enum。
- WHEN skill 依工作流程產生程式碼，THEN 可載入分層、時間、序列化、路由、status code 與錯誤代碼、命名、資安規則與決策紀錄的 reference。
- WHEN Claude Code、Codex 或 agy 以自動觸發或手動呼叫載入 skill，THEN 能讀取 `references/` 下的檔案。
- WHEN 在新產生的服務中依工作流程新增 bounded context，THEN 產出通過服務的 `make check`。
- WHEN 新增 aggregate 或擴充其指令、批次操作，THEN 工作流程要求逐操作確認必要權限、資料範圍與拒絕結果，未知共享政策時先向服務擁有者釐清。
- WHEN 依需求驗收組織共享與限本人政策，THEN 使用同組織且具有相同操作權限的兩個身分，確認共享資料可共用、限本人時清單與總數、單筆查詢、修改、刪除和既有批次逐筆遵守限制，拒絕的寫入不改資料或新增事件，跨組織仍不可見。
- WHEN 檢視新服務的授權規則及參考副本，THEN 取得同步的政策與測試指引，Invoice 七條路由均依獨立預期權限表以合法請求、有效身分且只缺必要權限驗證 403 與 `auth.permission_denied`，保留匿名 401、成功與跨組織 404 測試。

#### REQ-TEMPLATE-025: brownfield PostgreSQL 原生寫入驗證
`fast-ddd` 的測試規則提供可重跑的 brownfield PostgreSQL 寫入契約與鎖定範例。
- WHEN 用固定 legacy Alembic revision 建立 PostgreSQL fixture 並透過 asyncpg 執行 Core 與文字 SQL，THEN 可核對 bind 值與型別、具名 bind 命名衝突、缺欄位 SQLSTATE、scope 撤銷、INSERT trigger、直接 UPDATE 冷路徑、整數範圍、RETURNING、列數、資料庫時鐘、rollback 與實際讀回。
- WHEN 兩版 writer 互換順序競爭，THEN 以不同 PostgreSQL backend 配對等待，並從 transaction 結果核對鎖後 scope、同鍵重試、實體唯一限制、SAVEPOINT 成功／失敗、外層 commit 與獨立 ledger。
- WHEN 依參考範例診斷同鍵及獨立鍵，THEN 可重現 schema、bind、PID、xid、pool checkout、cursor、已觀測等待與 commit 區間，並辨識觀測門檻、覆蓋率與獨立鍵先完成的證據。

---

### US-9: 由 skill 引導機密保護設定 [P1]

作為在本機使用 agent host 的開發者，我要由 `fast-ddd` 依目前 host 的官方文件提出使用者層級的機密保護設定，以便 agent 讀不到 `.env*`、金鑰、憑證與含機密的環境變數。

**Acceptance Scenarios:**
- WHEN 要求設定機密保護，THEN skill 先辨識 host 與版本並查閱當下的官方文件，提出使用者層級的變更，經使用者核准後才套用；不寫入 managed 設定，也不修改 repo 內的檔案或設定。
- WHEN 設定套用後，THEN skill 以不顯示機密值的探測驗證，執行 `make check`，並回報剩餘缺口。
- WHEN `fast-ddd-init` 完成建立，THEN 交接步驟指向這個工作流程。

#### REQ-TEMPLATE-012: 機密保護設定工作流程
`fast-ddd` 引導使用者設定 host 的機密保護，不修改 repo 內的檔案。
- WHEN 要求設定機密保護，THEN skill 辨識 host 與版本，依當下的官方文件提出使用者層級的變更，經使用者核准後才套用；不寫入 managed 設定或 repo 內的檔案。
- WHEN 設定套用後，THEN skill 以不顯示機密值的探測驗證（`.env` 只取位元組數、環境變數只列名稱），執行 `make check`，並回報剩餘缺口；保護與品質檢查衝突時由使用者決定。

---

### US-10: 依 recipe 加入非預設功能 [P0]

作為在服務 repo 中以 agent 開發的後端開發者，我要在需要 export、其他批次操作、archive 快照、operation history、批次 event handler、即時推播、跨 bounded context 的共用程式碼、接管既有 PostgreSQL schema 與 Alembic 歷史、獨立部署 HTTP／PostgreSQL API、保留 legacy 資料表的字串 ID、composite key、字串 tenant claim 與 epoch-second 時間、接管既有 FastAPI 服務的 HTTP policy，以 service-owned read projection 接管既有 schema 查詢與效能量測，分階段接管 PostgreSQL 寫入函式、混合部署時接管既有 Redis cache，保留既有交易的外部副作用、原子建立共同父項與其子項、接管既有 Socket.IO 協定，或保留既有 Prometheus scrape 契約時，由 `fast-ddd` 依 recipe 加入，以便這些功能只在要求時出現，並沿用 kernel 實際提供的 API 與必要測試。

**Acceptance Scenarios:**
- WHEN 檢視 `fast-ddd`，THEN SKILL.md 的 Recipes 表所列的每份 recipe 都寫明採用時機、修改範圍、步驟與必要測試，並註明只在使用者要求時採用。
- WHEN 檢查 recipe 引用的 kernel 名稱與關鍵字參數，THEN 都能在 kernel 解析。
- WHEN 依 export recipe 匯出，THEN 匯出筆數有上限，超過時以 422 拒絕整個請求。
- WHEN 框架 CI 在產生的服務套用 `app/lib` recipe，THEN 服務的 `make check` 通過；未套用 contract 變更時失敗。
- WHEN 框架 CI 對多 schema 的 legacy fixture 套用 brownfield migration recipe，THEN 服務接手既有 version table 與資料、rollback floor 仍有效，刻意的 schema 差異使服務的 migration 測試失敗。
- WHEN 框架 CI 在乾淨生成的服務套用 HTTP／PostgreSQL recipe，THEN 可在未設定 `RABBITMQ_URL` 時執行 migrations、啟動 Uvicorn、驗證認證 SQL 與資料庫故障，並完成資源關閉。
- WHEN 框架 CI 在乾淨生成的服務套用 legacy identity recipe，THEN 服務 `make check` 通過；PK 欄位順序對調、時間改存毫秒或移除 tenant 條件時，各自指名的服務測試失敗。
- WHEN 框架 CI 執行既有 FastAPI 服務的 HTTP policy recipe，THEN 合成基準與接管 app 各自符合固定的 OpenAPI 與 HTTP 回應契約，雙方同步改動 OpenAPI 元件時也可偵測差異。
- WHEN 框架 CI 執行 brownfield read projection recipe，THEN list／detail 投影與共用 ORM metadata 不變性、SQL 診斷（`loaded_as_persistent == 0`）、`EXPLAIN ANALYZE` 唯一鍵前提檢查及分離探針之 A/A + 反轉 A/B 量測於隔離生成服務通過。
- WHEN 框架或隔離生成服務執行 PostgreSQL 寫入函式接管套件，THEN 可重跑角色權限、revision 往返、雙向混寫、statement snapshot 與交易回滾驗收。
- WHEN 框架或隔離生成服務執行 Redis cache 接管套件，THEN 可重跑雙向交錯讀寫、提交後失效、tenant scope、HTTP 錯誤與 rollback 驗收。
- WHEN 框架或隔離生成服務執行交易副作用接管套件，THEN 可重跑 SAVEPOINT 與交易回復、提交後錯誤與取消、通知續行與中止，以及資料可見性與連線歸還驗收。
- WHEN 框架或隔離生成服務執行父子項原子批次套件，THEN 可重跑整組提交與復原、雙連線同鍵重試、Redis 標記及提交後通知驗收。
- WHEN 框架或隔離生成服務執行多步驟派送套件，THEN 可重跑同交易排程、首次結果讀回、回執遺失及 lease 接手驗收。
- WHEN 框架或隔離生成服務執行既有 Socket.IO 接管套件，THEN 可重跑 polling／WebSocket 的授權、Redis 跨 worker 收件、提交與 rollback，以及資源關閉驗收。
- WHEN 框架或隔離生成服務執行 Redis Stream 接管套件，THEN 可重跑群組沿用、換手、條件 ACK、冪等重送與關機驗收。
- WHEN 框架或隔離生成服務執行 Prometheus 接管套件，THEN 可重跑授權與 gzip、業務計數、registry 隔離、多程序彙總及連線歸還驗收。
- WHEN 框架或隔離生成服務執行 SQS worker 接管套件，THEN 可重跑雙角色的設定、續期、交易、重送、競爭及停機驗收。

#### REQ-TEMPLATE-013: skill 的非預設功能 recipe
服務內的 `fast-ddd` 以 recipe 提供非預設功能的做法，使用者要求時才加入服務。
- WHEN 使用者要求 export、batch-create／update／delete 或其他批次操作、archive 快照、operation history、批次 event handler、即時推播、服務內跨 bounded context 的共用程式碼，或接管既有 PostgreSQL schema 與 Alembic 歷史，THEN skill 經 SKILL.md 的 Recipes 表找到對應 recipe，依其採用時機、修改檔案、步驟與必要測試加入，完成條件為 `make check` 通過；未要求時不產生這些功能。
- WHEN 使用者要求 HTTP／PostgreSQL API 獨立部署，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-017 的組裝 recipe。
- WHEN 使用者要求保留資料表既有的字串 ID 或 composite key、字串 tenant claim 與 epoch-second 時間，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-018 的對應 recipe。
- WHEN 使用者要求接管既有 FastAPI 服務並保留原有 HTTP policy，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-019 的對應 recipe。
- WHEN 使用者要求從既有 schema 建立保留原有授權、排序與分頁契約的 service-owned read projection，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-024 的對應 recipe。
- WHEN 使用者要求讓舊版直接寫表與新版 PostgreSQL 寫入函式共存，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-026 的接管 recipe。
- WHEN 使用者要求混合部署時接管既有 Redis cache，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-027 的接管 recipe。
- WHEN 使用者要求接管既有交易的外部副作用，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-028 的接管 recipe。
- WHEN 使用者要求同一交易建立共同父項及其子項，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-029 的對應 recipe。
- WHEN 使用者要求業務提交後可讀回首次結果並恢復有序派送，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-030 的對應 recipe。
- WHEN 使用者要求在採用 kernel 交易時保留既有 Socket.IO 用戶端協定，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-031 的接管 recipe。
- WHEN 使用者要求接管既有 Redis Stream worker，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-032 的接管 recipe。
- WHEN 使用者要求接管 Prometheus scrape，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-033 的對應 recipe。
- WHEN 使用者要求接管既有 SQS worker，THEN skill 經 Recipes 表找到 REQ-TEMPLATE-034 的對應配方。
- WHEN 檢查 recipe，THEN Recipes 表所列的每份 recipe 都有採用時機、修改範圍、步驟與必要測試，引用的路徑、測試名稱、kernel 名稱與關鍵字參數都存在。
- WHEN 依 export recipe 匯出，THEN 匯出筆數有上限，超過時整個請求以 422 拒絕且不截斷，試算表中的字串一律寫成文字而非公式。

---

#### REQ-TEMPLATE-014: app/lib recipe 的 CI 驗收
框架 CI 驗證 `app/lib` recipe 的 contract 變更可套用到產生的服務。

- WHEN 對產生的服務套用 recipe 的 `.importlinter` 變更並加入 `app/lib` 最小模組，THEN 服務的 `make check` 通過；不套用 contract 變更時，contract 涵蓋檢查失敗。
- WHEN template 的 `.importlinter` 改變使 recipe 的變更無法套用，THEN 框架 CI 失敗。

---

#### REQ-TEMPLATE-015: brownfield migration recipe 的接管與 CI 驗收
服務內的 `fast-ddd` 提供以 PostgreSQL schema 為單位接管既有資料庫與 Alembic 歷史的 recipe，框架 CI 以多 schema 的最小 legacy fixture 驗證其 patch。

- WHEN 服務依 recipe 接手既有資料庫，THEN 沿用原 version table 與其 schema，既有資料列、table OIDs 與獨立 migration 路徑的 version 不變，越過原系統 rollback floor 的 downgrade 仍被拒絕，服務 revisions 只在接管點以上往返。
- WHEN 服務的 migration 測試以原始資料庫的接管 schemas pg_dump 匯出對照重建結果，THEN pg_dump（`--no-owner --no-privileges`）印出的 DDL 差異使測試失敗（只濾掉 `--` 註解行與 `\restrict`／`\unrestrict` 行），比對不推進 sequence counters，原始匯出與測試的 PostgreSQL major 不同時測試失敗。
- WHEN 既有系統不符 recipe 的四項前提，THEN recipe 判定不適用。
- WHEN 框架 CI 對產生的服務套用 recipe 的 patch，THEN 服務的 `make check` 通過，刻意的 model 或 revision 差異使服務的 migration 測試失敗；以預設答案產生的服務不受影響。
- WHEN 共用 schema 由主線與兩條獨立副路徑各自管理版本及業務表，THEN 盤點歷史與歸屬後只將主線升至 service 與 kernel heads，保留原 version table、既有表 OID、資料及副路徑版本。
- WHEN 從空庫依序重播各路徑，THEN 以完整 catalog、資料與版本核對部署狀態，偵測目標 drift。接管點以上往返成功，越過 rollback floor 失敗，逐步確認副路徑 OID、資料及版本不變。
- WHEN 無法確認歸屬、發生衝突或嘗試越界變更，THEN 共用流程在修改前拒絕未知及衝突歸屬，阻擋越界操作，指出物件和原因並比對快照。autogenerate 與升降版使用相同邊界。
- WHEN 框架驗收共用流程，THEN 在隔離生成服務測試以上案例，保留獨立 schema 的 migration suite、template drift 與 make check。

---

#### REQ-TEMPLATE-017: HTTP／PostgreSQL 獨立組裝 recipe 與框架驗收
服務內 `fast-ddd` 提供 opt-in HTTP／PostgreSQL recipe 與獨立 Uvicorn factory，沿用正式 migrations 與 kernel 組裝介面。
- WHEN 在乾淨生成服務套用 recipe、安裝 locked 相依並執行 `upgrade heads`，THEN 未設定 `RABBITMQ_URL` 時 factory 可啟動，live 與 ready 回傳 200，通過 JWT 與權限檢查的 SQL 路徑查詢 migration 建立的事件表後回傳 200，缺少 JWT 回傳 401。
- WHEN PostgreSQL 不可用，THEN ready 回傳 503 且 live 回傳 200。
- WHEN HTTP API 結束，THEN 關閉 engine、JWKS client 與 telemetry。HTTP API 組裝及生命週期不建立 broker，也不啟動 consumer 或 worker。
- WHEN 服務已有其他 transport 或需要額外 client，THEN recipe 說明獨立 consumer 的部署入口，以及由取得資源的程序登記 shutdown。
- WHEN 框架驗證 recipe，THEN 從生成服務套用實際 patch 並執行 PostgreSQL、HTTP 與生命週期驗收，原三角色 lifecycle 與 template drift 也必須通過。

---


#### REQ-TEMPLATE-018: legacy 身分、tenant 與時間對應 recipe 與框架驗收
服務內 `fast-ddd` 提供 opt-in recipe，以服務自有的 domain、repository 與 ORM mapping 保留既有字串 ID、composite key、JWT 內的字串 tenant claim 與整數 epoch-second 時間，交易沿用 kernel 的 `execute()`，認證沿用 kernel 的 JWT 驗證。
- WHEN 套用 recipe 的 worked example 並在 PostgreSQL 寫入再讀回資料，THEN 非 UUID 字串 ID、composite key 欄位順序、整數秒與 NULL 與寫入值及 DB 欄位值相同。
- WHEN 請求帶合法 tenant claim，THEN 該 tenant 的讀寫成功，回應的 ID 為原字串、時間為整數秒或 `null`，沒有資料的 tenant 列出空清單；WHEN 缺少 tenant claim，THEN 回 403；WHEN claim 不是符合欄位長度與 pattern 的非空字串，THEN 回 401。
- WHEN 請求讀取、更新或刪除其他 tenant 的資料列，THEN 回 404；WHEN 同 tenant 重複建立同一 composite key，THEN 回 409；WHEN create body 或 path 的 ID 違反 recipe 的字元與長度 pattern，或時間不是整數、超出 0 至 BIGINT 上限，THEN 回 422；path 上的空 segment 或 `/` 由 routing 回 404；每個被拒絕的請求都不改變 DB 資料列。
- WHEN 檢視 recipe 的採用時機，THEN 列出可直接採用 kernel aggregate／auth contract 的條件、本 recipe 的封閉前提與各自的檢查方式、改用服務自有 mapping 會放棄的 kernel 能力與後果、轉換須符合的無損、時鐘、單位與 NULL 規則與授權仍只依 JWT 判斷，並以 brownfield migration recipe 的接管步驟與 schema 比對作為既有資料表的 schema 驗證。
- WHEN 既有系統不符 recipe 的任一前提，THEN recipe 判定不適用，並指引改為一次轉換資料後走 aggregate 工作流程，或先詢問使用者如何建模。
- WHEN 使用者要求保留 legacy 身分且符合 recipe 三項前提的資料表，THEN SKILL.md 與 bounded-context workflow 導向此 recipe，取代 REQ-TEMPLATE-011 對它指定的 aggregate 工作流程與測試；recipe 以白名單逐條列出仍適用的規則與章節內的例外，未列的規則、其他 aggregate 工作流程與 recipe 不適用於該資料表。
- WHEN 框架驗證 recipe，THEN 從生成服務套用實際 patch 後服務 `make check` 通過；PK 欄位順序對調、時間改存毫秒或移除 tenant 條件時，各自指名的服務測試失敗，同檔其他測試仍通過；以預設答案生成的服務、三角色 lifecycle 與 template drift 檢查仍通過。

---


#### REQ-TEMPLATE-019: 接管既有 HTTP policy 的 ASGI recipe
服務內 `fast-ddd` 提供 opt-in recipe，示範以自有 FastAPI HTTP policy 組裝 kernel context、交易與遙測。
- WHEN 同一組 ASGI 請求發往基準與接管 app，THEN PUT preflight、multipart 傳遞、無 body、required JSON、頂層 null、空／不合法 JSON、無效或過期 token、未知 route 與 duplicate Vary 均比對 status、完整 body 與選定的穩定 headers。
- WHEN 驗證指定 path／method，THEN 兩個 app 各自比對固定的 operation ID、operation 與可達本地 OpenAPI components，並獨立檢查 wire output；schema 與 renderer 漂移各由對應檢查判定，兩個 app 同步改動元件也會被偵測。
- WHEN 成功與拒絕請求帶合成 Authorization、Cookie 與 JWT，THEN 序列化 audit log 保留 trace ID、當次匹配的 route 樣板或 null，以及 HTTP status，且省略憑證。
- WHEN 同類 DBAPIError 在 operation 或 commit 邊界發生，THEN fixture 分別驗證 adapter 翻譯的 DomainError 或原始 DBAPIError 交由服務 handlers 呈現；lifespan 測試驗證資源關閉。
- WHEN 框架驗證 recipe，THEN 執行交付的 ASGI 案例，且現有 kernel HTTP policy、example smoke 及 template drift 檢查通過。
- WHEN 接管既有 HTTP 服務，THEN 動手前確認並保存服務擁有者核准的格式與適用端點，後續變更沿用既有紀錄。保留選擇使用既有 formatter 及原 wire／OpenAPI 基準；核准採用 RFC 9457 時，依操作指引調整 client、探針與經核准範圍的驗收。

---

#### REQ-TEMPLATE-024: service-owned read projection recipe 與可重跑診斷量測套件
服務內 `fast-ddd` 提供 opt-in read projection recipe 與獨立可執行的 PostgreSQL 參考驗證套件，示範以 scalar／DTO projection 接管既有 schema 查詢並完成診斷與前後量測。
- WHEN 在 PostgreSQL fixture 執行 list 與 detail 的最小投影（含無權限、無資料、SQL `NULL`、JSON `null`、同序值、分頁與跨 statement 更新），THEN 保留既有授權與回應契約、共用 ORM metadata 不變，明確區分 identity map 與跨 statement 快照語意，且外部 I/O 於交回資料庫連線後以明確逾時執行。
- WHEN 執行可重跑的 SQL 診斷檢查，THEN 記錄真實 bind、statement 次數、回傳列與欄位值數及 ORM `loaded_as_persistent` 事件數，並對 count 與資料頁分別以 `EXPLAIN ANALYZE` 輸出實際列數、中繼 row、loop 與 buffer 工作量，驗證省略 JOIN 的唯一鍵前提。
- WHEN 執行可重跑的基準量測，THEN 固定資料量、並行數、暖機與多輪交錯設定，同源同 SDK 先執行 A/A 再切換單一變因做反轉順序的 A/B 並保留控制查詢，將帶探針的 SQL 診斷與無探針的正式 timing 分開取樣，逐輪報告延遲、樣本數、錯誤率與原始門檻或回歸。
- WHEN 檢視 recipe 的採用時機與框架驗收，THEN 列出可檢查的適用前提與不適用轉向，`REFERENCE_SOURCES` 同步後的參考套件可在框架與生成服務環境獨立執行通過。

---

#### REQ-TEMPLATE-026: 可重跑的 PostgreSQL 寫入函式接管 recipe
服務內 `fast-ddd` 提供 opt-in PostgreSQL 寫入函式接管 recipe 與可獨立執行的合成 PostgreSQL 驗收套件。
- WHEN 既有 revision 的 migrator 安裝、降版、重裝具完整 signature 的 `SECURITY INVOKER VOLATILE` 函式，THEN 保留既有資料、table OIDs、version table 與 rollback floor。所需角色可執行，欠缺 EXECUTE 或底層表權限均拒絕並保留資料。
- WHEN 兩版 writer 依兩種順序競爭同一鍵，THEN 以 PostgreSQL 觀測指定 backend 等待，確認實際回傳、trigger／constraint 行為、按提交次序的最終資料，以及 deferred constraint 在外層 commit 失敗後的完整 rollback。
- WHEN 兩條呼叫路徑在 READ COMMITTED 以獨立連線安排讀取前與後提交，THEN 兩版維持相同的 statement snapshot 語意。函式開始後、內部讀取前已提交的資料會出現在該次讀取結果。
- WHEN 依 recipe 演練部署，THEN 安裝與驗權後才啟用、停用且排空函式呼叫並驗證直接寫入後才降版。參考套件可於框架與生成服務執行，從真實 driver 呼叫報告 bind、資料範圍、call count、持鎖及延遲。

---

#### REQ-TEMPLATE-027: 可重跑的 Redis cache 混合版本接管 recipe
服務內 `fast-ddd` 提供 opt-in Redis cache 混合版本接管 recipe 和獨立可執行的 Redis、PostgreSQL、ASGI 驗收。
- WHEN 兩版 writer 對同一既有 tenant key 交替填補，THEN 兩版的交叉暖讀保留 Redis 原始 bytes、HTTP 回應及 TTL，tenant 隔離持續有效，舊版在 PostgreSQL commit 後才送出 DEL，重算回填後能由新版讀取，rollback 後舊版亦能讀取新版值。
- WHEN 遇到 JSON null、缺鍵、Redis 讀取錯誤、不支援舊值或 HTTP 編碼超界，THEN 新版依各自狀態執行明定的 fallback／回填策略，舊版對照已部署版本的故障基準。可撤銷的 scope 每次以 PostgreSQL 判定。合成兩版的 HTTP 錯誤均使用 RFC 9457 application/problem+json。
- WHEN 驗收 cold、warm 和 fallback 路徑，THEN 逐次核對 Redis GET／SET 和 PostgreSQL SQL 次數與寫入條件，跨版暖讀維持既有的資料查詢與快取寫入行為，需即時授權的暖讀只執行 scope 查詢。
- WHEN 依 recipe 規劃接管，THEN 對實際已部署版本驗證 key、原始值、期限、失效、授權及回應，雙向相容後才在共用 key 切換 writer。不相容時為 key 升版安排相容 reader、失效及 rollback。框架及生成服務可重跑交付的參考套件。

---

#### REQ-TEMPLATE-028: 可重跑的交易副作用接管 recipe
生成服務的 fast-ddd skill 提供 opt-in recipe 與可執行的 PostgreSQL 驗收，保留服務逐項採用的執行階段、一般例外、取消與中止行為。
- WHEN command 成功，THEN 獨立 PostgreSQL 連線只在 commit 後看到資料，首次提交後外部呼叫前已歸還寫入連線。
- WHEN 巢狀 SAVEPOINT、業務操作、延後至 commit 的 PostgreSQL constraint 或提交前已送出後發生 rollback，THEN 獨立連線只看到保留的寫入，核對已送出的前綴並確認回復範圍的提交後操作未執行。
- WHEN 第一或第二個需傳播的提交後步驟拋一般例外或被 task cancellation，THEN 呼叫端收到實際例外，後續步驟停止，已送出前綴及已提交資料仍可觀察。
- WHEN 任一預設 kernel hook 拋一般例外，THEN 例外留在 log，後續步驟繼續且 command 回傳成功。驗收同時觀察真實 task cancellation 的中止行為。
- WHEN 在框架與乾淨生成服務執行交付的範例，THEN 重跑相同 PostgreSQL 案例。recipe 說明最外層邊界與巢狀 SAVEPOINT 的差異，以及逐項核對既有順序、例外、已送出前綴與重試的方式。

---

#### REQ-TEMPLATE-029: 可重跑的父子項原子批次建立 recipe
生成服務的 fast-ddd skill 提供 opt-in recipe 與 PostgreSQL／Redis 驗收。以一次最外層 `execute()` 提交父項、子項與結果列，回傳單一父項。
- WHEN 以合法批次執行，THEN 整組的父項、子項與結果列在提交前無法由獨立連線讀取，提交後同時可見，通知觀測到已提交資料。Recipe 明訂批次上限、寫入順序與固定 RETURNING 欄位。
- WHEN PostgreSQL 在最後一筆 DML 或驗證 deferred constraint 的提交階段失敗，THEN 全部寫入復原且不通知，Redis 先寫的短效標記獨立保留，後續同鍵 retry 由 PostgreSQL 判定並可完成。
- WHEN 同一組織及 request key 的兩個交易並行，THEN 等候者在鎖釋放後依已提交的回應完成同內容的 replay 或回報內容衝突，或在持鎖者 rollback 後完成建立；同一次建立只排程一次通知。
- WHEN 選擇共同父項或逐項獨立批次，THEN recipes 互相引用並各自列出上限、回應、失敗範圍及驗收方式。共同父項回傳單一父項且失敗復原整組。獨立項目保留既有逐項回應、整批非預期失敗的 fallback 與 `MAX_BATCH_ITEMS` 限制，適用條件依 REQ-KERNEL-003。框架和隔離生成服務都能重跑原子批次套件。

---

#### REQ-TEMPLATE-030: 可重跑的有序多步驟派送 recipe
生成服務的 fast-ddd skill 提供 opt-in recipe 與可重跑的 PostgreSQL／TaskQueue 派送驗收。服務持有首次結果、原始輸入和各步驟確認進度。
- WHEN 命令交易回滾或提交，THEN 獨立 PostgreSQL 連線分別驗證業務變更、派送意圖與真實 TaskQueue job 同時不存在或已可見；同租戶同 key 的相同命令讀回首次結果，業務只更新一次；以原 key 傳入不同命令內容時拒絕。
- WHEN 在步驟之間失敗或接收端接受後失去回執，THEN worker 在歸還 DB 連線後依序派送未確認的步驟，沿用首次輸入與每步驟 key；驗收比對實際 payload、次數與遠端效果；具去重能力的驗收替身對同 key 套用一次效果，未去重的替身可重複套用。
- WHEN worker 中止後 lease 到期，THEN 後續 worker 可從持久進度接手，過期持有者的寫回遭拒；recipe 說明可重讀回執、舊路徑排空、完整資料可重建時的交接條件，以及資料不足時的人工處理。
- WHEN 框架或隔離生成服務執行派送驗收套件，THEN 可重跑交易可見性、回滾、故障注入及 lease 接手案例。

---

#### REQ-TEMPLATE-031: 可重跑的既有 Socket.IO 接管 recipe
生成服務的 `fast-ddd` 提供選用的既有 Socket.IO 接管 recipe 與真實 Socket.IO、Redis、PostgreSQL 的可執行驗收。
- WHEN 合成既有 client 以 polling 或 WebSocket 連線並要求加入 room，THEN 只有通過認證與該 tenant 資源授權的連線會加入原 room，接收指定 namespace 的既有事件名和原樣 payload；離線後停止收件。
- WHEN Redis PUBLISH 成功或遭拒，THEN 範例分別檢查 SDK 呼叫結果、重試、Redis 故障及同／跨 worker 的 client 收件。在正常案例中各目標收一次。PUBLISH 遭拒時，同 server 的本機 client 仍收件，跨 worker client 收不到該事件。
- WHEN 採用服務核對部署的 SDK 版本，THEN recipe 指引以相同的故障配對，逐案對照 SDK 回傳或例外、重試／log 與真實用戶端 receipt。
- WHEN 經認證的 HTTP 寫入處於外層交易中，THEN 提交前未發送，成功提交後才發送且獨立的 PostgreSQL 連線可讀到資料。Rollback 時資料及事件皆不出現。送出逾時時，範例記錄 hook 失敗，HTTP 完成且已提交資料仍可讀取。
- WHEN 範例關閉，THEN 測試驗證 Socket.IO server、manager listener、Redis 資源與 client session 均釋放。框架和隔離生成服務可重跑驗收與 strict Pyright，root `make check` 驗證既有 RabbitMQ／WebSocket、生成產物及 skill 參考副本。
- WHEN 選配 endpoint 缺少可同步呼叫的 is_pre_connected(sid, namespace)，THEN 接受流量前拒絕、列出缺少的能力、偵測版本與已驗證組合，釋放資源且不要求測試專用的 pending_connect。
- WHEN 交叉 polling／WebSocket、同／跨 worker、commit／rollback、允許／拒絕 PUBLISH，THEN 16 組逐案核對獨立 PostgreSQL、收件人與次數、跨租戶及回滾零收件、發布恢復及斷線清理。從連線前到關閉後的非預期 handler 或 task 例外使驗收失敗，記錄即時連線數並限時確認 subscriber、producer 歸零。
- WHEN 既有服務驗收接管，THEN 依 recipe 用原 lock 與隔離升級環境檢查介面，對實際 namespace 以相符 token 授權 join 到個人 room，再做 HTTP 寫入、通知與正常斷線，區分 TTL 資料。分開記錄實際 16 組矩陣與上游範例結果，不將私有程式或部署設定帶入上游 CI。

---

#### REQ-TEMPLATE-032: Redis Stream 群組接管與條件確認
服務內的 `fast-ddd` 提供可選的 Redis Stream 接管 recipe 與合成測試，分開觀察業務提交、發送與 ACK。
- WHEN 兩個 consumer 使用新建、既有或經核准重建的群組，THEN 從 `$` 建立的群組略過既有訊息，沿用群組保留游標與 PEL，重建則失去舊的 PEL。
- WHEN 分頁收回 pending 訊息，THEN 空頁仍依游標繼續。heartbeat 與 ACK 均以 owner 和投遞次數為條件，舊的投遞嘗試無法續租或確認，即使訊息再度回到同名 consumer。
- WHEN 在 PostgreSQL 提交後、ACK 前換手，THEN 分別驗證業務資料、publisher 替身與 PEL。舊 owner 無法確認，新 owner 重送後可確認，同一租戶的同一事件只入帳一次。
- WHEN 同一群組處理兩種事件、失敗重送或取消，THEN 用盡重試次數後仍處理後續訊息。關機時只移除沒有 pending 訊息的 consumer，保留未確認工作供接手。
- WHEN 框架或隔離生成服務執行參考套件，THEN 可重跑真實 Redis 與 PostgreSQL 驗收，recipe 說明替身、觀測欄位與接管條件。
- WHEN 選擇必要派送並在回滾、提交確認遺失、確認後派送前、XADD 已接受但未記錄或記錄後 ACK 前中斷，THEN 獨立 PostgreSQL 連線確認回滾不派送、已提交可恢復。分開量測嘗試與 Stream 筆數，業務與接收端每租戶事件只生效一次。
- WHEN 必要派送遇到換手、XADD 權限被拒或投遞預算用盡，THEN 舊持有者無法確認，未確認的工作可在權限恢復後補送再條件 ACK。SQS 分析替身失敗有紀錄且不重做業務。
- WHEN 必要派送重遇同一租戶事件鍵，THEN 同輸入讀回首次結果，異值或缺少意圖的舊資料拒絕派送與 ACK。不同租戶可共用事件 ID。
- WHEN 服務採用必要派送，THEN 參考副本含可隔離重跑的驗收，說明去重期限、混合部署與回退責任。

---

#### REQ-TEMPLATE-033: Prometheus 接管配方與驗收
生成服務提供可重跑的 worker 與 HTTP 接管範例，保留 kernel 的 OpenTelemetry 介面。
- WHEN 未提供或提供錯誤憑證，THEN /metrics 拒絕且不揭露樣本，授權後可比對明文、gzip、狀態及 headers。
- WHEN 成功、失敗、重送及停止處理，THEN 各階段 scrape 的 family、labels、桶界與增量符合合成基準，19 次嘗試計 DONE 16、FAILED 1 與耗時 17 次。
- WHEN 同程序兩個 app 各自隔離或明確共用，THEN middleware 與 scrape 使用相符的 registry，進行中 gauge 僅預期範圍可見，正常或例外結束歸零，scrape 不自計。
- WHEN 兩個 worker 共用同代 multiprocess 檔案，THEN 兩端皆觀察到進行中 2 到 0，退出清理 live gauge，新一代無殘值。
- WHEN 單程序處理中、閒置和 shutdown 後取樣，THEN 以獨立 pool probe 確認借出數依序為 1、0、0，scrape 與之相符。
- WHEN 採用配方，THEN 可查閱授權、計數時點、dashboard 與 alert 調整及 registry 邊界，框架與隔離生成服務皆可重跑驗收和 strict Pyright。

---

#### REQ-TEMPLATE-034: 既有 SQS worker 的交易、重送與關閉
服務可選用自有 SQS transport 與 worker，配方以本機 SQS 替身及 PostgreSQL 驗證，並標明實際 AWS 的驗收界線。
- WHEN 同時提供 CLI 與環境設定，THEN CLI 優先，缺值才採用下一來源，選中的空值拒絕啟動。
- WHEN primary 與 DLQ 並行啟動，THEN 各自只輪詢對應 queue，identity 或 redrive 設定不符時在輪詢前停止。
- WHEN 處理超過續期間隔，THEN heartbeat 使用本次 receipt，父子交易提交且續期結束才以該 receipt 刪除。
- WHEN 任一角色提交失敗或刪除失敗，THEN 前者回滾且不確認，後者保留提交結果，重送以新 receipt 確認且不重複寫入。
- WHEN 同 job 重送或不同 job 競爭同一資源，THEN 保留首個成功提交的父子終態。
- WHEN 在輪詢或 DB 鎖等待要求停止，THEN 不接新工作，在途處理與續期結束後依序關閉後端資源，無殘留工作與連線。
- WHEN 在生成服務執行配方，THEN 本機驗收與 strict 型別檢查通過，既有 RabbitMQ 流程維持原行為。

---

### US-11: 驗證既有服務的角色建置 [P0]

作為接管 Python 服務的維運開發者，我要以可重跑的範例檢查相依、建置來源與各角色的映像，以便在部署前發現解析、安裝及啟動差異。

**Acceptance Scenarios:**
- WHEN 以乾淨環境重跑 lock 驗收，THEN 能分辨相依衝突與 wheel metadata 缺失，並以完整來源確認各角色的安裝集合。
- WHEN 執行各受驗平台的容器 smoke，THEN API 與 worker 皆通過啟停及清理檢查，worker 同時通過外部附件與 fixture 驗收。
- WHEN 查閱操作指引，THEN 可核對相依、附件及映像的來源，並依實測矩陣重跑指定環境的 smoke。

#### REQ-TEMPLATE-020: 可重跑的既有服務 lock 與相依驗收
框架提供選用的既有服務容器 build recipe，使用同一個服務 lock 檢查與重建角色相依。
- WHEN 執行 resolver 負向驗收，THEN 受控的舊 HTTP SDK 相依衝突與離線 wheel metadata 缺失各有可重跑的 lock 失敗證據。
- WHEN 以完整固定來源在乾淨環境檢查 lock 並 frozen sync，THEN lock 不變，dev、API runtime 與 worker runtime 具有各自預期的安裝集合，API 不含 worker 專用套件。

---

#### REQ-TEMPLATE-021: 角色容器、外部附件與實際 lifecycle 驗收
合成服務以可選 Docker targets 分開 API 與 worker runtime，沿用預設骨架的既有交付模式。
- WHEN 驗收各受驗平台的 API 與 worker target，THEN 正式入口及 helper 可用，預設命令以非 root 執行並通過 health、正常停止和暫存資源清理。
- WHEN 驗收 worker 的小型 fixture，THEN 核對外部命令輸出與安裝的 binary、實際載入字型，並確認暫存目錄已清理。
- WHEN 更改任一受驗外部附件的一個位元組，THEN worker build 在安裝該附件前以 checksum mismatch 拒絕。

---

#### REQ-TEMPLATE-022: 可核對的來源與實測矩陣
維運開發者可由操作指引重跑最小 smoke，並核對該次 build 的來源與對照環境。
- WHEN 查閱 recipe，THEN 可找到 Python、uv、SDK／平台矩陣、實際 Git commits、lock hash、各 target 入口與實際基底及產物映像 digest，也可取得附件版本和各架構 digest 及實際字型解析資訊。
- WHEN 準備跨 SDK 的合約對照或同 SDK 的效能對照，THEN 指引各自列出要固定、紀錄與比對的輸入。

---

### US-12: 驗證分階段接管的 factory profiles [P0]

作為接管既有 FastAPI 服務的後端開發者，我要將既有路由契約固定在具名 profile 中，並驗證選用資源與設定，以便逐步啟用功能時核對相容性。

**Acceptance Scenarios:**
- WHEN 增加功能旗標，THEN 既有 profile 的公開操作與回應契約維持原樣，單一增量 profile 和全開 profile 分別符合各自的固定清冊。
- WHEN 擴充選用的 runtime 資源與設定，THEN 既有位置式呼叫仍有效，設定的缺省與範圍由生成服務的測試及 strict typecheck 驗證。

#### REQ-TEMPLATE-023: 分階段接管的 factory 路由與建構驗收
服務開發者可由 template 操作指引取得可執行範例及契約測試。預設生成維持原本的 runtime 與環境變數契約。
- WHEN 對範例增加功能旗標，THEN 既有具名 profile 仍符合固定 method／path 清冊與既有路由契約，單一增量 profile 只加入預期操作，當下全開 profile 含目前全部預期操作。
- WHEN 範例 Runtime 附加具預設值的 keyword-only resource，THEN 既有位置式建構和欄位順序保留，省略與傳入資源都有測試。
- WHEN 範例 Settings 附加透過 `Field(default=..., ...)` 宣告的選用設定，THEN 缺省、有效與無效值涵蓋於測試，套用範例的 Copier 生成服務通過原有 strict `make typecheck`。
- WHEN 對照操作指引採用範例，THEN 下游可用與框架 CI 相同的範例和契約測試重跑驗收。

---

## Edge Cases

- 無效 kernel path／tag、缺少必要設定或 Docker／品質工具時明確失敗，不回退來源、不 skip 必要驗收。
- 初始化檔刪除後依持久化答案重建；既有 service migration chain 不新增第二個 root。
- 下游外層可直接修改；更新衝突保留雙方內容與未解狀態，維護者處理後重新驗證。
- 框架歷史 ownership 永久保留退役路徑；CI 只回報殘留，不自動刪檔或寫清單。
- snapshot 內部 symlink 重定位到副本；`prospec/` 以外的外部路徑在寫入前拒絕。
- 版本檢查讀不到 lock、lock 沒有 `fast-ddd-kernel` 或 SKILL.md 的版本欄位缺漏、重複時視為不一致，訊息列出兩邊可取得的值；`make` 在 recipe 失敗時一律 exit 2，skill 以固定的失敗訊息判斷是否為版本不一致。
- 中介 package 缺少 `__init__.py` 時 import-linter 會略過該子樹，`fast-ddd-check-packages` 因此列出該目錄並使 `make check` 失敗（規則見 runtime-foundation 的 REQ-KERNEL-010）；目錄名稱不是合法識別字（如 `billing-v2`）時，即使有 `__init__.py` import-linter 仍會略過，`fast-ddd-check-packages` 同樣列出該目錄（`not a valid package name`），需改名而非補檔；symlink 目標無法 stat 時 import-linter 仍會略過，不在此檢查範圍。
- template 退役的追蹤檔案（`.claude/settings.json`）在 update 時被刪除，即使服務修改過也無衝突；服務已有實體 `.claude/skills` 目錄時 update 失敗，需先把 skill 移到 `.agents/skills/`。

## Success Criteria

- git／path 服務各自以 lock／venv 通過完整 make check，coverage 至少80%、必要測試零 skip。
- 空服務 migrations、第一個業務 migration 升降版、三角色程序與容器操作均可驗收。
- 兩版更新保留可合併客製化與初始化內容，衝突與 framework example 漂移有負向驗收。
- kernel／example 的 wire、分層、交易與 lifecycle regression 保留，搬移測試具 node ID 對照。
- 產物的 `.claude/skills` 在 copy 與 update 後皆為指向 `../.agents/skills` 的 symlink，不含 agent host 設定。
- 版本不一致、參考副本漂移與 skill 結構各有 CI 測試；三家 host 的端到端驗收以手動執行並記錄。

## Maintenance Rules

1. **Replace-in-Place**：MODIFIED Story 與 REQ 直接取代原版本。
2. **Functional Grouping**：需求置於對應的 User Story。
3. **No Inline Provenance**：變更歸屬只記錄於 Change History。
4. **Deprecation over Deletion**：移除需求保留於 Deprecated Requirements。

## Deprecated Requirements

無。

## Change History

| Date | Change | Impact | Stories/REQs |
|------|--------|--------|-------------|
| 2026-12-18 | require-jwks-https | MODIFIED REQ-TEMPLATE-003 | REQ-TEMPLATE-003 |
| 2026-12-18 | require-aggregate-authorization | MODIFIED REQ-TEMPLATE-011 | REQ-TEMPLATE-011 |
| 2026-12-12 | extend-shared-schema-takeover | MODIFIED REQ-TEMPLATE-015 | REQ-TEMPLATE-015 |
| 2026-12-12 | guard-legacy-socketio | MODIFIED REQ-TEMPLATE-031 | REQ-TEMPLATE-031 |
| 2026-12-12 | verify-stream-recovery | MODIFIED REQ-TEMPLATE-032 | REQ-TEMPLATE-032 |
| 2026-12-12 | brownfield-sqs-worker | ADDED REQ-TEMPLATE-034; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-034, REQ-TEMPLATE-013 |
| 2026-12-12 | preserve-prometheus-scrape | ADDED REQ-TEMPLATE-033; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-033, REQ-TEMPLATE-013 |
| 2026-12-12 | add-redis-stream-consumer | ADDED REQ-TEMPLATE-032; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-032, REQ-TEMPLATE-013 |
| 2026-12-12 | add-legacy-socketio-recipe | ADDED REQ-TEMPLATE-031; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-031, REQ-TEMPLATE-013 |
| 2026-12-12 | parallelize-checks | MODIFIED REQ-TEMPLATE-007 | REQ-TEMPLATE-007 |
| 2026-12-12 | durable-multi-step-dispatch | ADDED REQ-TEMPLATE-030; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-030, REQ-TEMPLATE-013 |
| 2026-12-11 | add-atomic-parent-child-batch | ADDED REQ-TEMPLATE-029; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-029, REQ-TEMPLATE-013 |
| 2026-12-11 | add-brownfield-transaction-side-effects | ADDED REQ-TEMPLATE-028; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-028, REQ-TEMPLATE-013 |
| 2026-12-11 | standardize-http-problem-details | MODIFIED REQ-TEMPLATE-019 | REQ-TEMPLATE-019 |
| 2026-12-11 | add-brownfield-redis-cache-recipe | ADDED REQ-TEMPLATE-027; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-027, REQ-TEMPLATE-013 |
| 2026-12-11 | staged-postgresql-write-functions | ADDED REQ-TEMPLATE-026; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-026, REQ-TEMPLATE-013 |
| 2026-12-11 | add-native-postgresql-write-verification | ADDED REQ-TEMPLATE-025 | REQ-TEMPLATE-025 |
| 2026-12-10 | add-brownfield-read-projection-recipe | ADDED REQ-TEMPLATE-024; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-024, REQ-TEMPLATE-013 |
| 2026-12-09 | brownfield-factory-profiles | ADDED REQ-TEMPLATE-023 | REQ-TEMPLATE-023 |
| 2026-12-09 | brownfield-worker-builds | ADDED REQ-TEMPLATE-020; ADDED REQ-TEMPLATE-021; ADDED REQ-TEMPLATE-022 | REQ-TEMPLATE-020, REQ-TEMPLATE-021, REQ-TEMPLATE-022 |
| 2026-12-08 | pin-kernel-git-revisions | MODIFIED REQ-TEMPLATE-001; MODIFIED REQ-TEMPLATE-004; MODIFIED REQ-TEMPLATE-009 | REQ-TEMPLATE-001, REQ-TEMPLATE-004, REQ-TEMPLATE-009 |
| 2026-12-08 | add-brownfield-http-policy-recipe | ADDED REQ-TEMPLATE-019; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-019, REQ-TEMPLATE-013 |
| 2026-12-08 | add-legacy-identity-recipe | ADDED REQ-TEMPLATE-018; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-018, REQ-TEMPLATE-013 |
| 2026-12-07 | add-http-sql-recipe | ADDED REQ-TEMPLATE-017; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-017, REQ-TEMPLATE-013 |
| 2026-12-06 | exclude-prospec-from-checks | MODIFIED REQ-TEMPLATE-016 | REQ-TEMPLATE-016 |
| 2026-12-06 | exclude-knowledge-from-checks | ADDED REQ-TEMPLATE-016 | REQ-TEMPLATE-016 |
| 2026-12-06 | add-brownfield-migration-recipe | ADDED REQ-TEMPLATE-015; MODIFIED REQ-TEMPLATE-013 | REQ-TEMPLATE-015, REQ-TEMPLATE-013 |
| 2026-12-05 | fix-first-run-pre-commit | MODIFIED REQ-TEMPLATE-005 | REQ-TEMPLATE-005 |
| 2026-11-08 | add-fast-ddd-recipes | ADDED REQ-TEMPLATE-013; ADDED REQ-TEMPLATE-014 | REQ-TEMPLATE-013, REQ-TEMPLATE-014 |
| 2026-10-24 | render-utcdatetime-in-migrations | MODIFIED REQ-TEMPLATE-002 | REQ-TEMPLATE-002 |
| 2026-10-20 | add-fast-ddd-service-skill | ADDED REQ-TEMPLATE-009; ADDED REQ-TEMPLATE-010; ADDED REQ-TEMPLATE-011; ADDED REQ-TEMPLATE-012; MODIFIED REQ-TEMPLATE-001; MODIFIED REQ-TEMPLATE-008 | REQ-TEMPLATE-009, REQ-TEMPLATE-010, REQ-TEMPLATE-011, REQ-TEMPLATE-012, REQ-TEMPLATE-001, REQ-TEMPLATE-008 |
| 2026-10-20 | ship-fast-ddd-init-plugin | ADDED REQ-TEMPLATE-008; MODIFIED REQ-TEMPLATE-001; MODIFIED REQ-TEMPLATE-004 | REQ-TEMPLATE-008, REQ-TEMPLATE-001, REQ-TEMPLATE-004 |
| 2026-10-18 | extract-service-template | 新增服務骨架與完整驗收規格 | REQ-TEMPLATE-001, REQ-TEMPLATE-002, REQ-TEMPLATE-003, REQ-TEMPLATE-004, REQ-TEMPLATE-005, REQ-TEMPLATE-006, REQ-TEMPLATE-007 |
