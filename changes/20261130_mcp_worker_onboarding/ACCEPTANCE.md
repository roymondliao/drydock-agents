# TASK-001 驗收紀錄

2026-11-30，macOS。實作使用 lockfile 中的 FastMCP、FastMCP Slim、FastMCP Tasks 4.2.6，以及 MCP、MCP Types 2.3.0。以下分開記錄隔離的 STDIO fixture 與原生 host。

## 隔離的 STDIO 與 CLI

測試使用暫存目錄模擬 OS 帳號根目錄，runner 與 CLI 均走實際設定層。PATH 上只有受測 harness 的替身。MCP client 以實際 JSON-RPC STDIO 往返，表單由測試 client 提交結構化回答，未測 GUI 呈現。

| 驗收項目 | 觀察結果 |
| --- | --- |
| 發現工具、唯讀清單與首次表單 | `server/discover`、`tools/list` 和清單查詢均回傳一般結果。原 `list_backends` 陣列格式維持相容。只有前景 `configure_workers` 回傳 `input_required`，內含 `elicitation/create`。多選欄位以有標題的 enum 顯示可用 worker，送回 `claude`、`codex` 等 ID。 |
| 逐請求能力 | `elicitation: {form: {}}` 和 `elicitation: {}` 均可開表單。只有 form 時，`start` 收到 `-32021`。只有 Tasks、完全未宣告或只宣告 URL mode 時，設定給出 `dry-worker init` 指引。兩種能力同時宣告時，設定仍走前景往返。 |
| 標準接續與重送 | 測試使用新 JSON-RPC ID 重送原 `tools/call`，並帶回 `inputResponses` 與原樣 `requestState`。無狀態、缺回答、錯誤 ID、顯示名稱、重複 ID 與空選均未保存。竄改或把續傳狀態交給其他 server 會收到 `-32602`。有效重送回傳生效清單，檔案 inode 不變。 |
| 取消與中斷 | `cancel`、`decline`、錯誤回答、STDIO 關閉、PATH 移除候選項目均未寫設定檔，worker 啟動計數為零。 |
| 共享清單與派工 | 接受多選後，CLI、另一個 cwd 的既有 MCP server，以及重啟的新 server 讀到同一清單，已設定的重複查詢與設定呼叫均不開表單。等待、保存、重送均無 worker 啟動。送出一次標準 `start` 後，跟進一個 Tasks handle，收到完整結果，啟動計數為一。 |
| 競態 | 表單等待期間由另一個 CLI 行程以 PTY 完成 `dry-worker init`，MCP 接受回合保留 CLI 選擇。兩個 MCP server 並行提交不同選擇時，兩個回合都回傳同一份先寫入的清單。 |
| 回歸契約 | 空 env 還是覆寫磁碟，空陣列仍停用全部，錯誤來源仍回 `backend_selection_invalid`。未指定清單的舊手動 profile 可直接走 required Tasks 的 `start` 與 `resume`，沿用 backend、session ID 與 workspace。既有測試另覆蓋 Tasks 取消、STDIO EOF 回收、未知結果及 CLI 初始化。 |
| Skill 與 runner 分開升級 | 靜態檢查派工 skill。公布原三個工具的舊 runner 走 `list_backends` 和標準派工。公布新工具的 runner 在設定被拒絕或取消後停止該輪，含 CLI fallback。原生 main-agent 執行此分支待獨立驗收。 |

## 原生 host

版本均由原生 binary 的 `--version` 在隔離環境取得。Claude 與 agy 沿用 `plugin_distribution_acceptance.py::session_probes` 的合成模型方式，只送 HTTP 請求到本機 `127.0.0.1`。三家均用暫存 HOME／profile、暫存 MCP 設定與替身 worker。測試未啟動真實登入、未向外部模型送請求，也未蒐集憑證。

| Host | 呼叫入口 | 實際宣告能力 | 使用者介面與接續 |
| --- | --- | --- | --- |
| Claude Code 2.1.332 | `claude -p --verbose --output-format stream-json --no-session-persistence --strict-mcp-config --mcp-config <暫存設定>`。Loopback Messages API 依序回傳兩筆原生 MCP 工具的合成 `tool_use`。 | 三筆 `tools/call` 均在 `_meta` 宣告 `2026-07-28`、`elicitation: {form: {}, url: {}}` 和 `roots.listChanged: true`，無 Tasks extension。 | headless stream-json 沒有顯示可操作表單。收到 `input_required` 後，Claude 自動回送 `cancel`，原設定呼叫以新 RPC ID 接續，原樣回送 `requestState`。工具結果 `status=cancel` 送回合成模型。沒有保存設定或派工。互動表單的呈現和接受選擇仍待驗收。 |
| Codex 0.172.0 | 實跑 `codex app-server`，用暫存 `CODEX_HOME` 註冊 STDIO server、開 ephemeral thread，直接透過 `mcpServer/tool/call` 呼叫兩個新工具。 | 握手 `initialize` 宣告 `2025-06-18` 與 `elicitation: {form: {}, url: {}}`。兩筆實際 `tools/call` 的 `_meta` 含 thread ID 與 progress token，無 2026-07-28 per-request protocol version、form 或 Tasks 宣告。 | 原生 app-server API 收到 `selection_source=unset`，接著收到 `form_unsupported` 與 CLI 指引。沒有表單可呈現或回答，這條入口無法走接續。未測互動 UI。設定檔和 worker workspace 均未建立。 |
| Antigravity CLI（agy）1.5.20 | `agy -p <合成提示> --output-format json --print-timeout 10s`，從暫存 workspace 的 `.agents/mcp_config.json` 載入 server。以 loopback Gemini SSE 要求原生 `call_mcp_tool` 呼叫 `dryworker/configure_workers`，隔離 profile 設定保有 `mcp(*)` deny。 | `server/discover`、`tools/list`、`subscriptions/listen` 的 `_meta` 宣告 `2026-07-28`、`elicitation: {form: {}, url: {}}` 與 `roots.listChanged: true`，無 Tasks extension。沒有 `tools/call`，正式工具請求能力未驗收。 | 原生工具結果回報 `Permission denied for mcp(dryworker/configure_workers). Matches user-configured deny rule.`。拒絕發生在送出 MCP 工具請求前。沒有表單、續傳、保存設定或派工。 |

Claude STDIO 摘要。第一筆 `configure_workers`（RPC 5）回 `resultType=input_required` 和 `inputRequests["worker-selection"].method=elicitation/create`。第二筆（RPC 6）攜帶 `inputResponses={"worker-selection":{"action":"cancel"}}`，tap 比對 `requestState` 完全相同。原生互動 UI、接受選擇與接續派工仍待獨立驗收。 [MCP Elicitation](https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation) · [Multi Round-Trip Requests](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/mrtr)

本機暫存 wire 取樣位於 `/tmp/drydock-native-onboarding.ckGcFUni`。Claude 為 `claude-v_k6pk71/mcp.jsonl`，Codex 為 `mcp.jsonl`，agy 為 `agy-e_nrlwss/mcp.jsonl`。上述標準輸出與工具結果都來自合成提示、替身與隔離設定。

## 重跑隔離驗收

隔離全套 **118 passed、8 skipped**。略過項目為既有 opt-in 原生測試。最後以空白帳號目錄重跑 onboarding 組，**12 passed**。Ruff、ty 與 `git diff --check` 通過。

```sh
env -u DRY_WORKER_TEST_NATIVE_CODEX -u DRY_WORKER_TEST_NATIVE_CLAUDE \
  -u DRY_WORKER_TEST_NATIVE_AGY .venv/bin/python -m pytest -q \
  tests/integration/test_worker_onboarding.py tests/integration/test_mcp.py \
  tests/integration/test_worker_profiles.py tests/integration/test_resume.py
env -u DRY_WORKER_TEST_NATIVE_CODEX -u DRY_WORKER_TEST_NATIVE_CLAUDE \
  -u DRY_WORKER_TEST_NATIVE_AGY .venv/bin/python -m pytest -q
ruff check src tests plugins
ruff format --check src tests plugins
ty check --python .venv src tests plugins
git diff --check
```
