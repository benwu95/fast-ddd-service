# 服務骨架操作指引

每個 microservice 使用獨立 repo。kernel 提供共用 DDD、adapter、port 與 devtools；產生的 bootstrap、entry points、wiring、工具設定與測試皆由服務擁有，可直接修改。hooks 與 Copier answers 是方便的起點，不限制客製化的位置。

## 安裝 fast-ddd plugin

`fast-ddd-init` 由 plugin 提供，在使用者層級安裝一次即可用於所有新服務。repo 為 private，先讓 Git 能以 HTTPS 認證存取（例如 `gh auth setup-git`）。

```sh
# Claude Code
claude plugin marketplace add benwu95/fast-ddd-service
claude plugin install fast-ddd@fast-ddd
# Codex CLI
codex plugin marketplace add benwu95/fast-ddd-service
codex plugin add fast-ddd@fast-ddd
# Antigravity CLI
agy plugin install https://github.com/benwu95/fast-ddd-service
```

手動呼叫 `fast-ddd-init` 時，它以 plugin 版本對應的 `v<kernel_version>` tag 作為 `--vcs-ref`，執行與下方相同的 `copier copy`。服務內的 `fast-ddd` skill 位於 `.agents/skills/`，`.claude/skills` 是指向它的 symlink；兩者屬 template 追蹤、服務可修改，隨 `copier update` 更新。

## 建立服務與環境

使用 Copier 9.19.1、uv 與 Python 3.13.12。預設 Git 來源需要遠端已存在的 `v<kernel_version>` release tag。`TEMPLATE_REF` 對應的 `copier.yml` 決定 `kernel_version`，Git 相依的預設 tag 與服務內 skill 都使用該版本。`.copier-answers.yml` 的 `_commit` 是 template 的 Git describe 值，kernel 版本以 `kernel_version` 為準。

下例以 `v0.2.2` 建立服務，template 與 kernel 使用同一個 tag。升級至 `v0.2.2` 前，請先依下方「JWKS 來源與升級順序」與「JWKS 金鑰輪替」確認 HTTPS 端點及正整數 TTL。從 `v0.1.0` 升級前，請先依下方「HTTP 錯誤契約與升級」矩陣檢查 client 和健康探針。

```sh
TEMPLATE_REF=v0.2.2
uvx --python 3.13.12 --from copier==9.19.1 copier copy \
  --vcs-ref "$TEMPLATE_REF" --defaults \
  -d service_name=orders-service \
  https://github.com/benwu95/fast-ddd-service orders-service
cd orders-service
uv lock --python 3.13.12
uv sync --frozen --python 3.13.12
```

### 以指定的 Git commit 重建

未發布的 template 使用包含對應 kernel 程式碼的完整 SHA。依下方流程為 template 與 `kernel_git_rev` 傳入同一份已驗證的 commit。正式發行以同版本的 plugin、template 與 kernel tag 建立服務。發行驗收須從實際發布的 tag 執行 Copier、`uv lock`、`uv sync --frozen` 與三角色 smoke。

在建立服務前選定 template 與 kernel 的 ref。下例從同一 Git 來源取得兩者，可分別指定不同的 branch、tag 或 commit。以 `rev-parse` 解出完整 commit SHA，再將 template SHA 傳給 `--vcs-ref`，將 kernel SHA 傳給 `kernel_git_rev`。選定的 kernel 套件版本仍須與服務內 skill 相符。若 kernel 在另一個 Git repo，從該 repo 解出 SHA，並傳入 `-d "kernel_git_url=$KERNEL_SOURCE"`。

```sh
TEMPLATE_SOURCE=https://github.com/benwu95/fast-ddd-service
TEMPLATE_REF=origin/main
KERNEL_REF=origin/main
git clone "$TEMPLATE_SOURCE" fast-ddd-template
TEMPLATE_SHA=$(git -C fast-ddd-template rev-parse --verify "${TEMPLATE_REF}^{commit}")
KERNEL_SHA=$(git -C fast-ddd-template rev-parse --verify "${KERNEL_REF}^{commit}")
uvx --python 3.13.12 --from copier==9.19.1 copier copy \
  --vcs-ref "$TEMPLATE_SHA" --defaults \
  -d service_name=orders-service -d "kernel_git_rev=$KERNEL_SHA" \
  "$TEMPLATE_SOURCE" orders-service
cd orders-service
uv lock --python 3.13.12
uv sync --frozen --python 3.13.12
make kernel-version

uv run --no-project --python 3.13.12 python - "$TEMPLATE_SHA" <<'PY'
import sys
import tomllib
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

lock_bytes = Path("uv.lock").read_bytes()
lock = tomllib.loads(lock_bytes.decode("utf-8"))
kernel, = (package for package in lock["package"] if package["name"] == "fast-ddd-kernel")
print("template SHA:", sys.argv[1])
print("resolved kernel SHA:", urlsplit(kernel["source"]["git"]).fragment)
print("lock SHA-256:", sha256(lock_bytes).hexdigest())
PY
```

保存兩個 Git 來源與輸出的三個值，將 `uv.lock` 納入服務的版本控制。重建時使用記錄的 template SHA 與 kernel SHA 重新生成，取回原本的 `uv.lock` 並核對 SHA-256，再執行 `uv sync --frozen` 和 `make kernel-version`。如有服務自己的相依修改，從同一份服務紀錄取回對應的 `pyproject.toml`。新的 `uv lock` 可能解析到不同的間接相依。

### 本機開發

本機開發可改用 path。假設框架與新服務放在同一父目錄，從父目錄執行：

```sh
uvx --python 3.13.12 --from copier==9.19.1 copier copy \
  --vcs-ref HEAD --defaults -d service_name=orders-service \
  -d kernel_source=path -d kernel_path=../fast-ddd-service/kernel \
  ./fast-ddd-service ./orders-service
```

`kernel_path` 相對於產物的 `pyproject.toml`；path 模式仍使用自己的 lock 與 venv。workspace 模式供框架 `example/` 使用。生成不建立 lock、不執行 hooks、安裝或 DB migrations；lock 由服務產生並追蹤，真實機密以環境設定供應。

## JWKS 來源與升級順序

1. 依身分供應者的可信資料核對 `issuer` 和 `jwks_uri`，使用最終的絕對 HTTPS 位置。兩者可以分屬不同主機。確認憑證鏈受信任且主機名稱相符，下載金鑰不跟隨重新導向。
2. 升級前，將 `JWT` JSON 的 `jwks_url` 及環境變數 `JWT__JWKS_URL` 中的 HTTP 位置換成上述位置，包含 loopback 和測試設定。不得內嵌帳密或片段。先用舊版驗證合法 JWT 仍可使用，勿停用 TLS 驗證。
3. 既有服務依「可選的骨架更新」執行 `copier update`。更新不會替換既有 `pyproject.toml` 與 `uv.lock`。手動指定包含 HTTPS 檢查的 kernel release tag、完整 Git SHA 或本機 path。新服務也要核對實際安裝版本，v0.2.1 尚未強制此檢查。
4. 執行 `uv lock --upgrade-package fast-ddd-kernel`、`uv sync --frozen`、`make kernel-version` 與 `make check`。確認三個角色可啟動，並以受保護的 API 驗證金鑰下載。若須回復原版本與 lock，保留 HTTPS 設定。

## JWKS 金鑰輪替

以下適用於已包含共用 JWKS 更新機制的 kernel。v0.2.1 尚未限制連續更新。

1. **檢查設定** 升級前檢查各角色的 `JWT` JSON 中的 `jwks_cache_seconds` 和環境變數 `JWT__JWKS_CACHE_SECONDS`。TTL 為正整數秒，預設 300。零或負值會使服務啟動失敗。先依金鑰撤回要求選定正值，若必須停用快取則暫緩升級。
2. **估算流量** 每個驗證器只共用一個進行中的更新。HTTP 的 5 秒逾時分別套用於各次 I/O，整輪更新沒有總時限。若上游持續緩慢傳送資料，所有需要更新的請求都會等候。成功後的最短間隔是 5 秒與 TTL 的較小值，失敗後退避 5 秒，均從結束起算。預設 HTTP transport 遇網路錯誤或逾時，每次更新最多傳送 3 次，收到 HTTP 錯誤狀態不重試。預設每個持續運作的驗證器在任一半開的 60 秒區間內最多開始 12 次更新。將所有程序內各驗證器的上限加總，重啟須另計冷啟動。入口 TLS、request body 大小及 rate limit 仍由 gateway 負責。
3. **安排輪替** 請 IdP 預先發布具有新 `kid` 的公鑰，確認各來源皆可取得後，預留在途更新完成與上述間隔，再開始簽發新 token。保留舊公鑰至舊 token 失效。快取過期或查無 `kid` 時才依需求更新，間隔屆滿後須另計下一次請求及下載時間。間隔內未知金鑰回 401。以相同 `kid` 更換金鑰不會因簽章錯誤而立即更新。
4. **升級服務** 依「可選的骨架更新」取得新版指引。Copier 不會代為升級 kernel，請手動更新包含此修正的 kernel 版本或 Git pin 及 `uv.lock`，執行 `make kernel-version`、`make check` 並驗證輪替。

單一請求取消時，其他等待者仍可完成驗證。最後一位等待者離開會取消尚未完成的更新並等候清理，整輪取消也會退避。更新失敗不延長原有效期，仍有效的金鑰可繼續使用。無可用金鑰且上游故障或正在退避時，kernel HTTP 回 500，Socket.IO 拒絕連線。

## Schema 與三角色

先準備 PostgreSQL、RabbitMQ，設定 `SERVICE_NAME`、`DATABASE_URL`、`RABBITMQ_URL` 與 `JWT`。JWT 可用 JSON 或 `JWT__*` 環境變數，必填 issuer、audience、jwks_url、user_id_claim、organization_id_claim、permissions_claim、permissions_format；claims 名稱須對應實際 issuer。DB URL 使用 `postgresql+asyncpg://...`。

```sh
uv run --frozen fast-ddd-alembic upgrade heads
uv run --frozen fast-ddd-alembic check
uv run --frozen uvicorn --factory app.main:create_app --host 127.0.0.1 --port 8080
uv run --frozen faststream run --factory app.consumer:create_app --host 127.0.0.1 --port 8082
uv run --frozen python -m app.task_worker
```

三個 entry points 分別執行。API 與 worker 的 `/health/live`、`/health/ready` 成功為 200；consumer 只有 `/health/live`，MQ ping 成功為 204。worker 預設監聽 `127.0.0.1:8081`，以 `WORKER_HEALTH_HOST`、`WORKER_HEALTH_PORT`、`WORKER_HEALTH_TIMEOUT_SECONDS`、`WORKER_SHUTDOWN_TIMEOUT_SECONDS` 調整。SIGTERM 觸發有時限的 drain；health 不代表未完成工作已成功。

空服務沒有業務 subscriber、task、cron、HTTP route，也不需要 notification 設定。加入自己的 bounded context、設定與 wiring，不必加入假 handler 以啟動程序。

新增 ORM tables 後，在 `app/adapter/repository/models.py` 登錄或匯入，再建立第一個業務 revision：

```sh
make migration name="create orders"
uv run --frozen fast-ddd-alembic upgrade heads
uv run --frozen fast-ddd-alembic check
```

檢視產生的 revision；預設第一個業務 revision 接續 `service_0000`。`make migration` 已指定 `service@head` 與 `alembic/versions`，不要另造 service root。kernel 與 service 各保留一個 head。需要整個 service branch 升降版時，以 `downgrade service@base`、`upgrade heads` 操作；kernel branch 不因 service downgrade 消失。接管既有資料庫的服務不使用 `downgrade service@base`，改依 `fast-ddd` skill 的 `references/recipes/brownfield-migration.md` 只在接管點以上往返。

`initialize_service_baseline` 預設 true，持久化後不因 kernel 來源改變而重算。接管已有 service branch 的 repo 時設 false；框架 example 使用 false。若自行改名或替換 baseline，亦須確認此答案，避免再次產生固定 baseline 檔。

## HTTP 錯誤契約與升級

此矩陣適用於同時包含新版 HTTP port 與角色入口的 kernel／template 版本。這些入口的 HTTP 錯誤使用 RFC 9457 `application/problem+json`。Client 依 HTTP status 判斷重試及認證，依 `type` 或 `code` 辨識錯誤，並核對 body 的 `status` 與 HTTP status 相同。使用 `title` 作為可顯示的預設訊息。 [RFC 9457](https://www.rfc-editor.org/rfc/rfc9457.html)

| 自有入口與情境 | 舊版契約 | 採用共用格式後 |
|---|---|---|
| API routing、驗證、認證、權限、業務規則、前置條件 | 已使用 Problem | 既有 status、代碼及 `errors`／`params` 保持原語意。404 仍先於資源版本不符的 412；適用的 `Allow`、`WWW-Authenticate` 及 trace header 保留 |
| API 明確拋出 `HTTPException(429)` | 500 Problem，遺失 `Retry-After` | 429 `rate_limit.exceeded`，原始 `Retry-After` 保留。其他 4xx／5xx 保留原 status，採對應代碼或 `http.status_<status>` |
| API route 直接回傳普通 4xx／5xx | 依 route 選擇的 media type 與 body | 同 status 的 Problem，協定 headers 保留；重建 Content-Type 和長度，移除舊 body 的編碼與摘要 |
| API CORS 拒絕 origin、method、headers 或 private-network preflight | 400 純文字 | 400 `request.cors_rejected`。由 Starlette 判斷授權；`Vary` 和適用的 `Access-Control-*` 保留。允許的 preflight 仍是 200 與原 body、headers |
| API 與 worker 健康檢查 | GET 健康 200 JSON，探針失敗 503 Problem | 仍為 200 `{"status":"ok"}`／503 `server.unavailable`。worker liveness 也依工作 task，readiness 再檢查 DB |
| Worker routing、method 與未預期例外 | 404／405 FastAPI detail 或純文字 500 | 404／405／500 Problem。405 保留 `Allow: GET`；HEAD 的 405 只有 headers。尾端斜線的 307 轉址保留 |
| Consumer `GET /health/live` 與對應 HEAD | 健康 204 空 body；ping false 為 500 空 body，例外為 500 純文字 | 健康 204 不變；失敗 500 `server.internal_error`，HEAD 只有 headers |
| Consumer 路徑與 method | FastStream 404／405 文字內容 | 404／405 Problem，405 保留 `Allow: GET, HEAD`。精確路徑與尾端斜線的 404 保留 |
| Realtime 掛載的 HTTP 請求 | 原生 400 transport／origin／版本錯誤、401 拒絕連線、404 未知路徑、405 method；純文字或 JSON | 同 status 的 Problem，保留適用 CORS headers。成功 OPTIONS、WebSocket upgrade／close 與 Socket.IO ack 沿用原協定 |
| 未預期例外與串流中斷 | 依入口原有例外處理 | 尚未開始的 HTTP 回應為 500 `server.internal_error`，log 提供診斷。已開始的回應依入口終止或傳遞錯誤，單一 response start 與既有串流終止語意維持 |

升級 client 時，把純文字、空 body 或 FastAPI `detail` 的分支改為解析 Problem。以原本的 status、`Allow`、`WWW-Authenticate`、`Retry-After`、`Vary` 和適用的 trace／CORS headers 做對照，HEAD 依 headers 驗證。成功與 207 逐筆結果沿用原契約。Gateway 與 ASGI server 自行產生的拒絕使用各自格式。

普通 4xx／5xx 改寫為 Problem 時，GET 與 HEAD 都會移除原內容的 `ETag`。成功回應和原本就是 `application/problem+json` 的回應保留原值。若既有 route 用普通錯誤回傳資源版本，升級時改用 `HTTPException(412, headers={"ETag": '"7"'})`、帶相同 headers 的 `HttpProblem` 或直接回傳 Problem。版本由服務明確提供，kernel 不會根據 412 或標籤外形推斷用途。

OpenAPI 若只宣告被替換的內容（例如 `text/plain`），也會移除其 `ETag`。若有宣告 `Trailer`，改為選填字串，因為實際回應會移除清單中的舊驗證欄位，清單為空時省略整個 header。在 `responses` 明確宣告 Problem 的版本，例如 `{412: {"content": {"application/problem+json": {}}, "headers": {"ETag": {"schema": {"type": "string"}}}}}`。同時列出多種格式時以 Problem 為準，僅宣告 headers 而未指定內容也保留版本。

公開 API 的 OpenAPI 對明列的 4xx／5xx 使用 Problem schema，保留已定義的 Problem 擴充 schema 與 examples。應用程式明列的 `default` 仍可描述轉址等其他結果，跨文件 response 參照沿用服務定義。對在本文件宣告的 429，OpenAPI 同時描述 `Retry-After`。更新以 OpenAPI 產生的 SDK，重跑 client 合約及三角色探針。獨立 health app 與 middleware response 依上表驗收。

接管既有服務時，先確認並在服務 repo 保存擁有者核准的格式與端點。依記錄維持既有 formatter、OpenAPI 與 baseline，或逐個採用已核准的 RFC 9457 入口。 [Brownfield HTTP policy recipe](../.agents/skills/fast-ddd/references/recipes/brownfield-http-policy.md)

## 品質與容器

```sh
make check
git init -b main
git add .
git commit -m "chore: initialize service"
uv run --frozen pre-commit install --install-hooks
uv run --frozen pre-commit run --all-files
```

`make check` 包含 lock、format、lint、strict typing、分層與 package 檢查、正式 migrations、tests 與 coverage。Docker 必須可用。`tests/runtime/` 自備通用 fixtures；在其他 test packages 擴充業務測試與服務專屬設定。coverage source 為完整 `app`，預設門檻 80，可用 `coverage_minimum` 提高至 100；提高門檻不保證目前 coverage 已達標，應補測試而非排除 runtime。

容器以 Git 模式的服務 lock 建置，不使用 host venv 或 sibling kernel：

```sh
docker build -t orders-service .
docker run --rm --env-file /path/to/runtime.env -p 127.0.0.1:8080:8080 orders-service
```

同一 image 可覆寫命令為 `faststream run --factory app.consumer:create_app --host 0.0.0.0 --port 8080` 或 `python -m app.task_worker`。worker 需設定 `WORKER_HEALTH_HOST=0.0.0.0`、`WORKER_HEALTH_PORT=8080`；DB／MQ URL 必須由容器可達。用 `docker stop --timeout 10` 停止，並核對 health 關閉與連線釋放；worker 正常為 0，API／consumer 可為 0 或 SIGTERM 的 143，不能只看返回碼。

## 可選的骨架更新

外層可任意修改，是否接受上游更新由服務維護者決定。先將當前服務內容存入 Git checkpoint，工作目錄保持乾淨；Copier 不負責保存未提交的修改。

```sh
git status --short
CHECKPOINT=$(git rev-parse HEAD)
TEMPLATE_REF=main
uvx --python 3.13.12 --from copier==9.19.1 copier update \
  --defaults --conflict inline --vcs-ref "$TEMPLATE_REF"
git diff --name-only --diff-filter=U
git diff --check
uv run --frozen pre-commit run check-merge-conflict --all-files
make check
```

Copier 可能在 exit 0 時留下衝突。必須檢視雙方內容、解決標記並 `git add`，確認 Git 沒有 unmerged paths，merge-conflict gate 與完整品質檢查皆通過後，才提交更新。runtime、工具與通用測試的修改由 Copier 合併；同一 hunk 的修改須由服務維護者處理。

僅初始化的檔案為 `pyproject.toml`、`app/settings.py`、`app/wiring.py`、`app/adapter/resources.py`、`app/adapter/repository/models.py`、`tests/conftest.py`、`tests/support.py` 與既有 `alembic/versions/*`。存在時保留服務內容；刪除後若該路徑仍由 template 產生，就按新預設重建。baseline 關閉時不重建固定 baseline；後續 revisions、業務檔與 lock 保留。一般追蹤檔刻意刪除後，合併更新保留刪除。接線新增 required Settings 時，同步擴充服務擁有的 root test fixtures。

template 退役的追蹤檔，update 會從服務刪除，即使服務修改過也不產生衝突。目前退役的檔案是 `.claude/settings.json`（Phase 2 產生的服務才有）。更新後以 `git status --short` 檢查 `D` 狀態；要保留時執行 `git restore --source "$CHECKPOINT" --staged --worktree -- .claude/settings.json`。

`.claude/skills` 由 template 產生為 symlink。若服務已有同名的實體目錄，update 會失敗；更新前先把其中的 skill 移到 `.agents/skills/`，刪除該目錄並提交，再執行 update。

Copier 更新保留服務自有的 `pyproject.toml` 與 lock。先以上述 `update` 取得對應 template revision，再在 `pyproject.toml` 的 `[tool.uv.sources]` 更新 kernel 的 release tag（`v<新版本>`）、path 或 Git rev。對已生成的服務採用 commit pin 時，以 `rev = "<完整 kernel SHA>"` 取代原本的 `tag` 欄位，保留同一個 Git 來源、`subdirectory = "kernel"` 與服務自行加入的其他相依。升級既有 pin 時更新 `rev` 即可。若刻意刪除 `pyproject.toml` 並重新生成，需要 pin 時重新提供 `kernel_git_rev`。

執行 `uv lock --upgrade-package fast-ddd-kernel` 與 `uv sync --frozen`，再執行 `make kernel-version` 與完整 `make check`，並檢視 lock diff。版本閘門會比對 lock 中的套件版本與 skill 對應版本。當單一 Git 來源設定完整 rev 時，也會核對 lock 實際解析的 commit，在 commit 缺少或不符時回報差異。

更新失敗時先檢視 `git diff "$CHECKPOINT"`。要恢復該 checkpoint 的追蹤檔，可執行 `git restore --source "$CHECKPOINT" --staged --worktree -- .`；再用 `git status --short` 檢視未追蹤檔，只移除本次生成且確定不要的項目。Git 復原不會復原資料庫；Copier 本身不會執行 migrations。

`recopy --overwrite` 會覆掉追蹤檔的客製化，只用於框架 canonical example 同步或隔離驗收。下游一般升級使用上述 `update`；框架的 template／example drift gate 不適用於下游客製化服務。
