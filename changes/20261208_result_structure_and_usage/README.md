# Feature：結果結構分組與各 adapter 的 usage 處理

狀態：**範圍、方向與系統設計已由 user 於 2026-12-08 確認；三家取證完成；LLD 與四個 TASK 已開出，尚未實作。**

和 [`20261208_fix_codex_worker_round_issues`](../20261208_fix_codex_worker_round_issues/README.md) 在同一個 branch（`fix/codex-worker-round-issues`）處理。Codex 的修正已先 commit。

## 文件

| 文件 | 內容 |
| --- | --- |
| [SYSTEM_DESIGN.md](SYSTEM_DESIGN.md) | 結果的新結構、統一的 usage 欄位、`response` 的規則、不採用的方案 |
| [LLD.md](LLD.md) | 型別、函式的介面、規則、邊界情況與測試計畫 |
| [TASK-001](TASK-001-usage-schema.md) | usage 的 schema 與各 adapter 的處理 |
| [TASK-002](TASK-002-result-structure.md) | 結果的結構、CLI、MCP 與測試的搬移 |
| [TASK-003](TASK-003-skill-and-docs.md) | skill 的 reference、根目錄的 README 與 `docs/`，含確切的文字 |
| [TASK-004](TASK-004-version.md) | 版本升到 0.6.0 |

## 緣由

Codex 修正的過程中發現：Codex 在 `resume` 那一輪回報的 `usage` 是整個 session 的累計值（該 change 的 W-5）。那個 change 只在文件說明這件事。

追查 `usage` 放在哪裡時，發現問題比 usage 大：結果的 22 個欄位全部放在最上層，讀的人分不出一個欄位是「要求了什麼」還是「實際發生了什麼」。

## 目前的行為

### 結果是攤平的

CLI 的 stdout 與 MCP 的回傳值是同一個結構（`core/schemas.py` 的 `TaskResult`），22 個欄位都在最上層（`browser_test` 只在有瀏覽器測試時輸出）。依來源分有三種，另有兩個混合的欄位：

| 來源 | 欄位 |
| --- | --- |
| 請求的值，沒給就填 worker 的預設 | `backend`、`effort`、`web`、`timeout_s` |
| Drydock 依環境決定 | `executable`、`version`、`host`、`workspace`、`config_dir` |
| 這一輪執行產生 | `status`、`session_id`、`elapsed_s`、`exit_code`、`exit_signal`、`usage`、`response`、`structured_response`、`error`、`warnings`、`browser_test` |
| 混合 | `model`：先填請求或預設的值，harness 回報實際的 model 時再覆蓋（`core/runner.py:387`）。`permissions`：Drydock 交給 harness 的設定，加上請求的 `workspace_access` |

攤平造成的誤讀，目前靠文件的但書彌補：

- `permissions.workspace_access` 要註明它只是寫回請求，不代表 harness 實際執行了這個限制。
- 最上層的 `exit_code` 要註明它是 harness 這一輪的結束碼，不是 worker 跑的測試的結束碼。
- `web: true` 只代表請求開了 web。
- `usage` 要註明 Codex 給的是累計值。

### `usage` 沒有共同的定義

`usage` 的型別是 `dict | None`（`core/schemas.py:225`）。三個 adapter 各自把原生的內容放進去：

| Backend | 放進 `usage` 的內容 | 位置 | `resume` 時的意思 |
| --- | --- | --- | --- |
| Codex | `turn.completed` 的 `usage`：`input_tokens`、`cached_input_tokens`、`cache_write_input_tokens`、`output_tokens`、`reasoning_output_tokens` | `adapters/codex/output.py` | session 的累計值（已對照 Codex 的紀錄驗證，並實測） |
| Claude | 原生結果的三個鍵包在一起：`usage`、`modelUsage`、`total_cost_usd` | `adapters/claude/output.py` | 同一筆結果裡有兩種：`usage` 是單輪，`modelUsage` 與 `total_cost_usd` 是累計（已實測） |
| agy | 原生 `result.usage`：`input_tokens`、`output_tokens`、`thinking_tokens`、`cache_read_tokens`、`total_tokens` | `adapters/agy/output.py` | session 的累計值（由既有紀錄推定，見下） |

Drydock 自己不讀 `usage`：沒有流程依它判斷、另外存檔或顯示。只有收到結果的 main agent 看得到。

## 定案（user 於 2026-12-08）

1. **每個 adapter 有自己的 usage 處理。** 各家 harness 回報的內容不同，由各自的 adapter 整理。
2. **Drydock 不自己記錄用量。** 數字只來自 harness；Drydock 不保存前一輪的值，也不建立自己的用量紀錄。
3. **usage 是附帶資訊。** 它描述這一輪的執行，供事後查閱。main agent 不需要依它行動，Drydock 也不依它做任何判斷。
4. **這類資訊放進 `metadata`。** 結果不再攤平：最上層只留 main agent 要行動的欄位，寫回請求的放 `request`，這一輪實際的執行情況放 `metadata`。
5. **usage 要有統一的欄位。** 三家給的內容多寡不同，所以由各 adapter 處理自己的原生 usage，再對照到統一的 schema。結果裡只有統一的欄位，不帶原生內容。
6. **在這個 change folder 處理。** 結果結構的分組與 usage 是同一個 request，不另開。
7. **`response` 只放 worker 的回覆。** 發生錯誤或沒有完整的回覆時，`response` 是 `null`：錯誤的訊息在 `error`，警告的訊息在 `warnings`。這樣判讀時不會把別的文字當成 worker 的回覆。`response` 與 `structured_response` 合併成一個欄位，以 `response` 為主。失敗那一輪的原文放在 `error.raw_output`。
8. **不重複同一項資訊。** `web` 只留在 `permissions` 裡，`request` 不另外放一份。

## 範圍

- 結果依來源分組：最上層、`request`、`metadata`。
- `usage` 移到 `metadata.usage`，內容是統一欄位，分單輪與 session 累計。
- `response` 與 `structured_response` 合併；失敗時是 `null`，原文移到 `error.raw_output`。
- 每個 adapter 各自把原生的 usage 對照成統一欄位。
- skill 的 reference、根目錄的 README 與 `docs/` 依新結構改寫。
- 結果的形狀改變，是不相容的變更：版本升到 0.6.0。

不在範圍內：

- 依 usage 做決策的流程（例如依成本選 backend）。
- 補上 harness 沒有提供的數字（例如替 Codex 算出單輪的值）。

## 對外行為變更

結果的形狀改變，讀結果的程式與 main agent 都受影響。

| # | 現在 | 改完後 |
| --- | --- | --- |
| 1 | 答案在 `structured_response.answer`，同樣的文字也在 `response` | 答案在 `response.answer`；`structured_response` 不再出現 |
| 2 | 失敗時 `response` 是那一輪輸出的原文 | 失敗時 `response` 是 `null`；原文在 `error.raw_output` |
| 3 | `effort`、`timeout_s`、`permissions` 在最上層 | 在 `request` 之下 |
| 4 | `web` 在最上層 | 移除；同一項資訊在 `request.permissions.web` |
| 5 | `model` 是要求的值，harness 有回報時被覆蓋 | `request.model` 是要求的值，`metadata.model` 是 harness 回報的值 |
| 6 | `host`、`executable`、`version`、`config_dir`、`elapsed_s`、`exit_code`、`exit_signal` 在最上層 | 在 `metadata` 之下 |
| 7 | `usage` 是各家原生的內容 | `metadata.usage` 是統一的欄位，分 `round` 與 `session` |
| 8 | CLI 不加 `--json` 時，失敗那一輪的原文印在 stdout | 印在 stderr，接在錯誤訊息之後 |

`status`、`error` 的其他欄位、`warnings`、`browser_test`、`backend`、`session_id`、`workspace` 不變。

## 驗收條件

- 完整的測試通過，pre-commit 通過。
- 三個 backend 各派一輪真實的 worker，結果符合[系統設計的結構](SYSTEM_DESIGN.md#結果的新結構)；`metadata.usage` 的數字和 harness 的原生輸出對得上。
- Claude 與 Codex 各 `resume` 一輪：Claude 的 `round` 與 `session` 不同，Codex 只有 `session`。

## 流程

1. Development pane 的 agy agent 依 TASK 的順序實作，每個 TASK 完成後回報變更檔案清單與測試結果，不 commit。
2. Claude review：對照 LLD 的型別、規則與測試案例，執行完整測試與 pre-commit。有問題就退回；若問題出在文件，先修文件。
3. review 通過後回報 user，由 user 決定何時 commit。

LLD 有錯、和程式碼現況不符，或有它沒有涵蓋的決定時，實作者停下來回報確切位置，不要自行決定。

## 取證

擷取的原始輸出不進版控，結果記錄在這裡。

2026-12-08 以 `dry-worker` CLI 對 Claude 與 Codex 各派三輪：`start` 一輪、同一個 session `resume` 兩輪。每輪的任務都是回覆一個單字，三輪的工作量相同。

### Codex：全部是累計值

| 輪次 | `input_tokens` | `cached_input_tokens` | `output_tokens` |
| --- | ---: | ---: | ---: |
| 1（start） | 10,871 | 0 | 19 |
| 2（resume） | 21,773 | 10,752 | 68 |
| 3（resume） | 32,736 | 21,504 | 88 |

每輪約增加 10,900 個輸入 token。這和先前對照 Codex 自己紀錄的結果一致（[Codex change 的 W-5](../20261208_fix_codex_worker_round_issues/README.md#各項依據)）。`codex exec --json` 的 stdout 只有這一組數字，沒有單輪的。

### Claude：`usage` 是單輪，`modelUsage` 與金額是累計

| 輪次 | `usage.input_tokens` | `usage.output_tokens` | `usage.cache_creation_input_tokens` | `modelUsage` 的 `inputTokens` | `modelUsage` 的 `outputTokens` | `total_cost_usd` |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1（start） | 2 | 79 | 7,228 | 2 | 79 | 0.029706 |
| 2（resume） | 4 | 78 | 7,339 | 6 | 157 | 0.059850 |
| 3（resume） | 4 | 78 | 120 | 10 | 235 | 0.061852 |

`usage` 每輪各自計算；`modelUsage` 的每個數字等於各輪 `usage` 的加總；`total_cost_usd` 也是累計。Drydock 現在把這三個鍵一起放進結果，所以同一筆結果裡同時有單輪與累計的數字，沒有任何標示。

### agy：累計值，由既有紀錄推定

沒有另外派工。資料來自本機既有的 17 筆 agy worker 結果（2026-11-28 至 2026-12-08）。同一個 session 的每個欄位都逐輪增加：

| Session | 輪次 | `input_tokens` | `cache_read_tokens` | `total_tokens` |
| --- | --- | ---: | ---: | ---: |
| A（兩輪小任務，相隔 13 秒） | 1 | 2,060 | 8,171 | 2,164 |
| | 2 | 4,440 | 16,345 | 4,588 |
| B | 1 | 161,759 | 2,639,534 | 205,126 |
| | 2 | 294,409 | 6,209,545 | 353,833 |
| | 3（失敗的一輪） | 380,331 | 8,357,714 | 456,008 |
| | 4 | 480,700 | 10,175,767 | 559,666 |
| C | 1（失敗的一輪） | 101,276 | 1,191,592 | 114,153 |
| | 2 | 123,418 | 1,836,246 | 140,245 |
| | 3 | 137,789 | 2,084,796 | 155,459 |

Session A 是兩輪大小相近的小任務，第二輪的每個數字約為第一輪的兩倍。這和累計值相符，和單輪值不符。這是推定：沒有對照 agy 自己的紀錄。

## 結論

| Backend | harness 提供單輪的數字 | harness 提供 session 累計的數字 |
| --- | --- | --- |
| Claude | 有（`usage`） | 有（`modelUsage`、`total_cost_usd`） |
| Codex | 沒有 | 有（`usage`） |
| agy | 沒有（推定） | 有（`usage`，推定） |

三家都提供的只有 session 的累計值。單輪的數字只有 Claude 提供。三家的欄位名稱都不同，agy 沒有快取寫入的數字，只有 Claude 提供金額。

三家對「輸入」的定義也不同，這是統一欄位要處理的事：

| Backend | 原生的輸入欄位包含快取讀取嗎 | 依據 |
| --- | --- | --- |
| Claude | 不包含。`input_tokens`、`cache_creation_input_tokens`、`cache_read_input_tokens` 三者互不重疊 | 第 3 輪的 `input_tokens` 是 4，`cache_read_input_tokens` 是 7,339 |
| Codex | 包含。`cached_input_tokens` 是 `input_tokens` 的一部分 | 每一輪的 `cached_input_tokens` 都小於 `input_tokens`；第 2 輪新增的約 10,900 個輸入裡有 10,752 個來自快取 |
| agy | 不包含 | `cache_read_tokens`（8,171）大於 `input_tokens`（2,060），不可能是它的一部分 |

統一欄位的定義與各家的對照見[系統設計](SYSTEM_DESIGN.md#統一的-usage-欄位)。
