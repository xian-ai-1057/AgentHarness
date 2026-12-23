# 雙卡推論與 Agent 端到端驗收

先跑 [Web 容量測試](../README.md#多人對話容量與壓測)，再到獨立 GPU 測試環境量測 vLLM。兩者不能相加當作端到端 P95。上線前需用真實的測試用 Agent 串接候選部署，確認權限、工具呼叫、長對話與取消行為。

## 團隊版本負載

在 `python/` 使用下列指令。加上 `--team` 會以臨時帳號透過 Web API 送審、由另一位管理者發布，再用 100 個不同成員呼叫同一版本。確認模型收到已核可的指示，回覆只送給各自的擁有者。移除該參數可測一般專案 Agent。

```bash
export HARNESS_MAX_RUNS=100 HARNESS_MAX_RUNS_PER_USER=5
python benchmarks/chat.py --team --requests 100 --expect-accepted 100
python benchmarks/chat.py --team --requests 500 --expect-accepted 100
```

測量開始前先建立連線及發布版本。受理延遲包含被拒絕的請求，另列狀態碼與完成數。假模型等所有已受理的呼叫進入後才同時釋放。此測試只涵蓋 Web、授權與串流開銷，未計入真實推論或冷連線建立時間。

`admissionP95Ms` 包含拒絕回應。`batchToFirstP95Ms` 與 `batchToEndP95Ms` 只量測成功受理的對話，依每筆從批次送出至收到首段文字、回合完成的時間計算，包含等待同批模型放行。應用模式只有完成時間。另列 `afterRelease` 開頭的數值協助定位放行後的開銷，不能把不同階段的 P95 相加當成總延遲。

## 單一應用併發

`--service` 使用一組臨時應用金鑰，送出多個不同的業務請求並逐筆輪詢驗證文字結果。只有一個應用身分，`--users` 在此模式不生效。沿用預連線和假模型條件。放行後至取得答案的延遲包含查詢開銷，沒有 SSE 或模型首字數據。

```bash
export HARNESS_MAX_RUNS=100 HARNESS_MAX_RUNS_PER_APP=100
python benchmarks/chat.py --service --requests 100 --expect-accepted 100
python benchmarks/chat.py --service --requests 500 --expect-accepted 100
```

這是隔離測試參數。若單一應用可占滿所有容量，其他聊天使用者會收到 503。共用部署請依實際流量調低應用上限。

## 驗證第一輪分級與負載

一般、`--team` 和 `--service` 模式都能加上 `--classified`。測試站台把輸入最低等級設為機密，只有 `synthetic-local` 能接收。腳本逐次統計實際派送的模型，若有其他模型被呼叫便報錯。使用相同上限交錯測量開關分級的結果，避免只比較不同時間或不同負載的單次數字。

```bash
export HARNESS_MAX_RUNS=100 HARNESS_MAX_RUNS_PER_USER=5
python benchmarks/chat.py --team --classified --requests 100 --expect-accepted 100
python benchmarks/chat.py --team --classified --requests 500 --expect-accepted 100
```

## 連續突發測試

每批同時送出 500 筆，100 筆進入假模型、400 筆等待。先等本批受理完成及前 100 筆進入模型再放行，每次模擬推論另等 50 ms。重用同一服務與預先建立的連線，上一批完成後才開始下一批，逐批驗證回覆、身分、分級路由、尖峰及名額釋放。每列 P95 只代表該批。這項測試不涵蓋長時間持續到達、真實 GPU 或外部工具。

```bash
(
  export HARNESS_MAX_RUNS=100 HARNESS_MAX_RUNS_PER_USER=5
  export HARNESS_MAX_QUEUED_RUNS=400 HARNESS_MAX_QUEUED_PER_OWNER=5 HARNESS_QUEUE_TIMEOUT_SECONDS=30
  python benchmarks/chat.py --team --classified --requests 500 --expect-accepted 500 --expect-peak 100 --delay-ms 50 --rounds 10
  # 僅限隔離測試。讓單一應用占滿所有執行與等待名額。
  export HARNESS_MAX_RUNS_PER_APP=100 HARNESS_MAX_QUEUED_PER_OWNER=400
  python benchmarks/chat.py --service --classified --requests 500 --expect-accepted 500 --expect-peak 100 --delay-ms 50 --rounds 10
)
```

搭配 `--service --rotate` 可測試換鑰。每批首輪模型呼叫到齊後換發同一應用金鑰，確認舊金鑰查詢回 401，再以新金鑰重送每一筆已受理請求。每筆都須回 200 及原任務 ID，最後核對每個請求只推論一次。重送次數另記在 `rotationReplays`，批次耗時包含換發和重送，不宜直接當作正常回應時間。也可合併 `--drain` 測試暫停受理時換發。

在上述指令加上 `--drain` 做維護演練。每批先確認執行數與排隊數，透過管理者 API 暫停受理，驗證新回合被拒，再放行模型。所有已受理請求都要完成且各執行一次。清空後再次確認仍拒絕新回合，最後恢復受理。每批兩次拒絕另記在 `maintenanceProbes`，不計入原有請求的狀態分布。批次時間包含暫停操作，請與一般效能測試分開。

## 固定測試條件

兩張 GPU 在同一台主機。先比較 vLLM 內建的兩個 Data Parallel 副本與單一 Tensor Parallel 雙卡模型，兩組輪流獨占相同的 GPU，不同時啟動。先確定單卡載入後可用 KV cache 足以容納目標工作量。FP8 權重量化不代表 KV cache 也採用 FP8。每次記錄 GPU、互連拓樸、驅動程式、映像 digest、vLLM 版本、模型 revision、量化方式、tokenizer、chat template、context、prefix caching 和啟動時公布的 KV cache 容量。

使用核可、已預先下載的 Gemma 4 31B FP8 checkpoint。確認模型設定包含與實際權重相符的量化資訊，腳本不重新量化也不代選 checkpoint。將 `MODEL_DIR` 指向該目錄，`GEMMA_TEMPLATE` 指向與同版 vLLM 配套的 Gemma 4 tool chat template。先在隔離環境確認兩張可見的卡、套件和 CLI 參數相容。預設只印命令。

```bash
export MODEL_DIR=/models/gemma-4-31b-fp8
export GEMMA_TEMPLATE=/opt/vllm/examples/tool_chat_template_gemma4.jinja
bash benchmarks/gemma-vllm.sh serve dp2
bash benchmarks/gemma-vllm.sh bench dp2
```

## 執行與判定

在兩個終端機透過秘密管理服務注入同一個測試用 `VLLM_API_KEY`，設定核定的 `VLLM_VERSION`，在壓測端另設 `MODEL_REVISION` 為固定的權重版本識別碼。兩端使用相同的絕對模型路徑及模板。壓測環境需有 Python 3.11 以上、同版 vLLM 和 `prometheus-client`。將上述兩條命令分別加上 `--run`，等服務就緒再開始壓測。停止第一組，確認 GPU 釋放後換成 `tp2` 重跑。`bench` 會核對服務引擎數，仍須從啟動紀錄確認每個引擎實際使用的 GPU、TP 大小及載入的權重。服務只綁定 loopback；API key 不能保護 vLLM 的所有管理端點，請勿將 8000 直接公開。容器部署須另設隔離網路與受控入口。

先用 2048 輸入、256 輸出與 16384 context 做合成基準。再以 `INPUT_LEN`、`OUTPUT_LEN` 及 `MAX_MODEL_LEN` 代入真實流量的 P50 與 P95 長度，預留 chat template 與工具定義空間。以 `CONCURRENCY` 依序測 1、10、25、50、100，`REQUESTS=500` 表示總請求數，並非同時推論 500 次。測試集、暖機與版本固定，每組至少三次並保留所有失敗。結果預設保存在家目錄下的 agent-harness-bench。比較完成率、TTFT、TPOT、端到端延遲、輸出 tokens/s、等待佇列、KV cache 使用與 preemption。出現 OOM、持續排隊、錯誤率或延遲超出已約定門檻時，降低併發並重測。

### 收集與比較兩種拓樸

只在獨占的測試站執行。預設使用 8000，換埠時兩端都設相同的 `BENCH_PORT`。每個版本及輸入輸出組合建立一個新的空目錄，兩種拓樸共用它。固定輸出至少兩個 token 才能量測 TPOT。先做小規模試跑，試跑資料另存。下例以每個級距 500 筆、三輪為例，確認資源足夠後才逐級加壓。

```bash
# 在 python/ 執行。先設定上面的環境變數，另開終端機啟動同一拓樸。
export RESULT_DIR="$(mktemp -d "$HOME/gemma-ab-XXXXXXXX")"
export REQUESTS=500 INPUT_LEN=2048 OUTPUT_LEN=256 MAX_MODEL_LEN=16384
run_levels() (
  set -eu
  for c in 1 10 25 50 100; do
    for round in 1 2 3; do
      CONCURRENCY="$c" bash benchmarks/gemma-vllm.sh bench "$1" --run
    done
  done
)
run_levels dp2
# DP2 測完後另行停機，核對 GPU 已釋放。等 TP2 服務就緒，再執行接下來兩行。
run_levels tp2
python benchmarks/vllm_report.py "$RESULT_DIR"
```

每輪會建立獨立子目錄。測試前檢查未帶金鑰無法存取模型、版本、模型代號與路徑、context、空閒狀態及引擎編號。使用 [vLLM 的 Prometheus 指標](https://docs.vllm.ai/en/stable/usage/metrics/) 核對 DP2 的 0、1 與 TP2 的 0。若核定版本不提供相同指標或欄位，應先核對該版定義。引擎數無法證明 TP 大小，單卡單引擎也可能顯示 0。revision 是操作者填寫的識別碼，模板摘要來自壓測端，兩者均須與部署紀錄核對。

- `result.json` 保留 [vllm bench serve](https://docs.vllm.ai/en/stable/cli/bench/serve/) 原始結果。缺少必要欄位、有失敗請求、總輸出 token 數不符固定長度或無有效延遲時皆回非零。請核對 tokenizer、串流 usage 與模型停止條件，勿把短輸出視為吞吐改善。
- `monitor.json` 記錄階段、通過與否、引擎計數差及觀測峰值。執行前、約每秒及退出後取樣，包含暖機與服務探測。短尖峰可能漏掉。執行、等待為同一次取樣的各引擎合計，KV 為各引擎觀測到的最高比例。完成數含不同結束原因，只用於交叉核對，正式成功數以原始結果為準。並行大於 1 時要求兩個副本都觀察到完成紀錄。計數器下降、監測失敗或退出時仍在排隊或執行，該輪驗證失敗。
- 離線報告要求每個級距兩組各至少三輪、輪數相同、版本、模板、模型路徑、負載及輸入總量一致。若只做局部比較可指定 `--levels 50 100`。重複 ID、未完成目錄和失敗輪會阻止彙整。保留失敗資料，排除原因後在新批次重跑。資料夾含本機路徑與模型資訊，請留在受控環境。
- `medianOfRuns` 是每輪統計值的中位數，`worstRunP99Ms` 是各輪 P99 中最慢的一輪。兩者都不同於所有請求合併後的 P99。報告列出各組觀測值，服務門檻與部署決策需另行確認。

接入同主機的 Python Web 時設定 `HARNESS_BASE_URL=http://127.0.0.1:8000/v1`、`HARNESS_MODEL=gemma-4-31b-fp8`，以秘密管理服務注入 `HARNESS_API_KEY`。保留既有模型分級與帳號授權。用多帳號驗證一般串流、RAG、MCP 工具、需要核准與拒絕的動作，以及超載後復原。另驗證不帶憑證無法呼叫模型。合成隨機 token 測試無法證明工具或引用品質。若兩組都達到實際服務門檻，再依完成吞吐量及尾延遲選擇部署組態。同機雙卡仍有單主機故障風險。

參考 [Gemma 4 recipe](https://docs.vllm.ai/projects/recipes/en/stable/Google/Gemma4.html)、[Data Parallel](https://docs.vllm.ai/en/stable/serving/data_parallel_deployment/)、[bench serve](https://docs.vllm.ai/en/stable/cli/bench/serve/) 與 [vLLM 安全邊界](https://docs.vllm.ai/en/stable/usage/security/)。

## 獨立 Web 程序的端到端測試

`endpoint.py` 會建立臨時專案和帳號，啟動額外的 Python Web 程序，透過 API 送審、核准並建立團隊 Agent 和測試應用。使用實際模型串流，強制比對中台模型清單與輸入分級。只送合成的六位數字回傳題，不會讀取既有站台、實際帳戶或對話。關站後移除臨時專案，請另存輸出。負載端和 Web 程序仍共用同一台主機。

先確認 `127.0.0.1` 指定埠是隔離測試用的 OpenAI 相容端點，提供 `/v1/models` 與 `/v1/chat/completions`。以秘密管理服務注入該端點專用的 `HARNESS_API_KEY`。在 python/ 執行，省略 `--run` 只預覽參數。模型代號填服務公開的名稱，預設為 `gemma-4-31b-fp8`。僅供隔離環境使用的測試上限如下。

```bash
# 先驗證各一筆，確認有足夠資源再逐步增加流量
python benchmarks/endpoint.py --port 8000 --web 1 --api 1 --run
(
  export HARNESS_MAX_RUNS=100 HARNESS_MAX_RUNS_PER_APP=80
  export HARNESS_MAX_QUEUED_RUNS=400 HARNESS_MAX_QUEUED_PER_OWNER=400
  export HARNESS_QUEUE_TIMEOUT_SECONDS=60
  python benchmarks/endpoint.py --web 100 --api 0 --timeout 180 \
    --min-peak 100 --recovery-timeout 60 --run
  python benchmarks/endpoint.py --web 100 --api 400 --timeout 180 \
    --min-peak 100 --recovery-timeout 60 --run
)
```

每個 Web 請求使用不同帳號和 SSE 連線。API 請求共用一個應用，透過最長等待 10 秒的 GET 取回結果。每次同批送出 1 到 500 筆，先建立連線，不重送失敗請求。單一應用有機會占滿整個等待佇列，正式站台需調低每個身分上限。預留足夠的檔案描述符，確認 Web、模型服務和測試程序均可開啟所需連線。

### 如何判斷突發後能否恢復

`--min-peak 100` 要求原批次的 `capacity.peak` 至少為 100。這是 Web 同時持有執行名額的回合數，包含等待模型的時間。GPU 同時推論數仍須看 vLLM。省略或設為 0 會略過最低峰值檢查。

`--recovery-timeout 60` 讓測試程序在原批次所有請求收到結果或逾時後，另外用最多 60 秒驗證服務。這是測試參數範例，正式門檻請依服務要求設定。省略或設為 0 不送額外請求。

1. 先保存原批次的 `capacity`，等待 `active` 和 `queued` 同為 0。每 100 ms 複查一次，`recovery.idleAfterMs` 記錄首次觀察到清空的耗時。
2. 只測有使用的入口，依序各送一題新數字。Web 用另一個預連線帳號，API 沿用原應用並改用新的冪等鍵。每題後確認名額已釋放。這些請求另列於 `recovery.probes`，不計入批次峰值、延遲或吞吐。
3. `recovery.elapsedMs` 從原批次結束算起，包含清空、回答和再次釋放的時間。只在 `recovery.status` 為 `verified` 時代表驗證成功。超過總時限為 `timeout`，個別題目仍受 `--timeout` 限制。即使恢復成功，原批次若失敗或峰值不足仍會回傳 `passed: false` 並以非零代碼結束。

逐入口回報 POST 狀態分布、任務結果與毫秒 P50、P95、P99。`admissionMs` 計算成功受理的時間，`firstMs` 計算收到 SSE 第一段文字的時間，`lastMs` 計算正常結束的串流收到最後一段非空文字的時間，API 輪詢沒有這兩項數據。`endMs` 涵蓋有完整答案的請求，包含答錯數字。各請求的延遲從該筆開始送出時計算。`correctPerSecond` 以原批次答對數除以整批耗時 `seconds`，另須核對拒絕和錯誤筆數。拒絕、錯誤、回覆不符或超時會以非零代碼結束。需一起檢查結果分布、`capacity.peak`、等待數和逾時，並對照 vLLM 實際排程。送出 100 筆不保證有 100 筆同時推論。數字題只檢查傳輸、身分和短回答，長上下文、工具和 RAG 需另測。
