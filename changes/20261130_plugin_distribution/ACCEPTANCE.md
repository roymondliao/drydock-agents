# TASK-001 隔離驗收 · 2026-11-30

新版發布範圍為 skill-only。本次另以三個原生安裝器在隔離 Git remote 驗證 0.0.9 → 0.1.0，確認安裝與更新後的 plugin 沒有 MCP 註冊，並核對 Codex session catalog。以下含 MCP 註冊的結果屬於先前 bundle。手動設定見 [README](../../README.md#手動設定-mcp)。

三個原生安裝器均完成乾淨安裝、跨版本更新，並在新 session 的模型輸入看到預期版本的 skill。公開 GitHub 來源及 GitHub Actions 的實際 PR check 待含發行檔的 revision 可讀後驗收。

## 來源與重跑

環境為 macOS arm64，repo 基底 `9cfe635b2f60e6a190f6718ab09e25f817413798` 加本次工作樹。驗收 driver 在新暫存目錄建立 bare remote，以 Git fast-import 寫入兩個只含發行檔的 fixture revisions。舊版 0.0.9 為 `60fc259c9a11b65a3df13f17a5186ebf32a86cd7`，新版 0.1.0 為 `01a267dd06b6e9643aae37a2b1fd11d97c5581b2`。舊 skill 的描述和正文含 `OLD-DISTRIBUTION-PROBE`，新版逐位元組等於 repo 來源。

在有這三個 CLI、repo 測試依賴及 loopback 的環境執行：

```sh
scratch=$(mktemp -d)
.venv/bin/python tests/integration/plugin_distribution_acceptance.py "$scratch/hosts" --session-probes
```

driver 輸出實際版本、SHA 和命令。暫存 HOME、Claude 設定及安全儲存目錄、CODEX_HOME 與 session cwd 均在 repo 外。只傳入指定環境變數，Git 只允許 file transport，以暫存 Git 設定把指南的 HTTPS Git URL 導向 bare remote。Claude Messages 與 agy Gemini 端點使用 loopback 和虛構 key，Codex 直接輸出模型可見的 prompt。省略 `--session-probes` 可只重跑安裝、清單、檔案與 Codex catalog 核對。[agy 自訂模型端點規格](https://antigravity.google/docs/install)

## 每家原生安裝、升級及載入

首次安裝與更新均使用[指南中的完整命令](../../plugins/README.md)。驗收另外逐家讀取實際安裝目錄的 skill 和 MCP JSON，核對命令為 `dry-worker mcp`。

| Harness | 乾淨安裝及跨版更新 | 新 session 證據 |
| --- | --- | --- |
| Claude Code 2.1.332 | marketplace add、plugin install，接著 marketplace update、plugin update。更新回報 0.0.9 → 0.1.0；details 列出一個 skill、一個 MCP server。 | 兩次分別執行 `claude -p '/drydock-agents:dry-worker probe'`，模型 fixture 收到展開的 skill 正文。舊正文有標記，新正文已移除。 |
| Codex 0.172.0 | marketplace add、plugin add，接著 marketplace upgrade、plugin add。兩次清單均 enabled，cache 目錄分別為兩個版本。 | 每版另開程序執行 `codex debug prompt-input probe`，模型可見 catalog 的描述與安裝版本一致。 |
| agy 1.5.20 | 兩次對同一 repo URL 執行 plugin install。第二次顯示 replaced existing installation，list --json 顯示 0.1.0、enabled 及預期 skill/MCP。 | 兩次執行 `agy -p 'distribution probe' --output-format json`，Gemini fixture 實際收到 systemInstruction 中的 dry-worker 描述，標記由有變無。預設未登入 profile 的 print 模式回覆 authentication required。 |

## 派工與續接

另一次隔離安裝使用只在舊版描述加標記的 fixture revisions `eea24c3320b81537a08847c064cd2f40521a3038` → `014d5592acbe54f8e7721df3ae6ea19680c389ed`。新版發行檔內容相同。以下使用 repo 的 runner、tests/fixtures/entry.py 和 worker.py。後者提供固定 session ID，會檢查續接 ID 並讀取首輪 workspace 留存的訊息。三案均檢查兩輪原生工具結果、exit 0、相同 binding 以及只傳 followup 時回傳的首輪代號。

| Host 路徑 | 實際結果 |
| --- | --- |
| Claude 原生 Bash | 以 `claude -p '/drydock-agents:dry-worker verify'` 開新 session，模型 fixture 收到展開的 skill。init 顯示 plugin MCP connected。Bash 用 printf 管線呼叫 fixture CLI 的 start、resume，回覆保有 `distribution-probe`，workspace 尾碼 `3f01443c-3c55-40cb-8a37-0b3f8ffabd00`。 |
| Codex app-server | thread/start 後查 mcpServerStatus/list，來源為本次 plugin，狀態 connected。list_backends 成功，start 因缺少 Tasks 回 `-32021`。驗收 driver 再透過原生 command/exec 和 workspace-write 沙箱執行 CLI 兩輪，回覆保有 `codex-probe`，workspace 尾碼 `ee8d380c-8d7f-419a-87ff-6d86f83c6798`。這條 CLI 路徑由 driver 發動。 |
| agy 原生 run_command | 預設 headless 權限回傳 `denied_actions: command`，即使 exit 0 也沒有派工。暫存 profile 僅允許 `command(printf)` 和 `command(<fixture CLI 絕對路徑>)` 後，模型 fixture 發出的兩次 run_command 均取得 completed，回覆保有 `agy-probe`，workspace 尾碼 `836292cd-9a80-45e1-90bc-28289ae4a641`。 |

三條路徑的 worker 命令均使用 `dry-worker start --backend claude --json`，再用 `dry-worker resume --backend claude --session-id ID --workspace DIR --json`；提示詞從 stdin 傳入。MCP 的標準 task handle、拒絕與續接語意由既有整合測試覆蓋。本輪使用 fixture，未使用真實 worker 帳號。原始記錄可在本次機器暫存目錄 `tmp.8ZQsiAwbuI` 的 `rounds.jsonl`、`codex-rounds2.log`、`agy-rounds.log`、`agy-allowed2.log`、`all-sessions.log` 查閱。

## CI 與相容性

- 在隔離 Git index 重跑同步、--check 與 git diff --exit-code 成功。只改來源 skill 時，--check 指出缺少同步的檔案，CI 的重新產生步驟會產生 diff；同步並納入 fixture index 後再次執行通過。另將 mcp_config.json 從 fixture index 移出但保留檔案，追蹤檢查確實失敗。
- 重新產生完整 bundle 與 --cli-only，各自核對三份 skill、drydock-local 索引、MCP 檔案與 manifest 註冊。CLI-only 沒有 MCP 註冊。
- pytest 全套預設組合為 **105 passed，8 skipped**（原生 opt-in 測試）；發行 driver 另行執行。Claude marketplace 原生 validate 通過，附描述及作者建議。agy 掃描實際 repo 根目錄可辨識一個 skill、一個 MCP server；strict 模式警告根層既有 .mcp.json 屬 Claude 格式，agy 採用 mcp_config.json。host PATH 缺少 dry-worker 時也會警告。

## 待公開 revision 驗收

公開 GitHub URL 的匿名抓取、GitHub 預設分支提供的 marketplace 與新版檔案、實際 PR workflow 和從公開來源升級 CLI 均尚未實測。待兩個可讀版本可供比對，再於全新隔離設定移除 fixture URL 改寫，使用指南命令重跑三家首次安裝與跨版更新，記下公開 SHA、版本與新 session 證據。本次沒有建立專案 commit、push、merge 或發布。
