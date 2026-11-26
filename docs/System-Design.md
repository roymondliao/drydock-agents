# Dry-Mode Worker 系統設計（v1 草案）

v1 要讓 main agent 在本機選擇可用的 worker，交付一個可驗證的修改，並把 review 送回原對話。Claude Code、Codex、agy 都是派工 plugin 的目標 host。v1 的 worker backend 為 Claude Code 與 Codex，agy worker 排在 v1.1。角色定義、元件圖與操作時序沿用[術語表](./Glossary.md)及[架構與流程](./Dry-Mode-Worker.md#元件關係圖)。

## 元件之間的契約

| 元件 | 負責的決定與資料 |
| --- | --- |
| Main agent 與派工 skill | Main agent 選 backend、寫任務書與驗收條件，檢視實際 diff，決定修訂、合併或丟棄。Skill 由 host 原生 plugin 安裝，提供派工與 review 方法。 |
| 對外介面層 | Python API 與 CLI 可等待一輪完成。MCP 的 `start`、`revise` 在 runner 受理後回傳 task ID，host 用 `get(task_id, wait_s)` 查詢狀態與最近結果。等待逾時只結束該次查詢。主動中止的使用情境見下文。三種入口共用驗證規則和錯誤碼。 |
| Runner | 偵測本機 backend、管理 task 與 worktree、啟動或停止子行程、收集 diff、執行 verify。每個 task 同時只允許一輪修改。 |
| Worker adapter | 將 dry 工具政策、模型與 effort 轉成該 harness 的設定。提供初次執行與續接指定 session 的參數，從原生輸出取得 session ID、replies、用量與錯誤。 |

Runner 初始化時，用自己的執行環境判斷哪些 CLI 可見、哪些有相容 adapter。`list_backends` 供 host 在派工前查詢，`start` 則在建立 worktree 前重新確認所選 backend。模型清單按 backend 查詢，無法查詢時標示隨附快照的來源。實際使用的 model 與 effort 在第一輪保存，供後續 review 沿用。

## 專案目錄結構

下圖是實作時採用的配置。Python 發行套件名為 `drydock-agents`，匯入名稱為 `drydock_agents`，使用者呼叫的 CLI 為 `dry-worker`。各目錄隨對應 phase 建立。

```text
src/drydock_agents/
    __init__.py                 匯出公開 Python API
    interfaces/
        api.py                  組裝 runner，提供 Python 呼叫介面
        cli.py                  dry-worker 命令與退出碼
        mcp_server.py           MCP tools 與非同步查詢
    core/
        runner.py               任務生命週期與狀態轉移
        schemas.py              Task、Result、Review、Reply、checks 與錯誤格式
        settings.py             runner 設定、backend 預設值與任務覆寫
        adapter.py              runner 所需的 worker adapter 契約
        discovery.py            從 runner 的 PATH 偵測 harness 與已註冊 adapter
        workspace.py            Git worktree、候選 SHA、diff 與合併
        execution.py            workspace／網路隔離、子行程、逾時與清理
        verification.py         辨識 repo 測試入口、執行檢查、彙整 checks
        store.py                保存 task、session 綁定、輪次與核准紀錄
    adapters/
        __init__.py             backend 與 adapter 的註冊對照
        claude/                 Phase 1
        codex/                  Phase 4
        agy/                    v1.1
skills/dry-worker/SKILL.md      三個 host 共用的派工方法
plugins/{claude,codex,agy}/     各 host 的原生 plugin 封裝與發行資料
tests/
    unit/                       設定、狀態轉移與 adapter 輸出解析
    integration/                真實 Git、程序與各對外入口的整合
    fixtures/                   可複製到暫存區的小型 repo 與測試素材
docs/                           設計、術語與使用契約
changes/<YYYYMMDD>_phase_<NN>_<feature>/request.md
pyproject.toml                  套件、依賴與命令入口
uv.lock                         各 Python 版本解析後的依賴版本
```

每個 backend 目錄以 `__init__.py` 匯出 adapter，內含 `models.toml` 能力快照，以及該 harness 的原生 dry 設定或樣板。這些資源隨 Python 套件發行。Plugin 封裝從共用 `SKILL.md` 取得派工內容。每次執行產生的 log、task 狀態與 session 資料存放在 repo 外，位置見 [Runner 機制](./Dry-Mode-Worker.md#runner-機制)。

## 模組分工與相依方向

`interfaces/api.py` 使用 `adapters/` 的註冊表組裝 runner。CLI 與 MCP 共用這個入口，套件根目錄匯出同一套 Python API。`core/runner.py` 透過 `core/adapter.py` 的契約呼叫 backend，各家 adapter 實作該契約。

架構圖中的 **worker** 是原生 harness 執行任務時的 agent。例如選用 Claude Code 時，`adapters/claude/` 準備 dry 設定與啟動或續接參數，`core/execution.py` 啟動 `claude` 子行程，runner 綁定該 worker 的原生 session。目前這些責任已分別落在 adapter 與 core，目錄樹省去獨立的 `workers/`。每個 vertical slice 都串起該次交付需要的層。

| 模組 | 契約與分期 |
| --- | --- |
| Python API、`cli`、`mcp_server` | 共用 `schemas` 與 `runner`。Phase 1 公開 discovery、start 與結果查詢。CLI 與 MCP 將各自的輸入轉為同一種 task；Python 呼叫端直接使用套件公開的 runner 操作。 |
| `runner`、`store` | Runner 決定何時執行、驗證、送審與收尾，store 保存每次決定所依據的版本與狀態。Phase 1 在回傳 task ID 前保存任務；Phase 2 記錄 review 與修改次數；Phase 3 驗證跨行程重啟、並行與 handoff；Phase 4 記錄核准與合併結果。持久化格式與鎖定細節留給 LLD。 |
| `settings`、`discovery`、`adapters` | Discovery 回報本機 CLI 路徑、版本與 adapter 相容性。Settings 解析 task 與 backend 預設值。Adapter 驗證 model、effort 與 dry 設定，提供啟動或續接參數，解析原生 session ID、reply 與錯誤。加入新 harness 時沿用這份契約。 |
| `workspace`、`execution` | Workspace 由已選分支的 HEAD 建立 worktree，固定候選 commit 並產生 diff；Phase 4 處理 merge／discard。Execution 接受 adapter 準備的參數，在任務權限下管理 worker 程序；它也為 verify 子行程套用同一邊界。隔離能力依 Phase 1 的 host 與 backend 實測確認。 |
| `verification` | 參照基準版本的測試入口，在候選 SHA 上透過 `execution` 執行任務需求測試與完整回歸測試，把結果交回 runner。Main agent 根據 checks 和完整 diff 判斷是否核准。 |

## 實作套件與執行環境

Python 支援範圍為 `>=3.14.8`，本 repo 的開發版本是 `3.14.8`。套件版本下限以專案設定為準，Phase 1 打包時同步 lockfile 的 Python 範圍。[套件設定](../pyproject.toml) · [開發版 Python](../.python-version) · [鎖定版本](../uv.lock)

| 用途 | 套件 | 使用位置 |
| --- | --- | --- |
| 對外介面 | `fastmcp`、`typer`、`rich` | FastMCP 暴露 MCP tools；Typer 解析 CLI；Rich 顯示供人閱讀的 backend 清單、狀態與 checks。 |
| 共用資料與設定 | `pydantic`、`pydantic-settings` | 定義輸入輸出 schema、驗證時間設定與錯誤欄位、讀取 runner 與 backend 預設值。 |
| TOML 能力快照 | Python 標準庫 `tomllib` | 讀取 adapter 隨附的 `models.toml` 與 TOML 設定。 |
| 執行紀錄 | `loguru` | 記錄 task、round、程序狀態與 log 位置，與 CLI 的機器可讀結果分流。 |
| 建置與測試 | `uv_build`；`pytest`、`pytest-asyncio`、`pytest-repeat`、`pre-commit` | 建置 Python 套件、驗證同步與非同步入口、重複執行恢復案例及提交前檢查。`pre-commit` 目前列在執行依賴，實作打包時歸入 dev 群組。 |

子行程、逾時與本機探測使用 Python 標準庫（`asyncio`、`os`、`signal`、`pathlib`、`shutil`）。執行環境另需 Git，以及該任務選定的原生 harness CLI。各 backend 的登入與 sandbox 可用性由 runner 和 adapter 在派工時確認。

Phase 1 的打包工作包含啟用專案套件安裝、將 `dry-worker` 命令接到 `drydock_agents.interfaces.cli`，以及確認安裝後能讀到 adapter 資源。目前 `pyproject.toml` 設有 `package = false`，僅宣告 `drydock-agents` 命令；實作時一併保留既有命令名稱作為同一入口的別名。

## Workspace 與網路權限

User 與 main agent 在派工前建好並切到開發分支。`start(repo, web, ...)` 受理時，runner 記錄該 repo 當下的開發分支與 HEAD SHA，以此 SHA 作為 `base_commit`。Runner 從這個基準建立隔離用的任務 worktree 與內部任務分支。使用者的 checkout 留在原開發分支，未提交修改也留在原處。後續 review 與合併都依派工時記錄的基準與目標處理。

| 邊界 | 執行契約 | 驗收方式 |
| --- | --- | --- |
| Workspace | Worker 可以讀取、搜尋與修改整個任務 worktree 的 codebase，自行選擇完成任務所需的檔案。Runner 透過 sandbox 限制工具與 shell 子行程的讀寫邊界，並隔離 harness 登入資料、原生 session 儲存與 runner 管理的 Git metadata。 | 在同一個 task 修改 `src/` 的實作並在 `tests/` 新增測試，兩者都應出現在送審 diff。在相鄰 repo 放置測試檔，確認工具與 shell 經直接路徑、父目錄路徑或 symlink 均無法讀寫該檔。 |
| 任務網路 | `web=false` 為預設，關閉 worker 的網頁工具及 shell 子行程的對外連線。Main agent 可針對需要外部資料或下載依賴的任務指定 `web=true`。兩種模式維持相同的 workspace 邊界。 | 對同一測試端點分別以兩種設定執行網頁請求與 shell 請求，核對拒絕與成功的結果。兩種模式下 harness 都須能呼叫模型服務。 |

模型服務連線由 harness 持有，worker 工具的網路權限由 adapter 套用。無法可靠執行指定讀取邊界或網路政策的 backend，須在交付任務書前回報原因。Runner 保存 workspace 與 `web` 設定，每次續接重新套用。`verify` 及其子行程沿用同一個 workspace 邊界與網路政策，包括 E2E 測試的對外連線。

## 等待與執行時限

- **進度查詢**：`get(task_id)` 預設使用 `wait_s=300`。任務持續執行時，每 5 分鐘回報一次目前狀態，main agent 可接著等待下一個區間。當輪結果提早備妥就立即回傳。查詢到期時 worker 繼續執行，原本的執行時限繼續計時。
- **單輪執行時限**：`timeout_s` 預設與最小值都是 900 秒。Main agent 在派工時依任務難度選擇延長幾個 300 秒，以總秒數傳入 `start`。同一設定套用到每次實作或修訂，各輪從開始執行計到該次 `verify` 結束，等待 main agent 審查的時間不計入。

Runner 在受理任務前驗證 `timeout_s = 900 + 300 × n`，其中 `n` 為非負整數。省略時採 900 秒；1200、1500、1800 秒分別延長 1、2、3 個單位。600 秒低於下限，1000 秒不符增量，兩者都回報設定錯誤，指出收到的值與合法規則。

## 一項任務如何完成

| 操作或事件 | Runner 的行為 | 呼叫端可觀察的結果 |
| --- | --- | --- |
| `start` | 驗證 repo、backend 與設定，從指定基準建立任務專屬的 branch 與 worktree。受理後執行 worker，從輸出保存原生 session ID。 | 受理前失敗會得到具體原因。已受理的任務可依 task ID 查詢。 |
| 一輪實作結束 | 將候選修改 commit 到任務分支，在對應 SHA 的乾淨 worktree 執行 `verify`。失敗時記錄檢查結果，在剩餘修改次數內送回原 session 修正。 | 通過後回傳基準 SHA、受審 SHA 與檢查結果，進入 `in_review`。失敗時可查 `checks_failed` 與檢查輸出；第 3 次修改仍失敗就交接。 |
| `revise` 要求修改 | 比對 task 與 review 輪次，查回原 session 和 worktree，送入 comments。收齊必要 replies 後再驗證。 | Main agent 可逐條比對 comment、reply 與新 diff。無法續接時回報 `session_unavailable` 並保留修改。 |
| Main agent 核准 | 將核准紀錄綁定該輪受審的變更版本。 | `approved` 表示已通過 review，合併結果由 `close` 回報。 |
| `close(merge)` 或 `close(discard)` | 依 main agent 的決定處理該 task 擁有的 Git 資源，記錄處理結果。 | 合併衝突時保留 branch、worktree 與錯誤，讓 main agent 決定下一步。 |

## Patch 核准與合併

每輪實作結束，runner 將完整候選變更提交到本機任務分支，記錄 SHA 為 `review_commit`。`verify` 是每輪固定執行的階段。Main agent 在任務書寫明必須通過的行為案例，派工時無須提供 shell 指令。

- **任務需求測試**由 worker 對照案例指出對應測試，已有測試能涵蓋就沿用，缺少覆蓋就補上。Main agent 在 review 時確認測試斷言符合需求。
- **回歸測試**以 repo 原有的完整測試流程為準。Runner 參照 `base_commit` 上的標準測試入口（例如 CI 使用的測試腳本）確認應執行的套件，在候選 SHA 的乾淨 worktree 執行。若完整套件已包含所有任務需求案例，同一次執行的結果即可涵蓋兩項。

兩項都通過才進入 `in_review`。例如新功能的測試全綠，但原有登入測試失敗，runner 仍回報 `checks_failed` 並附失敗案例。若無法辨識 repo 的完整測試入口，或必要套件因環境限制未能跑完，runner 在 checks 標明未完成項目與原因。每次修正產生新 SHA 後都重新驗證。

通過後，main agent 用 `git diff <base_commit> <review_commit>` 查看完整修改，包含測試、斷言與測試設定的差異。複審時也可用 `git diff <previous_review_commit> <review_commit>` 查看兩輪差異。

```mermaid
flowchart TD
    B["Runner 記錄 base_commit 並建立 worktree"] --> W["Worker 實作或依 comments 修訂"]
    W --> S["Runner 固定本輪 review_commit"]
    S --> V{"此 SHA 的任務需求測試與回歸測試都通過？"}
    V -->|否，附檢查輸出| F{"已用完 3 次修改？"}
    F -->|否| W
    F -->|是| T["保存進度與 handoff，交由 main agent 重新派工"]
    V -->|是| R{"Main agent 審查 base 到 review_commit 的 diff"}
    R -->|要求修改| F
    R -->|丟棄| D["close(discard) 結束任務"]
    R -->|核准| A["保存 task_id、round、review_commit"]
    A --> C{"close(merge) 時候選版本與目標基準仍相符？"}
    C -->|是| M["以已核准 commit 更新目標分支"]
    C -->|否| H["保留工作區並回報差異"]
    H -->|main agent 要求再修改| F
```

**為什麼用 Git？** Worktree 讓 worker 在同一個 repo 的獨立目錄修改程式；commit ID 讓 runner、驗證程序與 reviewer 能持續指向同一份內容；diff 讓 main agent 能逐行核對修改。比如第一輪看到 A、修訂後得到 B，第一輪對 A 的核准不能套到 B。上述操作都可在本機完成。

Review 帶回它所依據的 `round` 與 `review_commit`。Runner 只接受目前輪次且已通過驗證的 SHA 作為核准對象，並保留尚未納入快照的修改。v1 建議在目標分支仍指向原基準時才合併，更新時一併檢查舊 commit；若目標已前進，由 main agent 決定是否整合最新基準，再驗證、再審查。

## 三次修改後的 worker 交接

首輪交付時已使用的修改次數為 0。之後每次因 verify 失敗或 main agent 要求變更而實際啟動修訂，兩種來源合計加 1；同一次修訂可處理多則 comments。每次修訂都接回同一個 session，提交新的候選版本後再驗證。第 3 次修改成功且獲核准即可合併。若該版本仍未通過 verify 或仍需修改，runner 交回目前進度，由 main agent 指派接手者。

| 交接資料 | 內容與來源 |
| --- | --- |
| Task 文件 | 原任務書、範圍、完成標準，以及 main agent 在 review 中補充的需求。 |
| Code | Runner 保存原 `base_commit`、最新候選 SHA 與可取回程式碼的任務分支。附上該 SHA 的 checks，即使失敗也保留退出碼與輸出。 |
| Handoff | 已完成與待完成項目、未解決的 comment ID、嘗試過的方法與卡點，以及接手後第一個可執行的步驟。Worker 補充實作脈絡，runner 提供版本與檢查紀錄。 |

Main agent 選擇下一位 worker 並提供交接資料。接手工作使用新的 task ID 與原生 session ID，記錄來源 task ID。接手的 worktree 應從交接 SHA 延續，保留原開發分支的基準供最終完整 diff 與合併使用。這使尚未核准的 code 可以移交，無須先合進開發分支。交接驗收包含讓新 worker 在只取得上述資料的情況下定位未完成項、修改並回傳通過驗證的候選版本。

## 何時需要 cancel（討論中）

`cancel(task_id)` 的提議用途是讓 main agent 主動撤回**尚在執行中的工作**。例如 user 發現任務書指錯模組，要求立即停手；或測試長時間沒有進度，main agent 決定提早終止。這兩種情況都有一個仍在執行的 worker 或 verify 行程需要停止。

正常的 review 退回走 `revise`，三次修改後仍需修訂就走交接，單輪超過 `timeout_s` 由 runner 逾時處理。`get` 等待到期只結束查詢；已送審的 patch 若決定放棄，走 `close(discard)`。是否需要公開 cancel、取消後的任務狀態與續作規則，待主動中止的使用情境確認後定案。

## 任務資料與中斷恢復

Runner 將任務資料與 log 保存在 repo 外。MCP 回傳已受理的 task ID 前，必須先保存任務紀錄，使後續 `get` 能查到。每一輪至少保留以下資料。

- **任務身分**包含 task ID、repo、基準 commit、目標 branch、任務 branch 與 worktree 路徑。
- **Worker 綁定**包含 backend、原生 session ID、續接所需的 CLI 設定目錄，以及該任務的 workspace、網路政策、model 與 effort。
- **執行進度**包含輪次、狀態、未解決的 comment ID、受審變更版本、檢查與關閉結果。

Runner 重啟後先核對持久化紀錄、子行程與 Git 工作區。已結束的一輪應能重新查詢。若行程中斷且結果不明，回報中斷並保留工作區，讓 main agent 決定後續操作。重送同一輪 review 不能讓兩個子行程同時修改 worktree。實作層需讓狀態更新具備原子性，儲存格式與鎖定方式留到 LLD。

## Vertical slices 與驗收

各 phase 都從派工入口走到可觀察的任務結果。沿用同一個小型測試 repo，讓不同入口與 backend 的結果可以比較。

Request 使用 `changes/<YYYYMMDD>_phase_<NN>_<feature>/request.md`。日期是建立日，兩位數 phase 編號表示開發順序，功能名稱用小寫 snake_case 描述該 slice 的可驗收結果。同一個 phase 串起所需的對外入口、runner、adapter 與測試，完成一條可操作的任務流程。

| Phase | 實作任務 | 完成條件 |
| --- | --- | --- |
| [Phase 1](../changes/20261126_phase_01_isolated_patch/request.md)．隔離環境中的第一份 patch | 從 Codex host 分別經 shell、MCP 指派 Claude Code worker，串起 discovery、worktree、dry config、網路開關、verify 與候選快照。 | 記錄兩條入口的模型連線與 sandbox 結果。可用的路徑取得可審 diff，通過上表的讀取及網路邊界案例；無法隔離的路徑明確回報限制。 |
| [Phase 2](../changes/20261126_phase_02_session_review/request.md)．把 review 送回原對話 | 在可用入口對第一輪修改送出一則 comment。由 runner 保存並查回綁定，用同一個 session、workspace 與權限續接，回傳 reply 與第二份快照。 | 兩輪的原生 session ID 一致；worker 能回答首輪只在對話給出的測試資訊，第二輪 diff 包含要求的修正。另驗證首次 verify 失敗的自動重試也接回原 session。 |
| [Phase 3](../changes/20261126_phase_03_recovery_handoff/request.md)．重啟與並行後仍能續接 | 啟動兩個同 backend 的 task，第一輪結束後重啟 runner，再分別送出 review。另測試原生 session 失效。 | 兩個 task 各自回到原對話與 worktree；重送同輪 review 只執行一次。失效案例回報 `session_unavailable` 且保留 patch。另測 verify 退回與 review 退回合計三次修改後仍未完成的交接，確認新 worker 能用不同 session 從交接 SHA 繼續。 |
| [Phase 4](../changes/20261126_phase_04_approval_merge/request.md)．完成核准與合併 | 對第二輪快照執行 approve 與 close，覆蓋過期核准、目標分支前進及 discard。將以上切片套用到 Codex worker adapter。 | 目標分支只收到已審且已驗證的版本。舊核准、未納入快照的修改與目標變動都可辨識；Codex worker 也能走完派工、續接與收尾。 |
