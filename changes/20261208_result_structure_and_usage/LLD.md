# LLD：結果結構分組與各 adapter 的 usage 處理

| 文件 | 回答的問題 |
| --- | --- |
| [README.md](README.md) | 為什麼要改、user 定了什麼、取證的數字 |
| [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) | 結果長什麼樣子、統一欄位的定義、不採用的方案 |
| 這份文件 | 怎麼做：型別、函式的介面、規則、邊界情況、測試 |

這份文件不含程式碼。實作依這裡的型別、介面與規則撰寫，測試依[第 16 節](#16-實作指引)的案例撰寫。

章節採用一般 LLD 文件的順序。不適用的章節保留標題，並說明原因。

## 1. 簡介

### 1.1 目的

定義結果的新結構與統一的 usage 欄位在程式裡怎麼實現，讓實作的人不需要再做設計上的決定。

### 1.2 範圍

| 在範圍內 | 不在範圍內 |
| --- | --- |
| `core` 的型別、轉換與 usage 的共用工具 | 派工、權限、錯誤與警告的判斷 |
| 三個 adapter 各自的 usage 對照 | 各 adapter 取 model、session、警告的方式 |
| CLI 與 MCP 輸出結果的地方 | CLI 的參數與 MCP 的工具定義 |
| 讀結果欄位的測試、skill 的 reference、根目錄的 README、`docs/` | 遮蔽規則的涵蓋範圍（[另一個 request](../20261208_secret_redaction_handler/README.md)） |
| 版本 0.6.0 | 時限的預設值 |

### 1.3 問題

工作紀錄 `TaskResult` 直接被序列化成結果，所以結果的 22 個欄位都在最上層。讀的人分不出一個欄位是「要求了什麼」還是「實際發生了什麼」；`usage` 的內容三家都不同。完整的說明見 [README 的目前的行為](README.md#目前的行為)。

### 1.4 功能需求

來源欄的「定案」與「變更」是 [README](README.md) 的「定案」與「對外行為變更」的編號。

| 編號 | 需求 | 來源 |
| --- | --- | --- |
| FR-1 | 結果分成最上層、`request`、`metadata` 三層 | 定案 4；變更 3、6 |
| FR-2 | `response` 與 `structured_response` 合併成 `response`。有錯誤，或沒有完整、格式正確的回覆時，`response` 是 `null` | 定案 7；變更 1、2 |
| FR-3 | 失敗那一輪的原文放在 `error.raw_output`。原文是空的，或和 `error.detail` 相同時是 `null` | 定案 7；變更 2 |
| FR-4 | `model` 拆成 `request.model`（要求的）與 `metadata.model`（harness 回報的） | 定案 4；變更 5 |
| FR-5 | 移除最上層的 `web`；同一項資訊在 `request.permissions.web` | 定案 8；變更 4 |
| FR-6 | `metadata.usage` 是統一欄位，分 `round` 與 `session` | 定案 3、4、5；變更 7 |
| FR-7 | 每個 adapter 把自己的原生 usage 對照成統一欄位 | 定案 1、5 |
| FR-8 | CLI 不加 `--json` 時，stdout 印 `response.answer`；失敗那一輪的原文印到 stderr | 定案 7；變更 8 |
| FR-9 | skill 的 reference、根目錄的 README 與 `docs/` 依新結構改寫；版本升到 0.6.0 | [README 的範圍](README.md#範圍) |

### 1.5 非功能需求

| 編號 | 需求 | 怎麼量 |
| --- | --- | --- |
| NFR-1 | CLI 與 MCP 對同一筆工作紀錄輸出相同的結果 | 轉換只有一處；兩個介面各只有一處呼叫它。比對同一筆工作紀錄；分別派工時 host、耗時等可不同 |
| NFR-2 | usage 的數字只來自 harness（定案 2） | usage 的處理不讀寫檔案、不啟動程序、不讀前一輪的結果：新增的 I/O 是 0 |
| NFR-3 | 算不出來的數字不出現 | 對照需要的原生欄位缺少或不是整數時，該範圍是 `null`；沒有任何一處補 0 |
| NFR-4 | 不降低現有的遮蔽 | `error.raw_output` 有值時和現在失敗時 `response` 的文字逐字相同 |
| NFR-5 | 結果不因 usage 變大 | 實測的 Claude 結果（第 3 輪）：原生 usage 佔 1,127 個字元，統一欄位佔 193 個字元 |
| NFR-6 | 每個 TASK 完成後，完整的測試與 pre-commit 都通過 | `uv run pytest -q`、`pre-commit run --all-files` |

## 2. 架構概觀

資料只往一個方向走：harness 的輸出由 adapter 解析，runner 寫進工作紀錄，輸出時轉換成結果。

```mermaid
flowchart LR
    harness["原生 harness 的輸出"]
    subgraph adapter["adapters/backend"]
        output["output.py"]
        usagemod["usage.py（新）"]
    end
    subgraph core["core"]
        helpers["usage.py（新）"]
        schemas["schemas.py"]
        runner["runner.py"]
    end
    subgraph interfaces["interfaces"]
        cli["cli.py"]
        mcp["mcp_server.py"]
    end
    main["main agent"]

    harness --> output
    output -- "原生 usage" --> usagemod
    usagemod -- "使用共用工具" --> helpers
    helpers -- "建立" --> schemas
    output -- "WorkerResult" --> runner
    runner -- "填寫工作紀錄" --> schemas
    schemas -- "轉換成結果" --> cli
    schemas -- "轉換成結果" --> mcp
    cli --> main
    mcp --> main
```

| 模組 | 職責 | 這次的變動 |
| --- | --- | --- |
| `adapters/<backend>/output.py` | 解析原生輸出，組成 `WorkerResult` | usage 改由同一個 adapter 的 `usage.py` 處理 |
| `adapters/<backend>/usage.py` | 把這一家的原生 usage 對照成統一欄位 | 新增，三個 adapter 各一個 |
| `core/usage.py` | 各 adapter 共用的工具：加總原生計數、組成一個範圍 | 新增 |
| `core/schemas.py` | 請求、工作紀錄、結果的型別 | 新增 usage 與結果的型別；工作紀錄多一個欄位與一個轉換的方法 |
| `core/adapter.py` | adapter 與 runner 之間的型別 | `WorkerResult.usage` 換型別 |
| `core/runner.py` | 執行一輪，填寫工作紀錄 | harness 回報的 model 寫到新的欄位 |
| `interfaces/cli.py`、`interfaces/mcp_server.py` | 把結果交給 main agent | 輸出轉換後的結果 |

依賴的方向不變：`adapters` 與 `interfaces` 依賴 `core`，`core` 不依賴兩者。原生 usage 的對照規則由 adapter 持有。

## 3. 類別與物件設計

### 3.1 類別圖

```mermaid
classDiagram
    class TaskResult {
        +Status status
        +str backend
        +str model
        +str reported_model
        +Usage usage
        +str response
        +WorkerResponse structured_response
        +Diagnostic error
        +result() RoundResult
    }
    class RoundResult {
        +Status status
        +WorkerResponse response
        +RoundError error
        +list warnings
        +BrowserTestResult browser_test
        +str backend
        +str session_id
        +str workspace
        +RoundRequest request
        +RoundMetadata metadata
    }
    class RoundRequest {
        +str model
        +str effort
        +int timeout_s
        +dict permissions
    }
    class RoundMetadata {
        +str host
        +str executable
        +str version
        +str config_dir
        +str model
        +float elapsed_s
        +int exit_code
        +int exit_signal
        +Usage usage
    }
    class Diagnostic
    class RoundError {
        +str raw_output
    }
    class Usage {
        +UsageCounts round
        +UsageCounts session
    }
    class UsageCounts {
        +int input_tokens
        +int cached_input_tokens
        +int output_tokens
        +float cost_usd
    }
    class WorkerResult {
        +Usage usage
    }

    Diagnostic <|-- RoundError
    TaskResult ..> RoundResult : 轉換
    RoundResult *-- RoundRequest
    RoundResult *-- RoundMetadata
    RoundResult *-- RoundError
    RoundMetadata *-- Usage
    Usage *-- UsageCounts
    TaskResult o-- Usage
    WorkerResult o-- Usage
```

圖裡的 `TaskResult` 只列和這次有關的欄位。可以是 `null` 的欄位見下面各表。

### 3.2 統一的 usage 型別

位置：`core/schemas.py`，定義在 `TaskResult` 之前。兩個都是 pydantic 的 `BaseModel`。

`UsageCounts`：一個範圍的用量。欄位的意思三家相同，定義見[系統設計](SYSTEM_DESIGN.md#欄位的定義)。

| 欄位 | 型別 | 預設 | 說明 |
| --- | --- | --- | --- |
| `input_tokens` | `int` | 必填 | 全部輸入，包含從快取讀取的與寫入快取的 |
| `cached_input_tokens` | `int` | 必填 | `input_tokens` 之中從快取讀取的部分 |
| `output_tokens` | `int` | 必填 | 全部輸出，包含推理 |
| `cost_usd` | `float \| None` | `None` | harness 回報的金額。是 `None` 時，序列化後沒有這個鍵 |

`cost_usd` 省略鍵的方式和 `TaskResult.browser_test` 現在的做法相同（欄位的 `exclude_if`）。

`Usage`：一輪的用量，依範圍分開。

| 欄位 | 型別 | 預設 | 說明 |
| --- | --- | --- | --- |
| `round` | `UsageCounts \| None` | `None` | 這一輪。harness 沒有提供時是 `None`，序列化成 `null` |
| `session` | `UsageCounts \| None` | `None` | session 累計。harness 沒有提供時是 `None`，序列化成 `null` |

兩個範圍都沒有時，不建立 `Usage`：整個 usage 是 `None`。

### 3.3 結果的型別

位置：`core/schemas.py`，定義在 `TaskResult` 之前。欄位的順序就是輸出時鍵的順序。

`RoundResult`：main agent 收到的結果。

| 欄位 | 型別 | 來自工作紀錄的 |
| --- | --- | --- |
| `status` | `Status` | `status` |
| `response` | `WorkerResponse \| None` | `structured_response`；有錯誤時是 `None`（[4.5](#45-工作紀錄轉成結果)） |
| `error` | `RoundError \| None` | `error`，加上 `raw_output` |
| `warnings` | `list[Diagnostic]` | `warnings` |
| `browser_test` | `BrowserTestResult \| None`，是 `None` 時沒有這個鍵 | `browser_test` |
| `backend` | `str` | `backend` |
| `session_id` | `str \| None` | `session_id` |
| `workspace` | `str \| None` | `workspace` |
| `request` | `RoundRequest` | 見下表 |
| `metadata` | `RoundMetadata` | 見下表 |

`RoundRequest`：Drydock 向 harness 要求了什麼。

| 欄位 | 型別 | 來自工作紀錄的 |
| --- | --- | --- |
| `model` | `str \| None` | `model` |
| `effort` | `str` | `effort` |
| `timeout_s` | `int` | `timeout_s` |
| `permissions` | `dict \| None` | `permissions` |

`RoundMetadata`：這一輪實際的執行情況。

| 欄位 | 型別 | 來自工作紀錄的 |
| --- | --- | --- |
| `host` | `str` | `host` |
| `executable` | `str` | `executable` |
| `version` | `str \| None` | `version` |
| `config_dir` | `str \| None` | `config_dir` |
| `model` | `str \| None` | `reported_model` |
| `elapsed_s` | `float \| None` | `elapsed_s` |
| `exit_code` | `int \| None` | `exit_code` |
| `exit_signal` | `int \| None` | `exit_signal` |
| `usage` | `Usage \| None` | `usage` |

`RoundError`：繼承 `Diagnostic`，多一個欄位。

| 欄位 | 型別 | 預設 | 說明 |
| --- | --- | --- | --- |
| `raw_output` | `str \| None` | `None` | 失敗那一輪的原文（[4.6](#46-raw_output-的判斷)） |

`warnings` 的型別仍是 `Diagnostic`，所以警告沒有 `raw_output` 這個鍵。

### 3.4 工作紀錄的變動

`TaskResult`（`core/schemas.py`）維持攤平。既有的欄位名稱、型別與預設都不變，除了下面三項：

| 項目 | 變動 |
| --- | --- |
| `usage` | 型別從 `dict \| None` 改成 `Usage \| None` |
| `reported_model` | 新欄位，`str \| None`，預設 `None`：harness 回報的 model |
| `result()` | 新方法，沒有參數，回傳 `RoundResult`（[4.5](#45-工作紀錄轉成結果)） |

`web`、`response`、`structured_response` 留在工作紀錄：adapter 準備指令時讀 `web`，runner 在執行期間寫另外兩個。它們只是不再原樣輸出。

`WorkerResult`（`core/adapter.py`，dataclass）：`usage` 的型別從 `dict | None` 改成 `Usage | None`。

### 3.5 函式

| 位置 | 介面 | 回傳 |
| --- | --- | --- |
| `core/usage.py` | `total(source: object, *keys: str)` | `int \| None`：這些原生計數的和 |
| `core/usage.py` | `counts(input_tokens, cached_input_tokens, output_tokens, cost_usd=None)`，前三個是 `int \| None`，最後一個是 `float \| None` | `UsageCounts \| None`：一個範圍 |
| `core/usage.py` | `usage(*, round=None, session=None)`，兩個都是 `UsageCounts \| None`，只能用關鍵字傳入 | `Usage \| None` |
| `adapters/claude/usage.py` | `native_usage(data: dict)`，`data` 是 Claude 的原生結果物件 | `Usage \| None` |
| `adapters/codex/usage.py` | `native_usage(native: object)`，`native` 是 `turn.completed` 事件的 `usage` | `Usage \| None` |
| `adapters/agy/usage.py` | `native_usage(native: object)`，`native` 是原生 `result` 的 `usage` | `Usage \| None` |

三個 adapter 的函式同名，因為它們做的是同一件事；各自的參數是該 adapter 手上已經有的東西。

## 4. 資料結構與演算法

### 4.1 資料結構的選擇

| 選擇 | 理由 |
| --- | --- |
| usage 用有型別的模型，不用 `dict` | 現在的 `dict` 讓三家放進不同的內容。有型別之後，對照寫錯會在建立物件時失敗，不會流到結果 |
| 範圍當鍵（`round`、`session`） | 數字本身就帶著「單輪」或「累計」的意思，不需要另外的旗標 |
| 範圍缺少時是 `null`，金額缺少時沒有鍵 | 兩個範圍是固定的結構，`null` 讓讀的人知道「這一家沒有提供」。金額只有一家有，放 `null` 會讓每一筆 Codex 與 agy 的結果多一個沒有意思的鍵 |
| 結果是獨立的型別，不是工作紀錄的別名 | 結果的形狀寫在型別裡，可以直接測試 |

### 4.2 加總原生計數

`total(source, *keys)`：

1. `source` 不是 `dict`：回傳 `None`。
2. 依序取每個鍵的值。值不是整數，或是布林值：回傳 `None`。
3. 回傳所有值的和。

布林值要另外排除，因為在 Python 裡 `True` 也是整數。鍵不存在時取到的是 `None`，由第 2 步處理。

### 4.3 組成一個範圍

`counts(...)`：三個 token 數有任何一個是 `None`，回傳 `None`；否則建立 `UsageCounts`。它不把 `None` 當成 0。

`usage(round, session)`：兩個都是 `None` 時回傳 `None`；否則建立 `Usage`。

### 4.4 各家的對照

每個統一欄位是一次 `total` 的結果：

| 範圍 | `input_tokens` | `cached_input_tokens` | `output_tokens` | `cost_usd` |
| --- | --- | --- | --- | --- |
| Claude 的 `round`，來源是原生的 `usage` | `input_tokens` + `cache_creation_input_tokens` + `cache_read_input_tokens` | `cache_read_input_tokens` | `output_tokens` | 沒有 |
| Claude 的 `session`，來源是原生的 `modelUsage` | 每個 model 的 `inputTokens` + `cacheCreationInputTokens` + `cacheReadInputTokens`，再相加 | 每個 model 的 `cacheReadInputTokens` 相加 | 每個 model 的 `outputTokens` 相加 | 原生的 `total_cost_usd` |
| Codex 的 `session` | `input_tokens` | `cached_input_tokens` | `output_tokens` | 沒有 |
| agy 的 `session` | `input_tokens` + `cache_read_tokens` | `cache_read_tokens` | `output_tokens` | 沒有 |

Codex 與 agy 不填 `round`。

Claude 的 `session` 的步驟：

1. `modelUsage` 不是 `dict`，或是空的：`session` 是 `None`。
2. 對每個 model 用 `counts` 組成一個範圍。任何一個 model 組不出來：整個 `session` 是 `None`。
3. 把各 model 的三個數字分別相加。
4. `total_cost_usd` 是數字且不是布林值，並能轉為有限的 `float` 時，以該值作為 `cost_usd`；否則沒有金額。
5. 用相加的結果與金額組成 `session`。

第 2 步不採用「略過組不出來的 model」：那樣得到的是少算的累計值，而結果裡看不出來少算。

`output.py` 的變動：

| Adapter | 現在 | 改成 |
| --- | --- | --- |
| Claude（`parse_result`） | 把原生的 `usage`、`modelUsage`、`total_cost_usd` 包成一個 `dict` | 呼叫 `native_usage(data)`。從 `modelUsage` 取 model 名稱的方式不變，改成直接讀原生結果的 `modelUsage` |
| Codex（`parse_jsonl_result`） | `turn.completed` 的 `usage` 是 `dict` 時原樣保留 | 每個 `turn.completed` 都呼叫 `native_usage(event.get("usage"))` |
| agy（`parse_stream_result`） | 原生 `result.usage` 是 `dict` 時原樣保留 | 呼叫 `native_usage(result.get("usage"))` |

### 4.5 工作紀錄轉成結果

`TaskResult.result()`：

1. 工作紀錄有 `error` 時，建立 `RoundError`：複製 `error` 的所有欄位，並依 [4.6](#46-raw_output-的判斷)決定 `raw_output`。沒有 `error` 時，結果的 `error` 是 `None`。
2. `response`：結果的 `error` 是 `None` 時，取工作紀錄的 `structured_response`；否則是 `None`。
3. `status`、`warnings`、`browser_test`、`backend`、`session_id`、`workspace` 原樣複製。
4. 依 [3.3](#33-結果的型別)的對照建立 `RoundRequest` 與 `RoundMetadata`。

這個方法不修改工作紀錄，對同一筆工作紀錄呼叫幾次都得到相同的結果。

runner 在有錯誤時已經把 `structured_response` 清掉。第 2 步仍然自己判斷一次，讓「有錯誤時 `response` 是 `null`」這條規則不依賴 runner 的那一段。

### 4.6 `raw_output` 的判斷

輸入是工作紀錄的 `response`（文字）與 `error.detail`：

1. 把 `response` 去掉頭尾的空白；`response` 是 `None` 時當成空字串。
2. 結果是空的：`raw_output` 是 `None`。
3. 結果和去掉頭尾空白的 `error.detail` 相同：`raw_output` 是 `None`。`error.detail` 是 `None` 時當成空字串。
4. 其他情況：`raw_output` 是工作紀錄的 `response`，不去空白，不截斷。

第 3 步處理的是「harness 輸出的就是錯誤訊息本身」：同一段文字已經在 `error.detail`，不放第二份。

### 4.7 複雜度

- `total`、`counts`：欄位的數量固定，時間與空間都和輸入的大小無關。
- Claude 的 `session`：和 `modelUsage` 裡的 model 數量成正比。一輪通常只有一個 model。
- `raw_output` 的比較：和那一輪輸出的長度成正比，每次轉換失敗的工作紀錄時做一次。

## 5. 設計模式

| 模式 | 用在哪裡 | 解決的問題 | 代價 |
| --- | --- | --- | --- |
| Adapter | 每個 `adapters/<backend>/usage.py` 把一家的原生 usage 轉成統一的 `Usage` | 三家的欄位名稱與「輸入」的定義都不同。`core` 與 main agent 只看到一種形狀 | 多三個小模組。對照寫錯時從結果看不出來，要靠測試 |
| 內部模型與對外模型分開 | `TaskResult` 是工作紀錄，`RoundResult` 是對外的結果 | 現在兩者是同一個型別，所以內部怎麼存，對外就怎麼長 | 欄位的對照要寫一次，並由測試固定 |
| 單一轉換點 | `TaskResult.result()` 是唯一把工作紀錄變成結果的地方 | 兩個介面各自序列化時，結果可能不同 | 沒有 |

沒有使用的模式：

- 不為三個 `native_usage` 定義共同的基底類別或 `Protocol`。它們是三個獨立的函式，各自被自己的 `output.py` 呼叫，沒有一處需要把它們當成同一種東西來替換。
- 不做註冊表。新增 backend 時，在它自己的 `output.py` 呼叫自己的函式即可。

## 6. 模組互動與介面

Drydock 沒有 HTTP API。對外的介面是 CLI 的輸出與 MCP 工具的回傳值，兩者的結構相同。

### 6.1 模組之間的介面

| 呼叫的一方 | 被呼叫的一方 | 傳入 | 回傳 |
| --- | --- | --- | --- |
| `adapters/<backend>/output.py` | 同一個 adapter 的 `usage.native_usage` | 原生的 usage（Claude 是整個原生結果） | `Usage \| None` |
| `adapters/<backend>/usage.py` | `core/usage.py` 的 `total`、`counts`、`usage` | 原生的物件與鍵的名稱 | 整數、`UsageCounts`、`Usage`，或 `None` |
| `core/runner.py` 的 `_collect_native` | adapter 的 `parse` | 原生輸出 | `WorkerResult`，其中 `usage` 是 `Usage \| None`、`model` 是 harness 回報的 model |
| `interfaces/cli.py` 的 `_result` | `TaskResult.result()` | 無 | `RoundResult` |
| `interfaces/mcp_server.py` 的 `run_round` | `TaskResult.result()` | 無 | `RoundResult` |

`_collect_native` 的變動只有一處：現在它用 harness 回報的 model 覆蓋工作紀錄的 `model`；改成寫進 `reported_model`，`model` 保持請求或預設的值。

### 6.2 結果的規格

序列化成 JSON 之後的形狀。範例見[系統設計](SYSTEM_DESIGN.md#結果的新結構)。

| 路徑 | JSON 的型別 | 可以是 `null` | 說明 |
| --- | --- | --- | --- |
| `status` | 字串 | 否 | 不變 |
| `response` | 物件 | 是 | `answer`（字串）與 `artifacts`（字串陣列） |
| `error` | 物件 | 是 | `Diagnostic` 既有的鍵，加上 `raw_output` |
| `error.raw_output` | 字串 | 是 | 鍵一定存在 |
| `warnings` | 陣列 | 否 | 每一筆是 `Diagnostic`，沒有 `raw_output` |
| `browser_test` | 物件 | 沒有瀏覽器測試時，沒有這個鍵 | 不變 |
| `backend` | 字串 | 否 | 不變 |
| `session_id`、`workspace` | 字串 | 是 | 不變 |
| `request.model` | 字串 | 是 | 要求的 model |
| `request.effort` | 字串 | 否 | |
| `request.timeout_s` | 整數 | 否 | |
| `request.permissions` | 物件 | 是 | 設定完成時包含 `web`；設定前失敗時整個物件是 `null` |
| `metadata.host`、`metadata.executable` | 字串 | 否 | |
| `metadata.version`、`metadata.config_dir`、`metadata.model` | 字串 | 是 | |
| `metadata.elapsed_s` | 數字 | 是 | |
| `metadata.exit_code`、`metadata.exit_signal` | 整數 | 是 | |
| `metadata.usage` | 物件 | 是 | 兩個範圍都沒有時是 `null` |
| `metadata.usage.round`、`metadata.usage.session` | 物件 | 是 | 兩個鍵一定存在 |
| 範圍裡的 `input_tokens`、`cached_input_tokens`、`output_tokens` | 整數 | 否 | |
| 範圍裡的 `cost_usd` | 數字 | harness 沒有回報時，沒有這個鍵 | |

最上層不再有的鍵：`structured_response`、`web`、`model`、`effort`、`timeout_s`、`permissions`、`host`、`executable`、`version`、`config_dir`、`elapsed_s`、`exit_code`、`exit_signal`、`usage`。

### 6.3 CLI

`_result` 先把工作紀錄轉成結果，之後只讀結果。

| 模式 | stdout | stderr |
| --- | --- | --- |
| `--json` | 結果的 JSON | 錯誤與警告的訊息，和現在相同 |
| 純文字，`response` 有值 | `response.answer`，結尾沒有換行時補一個 | 警告的訊息 |
| 純文字，`response` 是 `null` | `status` 的值 | 錯誤的訊息；`error.raw_output` 有值時，接著印原文，結尾沒有換行時補一個；再來是警告 |

不變的部分：

- 結束碼：`status` 是 `completed` 時為 0，否則為 1。
- 瀏覽器測試的那一行文字。
- 請求在執行前就被拒絕時的輸出（`{"error": …}`）。那不是一輪的結果，不經過轉換。

純文字模式下，成功時印出的文字和現在逐字相同。改變的是失敗時：現在原文印在 stdout，改完後 stdout 是 `status`，原文在 stderr（FR-8）。這樣把 stdout 當成答案讀的程式，不會在失敗時讀到不是答案的文字。

### 6.4 MCP

`run_round` 回傳 `result.result()` 序列化後的物件。`start` 工具的說明文字有一句提到 `structured_response`，改成說明完成的結果有格式驗證過的 `response`，內含答案與 artifacts。

不變的部分：請求驗證失敗與 `WorkerError` 的回傳（`{"error": …}`）、取消、背景任務。

### 6.5 一輪的流程

```mermaid
sequenceDiagram
    participant M as main agent
    participant I as CLI 或 MCP
    participant R as Runner
    participant O as adapter 的 output.py
    participant U as adapter 的 usage.py
    participant T as TaskResult

    M->>I: start 或 resume
    I->>R: run(request)
    R->>T: 建立工作紀錄，model 是請求或預設的值
    R->>O: parse(原生輸出)
    O->>U: native_usage(原生 usage)
    U-->>O: Usage 或 None
    O-->>R: WorkerResult
    R->>T: 寫入 usage、reported_model、response、error
    R->>T: 有錯誤時遮蔽 response 與 detail
    R-->>I: TaskResult
    I->>T: result()
    T-->>I: RoundResult
    I-->>M: 結果
```

## 7. 錯誤處理與邊界情況

這次不新增錯誤代碼，也不改任何錯誤的判斷。usage 的處理不拋出例外：原生內容不符合預期時回傳 `None`。一輪的成敗不受 usage 影響。

### 7.1 usage

| 情況 | 結果 |
| --- | --- |
| harness 沒有回報 usage | `metadata.usage` 是 `null` |
| 原生 usage 不是物件（字串、陣列、`null`） | 該範圍是 `null` |
| 對照需要的鍵缺一個 | 該範圍是 `null` |
| 必要的 token 計數是字串、浮點數或布林值 | 該範圍是 `null` |
| 原生計數是 0 | 0 是有效的數字，照常輸出 |
| Claude 只有 `usage`，沒有 `modelUsage` | 只有 `round`，`session` 是 `null` |
| Claude 只有 `modelUsage`，沒有 `usage` | 只有 `session`，`round` 是 `null` |
| Claude 的 `modelUsage` 是空的，但有 `total_cost_usd` | `session` 是 `null`：沒有 token 數時，不單獨輸出金額 |
| Claude 的 `modelUsage` 有一個 model 缺鍵或不是物件 | `session` 是 `null` |
| Claude 有 `modelUsage` 但沒有 `total_cost_usd`，或它無法依 4.4 轉成有效金額 | `session` 有值，沒有 `cost_usd` 這個鍵 |
| Claude 的一輪用到多個 model | `session` 是各 model 的和。沒有實測過 |
| Codex 的輸出有多個 `turn.completed` | 取最後一個的 usage；最後一個沒有 usage 或組不出來時是 `null`，不沿用前一個的數字 |
| 失敗的一輪 | harness 有回報 usage 就照常輸出 |

### 7.2 `response` 與 `raw_output`

| 情況 | `response` | `error.raw_output` |
| --- | --- | --- |
| 成功 | `answer` 與 `artifacts` | 沒有 `error` |
| 失敗，那一輪有輸出，和 `error.detail` 不同 | `null` | 那一輪的原文 |
| 失敗，那一輪的輸出就是 `error.detail`（只差頭尾的空白） | `null` | `null` |
| 失敗，輸出只有空白 | `null` | `null` |
| 失敗，沒有輸出 | `null` | `null` |
| 失敗，`error.detail` 是 `null`，有輸出 | `null` | 那一輪的原文 |
| 回覆不符合格式（`response_schema_invalid`） | `null` | worker 回覆的原文 |
| 逾時 | `null` | 逾時前收到的文字，或 stdout 的原文；沒有時是 `null` |
| 請求在執行前就被拒絕 | 沒有結果，只有 `{"error": …}` | 不適用 |

### 7.3 `model`

| 情況 | `request.model` | `metadata.model` |
| --- | --- | --- |
| 請求指定 model，harness 回報另一個名稱 | 請求的值 | harness 回報的值 |
| 請求與預設都沒有指定 | `null` | harness 回報的值 |
| harness 沒有回報 | 請求或預設的值 | `null` |
| 這一輪在啟動 harness 之前就失敗 | 請求或預設的值 | `null` |

## 8. 並行

不適用。新增的函式都只讀傳入的參數並回傳新的物件，沒有共用的狀態、鎖或背景工作。一輪的執行方式（一個子程序、一筆工作紀錄）不變。

## 9. 資料庫 schema

不適用。Drydock 不保存用量（定案 2），這次沒有新增任何保存的資料。

## 10. 安全

失敗那一輪的原文可能含有機密，所以它的遮蔽要維持原樣。

```mermaid
flowchart LR
    raw["失敗那一輪的原文"]
    detail["error.detail 與 warnings 的 detail"]
    r1["runner：遮蔽 Authorization 標頭"]
    r2["runner：遮蔽原生的機密"]
    record["工作紀錄"]
    convert["result()"]
    out1["error.raw_output"]
    out2["error.detail、warnings"]

    raw --> r1 --> record
    detail --> r2 --> record
    record --> convert
    convert --> out1
    convert --> out2
```

| 項目 | 說明 |
| --- | --- |
| 遮蔽的位置 | 不變。runner 在一輪結束時遮蔽工作紀錄；轉換發生在那之後，所以結果裡的文字都已經遮蔽過 |
| `error.raw_output` 的內容 | 有值時和現在失敗時 `response` 的內容逐字相同（NFR-4）。這次沒有讓更多文字流到結果 |
| 涵蓋範圍的差異 | runner 對原文套用 Authorization 標頭的遮蔽，Claude 的 adapter 另外遮蔽原文裡重複出現的錯誤訊息區塊；`error.detail` 套用的規則比較多。這是現有的行為，這次不改；補強由[遮蔽機密的 request](../20261208_secret_redaction_handler/README.md)處理 |
| 純文字模式的 stderr | 失敗時原文改印到 stderr。把 stderr 收進紀錄的環境會多收到這段文字；它和現在印在 stdout 的是同一段已遮蔽的文字 |
| 原生 usage | 不再出現在結果。它只有數字與 model 名稱，沒有機密 |
| `request.permissions` | 內容不變，只是換位置 |

## 11. 效能與擴充

| 項目 | 說明 |
| --- | --- |
| 每一輪多做的事 | 一次 usage 的對照與一次轉換，都在記憶體裡完成。相對於一輪的執行時間（既有結果的中位數是 201 秒）可以忽略 |
| 結果的大小 | usage 的部分變小（NFR-5）。多了 `request` 與 `metadata` 兩層的鍵，少了重複的答案與 `web` |
| 新增一個 backend | 在它的 adapter 加一個 `usage.py`，由它的 `output.py` 呼叫。`core` 與介面不用改 |
| 新增一個統一欄位 | 改 `UsageCounts`、三個 adapter 的對照、skill 的 reference。條件是三家都算得出來，而且意思都驗證過（[系統設計](SYSTEM_DESIGN.md#欄位的定義)） |
| harness 改了 usage 的形狀 | 只影響那一家的 `usage.py` 與它的測試。對照不上時該範圍是 `null`，不會讓一輪失敗 |

## 12. 圖

| 圖 | 位置 | 說明的事 |
| --- | --- | --- |
| 元件圖 | [第 2 節](#2-架構概觀) | 模組與資料的方向 |
| 類別圖 | [3.1](#31-類別圖) | 型別與它們的關係 |
| 循序圖 | [6.5](#65-一輪的流程) | 一輪之中各模組的先後 |
| 資料流圖 | [第 10 節](#10-安全) | 失敗那一輪的文字在哪裡遮蔽、流到結果的哪裡 |

## 13. 可維護性與文件

### 13.1 要維持的慣例

- `core` 只定義統一欄位與共用工具。各家原生計數的取值與加總規則由該 adapter 的 `usage.py` 負責。
- 每個 adapter 的 `usage.py` 在模組開頭的說明裡寫明：哪些是量測的（日期、harness 的版本）、哪些是推定的、哪些沒有驗證。內容依[系統設計的已知的不確定](SYSTEM_DESIGN.md#已知的不確定)。
- 把工作紀錄變成結果的地方只有 `TaskResult.result()`。介面不直接序列化工作紀錄。
- 新增工作紀錄的欄位時，要決定它屬於結果的哪一層，並加進轉換與它的測試。沒有加進轉換的欄位不會出現在結果。

### 13.2 程式的規範

- ruff 0.15.5 與 ty 通過，沒有新增的忽略註記。
- 不新增相依套件。
- 新的型別與函式用英文的說明文字，寫它「是什麼」與規則，不寫這次修改的經過。

### 13.3 要改的文件

確切的文字在 [TASK-003](TASK-003-skill-and-docs.md)。

兩份 reference 的「Read the result」整節重寫，寫法是：

1. 先給出結果的 schema：每個鍵、它的型別、哪些可以是 `null`、哪些鍵不一定出現。
2. 再逐欄說明這個欄位告訴 main agent 什麼，依結果的分組排列：結果與回覆、session 的綁定、`request`、`metadata`、`metadata.usage`、診斷（`error` 與 `warnings`）。

main agent 讀完這一節，就知道結果裡可以取得哪些資訊。怎麼依這些資訊判斷，仍然在 `SKILL.md` 的「Evaluate the result」，這一節不重複。

schema 與欄位表在兩份 reference 各放一份，內容相同，只有連結不同。打包的 skill 檔案清單寫在程式裡（`interfaces/dispatch_skill.py`），只有 `SKILL.md` 與這兩份 reference；另開一份共用的檔案要改程式與測試，不在這次的範圍。

| 文件 | 要改的陳述 |
| --- | --- |
| skill 的 `reference/cli.md`、`reference/mcp.md` | 「Read the result」整節重寫成結果的 schema 與欄位說明。另外三處單句：web 的設定在 `request.permissions.web`；瀏覽器測試那一句的 `metadata.exit_code`（只在 `cli.md`）；怎麼從結果的形狀認出 0.6.0 之前的 runner 或 server，以及它的結果長什麼樣子 |
| skill 的 `SKILL.md` | 失敗時保留的是 `error` 帶的原文 |
| 根目錄的 `README.md`、`README.zh-TW.md` | 成功的結果在 `response` 附上答案與產物路徑 |
| `docs/Dry-Mode-Worker.md` | Codex 只回報 session 的累計用量 |
| `docs/Worker-Profiles.md` | 專用目錄在 `metadata.config_dir` |
| `docs/Developer-Manual-Testing.md` | 手動測試時核對的欄位位置 |
| `docs/System-Design.md` | 模組清單多 `core/usage.py` 與各 adapter 的 `usage.py`；連到這個 request 的系統設計 |

`docs/Historical-Verification-Notes.md` 是歷史紀錄，不改。

### 13.4 新舊版本

舊的欄位位置不保留。skill 與 CLI 分開安裝，版本可能不同，所以 reference 留一條說明 0.6.0 之前的結果長什麼樣子。main agent 不一定知道 runner 的版本，所以這一條用結果的形狀來辨認：有 `status` 但沒有 `request` 與 `metadata` 的輪次結果來自舊版。只有 `error` 的回傳是前置錯誤，不能用來辨識版本。判斷成敗與續派用的欄位（`status`、`error`、`warnings`、`backend`、`session_id`、`workspace`）新舊版本相同。

## 14. 設計理由與意見紀錄

系統層級的取捨（為什麼分三層、為什麼不保留原生內容等）見[系統設計的不採用的方案](SYSTEM_DESIGN.md#不採用的方案)。這裡記錄實作層級的決定。

### 14.1 實作層級的決定

| 決定 | 考慮過的做法 | 理由 |
| --- | --- | --- |
| 轉換是 `TaskResult` 的方法 | 放在 `interfaces` 的共用函式 | 轉換只依賴工作紀錄的欄位。放在型別旁邊，新增欄位的人會看到它；`interfaces` 的兩個模組不需要互相依賴 |
| 結果用四個明確的型別 | 用序列化時的別名或自訂的序列化函式改變形狀 | 形狀寫在型別裡，一眼可讀，也能直接測試 |
| `raw_output` 放在 `Diagnostic` 的子類別 | 直接加在 `Diagnostic` | `warnings` 也是 `Diagnostic`。加在那裡，每一筆警告都會多一個永遠是 `null` 的鍵 |
| 工作紀錄多一個 `reported_model` | 把 `model` 改名為 `requested_model` | adapter 與 profile 現在都讀 `model` 當作要求的值。只加欄位，它們不用改 |
| `total`、`counts`、`usage` 放在 `core/usage.py` | 每個 adapter 各寫一份 | 「缺少不是 0」是三家共同的規則，只寫一次。它們不含任何原生的名稱 |
| Claude 的函式收整個原生結果 | 收三個參數（`usage`、`modelUsage`、`total_cost_usd`） | 三個鍵都在同一個物件裡，取哪些鍵是對照的一部分，留在 `usage.py` |
| 有錯誤時，轉換自己把 `response` 設成 `null` | 只依賴 runner 已經清掉 `structured_response` | 這條規則是對 main agent 的承諾，放在產生結果的那一處，不依賴另一個模組的行為 |
| 純文字模式失敗時，原文印到 stderr | 不印 | 直接在終端機使用的人仍然看得到 worker 做到哪裡 |

### 14.2 意見紀錄

| 日期 | 意見 | 處理 |
| --- | --- | --- |
| 2026-12-08 | user：usage 是附帶資訊，應該放在 `metadata` | 採用。成為三層結構的起點 |
| 2026-12-08 | user：各家的資訊多寡不同，需要統一的欄位 | 採用。原本的提案是只標示範圍、保留原生內容，已放棄 |
| 2026-12-08 | 提案：成功時把文字的 `response` 設成 `null`，保留 `structured_response` | 不採用。user 決定 `response` 是 worker 的回覆，有錯誤時才是 `null`，並把兩個欄位合併成 `response` |
| 2026-12-08 | user：重複的資訊是否有必要 | 移除最上層的 `web`；成功時不再有第二份答案 |
| 2026-12-08 | user：為什麼會逾時 | 查了既有的 61 筆結果，沒有逾時的。結論寫在[系統設計](SYSTEM_DESIGN.md#什麼時候會逾時)；時限不在這次的範圍 |
| 2026-12-09 | user：LLD 不應該是 diff 的集合 | 這份文件改寫成設計文件；確切的文件文字移到 TASK-003 |
| 2026-12-09 | user：reference 應該直接給出結果的 schema，並以欄位的說明為主，讓 main agent 知道結果裡可以取得哪些資訊 | 採用。原本的做法是逐句修改既有的條列，已改成整節重寫（13.3） |

## 15. 設計原則的檢查

| 原則 | 這份設計 |
| --- | --- |
| 單一職責 | 每個 `usage.py` 只做一家的對照；`result()` 只做形狀的轉換；`output.py` 不再自己整理 usage |
| 開放封閉 | 新增 backend 不用改 `core` 與介面 |
| 依賴方向 | `adapters` 與 `interfaces` 依賴 `core` 的型別；`core` 不依賴任何一家 |
| 介面最小 | 每個 adapter 對外只多一個函式；統一欄位只有四個 |

刻意不做的事：

- 不做新舊結果並存的相容層。
- 不替 Codex 與 agy 算單輪的數字。
- 不加推理、快取寫入、各 model 的細項。
- 不為三個 `native_usage` 建立共同的抽象。

## 16. 實作指引

### 16.1 TASK 與順序

| TASK | 內容 | 完成後結果的形狀 |
| --- | --- | --- |
| [TASK-001](TASK-001-usage-schema.md) | usage 的型別、共用工具、三個 adapter 的對照 | 仍然攤平；最上層的 `usage` 變成 `round` 與 `session` |
| [TASK-002](TASK-002-result-structure.md) | 結果的型別、轉換、runner、CLI、MCP、測試的搬移 | 新的三層結構 |
| [TASK-003](TASK-003-skill-and-docs.md) | skill 的 reference 與 `docs/` | 不變 |
| [TASK-004](TASK-004-version.md) | 版本 0.6.0 | 不變 |

每個 TASK 完成後，完整的測試都要通過（NFR-6）。

### 16.2 需求的追溯

| 需求 | 設計的章節 | TASK | 測試 |
| --- | --- | --- | --- |
| FR-1 | 3.3、4.5、6.2 | TASK-002 | C-1 |
| FR-2 | 4.5、7.2 | TASK-002 | C-1、C-2、I-1 |
| FR-3 | 4.6、7.2 | TASK-002 | C-2、I-1、I-2 |
| FR-4 | 3.4、6.1、7.3 | TASK-002 | R-1 |
| FR-5 | 3.3、6.2 | TASK-002 | C-1 |
| FR-6 | 3.2、6.2 | TASK-001、TASK-002 | U-1、C-1 |
| FR-7 | 3.5、4.4 | TASK-001 | U-1 到 U-6、A-1 到 A-4 |
| FR-8 | 6.3 | TASK-002 | I-3 |
| FR-9 | 13.3 | TASK-003、TASK-004 | 既有的 skill 與發行測試 |
| NFR-1 | 4.5、6.1 | TASK-002 | 既有的 CLI 與 MCP 整合測試 |
| NFR-2、NFR-3 | 4.2、4.3、7.1 | TASK-001 | U-3、U-6、U-7、U-8 |
| NFR-4 | 第 10 節 | TASK-002 | I-1（既有的遮蔽測試） |

### 16.3 單元測試：usage

新檔案 `tests/unit/test_usage.py`。原生的物件用 2026-12-08 量到的形狀與數字，包含對照用不到的鍵（確認多餘的鍵不影響結果）。

測試用的原生資料：

| 名稱 | 內容 |
| --- | --- |
| Claude 的 `usage` | `input_tokens` 4、`cache_creation_input_tokens` 120、`cache_read_input_tokens` 7339、`output_tokens` 78，另有 `output_tokens_details` 與 `service_tier` |
| Claude 的 `modelUsage` | 一個 model：`inputTokens` 10、`outputTokens` 235、`cacheReadInputTokens` 7339、`cacheCreationInputTokens` 14687，另有 `thinkingTokens` 與 `costUSD` |
| Claude 的 `total_cost_usd` | 0.0618519 |
| Codex 的 `usage` | `input_tokens` 32736、`cached_input_tokens` 21504、`output_tokens` 88，另有 `cache_write_input_tokens` 0 與 `reasoning_output_tokens` 27 |
| agy 的 `usage` | `input_tokens` 4440、`cache_read_tokens` 16345、`output_tokens` 148，另有 `thinking_tokens` 130 與 `total_tokens` 4588 |

案例（三個數字依序是 `input_tokens`、`cached_input_tokens`、`output_tokens`）：

| 編號 | 輸入 | 預期 |
| --- | --- | --- |
| U-1 | Claude 的完整資料 | `round` 是 7463、7339、78；`session` 是 22036、7339、235，`cost_usd` 0.0618519。序列化後 `round` 沒有 `cost_usd` 這個鍵 |
| U-2 | U-1 的資料，`modelUsage` 多一個 model：`inputTokens` 1、`outputTokens` 2、`cacheReadInputTokens` 3、`cacheCreationInputTokens` 4 | `session` 是 22044、7342、237，金額不變 |
| U-3a | Claude：空的物件 | `None` |
| U-3b | Claude：`usage` 只有 `input_tokens` | `None` |
| U-3c | Claude：只有 `usage` | 只有 `round` |
| U-3d | Claude：只有 `modelUsage` | 只有 `session`，沒有金額 |
| U-3e | Claude：`modelUsage` 是空的，`total_cost_usd` 是 1.5 | `None` |
| U-3f | Claude：`modelUsage` 的 model 只有 `inputTokens` | `None` |
| U-3g | Claude：`modelUsage` 的 model 是字串 | `None` |
| U-3h | U-1 的金額換成布林值、無限大或轉成浮點數會溢位的整數 | 兩個範圍的 token 數不變，序列化後沒有 `cost_usd` |
| U-4 | Codex 的資料 | 只有 `session`：32736、21504、88 |
| U-5 | agy 的資料 | 只有 `session`：20785、16345、148 |
| U-6 | Codex 與 agy 各自收到：`None`、字串、陣列、空的物件、只有 `input_tokens` 與 `output_tokens` 的物件 | 都是 `None` |
| U-7 | `total` 加總兩個鍵，第二個的值分別是 `None`、字串 `"7"`、`7.0`、`True`、陣列 | 都是 `None`；兩個都是整數時回傳和 |
| U-8 | `counts` 的三個 token 數各有一個是 `None`；三個都是 0；`usage` 不帶參數 | 依序是 `None`、三個 0 的 `UsageCounts`、`None` |

三個 adapter 的解析測試確認 `output.py` 有把原生的 usage 交給 `native_usage`。前三個是既有的測試：測試用的原生 usage 現在只有 `input_tokens`，要補齊對照需要的鍵，並把對 usage 的斷言換成下表的預期。其他斷言都保留。

| 編號 | 檔案與既有的斷言 | 測試用的原生 usage 改成 | 預期的 `usage` |
| --- | --- | --- | --- |
| A-1 | `tests/unit/test_claude.py`：`outcome.usage["usage"]["input_tokens"] == 2` 的那個測試 | `input_tokens` 2、`cache_creation_input_tokens` 3、`cache_read_input_tokens` 5、`output_tokens` 7 | 只有 `round`：10、5、7 |
| A-2 | `tests/unit/test_codex.py`：常數 `COMPLETED` 與 `result.usage == COMPLETED["usage"]` 的那個測試 | `input_tokens` 25、`cached_input_tokens` 10、`output_tokens` 9 | 只有 `session`：25、10、9 |
| A-3 | `tests/unit/test_agy.py`：`result.usage == {"input_tokens": 100}` 的那個測試與它的輔助函式 | `input_tokens` 100、`cache_read_tokens` 20、`output_tokens` 7 | 只有 `session`：120、20、7 |
| A-4 | `tests/unit/test_codex.py`，新的測試：輸出有兩個 `turn.completed`，usage 依序是 25、10、9 與 60、40、12；再測第二個沒有 `usage` 的情況 | 不適用 | 第一種是 `session`：60、40、12；第二種是 `None` |

### 16.4 單元測試：轉換

`tests/unit/test_worker_contract.py` 與 `tests/unit/test_runner.py`。

| 編號 | 輸入 | 預期 |
| --- | --- | --- |
| C-1 | 一筆成功的工作紀錄，每個欄位都有不同的值：`model` 與 `reported_model` 不同、`web` 是真、usage 只有 `session` | `result()` 序列化後等於一個完整寫出的物件：最上層九個鍵（沒有 `browser_test`）、`request` 四個鍵、`metadata` 九個鍵；`metadata.usage.round` 是 `null`。用整個物件比對，所以多出或缺少任何鍵都會失敗 |
| C-2 | 失敗的工作紀錄，帶一筆警告。五組 `response` 與 `error.detail`：原文和 detail 不同；有原文、detail 是 `None`；原文是 detail 加換行；原文只有空白；原文是 `None` | 五組的 `response` 都是 `null`，`error` 既有的鍵不變。`raw_output` 依序是：原文、原文（保留結尾的換行）、`null`、`null`、`null`。警告沒有 `raw_output` 這個鍵 |
| C-3 | 既有的瀏覽器測試序列化測試 | 斷言改讀 `result()` 的輸出；結束碼在 `metadata.exit_code` |
| R-1 | 用 runner 跑一輪，請求指定 model，adapter 的解析結果回報另一個名稱 | 工作紀錄的 `model` 是請求的值、`reported_model` 是回報的值；結果的 `request.model` 與 `metadata.model` 分別是這兩個值 |

### 16.5 整合測試

`tests/integration/test_worker_io.py` 集中了失敗那一輪的原文與遮蔽的測試。這些斷言的意思有改變：

| 編號 | 情況 | 現在的斷言 | 改成 |
| --- | --- | --- | --- |
| I-1 | 失敗，原文和 `error.detail` 不同 | `response` 等於遮蔽後的原文 | `response` 是 `None`；`error.raw_output` 等於遮蔽後的原文 |
| I-2 | 失敗，原文就是 `error.detail` | 同上 | `response` 是 `None`；`error.raw_output` 是 `None`；保留對 `error.detail` 的比對 |
| I-3 | 失敗，純文字模式 | stdout 是原文 | stdout 是 `status` 加換行；原文出現在 stderr |

遮蔽的斷言（原文裡的機密已被取代）全部保留，只是改讀 `error.raw_output`。

### 16.6 既有測試的搬移

其餘讀結果欄位的測試只換讀取的位置。測試從 CLI 的 JSON 或 MCP 的回傳值讀結果時：

| 現在讀的 | 改成 |
| --- | --- |
| `structured_response` | `response` |
| 成功時的 `response`（文字） | `response` 的 `answer` |
| 失敗時的 `response`（原文） | `error` 的 `raw_output` |
| 失敗時 `structured_response` 是 `None` | `response` 是 `None` |
| `effort`、`timeout_s`、`permissions` | `request` 之下，鍵的名稱不變 |
| `model` | `request` 的 `model`。既有的測試比對的都是要求的值 |
| `web` | `request` 的 `permissions` 的 `web` |
| `host`、`executable`、`version`、`config_dir`、`elapsed_s`、`exit_code`、`exit_signal` | `metadata` 之下，鍵的名稱不變 |
| `usage` | `metadata` 的 `usage` |

不要改的：

- 讀工作紀錄屬性的地方（`Runner.run()` 回傳的物件）。
- `error` 之下既有的鍵。
- 瀏覽器測試每次嘗試的 `exit_code`。
- 假 harness 的輸入與輸出裡同名的鍵，以及測試用的原生資料。

要檢查的檔案分三類：

| 類別 | 檔案 | 怎麼確認 |
| --- | --- | --- |
| `pytest` 會執行的 | `tests/integration/` 的 `test_agy_worker.py`、`test_browser_contract.py`、`test_cli.py`、`test_mcp.py`、`test_recovery.py`、`test_resume.py`、`test_worker_io.py`、`test_worker_onboarding.py`、`test_worker_profiles.py` | 測試通過 |
| 需要真實 harness、平常略過的 | `tests/integration/` 的 `test_browser_host_acceptance.py`、`test_browser_native_channels.py`、`test_browser_native_policy.py`、`test_codex_native_stream.py`、`test_codex_workspace_access_native.py`、`test_worker_io_native.py` | 逐行閱讀 |
| 手動執行的驗收腳本 | `tests/integration/` 的 `codex_acceptance.py`、`codex_worker_acceptance.py`、`host_plugin_acceptance.py`、`plugin_distribution_acceptance.py`、`recovery_acceptance.py`、`session_acceptance.py` | 逐行閱讀 |

後兩類是 2026-12-09 用欄位名稱搜尋到有候選行的檔案。候選行不一定要改：其中有測試用的原生資料，也有讀工作紀錄屬性的地方。

每一個斷言都保留，不把比對改得比較寬鬆。

### 16.7 驗證

| 階段 | 做什麼 |
| --- | --- |
| 每個 TASK 完成 | `uv run pytest -q` 通過；回報變更的檔案與測試結果 |
| review | 對照這份文件的型別、規則與測試案例；`uv run pytest -q` 與 `pre-commit run --all-files` |
| 全部完成 | 依 [README 的驗收條件](README.md#驗收條件)，三個 backend 各 start 一輪，逐欄核對同輪原生 usage；Claude 與 Codex 各 resume 一輪，核對 Claude 的單輪與累計，以及 Codex 的 round 為 null |

這份設計於 2026-12-08 在 repo 之外的暫存副本實作過一次，用來確認它做得出來：

| 項目 | 結果 |
| --- | --- |
| 第 3、4、6 節的型別與規則 | ruff 0.15.5 與 ty 通過 |
| 16.3 與 16.4 的案例 | 通過；單元測試全部通過 |
| 16.5 的三種情況 | 通過；`tests/integration/test_worker_io.py` 全部通過 |
| 16.6 的搬移 | 沒有套用。套用轉換後，`tests/integration` 有 79 個案例失敗，原因都是讀取的位置 |
| 13.3 的文件文字 | TASK-003 的 18 處套用到目標檔案的複本：每一處原文各出現一次；schema 的每個鍵與順序和型別相符；skill 內的連結都對得上 |
| A-4 的兩種情況 | 行為和預期相符 |

沒有驗證的部分：需要真實 harness 的測試、手動的驗收腳本，以及 TASK-001 完成時（結果仍攤平）的整合測試。
