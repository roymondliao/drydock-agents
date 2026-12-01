# Phase 1 驗收紀錄

## 現版驗收與重現

2026-11-27，macOS 上使用 FastMCP 與 fastmcp-tasks 4.2.6、MCP Python SDK 2.3.0 及真實 Codex app-server 0.147.0，執行非模型 fixture。先前 28 項測試、Codex 0.172.0 原生複驗與當時 driver 結果歸入下方歷史。

- **Modern STDIO。** 探測到 MCP `2026-07-28` 與 `io.modelcontextprotocol/tasks`。Start 回傳 `resultType=task`、`taskId`、`ttlMs=900000`、`pollIntervalMs=5000`。以標準 `tasks/get` 取得同一 ID 的終態與逐字相符的全文。
- **訂閱。** `subscriptions/listen` 以 `taskIds` 訂閱，實測 `notifications/subscriptions/acknowledged` 回覆的 `notifications` 為空。完成後等待期間未收到 `notifications/tasks`，全文由標準 `tasks/get` 取得。檢查 SDK 的訂閱 filter 也只涵蓋清單變更及資源更新。[SEP-2663 訂閱規格](https://github.com/modelcontextprotocol/ext-tasks/blob/main/specification/2026-07-28/tasks.md#task-status-notifications)
- **真實 Codex legacy。** 透過 STDIO 協商 `2025-06-18`，能列出 backends。刻意呼叫 start，app-server 回報 MCP `-32021`，未啟動 worker。Driver 再以背景 CLI 取得 fixture 的完整 stdout 與退出碼 0。
- **缺少 Tasks 能力的訊息。** 本機 Codex app-server 0.172.0 呼叫 `start` 時收到 `-32021` 與原來的 `data.requiredCapabilities.extensions`。回覆明示 worker 尚未啟動，並說明 MCP 專項測試應回報此結果，允許 CLI 替代的任務可在背景派工。驗收驅動確認拒絕後尚未建立 worker 工作目錄。
- **原生 Claude。** 在 macOS 已登入的 Claude Code 2.1.332 使用現版 driver 的 `--native` 模式。Modern STDIO client 的兩筆 MCP Tasks（web 關／開）各取得 473／604 字元。Codex app-server 0.172.0 協商出 2025-06-18，對需要 Tasks 的呼叫回傳 `-32021`。背景 CLI 兩筆各取得 480／598 字元。四筆都回傳原生 session ID 與正常退出碼 0。問答結果驗證了模型連線，實際 web 工具及寫檔權限另行驗收。
- **同時處理其他工作。** 另一次使用 FastMCP client 的 `call_tool_task` 與背景 CLI 呼叫共用的 `Runner.run`。MCP client 取得 handle 後，兩個 worker 都還在執行，已能完成一次獨立的 backend 查詢。最後兩個呼叫都收到全文，工作目錄內無結果檔。本次驗收觀察到 host 端收齊結果，沒有測試各 host 的主對話自動喚醒。

現版 36 項測試通過，含 Claude 原生啟動與讀檔時的路徑規則、標準 `tasks/cancel`、STDIO EOF、背景 CLI SIGTERM 與執行逾時的程序回收。Ruff 0.15.5、ty 0.0.78 與 `git diff --check` 通過。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=1 .venv/bin/python -m pytest -q
uvx ruff@0.15.5 check src tests
uvx ruff@0.15.5 format --check src tests
uvx ty@0.0.78 check src tests
.venv/bin/python tests/integration/codex_acceptance.py /tmp/drydock-standard-tasks
```

### CLI backend 與 WebFetch 手動回歸

先前只預先允許 WebFetch 與 WebSearch 時，在本機已登入 Claude 的環境開啟 `--web`，請 worker 在自己的 cwd 執行 `curl -fsSL https://gofastmcp.com/docs/integrations/mcp-json-configuration.md -o page.md`。原生 Bash 權限拒絕，沒有產生 `page.md`。Worker 交回文字回覆，退出碼為 0；`tool_permission_denied.detail` 附上原生回報的指令、工具呼叫 ID，並標明原因未提供。本案例僅驗證這次拒絕，無法從中判定先前含 `mkdir`、`cd` 的複合指令命中了哪條規則。

使用原生 Claude 登入，以 `dry-worker start --backend claude --json` 派工，省略 model 與 effort，取得原生模型 `claude-opus-5-5`、`effort=backend_default` 與退出碼 0。該次未開啟 web，worker 回報 Bash 抓取網頁需要授權。以同一問題加上 `--web` 再測，取得設定頁摘要與退出碼 0；該次結果無法辨識單一模型，`model` 回傳 null。

加入原生 Bash 的 curl／wget 允許規則後，從標準 MCP Tasks 以 `web=true` 重跑同一個 curl 指令，原生 worker 成功在私有 workspace 寫入 `page.md`。結果為 `completed`，退出碼 0，警告清單為空。將檔案與獨立 curl 下載逐位元組比對，兩份原始 Markdown 相同（15,553 bytes，SHA-256 `771acb326b46dc9747987d534eb5808c53d6ca853424671c3ffe62217f3ac51d`）。這項實機驗收涵蓋 curl；wget 由 adapter 參數測試涵蓋。

在終端保持 stdin 開啟，執行 `.venv/bin/dry-worker start --backend codex`。CLI 立即以 stderr 說明此版本尚無 Codex worker adapter、列出可用的 Claude backend，退出碼為 2。

以 Claude Code 2.1.332、`claude-sonnet-5-5`、`effort=high` 及 `--web` 重跑「請閱讀這篇 https://gofastmcp.com/docs/more/settings blog 內容」。本次原生 session 中，WebFetch 對指定 URL 回傳成功且有頁面內容。CLI 取得完整回答與退出碼 0。原生 usage 的 `server_tool_use.web_fetch_requests` 本次仍為 0，因此此欄位不能單獨判斷 WebFetch 是否成功。WebSearch 及 Bash 的網路行為另行驗收。

### Claude safe mode 的 hooks 與 plugins

在 Claude Code 2.1.332 的暫存設定目錄安裝帶有自訂 agent 的測試 plugin，配置使用者和專案的 SessionStart hooks。一般啟動與只加 dry JSON 設定的對照組均執行兩個 hooks，啟動事件均列出 plugin 提供的 agent。改用 worker 實際參數後，兩個 hooks 都未寫入標記，agent 也從可用清單消失。Claude 的啟動事件仍可列出已安裝 plugin 的名稱。另從已登入的 CLI 派工，在私有 cwd 寫入並讀回 dry-check.txt，核對檔案內容，退出碼 0、警告數 0。管理政策的 hooks 依 Claude 原生規格執行，本次未部署組織政策。[原生對照測試](../../tests/integration/test_claude_native_dry.py)

### 讀檔時的路徑規則

Claude Code 2.1.332 在同一份暫存 workspace 中分別以一般模式及 Claude adapter 的實際 dry 參數執行。檔案 `sample.py` 與僅匹配 `**/*.py` 的 `.claude/rules/python.md` 各含一段不同的識別文字。本機測試端點在第一個模型請求回傳相同的 Read 工具呼叫，第二個請求則用來核對 Claude 實際交給模型的內容。

| 觀察 | 一般模式 | Dry mode |
| --- | --- | --- |
| 讀檔前的請求含規則文字 | 否 | 否 |
| Read 成功並回傳檔案識別文字 | 是 | 是 |
| 讀檔後的模型上下文含規則文字 | 是 | 否 |

在可監聽 loopback 的環境執行 `DRY_WORKER_TEST_NATIVE_CLAUDE=1 .venv/bin/python -m pytest -q tests/integration/test_claude_scoped_rule.py` 即可重現。測試使用暫存 profile 與本機模型替身，無須 Claude 帳號。[測試程式](../../tests/integration/test_claude_scoped_rule.py)

### Worktree 內的原生工具驗收

2026-11-27，在 detached worktree 下建立私有 workspace，用本機已登入的 Claude Code 2.1.332 從 CLI 派工。只列出 `--tools Read,Grep,Glob,Edit,Write,Bash` 時，Claude 回報 Write 需要核准，workspace 中沒有草稿。加入單次 `--allowedTools "Edit(/**)"` 後，以相同方式派工，省略 `--web` 與模型參數。原生 session `606b0571-d655-4474-95d0-87689c3ea29d` 的 Bash（pwd）、Write、Read 均成功。CLI 警告數為 0，獨立讀取 `welcome-draft.md`，略去結尾換行後與 CLI 回覆逐字相符。這次沒有額外加入 Read 或 Bash 的允許規則。

另一次 CLI 派工開啟 `--web`，原生 session `bc8d4a6a-940a-4ccf-a29c-c8013cecef5f` 實際呼叫 WebSearch 並取得搜尋結果。該次 usage 的搜尋計數為 0，驗收以原生工具結果為準。

## 歷史量測（28 項測試與自訂 MCP get）

Runner 直接交付文字結果，工作目錄僅留 worker 產物。CLI 使用 `start`。MCP 在派工的同一活服務以 `get` 取得結果，第一次終態交付後舊 ID 失效。未取得的完成結果留在原程序，main agent 可稍後領取。已有 get 在等待時直接回覆該次呼叫。當時的 driver 核對同服務交付和交付後失效，305 秒案例遇到 host 查詢時限後會再在同一服務等待。下方歷史量測屬於結果落盤的舊版，包含當時的 CLI/MCP 複驗及舊 driver 行為。

當時在 macOS 通過 28 項測試，含 Claude 原生非秘密 fixture。Ruff 0.15.5 與 ty 0.0.78 對 `src tests` 也通過。STDIO 測試涵蓋時間到期後再次等待、終態交付、另一個活服務及重啟後不可查、EOF 回收與無 runner 紀錄。另以已登入的本機 Claude 經 CLI 及真實 Codex app-server 的 STDIO MCP 派工，兩個入口各測 web 開、關，共四筆文字結果皆為 completed，取得非空回答與原生 session ID。四個 worker 工作目錄內均無檔案。MCP 兩筆終態交付後，再查同一 ID 均回報 task_not_found。這次 STDIO 協商協定為 2025-06-18，未宣告 Tasks。

另一組 STDIO fixture 連續派出兩個問題，再查詢 backend。兩次派工與 backend 查詢共 0.52 秒，當時第一個 worker 仍為 running。以相反順序取回結果，兩份全文各自對應原始問題，工作目錄留下 fixture 自己寫的檔案。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=1 uv run --locked pytest -q
uvx ruff@0.15.5 check src tests
uvx ruff@0.15.5 format --check src tests
uvx ty@0.0.78 check src tests
python tests/integration/codex_acceptance.py /tmp/drydock-live-delivery
```

## 歷史量測（結果落盤版本）

從「安裝與 fixture」起的測試次數、狀態目錄、跨入口／重啟查詢、真實登入與等待量測均記錄舊版本。含舊命令的段落僅供追溯；以本頁上方的現版指令重現。

## 安裝與 fixture

```sh
uv sync --locked
uv run pytest -q
uv run dry-worker --help
uv run dry-worker backends --json
```

`dry-worker` 與 `drydock-agents` 共用 CLI，`dry-worker mcp` 提供 STDIO 工具。本次 CLI 及真實 Codex MCP 均找到 Claude 2.1.332、Codex 0.147.0 與 agy 1.5.17，Phase 1 只對 Claude 回報可派工。Fixture 重現版本未知、CLI 缺席及 adapter 缺席，並驗證版本未知的 Claude 仍可派工。

前一輪通過 22 項自動化測試、Ruff、型別檢查及 lockfile 檢查。當時也從原始碼目錄外驗證了已安裝 wheel 的 CLI 別名、STDIO MCP discovery、快照與 dry 設定資源。

Wheel 資源 `adapters/models.toml` 的 `[provider.claude]` 保存快照來源、查核日期與 CLI 版本。`[provider.claude.models]` 每個 model ID 對應 effort 陣列。讀取時以 `models.get(model)` 區分缺少的模型（未知）與 `[]`（無可調 effort）。快照供參考，模型與 effort 交由原生 Claude 判定。

Fixture 驗證 stdin 原文、Unicode 全文、session ID、原生錯誤及跨入口查詢。程序測試涵蓋 300 秒查詢預設、900 秒執行預設、逾時 process group 回收及正常 STDIO EOF 後的 `interrupted`。Fixture 的回覆和工具參數證據不代表真實模型或工具行為。

Runner 預設從 `~/.config/dry-worker/config.toml` 載入設定。`DRY_WORKER_CONFIG` 可指定 TOML，`DRY_WORKER_STATE_DIR` 可指定同一使用者的 CLI 與 MCP 共用狀態目錄。舊設定檔的探測與網域欄位會被忽略。Claude 沿用啟動環境的原生登入與設定。

```toml
[backends.claude]
model = "claude-sonnet-4-6"
effort = "medium"
```

## 本次真實 Claude 派工

這一節記錄前一輪受限環境。固定模型 `claude-sonnet-4-6`、effort `medium` 與問題「社區迎新活動有哪些做法？」。兩條入口、兩種 web 設定均直接啟動 Claude，Claude 原生回應 `Not logged in · Please run /login`，runner 以 `authentication_failed` 保存。兩筆 MCP 終態再由 CLI 查詢核對。

| 入口 | web | Task ID |
| --- | --- | --- |
| Codex 執行環境 → CLI | false | `4c23a0f3-b1f8-4e1a-b1cf-abfd8c7ee0e1` |
| Codex 執行環境 → CLI | true | `d7fe4ceb-2551-42bf-8444-53758db61225` |
| Codex app-server → STDIO MCP | false | `60764da0-f770-4b93-a906-530849e937b3` |
| Codex app-server → STDIO MCP | true | `b47666c3-9f88-40fd-9ed9-d36110062c86` |

`web=false` 的工具請求省略 WebFetch／WebSearch，`web=true` 加入兩者。這組受限環境測試只驗證了原生登入失敗時的回報。本機已登入環境的模型回覆、session 與寫檔結果見[獨立複驗](#本機原生登入環境的獨立複驗)。實際 web 工具與 Bash 網路行為仍待驗收。

在 repo 外執行下列命令可重現。驅動程式直接使用實際 Codex app-server 的 MCP 工具介面，長等待部分使用 fixture。[驗收驅動程式](../../tests/integration/codex_acceptance.py)

```sh
printf '%s' '社區迎新活動有哪些做法？' |
  dry-worker start --backend claude --model claude-sonnet-4-6 --effort medium --json

python /path/to/repo/tests/integration/codex_acceptance.py /tmp/drydock-acceptance
```

## Dry 上下文與原生權限

**CLI 與文件依據。** 本機 2.1.332 的 `--help` 表示 `--safe-mode` 保留登入、模型與一般 permissions，也保留管理政策及政策 hooks。Claude 的官方 CLI 文件同時說明它會停用一般 hooks 與本機自訂內容。一般 `PreToolUse` hook 可以拒絕工具呼叫。`--restricted` 則忽略 user／project／local 設定，因此也可能失去這些來源中的原生權限或 sandbox 設定。[Claude CLI 參數](https://code.claude.com/docs/en/cli-reference) · [PreToolUse](https://code.claude.com/docs/en/hooks#pretooluse)

**原生 sandbox。** 正常命令保留 Claude 的設定來源，dry overlay 只放附加功能與指令檔設定。若原生設定採用 `sandbox.enabled`、`failIfUnavailable`、`allowUnsandboxedCommands` 或自有檔案／網路規則，這些欄位仍由原生設定合併及執行。外層宿主限制也繼續生效。[設定優先順序](https://code.claude.com/docs/en/settings) · [原生 sandbox 設定](https://code.claude.com/docs/en/sandboxing#turn-off-the-retry-with-strict-sandbox-mode)

**前一輪啟動觀察。** 在暫存 cwd 以 Claude 2.1.332 的 `--tools ""`、`--include-hook-events` 與 stream JSON 比較原生設定、當時的 dry overlay 與 safe mode。三種啟動均加上同一份測試用 Claude 原生 sandbox 設定（enabled、failIfUnavailable 開啟，allowUnsandboxedCommands 關閉），都在登入時停止。基準與 dry overlay 都出現 SessionStart hook 事件及成功的 UserPromptSubmit hook 回報，safe mode 沒有這些 hook 事件。測試中 SessionStart hook 回報執行錯誤，因此只確認事件有送出。當時沒有執行 Bash 或驗證受管理 hooks 的實際行為。

**加入 safe mode 前的設定與限制。** 當時的 overlay 同時使用 `instructionFiles: managed-only` 與 `claudeMdExcludes`，排除一般指令檔及規則，保留受管理指令與原生 hooks。雲端同步開關與本機 plugin 載入是獨立行為。本機 plugins、hooks 與其他來源仍可能注入內容。完整 dry 上下文，以及認證後的原生 sandbox、工具權限與網路行為，仍待驗收。[Claude 指令檔設定](https://code.claude.com/docs/en/memory#choose-which-instruction-files-load) · [claudeMdExcludes](https://code.claude.com/docs/en/settings-reference#claudemdexcludes)

## Codex host 等待行為

前一輪在真實 Codex app-server 上執行 305 秒 fixture，task ID 為 `1f0af5e5-fce9-49da-a804-200ff8ed8092`。STDIO 協商 MCP `2025-06-18`，client 宣告 form／URL elicitation，server 宣告 logging、prompts、resources 與 tools。

| 事件 | UTC |
| --- | --- |
| 送出 `start` | 07:03:49.505503 |
| Host 取得 task ID | 07:03:49.534990 |
| 送出預設 `get` | 07:03:49.535067 |
| Host 工具呼叫達 300 秒時限 | 07:08:49.553909 |
| 同一連線以 `wait_s=0` 讀到 `completed` | 07:08:55.565178 |
| CLI 讀到逐字相同的 JSON 終態與回覆 | 07:08:55.816149 |

Host 回傳 `timed out awaiting tools/call after 300s`，而 server 持續運作。同一 task ID 隨後取回以下全文，包含末尾換行。

```text
第一段 🌱

社區迎新活動有哪些做法？
第二段　再見。
```

## 歷史紀錄

先前版本使用 runner 自建的 Seatbelt 與登入探測。當時兩條 Codex 入口在 runner 的內層 sandbox 探測均得到 `sandbox-exec: sandbox_apply: Operation not permitted`。獨立本機行程通過該探測後，使用當時的隔離設定目錄在登入檢查失敗。這些結果屬於舊派工流程。當時另一筆 305 秒 fixture `b7d60d71-b636-42ff-a5bf-b2e1898d79f7` 也曾遇到 host 的 300 秒工具時限並順利跨入口取回終態。

## 本輪 crash、等待與 dry 回歸

在 macOS 上以真實子行程驗證空 stdout、截斷 JSON、完整錯誤 JSON 三種 `SIGKILL` 結果。兩個 `get` 都能讀到 `exit_signal=9`、同一終態及錯誤。診斷檔保留原始 stdout 片段及 stderr，可解析的部分回覆及原生 session ID 仍可查詢。每筆只啟動一次。正常退出碼、舊紀錄缺少退出欄位、執行逾時與 STDIO EOF 也有覆蓋。

等待測試驗證 MCP `start` 先回 ID、兩個入口各自等待後讀得同一終態和全文、`get(0)` 立即取快照。另用測試時鐘驗證 300 秒查詢上限與跨行程 0.2 秒輪詢，並驗證 CLI `start` 的等待沒有查詢上限、取消查詢後工作仍能完成。前一輪真實 Codex host 的 305 秒紀錄另列於上文。

加入 safe mode 前，以已安裝的 Claude 2.1.332 對照合成的非秘密設定。基準觀察到使用者及專案的 `CLAUDE.md`、`CLAUDE.local.md` 與一份啟動規則載入。套用實際 dry overlay 後沒有這四筆載入事件，兩組測試的使用者及專案 `SessionStart` hooks 均實際執行。Fixture 設定包含嚴格原生 sandbox、Bash deny 與 `PreToolUse` deny hook，兩組設定檔內容一致。測試在原生登入檢查停止，未觸發工具或權限 hooks，兩組也都未觸發按需規則。實際 sandbox 執行、受管理設定、按需規則及本機 plugins 仍待驗收。Runner 結果標示 `permissions.context_filter=partial`。[原生 fixture](../../tests/integration/test_claude_native_dry.py)

本輪 29 項測試通過，包含原生 Claude fixture。專案 hook 指定的 Ruff 0.15.5 與 ty 0.0.78 對 `src tests` 均通過。先備妥鎖定的依賴，再執行下列檢查。

```sh
DRY_WORKER_TEST_NATIVE_CLAUDE=1 uv run --locked pytest -q
uvx ruff@0.15.5 check src tests
uvx ruff@0.15.5 format --check src tests
uvx ty@0.0.78 check src tests
```

## 本機原生登入環境的獨立複驗

2026-11-27，先以原生 Claude CLI 查詢登入狀態。受限的 Codex shell 得到 loggedIn=false，經核准的本機程序則得到 true。以下使用本機程序執行上述驗收驅動的 --skip-long 路徑，保留 Claude 原生設定。CLI 列是本機直接呼叫，MCP 列是由本機啟動的真實 Codex app-server 透過 STDIO 派工。

| 入口 | web | Task ID | 回覆字元數 |
| --- | --- | --- | --- |
| CLI | false | `3e46e9f3-9443-4310-9522-83c806763574` | 530 |
| MCP | false | `dad0c9cf-9977-47cb-956a-d2a83fd7ae63` | 572 |
| CLI | true | `5b231869-6570-42f5-a49e-2bb1c907bcab` | 491 |
| MCP | true | `31d8248e-6f4c-4cf9-915e-50da95d3563c` | 563 |

四筆迎新問題均取得非空原生 session ID，runner 的 response 與 Claude 最終文字逐字相符。兩筆 MCP 回覆均由獨立 CLI 查詢比對終態及全文。這些結果驗證兩種 web 設定下的模型連線。

Runner 統一等待邏輯後，再以相同入口與 web 設定各跑一次。CLI 的兩筆任務為 `43681133-25f9-4e48-8f42-4535bc96c945` 與 `0d9b3b4c-0c9e-4b2a-b1bb-73e73e0e21c0`，MCP 的兩筆為 `2e7d8972-72fc-4aba-9e62-67ae16740d79` 與 `e2116641-c130-43a9-87a3-4be5059e4b60`。四筆均為 `completed`，退出碼為 0，皆有 session ID，回覆與原生 stdout 的最終文字逐字相符。

另為上述兩筆 CLI 任務分別啟動新的 STDIO MCP server，指定相同狀態目錄後呼叫 `get(task_id, wait_s=0)`。兩份 MCP 回傳紀錄均與原始 CLI JSON 完全相同。

另一次本機 CLI 寫檔案例（task ID `54939094-d59d-45c2-8954-551511501f41`）取得完整文字回答，Claude 回報寫入需要授權。獨立檢查確認 workspace 中沒有 welcome-draft.md。completed 表示模型已回覆；檔案沒有產生，本次記為寫檔未通過。
