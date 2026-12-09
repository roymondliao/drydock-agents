# 系統設計：輪次診斷的憑證遮蔽

[需求與定案](README.md) · [實作規則與驗收](LLD.md)

## 資料邊界

worker 執行測試可能需要憑證。main agent 通常只需要知道哪個命令失敗、harness 回報了什麼，以及是否能續派。Drydock 在產生對外輪次結果前處理自己收集的診斷。這個位置同時涵蓋成功輪次的警告、失敗輪次的錯誤，以及 CLI 額外印出的診斷文字。它只能控制從 Drydock 送出的資料；worker 的工具結果可能已進入原生 harness 的模型上下文。

例如下面這行出現在 sandbox 警告時，應保留目標、頁碼與選項名稱，讓 main agent 能判斷被拒絕的操作：

```text
curl -u demo:EXAMPLE 'https://svc.test/jobs?page=2&access_token=EXAMPLE' --max-tokens 100
curl -u [redacted] 'https://svc.test/jobs?page=2&access_token=[redacted]' --max-tokens 100
```

## 對外契約

| 資料 | 處理方式 | 原因 |
| --- | --- | --- |
| 輪次的 `error.detail`、每一筆 `warnings[].detail` | 完整辨識診斷內的敏感值，含巢在一般文字裡的指令 | 外層欄位名一律是 detail，無法據此判斷哪一段是憑證 |
| `error.raw_output` | 完整處理 adapter 認出的診斷片段；整段失敗原文另套行首 Authorization 規則 | 同一份原文可能交錯包含診斷、範例與未完成的回答 |
| `response.answer`、`response.artifacts` | 直接交付 | 可能是使用者要求的指令範例或路徑 |
| `session_id`、`workspace`、`backend` 及其他結構化結果欄位 | 沿用輪次 schema 與原值 | main agent 需要原始綁定才能 resume；usage 的 token 數也是公開資料 |

已知敏感 query 名稱的值納入辨識；頁碼等一般參數保留。帶帳密的 URL 在主機名稱之前另有 userinfo，即使 URL 沒有 query 也須處理。單獨的使用者名稱如 `ssh://git@svc.test` 保留。單獨放在該位置的 token 因而可能留在文字中。

## 模組職責與處理順序

1. Adapter 從原生輸出建立錯誤與警告。Claude adapter 知道哪些文字是重述的原生錯誤，沿用既有分段邏輯，在該片段呼叫完整 handler。
2. Runner 在輪次結束、瀏覽器結果與警告收齊後，對工作紀錄執行上表的遮蔽。規則集中在 core；其他 adapter 提供的新診斷會經過同一個出口。
3. `TaskResult.result()` 使用已處理的文字建立公開結果。失敗原文為空白，或與 detail 去掉首尾空白後相同時，`raw_output` 為 null。
4. CLI JSON 與 MCP 序列化同一種結果。CLI 純文字失敗時以 stdout 印狀態，stderr 印診斷，接著印非空的 raw_output，再印警告。

新增 `core/redaction.py`；將既有遮蔽功能從 `core/errors.py` 遷入。保留錯誤分類與診斷辨識的既有時序，以免遮掉用於判斷失敗原因的證據。handler 只處理傳入文字，不讀取環境變數、憑證庫、檔案或網路，也不建立原值與代號的對照紀錄。

## Headroom 參考範圍

參考基準固定在 commit `6f1cd68a7dc24fc66600a1e6057784edd35b1c70`。其 Python proxy 為選用的 wire debug 紀錄提供兩個函式：`should_redact_key` 判斷鍵名，`redact_for_wire_debug` 遍歷字典與清單，把命中鍵的整個值換成標記。普通字串是遍歷的終點。例如鍵名為 `detail` 時，裡面的 `--password EXAMPLE` 仍會原樣出現在這個函式的輸出。[Headroom 原始碼](https://github.com/headroomlabs-ai/headroom/blob/6f1cd68a7dc24fc66600a1e6057784edd35b1c70/headroom/proxy/wire_debug_redaction_policy.py)

Drydock 借用第一個函式的設計：把「這個名稱是否表示憑證」集中判斷，讓標頭、旗標與 query 共用已確認的名稱及例外。輸入來自 CLI／MCP 輪次的診斷字串，所以由本機 handler 從原文定位名稱和值，再替換對應區段。公開輪次物件仍由既有結果轉換產生；實作使用專案內的 Python 模組，無須安裝 Headroom 套件或啟動代理服務。各項上游規則的取用方式與同名欄位的驗收對照見 [LLD 實作對照](LLD.md#headroom-實作對照)。

本次保護對象為輪次診斷。一般個資、磁碟上的 browser log 與 artifacts、派工前的驗證錯誤封套，以及模型請求內容都在此邊界之外。部分回答與未涵蓋的簽名格式亦可能保留原值；此設計不提供通用的個資或機密偵測保證。
