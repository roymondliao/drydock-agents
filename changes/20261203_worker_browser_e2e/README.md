# Feature request：讓 sandbox 內的 worker 執行本機瀏覽器 E2E

狀態：需求草案

## 問題

Coding worker 需要在同一輪修改程式、執行瀏覽器 E2E、讀取失敗結果，再修正並重跑。現有 `workspace_access` 可授權 worktree、暫存目錄、外部 runtime 路徑及指定測試指令。測試指令目前由 Claude Code adapter 轉成原生 Bash 核准規則。測試能否啟動瀏覽器及連線到本機 app，仍由各 harness 的原生 sandbox 決定。[權限請求](../../src/drydock_agents/core/schemas.py#L58) · [Claude Code adapter](../../src/drydock_agents/adapters/claude/workspace_access.py#L37)

在 macOS 使用 Codex 0.172.0 和 Drydock 產生的 sandbox 參數實測，開啟本機連線後可以綁定 port 並連到 `127.0.0.1`，但 Chromium 仍在註冊 Mach port 時被拒絕。同一支 Playwright 測試在 host 可讀取本機測試頁。這次實測涵蓋 Codex。[Codex sandbox 參數](../../src/drydock_agents/adapters/codex/workspace_access.py#L129)

## 派工介面

Main agent 以逐輪的瀏覽器選項啟用功能，並提供本輪授權的 worktree 和測試 `argv`。`start` 和 `resume` 採用相同介面。預設停用，續接時由呼叫端重新指定需要的選項。

| 入口 | 本輪選項 |
| --- | --- |
| CLI | `--browser --worktree /projects/my-app-fix --test-argv-json '["pnpm", "run", "test:e2e"]'` |
| MCP | `browser: true`、`workspace_access.worktree: "/projects/my-app-fix"`、`workspace_access.test_argv: ["pnpm", "run", "test:e2e"]` |

CLI 沿用 `--test-argv-json`，MCP 沿用 `workspace_access.test_argv`。新增的欄位與既有 workspace 授權一併驗證。未開啟瀏覽器模式的任務沿用原有派工與測試權限行為。`--web` 獨立處理網頁工具權限。

## 功能需求

1. **共用測試入口。** Worker 從自己的原生 sandbox 呼叫 Drydock 提供的固定入口，在同一輪取得 E2E 結果，修正後可再次呼叫。Drydock 提供固定的入口與原生 CLI 接線，各 adapter 依 harness 套用對應的權限。原生接線在 LLD 前以實際 harness 驗證。
2. **逐輪綁定測試範圍。** Drydock 在派工前驗證 worktree、測試 `argv` 和 runner，將測試指令綁定到當輪及該 worktree。Main agent 可依專案提供不同指令，包含其套件管理器、語言或測試入口。Worker 呼叫固定入口時，只能執行當輪綁定的指令。授權隨當輪結束或取消失效。
3. **共用隔離 runner。** Runner 從本輪 worktree 執行已綁定的 `argv`，讓專案的測試設定啟動 app 和 Chromium 並產生報告。Worker 的原生 sandbox 維持啟用，瀏覽器及測試程序受 runner 的隔離限制。本機測試應可使用 runner 內的 loopback，瀏覽器選項本身只授予本機測試所需能力。
4. **回傳可驗證的結果。** 每次測試回傳結果、退出碼，以及可用的日誌與 trace 路徑。CLI 與 MCP 的最終結果採用相同語意，能辨別測試通過、失敗、未執行或執行逾時。缺少必要欄位，或目前的 harness 與環境無法提供固定入口時，在派工前回報具體原因。

## 驗收條件

- [ ] 從 Codex、Claude Code 和 Agy 的原生 sandbox 各自呼叫固定入口。測試隔離環境內的本機 app，確認 worker 讀到結果、修正 worktree 後能在同一輪重跑。涵蓋先前 Chromium 啟動受阻的 macOS Codex 組合。
- [ ] CLI 和 MCP 各驗證 `start` 及 `resume`。以兩個使用不同測試指令的 worktree 派工，核對 runner 的實際工作目錄、`argv`、退出碼及測試產物。
- [ ] 驗證缺少 worktree 或 `test_argv`、runner 不可用及 harness 無法呼叫入口時，兩個入口都會在 worker 開始前提供診斷。未啟用 `browser` 時，普通派工與既有 `test_argv` 行為符合回歸測試。
- [ ] 以兩輪並行派工驗證測試範圍隔離。驗證 worker 嘗試更換測試指令、跨輪使用入口，以及取消或逾時後重用授權皆被拒絕，且該輪測試程序會回收。
