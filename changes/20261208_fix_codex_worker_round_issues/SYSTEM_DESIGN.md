# 系統設計：Codex 指令警告與派工文件

狀態：已實作（2026-12-08）。確切的程式與文字見 [LLD.md](LLD.md)；問題與依據見 [README.md](README.md)。

## 名詞

| 名詞 | 意思 |
| --- | --- |
| 指令事件 | `codex exec --json` 的 stdout 中，`item.type` 為 `command_execution` 的事件。每個指令有 `item.started` 與 `item.completed` 各一筆 |
| 沙箱失敗 | worker 執行的指令被 Codex 的沙箱擋住（寫入範圍外的路徑、使用網路）而失敗 |
| 擴權請求 | worker 要求在沙箱外執行某個指令。headless 的 `codex exec` 沒有人可以核准，請求一律被拒，指令不會啟動 |
| 警告 | 結果的 `warnings` 陣列中的一筆 `Diagnostic`。警告不影響 `status` |
| `sandbox_error` | 警告代碼：指令可能因沙箱而失敗。agy adapter 已在使用 |
| `tool_permission_denied` | 警告代碼：harness 拒絕了某個路徑或指令 |

## 這次修改的範圍

```text
codex exec --json ──stdout──▶ adapters/codex/output.py  parse_jsonl_result()
                                │ 逐行讀事件
                                │   item.completed + command_execution
                                │        ▼
                                │   _command_warning(item)          ← 新增
                                │        ├─ 沒有啟動 ──▶ tool_permission_denied
                                │        ├─ 沙箱失敗 ──▶ sandbox_error
                                │        └─ 其他 ─────▶ 不產生警告
                                ▼
                           WorkerResult.warnings ──▶ Runner ──▶ TaskResult ──▶ main agent
```

只改 `adapters/codex/output.py`。`core/errors.py` 的兩個警告建構函式（`sandbox_failure_warning`、`tool_denied_warning`）已經存在，不修改。Claude 與 agy 的 adapter 不修改。

## Drydock 看得到什麼

Drydock 只讀 `codex exec --json` 的 stdout 與 stderr，不讀 Codex 存在 profile 裡的 rollout 檔。以下是 2026-12-08 以 Codex 0.174.0 實測的結果：

| worker 那邊發生的事 | stdout 的指令事件 | Drydock 能做的事 |
| --- | --- | --- |
| 指令執行一段時間後因沙箱失敗 | `status: failed`、`exit_code` 非 0、`aggregated_output` 是完整輸出 | 回報 `sandbox_error` |
| 擴權請求被拒 | `status: failed`、`exit_code: null`、`aggregated_output` 是空字串。沒有被拒的原因 | 回報 `tool_permission_denied` |
| 指令在不到 1 秒內因沙箱失敗 | **沒有事件** | 無法回報 |
| 找不到指令 | `status: failed`、`exit_code: 127` | 不回報：和沙箱無關 |
| 工作目錄不存在 | `status: failed`、`exit_code: -1`、輸出是錯誤訊息 | 不回報：和沙箱無關 |
| 指令成功 | `status: completed`、`exit_code: 0` | 不回報 |

第三列是 Codex 的行為，Drydock 改不了。結果是：**有警告表示有沙箱失敗，沒有警告不表示沒有。** 這句話要寫進文件。

## 判斷規則

每個 `item.completed` 的指令事件依序檢查，第一個成立的決定結果：

| 順序 | 條件 | 結果 |
| --- | --- | --- |
| 1 | `status` 是 `failed`，`exit_code` 是 `null`，`aggregated_output` 去掉空白後是空的 | `tool_permission_denied` |
| 2 | `exit_code` 是非 0 的整數，且 `aggregated_output` 至少有一行含 `operation not permitted`、`permission denied` 或 `sandbox denied`（不分大小寫） | `sandbox_error` |
| 3 | 其他 | 不產生警告 |

`item.started` 與 `item.updated` 不檢查。實測中每個指令只有 `item.started` 與 `item.completed`，沒有出現 `item.updated`；即使之後的版本輸出它，同一個指令也只在完成時回報一次。

同一輪中內容完全相同的警告只保留第一筆。原紀錄的 3-1 輪有三筆完全相同的警告，都是同一個測試指令重跑的結果。

### 規則 2 是推測，不是事實

Codex 的事件沒有「這個指令被沙箱擋住」的標記。agy 有：agy 會在指令輸出前加上 `There were sandbox errors`，agy adapter 認這個標記才回報 `sandbox_error`。Codex 只能靠輸出裡的字樣判斷，所以：

- 測試自己印出 `Permission denied`（例如測試權限檢查的程式）而失敗，也會被回報。
- 沙箱造成的失敗如果沒有印出這些字樣，不會被回報。

`sandbox_error` 的訊息原本就是「沙箱**可能**造成指令失敗」，remedy 是「在 worker 外重跑確認」，容許這種不確定。這次不改訊息。

三個字樣沿用現有的清單。前兩個在這次的實測輸出中出現；`sandbox denied` 沒有在實測輸出中出現，但 Codex 0.174.0 的執行檔裡有這個字串，保留。

### 規則 1 也是推測

事件裡沒有被拒的原因。實測中「沒有結束碼也沒有輸出的失敗指令」只出現在擴權請求被拒；其他不能啟動的情況（工作目錄不存在）有結束碼 `-1` 與錯誤訊息。`detail` 的說明文字因此寫成「Codex 沒有啟動這個指令，沒有回報結束碼與輸出」，再說明這是擴權請求在 headless 下被拒時的樣子，不直接斷言原因。

## `detail` 的內容

| 警告 | 第一行 | 之後 |
| --- | --- | --- |
| `sandbox_error` | 指令（事件的 `command`，例如 `/bin/zsh -lc 'pytest -q'`） | 含關鍵字的輸出行：去掉前後空白，每行最多 300 字元，去除重複，最多 5 行 |
| `tool_permission_denied` | 指令 | 一行固定的說明文字 |

事件沒有 `command`，或它不是非空白的字串時，第一行用 `command_execution`。

行數上限 5 與 agy 相同。每行 300 字元的上限是 Codex 新增的，用來保證 `detail` 的大小不取決於指令的輸出。原紀錄 4-2 輪的輸出中，含關鍵字的行最長 234 字元，不會被截斷；同一份輸出有長達 1,921 字元的行（Chromium 的啟動參數），它不含關鍵字所以沒有被選入，但說明指令的輸出可以有很長的行。

把新規則套用到原紀錄的 16 筆警告：最大的 `detail` 從 38,325 字元降到 466 字元。

## 不採用的方案

| 方案 | 不採用的原因 |
| --- | --- |
| 把「挑出證據行」抽成 core 的共用函式，agy 與 Codex 一起用 | 兩邊的輸入不同：agy 先認原生標記，再從 `Command output:` 之後取行，沒有命中關鍵字時退回第一行；Codex 沒有標記，沒有命中就不回報。共用的部分只剩一個串列推導式。這次不動 agy |
| 讀 Codex 的 rollout 檔，補上 stdout 沒有的事件與被拒的原因 | rollout 是 Codex 私有的檔案，格式沒有公開的約定。Drydock 只處理 native harness 對外提供的輸出 |
| 在結果加上 worker 執行過的指令與結束碼 | user 的決定：非 coding 的任務看答覆，coding 的任務看 diff，列出指令沒有意義 |
| `web` 開啟時把 Codex 沙箱的網路一起打開 | user 的決定：`web` 是給 worker 上網查資料的工具；打開沙箱的網路會讓 worker 執行的任何指令都能對外連線 |
| 為擴權被拒新增一個警告代碼 | `tool_permission_denied` 的定義就是「harness 拒絕了某個路徑或指令」（`reference/cli.md:76`），不需要新的代碼 |

## 文件修改的原則

Skill 與 reference 是寫給 main agent 的。Skill 是 guideline：它明確定義 worker 負責什麼、可以執行什麼、可以給予什麼，main agent 才能理解怎麼使用 dry-worker，遇到沒寫到的情況也能自己推出做法。它不是逐案的規則清單。

### Skill 對 worker 的定義

`SKILL.md` 新增一節，用三項定義 worker。沒有列在這三項裡的，就不是 worker 的，由 main agent 負責。

| 定義 | 內容 | 這次的項目怎麼從它推出來 |
| --- | --- | --- |
| worker 負責什麼 | request 寫的任務。worker 從全新的 session 開始，只知道 request；它對任務有自己的判斷，發現 request 和實際情況衝突時可能回報而不是做完 | S-4：期望的事沒寫進 request，就不在 worker 負責的範圍內。問題 3：worker 的回報是它的判斷，main agent 決定後用 `resume` 回覆 |
| worker 可以執行什麼 | 在自己的私有 workspace 工作；加上這一輪授權的：讀寫 checkout 中授權的目錄、執行允許的指令、使用 web 工具、觸發專案的瀏覽器測試 | S-3：格式化、型別檢查、需要沙箱外環境的測試都沒有列在裡面，所以由 main agent 執行 |
| worker 可以給予什麼 | 答覆、它列出的檔案、checkout 裡的變動；harness 另外提供這一輪的警告與錯誤。沒有 worker 執行過的指令紀錄 | S-1：答覆裡的測試結果是 worker 的說法；變動看 diff |

### 之後遇到新案例怎麼處理

| 情況 | 做法 |
| --- | --- |
| Skill 寫的事實是錯的，或漏了一項事實 | 修正事實。這次的 S-1（六處文字提到結果裡沒有的資料）、S-2（沒有提到 `warnings` 與 `usage`） |
| main agent 該怎麼做可以從上面的定義推出來 | 不改 skill |
| 上面的定義解釋不了這個案例 | 修定義，不是加一條針對該案例的規則 |

### 用字

寫 worker 能做什麼，不列特定工具。文字不提 ruff、pre-commit、socket 這些特定的東西（2026-12-05 的定案）。

原生 worker 的限制（W-1、W-2、W-4、W-5、W-6）寫在 `docs/Dry-Mode-Worker.md` 的 Codex 段落。Skill 只寫 main agent 判讀結果需要的兩句：沒有沙箱警告不表示沒有沙箱失敗；Codex `resume` 的 `usage` 是累計值。

## 影響

- 只有 Codex backend 的 `warnings` 改變，見 [README 的對外行為變更](README.md#對外行為變更)。
- `TaskResult` 的欄位不變。
- Skill 的三個檔案由 MCP 以內容雜湊發布（`tests/integration/test_mcp_skills.py` 以實際檔案計算雜湊），修改文字不需要改測試。
