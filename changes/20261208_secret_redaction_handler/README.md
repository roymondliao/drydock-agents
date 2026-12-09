# Request：遮蔽結果裡的機密

狀態：**本分支已實作。** 在 `fix/codex-worker-round-issues` 接續[結果結構與 usage](../20261208_result_structure_and_usage/README.md) 處理。

[系統設計](SYSTEM_DESIGN.md) 定義哪些接收者與欄位受保護；[低階設計](LLD.md) 定義辨識規則、呼叫位置與驗收案例。

## 緣由

[Codex 的修正](../20261208_fix_codex_worker_round_issues/README.md)讓指令警告的 `detail` 帶有 worker 執行的指令原文。commit 之後的自動安全檢查指出：指令列上如果寫了機密，它會跟著出現在結果裡。

repo 裡沒有機密。這是執行時的行為：以下三件事同時成立時，機密會出現在回傳給 main agent 的結果裡。

1. worker 執行了帶機密的指令。
2. 那個指令被沙箱擋下或沒被啟動，所以產生警告。
3. 機密的寫法不在既有的遮蔽規則內。

機密隨結果到達的地方：main agent 收到的結果、host 的對話紀錄，以及 main agent 之後把結果貼去的任何地方。Drydock 自己不把結果寫進檔案。

## 修改前的行為

### 遮蔽的程式在哪裡

實作此 feature 前，遮蔽的規則與函式放在 `core/errors.py`，和錯誤訊息的定義混在同一個模組：

| 函式 | 做什麼 |
| --- | --- |
| `redact_authorization_headers` | 遮蔽行首的 `Authorization:` 標頭 |
| `redact_native_detail` | 上一項，加上 `Bearer`／`Basic` 的值、幾種欄位名稱的值、兩種金鑰前綴 |
| `native_credential_line` | 判斷一行是不是以機密欄位開頭。Claude 的 adapter 用它決定錯誤訊息的範圍 |

### 遮蔽套用在哪裡

| 內容 | 套用的遮蔽 | 位置 |
| --- | --- | --- |
| `error.detail` | `redact_native_detail` | `core/runner.py` |
| 每一筆 `warnings` 的 `detail` | `redact_native_detail` | `core/runner.py` |
| 失敗原文（工作紀錄的 `response`，對外為 `error.raw_output`） | 只有 `redact_authorization_headers` | `core/runner.py` |
| Claude 失敗結果裡重複出現的錯誤訊息 | `redact_native_detail` | `adapters/claude/output.py` |
| 成功答案（對外為 `response.answer`） | 不遮蔽 | — |

### 擋得住什麼

2026-12-08 用自己寫的假指令實際執行 `redact_native_detail`：

| 指令的寫法 | 結果 |
| --- | --- |
| `Authorization: Bearer …` | 遮蔽 |
| `API_KEY=…`、`OPENAI_API_KEY=sk-…` | 遮蔽 |
| `--password=…` | 遮蔽 |
| `--password …`（用空白分隔） | 原樣 |
| `--token …` | 原樣 |
| `GITHUB_TOKEN=…` | 原樣 |
| `MY_SECRET=…` | 原樣 |
| `curl -u 帳號:密碼` | 原樣 |
| 網址裡的 `帳號:密碼@` | 原樣 |

另有一個瑕疵：指令列中間的 `Authorization: Bearer …` 遮蔽後變成 `Authorization: [redacted] authorization]`。機密有遮掉，但留下殘字，原因是兩條規則先後作用在同一段文字上。

這些缺口在 Codex 的修正之前就存在。agy 的沙箱警告同樣帶指令原文，錯誤的 `detail` 也走同一套規則。

## 已確認的設計

1. 以獨立 handler 處理輪次診斷。借用 Headroom 依欄位名稱正規化、敏感名稱與例外判斷的做法；Drydock 還須辨識 `detail` 字串內的命令、標頭與網址。參考[固定版本的 Headroom 規則](https://github.com/headroomlabs-ai/headroom/blob/6f1cd68a7dc24fc66600a1e6057784edd35b1c70/headroom/proxy/wire_debug_redaction_policy.py)。 實作者請對照 [LLD 的上游函式與本地規則對照表](LLD.md#headroom-實作對照)。
2. 對 `error.detail` 與每筆 `warnings[].detail` 套完整規則。失敗原文採選擇性遮蔽：全段保留既有的行首 Authorization 保護，adapter 已辨識的診斷片段另套完整規則。成功答案、產物路徑與續派欄位保留原值。
3. 環境變數賦值、敏感旗標、帳密參數、URL 帳密與已知敏感 query 值納入首版。一般 query 參數保留；全面遮蔽 query 待觀察。若遇到新形式，以參數名、出現位置及合成範例討論，無須收集真實值。
4. 保留指令、診斷上下文及既有換行。重疊規則只產生一個標記，重複執行結果相同。接受 `CACHE_KEY` 和 `docker run -u 1000:1000` 的值因形式相同而被遮蔽。

## 保護邊界與驗收

這項功能降低原生診斷將憑證帶回 main agent 的風險。未知簽名或編碼、一般個資、成功回答、未辨識為診斷的部分回答及檔案內容，仍可能含敏感資料。worker 與其 LLM provider 之間的請求屬於另一個資料邊界，首版不建置 proxy。

用同一組合成資料測 CLI 與 MCP：警告裡能讀出失敗的命令與原因，受保護的值已遮蔽；同樣的文字若是成功交付的範例，答案逐字保留。失敗原文另驗證其診斷片段、去重與 stderr 的輸出順序。完整案例見 [LLD 的驗收](LLD.md#驗收)。
