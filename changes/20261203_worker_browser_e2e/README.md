# Feature request：讓 sandbox 內的 worker 執行本機瀏覽器 E2E

CLI 與 MCP 現已使用 host runner 執行專案的測試指令。三家原生 worker 已在 macOS 完成實測。[驗收矩陣](ACCEPTANCE.md#task-008)

## 目前需求

User 授權 main agent 使用具備專案 E2E 執行權限的 Drydock 入口。Main agent 每輪指定 worktree 和一條測試命令。CLI 模式由當次 Drydock 程序執行；stdio MCP 模式由 host 應用程式啟動的 Drydock server 執行。註冊 MCP 或傳入 browser 旗標本身不會提升程序權限。

Worker 繼續在原生 sandbox 編輯專案，透過本輪固定入口要求 Drydock 在 host 執行測試。授權包含當時 worktree 中的 scripts、測試與子程序，並使用執行端可用的檔案、環境與網路。專案自行提供依賴、瀏覽器、服務與測試設定。

## 各 harness 的原生 CLI 設定

本機 Playwright E2E 涉及指令核准、檔案存取、本機連線和 Chromium 啟動。共用 runner 的探針使用逐輪的暫存目錄傳送請求與結果，worker 只需要執行固定入口並存取該目錄。專案的測試 `argv` 由 runner 在授權的 worktree 執行。

### Codex 0.172.0

- **固定入口。** 透過 `-c` 逐輪指定具名 permission profile。沿用 `default_permissions`、`permissions.<profile>.extends=":workspace"` 和 `permissions.<profile>.workspace_roots`，授權當輪的 worktree 與暫存目錄。探針用 `/bin/sh` 執行可讀取的 launcher，在 worker 的網路停用時，仍能透過暫存目錄呼叫固定入口。[Codex adapter 的逐輪權限](../../src/drydock_agents/adapters/codex/workspace_access.py#L129)
- **本機網路。** 直接從 sandbox 連線時，可用 `--enable network_proxy` 和 `-c` 傳入 profile 的 `network.enabled=true`、`network.allow_local_binding=true` 與適用的 domain allowlist。這些設定適用於整個 profile。macOS 實測能綁定 port 並連到 `127.0.0.1`，Chromium 仍在註冊 Mach port 時收到 `Permission denied (1100)`。[Codex 網路權限](https://learn.chatgpt.com/docs/permissions#network-permissions)

### Claude Code 2.1.335

- **固定入口。** 透過 `--allowedTools 'Bash(/bin/sh /path/to/request.sh)'` 核准完整指令，並透過 `--settings` 的 `sandbox.filesystem.allowWrite` 授權 runner 通信所需的暫存目錄。現有 adapter 會把 `test_argv` 轉成精確 Bash 規則；browser 模式需要核准固定入口，專案測試指令交由 runner 執行。[Claude Code adapter 的指令核准](../../src/drydock_agents/adapters/claude/workspace_access.py#L37) · [Claude Code sandbox 設定](https://code.claude.com/docs/en/sandboxing)
- **本機網路。** 直接從 Bash sandbox 測試時，可透過 `--settings` 傳入 `sandbox.enabled=true` 和 `sandbox.network.allowLocalBinding=true`，讓 macOS 上的指令綁定 port 並連線到 localhost。探針採用這組設定，Chromium 仍在註冊 Mach port 時收到 `Permission denied (1100)`。[Claude Code 的 localhost 設定](https://code.claude.com/docs/en/sandboxing#a-command-fails-to-reach-a-server-on-localhost)

### Agy 1.5.22

- **固定入口。** 使用 `--sandbox`，透過 `--settings` 的 `permissions.allow` 加入固定指令規則。字面 `command(...)` 規則採用前綴匹配，探針用 `command(regex:...)` 加上 `^`、`$` 做完整比對。沿用 `write_file(<worktree>)`、`write_file(<temp_dir>)` 和 `read_file(<runtime_dir>)` 授權所需目錄；放在工作目錄外的 launcher 可透過 runtime 目錄唯讀提供。[Agy CLI 權限規則](https://antigravity.google/docs/permissions/?tab=cli#supported-cli-actions-and-matching-rules) · [Agy adapter 的目錄授權](../../src/drydock_agents/adapters/agy/workspace_access.py#L103)
- **本機網路。** Agy CLI 的 `read_url(...)` allow 規則可加入 sandbox 的 outbound allowlist。目前 Drydock 在 `web=false` 時加入 `read_url(*)` deny。用現有 dry-mode 設定直接跑 Playwright 時，Chromium 和本機 server 均成功啟動，開啟 `127.0.0.1` 時收到 `ERR_ACCESS_DENIED`。[Agy terminal sandbox](https://antigravity.google/docs/sandbox/?tab=cli#cli-permissions-integration) · [Agy adapter 的 web 規則](../../src/drydock_agents/adapters/agy/plugins/web.py#L6)

原生探針及 Claude Code 啟動 stdio MCP 的實測範圍見[驗收紀錄](ACCEPTANCE.md)。

## 派工介面

一次 start 或 resume 算一輪。假設 host 已能從下列 worktree 執行專案的 pnpm 測試。

```sh
printf '%s\n' '修正登入按鈕，執行 E2E 並回報結果。' |
  dry-worker start --backend codex --browser --worktree /projects/my-app-fix \
    --test-argv-json '["pnpm","run","test:e2e"]'
```

呼叫 MCP 的 `start` 時，傳入以下工具參數。

```json
{
  "backend": "codex",
  "task": "修正登入按鈕，執行 E2E 並回報結果。",
  "browser": true,
  "workspace_access": {
    "worktree": "/projects/my-app-fix",
    "test_argv": ["pnpm","run","test:e2e"]
  }
}
```

Worker 改好按鈕後，照 Drydock 隨任務提供的命令執行 `/bin/sh <本輪 request.sh 的絕對路徑>`。Drydock 收到請求後，在 host 的指定 worktree 中執行 `pnpm run test:e2e`。假設第一次得到退出碼 1，worker 能讀取失敗日誌、修正 HTML，再呼叫同一支腳本。第二次退出碼為 0 時，main agent 可在最終結果看到兩筆紀錄。若改用 `resume` 開新一輪，沿用原生 session ID 與私有 workspace，並重新提供這輪的 browser 選項、專案 worktree 和指令。

CLI 沿用 `--test-argv-json`，MCP 沿用 `workspace_access.test_argv`。新增的欄位與既有 workspace 授權一併驗證。未開啟瀏覽器模式的任務沿用原有派工與測試權限行為。`--web` 獨立處理網頁工具權限。

### Main agent 如何填寫 test_argv

從 repo 現有的測試 script、CI 或專案說明取得測試入口。以 JSON 字串陣列表示一次程序呼叫，第一項是執行檔，其餘每項各是一個參數。例如 `["pnpm","run","test:e2e"]`，或 `["python","-m","pytest","tests/e2e","-k","login and checkout"]`。含空白的篩選條件佔一項。CLI 以 shell 引號包住整個 JSON，例如 `--test-argv-json '["pnpm","run","test:e2e"]'`；MCP 直接填 `workspace_access.test_argv` 陣列。

實際工作目錄為 host 上指定的 worktree 根目錄。子專案可使用工具的目錄選項，例如 `["pnpm","--dir","apps/web","run","test:e2e"]`。需要多個步驟時，可指定 repo 自己的測試入口，例如 `["sh","scripts/test-browser.sh"]`。[參數驗證與執行語意](LLD.md#test_argv-契約)

## 功能需求

1. **共用測試入口。** Worker 從自己的原生 sandbox 呼叫 Drydock 提供的固定入口，在同一輪取得 E2E 結果，修正後可再次呼叫。Drydock 提供固定的入口與原生 CLI 接線，各 adapter 依 harness 套用對應的權限。[現行 host runner 驗收](ACCEPTANCE.md#task-008)
2. **逐輪綁定測試範圍。** Drydock 在派工前驗證 worktree、測試 `argv` 和 runner，將測試指令綁定到當輪及該 worktree。Main agent 可依專案提供不同指令，包含其套件管理器、語言或測試入口。Worker 呼叫固定入口時，只能執行當輪綁定的指令。授權隨當輪結束或取消失效。
3. **Host 執行。** Drydock 在實際 worktree 執行專案命令。專案可連到 host 上既有的開發服務，並依自己的設定輸出報告。CLI、MCP 共用同一個執行實作。
4. **結果。** Worker 取得每次測試退出碼與日誌摘要。Main agent 的最終結果保留各次 attempt。準備、程序啟動、測試失敗、取消與逾時的判定見 [LLD](LLD.md)。

## 設計與實作任務

[System design](SYSTEM_DESIGN.md) 定義授權與執行流程。[LLD](LLD.md) 定義逐輪協定、程序與結果。TASK-001 至 006 保留既有版本的交付歷史。以下任務追蹤遷移。

| 任務 | 交付 | 前置 |
| --- | --- | --- |
| [TASK-007](TASK-007-host-runtime.md) | Core host runner、逐輪執行與回收、移除產品的容器設定 | 既有逐輪 channel 與結果契約 |
| [TASK-008](TASK-008-host-acceptance.md) | CLI、真實 stdio MCP、三家 worker 及使用文件驗收 | TASK-007 |

## 驗收條件

- [x] 在未啟動 Docker 的 host 以專案指令跑完失敗、修改、重跑通過，結果包含兩次 attempt。
- [x] 從安裝後的 CLI 與 Claude Code 啟動的 Drydock stdio MCP server 派工，核對實際 cwd、argv、退出碼與 worker 收到的結果。
- [x] 驗證三家原生 worker、逐輪授權與撤銷、並行、取消、逾時和普通派工回歸。[實測及尚未覆蓋的組合](ACCEPTANCE.md#task-008)
