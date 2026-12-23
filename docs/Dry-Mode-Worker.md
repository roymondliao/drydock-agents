# Dry-Mode Worker 設計文件

Nov 25, 2026 · @Yuyu

角色、元件與任務識別碼的定義見[專案術語表](./Glossary.md)。
v1 的元件契約、任務生命週期與待驗證決策見[系統設計草案](./System-Design.md)。

## 核心原則

在這個 agentic workflow 裡，main agent 把一段話交給另一個 LLM 處理。**Worker as a pure agent** 指的是 worker 直接根據這段話與已有的對話脈絡理解任務，自行選擇做法。派工時，一句問題就足夠。

Dry mode 透過各家原生 harness 呼叫模型，保留模型熟悉的工具與原生 session，由 adapter 請求精簡工具與上下文。Worker 沿用原生權限與 sandbox。Claude worker 以 safe mode 停用一般 hooks 與本機安裝的 plugins。早期一組 Codex 對照測試中，dry mode 少用約 42% 輸入 token、快約 46%，兩組得到相同結果。每種模式只跑兩次，這些數字僅供後續量測參考。

## 角色與工作流程

例如 main agent 問「社區想讓新搬來的人認識鄰居，有哪些做法？」。Worker 用文字提出幾個想法。Main agent 讀完，接著問「第二個做法如果遇到下雨，可以怎麼調整？」。Runner 依 main agent 提供的續接資訊接回原生 session，讓 worker 依上一輪提出的做法回答。兩輪都可以在私有工作目錄完成，整段對話無須 Git repo。

- **Main agent** 提出問題，視需要附上資料或限制，讀取完整回覆，決定是否追問、結束或換人。
- **Worker** 在授權範圍內回答或採取行動。它可以沿著同一段對話從發想到規劃，再動手實作。
- **Runner 與 adapter** 把訊息送入正確的 harness 與 session，建立私有 cwd，管理程序並帶回 worker 的回覆與執行狀態。檔案及網路權限由原生 harness 和外層 host 負責。任務的角色、成果形式與品質判斷留在對話中。

第一個 PoC 用上述問題取得首輪完整回答，第二個切片再驗證追問。兩階段共用同一個派工入口。[開發階段](./System-Design.md#vertical-slices-與驗收)

## Worker 的工具範圍

Adapter 請求下表的基本工具。實際可使用的工具受到原生權限及外層 host 限制。

| 能力 | 預設 | Claude Code | Codex | Antigravity CLI |
| --- | --- | --- | --- | --- |
| 讀檔、搜尋 codebase | 開 | Read、Grep、Glob | shell | read\_file |
| 寫檔、改檔 | 開 | Edit、Write | apply\_patch | write\_file |
| shell（依原生權限與 sandbox） | 請求 | Bash | shell | command |
| 上網搜尋、抓網頁 | 依任務用 `--web` 請求 | WebFetch、WebSearch、Bash 的 curl／wget | `web_search` 設定 | 關閉時加入 URL deny，並以 hook 限制指定的原生工具。開啟時沿用原生政策 |

Claude Code 預設可讀取啟動目錄。非互動派工時，adapter 用 `--allowedTools "Edit(/**)"` 預先允許 worker 在本次私有 cwd 建立及修改檔案。這條 Claude 原生規則涵蓋 Edit 和 Write。Bash 指令另依原生權限判定。[Claude Code 工具與路徑權限](https://code.claude.com/docs/en/permissions#what-read-and-edit-rules-cover)

Claude worker 每次以 `--safe-mode` 啟動，停用一般 hooks、本機安裝的 plugins、自訂指令與 skills。使用者或專案透過一般 hook 實作的工具檢查也會停用。Claude 原生權限、sandbox 與管理政策繼續生效。指定 `--web` 會在本次非互動呼叫用 `--allowedTools` 預先允許 WebFetch、WebSearch 與 Bash 的 `curl`、`wget`。Worker 可以在 workspace 下載原始檔案。原生 ask／deny 規則與 sandbox、host 的連線及檔案限制仍適用。[Phase 1 取捨與驗收](../changes/20261126_phase_01_isolated_response/ACCEPTANCE.md#本輪-crash等待與-dry-回歸)

**不做的**：

- 每輪例行的 worker 筆記。需要換人接手時，依[交接規格](./System-Design.md#worker-交接)另備 handoff。
- 自己寫統一的 agent loop 直接呼叫 API。各家 CLI 提供的正是模型最熟悉的工具介面。

## 系統架構

Main agent 可透過 host 的 shell 執行 `dry-worker` CLI，或呼叫 MCP server 的工具。兩個入口共用 runner。Runner 管理任務生命週期，worker adapter 處理各家 harness 的差異。

### 元件關係圖

```mermaid
flowchart TD
    subgraph host["Main-agent host · Codex、Claude Code 或 agy"]
        skill["派工 skill（由原生 plugin 安裝）"] -.->|指引派工與續接| main["Main agent"]
    end
    subgraph interfaces["對外介面層 · Interface layer"]
        mcp["MCP server"]
        cli["dry-worker CLI"]
    end
    main -->|派工、查結果、續接| mcp
    mcp --> runner["Runner（偵測本機 backend、管理任務生命週期）"]
    cli --> runner
    main -->|shell 命令| cli

    subgraph adapters["Adapter layer · 每個 task 依 backend 選一個"]
        codex["Codex adapter"]
        claude["Claude Code adapter"]
        agy["agy adapter"]
    end
    runner -->|codex| codex
    runner -->|claude| claude
    runner -->|agy| agy

    subgraph workers["Dry worker · 在任務授權範圍內執行"]
        cw["Codex worker"]
        aw["Claude Code worker"]
        gw["agy worker"]
    end
    codex -->|codex exec| cw
    claude -->|claude -p| aw
    agy -->|agy stream-json| gw
```

上方的 host 決定 skill 要裝在哪裡，下方的 `backend` 選擇執行任務的 harness。兩者可以分開選。例如 agy 作為 host 時，main agent 可以指派 Codex worker。圖中 adapter 到 worker 的箭頭表示 runner 使用該 adapter 準備的 dry config 與參數，啟動對應的 harness CLI 子行程。

### 任務時序圖

以支援背景 Tasks 的 MCP host 為例。Main agent 發出一次派工後可繼續其他工作，host 跟進協定任務並交付回覆。

```mermaid
sequenceDiagram
    participant M as Main agent
    participant H as Host
    participant S as MCP Tasks server
    participant R as Runner
    participant W as Worker
    M->>H: 派出任務
    H->>S: tools/call start（支援 Tasks）
    S-->>H: 協定 task handle
    S->>R: 執行本輪
    R->>W: 啟動 harness 並傳入任務
    Note over M,H: Main agent 可繼續處理其他事
    W-->>R: 回覆與退出狀態
    R-->>S: 完整結果
    H->>S: 跟進標準 task
    S-->>H: 終態與結果
    H-->>M: 將結果送回原對話
```

- **現成的 agent host 優先用 MCP**：只開一個工具，main agent 可透過 host 的 MCP 權限派工。Worker 仍受 host 的執行限制。Host 可以執行 shell 時也能用 CLI。
- **CLI 同時給腳本、CI 和 debug 用**，不用起 server 就能測試。
- **Skill 只寫派工方法論**：工具怎麼呼叫，寫在 MCP 工具描述和 `dry-worker --help`。
- 本機 host 透過 STDIO 啟動 MCP server。Runner 從實際啟動環境的 PATH 找到 backend，再交付任務。模型連線與有效權限由原生 harness 與 host 決定。[FastMCP 與 host 的分工](./System-Design.md#fastmcp-4-與本機-host)

### 在 main agent 安裝派工 skill

派工指引只維護一份 `plugins/drydock-agents/skills/dry-worker/SKILL.md`。只用 shell 的 main agent 在命令已安裝且有執行權限時，即可呼叫 `dry-worker`。希望新 session 能自行發現派工方法時，可用該 host 的原生 plugin 安裝這份指引。例如在 agy 安裝 plugin 的 main agent 可以指派任務給 Codex worker。安裝、更新與移除都交由 host 管理，worker adapter 只處理 worker 的啟動與續接。

Phase 4 另評估經 MCP 提供同一份派工 skill。已註冊本機 server 且能啟用 MCP skill 的 host，可省去安裝本機 skill 副本。Server 註冊可由 plugin 提供，或由使用者在 host 設定。各 host 分別記錄能否發現、讀取，以及是否會在新 session 實際使用；資源可讀只是其中一項證據。[Phase 4 驗收](../changes/20261126_phase_04_host_backend_dispatch/README.md)

| Main-agent host | 發行後的原生安裝步驟（尖括號為發行時填入的值） |
| --- | --- |
| Claude Code | `claude plugin marketplace add <source>`，再執行 `claude plugin install <plugin>@<marketplace>`。[官方安裝說明](https://code.claude.com/docs/en/discover-plugins) |
| Codex | `codex plugin marketplace add <source>`，再執行 `codex plugin add <plugin>@<marketplace>`。本機 0.172.0 已核對兩個子命令的 help。 |
| agy | `agy plugin install <local-plugin-dir>`，也可使用符合其 plugin 結構的 GitHub repository URL。用 `agy plugin list` 確認。[官方安裝說明](https://antigravity.google/docs/cli/plugins) |

用 `python scripts/build_plugin_bundle.py <新目錄>` 產生三種 manifest、marketplace 索引與相同的 skill。驗證純 CLI 路徑時使用 `--cli-only`，兩種 bundle 都只提供 skill。[安裝步驟](../plugins/README.md)

## 介面

CLI 與 MCP 共用以下操作語意。Phase 1 提供首輪派工，Phase 2 規劃以 `resume` 續接。

| 操作 | 呼叫端提供 | Runner 的責任 |
| --- | --- | --- |
| 查詢 backend | `list_backends()` | 回報可用的 harness、版本與限制。 |
| 查詢啟用清單 | `get_worker_selection()` | 回報清單來源、啟用 ID 與目前可派工 ID。 |
| 首次選擇 worker | `configure_workers()` | 支援 per-request form 的 host 可確認並保存共用啟用清單。詳見[操作步驟](./Worker-Profiles.md#透過-mcp-首次選擇-worker)。 |
| 開始一輪 | 任務文字、選用的 backend，以及需要覆寫的執行設定 | 啟動 worker，在授權的 workspace 送出文字。未指定 repo 時使用隔離的工作目錄。 |
| 收取完成結果 | CLI 背景工作或 MCP 協定 task | Runner 回傳完整結果。Host 從程序或標準 Tasks 取回，再交給 main agent。 |
| 續接 | 上輪結果的 backend、session_id、workspace 與下一則訊息 | 在原 workspace 依本輪授權續接同一原生 session。 |

一輪完成時 worker 程序已回收，工作檔案保留。Main agent 可以使用這份回答，或帶入原生 session 資訊繼續追問。CLI 的 host 可以將命令放到背景。支援 Tasks 的 MCP host 取得協定 handle 後可繼續其他工作，並在任務完成時收取結果。[等待與執行時限](./System-Design.md#等待與執行時限)

每輪結果回傳執行狀態、worker 對呼叫端的完整回覆，以及可取得的用量、耗時或錯誤。回覆可以只是文字。Adapter 從原生 harness 輸出分別取回回覆與執行資訊，讓 main agent 能直接讀到模型的回答。

### Worker 模型與 reasoning level

首輪與續接各自按欄位採用本輪明確的 `model` 或 `effort`、`~/.drydock-agents/config.toml` 的 backend 偏好、專用 profile 的原生預設。使用原生預設的欄位通常會省略對應參數。Codex 0.178.x 和 0.179.x 續接時會明確傳入專用 profile 中已設定的預設值，避免沿用上一輪的覆寫。舊 runner 設定檔（`DRY_WORKER_CONFIG`）中的 `[backends.<name>]` 仍會忽略。[Drydock 與原生預設](./Worker-Profiles.md)

Phase 1–4 使用原本的日常 profile。[Phase 5](../changes/20261128_phase_05_worker_profiles/LLD.md) 讓每個 backend 使用固定的專用 profile，由使用者在該環境完成原生登入、選擇模型預設並設定必要的權限。CLI 與 MCP 共用此設定。專用 profile 隔離個人客製來源；各 adapter 的逐輪工具設定、workspace 指令與管理政策仍須分別驗證。[設定指引](./Worker-Profiles.md)

結果優先顯示原生輸出可辨識的模型，其次為本輪明確值或 Drydock 偏好。兩者皆無時回傳 `null`。effort 落到原生預設時標示 `backend_default`。

Runner 驗證輸入格式與工作期限。Claude 原生決定模型的存取、effort 是否接受及實際套用值。Runner 於回覆附上要求的 effort 與原生結果可知的模型，並把原生拒絕與診斷交回呼叫端。

#### 各 harness 的模型與 effort 對照

隨套件發行的 `adapters/models.toml` 是 `init` 選單的資料來源。`[provider.<backend>]` 記錄來源、查核日期與 CLI 版本，`models` 表列出各原生 ID 的 effort。`effort_unknown_models` 提供 effort 未知但可選用的 ID，空陣列代表已知無可調 effort。手動寫入共用設定的快照外值仍會交給原生 harness 判定。

以下快照供查閱與 adapter 測試使用。Claude Code 的資料取自官方模型文件，Codex 的資料取自本機 0.179.0 的 `codex debug models --bundled`（僅列 `visibility=list`），agy 的資料取自本機 1.6.1 的 `agy models` 帳號查詢。三者分別代表文件支援範圍、CLI 內建目錄和帳號當下可見選項。

**Claude Code**

| 模型 | 來源列出的 reasoning levels |
| --- | --- |
| Fable 系列、Opus 5.6、Sonnet 5.6、Opus 5.5、Sonnet 5.5、Haiku 5.5、Opus 5、Sonnet 5、Opus 4.8、Opus 4.7 | low、medium、high、xhigh、max |
| Opus 4.6、Sonnet 4.6 | low、medium、high、max |

**Codex**

| 模型 | 來源列出的 reasoning levels |
| --- | --- |
| `gpt-6.3-astra` | low、medium、high、xhigh、max、ultra、persistent |
| `gpt-6.2-sol`、`gpt-6.2-astra`、`gpt-6-astra`、`gpt-6.1-sol`、`gpt-6.1-terra`、`gpt-6-sol`、`gpt-5.6-sol`、`gpt-5.6-terra` | low、medium、high、xhigh、max、ultra |
| `gpt-6-luna`、`gpt-5.6-luna` | low、medium、high、xhigh、max |
| `gpt-5.5` | low、medium、high、xhigh |

**agy**

| 模型 | 來源列出的 reasoning levels |
| --- | --- |
| Gemini 4 Neon、Gemini Helium、Gemini 4 Hydrogen | low、medium、high、xhigh |
| Gemini 4 Carbon、Claude Opus 5.5、Claude Sonnet 5.5 | low、medium、high |
| Orchestrator（Neon、Carbon） | 輸出只列模型 ID，未標示可調等級 |

[Google 的模型清單](https://antigravity.google/docs/models/)依方案而異。Hydrogen 仍適用所有方案。若企業帳號可使用 Argon 或 Gemini 3.8 Flash，可執行 `agy models` 查詢原生 ID，再手動填入 `[backends.agy]` 的 `model`。

未來可用原生查詢的結果列出選項。建議 CLI 提供 `dry-worker models --backend <backend>`，列出原生 ID、各模型的 effort、來源、CLI 版本與查詢時間。Pi、OpenCode 接入時也由各自的 adapter 提供這份資料。

- **Claude Code** 可從官方 Agent SDK 的 `ModelInfo` 取得 alias 解析後的 `resolvedModel` 與選填的 `supportedEffortLevels`。PoC 需確認 CLI adapter 在相同登入與 dry 設定下可取得哪些欄位。CLI 可能自行調整不支援的 effort，例如 Opus 4.6 的 `xhigh` 可能調為 `high`。Phase 1 的 `effort` 欄位記錄請求值。[模型設定](https://code.claude.com/docs/en/model-config) · [ModelInfo](https://code.claude.com/docs/en/agent-sdk/typescript#modelinfo)
- **Codex** 優先讀取當前 provider 的模型目錄與逐模型的 `supported_reasoning_levels`。內建目錄可離線測試解析邏輯；帳號能否使用該模型仍以實際 provider 回應為準。
- **agy** 以 `agy models` 列出的原生 ID 為準。它可將等級編進 ID，例如 `gemini-4-neon-xhigh`。如果同時傳入帶等級的 ID 與相衝突的 `effort`，agy 在原生啟動時拒絕。Runner 保留原生原因並回報 `unsupported_effort`。沒有標示等級的 ID 應保留「未知」，供使用者只指定模型。[CLI 參考](https://antigravity.google/docs/cli/reference)

Phase 1 以 Claude 原生拒絕回報 `unsupported_effort` 或 `model_unavailable`。未收錄的設定也會傳入原生命令，由使用者的安裝與帳號決定是否支援。

CLI 以非零退出碼和 stderr 回報設定錯誤，MCP 回傳同一組結構化錯誤欄位。MCP 已受理派工時，錯誤經協定任務結果交回。可辨識的原生拒絕會保留 backend、欄位、收到的值及原始原因。以下以 Claude 拒絕 effort 參數為例。

```json
{
  "code": "unsupported_effort",
  "backend": "claude",
  "model": "claude-opus-4-6",
  "field": "effort",
  "value": "extreme",
  "severity": "error",
  "message": "claude rejected the requested reasoning effort for claude-opus-4-6.",
  "remedy": "Select an effort supported by this model and retry.",
  "detail": "Invalid effort level: extreme"
}
```

若能取得該模型支援的等級，一併列在錯誤中。未知 backend、模型不存在與帳號無權使用模型，應依實際可判定的原因回報。

## 工程任務範例

「解釋這個 parser 的行為」與「依剛才的建議修正它」可以是同一段對話。工作需要專案內容時，由工程呼叫端準備隔離副本。每一輪都先取得 worker 的完整回覆，呼叫端需要可審查的修改時才明確發起快照與測試。工程操作與版本審查各有獨立驗收。[選用的 patch 工作流程](../changes/20261126_optional_patch_workflow/README.md)

## Runner 機制

Runner 管理 worker 的執行環境、程序與 session。它可以確認訊息是否送達、程序是否逾時、原 session 是否可用。回覆是否解決問題，由 main agent 判斷。

### 本機 backend 偵測

Runner 查詢時逐項偵測 Codex（`codex`）、Claude Code（`claude`）和 Antigravity CLI（`agy`）。「本機」指實際啟動 worker 的 runner 行程所見的環境。尤其 MCP server 可能由桌面應用程式啟動，它繼承的 `PATH` 可能和使用者的互動 shell 不同。

共用 discovery 讀取 adapters 的單一 backend 目錄，以 runner 的 `PATH` 查找 CLI，並限時執行 `--version`。結果分別記錄 `installed`、執行檔、`version` 及 `available`。已安裝且版本未知時，`version` 為 null。Phase 1 只實作 Claude 派工，已安裝的 Claude 可由原生執行結果回報是否能處理該任務。各 backend 分別偵測，已受理的 MCP 工作由同一個 server 提供協定狀態。

兩個入口共用 runner 的偵測結果。MCP 提供 `list_backends()`，CLI 提供 `dry-worker backends`。主動查詢時重新偵測，讓長時間執行的 MCP server 能看見既有 `PATH` 裡新安裝或移除的 CLI。`start` 在啟動 worker 前重新確認指定 backend；不可用時回傳 `backend_unavailable`、原因與目前可選的 backend，由呼叫端決定下一步。目前已註冊 Claude、Codex 與 agy 的 adapter。

Harness 的功能版本支援集中在 [`adapters/support.toml`](../src/drydock_agents/adapters/support.toml)，由 discovery 與 adapter 共用判定。`minors` 以 `major.minor` 白名單比對，接受該 minor 的所有 patch；例如 `1.6` 包含 `1.6.0`、`1.6.1`，不包含 `1.7.0`。Codex 逐一列出 `0.172` 至 `0.179`，未列出的 `0.180` 不會自動放行。`platforms` 限定作業系統，`unrestricted = true` 表示該功能不限制版本。這份設定隨套件發行，與模型選單的 `models.toml` 分開維護。

目前 `workspace_access` 支援 Codex `0.172.x` 至 `0.179.x` 和 agy `1.5.x`、`1.6.x`，Claude 不限版本。Browser 支援 macOS 與 Linux 上的 Codex `0.172.x` 至 `0.179.x`、Claude Code `2.1.x` 和 agy `1.5.x`、`1.6.x`。agy 關閉 Web（含省略 `web`）支援 macOS 與 Linux 上的 `1.5.x`、`1.6.x`。其他組合會在交付任務前回報設定錯誤。明確開啟 Web 時沿用原生政策。

升級 harness 後執行 `dry-worker backends --json`，或呼叫 MCP `list_backends()`，讀取 `feature_support.workspace_access` 與 `feature_support.browser`。CLI 表格也會顯示這兩欄。它們表示 CLI 已安裝且版本／平台符合政策，不代表 backend 已啟用、帳號可用或原生權限驗證完成。原生規則與權限檢查仍在派工時執行。

新增支援 minor 時，更新 `support.toml` 的對應功能，執行 `pytest tests/unit/test_harness_support.py tests/unit/test_browser_adapter_policy.py tests/unit/test_discovery.py`，再依[手動驗收](Developer-Manual-Testing.md)驗證實際 harness；修改政策本身不等於完成原生驗收。MCP server 升級套件或修改政策後需重新啟動以載入新的檔案。

各次派工都在授權的 workspace 內執行。工程驗證另外使用的 worktree、候選 SHA 與檢查結果，見[工程任務範例](#工程任務範例)。

**Session 與續接**

Worker 執行完畢，Runner 將完整回覆與可取得的原生 session ID 交給 main agent。Phase 2 由 main agent 帶回續接所需資訊，adapter 在同一個 workspace 呼叫原生續接命令。原生 session 的儲存由 harness 管理。指定 session 已失效時，回報 `session_unavailable`。

問答與設計構想由 main agent 在對話中使用。寫檔成果留在 worker 實際使用的工作目錄，main agent 視需要查看檔案或 Git 差異。需要交接時由 main agent 準備下一個 worker 的脈絡。

**安全與清理**

- **遞迴防護**：啟動 worker 時設定 `DRY_WORKER_DEPTH=1`，CLI 和 MCP 偵測到就拒絕執行。
- **原生權限**。保留 harness 設定與外層 host 權限。原生 sandbox 或權限拒絕會回傳原生原因。
- **Process 清理**。macOS 直接以 `start_new_session` 啟動 CLI。執行逾時或收到 STDIO EOF 時透過 `killpg` 先送 SIGTERM，最多等 3 秒後送 SIGKILL。
- **結果交付**。Runner 回傳一次執行結果。CLI 的背景程序退出或 MCP 協定任務完成後，由 host 收取並排入原對話。工作檔案留在實際工作目錄。
- **MCP server 的限制**：
  - 可操作的根目錄在啟動參數固定。
  - 不開放 raw flag。
  - 限制同時執行的 worker 數量。
  - stdin 讀到 EOF 時終止所有還在跑的 worker。

## 各家 adapter 要點與已知陷阱

Runner 用 backend 名稱從 registry 選取 adapter。各 adapter 隨附自己的 dry 設定，將共用的工具政策、model 與 effort 轉成該 CLI 的設定檔、參數和環境變數。各 adapter 用原生介面請求「Worker 的工具範圍」內的能力。Harness 沿用使用者登入、原生設定與有效權限，環境觀察留給驗收測試。

共用介面涵蓋設定驗證、首次啟動、依指定 session ID 續接，以及從原生輸出取回 session ID、結果或錯誤。未來加入 Pi、OpenCode 等 harness 時，新增其 adapter、dry 設定並註冊即可。Runner 管理任務狀態與續接。工程流程另外使用 worktree、驗證與 patch review。

|  | Claude Code | Codex | Antigravity CLI |
| --- | --- | --- | --- |
| 非互動執行 | `claude -p --output-format json` | `codex exec --json --skip-git-repo-check -C <workspace>` | `agy --input-format stream-json --output-format stream-json --disable-slash-commands` |
| dry 設定來源 | `--safe-mode` 加單次 `--settings` | 原生設定與 dry 工具設定（Phase 4） | 單輪原生 `--settings` |
| 工具範圍 | `--tools` 白名單 | 關掉各個 features | deny 規則限制執行，工具與自訂 context 仍可能可見 |
| 限制 MCP 工具 | `--strict-mcp-config`，受原生管理政策約束 | 每個 server 各寫 `enabled=false` | 單輪 `mcp(*)` deny |
| sandbox | Claude 原生與外層 host 政策 | Codex 原生與外層 host 政策 | agy 原生與外層 host 政策 |
| effort | `--effort` | `model_reasoning_effort` | `--effort` |
| 接回 session | `--resume <session-id>` | `codex exec resume <id>` | `--conversation <id>` |
| 結構化回覆 | `--json-schema` | `--output-schema` | `--json-schema` |

**Codex**

- Adapter 停用 plugins、apps、hooks 與附加工具，並停用 skill 指令。使用 `project_doc_max_bytes=0` 排除專案 `AGENTS.md`。0.172.0 的使用者全域 `AGENTS.md` 仍可載入，結果標示 `context_filter=partial`。
- 原生 `codex mcp list --json` 解析有效設定，只取啟用的 endpoint 名稱，以單次命令覆寫停用。原生登入、模型預設、沙箱與使用者權限持續適用。[Phase 4 驗收](../changes/20261126_phase_04_host_backend_dispatch/ACCEPTANCE.md)
- 指定 `workspace_access` 時，沙箱的網路沿用專用 profile 的原生基準；`--web` 只開啟 web search，不改變沙箱的網路。網路關閉時，worker 執行的指令不能繫結 loopback 或 Unix socket，也不能啟動 Chromium。原生基準為唯讀時 `/tmp` 維持唯讀，暫存改用 `temp_dir`（設為 `TMPDIR`）。Codex 不會把可執行的指令限制在 `test_argv`。[實測紀錄](../changes/20261208_fix_codex_worker_round_issues/README.md#各項依據)
- 指令的警告來自 `codex exec --json` 的 `command_execution` 事件。結束碼非 0 且輸出含權限錯誤字樣的指令回報為 `sandbox_error`。沒有結束碼也沒有輸出的失敗指令回報為 `tool_permission_denied`：worker 要求在沙箱外執行指令，而 headless 的執行無法核准時，Codex 0.174.0 這樣回報。同一版本對不到 1 秒就因沙箱失敗的指令不輸出事件，所以沒有警告不代表沒有沙箱失敗。Codex 只回報 session 的累計用量；有可用數字時，`metadata.usage.session` 是累計值，`metadata.usage.round` 是 `null`。[設計](../changes/20261208_fix_codex_worker_round_issues/SYSTEM_DESIGN.md)

**Claude Code**

- 使用原生登入、權限及 sandbox。組織透過管理政策配置的 hooks 依 Claude 原生規則執行。
- `--tools` 請求內建工具，另用 `--strict-mcp-config`、`--disable-slash-commands`、`--no-chrome` 與 session dry 設定精簡工具。這些參數只用於 worker 子程序。[Claude CLI 參數](https://code.claude.com/docs/en/cli-reference) · [設定優先順序](https://code.claude.com/docs/en/settings)

**Antigravity CLI**

- 沿用本機 profile 與原生 Terminal sandbox。Adapter 從 stdout 最終 `result.response` 取得結構化答案候選，`step_update` 只供部分文字與警告。Resume 先核對 stdout 的原生 `init` ID，再送 stdin，避免未知 ID 的原生 fallback 另開對話執行。[原生驗收狀態](../changes/20261201_worker_io_contract/ACCEPTANCE.md)
- 單輪 `--settings` 拒絕 MCP 工具呼叫，並合併原生 `/permissions` 查到的 deny。關閉 Web 時另加入 `read_url(*)` 與 `execute_url(*)` deny。開啟 Web 時沿用原生 URL 權限，使用者原有的 deny 仍然有效。
- 每次 start、resume 都依本輪授權覆寫子程序的 `DRY_WORKER_WEB`。關閉時設為 `0`，並在查詢原生權限與交付任務前核對版本和專用 profile 的 hook。成功後回報 `request.permissions.web_search = "deny_by_hook"`。開啟時設為 `1`，由其他 hooks 和原生政策繼續判定，回報 `"native"`。
- macOS 上的 agy 1.5.28 與 1.6.1 在 headless 實測只註冊了五個匹配名稱中的 `search_web`。預檢反映派工當下的設定，執行中的設定變更或 handler 失敗仍會影響結果。終端命令的網路權限由原生 sandbox 控制。自訂 rules、hooks、skills、plugins 與 MCP discovery 仍可能載入，結果維持 `context_filter=partial`。[profile 安裝與診斷](./Worker-Profiles.md#antigravity-cli) · [原生驗收](../changes/20261211_agy_web_tool_hooks/TASK-004-acceptance.md)

## 待驗證事項

一般派工以兩輪純文字對話驗收。在沒有 Git repo 的隔離目錄提出開放式問題，取回完整回答後，用原生 session 資訊追問回答裡的一個細節。核對原生 session ID、workspace 與第二輪回覆。[首輪派工](../changes/20261126_phase_01_isolated_response/README.md)與[續接驗收](../changes/20261126_phase_02_session_continuation/README.md)分屬前兩個切片。

第一項會決定 CLI 路線對 Codex 當 main agent 是否可行，要最先驗證。

- [ ] 比較 Codex shell 與 MCP 入口的原生登入、模型呼叫與實際工具行為，記錄受限時的原生原因
- [ ] Codex `exec` 是否有 `--output-schema` flag
- [ ] 在可用的實機環境記錄 Claude 原生檔案及網路政策的可觀察行為
- [ ] 核對各 host 的 MCP Tasks 支援、標準任務狀態與結果，以及 host 是否在完成後將回覆送回 main agent
- [ ] Codex profile 檔在目前版本的格式，以及寫在 profile 裡的 apps 和 plugins 停用設定是否生效
- [ ] 各入口能否沿用 worker harness 的使用者登入與原生設定
- [ ] 在 Claude Code、Codex、agy 的乾淨 host session 驗證各自的 skill 安裝與派工，再檢查 worker 的有效工具清單
- [ ] 同時開兩個同 backend 的任務，取得回覆後分別送出下一則訊息，驗證各自續接原對話；移除其中一個 session 後確認只對該任務回報錯誤
- [ ] 對每個 adapter 測試有效模型、無效模型、不相容的 effort，以及供應商在啟動時才拒絕設定的情況
- [ ] 以全部缺席、僅有一個可選、CLI 已安裝但缺 adapter、版本探測逾時等環境驗證 backend 清單；在偵測後移除指定 CLI，確認派工回報原因且沒有啟動 worker

## 實作路線圖

PoC 與 v1 的實作任務依[系統設計的 vertical slices](./System-Design.md#vertical-slices-與驗收)推進。

1. **PoC**：用 Codex 當 main agent，分別透過 shell 和 MCP 呼叫一個 Claude Code worker，驗證首輪派工與完整回覆，記錄原生政策的可觀察行為。
2. **v1**：
   - runner
   - Claude Code、Codex 與 agy 三個 adapter
   - CLI
   - MCP server（派工、續接、透過標準 Tasks 收取結果與取消執行）
   - 派工 skill 與 Claude Code、Codex、agy 三個 main-agent host 的安裝方式和驗收步驟
   - [Phase 5](../changes/20261128_phase_05_worker_profiles/README.md) 將 worker profile 與日常個人設定分開，並驗證三個 backend 一次設定後的跨入口派工與續接
3. **量測**：同一組任務分別用完整模式和 dry 模式跑，記錄成功率、對話輪數、token、工具呼叫次數，以及跟任務無關的動作次數。

## 參考資料

- [Dry-mode Codex workers 實測與設定（t3code issue #518）](https://github.com/tannerpolley/t3code/issues/518)
- [Maestro：預設以 dry mode 執行 Codex subagent（PR #32）](https://github.com/yigitokar/maestro/pull/32)
- [Codex Configuration Reference](https://developers.openai.com/codex/config-reference)
- [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference)
- [Antigravity CLI reference](https://www.antigravity.google/docs/cli/reference)
- [Antigravity agent settings](https://antigravity.google/docs/agent-settings.md)
- [Antigravity CLI headless](https://antigravity.google/docs/cli/headless/)
