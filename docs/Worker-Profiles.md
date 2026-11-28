# 專用 worker profiles

`dry-worker` 按執行 runner 的作業系統帳號取得家目錄。CLI 與 MCP 共用 `~/.drydock-agents/{claude,codex,agy}/`。先設定實際要使用的 backend。已有的日常登入和個人客製留在原 profile；專用 profile 的原生預設會套用到未指定 model 或 effort 的輪次。

## 建立目錄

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
  -u ANTIGRAVITY_CONFIG_REL_DIR -u AGY_CLI_CDE_AUTH_ACTION HOME="$profile" agy
```

使用同一 HOME 執行互動式 `agy`，再用 `/model`、`/effort`、`/permissions` 設定選項。原生 agent 資料位於專用 HOME 下的 `.gemini/`。Runner 的前置權限查詢與派工都斷開控制終端。需要登入時，背景程序回傳診斷；上述手動登入是獨立操作。agy 的原生全域 deny 和本輪限制會合併，`--web` 繼續依原生 URL 權限。`search_web` 仍有 Phase 4 記錄的原生限制。[Antigravity headless](https://antigravity.google/docs/cli/headless/) · [Phase 4 agy 驗收](../changes/20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md#agy-worker)

## 派工、續接與診斷

```sh
printf '%s' '請建議三個迎新活動。' | dry-worker start --backend claude --json
```

MCP 已設定且支援 Tasks 時，使用同樣的 backend。把結果的 `backend`、`session_id`、`workspace` 一起傳給下一輪的 CLI 或 MCP `resume`。結果的 `config_dir` 可確認使用的專用目錄。啟用前只存在於日常 profile 的對話可能回 `session_unavailable`。Main agent 應交回此事，由使用者決定是否重開對話。

`backends` 回報可執行檔及 adapter。收到 `worker_profile_missing`、`worker_profile_unavailable` 或 `authentication_failed` 時，將診斷指引交給使用者。外層 host 無權存取 profile 時，可改用本來有權存取該目錄的 runner。Profile 隔離針對已知原生設定及認證入口；組織管理設定、OS 憑證庫與外層限制仍由原生機制處理。
