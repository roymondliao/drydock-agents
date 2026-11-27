---
id: LLD-20261126-PHASE-01-ISOLATED-RESPONSE
title: "Phase 1｜派出一句話，取回第一份完整回覆 Low Level Design"
status: draft
---

# Phase 1｜派出一句話，取回第一份完整回覆 Low Level Design

## Contract status

本文件整理本階段規劃中的契約。[System Design](./DESIGN.md) · [需求與驗收](./README.md#驗收條件)

Main agent 從 Codex shell 執行 CLI，或從 Codex host 呼叫 MCP，把「社區迎新活動有哪些做法？」交給 Claude Code。兩條路徑使用同一份 runner 邏輯，沿用各自執行環境與原生政策。成功時，main agent 取得 worker 的完整回答，即使 worker 曾在 workspace 內寫檔也一樣。Phase 1 隨結果回傳原生 session ID；下一句訊息的傳遞由 Phase 2 實作。[Phase 1 request](./README.md) · [系統分期](../../docs/System-Design.md#vertical-slices-與驗收)

## Main agent 怎麼呼叫

| 操作 | Codex shell → CLI | Codex host → MCP |
| --- | --- | --- |
| 找 worker | `dry-worker backends --json` | `list_backends()` |
| 派一句話 | Host 背景執行 `dry-worker start --backend claude --json`，從 stdin 傳入任務文字 | 呼叫 task-required 的 `start(task, backend, model?, effort?, web?, timeout_s?)`，收到標準 `resultType: "task"` 與 `taskId` |
| 取結果 | Host 監看背景程序的 stdout 與退出碼，完成後交給 main agent | Host 以標準 `tasks/get` 取得含 `result.structuredContent` 的終態，再交給 main agent |

本切片採用 `dry-worker mcp` 作為 stdio server 的啟動命令，供 host 設定使用。CLI 的 `start` 以同名選項接受 model、effort、timeout_s（`--timeout-s`）及 `--web`。例：

```sh
printf '%s' '社區迎新活動有哪些做法？' | dry-worker start --backend claude --json
```

`task` 和 `backend` 必填。兩個入口共用 Pydantic 驗證；空白任務回報輸入錯誤，有效文字保留空格與換行並原樣送入 worker。初始目錄由 runner 配置。明訂的 model／effort 覆寫 backend 預設，`web` 預設 false。執行時限預設 900 秒，合法值為 `900 + 300 × n`，n 是非負整數。CLI 在讀取 stdin 前先檢查指定 backend 的 adapter 及執行檔；不可派工時立即以退出碼 2 回報。CLI 的機器可讀結果寫 stdout，診斷寫 stderr；MCP server 的 stdout 專供協定使用。

### 成功、執行中及失敗

| 內容 | 兩個入口可觀察的值 |
| --- | --- |
| backend 清單 | 每筆含 backend、installed、executable、version、available。安裝但無法讀到版本時，version 為 null。Available 表示執行檔與 Phase 1 adapter 都存在。不可派工時附原因與修正方式。 |
| 任務結果 | `round=1`、`status`、`response`、`error`，另記 backend、model、要求的 effort、耗時及可取得的用量。背景執行狀態由標準 Task handle 表示。 |
| Worker 退出 | 回收 worker 後，正常退出記錄 `exit_code`，由訊號終止則記錄正數 `exit_signal`。兩欄最多有一個值。尚未確認退出或未啟動 worker皆可回傳 null。CLI `start --json` 與 MCP 的終態工具結果 都回傳這兩欄。 |
| 完整回覆 | response 是原生 harness 回傳給呼叫端的最終文字，保留段落、換行與 Unicode。原生 stdout／stderr 只在執行期間用於解析。 |
| 錯誤 | 共用診斷模組提供 code、severity、message 與 remedy；適用時附原生 detail、backend 及欄位。warnings 列出非致命情況。CLI 的 JSON 與 MCP 工具結果使用同一結構，CLI 的 stderr 顯示摘要與下一步。未宣告 Tasks 的 MCP start 回傳標準 `-32021`，並在 `data.requiredCapabilities` 保留缺少的擴充。協定錯誤的 `message` 說明 worker 尚未啟動，MCP 驗證應回報結果，允許 CLI 替代時可由 host 在背景派工並收取輸出。 |

CLI 的 start 成功時退出碼為 0，已開始執行的任務失敗為 1，參數或受理前設定錯誤為 2。MCP 的標準 Task `completed` 代表工具執行已產生結果。Worker 的執行結果另由 `structuredContent.status`、退出碼或訊號判讀。

## 內部元件與執行順序

1. **發現與選擇。** CLI 和 MCP 共用 `core/discovery.py`。`adapters/__init__.py` 集中登記 backend、執行檔名稱與 adapter。Runner 依自身 PATH 找到絕對路徑後，對每個執行檔限時執行 `--version`。版本探測失敗時保留安裝及派工狀態。Phase 1 只有 Claude 可派工。Start 在建立 workspace 前重新查找所選執行檔。
2. **解析設定。** Model 與 effort 均可省略。Adapter 只傳入本次派工指定的欄位，其他欄位交由本機 harness 設定決定。Claude 決定模型是否可用、effort 是否接受，以及實際如何套用。`adapters/models.toml` 以 `[provider.claude]` 記錄快照來源與版本，`[provider.claude.models]` 的每個 model ID 對應一行 effort 陣列。缺少 model ID 表示未知，空陣列表示無可調 effort。Runner 記錄要求的 effort，並在原生結果有明確資料時記錄實際模型。[模型設定契約](../../docs/Dry-Mode-Worker.md#worker-模型與-reasoning-level)
3. **受理。** MCP extension 受理、排程並發出唯一的 task handle。CLI 和 MCP 都呼叫同一個 `Runner.run` 執行至完成。Workspace 目錄名稱為內部 UUID。
4. **準備與派工。** Runner 建立私有、非 Git 的 cwd，按 adapter 給定的參數啟動已安裝的 Claude CLI，以 stdin 傳入任務原文。子行程繼承 runner 環境，額外設定 `DRY_WORKER_DEPTH=1`。Claude 維持原生登入與設定來源。Runner 管理工作目錄與子行程，檔案、shell 與網路權限交由原生政策及外層 host 強制。
5. **取得結果。** 程序回收時取得 OS 退出碼或訊號。從原生輸出解析完整文字、session ID、用量與能辨識的原生錯誤。空 stdout 或截斷 JSON 仍回傳退出事實，能解析的部分回答照常交付。Runner 直接交付結果，重試由呼叫端另行決定。

## Dry 工具、原生登入與權限

Claude adapter 以 `--tools` 請求 Read、Grep、Glob、Edit、Write 與 Bash。預設 `web=false` 省略 WebFetch 和 WebSearch，`web=true` 將兩者加入 `--tools`，同時傳入原生允許規則 `WebFetch`、`WebSearch`、`Bash(curl *)`、`Bash(wget *)`，供 worker 抓取網頁或在 workspace 下載原始檔案。實際工具可用性以 Claude 與 host 的有效政策為準，Bash 的連線與 Claude 本身的模型連線各由其原生政策及執行環境決定。

Dry 模式須停用會注入上下文的本機 plugins、指令檔及其他自訂內容。這版使用 strict MCP config、停用 slash commands 與 Chrome，請求停用自動記憶、Claude.ai connectors、Artifact 及雲端 plugin／skill 同步。保留 `instructionFiles: managed-only`，並用原生 `claudeMdExcludes` 排除一般 `CLAUDE.md`、`CLAUDE.local.md` 與 `.claude/rules/` 來源。這些排除規則只作用於上下文載入，受管理的指令仍照原生政策載入。已用原生 fixture 驗證啟動指令檔與規則的排除，及使用者／專案啟動 hooks 的保留。回覆中的 `permissions.requested_tools` 是工具請求，`permissions.context_filter=partial` 表示整體上下文只完成部分限制。本機 plugins、hooks 及其他來源仍可能注入內容，按需載入與受管理情境仍待測。[Claude CLI 參數](https://code.claude.com/docs/en/cli-reference) · [原生指令檔設定](https://code.claude.com/docs/en/memory#choose-which-instruction-files-load) · [claudeMdExcludes](https://code.claude.com/docs/en/settings-reference#claudemdexcludes)

Claude 沿用使用者及管理設定中的 `permissions`、`sandbox` 與 hooks。Adapter 的設定不覆寫這些欄位。Claude 2.1.332 的 `--restricted` 會忽略 user／project／local 設定。原生 `--safe-mode` 保留登入、模型、權限與受管理的政策 hooks，也會略過可用來拒絕工具呼叫的一般 hooks。這兩個選項均未用於正常派工。若原生政策要求 sandbox，是否允許啟動或重試仍依 Claude 自身的設定與外層權限。[Claude 設定優先順序](https://code.claude.com/docs/en/settings) · [Claude 原生 sandbox](https://code.claude.com/docs/en/sandboxing#turn-off-the-retry-with-strict-sandbox-mode) · [PreToolUse](https://code.claude.com/docs/en/hooks#pretooluse)

私有 cwd 提供個別任務的起始目錄，檔案讀寫邊界以有效政策為準。真實 host 驗收可用已授權的測試資料觀察原生工具及網路行為，遇到登入或政策限制時保留原生錯誤及未能觀察的項目。正常派工直接執行使用者任務。

## 標準 Tasks 與程序回收

- **能力檢查。** 支援 MCP `2026-07-28` 的 host 由 `server/discover` 檢查 `io.modelcontextprotocol/tasks`，並在呼叫中宣告該能力。FastMCP 4.2.6 註冊 `TasksExtension(url="memory://")`，`start` 採 `TaskConfig(mode="required")`。能力未知時呼叫一次 `start`。取得 handle 後沿用該任務。收到 `-32021` 表示派工前遭拒，MCP 專項測試直接回報此結果；一般任務若允許替代入口，可另走背景 CLI。同步 `list_backends` 仍可用。
- **交付。** 標準 Tasks extension 持有 `taskId` 與記憶體結果，協定回傳 `ttlMs` 與 `pollIntervalMs`。FastMCP 4.2.6 的預設 TTL 為 900 秒，長時間執行或延後取結果的部署可依該套件的 `FASTMCP_DOCKET_EXECUTION_TTL` 設定。Runner 無第二份快取、CLI 查詢命令或自訂 MCP get。程序重啟後舊 handle 失效。
- **完成通知。** SEP-2663 可選用 `subscriptions/listen` 的 `taskIds` 與 `notifications/tasks`。本機 4.2.6 訂閱確認沒有接受 `taskIds`。支援 Tasks 的 host 可依 `pollIntervalMs` 透過 `tasks/get` 取得終態後交付 main agent。此路徑是 host 輪詢。[Tasks extension 規格](https://github.com/modelcontextprotocol/ext-tasks/blob/main/specification/2026-07-28/tasks.md) · [FastMCP 背景 Tasks](https://gofastmcp.com/docs/servers/tasks)
- **檔案成果。** Runner 不寫任務紀錄、task log 或原生 stdout／stderr 檔。工作檔案留在私有 cwd。預設 `~/.cache/dry-worker/workspaces`，可用 `workspace_root` 或 `DRY_WORKER_WORKSPACE_ROOT` 指定。舊 `state_dir`／`DRY_WORKER_STATE_DIR` 只作工作位置的相容輸入，對應其下的 `workspaces`。既有快取與工作成果原地保留。
- **程序回收。** 原生 CLI 在獨立 process group 直接啟動。準備 workspace、涵蓋輸出解析的單輪執行期限與原生工具政策沿用。逾時、背景 CLI 的 SIGTERM 或 Tasks 取消先終止群組，最多等 3 秒後強制回收。Tasks worker 併發與 runner 執行上限都使用 `max_workers`。收到 STDIO EOF 時先回收實際子行程，再完成 Tasks extension 收尾。 `tasks/cancel` 是標準合作式取消，取消確認可能早於 OS 回收。

## 建置與驗收

啟用目前 pyproject 的套件安裝，以 uv_build 打包 `src/drydock_agents/`、`adapters/models.toml` 與 Claude dry 設定，將 `dry-worker` 和既有 `drydock-agents` 別名指向 CLI；pre-commit 歸入 dev 群組並同步 Python >=3.14.8 的 lockfile。由套件資源讀取快照。安裝驗收在原始碼目錄之外執行。[專案套件規格](../../docs/System-Design.md#實作套件與執行環境)

| 對應 request | 執行方式與通過條件 |
| --- | --- |
| 安裝與 discovery | 從已建置安裝的套件執行 CLI help、backends，再以 host 啟動 stdio server 呼叫 list_backends。讀取內附快照，核對 CLI 缺席、版本未知與 adapter 缺席時的狀態。 |
| 兩條真實入口與完整回覆 | 固定 host、Claude Code 版本、模型、effort 與問題「社區迎新活動有哪些做法？」；分別經 Codex shell → CLI、Codex host → MCP 啟動。記錄 MCP handle、全文或原生失敗原因，並註記能觀察的工具或權限行為。至少一條在非 Git workspace 成功。另用測試 adapter 回傳已知的多段 Unicode 文字，由 CLI start 與標準 Tasks 終態結果 逐字比對含換行的結果。 |
| 工具與檔案 | 用 fixture 驗證私有 cwd、工具請求與原生錯誤的回傳。用非秘密的原生設定 fixture 觀察啟動指令檔、規則及 hooks。在可用的真實入口讓 Claude 於 cwd 寫一份活動草稿並回答，核對工作檔案、狀態與全文。 |
| 模型與網路 | 以 web=false、true 核對送出的工具清單。可用的實機路徑記錄實際的模型、網頁工具與權限行為，受限時記錄原生原因與未驗證處。 |
| 受理、等待與逾時 | Modern client 驗證原生 Task handle、終態全文、取消與服務重啟；legacy client 驗證能力錯誤與無派工。Runner 測試執行逾時與 process group 回收。 |
| 退出與診斷 | 正常退出及 SIGKILL fixture 驗證完整回答、退出事實及原生錯誤，工作目錄只含 worker 產物。 |

### 真實 host 與 modern client 測試

以驗收 driver 核對 modern STDIO 的 discovery、task handle、訂閱確認與 `tasks/get`，再核對真實 Codex app-server 協商出的協定。Legacy host 照常查 backend，派工以背景 CLI 的 stdout、退出碼交付。Driver 預設使用非模型 fixture。具原生登入時可加 `--native`，依原生權限驗證兩種 web 設定。[驗收紀錄](./ACCEPTANCE.md#現版驗收與重現)
