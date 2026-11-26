# Dry-Mode Worker 系統設計（v1 草案）

Main agent 在本機選擇 worker，直接傳入問題或任務描述。Worker 依文字與對話脈絡理解要做的事。Runner 在指定的工具、檔案與網路權限下啟動原生 harness，傳回 worker 的完整回覆，並保存原生 session 供追問。一般派工可以在隔離的工作目錄中完成，無須提供 Git repo 或指定交付物類別。v1 的完成條件是 main agent 能從支援的 host 派工、取得完整回答、在同一 session 追問，並在重啟後找回工作。Claude Code、Codex、agy 都是派工 plugin 的目標 host。v1 的 worker backend 為 Claude Code 與 Codex，agy worker 排在 v1.1。角色定義、元件圖與操作時序沿用[術語表](./Glossary.md)及[架構與流程](./Dry-Mode-Worker.md#元件關係圖)。

## 元件之間的契約

| 元件 | 負責的決定與資料 |
| --- | --- |
| Main agent 與派工 skill | Main agent 選 backend、傳入任務描述，再依回覆決定追問、結束或交接。派工與續接指引共用一份 SKILL.md。純 CLI 環境可透過原生 plugin 安裝指引；能啟用 MCP skill 的 host 可直接讀取同一份內容。 |
| 對外介面層 | Main agent 從 host 的 shell 執行 `dry-worker` CLI 時，可等待一輪完成。MCP 的 `start`、`resume` 在 runner 受理後回傳 task ID，host 用 `get(task_id, wait_s)` 查詢狀態與最近結果。等待逾時只結束該次查詢。主動中止的使用情境見下文。兩個入口共用驗證規則和錯誤碼。 |
| Runner | 偵測本機 backend、管理 task、workspace 與子行程，保存回覆與 session 綁定。同一 task 的輪次依序執行。將每輪完整回覆交回呼叫端，後續操作由呼叫端發起。 |
| Worker adapter | 將 dry 工具政策、模型與 effort 轉成該 harness 的設定。提供初次執行與續接指定 session 的參數，從原生輸出取得 session ID、完整回覆、用量與錯誤。 |

Runner 初始化時，用自己的執行環境判斷哪些 CLI 可見、哪些有相容 adapter。`list_backends` 供 host 在派工前查詢，`start` 則在建立 workspace 前重新確認所選 backend。模型清單按 backend 查詢，無法查詢時標示隨附快照的來源。實際使用的 model 與 effort 在第一輪保存，供後續對話沿用。

## 一般派工與續接

| 操作 | 可觀察的結果 |
| --- | --- |
| `start(task, backend, ...)` | 把一句問題送入私有工作目錄中的原生 harness。可覆寫已配置的模型、effort、web 與執行時限。 |
| `get(task_id, wait_s=300, round?)` | 預設查當輪，也可指定先前輪次。回傳進度，或已保存的完整 `response` 與執行狀態。正常回覆即為 `completed`，main agent 自行判斷是否達成目標。 |
| `resume(task_id, message)` | 將下一句話送進同一原生 session，沿用 workspace、model、effort 與權限。Main agent 用同一 task ID 取得新一輪回覆。 |
| `close(task_id)` | Main agent 結束已停止執行的對話。保存既有結果，釋放可安全回收的資源；有工作檔案時回報保留位置。 |

Runner 直接傳遞文字。即使 worker 寫了檔案，也先完成本輪回覆；main agent 決定是否再給指示或使用其他工具處理成果。

## FastMCP 4 與本機 host

Host 以 STDIO 啟動並管理本機的 `dry-worker mcp`。Phase 1 透過普通 MCP tools 提供 `list_backends`、`start` 與 `get`。FastMCP 可與不同協定世代的 client 協商；驗收時記錄實際 host、版本、協定與可觀察的 capabilities。FastMCP Python client 的環境變數繼承與子行程重用行為只適用於使用該 client 的路徑，Codex host 的 PATH、登入可用性、請求時限及 server 生命週期以實測為準。[STDIO transport](https://gofastmcp.com/docs/clients/transports#stdio-transport) · [協定協商](https://gofastmcp.com/docs/clients/client#protocol-negotiation)

| 功能 | 採用決策 |
| --- | --- |
| Background Tasks | Phase 1 先驗收 runner 立即回傳 task ID 的普通工具。若實際 host 與 server 成功協商 Tasks extension，可用選配套件 `fastmcp[tasks]` 比較 main agent 取得 handle 的時機與查詢行為。協定 handle 對應一次工具呼叫；CLI、MCP 的任務查詢與後續輪次均使用 runner 的 task ID。此實驗獨立於 Phase 1 通過條件。[官方 Tasks 文件](https://gofastmcp.com/docs/servers/tasks) |
| Session state 與 Interactive tools | Phase 2 的追問是新的一輪，runner 依 task ID 找回 worker 原生 session，Phase 3 再從持久紀錄恢復。FastMCP 的 UserSession 依已驗證的使用者身分保存資料，Interactive tools 則在同一次工具操作中向呼叫端索取輸入。CLI 與 MCP 均以 runner store 作為任務與對話綁定的依據。[Session state](https://gofastmcp.com/docs/getting-started/whats-new#session-state) · [Interactive tools](https://gofastmcp.com/docs/getting-started/whats-new#interactive-tools) |
| Skills over MCP | Phase 4 評估讓 main-agent host 經 MCP 讀取同一份派工 skill。各 host 的原生 plugin 繼續負責本機 server 註冊與已支援的 skill 安裝路徑。採用條件是該 host 在新 session 能發現、讀取並實際使用指引。Dry worker 的工具與上下文政策維持獨立。[官方 Skills 文件](https://gofastmcp.com/docs/servers/skills) |

目前宣告的相依下限是 `fastmcp>=4.1.8`，lockfile 在專案的 Python 3.14.8 環境解析為 4.2.6。若正式實作使用 4.2 新增的 Skills 介面，應同步更新最低版本與 lockfile。[套件設定](../pyproject.toml) · [鎖定版本](../uv.lock)

## 專案目錄結構

下圖是實作時採用的配置。Python 發行套件名為 `drydock-agents`，內部套件目錄為 `src/drydock_agents/`，使用者呼叫的 CLI 為 `dry-worker`。各目錄隨對應 phase 建立。

```text
src/drydock_agents/
    __init__.py
    interfaces/
        cli.py                  dry-worker 命令與退出碼
        mcp_server.py           MCP tools 與非同步查詢
    core/
        runner.py               任務生命週期與狀態轉移
        schemas.py              Task、輪次結果與錯誤格式
        settings.py             runner 設定、backend 預設值與任務覆寫
        adapter.py              runner 所需的 worker adapter 契約
        discovery.py            從 runner 的 PATH 偵測 harness 與已註冊 adapter
        workspace.py            配置與保留任務的私有工作目錄
        execution.py            workspace／網路隔離、子行程、逾時與清理
        store.py                保存 task、session 綁定、輪次與完整回覆
    adapters/
        __init__.py             backend 與 adapter 的註冊對照
        claude/                 Phase 1
        codex/                  Phase 4
        agy/                    v1.1
skills/dry-worker/SKILL.md      三個 host 共用的派工方法
plugins/{claude,codex,agy}/     各 host 的原生 plugin 封裝與發行資料
tests/
    unit/                       設定、狀態轉移與 adapter 輸出解析
    integration/                原生程序、session 與各對外入口的整合
    fixtures/                   任務訊息、原生輸出與隔離測試檔
docs/                           設計、術語與使用契約
changes/<YYYYMMDD>_phase_<NN>_<feature>/request.md
pyproject.toml                  套件、依賴與命令入口
uv.lock                         各 Python 版本解析後的依賴版本
```

每個 backend 目錄以 `__init__.py` 匯出 adapter，內含 `models.toml` 能力快照，以及該 harness 的原生 dry 設定或樣板。這些資源隨 Python 套件發行。Plugin 封裝從共用 `SKILL.md` 取得派工內容。每次執行產生的 log、task 狀態與 session 資料存放在 repo 外，位置見 [Runner 機制](./Dry-Mode-Worker.md#runner-機制)。

## 模組分工與相依方向

CLI 與 MCP 各自解析輸入，共用內部的 runner 組裝邏輯，依設定載入 `adapters/` 的註冊表。`core/runner.py` 透過 `core/adapter.py` 的契約呼叫 backend，各家 adapter 實作該契約。

架構圖中的 **worker** 是原生 harness 執行任務時的 agent。例如選用 Claude Code 時，`adapters/claude/` 準備 dry 設定與啟動或續接參數，`core/execution.py` 啟動 `claude` 子行程，runner 綁定該 worker 的原生 session。目前這些責任已分別落在 adapter 與 core，目錄樹省去獨立的 `workers/`。每個 vertical slice 都串起該次交付需要的層。

| 模組 | 契約與分期 |
| --- | --- |
| CLI、MCP | 共用 task 與結果 schema。Phase 1 串通 discovery、start、get；Phase 2 加入 resume 與 close。 |
| runner、store | 保存受理狀態、各輪結果與 session 綁定，依操作啟動或續接 worker。Phase 3 驗收重啟、隔離各 task 與重送。 |
| settings、discovery、adapters | 解析任務覆寫與 backend 預設，查核 CLI 相容性與有效設定，取得原生回覆、session ID、用量及錯誤。Phase 4 藉由第二個 backend 驗證契約。 |
| workspace、execution | 配置私有工作目錄，強制檔案與網路政策，監督及回收子行程。關閉任務時回報使用者工作檔案的保留位置。 |

## 實作套件與執行環境

Python 支援範圍為 `>=3.14.8`，本 repo 的開發版本是 `3.14.8`。套件版本下限以專案設定為準，Phase 1 打包時同步 lockfile 的 Python 範圍。[套件設定](../pyproject.toml) · [開發版 Python](../.python-version) · [鎖定版本](../uv.lock)

| 用途 | 套件 | 使用位置 |
| --- | --- | --- |
| 對外介面 | `fastmcp`、`typer`、`rich` | FastMCP 暴露 MCP tools；Typer 解析 CLI；Rich 顯示供人閱讀的 backend 清單、進度與回覆。 |
| 共用資料與設定 | `pydantic`、`pydantic-settings` | 定義輸入輸出 schema、驗證時間設定與錯誤欄位、讀取 runner 與 backend 預設值。 |
| TOML 能力快照 | Python 標準庫 `tomllib` | 讀取 adapter 隨附的 `models.toml` 與 TOML 設定。 |
| 執行紀錄 | `loguru` | 記錄 task、round、程序狀態與 log 位置，與 CLI 的機器可讀結果分流。 |
| 建置與測試 | `uv_build`；`pytest`、`pytest-asyncio`、`pytest-repeat`、`pre-commit` | 建置 Python 套件、驗證同步與非同步入口、重複執行恢復案例及提交前檢查。`pre-commit` 目前列在執行依賴，實作打包時歸入 dev 群組。 |

子行程、逾時與本機探測使用 Python 標準庫（`asyncio`、`os`、`signal`、`pathlib`、`shutil`）。執行環境需有選定的原生 harness CLI。各 backend 的登入與 sandbox 可用性由 runner 和 adapter 在派工時確認。

Phase 1 的打包工作包含啟用專案套件安裝、將 `dry-worker` 命令接到 `drydock_agents.interfaces.cli`，以及確認安裝後能讀到 adapter 資源。目前 `pyproject.toml` 設有 `package = false`，僅宣告 `drydock-agents` 命令；實作時一併保留既有命令名稱作為同一入口的別名。

## Workspace 與網路權限

每個 task 有獨立 workspace，worker 可在其中讀寫檔案。Runner 將設定、其他 task、harness 憑證與 session 儲存隔開。以兩份活動草稿測試：當輪可編輯自己的檔案；直接路徑、父目錄路徑或 symlink 指向外部檔案時，原生工具與 shell 均無法讀寫。

web 預設 false，關閉網頁工具並限制 shell 對外連線。web=true 開放任務的網頁工具與 shell 連線，沿用原檔案邊界。以同一端點驗證兩種模式，兩者都須維持 harness 的模型服務連線。Runner 在交付任務文字前確認有效權限，無法強制時回報原因；續接時重新套用已保存的政策。

## 等待與執行時限

- **進度查詢**：`get(task_id)` 預設使用 `wait_s=300`。任務持續執行時，每 5 分鐘回報一次目前狀態，main agent 可接著等待下一個區間。當輪結果提早備妥就立即回傳。查詢到期時 worker 繼續執行，原本的執行時限繼續計時。
- **單輪執行時限**：`timeout_s` 預設與最小值都是 900 秒。Main agent 在派工時依任務難度選擇延長幾個 300 秒，以總秒數傳入 `start`。同一設定套用到首次執行或後續追問，各輪從準備 workspace 計到完整回覆或執行錯誤落盤，輪次之間等待 main agent 的時間另外計算。

Runner 在受理任務前驗證 `timeout_s = 900 + 300 × n`，其中 `n` 為非負整數。省略時採 900 秒；1200、1500、1800 秒分別延長 1、2、3 個單位。600 秒低於下限，1000 秒不符增量，兩者都回報設定錯誤，指出收到的值與合法規則。

## 任務資料與中斷恢復

Runner 在 workspace 之外保存 task ID、每輪狀態、完整回覆或錯誤，以及 backend、原生 session ID、CLI 設定目錄、workspace、model、effort 和權限的綁定。先保存再回傳 MCP handle，以原子寫入供其他本機行程查詢。

重啟時核對紀錄、子行程與 workspace，已完成的回覆仍可查詢。結果不明時回報中斷並保留工作目錄。同一 task 的寫入序列化；同一請求識別碼重送時讀回原操作，使用新識別碼可以再次送出相同文字。兩個 task 的 session 失效與清理各自處理。

## Worker 交接

由 main agent 選擇繼續、結束或改派。改派時，main agent 將有用的上下文與下一個問題交給新 worker，runner 用新 task ID 與新原生 session 啟動，記錄來源 task ID。原 task 的回覆仍可查詢，交接時機由 main agent 依工作進度決定。

## 何時需要 cancel（討論中）

查詢到期只結束本次等待，執行逾時由 runner 回收子行程。close 用於結束已停止執行的任務。是否另行提供中止執行中的 cancel，以及其後能否續接，待使用情境確認。

## Vertical slices 與驗收

每個 phase 從真實入口走到派工方能直接觀察的結果，僅引入該結果需要的能力。前兩個切片可以直接用同一段迎新活動對話驗收。

| Phase | 派工方能完成的事 | 完成證據 |
| --- | --- | --- |
| [1．取得第一份回覆](../changes/20261126_phase_01_isolated_response/request.md) | 從 Codex host 派一句自然語言問題給 Claude Code。 | 比較 shell 與 MCP，在可用路徑驗證完整回覆、dry 工具、檔案與網路邊界。 |
| [2．繼續與結束對話](../changes/20261126_phase_02_session_continuation/request.md) | 針對回覆的某個細節追問，再結束任務。 | 原生 session、workspace 與權限一致，回答能引用前文，關閉後仍可取回成果。 |
| [3．重啟後找回工作](../changes/20261126_phase_03_recovery_handoff/request.md) | 在並行任務間切換，重啟後分別繼續，必要時改派。 | 回覆及上下文各自正確，重送不重複啟動，同一 backend 上一個 session 失效不影響另一個。 |
| [4．從不同 host 選擇 worker](../changes/20261126_phase_04_host_backend_dispatch/request.md) | 經原生 plugin 派工給 Claude Code 或 Codex worker。 | 三個 host 各有實際派工紀錄，兩種 backend 各完成相同的對話與隔離驗收。 |

需要交付軟體修改時，呼叫端可以組合通用派工與 Git、測試、版本審查。此案例有獨立的需求與驗收，可另行排程。[選用的 patch 工作流程](../changes/20261126_optional_patch_workflow/request.md)
