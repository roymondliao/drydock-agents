# Feature request：讓 sandbox 內的 worker 執行本機瀏覽器 E2E

狀態：設計與任務已拆分，待實作

## 問題

Coding worker 需要在同一輪修改程式、執行瀏覽器 E2E、讀取失敗結果，再修正並重跑。現有 `workspace_access` 可授權 worktree、暫存目錄、外部 runtime 路徑及指定測試指令。測試指令目前由 Claude Code adapter 轉成原生 Bash 核准規則。測試能否啟動瀏覽器及連線到本機 app，仍由各 harness 的原生 sandbox 決定。[權限請求](../../src/drydock_agents/core/schemas.py#L58) · [Claude Code adapter](../../src/drydock_agents/adapters/claude/workspace_access.py#L37)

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

macOS 可行性探針以本機模型 stub 驅動三家原生 harness。三個 worker 都從各自的 sandbox 呼叫固定入口，讀到 Playwright 斷言失敗，修改 worktree 的 HTML，再在同一輪重跑通過。正式 CLI／MCP 接線及 runner 的網路隔離仍待實作與驗收。

## 派工介面

一次 `start` 或 `resume` 算一輪。範例使用已載入的 Linux 映像，內含 Chromium、專案依賴及 `project-e2e` 腳本。範例路徑請換成實際乾淨 checkout 的絕對路徑。[映像及專案腳本範例](../../plugins/drydock-agents/skills/dry-worker/reference/cli.md#browser-tests)

```sh
export DRY_WORKER_BROWSER_IMAGE=my-project-e2e:local
printf '%s\n' '修正登入按鈕，執行 E2E 並回報結果。' |
  dry-worker start --backend codex --browser --worktree /projects/my-app-fix \
    --test-argv-json '["/usr/local/bin/project-e2e"]'
```

呼叫 MCP 的 `start` 時，傳入以下工具參數。

```json
{
  "backend": "codex",
  "task": "修正登入按鈕，執行 E2E 並回報結果。",
  "browser": true,
  "workspace_access": {
    "worktree": "/projects/my-app-fix",
    "test_argv": ["/usr/local/bin/project-e2e"]
  }
}
```

Worker 改好按鈕後，照 Drydock 隨任務提供的命令執行 `/bin/sh <本輪 request.sh 的絕對路徑>`。Drydock 收到請求後，在測試容器中執行 `pnpm run test:e2e`。假設第一次得到退出碼 1，worker 能讀取失敗日誌、修正 HTML，再呼叫同一支腳本。第二次退出碼為 0 時，main agent 可在最終結果看到兩筆紀錄。若改用 `resume` 開新一輪，沿用原生 session ID 與私有 workspace，並重新提供這輪的 browser 選項、專案 worktree 和指令。

CLI 沿用 `--test-argv-json`，MCP 沿用 `workspace_access.test_argv`。新增的欄位與既有 workspace 授權一併驗證。未開啟瀏覽器模式的任務沿用原有派工與測試權限行為。`--web` 獨立處理網頁工具權限。

### Main agent 如何填寫 test_argv

從 repo 現有的測試 script、CI 或專案說明取得測試入口。以 JSON 字串陣列表示一次程序呼叫，第一項是執行檔，其餘每項各是一個參數。例如 `["pnpm","run","test:e2e"]`，或 `["python","-m","pytest","tests/e2e","-k","login and checkout"]`。含空白的篩選條件佔一項。CLI 以 shell 引號包住整個 JSON，例如 `--test-argv-json '["pnpm","run","test:e2e"]'`；MCP 直接填 `workspace_access.test_argv` 陣列。

實際工作目錄為 runner 內對應的 worktree 根目錄。子專案可使用工具的目錄選項，例如 `["pnpm","--dir","apps/web","run","test:e2e"]`。需要多個步驟時，可指定 repo 自己的測試入口，例如 `["sh","scripts/test-browser.sh"]`。[參數驗證與執行語意](LLD.md#test_argv-契約)

## 功能需求

1. **共用測試入口。** Worker 從自己的原生 sandbox 呼叫 Drydock 提供的固定入口，在同一輪取得 E2E 結果，修正後可再次呼叫。Drydock 提供固定的入口與原生 CLI 接線，各 adapter 依 harness 套用對應的權限。三家原生 harness 的探針結果見上文；正式安裝套件的入口由 TASK-006 驗收。
2. **逐輪綁定測試範圍。** Drydock 在派工前驗證 worktree、測試 `argv` 和 runner，將測試指令綁定到當輪及該 worktree。Main agent 可依專案提供不同指令，包含其套件管理器、語言或測試入口。Worker 呼叫固定入口時，只能執行當輪綁定的指令。授權隨當輪結束或取消失效。
3. **共用隔離 runner。** Runner 從本輪 worktree 執行已綁定的 `argv`，讓專案的測試設定啟動 app 和 Chromium 並產生報告。Worker 的原生 sandbox 維持啟用，瀏覽器及測試程序受 runner 的隔離限制。本機測試應可使用 runner 內的 loopback，瀏覽器選項本身只授予本機測試所需能力。
4. **回傳可驗證的結果。** 每次測試回傳結果、退出碼，以及可用的日誌與 trace 路徑。CLI 與 MCP 的最終結果採用相同語意，能辨別測試通過、失敗、未執行或執行逾時。缺少必要欄位，或目前的 harness 與環境無法提供固定入口時，在派工前回報具體原因。

## 設計與實作任務

接手單一 task 時，先讀該 task 指向的 System Design 責任邊界，再按 LLD 的輸入、輸出與生命週期實作。TASK-001 與 TASK-002 可並行；TASK-001 的正式隔離結果交付給 TASK-003、004，TASK-002 的結果契約交付給 TASK-003、005。若實測推翻設計假設，在同一個 task 更新 LLD、驗收證據與受影響的後續 task。

[System design](SYSTEM_DESIGN.md) 說明逐輪授權、執行流程與隔離環境選擇。[LLD](LLD.md) 定義 CLI／MCP 契約、三家 plugin、測試入口與程序回收。

| 任務 | 交付 | 前置任務 |
| --- | --- | --- |
| [TASK-001](TASK-001-isolation.md) | 驗證正式隔離環境與逐輪入口 | — |
| [TASK-002](TASK-002-contract.md) | 加入逐輪請求與結果契約 | — |
| [TASK-003](TASK-003-runtime.md) | 實作 Core 測試執行與檔案 channel | 001、002 |
| [TASK-004](TASK-004-plugins.md) | 接入三家原生 browser plugin | 001、002、003 |
| [TASK-005](TASK-005-dispatch.md) | 接入 Runner 生命週期及結果傳遞 | 003、004 |
| [TASK-006](TASK-006-acceptance.md) | 驗收原生 harness、CLI／MCP 與安裝套件 | 005 |

## 驗收條件

- [x] 從 Codex、Claude Code 和 Agy 的原生 sandbox 各自呼叫固定入口。測試隔離環境內的本機 app，確認 worker 修正 worktree 後能在同一輪重跑。涵蓋 macOS 原生 Codex 與 Docker Chromium。
- [x] CLI 和 MCP 各驗證 `start` 及 `resume`。從乾淨安裝的 wheel，以兩個使用不同測試指令的 worktree 派工，核對 runner 的實際工作目錄、`argv`、退出碼及測試產物。
- [x] 驗證缺少 worktree 或 `test_argv`、runner 不可用及 harness 無法授權入口時，兩個入口都會在 worker 開始前提供診斷。未啟用 `browser` 時，普通派工與既有 `test_argv` 行為符合回歸測試。
- [x] 以兩輪並行派工驗證測試範圍隔離。核對附加 argv 與跨輪呼叫遭拒、取消或逾時後入口撤銷，以及容器回收結果。

[實測矩陣、重跑方式與待驗範圍](ACCEPTANCE.md#task-006)
