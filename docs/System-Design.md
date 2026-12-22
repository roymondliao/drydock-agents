# Dry-Mode Worker 系統設計

Main agent 在本機選擇 worker，直接傳入問題或任務描述。Worker 依文字與對話脈絡理解要做的事。Runner 在私有 cwd 啟動使用者已安裝與設定的原生 harness，傳回 worker 的完整回覆，並將原生 session ID 交給 main agent 供追問。登入及權限依各 harness 與 host 的政策。一般派工可以在個別工作目錄中完成，無須提供 Git repo 或指定交付物類別。v1 的完成條件是 main agent 能從支援的 host 派工、取得完整回答、在同一原生 session 追問。Claude Code、Codex、agy 都是派工 plugin 的目標 host。v1 的 worker backend 為 Claude Code、Codex 與 agy。角色定義、元件圖與操作時序沿用[術語表](./Glossary.md)及[架構與流程](./Dry-Mode-Worker.md#元件關係圖)。

## 元件之間的契約

| 元件 | 負責的決定與資料 |
| --- | --- |
| Main agent 與派工 skill | Main agent 選 backend、傳入任務描述，再依回覆決定追問、結束或交接。派工與續接指引共用一份 SKILL.md。純 CLI 環境可透過原生 plugin 安裝指引；能啟用 MCP skill 的 host 可直接讀取同一份內容。 |
| 對外介面層 | CLI 與 MCP 共用 Runner 的執行入口與完成結果。CLI 由 host 在背景啟動，命令完成時從 stdout 與程序退出碼收取結果。MCP 使用標準 Tasks。支援的 host 收到協定 handle 後可繼續工作，在背景追蹤並將完成結果交回對話。 |
| Runner | 啟動 worker、配置 workspace、監督子行程。在原生輸出與子行程退出後建立一份完成結果，供 CLI 或 MCP 交付；錯誤與執行逾時也走同一條路徑。 |
| Worker adapter | 將 dry 工具請求、模型與 effort 轉成原生參數。Harness 持有登入、權限及 sandbox。提供初次執行與續接指定 session 的參數，從原生輸出取得 session ID、完整回覆、用量與錯誤。 |

Runner 根據單一 backend 目錄和自身 PATH 分別回報安裝狀態、已知版本及派工可用性。`list_backends` 供 host 查詢，`start` 在建立 workspace 前重新確認。Phase 1 集中將模型參考快照放在 `adapters/models.toml`，首輪與續接均按欄位採用本輪明確值、帳號共用設定的 backend 偏好、原生預設。落到原生預設的欄位通常省略啟動參數。Codex 0.178.x 和 0.179.x 續接時以 `config/read` 取得已設定的原生預設值，補入未指定的欄位。回覆帶回套用的 effort 與可取得的模型資訊。

Runner 的錯誤與警告共用 `code`、`severity`、`message` 與 `remedy`。呼叫端可用 code 分流、用 message 理解這次派工的狀況，再依 remedy 決定下一步。原生診斷若可用，另放在 `detail`。失敗放在 `error`，已知但可繼續處理的情況放在 `warnings`。例如 Claude 回覆中明列某工具被拒絕時，Runner 同時交回完整回答與警告，由 main agent 判斷對任務的影響。每次被拒的工具呼叫各有一則警告。Claude 提供的 Bash 指令、工具呼叫 ID 與拒絕原因會放在該則 `detail`；原生輸出沒有指明規則時，只回報原因未提供。

## 一般派工與續接

| 操作 | 可觀察的結果 |
| --- | --- |
| `start(task, backend, ...)` | 把一句問題送入私有工作目錄中的原生 harness。可覆寫已配置的模型、effort、web 與執行時限。 |
| MCP 背景任務 | 支援 Tasks 的 host 取得標準 handle，使用協定追蹤執行狀態與取得最終結果。 |
| 續接（Phase 2） | Main agent 呼叫 CLI 或 MCP 的 `resume`，帶回上輪結果的 backend、session_id、workspace 與追問。每次 MCP 呼叫取得獨立的 taskId。 |

每輪會將 task、選填 context 和有順序的 requirements 編碼給 worker。CLI 與 MCP 共用 Core 的 Request、Response 與診斷。原生終態與 binding 確認後，Runner 驗證 answer 和 artifacts 的資料格式。Main agent 判斷答案、核對聲明的產物，並決定是否明確續接補答。[Worker I/O 契約](../changes/20261201_worker_io_contract/LLD.md)

每輪完成即回收 worker。Main agent 取得所需回答後直接繼續自己的工作。問答與構想直接回到 main agent 的對話。寫檔任務的成果留在實際工作目錄，工程呼叫端可以在其 repo 查看 Git 變更。Runner 對兩者採用同一套流程。

## FastMCP 4 與本機 host

Host 以 STDIO 啟動並管理本機的 `dry-worker mcp`。`list_backends` 是一般工具，派工工具 `start` 和 Phase 2 規劃的 `resume` 使用 Tasks 擴充。未協商 Tasks 的 host 可透過背景 CLI 派工。驗收時記錄實際協定、能力與結果交付行為。[STDIO transport](https://gofastmcp.com/docs/clients/transports#stdio-transport) · [協定協商](https://gofastmcp.com/docs/clients/client#protocol-negotiation)

| 功能 | 採用決策 |
| --- | --- |
| Background Tasks | Phase 1 使用 `fastmcp[tasks]` 與程序內記憶體後端。MCP 派工需要 host 支援背景 Tasks；能力不足時回報錯誤。派工工具執行與 CLI 相同的 worker 流程，最後回傳完整結果。FastMCP 負責協定中的 task ID、狀態與結果。[FastMCP Background Tasks](https://gofastmcp.com/docs/servers/tasks) |
| Session state 與 Interactive tools | Phase 2 依 harness 原生 session 續接對話。Main agent 持有上輪回傳的續接資訊；FastMCP 的 UserSession 或 Interactive tools 均非此操作的依賴。[Session state](https://gofastmcp.com/docs/getting-started/whats-new#session-state) · [Interactive tools](https://gofastmcp.com/docs/getting-started/whats-new#interactive-tools) |
| Skills over MCP | 本機 MCP server 透過 FastMCP 發布共用派工 skill。已安裝 wheel 與 STDIO 驗證通過，Claude Code 互動端到端驗收待完成。Codex 與 agy 繼續使用原生 plugin 提供的同一份指引。[驗收紀錄](../changes/20261130_skills_over_mcp/ACCEPTANCE.md) |

專案依賴 `fastmcp[tasks]>=4.2.6`，實際安裝版本見 lockfile。[套件設定](../pyproject.toml) · [鎖定版本](../uv.lock)

### Claude Code 如何經 MCP 載入派工 skill

使用者在 Claude Code 註冊本機的 `dry-worker mcp`。Server 透過 FastMCP 的固定 catalog 發布一個名為 `dry-worker` 的 skill。唯一維護來源是 [SKILL.md](../plugins/drydock-agents/skills/dry-worker/SKILL.md) 及其 [MCP](../plugins/drydock-agents/skills/dry-worker/reference/mcp.md)、[CLI](../plugins/drydock-agents/skills/dry-worker/reference/cli.md) 參考文件。建置時以 uv_build distribution data 納入三份檔案，安裝後由套件檔案清單定位，editable 環境則讀取其 checkout 的同一份來源。使用者因此能在任意工作目錄啟動 server，無須另裝派工 plugin 或保留 repo checkout。[FastMCP Skills over MCP](https://gofastmcp.com/docs/servers/skills)

下圖以使用者在互動 session 選用 skill、再透過 MCP 派工為例。箭頭表示協定上的操作，實際檔案讀取時機與快取由 host 管理。

```mermaid
sequenceDiagram
    actor U as 使用者
    participant H as Claude Code（main agent host）
    participant S as dry-worker mcp
    participant W as 原生 worker
    H->>S: 建立 STDIO 連線，確認 Skills 擴充
    H->>S: skills/list
    S-->>H: 名稱、描述、manifest 與檔案 URI
    U->>H: 指定 skill，或提出符合描述的任務
    H->>H: 依 host 政策決定是否載入
    H->>S: resources/read（skill://dry-worker/SKILL.md）
    S-->>H: 派工指引
    opt 本輪需要參考文件
        H->>S: resources/read（例如 reference/mcp.md 的 URI）
        S-->>H: 對應入口的操作方式
    end
    H->>S: tools/call（start 或 resume，要求背景 Task）
    S-->>H: Task handle
    S->>W: Runner 在 worker workspace 執行本輪
    W-->>S: 完整回覆與原生 session 資訊
    H->>S: 依 handle 取得 Task 結果
    S-->>H: 回覆、session ID、workspace
```

`skills/list` 供 host 發現 skill，已知 URI 時也可用 `skills/get` 查詢該項目的 metadata。Claude Code 可以依描述選用，使用者也可以直接輸入 `/<server>:dry-worker`。載入的指引供 **main agent** 決定怎麼派工。讀取 skill 本身不會啟動 worker，也不會把指引注入 worker 的上下文。派工仍受啟用清單、工具授權與 worker 原生 sandbox 約束。Skills 與 Tasks 能力各自判定。Tasks 支援未知時，依指引先試原操作一次；收到 handle 就跟進，只有收到派工前拒絕的 `-32021` 且允許替代時才改走背景 CLI。[Claude Code 的 MCP skills 與授權](https://code.claude.com/docs/en/mcp#use-skills-from-mcp-servers)

**交付驗收**

1. 從建好的 wheel 安裝，在 repo 外啟動 server。以支援 Skills 的 client 列出 `dry-worker`，依 manifest 的 URI 取回入口及兩份參考文件，逐一比對維護來源。
2. 使用未安裝派工 plugin 的乾淨 Claude Code 互動 session，只註冊該 MCP server。記錄 host 版本、skill 的完整名稱、實際載入與工具呼叫，再以收到的 worker 完整回覆驗證端到端派工。
3. Claude Code 官方將此功能列為自 v2.1.331 起提供的 beta，適用性還取決於模型、連線方式、帳號與組織政策。`claude -p` 與自訂 `ANTHROPIC_BASE_URL` 不在支援範圍。若環境受限，記錄是哪一項條件受阻，將協定測試與原生 host 驗收分別報告。[Claude Code 適用條件](https://code.claude.com/docs/en/mcp#where-mcp-skills-are-supported)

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
        errors.py               定義給 main agent 的錯誤、警告與下一步建議
        error_rules.py          原生錯誤對應的規則機制（規則表、條件、依序比對）
        schemas.py              請求、工作紀錄、對外的結果與統一的 usage schema
        usage.py                各 adapter 填寫 usage schema 的共用工具
        settings.py             runner 工作目錄與併行設定
        adapter.py              runner 所需的 worker adapter 契約
        discovery.py            從 runner 的 PATH 偵測 harness 與已註冊 adapter
        workspace.py            配置與保留任務的私有工作目錄
        execution.py            子行程、逾時與 process group 清理
    adapters/
        __init__.py             單一 backend 目錄與 adapter 註冊
        models.toml             按 provider 管理的模型／effort 快照
        <claude|codex|agy>/
            __init__.py         匯出 adapter 類別
            adapter.py          組合 dry 設定與原生命令
            workspace_access.py 原生工作目錄與逐輪授權
            output.py           原生結果、session 與警告
            error_handler.py    這家原生錯誤對應的規則表
            usage.py            這家原生用量對照到統一的 usage schema
            plugins/
                __init__.py
                web.py          本輪 web 設定與回報
            protocol.py         Agy 的 stdin、事件與 resume 交握
            dry-settings.json   Claude Code 的套件資源
plugins/drydock-agents/skills/dry-worker/SKILL.md      三個 host 共用的派工方法
plugins/drydock-agents/         Claude 與 Codex marketplace 使用的 plugin
.antigravity-plugin/            agy 專用的 plugin manifest
tests/
    unit/                       設定、狀態轉移與 adapter 輸出解析
    integration/                原生程序、session 與各對外入口的整合
    fixtures/                   任務訊息、原生輸出與程序測試素材
docs/                           設計、術語與使用契約
changes/<YYYYMMDD>_phase_<NN>_<feature>/README.md
pyproject.toml                  套件、依賴與命令入口
uv.lock                         各 Python 版本解析後的依賴版本
```

各 backend 目錄匯出 adapter 並隨附該 harness 的 dry 設定。`adapters/models.toml` 以 `[provider.<backend>]` 集中存放 metadata，再由 `[provider.<backend>.models]` 記錄 model ID 與 effort 陣列。這些資源隨 Python 套件發行。Plugin 封裝從共用 `SKILL.md` 取得派工內容。執行狀態與等待 host 交付的結果留在程序記憶體中。

## 模組分工與相依方向

CLI 與 MCP 各自解析輸入，共用內部的 runner 組裝邏輯，依設定載入 `adapters/` 的註冊表。`core/runner.py` 透過 `core/adapter.py` 的契約呼叫 backend，各家 adapter 實作該契約。

各家的 `adapter.py` 用本輪輸入組合 workspace 規則與 web 設定，再交給 Core 執行。`output.py` 解析原生回覆；原生用量由各家 `usage.py` 對照到統一的 usage schema；原生錯誤對到哪個錯誤碼由各家 `error_handler.py` 的規則表決定，Agy 的權限查詢也使用同一份規則；串流與續接交握由 protocol 處理。[Adapter 目錄設計](../changes/20261203_adapter_refactor/SYSTEM_DESIGN.md) · [原生錯誤對應](../changes/20261205_per_adapter_error_mapping/SYSTEM_DESIGN.md) · [結果結構與用量](../changes/20261208_result_structure_and_usage/SYSTEM_DESIGN.md) · [Agy 協定](../src/drydock_agents/adapters/agy/protocol.py)

架構圖中的 **worker** 是原生 harness 執行任務時的 agent。例如選用 Claude Code 時，`adapters/claude/` 準備 dry 設定與啟動或續接參數，`core/execution.py` 啟動 `claude` 子行程，runner 綁定該 worker 的原生 session。目前這些責任已分別落在 adapter 與 core，目錄樹省去獨立的 `workers/`。每個 vertical slice 都串起該次交付需要的層。

| 模組 | 契約與分期 |
| --- | --- |
| CLI、MCP | 共用 task 與結果 schema。Phase 1 串通 discovery 與派工，MCP 由協定層交付背景結果；Phase 2 在兩個入口加入 resume。 |
| runner | 啟動 worker，等待並交付本輪回覆，回報可觀察的程序錯誤。Phase 3 用並行與中斷案例驗收。 |
| settings、discovery、adapters | 解析本次派工指定的覆寫，偵測 CLI 並組合原生參數，取得原生回覆、session ID、用量及錯誤。Phase 4 藉由 Codex 與 agy 驗證契約。 |
| workspace、execution | 配置私有 cwd 並監督及回收子行程。檔案與網路政策由原生 harness 及外層 host 負責。每輪結果回報檔案所在的 workspace。 |

## 實作套件與執行環境

Python 支援範圍為 `>=3.14.8`，本 repo 的開發版本是 `3.14.8`。套件版本下限以專案設定為準，Phase 1 打包時同步 lockfile 的 Python 範圍。[套件設定](../pyproject.toml) · [開發版 Python](../.python-version) · [鎖定版本](../uv.lock)

| 用途 | 套件 | 使用位置 |
| --- | --- | --- |
| 對外介面 | `fastmcp`、`typer`、`rich` | FastMCP 暴露 MCP tools；Typer 解析 CLI；Rich 顯示供人閱讀的 backend 清單、進度與回覆。 |
| 共用資料與設定 | `pydantic`、`pydantic-settings` | 定義輸入輸出 schema、驗證時間設定與錯誤欄位、讀取 runner 設定。 |
| TOML 能力快照 | Python 標準庫 `tomllib` | 讀取 adapter 隨附的 `models.toml` 與 TOML 設定。 |
| 建置與測試 | `uv_build`；`pytest`、`pytest-asyncio`、`pytest-repeat`、`pre-commit` | 建置 Python 套件、驗證同步與非同步入口、重複執行並行與中斷案例及提交前檢查。`pre-commit` 屬 dev 群組。 |

子行程、逾時與本機探測使用 Python 標準庫（`asyncio`、`os`、`signal`、`pathlib`、`shutil`）。執行環境需有選定的原生 harness CLI。Phase 1 驗收平台為 macOS。執行時沿用已安裝 harness 的登入與 sandbox 設定。

透過 uv_build 安裝 `drydock-agents` 套件後，以 `dry-worker` 執行 CLI，由 `drydock_agents.interfaces.cli` 進入。Adapter 資源隨套件發行。原先呼叫 `drydock-agents` 命令的腳本，升級時請將命令名稱改為 `dry-worker`。

## Workspace 與網路權限

Phase 1–4 沿用本機使用者原有的 harness profile。[Phase 5](../changes/20261128_phase_05_worker_profiles/README.md) 由共用 runner 選取固定的 `~/.drydock-agents/{claude,codex,agy}/`，供同一使用者的 CLI 與 MCP 派工共用。每個 backend 的原生登入只需在專用環境設定一次，授權失效時由使用者重新登入。省略 model 或 effort 時讀取各自的 Drydock 偏好，未保存的欄位交由 worker profile 提供原生預設。MCP 已受理的 Task 保留受理當下的偏好。Profile 跨任務保留，每個新任務仍使用獨立 workspace。[設定指引](./Worker-Profiles.md)

CLI 與 MCP 共用 Claude adapter，以 `--safe-mode` 停用 worker 的一般 hooks 與本機安裝的 plugins。管理政策及其 hooks 由 Claude 執行。

每次 start 建立獨立的私有 cwd，resume 重用原 cwd，作為 worker 的起始目錄。Claude adapter 在非互動派工時透過原生權限預先允許這個目錄內的檔案編輯與建立。有效權限由原生 harness 與外層 host 決定。Harness 沿用使用者的登入及原生 session 儲存，runner 將可取得的 session ID 隨回覆交回 main agent。

Phase 1 的 `web=true` 表示同意本輪存取 Web。Claude adapter 提供 WebFetch、WebSearch，並透過原生 `--allowedTools` 同時預先允許這兩個工具及 Bash 的 `curl`、`wget` 指令，讓 worker 可將原始內容直接下載到 workspace。省略 `web` 時，Bash 依既有權限執行，沒有新增上述允許規則。其他 shell 指令、複合指令中的其他步驟、sandbox 可連線的網域及檔案權限，仍由原生 harness 與 host 決定。測試環境可觀察有效政策，並記錄原生拒絕與未能驗證的項目。

## 等待與執行時限

- Host 負責追蹤背景操作。MCP 由 client 跟進標準 task，CLI 由 shell 工具的背景工作機制收取 stdout 與退出碼。Main agent 可在等待期間處理其他事。
- **單輪執行時限**：`timeout_s` 預設與最小值都是 900 秒。Main agent 在派工時依任務難度選擇延長幾個 300 秒，以總秒數傳入本輪的 `start` 或 `resume`。每輪獨立套用這項規則，各輪從準備 workspace 計到交付完整回覆或執行錯誤，輪次之間等待 main agent 的時間另外計算。

Runner 在受理任務前驗證 `timeout_s = 900 + 300 × n`，其中 `n` 為非負整數。省略時採 900 秒；1200、1500、1800 秒分別延長 1、2、3 個單位。600 秒低於下限，1000 秒不符增量，兩者都回報設定錯誤，指出收到的值與合法規則。

## 任務狀態與中斷

Runner 的單一執行方法在子行程退出、輸出解析及清理完成後回傳本輪結果。CLI 將結果輸出後退出，背景工作由 host 接手。MCP 工具將同一結果交回 FastMCP 的 Tasks 層，由它對外提供協定狀態與終態結果。每個入口的 host 負責把完成事件或回覆送回原 main-agent 對話。

現代 MCP Tasks 擴充允許 client 透過 `subscriptions/listen` 訂閱 `notifications/tasks`。本機 FastMCP 4.2.6 的 STDIO 測試收到訂閱確認，但其中沒有任何 task ID。已驗證的交付路徑由 client 在背景呼叫 `tasks/get` 取得結果。喚醒 main agent 的行為由各 host 分別驗收。Claude Code 在符合條件的主對話中會跟進任務並交付結果。[MCP Tasks](https://tasks.extensions.modelcontextprotocol.io/) · [Claude Code 背景任務](https://code.claude.com/docs/en/mcp#mcp-tasks-that-run-on-the-server)

Worker 異常退出時，存活的 Runner 將可確認的退出碼或訊號與錯誤交回 main agent。若 Runner 本身中斷，main agent 只能確認呼叫失去連線；任務可能已產生檔案或其他效果。是否再派工由 main agent 決定。

## Worker 交接

改派時，main agent 從自己收到的回覆及現有工作檔案選取脈絡，將下一句話送給新 worker。每次派工沿用同一個啟動流程。

## 中止執行中的一輪

MCP host 可送出標準 `tasks/cancel`，CLI host 可向背景程序送出 SIGTERM。Runner 回收該輪子程序，協定接受取消的時間可能早於程序退出。原生對話能否再續接取決於 harness 保存的狀態。[Phase 1 程序回收](../changes/20261126_phase_01_isolated_response/LLD.md#標準-tasks-與程序回收)

## Vertical slices 與驗收

每個 phase 從真實入口走到派工方能直接觀察的結果，僅引入該結果需要的能力。前兩個切片可以直接用同一段迎新活動對話驗收。

| Phase | 派工方能完成的事 | 完成證據 |
| --- | --- | --- |
| [1．取得第一份回覆](../changes/20261126_phase_01_isolated_response/README.md) | 從 Codex host 派一句自然語言問題給 Claude Code。 | 比較 shell 與 MCP，在可用路徑驗證寫檔與完整回覆，記錄實際可觀察的權限及限制。 |
| [2．在原生 session 追問](../changes/20261126_phase_02_session_continuation/README.md) | 從 CLI 或 MCP 針對回覆的細節追問。 | 跨入口沿用原生 session 與 workspace，回答引用前文，工具依本輪授權，程序退出後工作檔案仍可讀。 |
| [3．並行任務與交接](../changes/20261126_phase_03_recovery_handoff/README.md) | 同時委派兩個問題，依各自回覆決定續接或改派。 | 兩份回覆送達正確呼叫端，中斷由 main agent 決定下一步，一個 session 失效不影響另一個。 |
| [4．從不同 host 選擇 worker](../changes/20261126_phase_04_host_backend_dispatch/README.md) | 經原生 plugin 派工給 Claude Code、Codex 或 agy worker。 | 分別記錄三個 host 的實際派工與原生限制，三種 backend 各驗證對話與隔離。 |
| [5．一次設定專用 worker profile](../changes/20261128_phase_05_worker_profiles/README.md) | 每個 backend 完成一次原生設定，從 CLI 或 MCP 派工並跨入口續接。 | 同一原生對話能引用前文，worker 排除日常個人設定；未登入的背景派工回傳設定指引。 |

需要交付軟體修改時，呼叫端可以組合通用派工與 Git、測試、版本審查。此案例有獨立的需求與驗收，可另行排程。[選用的 patch 工作流程](../changes/20261126_optional_patch_workflow/README.md)
