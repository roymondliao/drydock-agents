# Backend progress 驗收

## CLI 與 MCP

在 repo 根目錄使用已安裝測試相依套件的虛擬環境重跑：

```sh
.venv/bin/python -m pytest -q tests/unit/test_runner.py tests/integration/test_{cli,mcp,resume,recovery}.py
.venv/bin/python -m pytest -q tests/unit/test_runner.py
.venv/bin/python -m pytest -q tests/unit/test_runner.py -k 'backend_selected or backend_callback'
.venv/bin/python -m pytest -q tests/integration/test_worker_profiles.py \
  -k 'backend_progress or parallel_backends or queued_mcp_rounds_keep_their_defaults or invalid_worker_defaults'
.venv/bin/dry-worker start --help
.venv/bin/dry-worker resume --help
```

本機使用 macOS、Python 3.14.8、pytest 9.2.0、FastMCP 4.2.6 與 FastMCP Tasks 4.2.6。CLI 和 MCP 以檔案 gate 控制既有多 backend fixture，測試釋放 gate 前已讀到進度。

Runner、CLI／MCP、resume 與 recovery 回歸為 69 passed。Runner 單獨重跑 23 passed。調整例外區塊後重跑兩項 Core 定向測試，2 passed。多 backend、偏好快照和並行進度的定向組合為 5 passed。Ruff 0.15.5 格式與 lint、ty 0.0.78 和 `git diff --check` 都通過。

- 兩個 CLI 程序並行時，Claude 文字模式先從 stderr 收到 `Backend: Claude Code`，agy 的 `--json --progress` 先收到 `Backend: Antigravity CLI`。agy 的首輪和續接各只印一次，stdout 各可解析為單筆 JSON。兩個 help 只列 `--progress`。
- MCP 的 Claude 與 Codex 並行 task 各以同一 handle 連續取得兩次相同的 `working.statusMessage`。Codex 使用帶 `progressToken` 的呼叫。Claude 續接保留原 session 與 workspace。取消時核對原生程序群組回收，未宣告 Tasks capability 和不可用 backend 仍回原診斷。
- Core 測試確認進度回報失敗後仍產生正常結果、回報被取消時會傳遞取消，以及在 backend、偏好、並行上限或關閉狀態檢查拒絕的輪次不發送通知。

## Claude Code 原生畫面

Reviewer 在 Claude Code **2.1.334** 的隔離 PTY，用暫存 profile、本機 Messages API stub 和 repo 的 `tests/fixtures/entry.py` 執行實際 STDIO MCP server。Stub 回傳一次 `mcp__dry-worker__start` 的 tool use，fixture 暫停 19 秒。進入 `/tasks` 的任務詳情時，畫面顯示：

```text
Status: working · Backend: Claude Code
```

Backend 名稱接在 Status 同一行。同一 task 的四次 `working` 輪詢均回 `statusMessage: "Backend: Claude Code"`，最終 `structuredContent` 為 `status=completed`、`backend=claude`、`exit_code=0`。本次畫面驗收涵蓋原生 `start`；`resume` 的進度與 binding 由上述 STDIO 測試覆蓋。

### 重跑步驟

1. 另開獨立的 Claude Code 2.1.334 互動 session，使用已配置支援 Tasks 的 MCP server。可派一個預期持續至少 10 秒的普通任務，或使用下列 fixture 設定。Fixture 的 `command` 和 `args` 必須指向本機 repo 的絕對路徑，workspace root 使用獨立暫存目錄。
2. 用 `claude --strict-mcp-config --mcp-config <暫存 MCP JSON>` 掛載 fixture，讓主對話呼叫 `dry-worker/start`，傳入 `backend=claude` 和任務文字。若重現隔離 PTY 路徑，使用本機 Messages API stub 回傳相同的 tool use，並把 Claude 的設定目錄指向暫存 profile。
3. 在任務仍執行時輸入 `/tasks` 並打開該任務詳情，核對 Status 行。任務完成後核對最終 backend 和退出碼。Claude Code 的進度取自最近的 `tasks/get` 回覆。[Claude Code MCP task status](https://code.claude.com/docs/en/mcp#report-status-results-and-questions)

```json
{
  "mcpServers": {
    "dry-worker": {
      "command": "/path/to/repo/.venv/bin/python",
      "args": ["/path/to/repo/tests/fixtures/entry.py", "mcp"],
      "env": {
        "DRY_WORKER_WORKSPACE_ROOT": "/path/to/scratch/workspaces",
        "DRY_WORKER_BACKENDS": "claude",
        "FIXTURE_DELAY": "19"
      }
    }
  }
}
```

## 二次 review 重跑

共用名稱由 `worker_display_name` 提供。Init 的顏色與 `Agy` 短名維持原有行為，未知名稱回退為 backend ID。進度隔離沿用有 gate 的 CLI／MCP 測試，既有並行 profile 測試只核對 profile 與 workspace。CLI 文字 stdout 驗證單行 fixture 回覆，model／effort 的預設值可獨立調整。

下列三組依序為 6 passed、13 passed、6 passed。另直接驗證未知 backend 的名稱、進度與 init fallback。Ruff 格式與 lint、ty 和 `git diff --check` 均通過。

```sh
.venv/bin/python -m pytest -q tests/integration/test_worker_profiles.py \
  -k 'backend_progress or parallel_backends_keep_separate_child_profiles or init_pty_markers_and_worker_colors or init_preference_headers_identify_worker'
.venv/bin/python -m pytest -q tests/integration/test_worker_onboarding.py
.venv/bin/python -m pytest -q tests/integration/test_cli.py \
  -k 'progress_help or unsupported_backend_fails_with_stdin_still_open or delivers_directly'
```

## 三次 review 回歸

以 `os.pipe()` 建立實際 stderr pipe，關閉讀端後啟動 CLI。修正前，文字與 `--json --progress` 均輸出回覆後退出 120，純 `--json` 退出 0。進度行改為直接寫入 stderr FD 後，三種模式均退出 0，stdout 保留完整文字回覆或單筆最終 JSON。

```sh
.venv/bin/python -m pytest -q tests/integration/test_cli.py
.venv/bin/python -m pytest -q tests/integration/test_worker_profiles.py \
  -k cli_backend_progress_while_workers_are_running
```

CLI 全組 17 passed，既有並行進度測試 1 passed。Ruff 格式與 lint、ty 和 `git diff --check` 均通過。
