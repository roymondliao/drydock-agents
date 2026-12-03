# Drydock Agents

[English](README.md) · **繁體中文**

Drydock Agents 讓你沿用既有的 agent 訂閱，以更接近 LLM 原生能力的方式處理任務，無須切換到 API 模式。在模型讀到你的問題之前，agent harness 可能已經載入專案指令、plugin 提示詞，以及額外工具的說明。Drydock 的 **dry mode** 透過減少這些非必要輸入，降低框架對模型理解問題與選擇做法的影響。

Drydock 在私有工作目錄中，以專用 profile 啟動 Claude Code、Codex 或 Antigravity CLI（agy）。它透過各 CLI 的原生設定限制載入的內容，同時保留訂閱登入、原生對話續接、權限與 sandbox 政策。實際能精簡到什麼程度，取決於各 CLI 提供的控制。[各 worker 的工具、上下文與權限](docs/Dry-Mode-Worker.md)

專案靈感來自 [@skirano 在 X 上的這則貼文](https://x.com/skirano/status/2123524161192743060)。

## 開始使用

準備 `uv`，並先安裝至少一個要用的原生 CLI，讓 `claude`、`codex` 或 `agy` 可以從 PATH 找到。使用相容的 Python 環境，從 GitHub 安裝 Drydock 後即可選擇要啟用的 worker。[套件設定](pyproject.toml) · [專案 Python 版本](.python-version)

```sh
uv tool install 'git+https://github.com/roymondliao/drydock-agents.git'
uv tool update-shell
# 若上一步更新了 PATH，請開啟新的終端再繼續
dry-worker init
dry-worker backends --json
```

在 `init` 用方向鍵移動、空白鍵勾選、Enter 確認。每個 worker 的設定存放在 `~/.drydock-agents/<backend>/`；需要登入時，由使用者完成該 CLI 的原生授權。同一個 OS 帳號下的 CLI 與 MCP 共用已保存的選擇。[Worker profile 與首次設定](docs/Worker-Profiles.md)

### 使用 Vercel Skills 安裝派工 skill

在主代理使用的專案目錄執行：

```sh
npx skills add roymondliao/drydock-agents --skill dry-worker
```

依提示選擇主代理，或加上 `-a codex` 直接指定 Codex。預設只安裝在目前專案；加上 `-g` 即可跨專案使用。這個指令安裝派工指引，執行派工的 CLI 由上方的 `uv` 指令安裝。使用 MCP 時，還需依下方說明註冊 server。[Vercel Skills CLI](https://github.com/vercel-labs/skills)

### 從主代理派工

| 入口 | 主代理如何取得指引和回覆 |
| --- | --- |
| 背景 CLI | 透過 Vercel Skills 或 host 的原生 plugin 安裝派工指引。主代理可在背景執行 `dry-worker start` 或 `resume`，期間繼續其他工作，並以 stdout 和退出碼取得結果。[Plugin 安裝與更新](plugins/README.md) · [CLI 使用方式](plugins/drydock-agents/skills/dry-worker/reference/cli.md) |
| MCP | 在 host 註冊本機的 `dry-worker mcp`。支援 MCP Tasks 的 host 可以用 `start` 或 `resume` 取得 handle 並跟進結果。支援 Skills over MCP 的 Claude Code 還可從同一個 server 載入派工指引；其他 host 可沿用原生 plugin。[MCP 派工流程](plugins/drydock-agents/skills/dry-worker/reference/mcp.md) |

兩個入口都接受本輪任務，以及選填的背景和要求。CLI 預設從 stdin 讀取 UTF-8 任務文字，可用 `--input-format json` 傳入物件。成功的 JSON 或 MCP 結果會在 `structured_response` 附上全文及 worker 聲明的產物路徑。主代理判斷答案並核對產物，需要補答時可明確續接同一個原生對話。[Worker I/O 驗收](changes/20261201_worker_io_contract/ACCEPTANCE.md)

### 在派工中執行瀏覽器測試

準備支援的 dedicated worker profile、本機 Unix socket 的 Docker context，以及已載入、含 Chromium 與專案測試依賴的相容 Linux 映像。在啟動 CLI 或 MCP server 的環境設定 `DRY_WORKER_BROWSER_IMAGE`。目前 macOS 驗證版本為 Codex 0.172.0、Claude Code 2.1.335 與 Agy 1.5.22。Claude 另要求個人 Pro／Max profile 及可核對的政策。[原生政策與驗收](changes/20261203_worker_browser_e2e/ACCEPTANCE.md#task-006)

```sh
export DRY_WORKER_BROWSER_IMAGE=my-project-e2e:local
printf '%s\n' '修正登入按鈕並驗證瀏覽器測試。' |
  dry-worker start --backend codex --browser --worktree "$PWD" \
    --test-argv-json '["/usr/local/bin/project-e2e"]' --json
```

映像需包含範例的 `project-e2e` 腳本、`pnpm` 與測試依賴。使用乾淨 checkout，將 host 的 `node_modules`、pnpm store 及 venv 留在 checkout 之外。快照排除 Git metadata 與已知憑證路徑，並拒絕符號連結、硬連結、特殊檔案與可辨識的子掛載。MCP 使用 `browser: true` 和 `workspace_access.worktree`／`test_argv`。續接沿用結果中的 backend、session ID 和 workspace，並提供本輪測試選項。從 `browser_test.attempts` 檢查每次的退出碼、日誌和 trace。把 trace 寫到 `DRY_WORKER_BROWSER_ARTIFACTS` 指向的目錄以保留。[CLI 腳本範例](plugins/drydock-agents/skills/dry-worker/reference/cli.md#browser-tests) · [MCP](plugins/drydock-agents/skills/dry-worker/reference/mcp.md#browser-tests) · [隔離與限制](changes/20261203_worker_browser_e2e/LLD.md#隔離執行與產物)

## 手動設定 MCP

### 從已安裝的 Drydock 載入 Claude Code skill

依 [安裝指南](plugins/README.md)安裝 Drydock CLI。在要使用的專案目錄，把已安裝的執行檔以絕對路徑註冊為本機 STDIO server。

```sh
claude mcp add --transport stdio --scope local dry-worker -- /absolute/path/to/dry-worker mcp
```

開啟新的 Claude Code 互動 session，以 `/mcp` 確認連線、用 `/skills` 查找派工 skill，再輸入 `/dry-worker:dry-worker <派工需求>`。冒號前是註冊的 server 名稱，冒號後是 skill 名稱。Claude Code 會經 MCP 載入指引和所需參考文件。實際派工仍依 worker 啟用清單、工具授權和逐請求 Tasks 能力運作。

Claude Code 的 MCP skills 需要支援的互動介面、模型、Anthropic 直連及帳號與組織政策。請在符合條件的 session 驗證，`claude -p` 和自訂 `ANTHROPIC_BASE_URL` 不支援這項互動功能。[Claude Code 適用條件](https://code.claude.com/docs/en/mcp#where-mcp-skills-are-supported)

本專案已驗證安裝後的 server 可透過 STDIO 提供 skill 與參考文件。Claude Code 互動 session 的端到端載入與派工仍待實測。[驗收紀錄](changes/20261130_skills_over_mcp/ACCEPTANCE.md)

### 從 Drydock checkout 設定

以下兩份範例使用本 repo 的 uv 環境。先在 Drydock checkout 執行一次 `uv sync --locked`，並確認 host 的 PATH 找得到 `uv`。

#### Claude Code

在 Drydock checkout 內啟動 Claude Code 時，專案的 `.mcp.json` 如下。

```json
{
  "mcpServers": {
    "dry-worker": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--no-sync", "dry-worker", "mcp"]
    }
  }
}
```

#### Codex

同一個 server 在專案的 `.codex/config.toml` 使用 TOML 語法。

```toml
[mcp_servers.dry-worker]
command = "uv"
args = ["run", "--no-sync", "dry-worker", "mcp"]
```

### 從其他專案使用

若 host 的工作目錄在其他 repo，將上面任一範例的 `args` 改為 `["run", "--project", "/absolute/path/to/drydock-agents", "--no-sync", "dry-worker", "mcp"]`，並換成實際的 Drydock checkout 絕對路徑。`--no-sync` 使用該 checkout 已準備好的環境。

若已依[安裝指南](plugins/README.md)把 CLI 安裝到 host 的 PATH，則可直接設 `command` 為 `dry-worker`、`args` 為 `["mcp"]`。agy 也可在自己的 MCP 設定中使用 `mcpServers.dry-worker` 的 `command` 與 `args`。重新載入 host 的 MCP 設定後，呼叫 `list_backends` 確認連線。只使用背景 CLI 派工時可略過本節。

## 開發與驗證

[系統設計](docs/System-Design.md) · [開發者手動驗收](docs/Developer-Manual-Testing.md) · [AI agent 測試手冊](docs/Agent-Testing-Guide.md)
