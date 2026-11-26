# Dry-Mode Worker 設計文件

Nov 25, 2026 · @Yuyu

角色、元件與任務識別碼的定義見[專案術語表](./Glossary.md)。
v1 的元件契約、任務恢復與待驗證決策見[系統設計草案](./System-Design.md)。

## 核心原則

**複雜度留在 main agent，worker 保持簡單。**

- **Worker 是工程師**：只拿到任務書和模型原生的基本工具，專心實作，產出一份待審的 patch。
- **Main agent 是 tech lead**：寫 PRD、system design、LLD，拆解任務、寫任務書、review、決定 merge 或退回。
- **Dry mode 的目的**：拿掉 CLI 在模型之上自動載入的東西，例如 MCP、plugins、skills、memory，避免無關內容稀釋注意力、讓 worker 偏離任務。
- **Dry 不等於沒有工具**：保留模型訓練時就在用的原生工具。換成自訂的統一工具，反而會把模型推離訓練分布。
- **初步證據**：一組 Codex 小規模測試中，dry mode 少用約 42% 輸入 token、快約 46%，結果相同。每種模式只跑兩次，只能當作方向參考。

## 角色與工作流程

Main agent 和 worker 的關係就是 tech lead 和工程師：tech lead 寫設計和任務，工程師實作並開 PR，tech lead review 後 merge 或退回。

|  | Main agent（tech lead） | Worker（工程師） |
| --- | --- | --- |
| 負責 | PRD、system design、LLD、拆解任務、寫任務書 | 讀任務書和 codebase，選擇合適的實作方式 |
| 產出 | Review comment、merge 或退回的決定 | Worktree 上的 patch、對 comment 的回覆 |
| 判斷 | 設計和邏輯是否正確、是否符合需求 | 怎麼實作；comment 有誤時可以反駁 |

從派工到 review 的完整範例見[任務時序圖](#任務時序圖)。

狀態依序是 `implementing`、`checks_failed` 或 `in_review`、`changes_requested`、`approved` 或 `abandoned`。首輪實作後，同一 worker 修改三次仍未完成，由 main agent 帶著任務文件、code 與 handoff 指派下一位 worker。

## Worker 的工具範圍

Worker 只用各家原生的基本工具，工具組由專案統一決定，不跟著各家 CLI 原本的設定走。

| 能力 | 預設 | Claude Code | Codex | Antigravity CLI |
| --- | --- | --- | --- | --- |
| 讀檔、搜尋 codebase | 開 | Read、Grep、Glob | shell | read\_file |
| 寫檔、改檔 | 開 | Edit、Write | apply\_patch | write\_file |
| shell（在 sandbox 裡執行） | 開 | Bash | shell | command |
| 上網搜尋、抓網頁 | 依任務用 `--web` 開啟 | WebFetch、WebSearch | `web_search` 設定 | 拿掉 `read_url` 的 deny |

**拿掉的**：MCP servers、plugins、apps 和 connectors、skills、memory、browser 自動化、computer use、image generation。

**不做的**：

- 每輪例行的 worker 筆記。需要換人接手時，依[交接規格](./System-Design.md#三次修改後的-worker-交接)另備 handoff。
- 自己寫統一的 agent loop 直接呼叫 API。各家 CLI 提供的正是模型最熟悉的工具介面。

## 系統架構

對外介面層（Interface layer）提供 MCP server、`dry-worker` CLI 和 Python API 三種入口。它們以各自的呼叫方式公開 runner 的任務操作。Runner 管理任務生命週期，worker adapter 處理各家 harness 的差異。

### 元件關係圖

```mermaid
flowchart TD
    subgraph host["Main-agent host · Codex、Claude Code 或 agy"]
        skill["派工 skill（由原生 plugin 安裝）"] -.->|指引拆工與 review| main["Main agent"]
    end
    subgraph interfaces["對外介面層 · Interface layer"]
        mcp["MCP server"]
        cli["dry-worker CLI"]
        py["Python API（import）"]
    end
    main -->|派工、查結果、送 review| mcp
    mcp --> runner["Runner（偵測本機 backend、管理任務生命週期）"]
    cli --> runner
    py --> runner

    subgraph adapters["Adapter layer · 每個 task 依 backend 選一個"]
        codex["Codex adapter"]
        claude["Claude Code adapter"]
        agy["agy adapter（v1.1）"]
    end
    runner -->|codex| codex
    runner -->|claude| claude
    runner -->|agy| agy

    subgraph workers["Dry worker · 在任務專屬的 worktree 實作"]
        cw["Codex worker"]
        aw["Claude Code worker"]
        gw["agy worker"]
    end
    codex -->|codex exec| cw
    claude -->|claude -p| aw
    agy -->|agy -p| gw
```

上方的 host 決定 skill 要裝在哪裡，下方的 `backend` 決定誰來實作。兩者可以分開選。例如 agy 作為 host 時，main agent 可以指派 Codex worker。圖中 adapter 到 worker 的箭頭表示 runner 使用該 adapter 準備的 dry config 與參數，啟動對應的 harness CLI 子行程。

### 任務時序圖

以下以 Codex 作為 host、Claude Code 作為 worker，示範一次需要修改的 review。

```mermaid
sequenceDiagram
    participant M as Main agent（Codex）
    participant S as MCP server
    participant R as Runner
    participant A as Claude Code adapter
    participant W as Claude Code worker
    R->>R: 初始化時偵測本機 harness CLI，建立 backend 清單
    M->>S: list_backends()
    S->>R: 取得本機 backend 清單
    R-->>S: 各 backend 的狀態與版本
    S-->>M: 可選 backend 與其他項目的原因
    Note over M: 依派工 skill 撰寫任務書與完成標準
    M->>S: start(task, backend=claude)
    S->>R: 確認 claude 可選後建立任務並排程
    R-->>S: task_id
    S-->>M: task_id
    R->>A: 驗證設定並產生啟動參數
    A-->>R: dry config 與參數
    R->>W: 建立 worktree，在其中啟動 harness CLI
    W-->>R: 完成修改，輸出結果與原生 session ID
    R->>R: 保存 session 綁定，commit 本輪修改，在該 SHA 執行 verify
    M->>S: get(task_id, wait_s)
    S->>R: 讀取任務結果
    R-->>S: base_commit、review_commit、diff_stat、checks
    S-->>M: 結果供 main agent 審查
    Note over M: 比對兩個 SHA，針對 review_commit 提出修改意見
    M->>S: revise(task_id, review)
    S->>R: 排程修訂
    S-->>M: task_id
    R->>A: 以 task_id 查回原 session ID，要求續接參數
    A-->>R: 使用該 session ID 的續接參數
    R->>W: 在原 worktree 續接同一個 session，送入 review
    W-->>R: 修訂完成，逐條回覆 comments
    R->>R: commit 修訂內容，在新的 review_commit 執行 verify
    M->>S: get(task_id, wait_s)
    S->>R: 讀取修訂結果
    R-->>S: base_commit、新的 review_commit、diff_stat、checks、replies
    S-->>M: 修訂結果供複審
    M->>S: revise(task_id, approved review)
    S->>R: 記錄該輪已驗證 SHA 的核准
    M->>S: close(task_id, merge)
    S->>R: 合併已核准的版本
```

圖中兩次 `get` 都示範該輪已完成時的回應。若原 session 無法續接，runner 回報 `session_unavailable` 並保留 worktree，交回 main agent 處理。

- **現成的 agent host 優先用 MCP**：只開一個工具，不用給 shell 權限，也避開 sandbox 疊加的問題。Host 可以執行 shell 時也能用 CLI。
- **自建的 orchestrator 直接 import package**。
- **CLI 同時給腳本、CI 和 debug 用**，不用起 server 就能測試。
- **Skill 只寫派工方法論**：工具怎麼呼叫，寫在 MCP 工具描述和 `dry-worker --help`。
- **MCP server 在 host 的 sandbox 外面執行**：安全完全靠 runner 自己的限制，細節見 Runner 機制。

### 在 main agent 安裝派工 skill

v1 以三個 host 各自的原生 plugin 格式發行，共用一份派工 `SKILL.md`。例如在 agy 安裝 plugin 的 main agent 可以指派任務給 Codex worker。安裝、更新與移除都交由 host 管理，worker adapter 只處理 worker 的啟動與續接。

| Main-agent host | 發行後的原生安裝步驟（尖括號為發行時填入的值） |
| --- | --- |
| Claude Code | `claude plugin marketplace add <source>`，再執行 `claude plugin install <plugin>@<marketplace>`。[官方安裝說明](https://code.claude.com/docs/en/discover-plugins) |
| Codex | `codex plugin marketplace add <source>`，再執行 `codex plugin add <plugin>@<marketplace>`。本機 0.172.0 已核對兩個子命令的 help。 |
| agy | `agy plugin install <local-plugin-dir>`，也可使用符合其 plugin 結構的 GitHub repository URL。用 `agy plugin list` 確認。[官方安裝說明](https://antigravity.google/docs/cli/plugins) |

發行物包含各 host 需要的 manifest 與目錄結構，以及 Claude Code、Codex 的 marketplace 索引。發行時提供可直接執行的完整指令與 runner 前置條件。驗收時從每個 host 的新 session 透過 skill 派出一個最小任務，同時確認 dry worker 沒有再次載入派工 skill。

## 介面

介面照 PR 的生命週期設計：`start` 開始實作，`revise` 送出 review，`close` 決定 merge 或丟棄。

```text
list_backends()                   -> 本機 backend 清單
start(task, backend, repo, ...)   -> Result
revise(task_id, review: Review)   -> Result
close(task_id, action: merge | discard)
```

MCP 版本採非同步介面。`start` 和 `revise` 受理後回傳 `task_id`，host 再呼叫 `get(task_id, wait_s=300)`。結果備妥即可回傳，持續執行時每 300 秒確認一次進度。詳見[等待與執行時限](./System-Design.md#等待與執行時限)。主動中止的使用情境與 `cancel(task_id)` 對外契約仍在討論。

### Task 欄位

| 欄位 | 說明 |
| --- | --- |
| `task` | Main agent 描述目標、工作範圍、必讀資料與可測試的預期行為。Worker 自行選擇實作方式，並指出哪些既有或新增的測試涵蓋這些行為 |
| `backend` | 已註冊的 worker adapter 名稱。v1 規劃 `codex`、`claude`，v1.1 加入 `agy` |
| `repo` | 已由 user 與 main agent 切到開發分支的目標 repo，必須在允許的根目錄下。初次派工以當下 HEAD 建立 task 專屬 worktree |
| `files_hint` | 選填，建議先讀的檔案 |
| `model` | 選填，該 backend 的模型識別碼，省略時取用該 backend 的預設值 |
| `effort` | 選填，reasoning level，省略時取用該 backend 的預設值。由 adapter 驗證所選模型是否支援 |
| `web` | Main agent 按任務授予 worker 工具及 shell 子行程的對外連線權限，預設關閉；續接時沿用 |
| `timeout_s` | 選填，單輪實作或修訂含 verify 的總秒數。預設 900，接受 `900 + 300 × n`（`n` 為非負整數），例如 900、1200、1500 |

### Worker 模型與 reasoning level

建議在 runner 的設定檔按 backend 設定預設值，例如以下 TOML 範本。尖括號內容由使用者換成可用的值。

```toml
[backends.codex]
model = "<model-id>"
effort = "<reasoning-level>"
```

`start` 對每個欄位依序取用任務指定值、該 backend 的預設值。兩處都沒有 `model` 時回報缺少設定。兩處都沒有 `effort` 時沿用模型原生預設，並在結果標示 `backend_default`。如果模型不提供可調的 reasoning，省略 `effort` 即可。任務覆寫模型時，仍須用**最後選定的模型**驗證繼承的 effort。

Adapter 按 CLI 版本、模型和可取得的能力資訊驗證這組設定。可事先判定的錯誤在建立 worktree 前回報。只有供應商能確認的模型存取權或設定錯誤，在 CLI 回應後轉成相同格式。設定遭拒就結束該次請求，不自動換模型或降低 effort。首次啟動成功後保存這組設定，後續 review 沿用。

#### 各 harness 的模型與 effort 對照

每個 worker adapter 隨套件附一份 `adapters/<backend>/models.toml`，納入版本控制。檔案以原生 model ID 為鍵，記錄各模型支援的 `efforts`，並註明快照來源、查核日期與適用的 CLI 版本。省略 `efforts` 表示來源沒有提供等級資訊，空陣列表示已確認該模型不接受自訂 effort。使用者選用哪個模型與預設 effort，仍由 runner 設定檔決定。

列出選項與驗證設定時，adapter 優先使用目前 provider 或帳號回傳的資料。無法查詢時，才讀取隨附快照並標示來源。快照可用來提示已知組合與做離線測試；遇到未收錄的模型交回 harness 確認，避免新模型一推出就被舊版本 runner 擋住。發行時從各 adapter 的快照產生文件對照表，模型異動只需更新該 backend 的資料檔。

以下是 2026-11-25 的快照，供設定與 adapter 測試使用。Claude Code 欄取自官方模型文件，Codex 欄取自本機 0.172.0 的 `codex debug models --bundled`（僅列 `visibility=list`），agy 欄取自本機 1.5.16 的 `agy models` 帳號查詢。三者分別代表文件支援範圍、CLI 內建目錄和帳號當下可見選項。

| Harness | 模型 | 來源列出的 reasoning levels |
| --- | --- | --- |
| Claude Code | Fable 系列、Opus 5.5、Sonnet 5.5、Haiku 5.5、Opus 5、Sonnet 5、Opus 4.8、Opus 4.7 | low、medium、high、xhigh、max |
| Claude Code | Opus 4.6、Sonnet 4.6 | low、medium、high、max |
| Codex | `gpt-6.2-sol`、`gpt-6.2-astra`、`gpt-6-astra`、`gpt-6.1-sol`、`gpt-6.1-terra`、`gpt-6-sol`、`gpt-5.6-sol`、`gpt-5.6-terra` | low、medium、high、xhigh、max、ultra |
| Codex | `gpt-6-luna`、`gpt-5.6-luna` | low、medium、high、xhigh、max |
| Codex | `gpt-5.5` | low、medium、high、xhigh |
| agy | Gemini 4 Neon、Gemini 4 Hydrogen | low、medium、high、xhigh |
| agy | Gemini 4 Carbon、Gemini 4 Argon、Gemini 3.8 Flash、Claude Opus 5.5、Claude Sonnet 5.5 | low、medium、high |
| agy | GPT-OSS 120B | medium |
| agy | Orchestrator（Neon、Carbon、Argon） | 輸出只列模型 ID，未標示可調等級 |

同一份 adapter 查詢結果供使用者列出選項與 `start` 驗證使用。建議 CLI 提供 `dry-worker models --backend <backend>`，列出原生 ID、各模型的 effort、來源、CLI 版本與查詢時間。Pi、OpenCode 接入時也由各自的 adapter 提供這份資料。

- **Claude Code** 可從官方 Agent SDK 的 `ModelInfo` 取得 alias 解析後的 `resolvedModel` 與選填的 `supportedEffortLevels`。PoC 需確認 CLI adapter 在相同登入與 dry 設定下可取得哪些欄位。CLI 遇到不支援的 effort 可能自行降級，例如 Opus 4.6 的 `xhigh` 會降到 `high`。對明確指定的 effort，adapter 應在派工前確認能按指定值執行，無法確認時回報 `effort_unverified`。[模型設定](https://code.claude.com/docs/en/model-config) · [ModelInfo](https://code.claude.com/docs/en/agent-sdk/typescript#modelinfo)
- **Codex** 優先讀取當前 provider 的模型目錄與逐模型的 `supported_reasoning_levels`。內建目錄可離線測試解析邏輯；帳號能否使用該模型仍以實際 provider 回應為準。
- **agy** 以 `agy models` 列出的原生 ID 為準。它可將等級編進 ID，例如 `gemini-4-neon-xhigh`。如果任務同時指定了帶等級的 ID 與相衝突的 `effort`，啟動前回報兩者的值。沒有標示等級的 ID 應保留「未知」，供使用者只指定模型。[CLI 參考](https://antigravity.google/docs/cli/reference)

只有當前 harness 有足夠資訊確認組合無效時，才回報 `unsupported_effort` 並列出該模型可用值。查詢失敗或舊快照缺少某個 ID 時，標示能力未知，保留供應商回報新模型或自訂模型可用性的機會。若 CLI 可能靜默降級而使用者明訂 effort，依上面的 `effort_unverified` 規則處理。

CLI 以非零退出碼和 stderr 回報設定錯誤，Python 與 MCP 提供相同的錯誤欄位。MCP 已回傳 task ID 時，由 `get` 回傳錯誤。訊息應指出 backend、欄位、收到的值、原因和修正方式。例如：

```json
{
  "code": "unsupported_effort",
  "backend": "claude",
  "model": "claude-opus-4-6",
  "field": "effort",
  "value": "xhigh",
  "supported": ["low", "medium", "high", "max"],
  "message": "claude-opus-4-6 不支援 xhigh。請從此模型可用的等級選擇，或清除任務與 backends.claude 的 effort 設定以使用模型預設值。"
}
```

若能取得該模型支援的等級，一併列在錯誤中。未知 backend、缺少 model、模型不存在與帳號無權使用模型，應依實際可判定的原因回報。

### Result 欄位

| 欄位 | 說明 |
| --- | --- |
| `task_id`、`round`、`status` | 任務識別、第幾輪、目前狀態 |
| `branch` | Worker 的本機任務分支 |
| `base_commit`、`review_commit` | 任務起點與本輪候選 commit 的完整 SHA。Main agent 用這兩個 SHA 查看完整 diff |
| `changed_files`、`diff_stat` | Runner 比對上述兩個 SHA 所得的檔案清單與變更統計 |
| `checks` | 本輪 `review_commit` 上的任務需求測試與 repo 回歸測試結果，含實際執行的測試入口、完成狀態、退出碼（若有）與輸出 |
| `replies` | `revise` 時 worker 對每則 comment 的回覆 |
| `summary` | 只寫 worker 判斷沒完成或不確定的地方 |
| `tokens_in`、`tokens_out`、`duration_s` | 用來量測 dry mode 的效果 |
| `model`、`effort` | 本次任務採用的模型與 reasoning 設定，方便 review 與量測時核對 |
| `log_path`、`error` | 完整 log 的位置與結構化錯誤，包含可供程式判斷的 `code` 和可供使用者處理的 `message` |

## Review 與 Reply 格式

Review 和 reply 用同一組 schema，透過 MCP 工具參數或 CLI 的 stdin 傳 JSON，不寫檔。Runner 把 review 轉成 markdown 給 worker 看，再用各家原生的結構化輸出取回 reply。

### Review（main agent 填）

```json
{
  "round": 1,
  "review_commit": "4b1d9c3f80ac7216e5d023b4c7023e9d2a60f781",
  "verdict": "changes_requested",
  "summary": "整體結構符合 LLD，有兩處需要修正",
  "comments": [
    {
      "id": "c1",
      "severity": "must_fix",
      "location": { "file": "src/auth/jwt.py", "line_start": 42, "line_end": 48 },
      "body": "refresh token 沒有檢查是否已撤銷",
      "ref": "LLD 3.4"
    },
    {
      "id": "c2",
      "severity": "question",
      "body": "為什麼不用現有的 TokenStore？"
    }
  ]
}
```

| 欄位 | 規則 |
| --- | --- |
| `round`、`review_commit` | 填入本次審查所依據的輪次與完整 SHA。Runner 核對兩者，避免將舊 review 套到新修改 |
| `verdict` | `changes_requested` 或 `approved`；`approved` 時 `comments` 可以是空的 |
| `id` | 跨輪固定，沒解決的 comment 沿用原本的 id |
| `severity` | `must_fix` 不解決就不能 approve；`should_fix` 應該修但可討論；`suggestion` 由 worker 決定；`question` 一定要回答 |
| `location` | 選填，針對整體的 comment 可以不填 |
| `ref` | 選填，指向 PRD 或設計文件的章節 |

### Reply（worker 回）

```json
{
  "round": 1,
  "replies": [
    { "id": "c1", "status": "fixed", "note": "加入 revoked_at 檢查" },
    { "id": "c2", "status": "answered", "note": "TokenStore 不支援 TTL，見 store.py:20" }
  ]
}
```

| status | 意思 |
| --- | --- |
| `fixed` | 已修正 |
| `declined` | 不修，`note` 必填理由。允許反駁，避免 worker 照單全收地改壞 code |
| `answered` | 回答了 `question` |
| `needs_clarification` | comment 本身不清楚，需要 main agent 說明 |

測試結果和 diff 由 runner 產生，不交給 worker 填。

### Pydantic 定義

```python
from pydantic import BaseModel
from typing import Literal

class Location(BaseModel):
    file: str
    line_start: int | None = None
    line_end: int | None = None

class Comment(BaseModel):
    id: str
    severity: Literal["must_fix", "should_fix", "suggestion", "question"]
    body: str
    location: Location | None = None
    ref: str | None = None

class Review(BaseModel):
    round: int
    review_commit: str
    verdict: Literal["changes_requested", "approved"]
    summary: str | None = None
    comments: list[Comment] = []

class Reply(BaseModel):
    id: str
    status: Literal["fixed", "declined", "answered", "needs_clarification"]
    note: str | None = None

class ReviewResponse(BaseModel):
    round: int
    replies: list[Reply]
```

MCP 工具的參數 schema 和 CLI 的 stdin 驗證都由同一組 model 產生。

## Runner 機制

Runner 是固定程序，不做判斷：它負責隔離、驗證、記錄和清理，判斷都交給 main agent。

### 本機 backend 偵測

Runner 初始化時先逐項偵測 Codex（`codex`）、Claude Code（`claude`）和 Antigravity CLI（`agy`）。「本機」指實際啟動 worker 的 runner 行程所見的環境。尤其 MCP server 可能由桌面應用程式啟動，它繼承的 `PATH` 可能和使用者的互動 shell 不同。

Runner 用自己的 `PATH` 查找已知的 CLI 執行檔，從解析出的路徑以短逾時執行 `--version`，並比對已註冊的 adapter 與其版本支援範圍。每筆結果包含 backend、執行檔路徑、可取得的版本和狀態。找不到執行檔、探測失敗或缺少相容 adapter 時，附上該項原因。各項獨立偵測，即使全部缺席也能啟動 runner 並查詢結果。偵測只查本機 CLI 與 adapter；帳號權限、model、effort 和 sandbox 依任務在啟動 worker 時驗證。

三個入口共用 runner 的清單：MCP 與 Python API 提供 `list_backends()`，CLI 提供 `dry-worker backends`。主動查詢時重新偵測，讓長時間執行的 MCP server 能看見既有 `PATH` 裡新安裝或移除的 CLI。`start` 在建立 worktree 前重新確認指定 backend；不可用時回傳 `backend_unavailable`、原因與目前可選的 backend，由呼叫端決定下一步。例如 v1 可以偵測到已安裝的 `agy`，並標示「缺少 worker adapter」，等到 v1.1 註冊相容 adapter 才列為可選。

**隔離與驗證**

- **每個任務一個 worktree**：worker 在自己的 worktree 和 branch 工作，產出就是待審的 patch，改錯也不影響主線。平行派工一律用 worktree。
- **CI gate**：runner 在候選 SHA 的乾淨 worktree 驗證任務需求測試與 repo 既有回歸套件。兩者都通過才送審；失敗時保留 checks，依剩餘修改次數退回原 session。修改後在新 SHA 上重新驗證兩者。
- **用 git 判斷修改**：
  - 用 `git status --porcelain=v1 -z -uall` 取得完整清單，新目錄不會被縮成一行，並自己解析 rename。
  - 新增與刪除檔案一併納入候選 commit，用 `git diff --stat <base_commit> <review_commit>` 產生送審統計。
  - git 指令加 `--no-optional-locks`，避免互搶 `index.lock`。
  - Worktree 從乾淨的 base 開始，不需要另外記錄執行前的狀態。
  - 未追蹤且符合 `.gitignore` 的測試產物通常留在 worktree。送審的 diff 以實際納入候選 commit 的內容為準。
- **工作區權限**：worker 可讀寫整個任務 worktree 的專案檔案。Main agent 依任務書與完整 commit diff 判斷各項改動是否合理。

**Review 迴圈**

- **一個 task 綁定一個 worker session**：`start` 從 adapter 取得原生 session ID，將 `task_id → backend、session_id、worktree、CLI 設定目錄、model、effort` 持久化後，才把結果交給 review。隔離的設定目錄與 CLI 續接對話所需的資料至少保留到任務關閉。
- **所有迭代都用同一個 ID 續接**：`revise(task_id, review)`、驗證失敗後的重試、補齊 reply 都從任務紀錄查回原 session。Runner 重啟也走同一路徑。同一 task 同時只允許一輪寫入，依 review 的輪次拒絕過期或重複的請求。
- **續接失敗就回報**：拿不到原生 ID、對話已失效或 backend 無法確認接回原對話時，回傳 `session_unavailable` 和 task ID，保留 branch 與 worktree 給 main agent 處理。禁止以最新對話或新 session 代替。
- **檢查 reply 是否齊全**：每個 `must_fix` 和 `question` 都要有回覆，缺的退回 worker 補上。
- **輪數或 context 達到上限**：保留 patch 與未解決的 review comments。首輪實作後，verify 失敗與 review 退回共用三次修改額度；第三次修改仍未完成時提供交接資料，由 main agent 指派新的 worker。原 task 維持原 session 綁定。

**安全與清理**

- **遞迴防護**：啟動 worker 時設定 `DRY_WORKER_DEPTH=1`，CLI 和 MCP 偵測到就拒絕執行。
- **Sandbox fail-closed**：backend 的 sandbox 不可用就拒絕執行，不照跑。
- **Process 清理**：用 `start_new_session` 啟動，逾時或取消時 `killpg`，先 SIGTERM，3 秒後 SIGKILL。Linux 加 `PR_SET_PDEATHSIG`；macOS 寫 pid 檔，下次啟動時清理孤兒行程。
- **Log 和狀態放在 repo 外**：放在 `~/.cache/dry-worker/`，內容包含 log，以及每個任務的 backend、session ID、worktree 和輪數。放在 repo 裡會被 git 當成 worker 的修改。
- **MCP server 的限制**：
  - 可操作的根目錄在啟動參數固定。
  - 不開放 raw flag。
  - 限制同時執行的 worker 數量。
  - stdin 讀到 EOF 時終止所有還在跑的 worker。

## 各家 adapter 要點與已知陷阱

Runner 用 backend 名稱從 registry 選取 adapter。各 adapter 隨附自己的 dry 設定，將共用的工具政策、model 與 effort 轉成該 CLI 的設定檔、參數和環境變數。啟動前按實際版本檢查有效設定，只開放「Worker 的工具範圍」列出的能力。若全域或 repo 設定會重新開啟額外能力，adapter 必須隔離這些設定，無法達成時回報原因。

共用介面涵蓋設定驗證、首次啟動、依指定 session ID 續接，以及從原生輸出取回 session ID、結果或錯誤。未來加入 Pi、OpenCode 等 harness 時，新增其 adapter、dry 設定並註冊即可。任務狀態、worktree、驗證與 review 迴圈仍由 runner 處理。

|  | Claude Code | Codex | Antigravity CLI |
| --- | --- | --- | --- |
| 非互動執行 | `claude -p --output-format json` | `codex exec --json --skip-git-repo-check -C <worktree>` | `agy -p --output-format json --disable-slash-commands` |
| dry 設定來源 | `--safe-mode`（訂閱帳號）或 `--bare`（只認 API key），加 `--settings` | `--profile dry`，或獨立的 `CODEX_HOME` | 全域 `settings.json`，沒有覆蓋層 |
| 工具範圍 | `--tools` 白名單 | 關掉各個 features | 用 deny 規則擋執行，無法移出 context |
| 關掉 MCP | safe mode 或 bare mode 不載入 | 每個 server 各寫 `enabled=false` | `agy mcp disable`（全域） |
| sandbox | settings 的 sandbox 設定 | `-s workspace-write` | `--sandbox` |
| effort | `--effort` | `model_reasoning_effort` | `--effort` |
| 接回 session | `--resume <session-id>` | `codex exec resume <id>` | `--conversation <id>` |
| 結構化回覆 | `--json-schema` | `--output-schema` | `--json-schema` |

**Codex**

- 要關的 features：plugins、apps、plugin\_discovery\_prefetch、remote\_plugin、plugin\_sharing、browser\_use、browser\_use\_external、computer\_use、image\_generation、in\_app\_browser、skill\_search、skill\_mcp\_dependency\_install、multi\_agent。
- `-c 'mcp_servers={}'` 不會關掉 MCP。table 是合併而不是取代，每個 server 都要各自關。
- 不能對不存在的 server 寫 `enabled=false`。實際碰過寫了不存在的 server 後，啟動時出現 `account/read failed ... invalid data (code -32603)`。
- 用 `-c features.<name>=false`，不用 `--disable`。舊版遇到不認得的 feature 時，`--disable` 會直接 exit 1。
- `model_reasoning_summary=none` 讓輸出更乾淨。
- Profile 格式跟版本有關：新版是獨立的 `dry.config.toml`，舊版是 `config.toml` 裡的 `[profiles.dry]`。
- 專案裡的 `.codex/config.toml` 優先於 profile，可能重新啟用 MCP。

**Claude Code**

- `--bare` 只認 `ANTHROPIC_API_KEY` 或 `apiKeyHelper`，不讀訂閱帳號的登入。用訂閱帳號時改用 `--safe-mode`。
- `--safe-mode` 原本是拿來排查設定問題的，之後行為可能調整。
- `--tools` 不影響 MCP 工具；不用 safe mode 時，要另外加 `--strict-mcp-config` 或 `--disallowedTools "mcp__*"`。

**Antigravity CLI**

- 沒有 profile，`~/.gemini/antigravity-cli/settings.json` 同時影響互動使用和 worker。
- 有人回報 `agy -p` 的回答不會輸出到 stdout，要改讀 `brain/<conv-id>/.system_generated/logs/transcript.jsonl`。
- Terminal sandbox 不可用時，Sandbox Mode 不會有效果，也不會報錯，adapter 必須主動偵測。
- 網路預設用 deny 擋掉 `read_url(*)`、`execute_url(*)`、`mcp(*)`。`read_url` 也會擋掉 sandbox 內指令的對外連線，例如 `npm install`。

## 待驗證事項

第一項會決定 CLI 路線對 Codex 當 main agent 是否可行，要最先驗證。

- [ ] Codex 當 main agent 時，從它的 shell 啟動的 worker 是否因為 sandbox 禁止連網而呼叫不到模型 API；macOS 的 sandbox 是否能層層疊加
- [ ] Codex `exec` 是否有 `--output-schema` flag
- [ ] Claude Code settings 裡 sandbox 的實際 key 名稱
- [ ] 確認各 host 的 MCP 工具呼叫時限與設定方式，驗證 `get` 可完成一次 300 秒的等待並回傳進度
- [ ] Codex profile 檔在目前版本的格式，以及寫在 profile 裡的 apps 和 plugins 停用設定是否生效
- [ ] 用獨立的 `CODEX_HOME` 或 `HOME` 隔離時，登入狀態怎麼處理
- [ ] `agy -p` 的 stdout 問題在目前版本是否還存在
- [ ] agy 的 deny 規則是否會把工具定義移出 context
- [ ] 在 Claude Code、Codex、agy 的乾淨 host session 驗證各自的 skill 安裝與派工，再檢查 worker 的有效工具清單
- [ ] 同時開兩個同 backend 的任務，重啟 runner 後分別送出 review，驗證各自續接原對話；移除其中一個 session 後確認只對該任務回報錯誤
- [ ] 對每個 adapter 測試有效模型、無效模型、不相容的 effort，以及供應商在啟動時才拒絕設定的情況
- [ ] 以全部缺席、僅有一個可選、CLI 已安裝但缺 adapter、版本探測逾時等環境驗證 backend 清單；在偵測後移除指定 CLI，確認派工回報原因且沒有建立 worktree

## 實作路線圖

PoC 與 v1 的實作任務依[系統設計的 vertical slices](./System-Design.md#vertical-slices-與驗收)推進。

1. **PoC**：用 Codex 當 main agent，分別透過 shell 和 MCP 呼叫一個 Claude Code worker，驗證 sandbox 疊加和網路限制。
2. **v1**：
   - runner
   - Claude Code 和 Codex 兩個 adapter
   - CLI
   - MCP server（list_backends、start、get、revise、close；cancel 的公開契約待定）
   - 派工 skill 與 Claude Code、Codex、agy 三個 main-agent host 的安裝方式和驗收步驟
3. **量測**：同一組任務分別用完整模式和 dry 模式跑，記錄成功率、review 輪數、token、工具呼叫次數，以及跟任務無關的動作次數。
4. **v1.1**：加入 Antigravity CLI 的 adapter。

## 參考資料

- [Dry-mode Codex workers 實測與設定（t3code issue #518）](https://github.com/tannerpolley/t3code/issues/518)
- [Maestro：預設以 dry mode 執行 Codex subagent（PR #32）](https://github.com/yigitokar/maestro/pull/32)
- [Codex Configuration Reference](https://developers.openai.com/codex/config-reference)
- [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference)
- [Antigravity CLI reference](https://www.antigravity.google/docs/cli/reference)
- [Antigravity agent settings](https://antigravity.google/docs/agent-settings.md)
- [antigravity-intern：agy -p 輸出問題的說明](https://pypi.org/project/antigravity-intern/)
