# Phase 1 LLD｜派出一句話，取回第一份完整回覆

Main agent 從 Codex shell 執行 CLI，或從 Codex host 呼叫 MCP，把「社區迎新活動有哪些做法？」交給 Claude Code。兩條路徑使用同一份 runner 邏輯，在各自的執行環境驗證權限。成功時，main agent 取得 worker 的完整回答，即使 worker 曾在 workspace 內寫檔也一樣。Phase 1 保存原生 session 綁定；下一句訊息的傳遞由 Phase 2 實作。[Phase 1 request](./request.md) · [系統分期](../../docs/System-Design.md#vertical-slices-與驗收)

## 1. Main agent 怎麼呼叫

| 操作 | Codex shell → CLI | Codex host → MCP |
| --- | --- | --- |
| 找 worker | `dry-worker backends --json` | `list_backends()` |
| 派一句話 | `dry-worker start --backend claude --json`，從 stdin 讀取任務文字，等待首輪結果 | `start(task, backend, model?, effort?, web?, timeout_s?)`，受理後立即回傳 `{task_id}` |
| 查結果 | `dry-worker get TASK_ID --wait-s 300 --json` | `get(task_id, wait_s=300)` |

本切片採用 `dry-worker mcp` 作為 stdio server 的啟動命令，供 host 設定使用。CLI 的 `start` 以同名選項接受 model、effort、timeout_s（`--timeout-s`）及 `--web`。例：

```sh
printf '%s' '社區迎新活動有哪些做法？' | dry-worker start --backend claude --json
```

`task` 和 `backend` 必填。兩個入口共用 Pydantic 驗證；空白任務回報輸入錯誤，有效文字保留空格與換行並原樣送入 worker。初始目錄由 runner 配置。明訂的 model／effort 覆寫 backend 預設，`web` 預設 false。執行時限預設 900 秒，合法值為 `900 + 300 × n`，n 是非負整數。CLI 的機器可讀結果寫 stdout，診斷寫 stderr；MCP server 的 stdout 專供協定使用。

### 成功、執行中及失敗

| 內容 | 兩個入口可觀察的值 |
| --- | --- |
| backend 清單 | 每筆含 backend、解析後的 executable、version、available；不可用時附原因與修正方式。available 表示本機 CLI 與 adapter 相容。 |
| 任務結果 | `task_id`、`round=1`、`status`、`response`、`error`，另記 backend、實際可知的 model／effort、耗時及可取得的用量。執行中 response 為 null。 |
| 完整回覆 | response 是原生 harness 回傳給呼叫端的最終文字，保留段落、換行與 Unicode。執行訊息、工具逐字稿及 stderr 另存為診斷。 |
| 錯誤 | 包含 code、message，以及適用的 backend、field、收到的值與修正方式。受理前的錯誤由 start 直接回傳；受理後的錯誤隨同一 task 的結果回傳。不存在的 ID 回報 task_not_found。 |

CLI 的 start 成功回覆時退出碼為 0，已受理任務執行失敗為 1，參數或受理前設定錯誤為 2。get 成功讀取紀錄即為 0，任務成敗由 status 表示。單次 get 到期回傳當時狀態；再次以同一 ID 查詢即可繼續等待。

## 2. 內部元件與執行順序

1. **發現與選擇。** `interfaces/cli.py` 或 `interfaces/mcp_server.py` 把參數交給共用 runner。`core/discovery.py` 在初始化及查詢時以 runner 自己的 PATH 分別找 codex、claude、agy，對找到的絕對路徑限時執行版本探測並比對 adapter 註冊表。Phase 1 註冊 Claude adapter。缺少 CLI、版本探測失敗、版本不相容與缺少 adapter 分別顯示；其中一項失敗仍能列出其他項目。start 在配置 workspace 前重新確認選用的 CLI。
2. **解析設定。** `core/settings.py` 合併任務覆寫與 backend 預設，Claude adapter 依最後選定的模型驗證 effort。缺少 model 回報缺少設定；省略 effort 且無預設時採用 harness 原生值。能力資訊優先使用可取得的 provider 資料，再使用套件內附、標註來源與版本的 models.toml。快照未列出的模型由 harness 確認；無法確認明訂的 effort 能生效時回報 effort_unverified。保留模型服務回報的授權原因。[模型設定契約](../../docs/Dry-Mode-Worker.md#worker-模型與-reasoning-level)
3. **受理。** `core/runner.py` 產生 UUID，透過 `core/store.py` 保存 accepted 狀態。CLI 由本次命令持有執行工作並等待；MCP 由 server 持有背景工作，記錄可讀且排程成功後才回傳 ID。排程失敗時將紀錄標為 failed 並附原因。等待某次 get 的行程結束只影響該次查詢。
4. **準備與派工。** `core/workspace.py` 配置私有的非 Git 目錄。Claude adapter 根據已解析的版本與登入方式產生可執行檔絕對路徑、argv、受限環境、cwd、dry 設定與原生輸出格式。`core/execution.py` 先做下節的權限檢查，通過後才在空 workspace 啟動正式 session，以 stdin 傳入任務。探測使用獨立 session，測試檔與探測對話均不帶入正式任務。
5. **取得結果。** 以專案設計中的 `claude -p --output-format json` 作為非互動輸出契約，在支援版本的輸出樣本上核對最終回覆、session ID、原生錯誤與用量。Runner 同時消耗 stdout、stderr，檢查子行程退出狀態與原生結果。解析失敗回報 worker_output_invalid；缺少必要的 session 綁定回報 session_unavailable，保留已取得的文字與診斷。待子行程回收並保存完整結果後，才發布 completed。[Claude adapter 設計](../../docs/Dry-Mode-Worker.md#各家-adapter-要點與已知陷阱)

## 3. 把任務交給 worker 前，如何確認隔離

執行權限由 runner 與 adapter 配置。Claude 的有效工具以 Read、Grep、Glob、Edit、Write、Bash 為基礎，按 web 開關加入 WebFetch、WebSearch。Adapter 依實測版本選擇 dry 設定及工具 allowlist，控制 user、project、plugin、skill、memory、MCP 與 hooks 等自動載入來源。登入與模型通訊由 harness 持有。Worker 的檔案工具及 shell 子行程只取得任務權限。沿用專案的遞迴防護，worker 子行程帶入 `DRY_WORKER_DEPTH=1`。[工具範圍](../../docs/Dry-Mode-Worker.md#worker-的工具範圍) · [Runner 機制](../../docs/Dry-Mode-Worker.md#runner-機制)

在正式派工所在的 host、版本與同等政策下，以不含使用者任務內容的探測取得以下證據。實作須能指出生效的設定來源及實際工具清單，並以工具執行紀錄及 runner 可獨立觀察的結果核對。原生檔案操作由 harness 的檔案權限層限制，Bash 與其後代程序由 OS sandbox 強制 workspace 與網路邊界。兩者皆須驗證。若安裝的 harness 或外層 sandbox 無法強制任一必要邊界，回報 isolation_unavailable，附 host 路徑、失敗的工具或政策與原因。旗標可用性、工具自述、模型回答均不足以單獨證明隔離。

| 邊界 | 正向與負向檢查 |
| --- | --- |
| workspace | 用 runner 建立的測試檔分別測原生讀寫工具與 Bash。確認 workspace 內讀寫成功；外部可辨識檔案經絕對路徑、含父目錄的相對路徑、指向外部的 symlink 讀寫均被拒絕。記錄實際拒絕並由 runner 複查外部檔案內容。runtime 必要資源與工作檔案分開授權。 |
| 工具及私有資料 | 比對有效工具與期望清單。其他 task、runner 紀錄、CLI 設定及原生 session 儲存位於 worker 可讀寫範圍外。以同政策的測試檔驗證，診斷紀錄避開憑證內容。 |
| web=false | 確認網頁工具未開放，Bash 對受控端點的請求遭政策拒絕；同時在該模式取得模型回覆。 |
| web=true | 確認網頁工具已開放，讓 WebFetch 與 Bash 各自向同一受控端點請求帶識別碼的測試內容。核對回傳值與端點紀錄，重測外部檔案邊界並取得模型回覆。 |

兩種網路模式使用同一可達端點，保留工具層的成功或拒絕紀錄。若端點故障、host 本身無法連模型，或工具實際未執行，記錄為未能驗證或對應的啟動錯誤，並標明失敗層。

## 4. 查詢、保存與程序回收

`accepted → preparing → running → completed` 是正常路徑。preparing 包含 workspace 建立與政策探測；running 從正式 worker 啟動開始。已受理的工作因設定、隔離、harness 或解析錯誤結束時記 failed，超過 deadline 記 timed_out，server 正常關閉造成中止記 interrupted。終態與完整回覆或錯誤作為同一筆更新發布。

- **查詢。** `wait_s` 接受非負整數，0 表示立即讀取，省略時為 300。get 先讀取快照，終態立即回傳，其餘等到狀態通知或查詢 deadline 再讀一次。跨行程 CLI 可在等待區間內輪詢私有紀錄。重複查詢只讀狀態。實際 MCP host 若提早中斷查詢，記錄其等待上限，並用相同 ID 確認 worker 是否持續執行。
- **保存。** 在 `~/.cache/dry-worker/tasks/<task_id>/` 保存私有紀錄與診斷，以同目錄暫存檔加原子替換供 CLI 與 MCP 讀取。Worker 只獲授權使用獨立的工作目錄。紀錄綁定 task ID、backend、原生 session ID、CLI 設定目錄、workspace、model、effort 與有效權限，保留給後續切片。留存任務產生的工作檔案，並使呼叫端可從結果取得其位置。
- **回收。** 單調時鐘從準備 workspace 起計，探測、正式執行及收尾共用同一輪預算。用獨立 process group 啟動子行程；逾時先終止群組，最多等 3 秒再強制回收。MCP server 收到 stdin EOF 時停止受理、回收它啟動的工作、發布可確認的狀態。受理前檢查設定的併行上限，原始 harness flags 與執行根目錄由 runner 掌控。[時間規格](../../docs/System-Design.md#等待與執行時限)

## 5. 建置與驗收

啟用目前 pyproject 的套件安裝，以 uv_build 打包 `src/drydock_agents/`、Claude adapter 的 models.toml 與 dry 設定樣板，將 `dry-worker` 和既有 `drydock-agents` 別名指向 CLI；pre-commit 歸入 dev 群組並同步 Python >=3.14.8 的 lockfile。由 adapter 使用套件資源讀取快照。安裝驗收在原始碼目錄之外執行。[專案套件規格](../../docs/System-Design.md#實作套件與執行環境)

| 對應 request | 執行方式與通過條件 |
| --- | --- |
| 安裝與 discovery | 從已建置安裝的套件執行 CLI help、backends，再以 host 啟動 stdio server 呼叫 list_backends。讓 adapter 實際讀取內附快照，檢查 CLI 缺席、adapter 缺席、版本不相容時的原因與修正。 |
| 兩條真實入口與完整回覆 | 固定 host、Claude Code 版本、模型、effort 與問題「社區迎新活動有哪些做法？」；分別經 Codex shell → CLI、Codex host → MCP 啟動。每條留下 task ID、有效工具、政策證據、全文或失敗階段。至少一條在非 Git workspace 成功。另用測試 adapter 回傳已知的多段 Unicode 文字，由 CLI start 與 MCP get 逐字比對含換行的結果。 |
| 工具與檔案 | 依第 3 節跑完內外讀寫矩陣，再讓 worker 於正式 workspace 寫下一份活動草稿並回答。核對檔案位置、completed 與回覆全文。對無法強制政策的測試 adapter，確認它從未收到原始任務。 |
| 模型與網路 | 兩條 host 路徑各測 web=false、true，逐格記錄模型呼叫、網頁工具、Bash、受控端點與檔案隔離結果。受限路徑填寫實際失敗原因。 |
| 受理、等待與逾時 | 測試 adapter 延後回覆，確認 MCP start 先回可查 ID、get(task_id, wait_s=0) 可讀進度、提前完成立即回傳、等待到期同一 ID 可再查。使用可控時鐘測 300／900 秒、1200 合法、600 與 1000 受理前失敗，再以帶有子行程的本機 fixture 驗證逾時回收。在實際 Codex host 依下節記錄長任務的等待與重查結果。 |

### 真實 host 的等待與協定測試

1. 讓 Codex host 以 STDIO 啟動安裝後的 `dry-worker mcp`，stdout 專供 MCP、診斷送 stderr。記錄 host 與 FastMCP 版本、實際協商的協定，以及可觀察的 capabilities；host 未揭露的欄位標為未知。從此 server 查詢 Claude CLI 路徑、登入與模型可達性，與 shell 入口的結果對照。記錄登入方式即可。
2. 在真實 host 連線下，以可控的長任務讓 worker 執行超過 300 秒。記錄發出 start、main agent 收到 runner task ID、get 預設等待返回、任務完成四個時間點。若 host 提早中止該次工具呼叫，記錄 server 是否仍在執行；再用同一 ID 查詢。以同一使用者及狀態目錄執行 `dry-worker get TASK_ID --json`，核對終態與全文。
3. 另測關閉 host 的正常 STDIO EOF。核對 server 回收子行程、記錄 interrupted，CLI 仍能讀到已保存的狀態。這與單次 get 等待到期是兩個獨立案例；常駐子行程與模型原生 session 的生命週期也分開觀察。

**選用的 Tasks 對照實驗。** 若 host 支援新版協定與 Tasks，在獨立測試環境安裝 `fastmcp[tasks]` 並註冊 `TasksExtension`，用 task-enabled 測試工具重跑同一工作。記錄 host 是否真的請求背景執行、main agent 何時拿到可用的 handle、client 是否自動輪詢到完成，以及是否仍能用 runner task ID 經 CLI 查詢。FastMCP client 的一般工具呼叫可以自動輪詢，不能據此推定 Codex 的呈現方式。預設 Tasks 後端使用程序內記憶體；跨重啟的任務綁定仍由 runner 保存。未協商成功時記錄版本與能力，使用普通 start/get 完成基準驗收。[官方 Background Tasks](https://gofastmcp.com/docs/servers/tasks) · [系統設計決策](../../docs/System-Design.md#fastmcp-4-與本機-host)
