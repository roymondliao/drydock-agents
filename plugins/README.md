# 從 GitHub 安裝 Drydock

只安裝目前使用的主代理 host。下列命令適用於含發行檔的 GitHub revision。各 host 的實測版本與公開 URL 的驗收狀態見[本次紀錄](../changes/20261130_plugin_distribution/ACCEPTANCE.md)。

## 安裝或升級 dry-worker

`drydock-agents` 提供 CLI，host plugin 提供派工 skill。選用 MCP 時請依[手動設定指引](../README.md#手動設定-mcp)註冊 `dry-worker mcp`，CLI 與 plugin 分開升級。使用 uv 從 Git 安裝，若需重現特定版本，可在 URL 後加 `@<完整 revision>`。[套件設定](../pyproject.toml) · [專案 Python 版本](../.python-version)

```sh
uv tool install 'git+https://github.com/roymondliao/drydock-agents.git'
uv tool update-shell
# 後續更新同一來源
uv tool upgrade drydock-agents
uv tool list
```

重開終端與 host，在 **host 的 shell 工具** 執行下列指令。若找不到，將 `uv tool dir --bin` 輸出的目錄加入啟動 host 的 PATH 再重開。若 CLI 存在但 backend 顯示不可派工，依 discovery 的診斷檢查專用 profile、啟用設定及原生 CLI。[Worker profile 指南](../docs/Worker-Profiles.md)

```sh
command -v dry-worker
dry-worker backends --json
```

## Claude Code

```sh
# 首次安裝
claude plugin marketplace add https://github.com/roymondliao/drydock-agents.git
claude plugin install drydock-agents@drydock-agents
# 更新
claude plugin marketplace update drydock-agents
claude plugin update drydock-agents@drydock-agents
# 確認版本 與 skills
claude plugin details drydock-agents@drydock-agents
```

開新 session，使用 `/drydock-agents:dry-worker`。可用 `/mcp` 檢查連線。[Claude marketplace 規格](https://code.claude.com/docs/en/plugins/create-marketplace)

## Codex

```sh
# 首次安裝
codex plugin marketplace add https://github.com/roymondliao/drydock-agents.git
codex plugin add drydock-agents@drydock-agents
# 更新 Git snapshot 並載入該版 plugin
codex plugin marketplace upgrade drydock-agents
codex plugin add drydock-agents@drydock-agents
# 確認 installed、enabled、version，以及新 session 可見的 skill
codex plugin list --marketplace drydock-agents --json
codex debug prompt-input | grep -F 'drydock-agents:dry-worker'
```

開新 session，在 `/mcp` 檢查工具。此版本使用相容 manifest 與 repo marketplace。[OpenAI plugin 規格](https://developers.openai.com/plugins/build/plugins)

## Antigravity CLI

```sh
# 首次安裝與後續更新都執行這一條
agy plugin install https://github.com/roymondliao/drydock-agents
# 檢查 enabled、version、skills 與安裝路徑
agy plugin list --json
```

在已驗證的 agy 版本上，再次安裝會取代同名 plugin。重新啟動 session 後用 dry-worker 派工。若 headless session 回報 `authentication required`，可先核對安裝清單與檔案。若回傳 `denied_actions`，請查看哪個動作遭拒；即使程序退出碼為零，也要檢查 worker 是否實際啟動。[Antigravity plugin 規格](https://antigravity.google/docs/plugins)

## 派工與續接

在新 session 請 host 用 dry-worker 記住一個測試代號，再請同一 worker 回覆剛才的代號。檢查兩輪完成狀態、退出碼、backend、session ID 與 workspace。MCP 回傳 task handle 時沿用它查到終態；收到 `-32021` 代表該請求缺少 Tasks 能力且尚未派工。使用者允許時可改用背景 CLI；結果未知時先確認再重送。保留 host 原生權限，遇到拒絕時查看 host 工具回報的權限及路徑。[既有 host 實測與限制](../changes/20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)

## 維護與本機 bundle

派工 skill 只編輯 `plugins/drydock-agents/skills/dry-worker/SKILL.md`。直接維護三家安裝器讀取的 manifest：`plugins/drydock-agents/.claude-plugin/plugin.json`、`plugins/drydock-agents/.codex-plugin/plugin.json` 及 `.antigravity-plugin/plugin.json`，發行 skill 變更時一併升版並核對相容 CLI。執行 `python3 scripts/sync_plugin_distribution.py`，將索引、manifest 與共用 skill一同納入 revision。`python3 scripts/sync_plugin_distribution.py --check` 驗證內容、路徑、版本與 Git 追蹤狀態。Claude 與 Codex 共用子目錄，agy 讀取專屬的 `.antigravity-plugin/plugin.json`，由 manifest 的 `skills` 指向同一個發行目錄。[Obsidian Skills 發行範例](https://github.com/obsidianmd/obsidian-skills)

需要本機 marketplace 或 CLI-only 時，在 repo 根目錄選一條執行，輸出目錄必須是新目錄。

```sh
python3 scripts/build_plugin_bundle.py /path/to/new/drydock-bundle
python3 scripts/build_plugin_bundle.py /path/to/new/drydock-cli-bundle --cli-only
```

本機 marketplace 名稱為 `drydock-local`。兩條命令均只打包 skill，舊參數可繼續使用。

| Host | 本機入口 |
| --- | --- |
| Claude Code | `claude plugin marketplace add /path/to/new/drydock-bundle`，再執行 `claude plugin install drydock-agents@drydock-local`。單次 session 可用 `claude --plugin-dir /path/to/new/drydock-bundle/plugins/claude`。 |
| Codex | `codex plugin marketplace add /path/to/new/drydock-bundle`，再執行 `codex plugin add drydock-agents@drydock-local`。 |
| Antigravity CLI | `agy plugin install /path/to/new/drydock-bundle/plugins/agy`。 |

發版時先用 `uv version --bump patch`（或 `minor`、`major`）更新專案與 lock 版本，再用 `uv run scripts/release.py --sync-version` 將版本同步到三家 plugin manifest。執行 `uv run scripts/release.py` 可驗證並印出預期 tag，GitHub Actions 會在版本變更合併至 main 後建立 tag 與 Release。

瀏覽器派工需要相容的 Drydock wheel，內含 host runner、shell launcher 與共用 CLI／MCP 指引。專案依賴及 Chromium 由專案在 host 上準備。驗證發佈時，從乾淨安裝的 wheel 跑 CLI 與 stdio MCP，核對測試退出碼、日誌與產物。由桌面應用程式啟動 MCP 時，也要核對該應用程式傳入的 PATH 和權限。[Host browser 使用方式](../README.md#run-a-browser-test-during-a-worker-round) · [安裝驗收](../changes/20261203_worker_browser_e2e/ACCEPTANCE.md#task-008)
