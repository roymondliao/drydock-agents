# Feature request：派工期間顯示 backend worker

狀態：已實作，重跑步驟與結果見 [ACCEPTANCE](ACCEPTANCE.md)

## 問題

Claude Code 的 `/tasks` 會顯示 `dry-worker/start`、任務狀態、執行時間及 task ID。同時派給不同 worker 時，進入任務詳情仍看不到該輪選到哪個 backend。直接呼叫 `dry-worker` CLI 時，也要等指令結束後才能從 JSON 結果讀到 `backend`。[MCP 派工入口](../../src/drydock_agents/interfaces/mcp_server.py#L291) · [CLI 結果輸出](../../src/drydock_agents/interfaces/cli.py#L85)

## 功能需求

1. **從派工開始顯示 backend。** CLI 和 MCP 都使用 Runner 已解析的 `backend`。`start` 和 `resume` 適用同一規則，涵蓋 Claude Code（`claude`）、Codex（`codex`）及 Antigravity CLI（`agy`）。訊息格式為 `Backend: <名稱>`。請求遭拒時沿用既有的錯誤診斷。
2. **CLI 在選定 worker 後顯示一次。** 文字模式在準備 worker 前把 `Backend: Codex` 這類訊息寫到 `stderr`。`--json` 使用 `--progress` 選擇接收訊息。`stdout` 繼續提供原有文字回覆或單筆最終 JSON，`--json` 單獨使用時維持既有診斷輸出。
3. **MCP 透過標準任務狀態顯示訊息。** 選定 worker 後，`tasks/get` 在 `working` 期間持續回傳相同的 `statusMessage`。Claude Code 決定 `/tasks` 的排版與訊息位置，也負責顯示任務狀態。工具名稱和最終工具結果沿用既有契約。[Claude Code 的 MCP 任務狀態](https://code.claude.com/docs/en/mcp#answer-the-call-with-a-task)

## 設計與實作任務

[LLD](LLD.md) 定義 Runner 事件、CLI 輸出、MCP `statusMessage` 與驗收矩陣。

| 任務 | 交付範圍 | 前置任務 |
| --- | --- | --- |
| [TASK-001](TASK-001-runner-progress.md) | Runner 逐輪進度事件與共用訊息格式 | — |
| [TASK-002](TASK-002-cli-progress.md) | CLI 即時進度與 JSON 輸出相容性 | TASK-001 |
| [TASK-003](TASK-003-mcp-task-status.md) | MCP `tasks/get` 進度與協定驗證 | TASK-001 |
| [TASK-004](TASK-004-host-acceptance.md) | 跨入口驗收、Claude Code 畫面及使用文件 | TASK-002、TASK-003 |

## 驗收條件

- [x] 用可控制執行時間的 worker 驗證 CLI 的 `start` 和 `resume` 在完成前從 `stderr` 各顯示一次正確的 backend 訊息。`--json --progress` 的 `stdout` 可解析為單筆最終 JSON，單獨使用 `--json` 的成功輸出符合既有測試。
- [x] 驗證 MCP 的 `start` 和 `resume` 回傳既有 task handle，且選定 backend 後，連續兩次 `tasks/get` 都提供相同的 `Backend: <名稱>`。任務完成後仍可從最終結果讀取同一個 `backend`。
- [x] 同時派給兩個不同 backend，確認每個 CLI 程序和 MCP task 都顯示自己的 backend。再用無效或不可用的 backend 驗證既有診斷。
- [x] 在 Claude Code 的互動式 `/tasks` 打開仍在執行的任務，確認 backend 名稱出現在任務詳情。記錄實測的 host 版本及畫面。
