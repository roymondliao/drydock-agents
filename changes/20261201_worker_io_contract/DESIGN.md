# 系統設計：由 Core 擁有派工契約

## 現況與改動位置

目前 [StartRequest、ResumeRequest、TaskResult](../../src/drydock_agents/core/schemas.py) 定義執行參數與結果；TaskResult.response 是文字。[Runner](../../src/drydock_agents/core/runner.py) 收集退出事實、呼叫 adapter.parse、核對續接 ID。[Adapter](../../src/drydock_agents/core/adapter.py) 將各自的 JSON 或事件串流還原為 WorkerResult。新增的契約位於這條既有路徑，沿用同一個 Runner。

```mermaid
flowchart TD
    CLI[CLI stdin] --> Q[Core 驗證任務與派工參數]
    MCP[MCP start / resume] --> Q
    Q --> A[Adapter 編碼任務並套用固定 Response Schema]
    A --> H[原生 harness 在專用 profile 執行]
    H --> P[Adapter 取回原生終態、答案與診斷]
    P --> V[Core 核對執行結果、session binding 與答案格式]
    V --> T[TaskResult]
    T --> M[Main agent 驗收內容]
    M -->|明確要求補答時 resume| Q
```

## 責任與資料來源

| 資料 | 權威來源 | 決策 |
| --- | --- | --- |
| 本輪問題、必要背景、具體要求 | Main agent | 通用 Request；一句話足以派工。不自動帶入 host 歷史、repo 內容或 skill。 |
| answer、artifacts | Worker | 固定 Response Schema 由 Core 產生並傳入。只有通過格式驗證的物件可當成結構化答案交付。 |
| 回合終態、session、使用量、退出事實 | Harness、程序與 Runner | 由 adapter 解析原生事件、Core 合併結果。Worker 文字不能宣告自己成功、授權、失敗來源或 session ID。 |
| 內容品質、成果驗收、是否重做 | Main agent | 對照任務要求與實物判斷。必要時用同一個 session 明確指派下一輪。 |

## 對外結果

1. **正常交付**：原生回合完成、程序成功、binding 有效且答案符合 schema。completed 表示可交付，並不背書內容正確。
2. **未取得合約要求的完整答案**：區分 timeout、中斷或觀察遺失、已完成但答案格式無效。保留可得的原文或部分回答、可信的 binding 和 workspace；格式錯誤指出欄位。觀察端失聯時，host 只能報告結果未知。
3. **執行失敗**：本機 harness 與上游 API 共用同一大類。有可靠證據才指出來源或對應 remedy；讓 main agent 同時看到原生錯誤與 Drydock 的判讀。

無效請求、停用的 backend、MCP 缺 Tasks 等是派工前拒絕，維持原入口的錯誤語意。MCP handle 是受理通知；CLI 的退出碼、MCP 的任務生命週期與 TaskResult 的業務結果各自保留。格式驗證不讀取或執行 worker 回報的 artifacts，不增加權限、不調高 effort、不重試。

## 設計取捨

固定 schema 隨程式版本發行，兩個入口都不提供自訂 schema 開關。採用小型物件與基本型別，降低在不同模型和原生 harness 上的差異。若原生版本拒絕 schema，該輪明確失敗；靜默改回純文字會讓同一個 completed 有兩種含義。驗收需量測新舊派工的工具與上下文差異，尤其 Claude 結構化輸出機制能否與既有 dry 工具限制共存。
