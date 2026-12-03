# LLD：派工期間顯示 backend worker

狀態：設計草案

## 1. 現有接線

CLI 的 `start` 和 `resume` 都經 `_run_round` 驗證請求、等待 `Runner.run`，最後由 `_result` 輸出。MCP 的兩個工具都經 `run_round` 進入同一個 Runner。`_WorkerTasks` 在排隊時保存原始參數與當下的 worker 偏好。FastMCP 負責發出 task handle、處理 `tasks/get` 與回傳最終結果。[CLI](../../src/drydock_agents/interfaces/cli.py#L346) · [MCP 排隊](../../src/drydock_agents/interfaces/mcp_server.py#L118) · [MCP 派工](../../src/drydock_agents/interfaces/mcp_server.py#L326)

`Runner.run` 先解析 backend、檢查 worker 上限並載入偏好，再建立 `TaskResult`。`_perform` 進入準備時，兩種入口即可得知該輪的 backend。[Runner](../../src/drydock_agents/core/runner.py#L91)

## 2. 共用逐輪進度

在 `Runner.run` 加入選填的 keyword-only 參數 `on_backend_selected: Callable[[str], Awaitable[None]] | None = None`，傳給該輪的 `_perform`。解析 backend 並通過派工前的檢查後，在 `_perform` 進入 `PREPARING` 時，以 `TaskResult.backend` 呼叫一次。呼叫端在收到通知時格式化文字，Core 繼續管理原有的狀態轉換。

每輪使用自己的 callback。先期被拒的請求直接回既有診斷。選定後如果準備或啟動失敗，已顯示的名稱仍代表該輪所選的 backend，失敗原因由既有終態診斷回報。

進度屬於即時提示。回報拋出一般例外時，原派工繼續依原本的 deadline、執行和結果流程進行。任務取消仍沿既有路徑傳遞，讓 Runner 回收程序。

CLI、MCP 選擇表單與 init UI 共用 worker 顯示名稱。init UI 保留原有顏色和 Agy 短名。CLI 與 MCP 共用進度訊息格式器。格式為 `Backend: <名稱>`，名稱為 `Claude Code`、`Codex` 或 `Antigravity CLI`。最終 `TaskResult.backend` 繼續使用 `claude`、`codex` 或 `agy`。[共用名稱與格式](../../src/drydock_agents/interfaces/worker_display.py) · [TaskResult](../../src/drydock_agents/core/schemas.py#L163)

## 3. CLI 接線

`start` 和 `resume` 提供 `--progress`，經 `_run_round` 決定是否把 CLI callback 傳給 Runner。啟用時用 `os.write()` 直接把一行 backend 訊息寫入 stderr 的檔案描述符，讓重導向或背景管線能在派工期間讀取。讀端關閉時由 Runner 隔離寫入失敗，避免 Python 結束時重刷緩衝區而退出 120。命令在完成後仍由 `_result` 提供最終結果。[CLI 派工與輸出](../../src/drydock_agents/interfaces/cli.py#L368)

| CLI 模式 | 執行期間 `stderr` | 完成時 `stdout` |
| --- | --- | --- |
| 文字模式 | 預設輸出進度，診斷沿用現有格式 | 原有回覆或狀態 |
| `--json` | 原有診斷，成功且無警告時保持安靜 | 單筆最終 JSON |
| `--json --progress` | 進度及原有診斷 | 單筆最終 JSON |

`--input-format` 繼續只控制 stdin。背景執行時，host 依自己的介面呈現所捕捉的 `stderr`。例如呼叫端可把 `stderr` 導向 log，同時以程式讀取最終 JSON。[既有 CLI 契約測試](../../tests/integration/test_cli.py#L52)

## 4. MCP 接線

在 `start` 和 `resume` 注入 FastMCP `Context`，由共用 `run_round` 建立 callback。選定 backend 時呼叫一次 `await ctx.report_progress(0, message=...)`。使用這個 API 保存文字訊息，省略 `total`。`Context` 由 server 注入，兩個工具繼續公布原有的 `StartRequest`／`ResumeRequest` schema。[MCP 工具註冊](../../src/drydock_agents/interfaces/mcp_server.py#L349) · [FastMCP Context](https://gofastmcp.com/docs/servers/context)

現有 FastMCP Tasks 會保存背景 task 的 backend 訊息。排隊到 Runner 開始準備之前，輪詢可以只有原生 `working`。選定 backend 後，每次回 `working` 都由 FastMCP 提供同一句 `statusMessage`。Claude Code 的 `/tasks` 顯示最近一次輪詢收到的訊息，並決定它在任務詳情中的位置與排版。`working` 等原生狀態、task ID、poll interval、取消路徑與最終工具結果沿用現有行為。[MCP Tasks 規格](https://tasks.extensions.modelcontextprotocol.io/) · [Claude Code 的顯示規則](https://code.claude.com/docs/en/mcp#answer-the-call-with-a-task)

以下節錄輪詢回覆的狀態欄位。實際回覆也包含既有的 task ID、時間戳和 TTL。

```json
{
  "resultType": "complete",
  "status": "working",
  "statusMessage": "Backend: Codex"
}
```

本機 STDIO 探針已確認，使用現有 FastMCP 對背景工作呼叫 `report_progress`，`tasks/get` 會在終態前回傳不同 backend 的訊息。加入 `progressToken` 的對照請求也取得相同結果。Claude Code 互動式畫面列入實作後驗收。

## 5. 驗收矩陣

| 路徑 | 驗收方式 |
| --- | --- |
| Core | 用 fixture 驗證每輪只通知一次已選 backend。覆蓋 start、resume、先期拒絕、併發，以及回報失敗後的既有結果與取消行為。 |
| CLI | 在 fixture 還保持執行時讀取 `stderr`，確認 `start` 和 `resume` 各顯示一次 backend。比較文字、`--json` 和 `--json --progress`，驗證各自的最終輸出和退出碼。 |
| MCP | 沿用 STDIO Task 測試 client。有控制地延長 fixture 執行，從同一 handle 連續輪詢兩次 `working`，核對兩次 `statusMessage` 都是同一個 backend 名稱。核對最終 `structuredContent.backend`、resume binding、取消與缺少 Tasks capability 的既有結果。 |
| 併發 | 各入口同時執行至少兩個不同 backend，核對每個程序或 task 的進度與最終 backend。 |
| Claude Code | 在互動式 `/tasks` 開啟執行中的 `dry-worker/start` 或 `dry-worker/resume`，記錄 host 版本、可見的 backend 訊息與最終結果。STDIO 驗證證明協定欄位，這一步核對 host 實際呈現。 |
