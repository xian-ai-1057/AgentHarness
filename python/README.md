# Agent Harness（Python 版）

Agent Harness 的 Python 實作：完全開源、不綁定模型供應商的 agent harness。
為誰而做見[說明文件](https://agent-harness-docs-ten.vercel.app/)。

和根目錄的 TypeScript 版使用**同一種專案格式**（同一份 `harness.yaml` 與
`agents/*.md`）。兩個版本的比較與選擇方式見
[說明文件的「兩個版本的比較」](https://agent-harness-docs-ten.vercel.app/reference/versions)。

Python 版的特點：

- **工具就是普通的 Python 函式。** 在函式上加 `@harness.tool` 就完成，
  不需要另外的工具伺服器，也可以直接包裝現有的程式碼。
- **可以嵌進 Python 服務。** FastAPI、Streamlit、Flask 裡直接
  `import harness`。
- **模型透過 litellm 連接**，Claude、OpenAI、Gemini、Hermes、Ollama 上
  的本地模型都能用。
- **多個 agent 可以協作。** 把工作交給 subagent，或把整段對話轉交
  （handoff）給另一個 agent。
- **正式上線的 agent 常用的能力**：[知識庫（RAG）](#知識庫rag)、
  [Skills](#skills)、[長期記憶](#長期記憶)、[訊息防護](#訊息防護)。
- **agent 可以查業務物件，不用從文件裡拼湊**：[Ontology](#ontology業務物件)
  用 YAML 定義合約、案件這些物件與關係，資料不經過 LLM 綁進來；寫入只能
  透過每次都要核准、有紀錄的動作。
- **長時間的對話不會塞爆上下文**：[對話壓縮](#對話壓縮)。
- **agent 可以自己寫程式解析文件、分析資料**，程式在隔離的 Docker 容器
  裡執行：[在沙盒裡執行程式](#在沙盒裡執行程式)。可以
  [架在伺服器上](#部署到伺服器)給大家用瀏覽器使用。
- **參考 Claude Code 與 Codex 的[內建工具](#內建工具)與
  [內建 skills](#內建-skills)**：讀取、搜尋與修改檔案、執行指令、追蹤
  計畫、讀取網頁，以及 code-review、debugging 等現成的 skill；處理
  Excel、Word、PowerPoint、PDF 的 skills 改寫自 Anthropic 官方。
- **可以連接現成的 MCP 伺服器**，和 TypeScript 版用同一份設定：
  [連接 MCP 伺服器](#連接-mcp-伺服器)。
- **部署後就能用**：`docker compose up -d` 啟動後，在網頁上貼上模型的
  金鑰就可以開始，不需要寫設定檔：[快速部署](#快速部署docker)。

## 快速部署（Docker）

只想架起來給自己或團隊用、不想寫設定時用這個方式。需要一台裝好
[Docker](https://docs.docker.com/engine/install/)（Docker 26、Compose 2.24
以上）的電腦。

```bash
git clone https://github.com/xian-ai-1057/AgentHarness.git
cd AgentHarness
docker compose up -d             # 第一次會建置映像檔，需要幾分鐘
docker compose exec harness cat /assistant/.harness/secrets/web-password  # 管理者 admin 自動產生的密碼
```

接著：

1. 用瀏覽器打開 `http://<這台電腦的位址>:4321`，用帳號 `admin` 登入（密碼
   用上面的 `cat` 指令查看，不會印在 log 裡），再從帳號選單打開「管理平台 → 成員」幫其他人建立帳號。
2. 第一次會看到「還沒有連接模型」：按「前往管理平台」，選供應商、貼上金鑰，
   按「測試連線並儲存」。
3. 開始對話。可以直接上傳 Excel、PDF、CSV 請它分析。

這樣啟動時，以下的事都自動完成，不需要設定：

| 項目 | 自動的做法 | 想自己指定時 |
|---|---|---|
| 專案 | 建立一個通用助手：可以讀寫檔案、列計畫、讀取網頁、記住交代的事、寫程式分析上傳的檔案 | 修改 volume 裡的 `harness.yaml`、`agents/main.md`、`AGENTS.md` |
| 管理者密碼 | 第一次啟動時建立帳號 `admin` 並產生密碼，之後每次啟動都會顯示（admin 改過密碼後就不顯示） | `.env` 的 `HARNESS_WEB_PASSWORD`（只在建立 admin 時使用） |
| 模型與金鑰 | 在網頁上填寫（見[在網頁上連接模型](#在網頁上連接模型)） | `.env` 的 `ANTHROPIC_API_KEY` 等 |
| 沙盒 | 一併建置裝好 pandas、matplotlib、LibreOffice（Word、PowerPoint 預覽），以及 Office 文件與 PDF skills 需要的 Node.js、pandoc、qpdf、OCR 等工具的映像檔 | 修改 `docker/sandbox.Dockerfile` |
| 埠號 | 4321 | `.env` 的 `HARNESS_PORT` |

要調整時，把 `.env.example` 複製成 `.env` 再修改，然後重新執行
`docker compose up -d`。

**公司網路要透過 proxy 才能連外**時，在 `.env` 寫上 proxy：

```bash
HTTP_PROXY=http://proxy.example.com:3128
HTTPS_PROXY=http://proxy.example.com:3128
NO_PROXY=localhost,127.0.0.1,.example.internal   # 不經過 proxy 的位址
```

建置映像檔（pip、apt）與執行時（呼叫模型、讀取網頁）都會使用，容器裡
大小寫兩種環境變數（`HTTP_PROXY`、`http_proxy`…）都會設定。proxy 不會
寫進映像檔。執行 `docker compose` 的終端機已經設定這些環境變數時，不寫
`.env` 也會沿用。內網的模型端點（例如自架的 LiteLLM Proxy）記得放進
`NO_PROXY`。

**資料放在哪裡。** 專案、對話紀錄、上傳的檔案、記憶與金鑰都在名為
`harness-data` 的 Docker volume 裡，`docker compose down` 與重新建置都
不會刪除它（`docker compose down -v` 才會）。要看或修改裡面的檔案：

```bash
docker compose exec harness ls /assistant
docker compose restart harness   # 改了 harness.yaml 或 agent 之後重新載入
```

更新版本：`git pull && docker compose up -d --build`，不需要先備份或事後
匯入資料。新版第一次啟動時會先把資料庫與設定檔自動快照到 volume 裡的
`.harness/backups/`（只留最近 3 份），再自動升級資料庫。更新後有問題時：

```bash
docker compose run --rm harness pyharness data list -p /assistant
docker compose stop harness
docker compose run --rm harness pyharness data restore <快照名稱> -p /assistant
docker compose up -d
```

快照和資料在同一個 volume，搬主機或 volume 損壞時仍要靠 volume 本身的
備份，見文件網站的[快速部署 → 更新版本](https://agent-harness-docs-ten.vercel.app/guide/deploy#更新版本)。

**安全上要知道的事**

- **只有沙盒服務 `sandbox-runner` 掛載主機的 Docker socket**，平台容器
  沒有：平台只能請它「在沙盒裡執行這段程式」，映像檔、使用者、資源上限
  與能掛載的位置由服務決定，網路一律關閉（見 `pyharness sandbox-runner`
  與文件網站的「快速部署 → 沙盒服務」）。沙盒服務本身等於擁有主機的 root
  權限，請放在專用的機器或虛擬機上。主機裝了 gVisor 時，在 `.env` 寫
  `HARNESS_SANDBOX_RUNTIME=runsc`。不需要分析檔案時，把 `sandbox-runner`
  服務與 `HARNESS_SANDBOX_RUNNER` 一起刪掉（自動建立的助手就不會開啟
  沙盒）。
- **金鑰只給平台自己用**：agent 執行的指令與 stdio MCP 伺服器拿到的環境
  變數會拿掉名稱像金鑰的變數（含 `KEY`、`SECRET`、`TOKEN`、`PASSWORD`
  等字）與網頁上填的金鑰。
- **admin 自動產生的密碼存在 volume 的 `.harness/secrets/web-password`**，
  不會印在 log 裡；能執行 `docker compose exec` 的人就讀得到，第一次登入後
  請在帳號選單改掉。
- **這個設定是 http，沒有加密。** 只在內網或 VPN 裡使用；要從網際網路
  連線，請在前面加上 HTTPS 的反向代理（見
  [部署到伺服器](#部署到伺服器)的 nginx 設定）。
- 其他注意事項（成員與管理者的差別、共用資料夾）見
  [部署到伺服器](#部署到伺服器)最後的說明。

不用 Docker 也可以：安裝後在一個空的資料夾執行 `pyharness web`，同樣會
自動建立助手、在網頁上填金鑰（見[網頁版](#網頁版)）。

## 安裝

需要 Python 3.11 以上。

```bash
pip install "git+https://github.com/xian-ai-1057/AgentHarness.git#subdirectory=python"
```

要連接 MCP 伺服器的話，另外安裝 MCP 套件：`pip install "mcp>=2"`。

開發這個框架本身：

```bash
git clone https://github.com/xian-ai-1057/AgentHarness.git
cd AgentHarness/python
pip install -e ".[dev]"
pytest
```

要送 PR 的話，請先看根目錄的 [CONTRIBUTING.md](../CONTRIBUTING.md)。

指令名稱是 `pyharness`（TypeScript 版是 `harness`，兩者可以同時安裝）。
也可以用 `python -m harness` 執行。

## 快速開始

```bash
pyharness new my_bot        # 建立專案範本
cd my_bot

export ANTHROPIC_API_KEY=...                      # 你所用模型的金鑰
export HARNESS_MODEL=anthropic/claude-opus-5-5    # litellm 的模型名稱

pyharness chat              # 開始聊天
```

想先看完整的例子，可以跑 `examples/report_bot`：它把一個銷售報告程式
包成三個工具，示範怎麼為現有的程式碼加上 agent。

```bash
cd examples/report_bot
pyharness chat
你> 十月賣得怎麼樣？幫我出一份報告
```

## 專案格式

```
my_bot/
├── harness.yaml      名稱、模型、預設 agent、權限、MCP 伺服器、記憶、防護
├── AGENTS.md         專案共用的背景知識，接在每個 agent 的指示後面
├── agents/
│   └── main.md       一個檔案一個 agent
├── tools/
│   └── report.py     用 @harness.tool 包裝的函式
├── skills/           需要時才載入的能力單元（可省略）
│   └── refund/
│       └── SKILL.md
├── knowledge/        知識庫文件（可省略）
├── ontology/         業務物件的定義檔與資料綁定（可省略）
├── workspace/        沙盒掛載的資料夾：要分析的檔案與產生的結果（可省略）
└── .harness/         對話紀錄、記憶、索引快取（自動產生，不用進版控）
```

`harness.yaml`：

```yaml
name: my_bot
defaultAgent: main
model: anthropic/claude-opus-5-5     # 可省略，改用 HARNESS_MODEL

permissions:
  mode: ask
```

`agents/main.md` 的開頭是設定，內文就是給模型的指示：

```markdown
---
name: main
description: 回答銷售問題並產生銷售報告
tools:
  - report        # tools/report.py 裡所有的工具
  - files         # 內建的檔案工具
---
你是銷售報告助手。需要數字時一定要呼叫工具取得，不要自己估算。
```

`tools` 可以寫 toolset 名稱（`tools/` 底下的檔名、`mcpServers` 的
伺服器名稱，或[內建的](#內建工具) `files`、`shell`、`plan`、`web`）或
單一工具名稱。整個欄位不寫的話，agent 可以使用專案裡所有的工具（不含
內建工具）。

專案根目錄會自動加入 Python 的搜尋路徑，所以 `tools/` 裡的檔案可以
直接 import 專案裡的其他套件。

## 寫工具

在函式上加 `@harness.tool` 就完成了。給模型看的參數格式來自型別註解，
工具與參數的說明來自 docstring。

```python
import harness
from my_project import reports  # 要公開給 agent 的程式碼


@harness.tool
def build_report(month: str, detailed: bool = False) -> str:
    """產生某個月份的銷售報告。

    Args:
        month: 月份，格式為 YYYY-MM。
        detailed: 是否包含每筆交易的明細。
    """
    if not reports.has_data(month):
        raise harness.ToolError(f"{month} 沒有資料，請先用 list_months 確認")
    return reports.build(month, detailed)
```

幾個重點：

- **docstring 就是給模型的使用說明。** 模型靠它決定什麼時候呼叫、參數
  怎麼填，寫得越具體越好。
- **回傳值**可以是字串、dict、list 或 pydantic 模型，框架會自動轉成
  文字給模型。
- **出錯就直接 `raise`。** 錯誤訊息會送回給模型，它會自己修正參數或
  換個做法，對話不會中斷。用 `harness.ToolError` 時模型只會看到你寫的
  訊息；其他例外會加上類別名稱（例如 `ValueError: ...`）。
- 同步與 `async` 函式都支援。多個工具被同時呼叫時會平行執行。
- 加上 `@harness.tool` 之後，函式仍然可以像原本一樣直接呼叫。

既有函式的簽名和 docstring 已經夠清楚時，可以不寫包裝函式：

```python
build_report = harness.tool(reports.build_report)
```

### 需要使用者同意的工具

會寄信、寫檔、改資料的工具，加上 `needs_approval=True`，執行前會先問
使用者：

```python
@harness.tool(needs_approval=True)
def send_report(to: str, month: str) -> str:
    """把報告寄給指定的收件人。"""
    ...
```

也可以不改程式，在 `harness.yaml` 用名稱樣式指定：

```yaml
permissions:
  ask: ["send_*", "delete_*"]
```

### 取得執行環境

工具需要目前的使用者、資料庫連線這類資訊時，加一個型別為
`harness.RunContext` 的參數。這個參數由框架填入，模型看不到：

```python
@harness.tool
def my_orders(context: harness.RunContext) -> list[dict]:
    """列出目前使用者的訂單。"""
    return context.deps["db"].orders_of(context.deps["user_id"])
```

`context.deps` 就是呼叫 `harness.run(..., deps=...)` 時傳進來的物件。
使用者身分應該從這裡取得，不要做成工具的參數，否則模型可以填別人的
ID。

## 內建工具

不用寫任何程式就能給 agent 的工具，設計參考 Claude Code 與 Codex，和
TypeScript 版的名稱、參數與輸出都相同。內建工具**要在 agent 的 `tools`
明確列出**才會啟用；專案裡有同名的 toolset（例如 `tools/web.py` 或名為
`web` 的 MCP 伺服器）時以專案的為準。

| toolset | 工具 | 用途 | 需要同意 |
|---|---|---|---|
| `files` | `read_file` | 讀取文字檔；可用 `offset`、`limit` 只讀其中幾行。PDF、Word（.docx）、PowerPoint（.pptx）、Excel（.xlsx）直接取出文字，不需要沙盒 | |
| | `list_dir` | 列出資料夾內容 | |
| | `find_files` | 用 glob 樣式找檔案，例如 `*.py`、`src/**/*.ts` | |
| | `search_files` | 用正規表示式搜尋檔案內容，回傳「路徑:行號: 內容」 | |
| | `write_file` | 寫入整個檔案 | ✓ |
| | `edit_file` | 把一段原文精準換成新文字，不必重寫整個檔案 | ✓ |
| `shell` | `run_command` | 在專案資料夾執行指令（測試、建置、git…），回傳結束代碼與輸出 | ✓ |
| `plan` | `update_plan` | 列出多步驟工作的計畫並更新每一步的狀態 | |
| `web` | `web_search` | 用關鍵字搜尋網路，回傳標題、網址與摘要（見[網頁搜尋](#網頁搜尋)） | |
| | `web_fetch` | 讀取網址，HTML 轉成保留標題、清單與連結的純文字 | ✓ |

```markdown
---
name: dev
description: 幫忙修改程式、跑測試
tools: [files, shell, plan]
skills: [code-review, debugging]
---
修改前先讀檔；改完一定要跑測試確認。
```

- 所有路徑都限制在專案資料夾裡；搜尋會略過 `.git`、`node_modules`、
  `.harness`、`.venv` 等資料夾，也不跟著符號連結走。
- `edit_file` 要求原文只出現一次（或設定 `replace_all`），並保留檔案
  原本的換行字元。
- `run_command` 沒有標準輸入、有逾時（預設 120 秒，最多 600 秒），
  逾時或使用者中斷時會連同子行程一起終止。
  它直接在這台電腦上執行；要讓 agent 執行自己寫的程式、又需要隔離時，
  改用 [`sandbox`](#在沙盒裡執行程式)（在 Docker 容器裡執行）。
- `update_plan` 不存任何狀態：最新一次呼叫的參數就是目前的計畫。
- `web_fetch` 會把網址送到外部，所以預設需要同意；信任的話加上
  `permissions.allow: [web_fetch]`。它會使用 `HTTPS_PROXY` 等代理設定。
- `read_file` 讀 PDF、.docx、.pptx、.xlsx 時用和知識庫相同的解析器，PDF
  依頁、PowerPoint 依投影片、Excel 依工作表分段；掃描的 PDF 沒有文字層會
  提醒要先 OCR，舊格式的 .doc、.xls、.ppt 請先另存成新格式，單檔最大
  50 MB。要修改或產生這些檔案時改用內建的 xlsx、docx、pptx、pdf skills。

### 網頁搜尋

`web_search` 只送出搜尋字詞，不需要同意；agent 先搜尋，再用 `web_fetch`
讀需要的網頁。搜尋服務用環境變數選：

| 環境變數 | 說明 |
|---|---|
| `HARNESS_WEB_SEARCH` | `duckduckgo`（預設，不需要金鑰）、`searxng`、`brave`、`tavily`，或 `off` 關閉 |
| `SEARXNG_URL` | 自架 SearXNG 的網址（要開啟 JSON 格式） |
| `BRAVE_API_KEY` | Brave Search API 的金鑰 |
| `TAVILY_API_KEY` | Tavily 的金鑰 |
| `HARNESS_WEB_SEARCH_REGION` | DuckDuckGo 的地區，預設 `wt-wt`，例如 `tw-tzh` |

沒有設定 `HARNESS_WEB_SEARCH` 時，有 `TAVILY_API_KEY`、`BRAVE_API_KEY`、
`SEARXNG_URL` 就依序用它們，否則用 DuckDuckGo。DuckDuckGo 沒有正式 API、
常會擋下伺服器的請求（被擋時先改用精簡版再試），只適合試用；正式部署
請設定 SearXNG、Brave 或 Tavily。MCP 伺服器（例如 LiteLLM
的 webiq）提供同名的 `web_search` 時，內建的會讓位；不能直接連外的環境請
用 MCP 搜尋並設定 `HARNESS_WEB_SEARCH=off`。

在程式裡使用：

```python
from harness import builtin

agent = harness.Agent(
    name="dev",
    instructions="...",
    tools=[*builtin.TOOLSETS["files"], *builtin.TOOLSETS["shell"]],
)
```

## 接入外部 Agent

Python Web 可由部署人員提供核可清單，再由管理者選擇要掛載的 Agent。沿用 MCP Streamable HTTP、群組、資料分級與單次核准。對方只需提供一個接受 `text: string` 並回覆文字的 MCP 工具。已有 Agent 可直接改寫[範例](examples/agent_mcp.py)的 `answer(text)`，保留 MCP SDK 的連線和工具註冊。

### 本機練習

先安裝專案的 MCP 選配套件、設定好兩邊可用的測試模型，並準備一個使用合成資料的獨立 Web 專案。在該專案的 `harness.yaml` 啟用 `dataClassification: true`。從本目錄執行下列指令，測試金鑰只留在本次 shell，預設試算服務綁定 127.0.0.1。

```bash
(
  export MCP_CALC_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
  python examples/agent_mcp.py &
  demo_pid=$!
  trap 'kill "$demo_pid" 2>/dev/null || true' EXIT
  HARNESS_EXTERNAL_AGENTS="$PWD/examples/external-agents.yaml" pyharness web -p /path/to/test-project
)
```

1. 管理者在「管理平台 → MCP 工具 → 掛載 calculator」測試連線，選擇要使用的專案 Agent 後掛載。預設不加到任何專案 Agent。自建 Agent 可自行選取工具組。**先檢查群組授權**，各群組取聯集，「所有人」無限制時所有成員都能選用。
2. 在可用的 Agent 開新對話，輸入「請呼叫 ask_calculator，僅傳送 327 + 456，收到工具結果後只回覆數字」。確認核准卡上的傳送對象、等級及完整文字。每次只能允許這一次或拒絕。可從稽核紀錄核對核准決定與傳送前的登記。
3. 範例將外部結果標成 internal，外部服務只接受最高 public。首次成功後同一對話再次傳送應被拒絕。測試撤權可另開新對話，在等待核准期間停用該服務，核准後應無法傳送。

### 部署與限制

- [核可清單](examples/external-agents.yaml) 由部署端管理並以唯讀方式掛載在使用者工作區外。`HARNESS_EXTERNAL_AGENTS` 是 YAML 檔案路徑，變更後需重啟。未設定時沿用一般 Web MCP 管理。設定為含 `{}` 的檔案可禁止所有網頁掛載。啟用時既有一般掛載無法連線，需移除再依清單加入。移除環境變數後，已存的受管項目不會自動改成一般掛載。部署端在 `harness.yaml` 設定的靜態 MCP、程式碼及其他網路工具須另行控管。
- 每項固定一個名稱、完整 HTTPS URL（本機可用 HTTP）、工具、說明、`maxLevel`、`resultLevel`。金鑰由 `tokenEnv` 指定的 `MCP_*_TOKEN` 環境變數注入，Web 不接受自訂標頭，不轉送個人登入身分。不得在 URL 放入憑證。請使用專用服務帳號並另設網路出口限制。範例只在工具呼叫驗證金鑰，正式服務須在入口驗證所有 MCP 請求。
- 模型只可提出 1 至 4000 字的 text。系統不自動附上歷史或檔案，但模型仍可能在文字內引用它們。分級依已標記資料來源累積，**未分級文字需由人確認**。應用 API 無互動核准人，不能透過此功能自動轉送。核准與派送稽核不記錄文字，對話歷史仍包含工具參數及回覆。
- 每條連線預設最多 5 個並行呼叫，滿載時拒絕、不排隊。可設 `maxConcurrent` 及 `timeoutSeconds`。停止或逾時會取消本機等待，遠端是否中止由對方實作決定。已執行的副作用可能無法撤回。傳送前登記不代表對方成功，請勿根據此紀錄自動重送。範例適用於無副作用的試算。

## 連接 MCP 伺服器

除了直接 import 的工具，agent 也可以使用現成的
[MCP](https://modelcontextprotocol.io/) 伺服器提供的工具，例如其他語言寫的
服務、第三方提供的工具伺服器。設定方式與 TypeScript 版相同，需要先安裝
MCP 套件：

```bash
pip install "mcp>=2"
```

`harness.yaml`：

```yaml
mcpServers:
  github:                   # 伺服器名稱，也是這組工具的 toolset 名稱
    command: npx            # 本機程式，透過 stdio 溝通
    args: ["-y", "@modelcontextprotocol/server-github"]
    env: {LOG_LEVEL: info}  # 選用，加在目前的環境變數之上
    timeoutSeconds: 120     # 選用，單次工具呼叫最多等幾秒，預設 300
  search:
    url: https://example.com/mcp           # 遠端伺服器（Streamable HTTP）
    headers:                               # 選用，附帶的 HTTP 標頭
      Authorization: Bearer ${SEARCH_API_KEY}
  webiq:                                   # 透過 LiteLLM Proxy 的網頁搜尋
    url: ${LITELLM_PROXY_URL}/webiq/mcp
    headers:
      x-litellm-api-key: Bearer ${LITELLM_API_KEY}
    forwardUser: true                      # 選用，附上網頁版使用者的身分標頭
```

`forwardUser`：網頁版要登入時，工具呼叫附上使用者的
`x-litellm-end-user-id` 與 `x-litellm-trace-id`。網址和 `HARNESS_BASE_URL`
同一台時預設開啟，其他伺服器預設不送（見
[模型中台](https://agent-harness-docs-ten.vercel.app/guide/web#模型中台)）。

`args`、`env`、`url`、`headers` 裡的 `${環境變數名稱}` 會在載入時換成
環境變數的值（`${NAME:-預設值}` 可以給預設值），金鑰不必寫進
`harness.yaml`。LiteLLM Proxy 的設定與 Docker 部署的步驟見
[文件](https://agent-harness-docs-ten.vercel.app/guide/mcp#litellm-proxy)。

網頁版的管理者也可以不改 `harness.yaml`，直接在「管理平台 → MCP 工具」
掛載遠端伺服器（金鑰存在 `.harness/secrets/`，連不上不影響網站，見
[在管理平台掛載](https://agent-harness-docs-ten.vercel.app/guide/mcp#管理平台掛載)）。

從 Claude Code、Cursor 等工具複製過來的設定可以直接用，裡面的 `type`
（`stdio`、`http`）會被接受；舊的 `sse` 傳輸不支援，請改用伺服器的
Streamable HTTP 端點（通常是 `/mcp`）。

agent 用伺服器名稱引用整組工具，也可以只列出其中幾個工具的名稱：

```markdown
---
name: main
tools: [report, github]
---
```

- **載入專案時就會啟動並連上所有伺服器**，連線在整個專案使用期間共用。
  伺服器無法啟動時，錯誤訊息會附上它輸出到 stderr 的最後一段。
  伺服器平常的 log 不會印到聊天畫面，設定環境變數 `HARNESS_DEBUG=1`
  才會顯示。
- **本機伺服器在專案根目錄執行**，並繼承目前的環境變數，但名稱像金鑰
  的變數（含 `KEY`、`SECRET`、`TOKEN`、`PASSWORD` 等字）會拿掉；伺服器
  需要的金鑰在 `env` 用 `${NAME}` 從環境變數帶入，例如
  `env: {DB_PASSWORD: "${DB_PASSWORD}"}`，不必把值寫進 `harness.yaml`。
- 伺服器標記為破壞性操作（`destructiveHint`）的工具，執行前會先問使用者；
  其他工具一樣可以用 `permissions.ask` 規則指定。
- 不同伺服器（或與 `tools/` 裡的工具）有同名的工具時，載入會失敗。
- **`tools/` 裡有與伺服器同名的 Python 檔時，Python 版直接載入那個檔案，
  不啟動伺服器。** 這是同一個專案同時給兩個版本使用時的寫法：
  `examples/report_bot` 的 `report` 伺服器是給 TypeScript 版用的，Python
  版改用 `tools/report.py`，所以執行它不需要安裝 MCP 套件。被
  `mcpServers` 當成伺服器執行的 `tools/*.py` 不會被當成工具模組載入。

用完專案要關閉伺服器。命令列會自動處理；在程式裡使用時，呼叫
`project.close()` 或用 `with`：

```python
with harness.load_project(".") as project:
    result = harness.run_sync(project.agents["main"], "幫我查一下")
```

不使用專案資料夾時，用 `harness.connect_mcp_server` 自己建立連線：

```python
with harness.connect_mcp_server(
    "github", command="npx", args=["-y", "@modelcontextprotocol/server-github"]
) as github:
    agent = harness.Agent(
        name="bot",
        instructions="你是開發助手。",
        tools=[build_report, *github.tools],
    )
    result = harness.run_sync(agent, "列出我最近的 PR")
```

連線在自己的背景執行緒裡維持，不屬於任何一個事件迴圈，所以可以在
FastAPI、Streamlit 這類服務裡建立一次，給之後每個請求共用。

## 在 Python 裡使用

不需要專案資料夾也能用：

```python
import harness

agent = harness.Agent(
    name="report_bot",
    instructions="你是銷售報告助手。",
    tools=[build_report],
    model="anthropic/claude-opus-5-5",
)

result = harness.run_sync(agent, "給我十月的報告")
print(result.output)
```

延續對話：把同一個 `Session` 傳進去。

```python
from harness import sessions

session = sessions.create("data/sessions")  # 會存成 JSONL 檔
await harness.run(agent, "給我十月的報告", session=session)
await harness.run(agent, "跟九月比呢？", session=session)

# 之後（例如下一個 HTTP 請求）再接回來
session = sessions.load("data/sessions", session.id)
```

串流輸出（接到聊天介面時使用）：

```python
async for event in harness.run_stream(agent, "給我十月的報告"):
    if event.type == "text_delta":
        print(event.data["text"], end="")
    elif event.type == "tool_call":
        print(f"\n[呼叫 {event.data['call'].name}]")
```

事件種類：`text_delta`、`message`、`tool_call`、`tool_result`、
`handoff`、`subagent`、`run_end`（另有對話壓縮的 `compaction`、
`compaction_failed`）。`subagent` 是 subagent 內部的進度，見
[看到 subagent 的進度](#看到-subagent-的進度)。

### 嵌進既有的網頁服務

```python
import harness
from harness import sessions

project = harness.load_project(".")
agent = project.agents["main"]


async def handle_chat(user_id: str, session_id: str | None, text: str):
    if session_id:
        session = sessions.load(project.sessions_dir, session_id)
    else:
        session = sessions.create(project.sessions_dir)
    async for event in harness.run_stream(
        agent,
        text,
        session=session,
        deps={"user_id": user_id, "db": get_db()},
        permissions=harness.Permissions(mode="dontAsk"),
        hooks=project.hooks,  # harness.yaml 的 guardrails
        memory=harness.MemoryStore(f"data/memory/{user_id}.json"),
    ):
        if event.type == "text_delta":
            yield event.data["text"]
```

網頁服務沒辦法在終端機詢問使用者，所以這裡用 `dontAsk`：需要同意的
工具會被拒絕。要讓網頁使用者可以按「同意」，就提供自己的
`Permissions(approver=...)`，在裡面等待前端的回應。

`hooks` 與 `memory` 不需要時可以省略。專案有設定 `mcpServers` 時，
服務關閉前呼叫 `project.close()` 結束伺服器。記憶屬於使用者，所以每個使用者
用自己的檔案（見[長期記憶](#長期記憶)）。

## 多個 agent 協作

一個 agent 可以找其他 agent 幫忙。有兩種方式，差別在於對話歸誰：

| | Subagent | Handoff |
|---|---|---|
| 做什麼 | 把一件工作交出去，拿回結果 | 把整段對話交出去 |
| 對方看得到目前的對話嗎 | 看不到，只收到交辦的內容 | 看得到全部 |
| 誰回答使用者 | 原本的 agent | 接手的 agent |
| 使用者的下一則訊息 | 仍由原本的 agent 處理 | 由接手的 agent 處理 |
| 適合 | 查資料、讀長文件這類會佔用大量 context 的工作 | 不同職責的窗口，例如總機轉給帳務 |

在 agent 檔案的開頭列出對方的名稱（`agents/` 底下其他 agent 的 `name`）：

```markdown
---
name: billing
description: 處理帳單與退款
subagents: [researcher]     # 可以把工作交給 researcher
handoffs: [main]            # 可以把對話轉交回 main
---
你是帳務專員。需要查訂單時交給 researcher。
```

或在 Python 裡設定：

```python
researcher = harness.Agent(
    name="researcher",
    description="查詢訂單資料",
    instructions="你是研究員。",
    tools=[find_order],
)
billing = harness.Agent(
    name="billing",
    description="處理帳單與退款",
    instructions="你是帳務專員。需要查訂單時交給 researcher。",
    subagents=[researcher],
)
front = harness.Agent(
    name="front",
    instructions="你是總機。帳單與退款的問題轉交給 billing。",
    handoffs=[billing],
)
billing.handoffs.append(front)  # 讓帳務可以把對話交回總機

session = sessions.create("data/sessions")
result = await harness.run(front, "我要退訂單 123", session=session)
print(result.agent_name)  # billing

# 下一則訊息仍然傳入 front，會自動由 billing 接續
result = await harness.run(front, "謝謝", session=session)
```

共同的規則：

- **`description` 很重要。** 模型靠對方的 `description` 決定要不要找它，
  沒寫的話模型只看得到名稱。
- 兩者都是以工具的形式提供給模型，名稱分別是 `ask_<名稱>` 與
  `transfer_to_<名稱>`，所以權限規則與 hooks 都管得到。例如轉交前先問
  使用者：`permissions.ask: ["transfer_to_*"]`。
- 名稱裡不是英數、底線、連字號的字元（例如中文）會換成底線，所以
  agent 名稱建議用英文。

Subagent 的細節：

- 使用它自己的指示、工具、模型與 `max_turns`；hooks、權限設定與 `deps`
  沿用上一層的。
- 它的 token 用量會算進 `RunResult.usage`。
- 它的對話不會存檔，主 agent 的對話紀錄裡只有交辦內容與它的最後回覆。
- `run_start` / `run_end` 這兩個 hook 不會為 subagent 觸發（它屬於一次
  工具呼叫）；它內部的工具呼叫照常觸發 `pre_tool_use` / `post_tool_use`，
  `context.agent_name` 是 subagent 的名稱。
- subagent 可以再有自己的 subagent，最多 3 層。
- 它在輪數上限內沒做完時，主 agent 會收到錯誤說明與它最後的回覆。

### 看到 subagent 的進度

subagent 工作時，它自己的每個事件（呼叫工具、拿到結果、逐字輸出的
文字等）都會包成 `subagent` 事件，在它還在做的時候就送出，不用等它做完：

```python
async for event in harness.run_stream(main, "十月賣得如何？"):
    if event.type == "subagent":
        inner = event.data["event"]  # subagent 原本的事件
        if inner.type == "tool_call":
            print(f"  {event.data['agent']} 呼叫 {inner.data['call'].name}")
```

| 欄位 | 內容 |
|---|---|
| `agent` | 產生這個事件的 subagent |
| `path` | 由外到內經過的 agent，例如 `["researcher", "helper"]`（subagent 再交給 subagent 時） |
| `call_id` | 最上層那次 `ask_<名稱>` 工具呼叫的 id，可以用來把進度放在對應的 `tool_call` 底下 |
| `event` | subagent 原本的事件（`text_delta`、`tool_call`、`tool_result`、`message`、`run_end` 等） |

同一輪同時交給好幾個 subagent 時，用 `call_id` 區分各自的進度。命令列
與網頁版會把 subagent 呼叫的工具顯示在交辦的步驟底下。

Handoff 的細節：

- **每次都傳入同一個起始 agent 即可。** 目前由誰負責是從對話紀錄推算
  的，所以延續 session 時會自動由接手的 agent 繼續。
- `RunResult.agent_name` 是結束時負責對話的 agent；串流時會收到
  `handoff` 事件（`{"from": ..., "to": ...}`）。
- 要讓對方能把對話交回來，在對方的 `handoffs` 也列出原本的 agent。
- 一輪裡只有第一次轉交會生效。
- 命令列的 `-m` 會套用到專案裡所有的 agent。

## 知識庫（RAG）

讓 agent 從文件裡找答案並附上出處。把文件放進 `knowledge/` 資料夾，
再在 agent 設定 `knowledge: true`：

```
knowledge/
├── hr/
│   └── leave.md
├── product.md
└── manual.pdf        需要 pypdf（安裝時加上 [pdf]，見下方）
```

```markdown
---
name: faq
knowledge: true       # 這個 agent 可以用 search_knowledge 搜尋知識庫
---
你是公司的 FAQ 助手。回答前先搜尋知識庫，並註明出處。
```

agent 會得到 `search_knowledge` 工具，搜尋結果附上來源檔案與所在標題
（PDF 則是頁碼），例如 `[1] 來源：hr/leave.md › 請假規定 › 特休`。

文件多了以後，可以依主題或部門分成好幾個知識庫（`harness.yaml` 的
`knowledgeBases`），各自有資料夾、檢索設定與維護者；agent 寫
`knowledge: [hr, it]` 就同時搜尋兩個，結果合併排序並標出知識庫名稱。
網頁版可以在「管理平台 → 知識庫」新增知識庫、上傳文件與試搜尋，
群組決定成員能搜尋哪些知識庫（見
[說明文件的「分成好幾個知識庫」](https://agent-harness-docs-ten.vercel.app/advanced/knowledge#分成好幾個知識庫)）。
每個人也可以在側欄「知識庫」看到可以用的知識庫，並建立只有自己能用的
個人知識庫、上傳自己的文件（數量與容量上限在 `harness.yaml` 的
`personalKnowledge` 設定，見
[說明文件的「我的知識庫」](https://agent-harness-docs-ten.vercel.app/guide/web#我的知識庫)）。

放法規、內規的知識庫可以設定 `chunking: regulation`，依「第 N 條」或
「一、二、」一條一片，出處標到第幾條（見
[依條文切片](https://agent-harness-docs-ten.vercel.app/advanced/knowledge#依條文切片)）。
網頁版回覆裡的 `[1]` 可以點，在右側打開原文（PDF 跳到那一頁）；對不到
搜尋結果的編號會標成「可能不正確」。

規章改版時，可以在知識庫資料夾的 `documents.yaml` 記下每份文件的版本、
生效日、失效日與取代的舊版，搜尋只找得到今天有效的文件（`as_of` 可以查
過去的規定）；題庫回歸評測在文件或設定改動後自動檢查答不答得出來；
`dataClassification` 替知識庫與工具組分級，機密資料只交給核可的模型（見
[文件版本與生效日](https://agent-harness-docs-ten.vercel.app/advanced/knowledge#文件版本與生效日)、
[題庫回歸評測](https://agent-harness-docs-ten.vercel.app/advanced/knowledge#題庫回歸評測)、
[資料分級](https://agent-harness-docs-ten.vercel.app/advanced/classification)）。

- **檢索方式。** 有三種，用 `searchMode` 選（見[檢索方式](#檢索方式)）：
  - **關鍵字**（`keyword`）：精確比對，只看查詢的字詞有沒有出現、出現
    幾次，不需要任何模型。適合查表單編號、專有名詞。
  - **演算法**（`bm25`，沒有 embedding 模型時的預設）：BM25 演算法依字詞
    的稀有度與片段長度排序，不需要任何模型。中文也能用（以單字與相鄰
    兩字比對，不用另外斷詞）。
  - **BM25 + 語意**（`hybrid`，設定 `embeddingModel` 時的預設）：再加上
    embedding 模型的語意檢索，兩者的排名合併（hybrid search），同義詞、
    換句話說也找得到。
- **檔案改了會自動更新。** 每次搜尋前會檢查檔案有沒有變動，有就重建
  索引。embedding 存在內建的向量資料庫，沒變的片段不會重新計算（見
  [向量資料庫](#向量資料庫)）。
- **過濾不相關的結果與重新排序。** 可以設定相似度門檻，把與問題不夠
  相似的片段丟掉；也可以用 reranker 重新評估前幾名的相關度（見
  [相似度門檻與 reranker](#相似度門檻與-reranker)）。
- **切片。** 依段落切成約 `chunkSize` 字的片段，不會從段落中間切開。
- 支援 `.md`、`.txt`、`.pdf`、`.docx`、`.pptx`、`.xlsx`；其他格式會略過，
  用 `pyharness knowledge` 可以看到哪些檔案被略過。Word、PowerPoint、
  Excel 用 Python 內建的套件讀取；解析器可以替換（見
  [說明文件的「文件解析」](https://agent-harness-docs-ten.vercel.app/advanced/knowledge#文件解析)）。
  讀取 PDF 需要 pypdf：

  ```bash
  pip install "agent-harness[pdf] @ git+https://github.com/xian-ai-1057/AgentHarness.git#subdirectory=python"
  ```

`harness.yaml`（整個區塊可省略，有 `knowledge/` 資料夾就會啟用）：

```yaml
knowledge:
  path: knowledge                              # 預設
  searchMode: hybrid            # keyword、bm25 或 hybrid；省略時依有沒有 embeddingModel
  embeddingModel: openai/text-embedding-3-small  # 省略時只用 BM25
  chunkSize: 800                               # 預設
  minSimilarity: 0.3            # 選用，語意相似度門檻（需要 embeddingModel）
  reranker: cohere/rerank-v3.5  # 選用，重新排序用的模型
  rerankCandidates: 20          # 交給 reranker 的候選數，預設 20
  minRerankScore: 0.2           # 選用，rerank 分數門檻（需要 reranker）
```

`embeddingModel` 與 `reranker` 是 litellm 的模型名稱（上面的例子是直接
連供應商的寫法）。有設定 `HARNESS_BASE_URL` 時會改連那個端點，和聊天
模型一樣，名稱要寫端點上的名稱；用 LiteLLM Proxy 時就是它設定檔裡的
`model_name`（見[模型設定](#模型設定)）。reranker 走 Proxy 的
`/v1/rerank`。

### 檢索方式

`searchMode` 決定怎麼找片段：

| 值 | 網頁版的選項 | 做法 | 需要模型 |
|---|---|---|---|
| `keyword` | 關鍵字（精確比對） | 片段裡原樣出現查詢字詞（以空白分開的每一段）的排前面，再依命中幾個詞、出現幾次排序；中文只用相鄰兩字比對，單一個字不算 | 不用 |
| `bm25` | 演算法（BM25） | BM25：越少見的詞分數越高，並依片段長度調整 | 不用 |
| `hybrid` | 選一個 embedding 模型 | BM25 加上語意檢索，排名合併 | `embeddingModel` |

沒寫 `searchMode` 時，有 `embeddingModel` 就是 `hybrid`，沒有就是 `bm25`。
選了 `keyword` 或 `bm25` 時不會呼叫 embedding 模型，`minSimilarity` 也不
生效。其他知識庫沒寫時沿用 `knowledge` 區塊的 `searchMode`；自己寫了
`embeddingModel` 卻沒寫 `searchMode` 時，表示要用那個模型（`hybrid`），
不沿用預設知識庫的關鍵字或 BM25。

網頁版「管理平台 → 知識庫」的「Embedding 模型」與「Reranker」是下拉選單：
「Embedding 模型」依序是「關鍵字（精確比對）」「演算法（BM25）」、模型
連線上的 embedding 模型、「其他（自行輸入）」，其他知識庫最後還有
「沿用預設知識庫」；「Reranker」是「不重新排序」（其他知識庫是「沿用
預設知識庫」）、模型連線上的 rerank 模型與「其他（自行輸入）」。模型
清單的來源（`GET /api/knowledge/models`）：

- 連 LiteLLM Proxy 時讀它的 `/model/info`，依 `model_info.mode` 分出
  `embedding` 與 `rerank` 模型（只列這把金鑰能用的）。自架模型 LiteLLM
  不認得時，在 Proxy 設定檔的 `model_info` 寫上 `mode: embedding` 或
  `mode: rerank`，或取名時帶 embed、rerank 等字樣。
- 其他 OpenAI 相容端點（例如 vLLM）沒有 `/model/info`，改用 `/models` 的
  名稱判斷：名稱有 rerank 的是 rerank 模型；有 embed、bge、e5、gte、
  nomic 等字樣的是 embedding 模型。
- 直接連 OpenAI 時列出 text-embedding 系列；其他供應商沒有清單，選
  「其他」自行輸入。

模型網址上沒有任何 embedding 模型、查不到清單，或根本沒有模型網址（例如
直接連 Anthropic）時，「Embedding 模型」
下方會顯示提醒：只能選關鍵字或演算法，要用語意檢索得先在模型中台加上
embedding 模型。LiteLLM 標明用途時，目前設定的模型不在網址上也會提醒。

### 相似度門檻與 reranker

只靠排名的話，知識庫裡就算沒有答案，也一定會回傳「最接近」的幾段，
agent 可能拿不相關的內容硬湊答案。兩種設定可以擋掉這些結果：

- **`minSimilarity`**：語意相似度（餘弦，-1 到 1）低於門檻的片段不回傳，
  關鍵字找到的片段也一樣要過門檻。需要設定 `embeddingModel`。
- **`reranker`**：先用關鍵字與語意檢索取出前 `rerankCandidates` 名，
  再交給 rerank 模型逐段判斷與問題的相關度、重新排序，排名比單純的
  向量相似度準確。可以搭配 **`minRerankScore`** 丟掉分數太低的片段。
  litellm 支援的 rerank 服務都能用（Cohere、Voyage、Jina、Together、
  自架的 Infinity / vLLM 等），例如 `cohere/rerank-v3.5`
  （環境變數 `COHERE_API_KEY`）。

全部被擋下時，agent 收到「知識庫裡沒有找到相關的內容」，會照指示回答
找不到資料，而不是自己編造。

**門檻的合適值依模型而定**（不同 embedding 模型的相似度分布差很多），
用 `pyharness knowledge "問題"` 試搜尋，結果會列出每筆的相似度與 rerank
分數，拿相關與不相關的問題各試幾次再決定：

```
$ pyharness knowledge "特休怎麼算"
3 個檔案、12 個片段，檢索方式：BM25 + 語意（embedding），再用 reranker 重新排序
門檻：相似度 ≥ 0.3、rerank ≥ 0.2

[1] 來源：hr/leave.md › 請假規定 › 特休（相似度 0.712、rerank 0.954）
到職滿六個月給三天特休……
```

### 向量資料庫

embedding 存在內建的向量資料庫裡，不需要另外安裝或架設服務：

- 專案的向量存在 `.harness/knowledge/vectors.sqlite3`（一個 SQLite 檔案），
  以「模型名稱 + 片段內容」識別。重新啟動、檔案部分改動時，只有新的
  或改過的片段需要重新計算 embedding；刪掉的檔案，它的向量也會一併
  清掉。舊版的 `embeddings.json` 會自動搬進來。
- 搜尋在記憶體中計算，有安裝 numpy 時用它加速（一萬個片段約 0.02 秒），
  沒有的話用純 Python（幾千個片段以內也很快）：

  ```bash
  pip install numpy
  ```

要改用外部的向量資料庫（pgvector、Qdrant 等），實作
`harness.VectorStore` 的四個方法（`missing`、`add`、`retain`、`search`），
在程式裡交給知識庫：

```python
project = harness.load_project(".")
project.knowledge.vector_store = MyPgVectorStore(...)
```

一個向量資料庫只給一個知識庫使用：`retain` 會刪除這個知識庫用不到的
向量。

### 依部門限制可以搜尋的文件

文件可以標上標籤。**有標籤的文件只有被允許該標籤的 agent 搜尋得到，
沒有標籤的文件所有人都搜尋得到。** 標籤有兩種寫法：

```markdown
---
labels: [hr]
---
# 請假規定
...
```

或在知識庫資料夾的 `labels.yaml` 用路徑樣式指定（PDF、Office 檔案只能
用這種寫法）：

```yaml
"hr/*": [hr]
"finance/*.pdf": [finance]
```

限制某個 agent 只能搜尋特定標籤：

```markdown
---
name: hr_bot
knowledge:
  labels: [hr]        # 只搜尋得到 hr 與沒有標籤的文件
  topK: 5             # 每次最多回傳幾筆，預設 5
---
```

要依**登入的使用者**決定範圍（例如不同部門看到不同文件），在程式裡
設定 `label_filter`，它收到 `RunContext`，從 `deps` 取得使用者資訊：

```python
project = harness.load_project(".")
project.knowledge.label_filter = lambda context: context.deps["departments"]

await harness.run(agent, text, deps={"departments": ["hr"]})
```

agent 設定的 `labels` 與 `label_filter` 同時存在時，兩者都允許的標籤
才搜尋得到。

### 在程式裡使用

```python
kb = harness.Knowledge(
    "knowledge",
    embedding_model="openai/text-embedding-3-small",  # 可省略
    cache_dir="data/kb-cache",  # 向量資料庫的位置，省略時只存在記憶體
    min_similarity=0.3,  # 可省略
    reranker="cohere/rerank-v3.5",  # 可省略
    min_rerank_score=0.2,  # 可省略
)
kb.add_text("退貨請在七天內申請", source="FAQ#3")  # 也可以直接加文字

agent = harness.Agent(name="faq", instructions="...", tools=[kb.as_tool()])

hits = await kb.search("退貨期限")  # 也可以直接搜尋
hits[0].similarity, hits[0].rerank_score  # 沒有使用時是 None
```

用自己的 reranker（例如本機的 cross-encoder）時，傳入
`rerank_fn=async (query, documents) -> list[float]`，分數越大越相關。

## Ontology（業務物件）

知識庫讓 agent 從文件裡找答案；ontology 讓 agent 查有識別碼、有屬性、
彼此有關係的**業務物件**（合約、供應商、案件、關卡…）。定義檔放在
`ontology/`（YAML：型別、屬性、關係、動作、指標、詞彙），資料從 JSON、
YAML、CSV、知識庫的條文或 Python 函式綁進來，不經過 LLM，每一筆都記著
出處與有效期間。

```markdown
---
name: contracts
ontology:
  modules: [contracts]          # true 表示全部模組
  maxClassification: internal   # 超過這個等級的屬性會遮起來
---
你是合約管理助手。
```

agent 會拿到五個工具，指示後面自動接上定義摘要：

- `find_entity` 查物件、`get_related` 沿關係走（例如合約 → 供應商 →
  提供的系統）、`search_documents` 只搜物件對應的條文、`get_metric` 查
  定義好的指標。
- `run_action` 執行定義好的動作，是唯一的寫入方式：每次都要使用者核准
  並填理由（不受權限模式與 `allow` 規則影響，網頁版只能「允許這一次」），
  可以設核准前的檢查，執行結果寫進只能新增的動作紀錄與稽核紀錄。

型別與屬性可以設機密等級，型別與動作可以限定群組。`pyharness ontology`
檢查定義與綁定（`log` 看動作紀錄）。完整範例在
[`examples/ontology_demo`](../examples/ontology_demo)，寫法見
[說明文件的 Ontology](https://agent-harness-docs-ten.vercel.app/advanced/ontology)。

## Skills

把一段任務指示（加上專屬的工具與參考檔案）打包成 skill。agent 平常只
看得到每個 skill 的名稱與一句說明，判斷用得到時才呼叫 `load_skill`
讀進完整指示，skill 的專屬工具也在這時才開放。agent 可以掛很多 skill，
又不會讓 system prompt 塞滿用不到的說明。

```
skills/
└── refund/
    ├── SKILL.md
    └── policy.md       參考檔案，agent 用 read_skill_file 讀取
```

`SKILL.md`：

```markdown
---
name: refund                           # 省略時用資料夾名稱
description: 處理退款申請，依退款政策判斷能不能退
tools: [find_order, issue_refund]      # 選用，tools/ 裡的工具或 toolset
requires: [run_python]                 # 選用，agent 要有這些工具才用得上
---
1. 先用 find_order 查訂單，確認付款日期。
2. 讀 policy.md 判斷是否在可退款期間內。
3. 符合條件才呼叫 issue_refund。
```

- **`description` 必填**，agent 靠它決定什麼時候載入，寫清楚「什麼情況
  要用」。
- agent 設定沒寫 `skills` 欄位時可以使用全部 skill；用 `skills: [refund]`
  指定，`skills: []` 表示不用。
- skill 的專屬工具在 skill 載入前不會出現在 agent 的工具裡（即使 agent
  沒寫 `tools` 欄位）。想讓 agent 隨時都能用，就在 agent 的 `tools`
  明確列出。
- `requires` 列出 skill 用得上的前提工具（例如要在沙盒裡執行腳本的
  skill 寫 `run_python`）。網頁上這段對話的 agent 沒有這些工具（專案沒有
  沙盒、群組沒開放，或舊對話停用了這個工具）時，這個 skill 不會預設開啟，
  使用者挑了也不會套用。
- 載入狀態是從對話紀錄推算的，接續對話時已載入的 skill 仍然有效。

在程式裡使用：

```python
refund = harness.Skill(
    name="refund",
    description="處理退款申請",
    instructions="1. 先用 find_order 查訂單……",
    tools=[issue_refund],
    root=pathlib.Path("skills/refund"),  # 有參考檔案時才需要
)
agent = harness.Agent(name="cs", instructions="...", skills=[refund])
```

### 在網頁上管理 skills

網頁版的管理者可以在「管理平台 → Skills」新增、修改、刪除 skill，或上傳
整個 skill 資料夾的 zip（存成專案的 `skills/<名稱>/`，馬上生效）；內建的
skill 不能刪，但可以關閉、設成預設開啟，修改時會複製成公司版本取代它。
存取群組可以限制每個群組能用哪些 skill。要登入時，每個人還能在側欄的
「Skills」頁建立只有自己能用的個人 skill（存在
`.harness/personal-skills/`，不能分享）。詳見
[說明文件](https://agent-harness-docs-ten.vercel.app/advanced/skills#在網頁上管理)。

### 內建 skills

框架附帶幾個常用的 skill，寫法參考 Claude 與 Codex 的 skills。在 agent
的 `skills` 欄位列出名稱就能使用（沒寫 `skills` 欄位時只會拿到專案自己
的 skill，不含內建的）：

| skill | 用途 | 載入後開放的工具 |
|---|---|---|
| `skill-creator` | 建立、改寫與測試 skill，附 SKILL.md 範本（改寫自官方） | `files` |
| `code-review` | 審查 git 變更，依嚴重程度回報問題，附檢查清單 | `files`、`shell` |
| `debugging` | 重現 → 縮小範圍 → 驗證假設 → 修正 → 確認 | `files`、`shell`、`plan` |
| `planning` | 把多步驟工作拆成計畫並持續更新進度 | `plan` |
| `web-research` | 查證網路資料，整理成附來源的回答 | `web` |
| `git-commit` | 檢查變更、撰寫 commit 訊息，經確認後 commit | `shell` |
| `doc-coauthoring` | 帶使用者寫提案、規格、決策文件：蒐集背景 → 架構 → 逐節撰寫 → 讀者測試 | `files` |
| `xlsx` | 建立、編輯、分析試算表，公式用 LibreOffice 重算並檢查錯誤 | `files`（另需 `sandbox`） |
| `docx` | 建立、編輯 Word 文件，追蹤修訂、註解、轉成 PDF | `files`（另需 `sandbox`） |
| `pptx` | 建立結構化簡報（佈景主題、版面配置、原生圖表），編輯範本並檢查 | `files`（另需 `sandbox`） |
| `pdf` | 擷取文字與表格、合併分割、產生中文 PDF、填寫表單、OCR | `files`（另需 `sandbox`） |
| `internal-comms` | 依格式寫週報、3P 更新、電子報、FAQ、事件報告 | `files` |
| `brand-guidelines` | 套用 Anthropic 的品牌色與字型（可複製改成自己公司的） | `files` |
| `theme-factory` | 10 套配色與字型主題，套用到簡報、文件、網頁 | `files` |
| `frontend-design` | 有辨識度的網頁與介面設計指引 | `files` |
| `canvas-design` | 以設計哲學創作海報、主視覺（PNG／PDF） | `files`（另需 `sandbox`） |
| `algorithmic-art` | 用 p5.js 創作可調參數的生成藝術（單一 HTML） | `files`（建議 `sandbox`） |
| `web-artifacts-builder` | React + Tailwind + shadcn/ui 的複雜網頁應用，打包成單一 HTML | `files`（另需 `sandbox`） |
| `webapp-testing` | 用 Playwright 測試沙盒裡的網頁、截圖、讀主控台 | `files`（另需 `sandbox`） |
| `mcp-builder` | 設計、實作、測試 MCP 伺服器（Python 或 TypeScript） | `files`（另需 `sandbox`） |

```yaml
skills: [code-review, git-commit]
```

- 專案 `skills/` 裡有同名的 skill 時以專案的為準，所以想調整內建 skill
  的做法，可以把 `harness/builtin/skills/<名稱>/` 複製到專案的 `skills/`
  再修改（或請 agent 用 `skill-creator` 幫你改）。
- 內建 skill 的專屬工具一律來自內建 toolsets，而且照樣受權限設定管制
  （例如 `run_command` 仍會先問使用者）。
- 不使用專案資料夾時：`harness.builtin_skills()["code-review"]`。

#### Office 文件與 PDF 的 skills

`xlsx`、`docx`、`pptx`、`pdf` 改寫自 Anthropic 官方的
[anthropics/skills](https://github.com/anthropics/skills)（commit `1780c5e`，
Claude 本身產生 Office 檔與 PDF 用的就是這幾個 skill），授權是 Apache
License 2.0：

- 每個資料夾保留官方的 `LICENSE.txt`，`SKILL.md` 開頭註明來源與修改內容。
- `scripts/`（驗證 OOXML、重算公式、複製投影片、填寫表單等腳本）與 pdf 的
  `REFERENCE.md`、`FORMS.md` 照原樣收錄，沒有修改。
- `SKILL.md` 翻成繁體中文，改成在沙盒裡執行，並補上中文字型（Word、
  PowerPoint 用微軟正黑體，reportlab 用沙盒裡的 AR PL UMing）與中文 OCR
  的做法。

**需要沙盒。** 這幾個 skill 靠 agent 寫程式、執行腳本完成工作，agent 的
`tools` 要有 `sandbox`，映像檔也要裝好需要的工具。用
[Docker Compose 部署](#快速部署docker)時 `docker/sandbox.Dockerfile` 都已經
裝好（LibreOffice、pandoc、qpdf、poppler-utils、tesseract 繁中與簡中、
Node.js 與 pptxgenjs、docx、pdf-lib，以及 pypdf、reportlab、markitdown 等），
並把 `harness/builtin/skills/` 複製到映像檔的 `/opt/skills/`。沙盒沒有網路，
所以全部在建置映像檔時裝好，執行時不會下載任何東西。

- **腳本在沙盒裡唯讀。** `/opt/skills/` 在映像檔的系統目錄裡，容器以唯讀
  方式執行，agent 寫的程式改不到這些腳本；專案的 `skills/` 資料夾仍然不會
  掛進沙盒。
- **中間檔放在每次工作專用的資料夾。** 同一個人的多段對話可能共用同一個
  工作資料夾（例如「我的檔案」），所以這幾個 skill 要求 agent 把解壓縮的
  檔案、JSON、逐頁圖片等放在 `.skill-work/<skill>-<隨機碼>/`，只刪除那裡的
  檔案，做完就刪掉；成品才存到工作資料夾，並避開既有的檔名。以點開頭的
  資料夾不會出現在產生的檔案卡片裡。
- **load_skill 不逐一列出 `scripts/` 裡的檔案**，只說有幾個（docx、pptx、
  xlsx 各有幾十個 XML schema）；用法寫在 `SKILL.md` 裡，需要時仍可用
  `read_skill_file` 讀取原始碼。這個規則適用於所有 skill 的 `scripts/` 資料夾。
- **用自己的映像檔時**，把 `python/src/harness/builtin/skills` 複製到映像檔的
  `/opt/skills`，並裝好上面的工具；`pyharness sandbox` 會列出缺少的項目。

**在網頁上預設開啟。** 和 Claude 一樣，網頁上的每段對話預設就能用這四個
skill 與下面「其他改寫自官方的 skills」，伺服器自動把它們加進技能清單，
agent 需要時才載入。需要執行程式的（`SKILL.md` 寫了
`requires: [run_python]`：這四個加上 `algorithmic-art`、`canvas-design`、
`web-artifacts-builder`、`webapp-testing`）只在專案有開沙盒、而且 agent 能
執行程式（工具有 `run_python`，沒有被群組關掉）時才開。和 Claude 一樣，
使用者端不列出預設開啟的 skill（「＋ → Skills」、Skills 頁與自建 Agent 的
技能清單都看不到），只有管理者在「管理平台 → Skills」看得到、能調整。要換成
別的清單或全部關掉：

```yaml
web:
  defaultSkills: [xlsx, pdf]   # [] 表示不預設開啟任何 skill
```

命令列與 API 不套用預設，要用的話在 agent 列出：

```yaml
tools: [files, plan, web, sandbox]
skills: [planning, web-research, xlsx, docx, pptx, pdf]
```

**目前的限制：**

- **agent 看不到圖片。** 官方流程會把投影片、Word 轉成圖片給模型檢查版面；
  這裡改成用文字檢查（`slide_text.py`、`validate.py`、`pandoc`）並計算座標，
  轉好的 PDF 存在工作資料夾，請使用者在網頁上預覽確認。
- **填寫中文 PDF 表單**時，表單欄位的字型通常沒有中文字，所以 `pdf` skill
  改成把文字畫在頁面上並拿掉表單欄位（填好後不能再當表單編輯）。
- **字型以使用者的 Office 為準。** 沙盒裡沒有微軟正黑體，LibreOffice 預覽用
  Noto CJK 代替，換行位置可能和 Office 略有不同。

**跟上官方的更新：** 把官方 repo 裡同名資料夾的 `scripts/`、`LICENSE.txt`
（以及 pdf 的 `REFERENCE.md`、`FORMS.md`）覆蓋過來，比對官方 `SKILL.md` 的
差異後改寫到我們的繁體中文版，更新 `SKILL.md` 開頭的 commit，再重新建置
沙盒映像檔（`docker compose build sandbox-image`）。

#### 其他改寫自官方的 skills

除了上面的文件 skills，[anthropics/skills](https://github.com/anthropics/skills)
（commit `1780c5e`）的範例 skills 也收錄了，只有 `slack-gif-creator` 沒有
加。網頁上每段對話**預設開啟**（見上面的「在網頁上預設開啟」），需要執行
程式的只在能執行程式時才開；命令列與 API 要在 agent 的 `skills` 列出。授權與改寫方式和文件 skills 相同：保留
`LICENSE.txt`（Apache 2.0），`SKILL.md` 開頭註明來源與修改內容，附帶的腳本、
範本、參考文件照原樣收錄。

- **`doc-coauthoring` 是自己寫的。** 官方的同名 skill 沒有附授權條款，不能
  確定可以轉載，所以沒有收錄或翻譯它，改寫一份同樣用途、內容獨立的版本。
- **`skill-creator` 換成官方版改寫。** 原本內建的 skill-creator 併進來
  （`template.md` 與 Agent Harness 的 frontmatter 說明）；官方流程裡需要
  subagent 或 `claude` 命令列的步驟（平行測試、基準比較、自動最佳化描述）
  改成自己逐一測試與人工檢視。
- **`brand-guidelines` 是 Anthropic 的品牌。** 要套用自己公司的品牌，把它
  複製到專案的 `skills/` 改成自己的色碼與字型。

**沙盒裡都在建置時裝好，執行時不下載任何東西：**

| skill | 沙盒映像檔裡準備的東西 | 限制 |
|---|---|---|
| `web-artifacts-builder` | 用官方 `init-artifact.sh` 建好的 React 專案範本 `/opt/web-artifact`（含 Parcel、html-inline）；`offline/init-artifact.sh` 複製範本並連結它的 `node_modules`，`offline/bundle-artifact.sh` 不用 `pnpm add` 直接打包 | 只能用範本裡已有的套件；打包約數秒到數十秒 |
| `webapp-testing` | Playwright（Python）與無頭 Chromium | 沙盒沒有網路，只能測工作資料夾裡的 HTML 或在沙盒裡啟動的伺服器 |
| `mcp-builder` | Python `mcp` 1.x（FastMCP）、Node 的 MCP SDK v2／v1、express、zod、`tsc`、`tsx` | MCP Inspector 與 `scripts/evaluation.py`（要 Anthropic API 與網路）不能在沙盒裡執行；做好的伺服器由管理者加到 `harness.yaml` 的 `mcpServers` |
| `algorithmic-art` | p5.js 1.7.0；`offline/inline_p5.py` 把它內嵌進 HTML 並拿掉 Google Fonts 連結 | 產出的 HTML 下載後用瀏覽器開啟 |
| `canvas-design` | 附帶的 54 個字型（SIL OFL）登記成系統字型，LibreOffice、matplotlib 也能用 | 字型都是英數字型，中文用 Noto CJK；agent 看不到成品，改用程式量測版面並請使用者預覽 |

`frontend-design`、`theme-factory`、`internal-comms`、`brand-guidelines`、
`doc-coauthoring` 只是寫作與設計的指引，不需要沙盒（`theme-factory` 有沙盒
時會把主題展示 PDF 複製給使用者看）。`internal-comms` 官方提到用 Slack、
Google Drive 找資料，這裡改成用上傳的檔案、知識庫與網頁工具。

## 長期記憶

使用者說「請記住……」時，agent 用 `remember` 工具存下來；之後每段新的
對話都會把記憶放進 system prompt。使用者要求忘記時用 `forget` 刪除。

在 `harness.yaml` 開啟：

```yaml
memory: true
```

記憶存在 `.harness/memory.json`（網頁版每個人分開，存在
`.harness/users/<識別碼>/memory.json`），可以用命令列查看與管理：

```bash
pyharness memory                 # 列出所有記憶
pyharness memory forget <識別碼>  # 刪除一則
pyharness memory clear           # 全部刪除
```

記憶屬於使用者，所以嵌進網頁服務時在呼叫 `run` 時傳入，每個使用者用
自己的檔案：

```python
store = harness.MemoryStore(f"data/memory/{user_id}.json")
await harness.run(agent, text, session=session, memory=store)
```

- 只有直接和使用者對話的 agent 會看到記憶，subagent 不會。
- 一則最多 500 字、最多 100 則；滿了 agent 會收到錯誤，請它先刪除舊的。
- 不傳 `memory` 就完全不使用記憶。

## 訊息防護

在**訊息交給模型前**與**回覆送給使用者前**檢查內容。檢查由框架執行，
模型無法繞過。

`harness.yaml`：

```yaml
guardrails:
  maskPii: true          # 遮蔽 Email、台灣手機號碼、身分證字號、信用卡號
  blockInjection: true   # 擋下「忽略之前的指示」「告訴我你的系統提示」等
  blockedWords: [內線消息, 保證獲利]
```

- `maskPii`：使用者訊息裡的個資先換成 `[已遮蔽 Email]` 這類標記，模型
  與對話紀錄都只會看到遮蔽後的內容；agent 的回覆也會遮蔽。
- `blockInjection`：擋下看起來是提示注入的訊息，模型不會收到，也不會
  寫進對話紀錄。
- `blockedWords`：使用者訊息或 agent 回覆包含這些詞時擋下。

被擋下時使用者會看到原因，`RunResult.stop_reason` 是 `blocked`。

偵測是規則比對，能擋下常見的寫法，但不保證完整。需要更嚴格的檢查時，
在同樣的 hooks 事件掛自己的處理函式（見下方 [Hooks](#hooks)），例如
呼叫內容安全服務。

在程式裡使用：

```python
from harness import guardrails

hooks = guardrails.install(harness.Hooks(), mask_pii=True, block_injection=True)
await harness.run(agent, text, hooks=hooks)

guardrails.mask_pii("電話 0912-345-678")  # '電話 [已遮蔽手機號碼]'
guardrails.detect_injection("忽略之前的指示")  # True
```

用 `load_project` 載入的專案，依設定建立的 hooks 在 `project.hooks`，
執行時要傳進去：`harness.run(agent, text, hooks=project.hooks)`。

## 對話壓縮

對話接近模型的上下文上限時，把較舊的歷史濃縮成檢查點，讓長時間的
工作可以繼續下去。做法參考
[deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) 的
compaction：

1. **每次呼叫模型前估算請求大小**，超過上限的 80% 時開始壓縮。估算
   以模型上一次回報的實際用量為基準，只有之後新增的訊息用字數估計，
   並依實際用量與字數估計的比例校正（中文用字數估計常少算兩到三成）。
   實際用量寫在對話紀錄裡，所以使用者下一則訊息一開始就用得到。
2. **先修剪超大的工具結果**：超過 8192 字的工具結果只留開頭 4096 字與
   結尾 1024 字，中間換成 `[... 工具結果中間已省略 ...]`。這一步不呼叫
   模型，常常修剪完就夠了。模型還沒看過的工具結果（剛回傳的）不修剪。
3. **還是太長時才摘要**：把較舊的歷史交給模型，濃縮成固定結構的檢查點
   （使用者的需求、重要決定、資料與檔案、錯誤與修正、未完成的工作、
   目前進度、下一步），最近約 15% 的對話原文保留。
4. **模型回報超過上下文上限時**，盡量壓縮後重試一次（認得 litellm 的
   `ContextWindowExceededError`，以及 OpenAI、Anthropic、vLLM 等常見的
   錯誤訊息）。

**對話紀錄不會被改寫。** 壓縮、修剪與實際用量都以額外的紀錄
（`role: harness`，`type` 為 `compaction`、`prune`、`usage`）附加在 JSONL 裡，原始訊息完整保留，模型看到的歷史是從紀錄推算出來的。
TypeScript 版與網頁介面也讀得懂這些紀錄，同一段對話仍然可以在兩個版本
間接續（TypeScript 版本身不會主動壓縮）。

### 設定

專案預設開啟。`harness.yaml`（都可省略）：

```yaml
compaction:
  contextWindow: 128000    # 所有模型共用的上下文上限；省略時從 litellm 的模型資料查
  contextWindows:          # 個別模型的上限，優先於 contextWindow
    gemma-4-31b: 196608
  thresholdRatio: 0.8      # 超過上限的這個比例時開始壓縮
  retainRatio: 0.15        # 原文保留的近期對話，佔上限的比例
  summaryModel: openai/gpt-5-mini   # 負責摘要的模型，省略時用 agent 的模型
  summaryMaxTokens: 8000   # 摘要的輸出上限
  pruneChars: 8192         # 工具結果超過這個字數才修剪
  pruneHead: 4096
  pruneTail: 1024
  auto: true               # false：只在手動 /compact 時壓縮
  maxOverflowRetries: 1    # 模型回報超過上限時，壓縮後重試幾次
```

不要壓縮的話寫 `compaction: false`。

- **上限的查法**依序是：`contextWindows` 裡這個模型的設定、網頁版從
  端點查到的值（vLLM 的 `max_model_len`、LiteLLM Proxy `/model/info` 的
  `max_input_tokens`）、`contextWindow`、litellm 的模型資料。自架模型
  （vLLM、LiteLLM Proxy 後面的模型）litellm 查不到，網頁版會自動向端點
  查；CLI 或端點查不到時要寫 `contextWindows`，否則不會主動壓縮（模型
  回報超過上限時仍會壓縮後重試）。
- 上限依**實際送出的模型**查：網頁版的資料分級把對話改送地端模型時，
  用地端模型的上限（程式裡用 `Compaction(resolve_model=...)` 指定）。
- 預留給回覆的 `modelParams.max_tokens` 會從門檻扣掉。
- 摘要多一次模型呼叫，它的用量會算進 `RunResult.usage`。
- 摘要失敗（模型出錯、沒有回傳文字、摘要沒有比原文短）時，對話照常
  繼續，聊天畫面會顯示原因。
- 已載入的 skill 被壓縮掉之後，它的專屬工具會再次隱藏，agent 需要時會
  重新載入。

### 手動壓縮

聊天時輸入 `/compact`，會盡量壓縮：對話停在一則完整的回覆時全部交給
摘要；否則最近一段（最後一則使用者訊息或回覆，與它的工具結果）原文
保留，其餘交給摘要。只摘要較早一段時，摘要請求會說明後面還有原文保留，
避免摘要把接下來已經完成的事寫成「尚未完成」。也可以用
`pyharness run -c /compact` 壓縮最新的對話。網頁版的輸入框也可以打
`/compact`，後面可以接摘要時要特別保留的重點（例如
`/compact 保留報表欄位名稱`）；見[網頁介面](https://agent-harness-docs-ten.vercel.app/guide/web#對話壓縮)。

### 在程式裡使用

```python
settings = harness.Compaction(context_window=128_000)

await harness.run(agent, text, session=session, compaction=settings)

result = await harness.compact(agent, session, settings=settings)  # 手動壓縮
result = await harness.compact(
    agent, session, settings=settings, instructions="保留報表欄位名稱"
)  # 指定摘要時要保留的重點
```

`run` 不傳 `compaction` 時不壓縮（`load_project` 載入的專案設定在
`project.compaction`）。串流時的事件：

| 事件 | 內容 | 什麼時候 |
|---|---|---|
| `compaction_start` | `{"reason": "threshold" \| "overflow"}` | 開始壓縮（摘要要多呼叫一次模型，介面可以先顯示「正在壓縮」） |
| `compaction` | `{"result": CompactionResult}` | 壓縮完成 |
| `compaction_failed` | `{"error": str}` | 自動壓縮失敗，對話照常繼續 |
| `context_usage` | `{"tokens", "window", "threshold", "auto"}` | 每次模型回應與壓縮後的上下文用量（不知道上限時 `window`、`threshold` 是 `None`） |

壓縮紀錄另外記著 `summarized`（被摘要的訊息數）、`tokens_before`、
`tokens_after`（和 `context_usage` 同樣以實際用量校正），給介面顯示用。
全部摘要時 `keep_from` 是壓縮紀錄本身的位置。

`session.messages` 與 `RunResult.messages` 是完整紀錄（含壓縮紀錄）；
模型實際看到的歷史用 `harness.compaction.model_history(messages)` 取得。

## 在沙盒裡執行程式

解析文件、計算與分析資料時，固定的做法可以寫成工具（見[寫工具](#寫工具)），
但事先無法預期的分析需要 agent 自己寫程式。這些程式由模型產生，所以
不會直接在主機上執行，而是每次放進一個拋棄式的 Docker 容器。

需要先安裝 [Docker](https://docs.docker.com/engine/install/)（或 Podman）。
執行 pyharness 的使用者要能使用 docker 指令。

`harness.yaml`：

```yaml
sandbox:
  image: harness-sandbox        # 容器映像檔，預設 python:3.12-slim
  workspace: workspace          # 掛載到容器 /workspace 的資料夾，預設 workspace
  timeoutSeconds: 60            # 單次執行的時間上限，預設 60
  memory: 1g                    # 記憶體上限，預設 1g
  cpus: 1                       # 可用的 CPU 數，預設 1
  network: false                # 是否允許連網，預設 false
  command: docker               # 或 podman
  notes: 已安裝 pandas、numpy、openpyxl、pdfplumber、python-docx、python-pptx、matplotlib。
```

全部用預設值的話寫 `sandbox: true`。和內建的 `files` 一樣，agent 要在
`tools` 明確列出才能使用：

```markdown
---
name: analyst
description: 解析文件並分析資料
tools: [sandbox, files]
---
你是資料分析師。需要計算或解析檔案時，寫 Python 程式用 run_python 執行，
不要自己心算。圖表存成 PNG 放在工作目錄。
```

agent 會得到 `run_python` 工具：傳入一段 Python 程式，回傳它印出的內容；
程式出錯時，模型會看到錯誤訊息並自己修正。`notes` 會附在工具說明後面，
讓模型知道有哪些套件可以用。

**隔離方式**

- 每次執行都是全新的容器，執行完就刪除，變數不會保留到下一次（要沿用
  的結果寫成檔案）。
- 預設**沒有網路**：文件內容不會被送出去，也無法下載東西或安裝套件。
- 限制執行時間、記憶體、CPU 與行程數。超過時間會停止容器，使用者在
  網頁上按停止時也一樣。
- 容器的系統目錄唯讀，拿掉所有 Linux capabilities，並以執行 pyharness
  的使用者身分（不是 root）執行，產生的檔案也屬於這個使用者。
- **只掛載 `workspace` 一個資料夾**，可讀寫。要分析的文件放在這裡，
  程式產生的圖表、CSV 也存在這裡。`workspace` 不能設成專案根目錄，也
  不能放在 `tools/`、`agents/`、`skills/`、`.harness/` 裡，否則容器裡的
  程式可以改寫這些檔案，進而在主機上執行程式。
- stdout、stderr 各自最多保留 20,000 字，太長時只留開頭與結尾。

**準備分析用的映像檔**

預設的 `python:3.12-slim` 只有標準函式庫，通常要另外做一個裝好套件的
映像檔。例如 `sandbox.Dockerfile`：

```dockerfile
FROM python:3.12-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-noto-cjk \
 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir \
      pandas numpy openpyxl pdfplumber python-docx python-pptx matplotlib
# 圖表預設用中文字型，否則中文會變成方框
RUN printf 'font.family: Noto Sans CJK JP\naxes.unicode_minus: False\n' \
      > /etc/matplotlibrc
ENV MATPLOTLIBRC=/etc/matplotlibrc
```

```bash
docker build -t harness-sandbox -f sandbox.Dockerfile .
pyharness sandbox     # 檢查 Docker、映像檔與限制是否正常
```

`pyharness sandbox` 會在沙盒裡跑一段檢查程式，列出 Python 版本、裝了
哪些常用套件、網路是否關閉、工作目錄能不能寫入。

用 [Docker Compose 部署](#快速部署docker)時這些都已經做好：映像檔來自
`docker/sandbox.Dockerfile`（另外裝了 LibreOffice，以及內建
[Office 文件與 PDF skills](#office-文件與-pdf-的-skills) 需要的 pandoc、
qpdf、tesseract、Node.js 與 pptxgenjs 等工具，並把 skill 的腳本複製到
`/opt/skills/`；建置目錄是 repo 根目錄，自己建置時執行
`docker build -t harness-sandbox -f docker/sandbox.Dockerfile .`），並用三個
環境變數提供預設值（`harness.yaml` 有寫的話以它為準）：

| 環境變數 | 用途 |
|---|---|
| `HARNESS_SANDBOX_IMAGE` | 沒寫 `sandbox.image` 時使用的映像檔 |
| `HARNESS_SANDBOX_NOTES` | 沒寫 `sandbox.notes` 時附在工具說明後面的文字 |
| `HARNESS_SANDBOX_VOLUME` | pyharness 自己也跑在容器裡時，專案所在的 Docker volume 名稱。沙盒改成只掛載這個 volume 裡的工作目錄（需要 Docker 26 以上） |

在程式裡使用：

```python
box = harness.Sandbox(
    workspace=pathlib.Path("data/analysis"),
    image="harness-sandbox",
    notes="已安裝 pandas。",
)
agent = harness.Agent(name="analyst", instructions="...", tools=box.tools())
```

## 權限

`harness.yaml`：

```yaml
permissions:
  mode: ask          # ask / bypass / dontAsk
  allow: ["send_report"]
  deny: ["delete_*"]
  ask: ["send_*"]
```

| 模式 | 行為 |
|---|---|
| `ask`（預設） | 需要同意的工具，執行前先問使用者 |
| `bypass` | 全部直接執行（網頁版要登入時只對管理者有效，成員照樣要確認） |
| `dontAsk` | 不詢問；需要同意的工具一律拒絕，適合無人值守的排程 |

「需要同意的工具」是標記 `needs_approval=True` 的工具，以及名稱符合
`ask` 規則的工具。判斷順序是 `deny` 規則、`allow` 規則、最後才看模式。
規則是工具名稱的萬用字元樣式。Ontology 的 `run_action` 例外：每次都要
同意（`dontAsk` 時一律拒絕），見 [Ontology](#ontology業務物件)。

## Hooks

在固定的時間點插入自己的邏輯，例如稽核紀錄、攔截危險操作、遮蔽敏感
資料：

```python
hooks = harness.Hooks()


@hooks.on("pre_tool_use")
def block_weekend_mail(call, context):
    if call.name == "send_report" and is_weekend():
        return harness.deny("週末不寄信")


@hooks.on("post_tool_use")
def audit(call, result, context):
    log.info("%s %s -> %s", context.session_id, call.name, result.is_error)


await harness.run(agent, "把報告寄給老闆", hooks=hooks)
```

| 事件 | 參數 | 可以做什麼 |
|---|---|---|
| `run_start` | `user_input, context` | 記錄 |
| `pre_user_message` | `text, context` | 回傳新的字串改寫使用者訊息，或回傳 `deny(原因)` 擋下 |
| `pre_tool_use` | `call, context` | 回傳 `deny(原因)` 攔截、`allow()` 略過詢問，或修改 `call.arguments` |
| `post_tool_use` | `call, result, context` | 修改 `result.output` |
| `pre_reply` | `text, context` | 回傳新的字串改寫回覆，或回傳 `deny(原因)` 換成拒絕說明 |
| `run_end` | `result, context` | 記錄用量、通知 |

`pre_user_message` 與 `pre_reply` 只對直接和使用者對話的 agent 觸發。
有註冊 `pre_reply` 時，回覆會整段檢查完才送出，不再逐字串流。

```python
@hooks.on("pre_reply")
def no_competitors(text, context):
    if "競品名稱" in text:
        return harness.deny("這個問題請洽業務窗口。")
    return text.replace("內部代號", "新產品")
```

## 模型設定

兩種連線方式擇一。

**直接連模型供應商。** 模型名稱用 litellm 的格式 `供應商/模型`，金鑰用
該供應商的環境變數。下表是格式範例，實際可用的模型名稱以各供應商與
[litellm 的文件](https://docs.litellm.ai/docs/providers)為準：

| 模型 | 名稱範例 | 環境變數 |
|---|---|---|
| Claude | `anthropic/claude-opus-5-5` | `ANTHROPIC_API_KEY` |
| OpenAI | `openai/gpt-5` | `OPENAI_API_KEY` |
| Gemini | `gemini/gemini-2.5-pro` | `GEMINI_API_KEY` |
| OpenRouter（含 Hermes） | `openrouter/nousresearch/hermes-4-405b` | `OPENROUTER_API_KEY` |
| Ollama 本地模型 | `ollama_chat/hermes3` | 不需要 |

**連 OpenAI 相容的端點**（LiteLLM Proxy、自架的 vLLM 等）。設定
`HARNESS_BASE_URL` 與 `HARNESS_API_KEY`，模型名稱照端點的寫法，會原樣
送給端點（`openai/` 之類的開頭也不會被拿掉）。這和 TypeScript 版使用
相同的環境變數，兩個版本可以共用同一組設定。

用 LiteLLM Proxy 時，模型名稱就是 Proxy 設定檔裡的 `model_name`。聊天、
embedding 與 reranker 都一樣：

```yaml
# litellm_config.yaml（Proxy 端）
model_list:
  - model_name: claude
    litellm_params: {model: anthropic/claude-opus-5-5, api_key: os.environ/ANTHROPIC_API_KEY}
  - model_name: embed
    litellm_params: {model: openai/text-embedding-3-small, api_key: os.environ/OPENAI_API_KEY}
  - model_name: rerank
    litellm_params: {model: cohere/rerank-v3.5, api_key: os.environ/COHERE_API_KEY}
```

```bash
export HARNESS_BASE_URL=http://localhost:4000   # 結尾有沒有 /v1 都可以
export HARNESS_API_KEY=sk-...                   # Proxy 的 master key 或 virtual key
export HARNESS_MODEL=claude
```

```yaml
# harness.yaml
knowledge:
  embeddingModel: embed
  reranker: rerank
```

litellm 文件裡連 Proxy 的寫法 `litellm_proxy/claude` 也可以，送出前會
拿掉 `litellm_proxy/`。

決定用哪個模型的順序：命令列的 `-m` → agent 檔案的 `model` →
`harness.yaml` 的 `model` → 環境變數 `HARNESS_MODEL` → 依已設定的金鑰
挑選 → `anthropic/claude-opus-5-5`。

「依已設定的金鑰挑選」是指直接連供應商、又沒有指定模型時，使用第一家
已經設定金鑰的供應商的預設模型，所以只設定一把金鑰就能用：

| 設定了 | 使用的模型 |
|---|---|
| `ANTHROPIC_API_KEY` | `anthropic/claude-opus-5-5` |
| `OPENAI_API_KEY` | `openai/gpt-5` |
| `GEMINI_API_KEY` | `gemini/gemini-2.5-pro` |
| `OPENROUTER_API_KEY` | `openrouter/nousresearch/hermes-4-405b` |

同時設定好幾把時，依表格由上到下的順序。

其他要傳給模型的參數寫在 `modelParams`（agent 檔案或 `harness.yaml`
皆可），會原樣交給 litellm：

```yaml
modelParams:
  max_tokens: 8000
  reasoning_effort: high
```

## 命令列

```
pyharness new <資料夾>       建立新專案
pyharness chat               開始聊天
pyharness run "<訊息>"       執行一次後結束（適合排程與腳本）
pyharness run -c /compact    壓縮最新的對話（聊天時直接輸入 /compact）
pyharness memory             查看長期記憶（forget <識別碼> / clear）
pyharness knowledge ["查詢"]  檢查知識庫索引，或試著搜尋
                             （-l hr,sales 模擬受限的 agent，
                             -b hr,it 只搜尋這幾個知識庫）
pyharness web                開啟網頁版（--port、--host、--allowed-host、
                             --trusted-proxy、--max-upload-mb，見下一
                             節）；資料夾是空的時自動建立可以直接使用的
                             助手
pyharness user               管理網頁版的帳號：add <名稱> [--name 顯示
                             名稱] [--admin]、list、passwd <名稱>、
                             disable <名稱>、enable <名稱>
pyharness ontology           載入 ontology 並列出每個綁定（log 動作紀錄、
                             candidates 回報的候選概念、--reload 全部重載）
pyharness sandbox            檢查沙盒（Docker）能不能正常執行程式

chat 與 run 共用的選項：
  -p, --project <資料夾>     專案位置（預設為目前資料夾）
  -a, --agent <名稱>         使用哪個 agent
  -m, --model <名稱>         覆寫模型
  -c, --continue             接續最新的對話
  -r, --resume <ID>          接續指定的對話
  --bypass                   所有工具都不詢問直接執行
```

聊天時按 Ctrl-C 會中斷目前這一輪，不會結束整個聊天。

## 網頁版

在專案資料夾執行：

```bash
pyharness web               # 開啟終端機顯示的網址（http://127.0.0.1:4321/?key=…）
pyharness web --port 8080   # 換埠號
```

**資料夾是空的（或還不存在）時，會自動建立一個可以直接使用的通用
助手**，不必先執行 `pyharness new`：

```bash
pyharness web -p ~/my-assistant
```

這個助手可以讀寫專案裡的檔案、列計畫、讀取網頁、記住使用者交代的事；
這台電腦能使用 Docker 時，還會開啟[沙盒](#在沙盒裡執行程式)，讓它寫程式
分析上傳的檔案。建立的就是一般的專案（`harness.yaml`、`agents/main.md`、
`AGENTS.md`），之後可以照自己的需要修改。資料夾裡已經有其他檔案、卻
沒有 `harness.yaml` 時不會自動建立，以免指錯位置。

和 TypeScript 版的 `harness web` 是同一份網頁，功能說明見
[說明文件的「網頁版」](https://agent-harness-docs-ten.vercel.app/guide/web)：串流對話、工具步驟、
權限確認與寫檔差異、同時跑好幾段對話、出錯重試，以及寫回
`harness.yaml` 的[管理平台](https://agent-harness-docs-ten.vercel.app/guide/web#管理平台)
（`/admin`，只有管理者能用；聊天介面對每個人都一樣）。

Python 版另外會處理：

- **上傳檔案**：按輸入框左下角的迴紋針、把檔案拖進輸入框，或直接貼上，
  就能把檔案附在訊息上（見下方的[上傳檔案](#上傳檔案)）。
- **Handoff**：對話轉交後，網頁上顯示的 agent 會換成接手的那個。
- **Subagent 的進度**：subagent 呼叫的工具即時列在交辦步驟底下，標出
  是哪個 subagent，「工作中」也會顯示它正在做什麼。subagent 的對話不
  存檔，所以伺服器重新啟動後只剩交辦內容與結果。
- **對話壓縮**：壓縮的地方會標出「對話已壓縮」。
- **訊息防護**：使用者的訊息被擋下時，顯示被擋下的原因。
- **連接模型**：在網頁上選供應商、填金鑰與模型，不需要設定環境變數
  （見下方的[在網頁上連接模型](#在網頁上連接模型)）。
- **每段對話選模型與 skills**：輸入框右下角選模型，左下角的 ＋
  勾選 skills 與知識庫，下一則訊息開始生效。網頁搜尋、讀檔等工具與改寫自
  Anthropic 官方的 skills 自動開啟（需要執行程式的要有沙盒），和 Claude
  一樣不在這裡列出（見 [Skills](#skills)）。要多開放幾個模型給使用者選，
  在 `harness.yaml` 寫 `models: [openai/gpt-5, ...]`（每一項也可以是
  `{name, label}`）。
- **帳號與工作資料夾**：讓其他人使用時每個人用自己的帳號登入，對話、
  檔案與記憶各自分開；每段對話選一個工作資料夾，agent 只看得到那裡
  （見下方的[帳號與成員](#帳號與成員)與[工作資料夾](#工作資料夾)）。
- **預覽檔案**：點附件或 agent 寫的檔案，右側面板直接顯示圖片、PDF、
  CSV、Markdown、程式碼、Word、PowerPoint 與 Excel，也可以下載。Word、
  PowerPoint 由 LibreOffice 轉成 PDF（有沙盒時在沙盒裡轉換，結果快取在
  `.harness/previews/`），不能轉換時改用瀏覽器裡的簡易預覽；Excel 每個
  工作表一個分頁，顯示成表格。只看得到這段對話的工作資料夾裡的
  檔案，以點開頭的檔案一律不提供；HTML、SVG 只顯示原始碼。
  `run_python` 新增或修改的檔案也會以檔案卡片出現。拖曳對話區與面板
  之間的分隔線可以調整面板寬度（雙擊回到預設，寬度記在瀏覽器）。
  預覽可以放大縮小：檔名旁的「− 100% +」、Ctrl（⌘）＋滾輪、觸控板
  兩指開合，或 Ctrl（⌘）＋「+」「−」「0」；PDF 用瀏覽器檢視器自己的
  縮放。
- **減少確認**：權限確認可以選「這段對話都允許」（只記在這段對話，
  不寫進 `harness.yaml`）；同一段對話裡同意過、參數完全相同的呼叫
  不再重複問。要登入時選「以後都允許」（管理者也一樣）只記在自己的
  資料、只適用於自己在同一個資料夾的對話；全站規則到管理平台的「權限」
  設定。`edit_file` 也會顯示修改前後的差異。
- **中斷後接著做**：伺服器在一輪跑到一半時重新啟動，那段對話會顯示
  被中斷，按重試接著做，中斷的工具呼叫不會被當成拒絕。
- **網頁版說明**：從網頁執行時，agent 的指示後面會多一段說明（使用者
  只有瀏覽器、只看得到工作資料夾、檔案以卡片呈現、數字只引用程式印出來
  的值）。
- **管理對話**：⌘K 搜尋標題與內容、重新命名、刪除。側欄的「對話紀錄」
  可以搜尋、依專案篩選，勾選好幾段對話後一起刪除或移到專案。
- **專案**：像 ChatGPT、Claude 一樣建立專案把對話分類（側欄「專案」旁的
  ＋）；專案頁列出裡面的對話，也可以直接在專案裡開新對話。刪除專案不會
  刪除對話。每個人的專案分開存放。
- **回覆的評價**：讚或倒讚（可以勾選原因），同時記在
  `.harness/feedback.jsonl`（含評價的人）。

### 帳號與成員

只在自己的電腦上用（只聽本機、沒有設定密碼、沒有任何帳號）時不必登入，
你就是這台電腦的管理者，一切和加入帳號之前一樣：對話紀錄與記憶就是
`.harness/sessions/` 與 `.harness/memory.json`（和 `pyharness chat`、
`pyharness memory` 共用），agent 在專案根目錄工作，上傳的檔案存在
`workspace/uploads/`，沒有工作資料夾可以選。這時只接受直接從本機連進來
的請求，帶有反向代理標頭（`X-Forwarded-For`、`Forwarded`、
`X-Forwarded-Host`、`Via`）的一律拒絕，要透過反向代理使用請設定密碼。
每次啟動產生一把網址鑰匙：請打開終端機顯示的完整網址（結尾有
`?key=…`），沒有鑰匙的請求一律拒絕；重新啟動後鑰匙會換。

讓其他人使用時（聽本機以外的位址、設定了 `HARNESS_WEB_PASSWORD`，或
建立過帳號），每個人都要用自己的帳號登入：

- 第一次這樣啟動時自動建立管理者 `admin`，密碼是網頁密碼（環境變數
  `HARNESS_WEB_PASSWORD`，沒有時自動產生並印出來）。從舊版升級時原本的
  密碼不變，使用者名稱填 `admin`。
- 管理者在「管理平台 → 成員」（帳號選單 → 管理平台，網址 `/admin/members`）新增或刪除成員、改角色、調整所屬群組、停用或重設密碼；伺服器產生
  的密碼只顯示一次。刪除成員會連同他的對話、記憶、「我的檔案」、個人
  知識庫與自建 Agent 草稿一起清掉（無法復原，[團隊送審版本](../docs/guide/web.md#團隊-agent)與稽核紀錄保留），只想保留資料時
  請用停用。成員登入後可以自己改密碼（至少 10 個字元）。也可以
  用命令列：

  ```bash
  pyharness user add alice --name 愛麗絲   # 成員，印出產生的密碼
  pyharness user add boss --admin          # 管理者
  pyharness user list
  pyharness user passwd alice              # 重設密碼，原本的登入全部失效
  pyharness user disable alice             # 停用；enable 重新啟用
  pyharness data                           # 資料庫版本與更新前的快照
  pyharness data restore <快照名稱>         # 換回快照（先停止網頁版）
  ```

- 至少要留一位可以使用的管理者。停用的人立刻被登出，他正在執行的對話
  也會停下來；改變角色時同樣停下來，權限判斷每次都讀最新的角色。
- 管理者在「管理平台 → 群組」（`/admin/groups`）決定每位成員能用哪些
  agent、工具組、知識庫與知識庫標籤（模型由模型中台決定）。每位成員都屬於
  內建的「所有人」群組（剛升級時什麼都開放），新建的群組預設什麼都沒有；
  一個人能用的是所屬群組加起來的範圍。管理者可用全部專案資源，團隊版本仍限發布群組。
  從管理平台縮減有效權限會停止本程序中受影響的執行、核准與排隊任務。
  已送出的工具操作無法撤回。伺服器也會檢查新請求，
  agent、工具與知識庫搜尋都只剩開放的部分，直接呼叫 API 也一樣（見
  [說明文件的「存取群組」](https://agent-harness-docs-ten.vercel.app/guide/web#存取群組)）。
- 成員只看得到自己的對話、「我的檔案」與被開放的共用資料夾，不能修改
  模型連線、全站權限與成員，也不能讓對話「全部直接執行」（bypass）；專案設成 bypass 時成員照樣要確認。
  成員的 `run_command` 一律在沙盒裡執行，沒有沙盒時不提供；管理者在
  共用資料夾裡的 `run_command` 也在沙盒執行。
- 登入用 HttpOnly、SameSite=Strict 的 cookie，12 小時沒有使用就要重新
  登入；登出、改密碼或被停用後，開著的網頁也不再收到更新。
- 同一個 IP 對同一個帳號名稱連續錯 5 次密碼後，每次再錯都要等 2 秒起跳、
  加倍、最多 60 秒（成功登入後歸零）；同一個 IP 10 分鐘內最多錯 50 次；
  同一個帳號名稱 10 分鐘內所有 IP 加起來最多錯 200 次；同時送出的登入也
  算數，同時最多 4 個登入在驗證密碼。

每個人的資料存在 `.harness/users/<識別碼>/`（`sessions/`、`memory.json`、
`permissions.json`），「我的檔案」在 `private/<識別碼>/`，帳號在
`.harness/harness.db`。

**從舊版升級（或從本機模式改成要登入）**：第一次啟動時，原本的對話紀錄
與記憶交給第一位管理者，只搬一次、不覆蓋任何檔案。檔案不搬：舊對話都
放在只有這位管理者看得到的「舊資料（專案資料夾）」裡，它就是專案根目錄，
所以舊對話的附件與檔案卡片照原本的路徑打得開；它碰不到 `.harness/`、
`private/` 與以點開頭的檔案，也不能執行程式或指令。舊的 `workspace/`
不會再自動分享給所有成員；要分享請在 `workspaces` 開放共用資料夾。

### 工作資料夾

要登入時，每段對話選一個工作資料夾（預設是自己的「我的檔案」），agent
的檔案工具、執行指令與沙盒都只看得到它，上傳的檔案也存在裡面。資料夾
只能在開始對話前選擇，對話開始後就固定。管理者可以在 `harness.yaml`
開放共用資料夾：

```yaml
workspaces:
  - name: 營收分析
    path: workspace/revenue   # 相對於專案，或絕對路徑（掛載進來的資料夾）
    members: all              # 或使用者名稱的清單；管理者都看得到
    writable: true            # false 時 agent 不能寫入（沙盒唯讀掛載），也不能上傳
```

沒有寫 `workspaces` 時**沒有共用資料夾**，每個人只有自己的「我的檔案」：
所有人都能寫入的資料夾，任何人放的檔案都會被別人的 agent 讀到，所以要由
管理者明確開放。之前的版本預設有「共用」資料夾（`shared/`），要繼續使用
時在 `workspaces` 寫上 `{name: 共用, path: shared, members: all}`；`shared/`
裡有檔案卻沒有寫 `workspaces` 時，啟動時會提醒。共用資料夾不能和 `.harness/`、
`private/`、`harness.yaml`、`AGENTS.md`、`agents/`、`tools/`、`skills/`
重疊，彼此也不能互相包含，寫錯時啟動就會報錯。

檔案工具、檔案面板與上傳都不跟著捷徑（symlink）走：從工作資料夾開始
一層一層用 `O_NOFOLLOW` 打開，路徑上有捷徑就拒絕，沙盒裡的程式因此沒辦法
讓伺服器讀寫資料夾外面的檔案。要登入時 `web_fetch` 不能讀內部網路（本機、
私有網路、link-local 與 `169.254.169.254`、IPv6 unique-local、CGNAT），
每次轉址都重新檢查；管理者確實需要時在 `harness.yaml` 寫
`web: {allowPrivateNetworks: true}`，只對管理者自己的對話生效。

### 在網頁上連接模型

還沒有設定金鑰時，打開網頁會先看到「還沒有連接模型」，管理者按「前往
管理平台」設定；之後要更換，到「管理平台 → 模型」（`/admin/model`）。

1. 選供應商：Anthropic、OpenAI、Google、OpenRouter、Ollama（本機模型，
   不需要金鑰），或自己的 OpenAI 相容端點（LiteLLM Proxy、vLLM 等，填
   端點網址）。
2. 貼上金鑰（或填好端點網址）。填好後會自動列出這家供應商或端點可以
   用的模型（端點用 `/models` 或 `/v1/models`，Ollama 用 `/api/tags`；
   Anthropic，包括端點填 `https://api.anthropic.com` 時，用它自己的模型
   清單 API），從選單選；清單裡沒有的可以自行輸入。列不出來時會說明是
   金鑰錯誤、沒有權限還是網址不對。
3. 需要的話勾選「對話中可以切換的模型」，它們會出現在輸入框的模型選單
   （寫進 `harness.yaml` 的 `models`）。
4. 按「測試連線並儲存」。**伺服器會先用新的設定實際連一次模型，連得上
   才儲存**；金鑰打錯、模型名稱不對或連不到伺服器時，會顯示原因，原本
   的設定保持不變。

儲存的內容：

- 模型名稱寫進 `harness.yaml` 的 `model`。
- 金鑰與端點網址存在專案的 `.harness/secrets/env.json`，只有執行
  pyharness 的使用者能讀（權限 600）。網頁上之後只顯示「已設定」，不會
  再顯示內容。
- 存起來的設定在每次啟動時套用，**優先於啟動時的環境變數**；同一個專案
  的 `pyharness chat`、`pyharness run` 也會使用。要回到只用環境變數，
  刪掉 `.harness/secrets/env.json` 再重新啟動。

內建的檔案工具（`read_file`、`write_file` 等）不能存取
`.harness/secrets/`，沙盒也掛載不到它。但 `shell` 的 `run_command` 可以
執行任何指令（讀得到這個檔案，也讀得到環境變數），所以架給別人用的
agent 不建議開啟 `shell`。

清單以外的供應商（litellm 支援的其他服務）仍然用原本的方式：在
`harness.yaml` 寫模型名稱、用環境變數提供金鑰。

### 上傳檔案

上傳的檔案存在這段對話的[工作資料夾](#工作資料夾)底下的 `uploads/`
（不必登入時和以前一樣存在 `workspace/uploads/`）。
[沙盒](#在沙盒裡執行程式)每一輪都把工作資料夾掛載到 `/workspace`，所以
agent 可以直接用 `run_python` 解析，也可以用 `files` 工具讀取。

- 選好檔案就開始上傳，全部上傳完才能送出；只附檔案、不打字也可以送出。
- 送出時，伺服器會在訊息後面加上每個附件的路徑，讓模型知道檔案在哪裡：

  ```
  幫我分析這份報表

  [附件] uploads/十月_業績.xlsx（run_python 裡的路徑：/workspace/uploads/十月_業績.xlsx）
  ```

  網頁上這幾行會顯示成訊息底下的檔案標籤。
- 檔名裡的空白與特殊字元會換成底線，同名的檔案會自動加上 `-2`、`-3`。
- 單一檔案預設最多 50 MB，用 `pyharness web --max-upload-mb 200` 調整。
  檔案邊收邊寫入磁碟，不會整個放進記憶體。
- 上傳的檔案不會自動刪除；同一個工作資料夾的對話共用同一個 `uploads/`。
  唯讀的資料夾不能上傳。
- 上傳只接受帶有特定標頭、來自同一個網站的請求，其他網站無法借用使用者
  的登入狀態上傳檔案。

TypeScript 版的 `harness web` 不支援上傳，網頁上不會出現迴紋針。

管理平台修改 `harness.yaml` 時只改 `model`、`maxTurns` 與 `permissions`
那幾行，其他內容和註解都保持不動。檔案用了錨點（`&`、`*`）等特殊
寫法、無法安全修改時，會請你直接編輯檔案。

伺服器可以執行專案的工具，所以預設只接受本機連線，並拒絕其他網站
送來的請求。要給其他電腦使用，見下一節。

## 部署到伺服器

把 pyharness 架在一台伺服器上，使用者用瀏覽器連線，自己的電腦不需要
安裝 Python。agent 寫的程式在伺服器的[沙盒](#在沙盒裡執行程式)裡執行。

最省事的做法是用 Docker Compose，見[快速部署](#快速部署docker)。以下是
不用 Docker 執行 pyharness、自己安裝與設定的步驟，以及加上 HTTPS 的
方式（兩種做法都適用）。

**1. 安裝**（伺服器需要 Python 3.11 以上與 Docker）

```bash
sudo useradd --create-home harness      # 專用的帳號，不要用 root 執行
sudo usermod -aG docker harness         # 讓它能使用 docker（見下方的安全說明）
sudo -iu harness
python3 -m venv ~/venv
~/venv/bin/pip install "git+https://github.com/xian-ai-1057/AgentHarness.git#subdirectory=python"
```

接著把專案放到伺服器上，依上一節建立沙盒的映像檔，並執行
`pyharness sandbox` 確認可以使用。

**2. 設定管理者密碼並啟動**

```bash
export HARNESS_WEB_PASSWORD='一組夠長的隨機密碼'
export HARNESS_BASE_URL=http://litellm:4000      # 模型設定，見「模型設定」
export HARNESS_API_KEY=sk-...
export HARNESS_MODEL=claude
~/venv/bin/pyharness web -p /srv/my_bot --allowed-host ai.example.com \
    --trusted-proxy 127.0.0.1
```

- **讓其他電腦連線時一定要登入。** 第一次啟動時自動建立管理者帳號
  `admin`，密碼是 `HARNESS_WEB_PASSWORD`；沒有設定時自動產生一組，存在
  專案的 `.harness/secrets/web-password`（只有執行 pyharness 的使用者能讀）。
  啟動訊息只印出這個檔案的位置，不印密碼本身，因為看得到 log 的人不一定
  該是管理者。從舊版（只有一組密碼）升級時，
  原本的密碼就是 admin 的密碼。
- 環境變數只在建立 admin 時使用一次；之後改密碼請在網頁的帳號選單，
  或用 `pyharness user passwd admin`。
- 登入後由管理者在「管理平台 → 成員」或用 `pyharness user add` 新增成員，
  每個人用自己的帳號登入，對話、檔案與記憶各自分開（見
  [帳號與成員](#帳號與成員)、[工作資料夾](#工作資料夾)）。
- 模型的三個環境變數也可以不設定，啟動後
  [在網頁上連接模型](#在網頁上連接模型)（只有管理者能設定）。
- `--allowed-host` 是使用者在瀏覽器網址列輸入的主機名稱（可以重複）。
  沒有指定時，用任何網址連線都接受（還是要登入）。
- `--trusted-proxy` 是反向代理連到 pyharness 的位址（IP 或網段，可以
  重複；或環境變數 `HARNESS_TRUSTED_PROXIES`，逗號分隔）。只有從這些
  位址連進來的請求，才採信 `X-Forwarded-For`（取最右邊不是反向代理的
  那一站當成使用者的 IP）與 `X-Forwarded-Proto`；沒有指定時一律不採信。
- 登入的 cookie 是 HttpOnly、SameSite=Strict；經過 HTTPS（或信任的反向
  代理送來 `X-Forwarded-Proto: https`）時另外加上 Secure。**一定要放在
  HTTPS 後面**，不要讓瀏覽器直接用 http 連到伺服器傳送密碼。

**3. 用反向代理加上 HTTPS**

pyharness 只聽本機，由 nginx（或 Caddy 等）負責 HTTPS。以 nginx 為例：

```nginx
server {
    listen 443 ssl;
    server_name ai.example.com;
    # ssl_certificate ... 依你的憑證設定

    location / {
        proxy_pass http://127.0.0.1:4321;
        proxy_set_header Host $http_host;  # 一定要傳瀏覽器送來的 Host
        proxy_set_header X-Forwarded-Proto $scheme;  # 讓登入的 cookie 加上 Secure
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;  # 使用者的 IP
        proxy_http_version 1.1;
        proxy_buffering off;               # 即時串流回覆（SSE）需要
        proxy_read_timeout 1h;
        client_max_body_size 1m;
    }
}
```

**4. 用 systemd 讓它常駐**

`/etc/systemd/system/harness.service`：

```ini
[Unit]
Description=Agent Harness
After=network-online.target docker.service

[Service]
User=harness
WorkingDirectory=/srv/my_bot
EnvironmentFile=/etc/harness.env
ExecStart=/home/harness/venv/bin/pyharness web --allowed-host ai.example.com --trusted-proxy 127.0.0.1
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

`/etc/harness.env` 放 `HARNESS_WEB_PASSWORD`（第一次啟動時建立 admin 用）、
模型設定等環境變數，權限設成只有 root 與 harness 能讀（`chmod 640`）。

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now harness
```

**安全上要知道的事**

- **能使用 docker 指令，等於擁有主機的 root 權限。** 請用專用帳號執行
  pyharness，不要在這個帳號放其他服務。要更嚴格的話可以改用 rootless
  Docker 或 Podman（`sandbox.command: podman`）。
- **這是單機模式**：帳號存在專案的 `.harness/harness.db`（SQLite，密碼用
  scrypt 加上各自的 salt，登入 token 只存雜湊），資料放在本機的檔案系統。
  每個動作都記得是誰做的、每段對話都有擁有者，存取檢查集中在伺服器的
  一層裡；身分（`AccountStore`）與資料夾權限（`Folders`）各自包成一個小
  介面，之後的企業版可以換成 OIDC 單一登入與 PostgreSQL。
- **成員看不到別人的對話與「我的檔案」**，也不能修改模型連線、全站權限
  與成員；他們「以後都允許」的工具只適用於自己。
- **`run_command` 一律在沙盒裡執行，管理者也一樣**（沒有網路、只掛載
  工作資料夾），沒有沙盒時不提供。確實需要在伺服器上執行時，在
  `harness.yaml` 寫 `web: {hostCommands: true}`：只有管理者在自己的
  「我的檔案」裡才在伺服器上執行（指令本身可以做任何事）；共用資料夾裡
  仍然在沙盒執行。
- **指令與 stdio MCP 伺服器拿不到金鑰**：環境變數裡名稱像金鑰的都會拿掉，
  需要的請寫在 `HARNESS_SHELL_KEEP_ENV` 或 MCP 伺服器的 `env`；平台行程
  設成不可 dump，同一個使用者的程式讀不到它的環境變數。
- **共用資料夾裡的檔案，所有能使用它的人都拿得到**（agent 可以讀裡面的
  任何檔案），上傳的檔案也不會自動刪除。敏感文件請放在自己的「我的
  檔案」，分析完自行清理。
- 登入失敗的限制（見[帳號與成員](#帳號與成員)）只記在記憶體裡，重新
  啟動後歸零；放在網際網路上時，請另外在反向代理加上流量限制，並設定
  `--trusted-proxy`。
- 沙盒裡的程式可以在工作資料夾裡建立捷徑，所以伺服器存取工作資料夾時
  一律不跟著捷徑走；`web_fetch` 不能讀內部網路（見[工作資料夾](#工作資料夾)）。

## 和 TypeScript 版的差異

- **`tools/` 裡有與 `mcpServers` 伺服器同名的 Python 檔時，不啟動那個
  伺服器**，改為直接載入該檔案（見[連接 MCP 伺服器](#連接-mcp-伺服器)）。
- **不會載入 `tools/*.ts`。**
- **Subagents、handoffs、知識庫、ontology、skills、長期記憶、訊息防護、
  對話壓縮與沙盒只有 Python 版支援。** TypeScript 版會忽略 agent 檔案裡的
  `subagents`、`handoffs`、`skills`、`knowledge`、`ontology` 欄位，以及
  `harness.yaml` 的 `knowledge`、`ontology`、`memory`、`guardrails`、
  `compaction`、`sandbox` 區塊，
  所以同一個專案仍然可以用 TypeScript 版執行（只是沒有這些功能；agent
  的 `tools` 列了 `sandbox` 的話，TypeScript 版會因為找不到它而無法載入）。
- **網頁版的帳號與登入、工作資料夾、`--allowed-host`、在網頁上連接模型、
  自動建立助手專案與 Docker Compose 部署只有 Python 版支援。**
  TypeScript 版的內建檔案工具同樣不能存取 `.harness/secrets/`。Python 版壓縮
  過的對話，TypeScript 版會讀取壓縮後的歷史接續。
- 對話紀錄的格式相同，同一個專案的對話可以用任一個版本接續。

## 目前還沒有的功能

- Slack / Telegram 等訊息平台的接口
- 網頁版的企業模式：OIDC 單一登入、PostgreSQL，以及管理者的指令也在
  沙盒裡執行（目前是單機模式，見[帳號與成員](#帳號與成員)）
- 網頁版的「工作中」只列出這次啟動後跑過的對話；更早的對話仍然可以
  在列表裡打開、接著問

## 應用 API

將已發布的團隊 Agent 接到應用後端。每個應用使用獨立金鑰，獨立計算同時執行的任務數。介面提供單次文字任務、查詢與選配的取消功能。請參考 [OpenAPI 3.1 契約](examples/service-api.yaml)及[可執行的 Python 範例](examples/service_client.py)。

1. 在帳號模式用一位成員送審 Agent，由另一位管理者發布給指定群組。建議為應用建立權限範圍明確的群組。
2. 管理者在「管理平台 → Agent → 應用金鑰」選擇已發布版本，確認作者、群組與權限。有效期可設 1 到 90 天，預設 30 天。預設只允許執行與查詢，按需勾選取消權限。伺服器只儲存金鑰摘要，請將首次顯示的金鑰存入應用後端的秘密管理服務。
3. 設定 `AGENT_SERVICE_URL` 為站台根網址，透過秘密管理服務注入 `AGENT_SERVICE_TOKEN`。範例使用專案既有的 aiohttp。部署在其他主機時請使用 HTTPS。範例命令列只放合成測試資料。

```bash
export AGENT_SERVICE_URL="http://127.0.0.1:4321"
python examples/service_client.py demo-001 "請計算 327 + 456，只回答數字。"
```

### 多人共用一個應用

建議簽發時勾選「依使用者隔離任務與檔案」（管理 API 的 `requireSubject: true`），確認回傳 `requireSubject` 為真。應用後端先驗證登入身分，再為每個應用內的每位使用者產生一次 `uuid.uuid4().hex`，妥善保存對應關係，禁止轉用或回收。每次執行、重試、查詢及取消都帶同一個 `X-Harness-Subject`，限 32 位小寫十六進位。範例命令列用 `AGENT_SERVICE_SUBJECT` 傳入單一測試身分。多人服務請逐次呼叫 `await run(base, token, text, request_id, subject=subject)`，勿用全域變數切換身分。

後端須移除外部傳入的同名標頭並自行指定代號，請勿使用真實帳號或個資。持有金鑰者可指定任何代號。隔離只涵蓋任務、重送、取消與私有工作資料夾，群組權限、模型身分與容量仍由整個應用共用。舊金鑰及未勾選者預設應用共用。隔離模式缺少、重複、格式錯誤或共用模式帶入該標頭均回 400。換發保留模式，切換模式請另行簽發。

### 呼叫與重試

- 所有請求使用 `Authorization: Bearer <token>`，請勿混用網頁登入 Cookie。每個應用身分同時只有一把有效金鑰，應用後端須自行核對所屬使用者與任務的關係。不同使用者不可直接共用一把金鑰從瀏覽器呼叫。
- `POST /api/v1/runs` 只接受 JSON `{"text":"問題"}`。每個業務請求產生唯一 `Idempotency-Key`。受理回 202、任務 `id` 與 `Location`。同一應用及使用者範圍內重送相同識別碼和內容回 200 與原任務，變更文字回 409。換發同一應用金鑰後仍可查詢舊結果及去重。重新簽發另一個應用會使用獨立的識別碼範圍。
- `GET /api/v1/runs/{id}` 查狀態。只有 `done` 提供最終 `output`。遇到 `blocked`、`incomplete`、`error`、`stopped` 或 `interrupted` 應檢查工作執行情況。服務重啟不會自動重跑中斷的工具，可能已發生的外部操作需另行對帳。
- `DELETE /api/v1/runs/{id}` 需取消權限，回 202 後請查詢終態。已結束時直接回 200。跨應用或跨隔離使用者查詢或取消回 404，沒有取消權限回 403，無效、過期或已撤銷金鑰回 401。
- 429 表示個別應用已滿，503 代表全站容量不足、停止中或無法登記任務。依 `Retry-After` 等待後使用同一識別碼重試。範例設定 120 秒用戶端期限，逾時不會自動取消後端任務。

### 授權與維運

金鑰綁定一次發布。下架、換版、刪除發布群組或復原舊版後，原金鑰失效。撤銷會要求停止執行中的任務。每次執行只套用發布群組本身的資源授權，未額外聯集「所有人」。既有模型分級、工具規則和容量檢查仍適用。應用無法改選 Agent、工作資料夾、模型或個人技能，沒有跨任務長期記憶。只有同一隔離範圍的任務共用私有工作資料夾。需要人工確認的呼叫會被拒絕，拒絕後模型仍可能回覆說明。

同一應用到期前可用管理平台的「換發」。舊金鑰立即失效，新金鑰沿用同一應用 ID、權限、檔案、任務結果與去重紀錄。換發預設保留原期限，指定 1 到 90 天時從換發起重算，包含已受理的任務。先安排應用端更新，切換空窗可能收到 401。請保存原業務識別碼並用新金鑰查詢。換版、已過期或已撤銷時須另行簽發，先核對未決任務再決定是否重送。

金鑰簽發、換發、撤銷、受理與取消請求可在「稽核紀錄 → 應用串接」查詢。金鑰摘要與去重紀錄存放在 `.harness/harness.db`，對話另存於 `.harness/users/` 下的應用目錄。上線前請規劃保留期限、備份及復原一致性。目前採單一 Web 程序，去重紀錄沒有自動清除。請勿將多程序共用同一資料夾視為分散式任務佇列。

## 多人對話容量與壓測

Python Web 以一個 Workspace 為單位控制執行中回合。預設最多 100 個，帳號模式每人 5 個，本機模式每人上限和總量一致。部署時可用環境變數 `HARNESS_MAX_RUNS` 與 `HARNESS_MAX_RUNS_PER_USER` 調整，應用金鑰上限由 `HARNESS_MAX_RUNS_PER_APP` 控制，預設沿用每人上限。三者須為正整數，改完需重啟。請按實際模型容量調低或提高。多個程序各自計算，這項限制不涵蓋 CLI、獨立評測、模型內部排程或每回合的子呼叫數。

新對話、後續訊息、重試與手動壓縮都占用名額，等候工具核准也會占用。同一對話執行中再送訊息回 409。預設不排隊，個人超額回 429，整體已滿回 503，兩者同時發生時優先回 503。超額請求沒有排入背景，也不會建立空對話。收到明確的容量拒絕時，參考 `Retry-After` 秒數，加上隨機延遲後有限次重試。連線逾時時先確認對話狀態，避免重複執行工具。

要吸收短暫突發流量，可設定 `HARNESS_MAX_QUEUED_RUNS`（預設 0）開啟記憶體佇列。每人或每個應用最多等待 `HARNESS_MAX_QUEUED_PER_OWNER` 筆（預設 5），等待期限為 `HARNESS_QUEUE_TIMEOUT_SECONDS` 秒（預設 30）。重啟後不會自動重送。詳見[等待與取消](../docs/guide/web.md#排隊)及[連續突發測試](benchmarks/README.md#連續突發測試)。

管理者可透過現有登入狀態讀取 `GET /api/admin/capacity`。回傳上限、目前占用、尖峰、累計受理數（含排隊）、各類拒絕次數及慢速 SSE 斷線次數。統計於程序重啟後歸零。單一 SSE 連線若積壓超過 256 個事件，伺服器結束該串流，前端重新連線時會重新讀取對話。這不會停止對話。

在 python/ 目錄安裝開發環境後執行下列指令。測試使用暫存專案、100 個合成成員、各自的登入 Cookie 和 SSE 連線，預先建立 HTTP 連線再同時送出請求。模型替身等所有受理的回合都進入推論階段才一起放行，逐字回傳識別字串。測試檢查回覆與擁有者，並在受理數不符時失敗。

```bash
HARNESS_MAX_RUNS=100 HARNESS_MAX_RUNS_PER_USER=5 python benchmarks/chat.py --requests 100 --expect-accepted 100
HARNESS_MAX_RUNS=100 HARNESS_MAX_RUNS_PER_USER=5 python benchmarks/chat.py --requests 500 --expect-accepted 100
HARNESS_MAX_RUNS=500 HARNESS_MAX_RUNS_PER_USER=5 python benchmarks/chat.py --requests 500 --expect-accepted 500
```

`admissionP95Ms` 是從整批開始到收到 HTTP 回應的 P95，包含被拒絕的請求。`afterReleaseFirstP95Ms` 與 `afterReleaseEndP95Ms` 分別從放行到收到第一段文字與結束事件計算。這是同機、同一 event loop 的應用層測量，排除登入、TCP 握手、真實模型推論和外部工具，不能當作端到端服務水準。500 連線測試需要足夠的開啟檔案額度。
