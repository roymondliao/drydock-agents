# 專用 worker profiles

`dry-worker` 按執行 runner 的作業系統帳號取得家目錄。CLI 與 MCP 共用 `~/.drydock-agents/{claude,codex,agy}/`。先設定實際要使用的 backend。已有的日常登入和個人客製留在原 profile。專用 profile 提供模型和推理強度的原生預設。

## 用 CLI 選擇 worker

在自己的終端執行 `dry-worker init`。首次會顯示 **Select workers to enable**。用方向鍵移動、空白鍵勾選一項或多項、Enter 確認、Ctrl+C 取消。未勾選直接按 Enter 會離開，並保留原有設定。

已有磁碟清單時，畫面會列出已啟用的 worker。若有 `DRY_WORKER_BACKENDS`，也會另外顯示該程序的覆寫值。Enter 預設選 **Done**，直接離開。

- **Set up workers** 的勾選代表本次要處理的 worker。勾選 agy 只會設定 agy，並在成功後將它加入磁碟清單。已啟用但缺少 CLI 的名稱會提示缺 PATH，仍會保留在清單內。完成後會列出本次處理的 worker。
- **Disable workers** 中勾選要停用的 worker，可一次停用多項。已記錄但缺少 CLI 的 worker 也可停用。已存在的 Drydock 偏好、profile、登入及 session 都會保留。

初次啟用或執行 **Set up workers** 時，可略過偏好設定，或用方向鍵和 Enter 為各 worker 先選 model，再選該 model 的 effort。選單來自套件內的 [models.toml](../src/drydock_agents/adapters/models.toml)。**Keep current** 保留既有值，**Native default** 移除該欄的 Drydock 偏好，Ctrl+C 取消整次設定。

未指定 model 時，effort 選單會顯示該 backend 快照中已知等級的聯集，實際支援依原生 model 而定。選到 effort 支援未知的 model 或快照記錄為無可調 effort 的 model，畫面會分別標示原因。換 model 時，只有快照確認相容的既有 effort 才可保留。原生預設、進階設定與快照外 ID 可直接在下列 TOML 編輯。

設定所選 worker 時，選 `login` 開啟該 harness 的授權流程，或接受預設的 `skip` 保存選擇並延後授權。使用無需登入的 Codex 離線 provider 時也可選 `skip`。選 `cancel`、按 Ctrl+C，或設定失敗時，保留原啟用清單與 Drydock 偏好。已完成的原生登入與準備好的私有目錄會保留。各 backend 專節提供原生設定操作。

要確認登入狀態時執行 `dry-worker init --check`。未指定時檢查所有已啟用的 worker；加上 `--backend codex` 只檢查一家，停用的 worker 也可指定。它執行原生狀態命令，列出 `signed in`、`not signed in` 或 `could not check`，不需要互動終端，也不更動設定、不讀取憑證內容或顯示帳號。全部已登入時退出碼為 `0`，有未登入或無法確認的為 `1`，參數有誤或沒有已啟用的 worker 為 `2`。`init` 與派工都不會自動執行這項檢查。

結果來自原生 CLI。登入若已在伺服器端撤銷，仍可能顯示已登入，直到派工時才回報認證失敗。使用無需登入的 Codex provider 時會顯示未登入，不影響派工。

## CLI 與 MCP 的啟用清單

`init` 將啟用清單與選填偏好原子寫入 OS 帳號的 `~/.drydock-agents/config.toml`。保存時保留其他 TOML 資料值，並可能重新排版或移除註解。也可以直接編輯此檔。

```toml
enabled_backends = ["claude", "codex", "agy"]

[backends.claude]
model = "claude-sonnet-5-6"
effort = "medium"

[backends.codex]
effort = "high"
```

CLI 和 MCP 的 `start`／`resume` 各自按欄位依序採用本輪明確值、`[backends.<backend>]` 偏好、專用 profile 的原生預設。一般情況下，沒有 Drydock 偏好時，runner 省略該欄原生參數。Codex 0.178.x 至 0.180.x 續接時會沿用上一輪設定，因此 adapter 會重新讀取並傳入專用 profile 已設定的預設值。若 profile 未設定該欄，仍由 Codex 決定，可能沿用上一輪的值。長駐 MCP 在收到下一次派工時讀取最新偏好，已受理的任務保留當時的值。模型和 effort 的實際支援由原生 harness 決定。原生的登入、權限與 sandbox 由下方專用 profile 設定管理。

使用 `claude-opus-5-6` 或 `claude-sonnet-5-6` 時，請使用 [Claude Code 2.1.354 或更新版本](https://code.claude.com/docs/en/model-config)。兩者都可選 `low`、`medium`、`high`、`xhigh` 或 `max`。

若要讓個別 MCP server 只用 Codex，可在 host 的 `mcpServers.dry-worker` 物件加入下列 `env`。保留該 host 現有的 command 與 args。[本 repo 的 MCP 設定範例](../README.md#手動設定-mcp)

```json
{
  "env": {
    "DRY_WORKER_BACKENDS": "codex"
  }
}
```

`DRY_WORKER_BACKENDS` 接受逗號分隔名稱，例如 `claude,codex`。它只覆寫該程序的啟用清單。模型與 effort 偏好仍從共用檔案讀取。CLI `init` 的勾選和保存使用磁碟清單。使用檔案的長駐 server 在下一次查詢、首輪或續接採用最新清單，已在執行的 worker 照常完成。空字串 env 或 `enabled_backends = []` 代表全部停用。兩處皆未指定時，直接呼叫 `start` 或 `resume` 仍可使用既有手動 profile。

### 透過 MCP 首次選擇 worker

1. 要求 main agent 派工時，派工 skill 會先呼叫唯讀的 `get_worker_selection`。結果含 `selection_source`（`env`、`disk`、`unset`）、`enabled_backends`（`null` 表示未指定）及 PATH 上目前可派工的 `available_backends`。啟動 server 和查詢清單都不會開表單。
2. 只有 `unset` 時才需要前景工具 `configure_workers`。支援 MCP 2026-07-28 per-request form 的 host 會顯示已安裝且有 adapter 的選項。勾選至少一項並確認，即保存到此 OS 帳號共用的 `~/.drydock-agents/config.toml`。取消、拒絕、空選或中斷會保留原設定。沒有查到候選項目時，先安裝 worker 並確認它在 MCP server 的 PATH。host 無法顯示表單或帶回答接續時，在自己的終端執行 `dry-worker init`。
3. 工具回傳 `status=configured` 與生效的 `enabled_backends`。如果另一個 CLI 或 MCP host 先完成設定，會採用磁碟上已生效的清單。Main agent 從生效清單選一個符合需求的 backend，另行送出標準 `start`。指定的 backend 若未啟用，main agent 會回報。派工仍需要該請求的 Tasks capability。

Skill 和 runner 可分開升級。若舊 runner 只公布 `list_backends`、`start` 和 `resume`，新版 skill 會沿用這三個工具。

MCP 選擇表單保存啟用清單並保留已存的 worker 偏好。第一次派工時，runner 可為已啟用的 worker 建立缺少的專用目錄。需要原生授權時，在自己的終端執行 `dry-worker init` 或依下方的 backend 指引操作。

## 手動建立目錄

下面的登入與設定步驟由使用者在自己的終端執行。請先選擇要用的 backend，再建立對應目錄。安裝 runner 或查詢 `backends` 不會建立 profile。

```sh
account_home="$(python3 -c 'import os, pwd; print(pwd.getpwuid(os.getuid()).pw_dir)')"
root="$account_home/.drydock-agents"
backend=claude               # 或 codex、agy
(umask 077; mkdir -p "$root/$backend")
```

父目錄與 backend 目錄須由該 OS 帳號獨享且可讀、寫和進入。若目錄已存在，保留原生資料。避免將日常設定、憑證、歷史或連到日常 profile 的 symlink 放入專用 profile。需沿用的拒絕規則請在專用 profile 用原生介面重建。

## Claude Code

```sh
profile="$root/claude"
env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u CLAUDE_CODE_OAUTH_TOKEN \
  CLAUDE_CONFIG_DIR="$profile" CLAUDE_SECURESTORAGE_CONFIG_DIR="$profile" claude auth login
env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN -u CLAUDE_CODE_OAUTH_TOKEN \
  CLAUDE_CONFIG_DIR="$profile" CLAUDE_SECURESTORAGE_CONFIG_DIR="$profile" claude auth status --json
```

用同樣環境進入 `claude`，可透過 `/model`、`/effort` 和 `/permissions` 設定預設與權限。若使用 Bedrock、Vertex、Foundry 或自訂轉接，請在開啟前確認 shell 中的日常 `CLAUDE_CODE_USE_*` 與 `ANTHROPIC_*` 不會選到其他登入來源。Runner 將兩個 Claude 設定路徑指向同一絕對目錄，交由 Claude 選擇原生憑證儲存。Worker 保留原生 sandbox、deny 與管理政策，並持續使用 safe mode。[Claude Code 設定](https://code.claude.com/docs/en/settings)

## Codex

```sh
profile="$root/codex"
env -u CODEX_SQLITE_HOME -u CODEX_API_KEY -u CODEX_ACCESS_TOKEN -u OPENAI_API_KEY \
  CODEX_HOME="$profile" codex login
env -u CODEX_SQLITE_HOME -u CODEX_API_KEY -u CODEX_ACCESS_TOKEN -u OPENAI_API_KEY \
  CODEX_HOME="$profile" codex login status
```

在專用 `config.toml` 透過原生設定選擇 `model`、`model_reasoning_effort`，以及 sandbox 和權限。如需定義 `rules/`，請放在專用目錄下。Runner 清掉日常 `CODEX_SQLITE_HOME`。Codex 原生透過 `CODEX_HOME` 儲存 session，且支援在有效設定中以 `sqlite_home`、`log_dir` 指定路徑。請讓自行指定的位置留在專用 profile。原生登入使用該 profile 的設定與憑證儲存。原生自訂模型來源可配置於該 profile，runner 不以登入狀態阻擋本來就無須登入的離線 provider。[Codex 環境變數](https://learn.chatgpt.com/docs/config-file/environment-variables) · [Codex 設定](https://developers.openai.com/codex/config-reference)

## Antigravity CLI

```sh
profile="$root/agy"
env -u GEMINI_API_KEY -u GOOGLE_API_KEY -u AGY_ADC_AUTH -u GOOGLE_APPLICATION_CREDENTIALS \
  -u ANTIGRAVITY_CONFIG_REL_DIR -u AGY_CLI_CDE_AUTH_ACTION HOME="$profile" agy acp --login
```

選擇 `dry-worker init` 的 agy `login` 時也會執行同一原生命令。完成 Google 授權後，agy 會自行結束，`init` 會依原生命令的退出碼決定是否保存啟用清單。[Antigravity ACP 登入](https://antigravity.google/docs/ide/extensions/acp/#flags)

使用同一 HOME 執行互動式 `agy`，再用 `/model`、`/effort`、`/permissions` 設定選項。原生 agent 資料位於專用 HOME 下的 `.gemini/`。Runner 的前置權限查詢與派工都斷開控制終端。需要登入時，背景程序回傳診斷；上述手動登入是獨立操作。agy 的原生全域 deny 和本輪限制會合併，`--web` 繼續依原生 URL 權限與其他 hooks。[Antigravity headless](https://antigravity.google/docs/cli/headless/)

#### Web 工具 hook、舊 profile 升級與診斷

在 `dry-worker init` 勾選 `agy` 時（即使原生登入步驟選 `skip`），Drydock 會在 `~/.drydock-agents/agy/.gemini/config/hooks.json` 安裝固定群組 `drydock-web-tools-v1`，保留既有的其他 hook 群組、登入憑證與對話紀錄。CLI 與 MCP 派工只做唯讀預檢，不會建立或改寫 `hooks.json`。

- **舊 profile 升級（缺少檔案或缺少 `drydock-web-tools-v1`）**：`web=false` 會在送出任務前回報 `configuration_invalid`。執行 `dry-worker init` 勾選 `agy`（已登入可直接選 `skip`）即可補裝並重試；已明確啟用 `web=true` 的輪次略過 hook 預檢，直接依原生政策執行。
- **同名衝突（含 `enabled: false`）或無效 JSON**：`init` 與派工都會保留原檔且不把檔案內容帶入診斷。請先手動處理 `~/.drydock-agents/agy/.gemini/config/hooks.json` 的衝突或格式錯誤，必要時再重跑 `dry-worker init`。
- **未支援的版本或平台**：`web=false` hook 預檢支援 macOS 與 Linux 上的 agy `1.5.x` 或 `1.6.x`，macOS 原生驗收使用 `1.5.28` 與 `1.6.1`。遇到版本或平台不相容的 `configuration_invalid` 時，重跑 `dry-worker init` 無法解決；請使用 macOS 或 Linux 上的 agy `1.5.x` 或 `1.6.x`，或選擇支援該需求的 backend。
- **手動以專用 HOME 執行 `agy`**：受管 hook 只在 `DRY_WORKER_WEB=1` 時放行，未設定或其他值預設拒絕五個匹配的 Web 工具。若手動執行互動式 `HOME="$root/agy" agy` 需要使用這些工具，請在該次命令明確設定 `DRY_WORKER_WEB=1`。
- **保證邊界**：`web_search: "deny_by_hook"` 代表啟動前的唯讀預檢已確認 hook 配置；若派工期間檔案遭外部改寫，或 hook handler 執行期異常（非 0 退出、無效 JSON、或 agy 忽略 hook 錯誤），Drydock 無法保證 agy 必然阻擋呼叫。終端命令的網路權限仍由原生 sandbox 控制。

## 派工、續接與診斷

```sh
printf '%s' '請建議三個迎新活動。' | dry-worker start --backend claude --json
```

MCP 已設定且支援 Tasks 時，使用同樣的 backend。把結果的 `backend`、`session_id`、`workspace` 一起傳給下一輪的 CLI 或 MCP `resume`。結果的 `metadata.config_dir` 可確認使用的專用目錄。啟用前只存在於日常 profile 的對話可能回 `session_unavailable`。Main agent 應交回此事，由使用者決定是否重開對話。

`backends` 與 MCP 的 `list_backends` 分別列出安裝、啟用和派工可用狀態。清單不查詢登入。收到 `worker_profile_missing`、`worker_profile_unavailable` 或 `authentication_failed` 時，將診斷指引交給使用者。外層 host 無權存取 profile 時，可改用本來有權存取該目錄的 runner。Profile 隔離針對已知原生設定及認證入口；組織管理設定、OS 憑證庫與外層限制仍由原生機制處理。

## 清理舊對話

CLI 和 MCP 派工留下的對話會存放在專用 profile，供後續 `resume`。要釋放空間時，在自己的終端手動執行 `dry-worker cleanup`。派工不會觸發這項清理，MCP 也沒有清理工具。

```sh
dry-worker cleanup --older-than 30d --dry-run           # 預覽已啟用的 backend
dry-worker cleanup --older-than 30d                     # 預覽後詢問一次，確認才刪除
dry-worker cleanup --backend claude --older-than 30d    # 只處理一家，停用的 worker 也可指定
```

- **天數必填**：`--older-than` 接受正整數加小寫 `d`，沒有預設值，預覽也要提供。`30d` 表示最後活動早於 30 × 24 小時前。對話或其子對話只要有一項較新，就整組保留。
- **確認**：在互動終端輸入 `y` 或 `yes` 才會刪除，直接按 Enter 代表拒絕。刪除範圍限於預覽列出的對話。等待確認期間被續接或有其他變動的對話會跳過。
- **刪除後無法續接**：Claude Code 對話的本機 MCP 任務資料會一併刪除，即使任務未完成。遠端任務不會因此取消。
- **保留的資料**：登入、設定、專案記憶、workspace、瀏覽器測試結果和日常 profile 都不在清理範圍。Claude Code 的 `file-history` 可能由多個對話共用，因此保留。
- **並行**：某家 worker 正在執行，或另一個清理正在處理該家時，會跳過該家並繼續其他家。刪除期間的新派工會等待，等待時間計入該輪期限。原生 CLI 和沒有清理鎖的舊版 Drydock 不受此協調，清理時請勿用它們操作同一個專用 profile。
- **空間**：顯示的大小是預估值或原生工具回報值，不代表磁碟實際增加的可用空間。Codex 不提供大小，會顯示 `size unknown`。

| 退出碼 | 意義 |
| --- | --- |
| `0` | 預覽完成、沒有符合的對話、拒絕，或全部刪除成功 |
| `1` | 有 backend 無法檢查、忙碌、跳過、失敗或結果未明，或無法取得確認。重新預覽可查看剩餘項目 |
| `2` | 參數或啟用清單有誤，或未指定 backend 且沒有已啟用的 backend |
| `130` | 以 Ctrl+C 中斷。已完成的刪除不會復原 |

[驗收紀錄與限制](../changes/20261217_harness_history_cleanup/ACCEPTANCE.md)
