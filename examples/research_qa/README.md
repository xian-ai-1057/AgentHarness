# 主題研究問答

輸入研究主題、上傳參考檔案（選填），再列出要回答的問題。平台會逐題用 AgentHarness 的 `web_search` 搜尋網路、用 `web_fetch` 讀前幾篇全文，並從上傳的檔案挑出相關段落，再請模型依這些來源回答。每個重點都會附上來源編號。

## 啟動

```bash
cd python
uv sync --extra pdf
uv run --extra pdf python ../examples/research_qa/server.py   # http://127.0.0.1:8790
```

模型與搜尋服務沿用 AgentHarness 的環境變數設定。模型用 `HARNESS_MODEL`，連自架端點時再加 `HARNESS_BASE_URL` 與 `HARNESS_API_KEY`。搜尋服務用 `HARNESS_WEB_SEARCH`，或設定 `TAVILY_API_KEY`、`BRAVE_API_KEY`、`SEARXNG_URL` 其中一個，詳見 [網頁搜尋](../../docs/guide/builtin-tools.md#網頁搜尋)。沒有設定搜尋服務時會用 DuckDuckGo，只適合試用。

## 檔案

| 檔案 | 內容 |
|---|---|
| `server.py` | 唯一的 API 接口 `POST /research`，另外在 `/` 提供前端頁面 |
| `research.py` | 逐題研究的流程、鎖定的輸出格式與檢查 |
| `parse_files.py` | 把 PDF、Word、PowerPoint、Excel、純文字讀成段落，並依問題挑出相關段落 |
| `index.html` | 前端頁面，單一 HTML 檔，不需要 build |
| `test_research_qa.py` | 離線測試，搜尋、讀網頁與模型都換成假的 |

## `POST /research`

請求格式是 `multipart/form-data`：

- `request`：JSON 字串，例如 `{"topic": "…", "questions": ["…"], "style": "…", "max_results": 8, "fetch_count": 3}`
- `files`：上傳的檔案，可以有多個

回應是 `application/x-ndjson`，一行一個事件，前端收到一行就更新一次畫面。

```json
{"type": "progress", "index": 0, "message": "搜尋「銀行 AI 客服」"}
{"type": "answer", "index": 0, "answer": {"summary": "…", "points": [{"text": "…", "sources": [1]}], "missing": []}, "sources": [{"n": 1, "kind": "web", "title": "…", "url": "…", "location": "", "excerpt": "…", "key": "…"}], "queries": ["…"]}
{"type": "error", "index": 1, "message": "模型兩次的輸出都不符合格式"}
{"type": "done"}
```

輸入有誤時，伺服器回 422 和 `{"detail": "…"}`。

## 回答格式是鎖定的

模型的輸出固定是 `research.ANSWER_SCHEMA`，包含 `summary`、`points[{text, sources}]`、`missing` 三個欄位，畫面也是照這三個欄位顯示。

- 呼叫模型時用 `response_format` 送出這份 JSON schema。輸出格式的規則放在 system prompt 裡，使用者改不到。
- 使用者只能改「回答風格」，也就是語氣、長度和用詞。風格文字會放在 `<style>` 區塊裡，並註明它不能改變輸出規則。
- 回來的輸出會用 pydantic 檢查。第一次不符合格式時，會把錯誤告訴模型再試一次；兩次都失敗，這一題就回 `error` 事件，其他題照常回答。
- 模型引用了不存在的來源編號時，那個編號會被拿掉。

## 測試

```bash
cd python
uv run --extra dev --extra pdf pytest -c pyproject.toml --rootdir . ../examples/research_qa
```
