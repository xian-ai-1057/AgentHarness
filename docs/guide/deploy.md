# 快速部署（Docker）<span class="badge-py">Python 版</span>

只想架起來給自己或團隊用、不寫任何設定時用這個方式。需要一台裝好 [Docker](https://docs.docker.com/engine/install/)（Docker 26、Compose 2.24 以上）的電腦。

```bash
git clone https://github.com/xian-ai-1057/AgentHarness.git
cd AgentHarness
docker compose up -d             # 第一次會建置映像檔，需要幾分鐘
docker compose exec harness cat /assistant/.harness/secrets/web-password  # 管理者 admin 自動產生的密碼
```

接著：

1. **登入**：用瀏覽器打開 `http://<這台電腦的位址>:4321`，帳號 `admin`，密碼用上面的 `cat` 指令查看（為了安全，不會印在 log 裡）。第一次登入後請在帳號選單改密碼，再從帳號選單打開「管理平台 → 成員」幫其他人建立帳號（見[帳號與成員](/guide/web#帳號與成員)）。
2. **連接模型**：第一次會看到「還沒有連接模型」，按「前往管理平台」，選供應商、貼上金鑰，按「測試連線並儲存」（見[在網頁上連接模型](/guide/web#在網頁上連接模型)）。
3. **開始對話**：可以直接上傳 Excel、PDF、CSV 請它分析。

## 自動完成的設定

| 項目 | 自動的做法 | 想自己指定時 |
|---|---|---|
| 專案 | 建立一個通用助手：讀寫檔案、列計畫、讀取網頁、記住交代的事、寫程式分析上傳的檔案 | 修改 volume 裡的 `harness.yaml`、`agents/main.md`、`AGENTS.md` |
| 管理者密碼 | 第一次啟動時建立帳號 `admin` 並產生密碼，之後每次啟動都會顯示（admin 改過密碼後就不顯示） | `.env` 的 `HARNESS_WEB_PASSWORD`（只在建立 admin 時使用） |
| 模型與金鑰 | 在網頁上填寫 | `.env` 的 `ANTHROPIC_API_KEY` 等 |
| 沙盒 | 一併建置裝好 pandas、matplotlib、LibreOffice（Word、PowerPoint 預覽），以及內建 skills 需要的 Node.js、pandoc、qpdf、OCR、Playwright 與無頭 Chromium、MCP SDK、React 專案範本等工具的映像檔（約 4 GB，執行時不連外）；容器由另一個沙盒服務 `sandbox-runner` 啟動（見[沙盒服務](#沙盒服務)） | 修改 `docker/sandbox.Dockerfile` |
| 埠號 | 4321 | `.env` 的 `HARNESS_PORT` |

要調整時，把 `.env.example` 複製成 `.env` 再修改，然後重新執行 `docker compose up -d`。

要接上透過 LiteLLM Proxy 提供的 MCP 工具（例如網頁搜尋），見[連接 MCP 伺服器 → 用 Docker 部署時](/guide/mcp#litellm-docker)。

內建的網頁搜尋 `web_search` 預設用 DuckDuckGo，不需要設定；要換成自架的 SearXNG 或 Brave、Tavily，或改用搜尋 MCP 而關掉內建的（`HARNESS_WEB_SEARCH=off`），在 `.env` 設定，見[網頁搜尋](/guide/builtin-tools#網頁搜尋)。

## 透過 proxy 連外

公司網路要透過 proxy 才能連外時，在 `.env` 寫上：

```bash
HTTP_PROXY=http://proxy.example.com:3128
HTTPS_PROXY=http://proxy.example.com:3128
NO_PROXY=localhost,127.0.0.1,.example.internal   # 不經過 proxy 的位址
```

建置映像檔（pip、apt）與執行時（呼叫模型、讀取網頁）都會使用，容器裡大小寫兩種環境變數都會設定。proxy 不會寫進映像檔。執行 `docker compose` 的終端機已經設定這些環境變數時，不寫 `.env` 也會沿用。內網的模型端點（例如自架的 LiteLLM Proxy）記得放進 `NO_PROXY`。

## 資料放在哪裡

專案、帳號（`.harness/harness.db`）、每個人的對話紀錄與記憶、「我的檔案」（`private/`）、管理者開放的共用資料夾與金鑰都在 Docker volume 裡（預設 `harness-data`），`docker compose down` 與重新建置都不會刪除它（`docker compose down -v` 才會）。

```bash
docker compose exec harness ls /assistant
docker compose restart harness   # 改了 harness.yaml 或 agent 之後重新載入
```

## 更新版本 {#更新版本}

先停止呼叫端自動重試。在「管理平台 → 對話容量」選「暫停受理」，保留工具核准和結果查詢通道。等執行中及排隊中的回合歸零，另查失敗及逾時任務。直接停機會中斷未完成回合，重啟後不自動重跑。此開關只管對話，仍需停止知識庫評測、檔案上傳、管理異動、CLI 等其他寫入。重啟後會恢復受理，維護期間請在入口另行管控流量。

匯出稽核紀錄，記下程式版本、映像檔 ID 與目前的 volume。除了以下資料卷，也要另外保管 Compose 設定、環境變數及外部資源。**停止所有寫入者後備份完整 volume**。備份包含使用者資料與密鑰，請存放在受控、加密且獨立於原主機的儲存空間。

```bash
# Bash。在原部署目錄操作，先設定 BACKUP_DIR 指向受控備份目錄。
set -eu
umask 077
container=$(docker compose ps -q harness)
image=$(docker inspect -f '{{.Image}}' "$container")
volume=$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "/assistant"}}{{.Name}}{{end}}{{end}}' "$container")
test -n "$volume"
docker volume inspect "$volume" >/dev/null
docker compose images
docker compose stop
archive=$(mktemp "${BACKUP_DIR:?}/harness-XXXXXXXX")
docker run --rm --network none -v "$volume:/assistant:ro" --entrypoint tar \
    "$image" -czpf - -C /assistant . >"$archive"
tar -tzf "$archive" >/dev/null
printf '備份 %s，資料卷 %s，原映像檔 %s\n' "$archive" "$volume" "$image"
```

用 `HARNESS_IMAGE`、`HARNESS_SANDBOX_IMAGE` 和 `HARNESS_DATA_VOLUME` 分別指定已驗證的平台映像檔、沙盒映像檔與資料卷。平台與 sandbox-runner 共用同一版程式。部署前執行 `docker compose config --quiet`，確認實際 volume 和映像檔，保留兩版映像檔與相應設定。用 `docker compose up -d --no-build --pull never` 啟動本機已備妥的版本。只退程式時，先在副本確認舊版能讀現有資料、仍可執行現行權限政策，再換回原設定及映像檔。**沿用最新資料可保留撤權與請求去重紀錄。** 不要為了回滾重建同名標籤或刪除原 volume。

程式版本改變時，Web 會先把 SQLite 資料庫和設定檔存入 `.harness/backups/`，再依序套用資料庫升級。自動快照保留最近三份，另可用 `pyharness data backup` 建立手動快照。快照缺少對話、上傳檔案、知識庫原檔和超過 10 MiB 的設定檔。舊版若拒絕較新格式，先換回相容版本再處理。

### 需要回復資料時 {#資料還原}

以下指令需使用**已有還原保護功能**且支援該資料格式的映像檔。還原期間保持停機，僅使用可信備份。兩種流程擇一。

**同一個 volume 的設定及資料庫快照**。先完成上方停機備份，使用 `list` 找出名稱並設定 `SNAPSHOT`。範例沿用上方的 `volume`，另設定 `RECOVERY_IMAGE`。

```bash
run_harness_data() {
    docker run --rm --network none -v "${volume:?}:/assistant" \
        "${RECOVERY_IMAGE:?}" pyharness data "$@" -p /assistant
}
run_harness_data list
run_harness_data restore "${SNAPSHOT:?}"
run_harness_data reconcile
```

還原前另存手動快照，檢查快照列出的檔案與資料庫，在隔離副本清除既有登入、撤銷應用金鑰並寫入稽核紀錄。還原不會刪除快照之後才新增的設定或對話。跨檔案寫入中斷時，新版 Web CLI 會拒絕啟動。保留原始備份，排除原因後停機重跑還原，勿手動移除標記。

**完整 volume 備份**。在隔離環境解到全新 volume。原始備份及原卷都保留。直接解壓縮仍保有舊憑證，必須在 Web 啟動前執行 `invalidate-access`。正常重啟不需要執行。

```bash
set -eu
restored=$(docker volume create)
printf '還原副本 %s\n' "$restored"
docker run --rm -i --network none -v "$restored:/assistant" --entrypoint tar \
    "${RECOVERY_IMAGE:?}" -xzpf - -C /assistant <"${archive:?}"
for action in invalidate-access reconcile; do
    docker run --rm --network none -v "$restored:/assistant" \
        "$RECOVERY_IMAGE" pyharness data "$action" -p /assistant
done
```

**對帳及重開條件**。任一步失敗都保持隔離。`data reconcile` 逐行輸出需調查的應用 ID、任務 ID 和原因。結束碼 2 表示有待查項目，1 表示檢查失敗，0 只代表本機未發現差異。`missingLedger` 表示對話沒有對應受理紀錄，`missingLog` 表示對話檔遺失，`missingResult` 表示工具呼叫缺少回覆，`toolError` 表示工具回報錯誤。未完成、檔案無法判讀或結果無法配對的任務也需複查。指令不執行任何任務。

完整備份點之後的操作可能在本機完全沒有痕跡。用呼叫端的業務識別碼、任務 ID、站外稽核及工具端操作紀錄逐筆核對，尤其要確認寫入、通知與扣款是否已執行。缺少回覆不代表工具未執行，收到工具結果也不能證明交易成功。**還原後已撤銷的應用不能原地換發。重新簽發會建立新的應用身分，舊的 Idempotency-Key 無法跨身分去重。** 結果未明時先人工查核，不自動補送。

撤銷登入不會重設密碼或還原備份點之後的權限異動。先在隔離環境重設必要密碼、核對停用帳號、群組、發布版本、模型及工具密鑰、掛載與稽核缺口。確認後才能換發新金鑰、將 `HARNESS_DATA_VOLUME` 指向驗過的資料卷、重建容器並恢復流量。避免新舊站同時處理請求。

可在部署前執行 `bash docker/test-recovery.sh 舊映像檔 新映像檔`。使用已支援團隊應用的兩版映像檔，在新建的兩個匿名 volume 上檢查升級、程式回滾、停機複製和還原後登入、金鑰、檔案與稽核。結束時只移除這兩個測試卷。另以實際的備份媒體、資料量、外部工具及維運權限驗證復原時間和可接受的資料損失。

從多人帳號之前的版本升級時，第一次啟動會把原本的對話紀錄與記憶交給 `admin`，放在只有他看得到的「舊資料（專案資料夾）」裡，舊對話的附件與檔案照樣打得開；`workspace/` 裡的檔案不搬，也**不會**分享給其他成員。

**從 2026 年 11 月底之前的版本升級**：預設不再有所有人共用的「共用」資料夾（`shared/`），裡面的檔案原封不動，只是網頁上看不到，用過它的對話會請使用者開新的對話；`shared/` 裡有檔案時，啟動的 log 會提醒。要繼續使用，在 `harness.yaml` 的 `workspaces` 寫上它（見[工作資料夾](/guide/web#工作資料夾)）。另外管理者的指令也改在沙盒執行，「以後都允許」改成只對自己有效，見[正式上線前的安全設定](/advanced/server#正式上線前的安全設定)。

## 沙盒服務 {#沙盒服務}

agent 寫的程式與執行的指令都在拋棄式的沙盒容器裡執行。能使用 Docker socket 就等於擁有主機的 root 權限，所以平台容器（`harness`）**不掛 socket**，改由一個只做這件事的小服務 `sandbox-runner` 持有：

- 平台只能請它「在沙盒裡執行這段程式」。映像檔、容器裡的使用者、資源上限與網路都照服務自己的設定，請求只能要求更少的資源；只能掛載 `harness-data` 裡的工作資料夾，不能掛載 volume 的根目錄、`.harness/`（金鑰）或專案的設定與程式；網路一律關閉。
- 它只在 compose 的內部網路 `sandbox` 上，沒有開放埠號，也連不到外面；每次啟動產生一組通行碼，平台唯讀掛載來讀。
- 平台即使被攻破，能做的也只是在沙盒裡執行程式，碰不到主機。

| 服務的環境變數 | 用途 |
|---|---|
| `HARNESS_SANDBOX_RUNTIME` | 容器的 runtime。主機裝了 [gVisor](https://gvisor.dev/docs/user_guide/install/) 時在 `.env` 寫 `HARNESS_SANDBOX_RUNTIME=runsc`，沙盒多一層核心隔離（Docker Desktop 不支援） |
| `HARNESS_SANDBOX_MAX_MEMORY`、`HARNESS_SANDBOX_MAX_CPUS` | 每個沙盒最多能用的記憶體與 CPU（預設 `4g`、`2`），`harness.yaml` 的 `sandbox.memory`、`sandbox.cpus` 超過時以這裡為準 |
| `HARNESS_SANDBOX_USER` | 容器裡的使用者，預設 `1000:1000`（和平台相同，產生的檔案平台才能讀寫） |
| `HARNESS_SANDBOX_ALLOW_NETWORK` | 設成 `1` 才允許 `sandbox.network: true` |

不需要沙盒時，把 `docker-compose.yml` 裡的 `sandbox-runner` 服務與 `harness` 的 `HARNESS_SANDBOX_RUNNER` 一起刪掉（自動建立的助手就不會開啟沙盒）。檢查沙盒是否正常：`docker compose exec harness pyharness sandbox -p /assistant`。

## 安全上要知道的事

::: warning
- **`sandbox-runner` 掛載主機的 Docker socket**，平台容器沒有（見[沙盒服務](#沙盒服務)）。沙盒服務本身等於擁有主機的 root 權限，請放在專用的機器或虛擬機上，也不要把 `sandbox` 網路接到其他服務。
- **金鑰只給平台自己用**：agent 執行的指令、stdio MCP 伺服器拿到的環境變數會拿掉名稱像金鑰的變數（含 `KEY`、`SECRET`、`TOKEN`、`PASSWORD` 等字）與網頁上填的金鑰；沙盒容器裡完全沒有。
- **admin 自動產生的密碼存在 volume 的 `.harness/secrets/web-password`**，不會印在 log 裡；能執行 `docker compose exec` 的人就讀得到，請在第一次登入後改掉。
- **這個設定是 http，沒有加密。** 只在內網或 VPN 裡使用；要從網際網路連線，請在前面加上 HTTPS 的反向代理（見[部署到伺服器](/advanced/server)），並在 `.env` 用 `HARNESS_TRUSTED_PROXIES` 寫上反向代理連進容器的位址（例如 `172.16.0.0/12`），登入限制才會依使用者真正的 IP 計算、cookie 才會加上 Secure。
- 每個人的對話與「我的檔案」分開，共用資料夾所有能使用的人都拿得到；成員與管理者的差別見[部署到伺服器](/advanced/server#安全上要知道的事)。
:::

## 不用 Docker

[安裝 Python 版](/guide/install#python-版)後，在一個空的資料夾執行 `pyharness web`，同樣會自動建立助手、在網頁上填金鑰（見[網頁版](/guide/web)）。
