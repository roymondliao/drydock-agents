# 系統設計：結果結構分組與各 adapter 的 usage 處理

狀態：已由 user 於 2026-12-08 確認。問題、定案與取證見 [README.md](README.md)；型別、介面、規則與測試計畫見 [LLD.md](LLD.md)。

## 名詞

| 名詞 | 意思 |
| --- | --- |
| 結果 | main agent 收到的那一筆 JSON：CLI 的 stdout，或 MCP 的回傳值。兩者結構相同 |
| 工作紀錄 | Drydock 內部在一輪執行期間持續填寫的物件（`core/schemas.py` 的 `TaskResult`）。adapter 準備指令時也讀它 |
| 單輪 | 一次 `start` 或一次 `resume` |
| session 累計 | 同一個 session 從 `start` 到這一輪為止的總和 |
| 原生內容 | harness 自己回報的 usage。只在 adapter 裡使用，不出現在結果 |
| 統一欄位 | Drydock 定義、三家意思相同的 usage 欄位 |

## 這次修改的範圍

1. 結果從攤平改成三層：最上層、`request`、`metadata`。
2. `model` 拆成「要求的」與「harness 回報的」兩個欄位。
3. `usage` 移到 `metadata.usage`，內容是統一欄位。
4. 每個 adapter 有自己的 usage 處理，把原生內容對照成統一欄位。
5. `response` 只放 worker 的回覆，並和 `structured_response` 合併成一個欄位；失敗時是 `null`。
6. 失敗那一輪的原文移到 `error.raw_output`。
7. 移除重複的 `web`。
8. skill 的 reference、根目錄的 README、`docs/` 與測試依新結構修改。版本升到 0.6.0。

Drydock 的行為不變：派工、權限、錯誤與警告的判斷都不動。改的是結果的形狀、usage 的內容，以及失敗時 `response` 的內容。

## 結果的新結構

分組的依據是「這個欄位說的是什麼」：

| 位置 | 意思 | 欄位 |
| --- | --- | --- |
| 最上層 | main agent 要讀、要據以行動的內容 | `status`、`response`、`error`、`warnings`、`browser_test`、`backend`、`session_id`、`workspace` |
| `request` | Drydock 向 harness 要求了什麼。它不代表 harness 實際做了什麼 | `model`、`effort`、`timeout_s`、`permissions` |
| `metadata` | 這一輪實際的執行情況 | `host`、`executable`、`version`、`config_dir`、`model`、`elapsed_s`、`exit_code`、`exit_signal`、`usage` |

除 `request` 與 `metadata` 外，最上層最多有八個欄位，分兩種：前五個是結果與交付，後三個（`backend`、`session_id`、`workspace`）是下一輪 `resume` 要帶的值。`status`、`warnings`、`browser_test` 與後三個欄位維持原有契約；`error` 保留原有欄位並新增 `raw_output`，所以判斷成敗與續派同一個 worker 的方式不變。讀答案的位置改變（見[`response` 只放 worker 的回覆](#response-只放-worker-的回覆)）。

範例是形狀的示意。`usage` 的數字取自 2026-12-08 實測的 Claude 第 3 輪；路徑與 id 省略，`request.model` 是假設請求與預設都沒有指定 model 的情況：

```json
{
  "status": "completed",
  "response": {"answer": "round3", "artifacts": []},
  "error": null,
  "warnings": [],
  "backend": "claude",
  "session_id": "…",
  "workspace": "…",
  "request": {
    "model": null,
    "effort": "medium",
    "timeout_s": 900,
    "permissions": {"policy": "native", "context_filter": "partial", "requested_tools": ["Read", "Grep", "Glob", "Edit", "Write", "Bash"], "web": false}
  },
  "metadata": {
    "host": "cli",
    "executable": "…",
    "version": "…",
    "config_dir": "…",
    "model": "claude-sonnet-5-5",
    "elapsed_s": 2.1,
    "exit_code": 0,
    "exit_signal": null,
    "usage": {
      "round": {"input_tokens": 7463, "cached_input_tokens": 7339, "output_tokens": 78},
      "session": {"input_tokens": 22036, "cached_input_tokens": 7339, "output_tokens": 235, "cost_usd": 0.0618519}
    }
  }
}
```

### 每個欄位搬到哪裡

| 現在的位置 | 新的位置 | 內容有沒有變 |
| --- | --- | --- |
| `status`、`warnings`、`browser_test` | 不動 | 沒有 |
| `structured_response` | 改名為 `response` | 沒有：仍是 `answer` 與 `artifacts` |
| `response`（文字） | 成功時移除，因為和 `answer` 相同。失敗時移到 `error.raw_output` | 有，見[`response` 只放 worker 的回覆](#response-只放-worker-的回覆) |
| `error` | 不動 | 多一個 `raw_output` |
| `backend`、`session_id`、`workspace` | 不動 | 沒有 |
| `effort`、`timeout_s`、`permissions` | `request` 之下，名稱相同 | 沒有 |
| `web` | 移除。同一項資訊在 `request.permissions.web` | — |
| `host`、`executable`、`version`、`config_dir`、`elapsed_s`、`exit_code`、`exit_signal` | `metadata` 之下，名稱相同 | 沒有 |
| `model` | 拆成 `request.model` 與 `metadata.model` | 有，見下一節 |
| `usage` | `metadata.usage` | 有，見[統一的 usage 欄位](#統一的-usage-欄位) |

舊的位置不保留，沒有過渡期的重複欄位。

三個 adapter 現在都把 `web` 寫進 `permissions`（Claude、Codex 在各自的 `adapter.py`，agy 在 `plugins/web.py`），所以完成權限設定後可讀 `request.permissions.web`。若在設定前失敗，`request.permissions` 是 `null`，結果無法回推該輪要求的 web 值。

### `permissions` 放在 `request`

`permissions` 的內容是 Drydock 交給 harness 的設定（政策、要求的工具、web、請求的 `workspace_access`）。沒有一項是 harness 回報的，所以它屬於「要求了什麼」。

放進 `request` 之後，「`workspace_access` 不代表 harness 實際執行了這個限制」由結構表達，不再只靠文件的但書。

### `model` 拆成兩個

現在的 `model` 先填請求或預設的值，harness 回報實際的 model 時再覆蓋，讀的人分不出是哪一種。

| 欄位 | 內容 | 沒有值時 |
| --- | --- | --- |
| `request.model` | 請求指定的 model；請求沒給時是 worker 預設的 model | `null`：由 harness 自己決定 |
| `metadata.model` | harness 回報這一輪實際使用的 model | `null`：harness 沒有回報 |

三個 adapter 現在各自從原生輸出取 model 的方式不變。

## `response` 只放 worker 的回覆

### 現在的行為

現在有兩個欄位：`response` 是文字，`structured_response` 是 `answer` 與 `artifacts`。

| 情況 | `response` 的內容 | `structured_response` |
| --- | --- | --- |
| 成功 | 和 `structured_response.answer` 相同 | 有 |
| harness 回報錯誤 | harness 這一輪輸出的文字。可能是不完整的回覆，也可能是錯誤訊息本身 | `null` |
| 回覆不符合格式（`response_schema_invalid`） | worker 回覆的原文 | `null` |
| 逾時 | 逾時前收到的文字，或 stdout 的原文 | `null` |

兩個問題：

- 成功時，答案在同一筆結果裡出現兩次。
- 失敗時，`response` 裡放的不一定是 worker 的回覆，讀的人可能把錯誤訊息或不完整的文字當成答案。

### 新的規則

兩個欄位合併成一個，名稱用 `response`：

| 情況 | `response` |
| --- | --- |
| worker 給了完整、格式正確的回覆 | `{"answer": …, "artifacts": […]}` |
| 發生錯誤，或沒有這樣的回覆 | `null` |

- `response` 有值，就代表它是 worker 完整、格式正確的回覆。
- 錯誤的訊息在 `error`，警告的訊息在 `warnings`。
- `structured_response` 這個名稱不再出現。
- 規則在輸出結果的地方套用一次，三個 adapter 不各自處理。
- CLI 不加 `--json` 時印出的文字是 `response.answer`，和現在印出的內容相同。

### 失敗那一輪的原文放在 `error.raw_output`

現在失敗時放在 `response` 的原文有兩種：

| 種類 | 例子 | 新規則之下 |
| --- | --- | --- |
| 錯誤訊息 | harness 把 API 的錯誤印在輸出裡 | 已經在 `error.detail`，不重複放 |
| worker 沒完成或格式不對的回覆 | 逾時前寫到一半的文字；內容完整但不是約定格式的回覆 | 放在 `error.raw_output` |

- `error.raw_output` 是失敗那一輪 harness 輸出的原文。它在 `error` 裡面，名稱也說明它是未經確認的原文，不會被當成答案。
- 原文去掉頭尾空白後為空，或與同樣去掉頭尾空白的 `error.detail` 相同時，`raw_output` 是 `null`。
- 現有對這段原文的遮蔽照舊套用。
- `warnings` 的每一筆沒有 `raw_output`。

### 什麼時候會逾時

逾時是設計上要處理的一種結果，不是已經觀察到的問題。

- 每一輪的時限預設 900 秒，main agent 可以用 300 秒為單位調高。
- 會逾時的情況有兩種：任務需要的時間超過時限；或 worker 卡住，例如等一個 headless 執行無法核准的請求、或某個指令沒有結束。

2026-12-08 統計本機既有的 61 筆 worker 結果：

| 項目 | 數字 |
| --- | --- |
| 逾時的 | 0 筆 |
| 執行時間的中位數 | 201 秒 |
| 超過 900 秒的 | 9 筆（15%），最長 2,515 秒 |
| 用掉時限八成以上的 | 0 筆 |
| 實際用過的時限 | 900 到 3,600 秒 |

超過 900 秒的 9 筆都沒有逾時，因為 main agent 事先調高了時限。也就是說：預設值對約 15% 的任務不夠，但 main agent 有依任務調整。時限的預設值不在這個 request 的範圍內。

## 統一的 usage 欄位

### 結構

`metadata.usage` 有兩個部分：

| 鍵 | 內容 | harness 沒有提供時 |
| --- | --- | --- |
| `round` | 這一輪的用量，統一欄位 | `null` |
| `session` | session 累計的用量，統一欄位 | `null` |

兩個都沒有時，整個 `metadata.usage` 是 `null`。結果裡不帶原生內容：統一的 schema 就是為了讓 main agent 不必讀各家不同的內容。

用範圍當鍵，數字本身就帶著「單輪」或「累計」的意思，不需要另外的說明。

### 欄位的定義

| 統一欄位 | 定義 |
| --- | --- |
| `input_tokens` | 模型處理的全部輸入 token，包含從快取讀取的與寫入快取的 |
| `cached_input_tokens` | `input_tokens` 之中從快取讀取的部分 |
| `output_tokens` | 模型產生的全部輸出 token，包含推理的 token |
| `cost_usd` | harness 回報的金額（美元）。harness 沒有回報金額時，這個鍵不出現 |

只定義這四個，理由：

- 前三個是三家都算得出來的數字。
- 三家對「輸入」的原生定義不同（[README 的結論](README.md#結論)），所以「輸入」必須由 Drydock 定義一次。選「全部輸入」是因為它回答「這一輪處理了多少內容」，再用 `cached_input_tokens` 說明其中多少來自快取。
- 推理的 token 不另列：agy 的 `thinking_tokens` 是否包含在 `output_tokens` 之內沒有驗證過。
- 快取寫入不另列：agy 沒有這個數字，Codex 實測都是 0。

### 各家的對照

| 統一欄位 | Claude 的 `round`（原生 `usage`） | Claude 的 `session`（原生 `modelUsage`，各 model 相加） | Codex 的 `session` | agy 的 `session` |
| --- | --- | --- | --- | --- |
| `input_tokens` | `input_tokens` + `cache_creation_input_tokens` + `cache_read_input_tokens` | `inputTokens` + `cacheCreationInputTokens` + `cacheReadInputTokens` | `input_tokens` | `input_tokens` + `cache_read_tokens` |
| `cached_input_tokens` | `cache_read_input_tokens` | `cacheReadInputTokens` | `cached_input_tokens` | `cache_read_tokens` |
| `output_tokens` | `output_tokens` | `outputTokens` | `output_tokens` | `output_tokens` |
| `cost_usd` | 不出現 | `total_cost_usd` | 不出現 | 不出現 |

Codex 與 agy 沒有 `round`：harness 只給累計值，`round` 是 `null`。

用 2026-12-08 的實測數字驗證 Claude 的對照：三輪的 `round.input_tokens` 是 7,230、7,343、7,463；`session.input_tokens` 是 7,230、14,573、22,036，等於各輪相加。`output_tokens` 也相符（79、78、78 與 79、157、235）。

### 規則

1. **數字只來自 harness。** 統一欄位是原生數字的搬移或相加，沒有估算，也不讀前一輪的結果。
2. **算不出來就不出現，不補 0。** 對照需要的原生欄位缺少或不是整數時，該範圍是 `null`。
3. **harness 沒給的範圍不推算。** Codex 與 agy 的第一輪，累計值在意義上等於單輪，但 adapter 不把它複製到 `round`。
4. **對照由測試把關。** 結果裡沒有原生內容，對照寫錯時從結果看不出來。每個 adapter 的測試用該 harness 實際的 usage 形狀檢查對照的結果。

### 已知的不確定

| 項目 | 狀況 |
| --- | --- |
| agy 的 `usage` 是累計值 | 由 17 筆既有結果推定，沒有對照 agy 自己的紀錄 |
| agy 的 `input_tokens` 不含快取讀取 | 由 `cache_read_tokens` 大於 `input_tokens` 推定 |
| `output_tokens` 包含推理的 token | Claude 與 Codex 依其 API 的公開定義，實測沒有矛盾（推理的數字都不超過輸出）；agy 沒有驗證 |
| Claude 的一輪用到多個 model | 沒有實測過。對照把 `modelUsage` 的各 model 相加 |

這些寫進各 adapter 的 usage 處理的說明裡，讓之後看到的人知道哪些是量測、哪些是推定。

## 各 adapter 的 usage 處理

每個 adapter 多一個自己的模組，和 `error_handler.py` 並列：

| 模組 | 輸入 | 輸出 |
| --- | --- | --- |
| `adapters/claude/usage.py` | 原生結果的 `usage`、`modelUsage`、`total_cost_usd` | `round`、`session` |
| `adapters/codex/usage.py` | `turn.completed` 的 `usage` | `session` |
| `adapters/agy/usage.py` | 原生 `result.usage` | `session` |

- 統一的 schema 定義在 `core/schemas.py`，三個 adapter 共用。
- 對照的方式留在各 adapter，`core` 不知道任何一家的原生欄位名稱。
- 各 adapter 的 `output.py` 呼叫自己的 usage 模組，把結果交給 runner。

這和 [`20261205_per_adapter_error_mapping`](../20261205_per_adapter_error_mapping/README.md) 的分工相同：共同的型別在 `core`，各家的規則在各自的 adapter。

## 工作紀錄不改，在輸出的地方轉換

`TaskResult` 現在身兼兩個角色：

- 它是執行期間的工作紀錄。runner 逐步填寫它，adapter 準備指令時讀它的 `web`、`model`、`effort`、`config_dir`、`executable`。
- 它也直接序列化成結果。CLI（`interfaces/cli.py`）與 MCP（`interfaces/mcp_server.py`）各自把它轉成 JSON。

結果會攤平，就是因為工作紀錄直接被當成結果輸出。

設計：

- 工作紀錄維持攤平，欄位的讀寫方式不變。只多一個欄位記錄 harness 回報的 model，不再覆蓋要求的 model。
- 新增對外的結果型別，有 `request` 與 `metadata` 兩個子結構。
- 由一個函式把工作紀錄轉成對外的結果。CLI 與 MCP 都呼叫它，所以兩個介面的結果一定相同。

這樣 adapter、runner 與 profile 的程式幾乎不動，改動集中在型別定義、轉換函式與三個 usage 模組。

## 不採用的方案

| 方案 | 不採用的理由 |
| --- | --- |
| 把工作紀錄本身改成巢狀 | adapter、runner、profile 讀寫欄位的每一處都要改，但 main agent 看到的結果和上面的設計完全相同 |
| 只搬 `usage`，其他欄位留在最上層 | `elapsed_s`、`exit_code` 等同類欄位仍在最上層，結構不一致；之後再搬是第二次不相容的變更 |
| 舊欄位在最上層保留一段時間 | 同一個數字出現在兩個位置，讀的人更難判斷；專案在 1.0 之前，一次改完的成本最低 |
| 只標示範圍，不定義統一欄位 | user 於 2026-12-08 決定要有統一欄位，因為三家給的內容多寡不同 |
| 在結果裡保留原生內容 | 同一批數字用另一組名稱再出現一次。實測的 Claude 結果全長 1,895 個字元，原生 usage 佔 1,127 個 |
| 保留 `response` 與 `structured_response` 兩個欄位 | 兩者不是內容相同就是同時為 `null`，答案在每筆成功的結果裡出現兩次。user 於 2026-12-08 決定合併，以 `response` 為主 |
| 失敗那一輪的原文直接丟棄 | main agent 看不出 worker 做到哪裡 |
| 統一欄位列出所有細項（推理、快取寫入、各 model） | 不是三家都有，或意思沒有驗證過。定義不準的統一欄位比沒有更容易誤導 |
| 由 Drydock 保存前一輪的值，替 Codex 與 agy 算出單輪 | 違反「Drydock 不自己記錄用量」 |

## 影響

| 對象 | 影響 |
| --- | --- |
| main agent | 答案從 `structured_response.answer` 改成 `response.answer`。失敗時 `response` 是 `null`，原文在 `error.raw_output`。判斷成敗與續派的方式不變。讀設定與執行情況的欄位換位置 |
| skill | `reference/cli.md` 與 `reference/mcp.md` 的「Read the result」整節重寫：先給結果的 schema，再逐欄說明這個欄位告訴 main agent 什麼。原本靠但書說明的事（`workspace_access` 只是寫回請求、`exit_code` 屬於 harness）改由 `request` 與 `metadata` 的說明表達。`SKILL.md` 的「keep any partial response」依新規則修改 |
| `docs/` 與根目錄的 README | `README.md` 與 `README.zh-TW.md` 提到 `structured_response` 的各一處、`docs/Dry-Mode-Worker.md` 提到 `usage` 的一處、`docs/Worker-Profiles.md` 提到 `config_dir` 的一處、`docs/Developer-Manual-Testing.md` 提到 `structured_response` 的兩處、`docs/System-Design.md` 的模組清單要改。`docs/Historical-Verification-Notes.md` 是歷史紀錄，不改 |
| 測試 | 讀序列化結果的測試要改欄位的位置（以欄位名稱搜尋：28 個檔案、81 處）。直接讀工作紀錄屬性的測試不用改 |
| 版本 | 0.6.0：`pyproject.toml`、`uv.lock`、三個 `plugin.json` |
| 新舊版本混用 | skill 與 CLI 分開安裝，版本可能不同。新的 skill 配舊的 CLI 時，輪次結果有 `status` 但沒有 `request` 與 `metadata`，成功時答案在 `structured_response.answer`。reference 留一條說明怎麼從結果的形狀認出舊版。判斷成敗、錯誤、警告與續派的欄位新舊相同 |

## 已確認的事項

user 於 2026-12-08 確認：

1. 三層的分組。
2. 統一的 usage 欄位；結果不帶原生 usage。
3. 工作紀錄不改，在輸出時轉換。
4. 移除 `request.web`。
5. `response` 只放 worker 的回覆，並和 `structured_response` 合併，以 `response` 為主。
6. 失敗那一輪的原文放在 `error.raw_output`。
