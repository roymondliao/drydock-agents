# LLD：worker Request → Runner → worker → Response

## 1. 欄位與編碼

於 core/schemas.py 增加兩個嚴格 Pydantic 模型。原生輸出 schema 與 Runner 驗證以同一 Response 模型為來源，禁止未知欄位與隱式型別轉換。adapter 不各自維護 schema 副本。

| 模型 | 欄位 | 格式與預設 |
| --- | --- | --- |
| WorkerRequest | task | 必填、非空白 UTF-8 字串；保留原始空白、換行與程式碼。 |
| WorkerRequest | context | 選填文字；未提供時省略。路徑或引用均照字面傳送。 |
| WorkerRequest | requirements | 選填字串陣列，預設空；每項為非空白文字。順序保留。 |
| WorkerResponse | answer | 必填字串，全文保留，可含 Markdown 或程式碼。 |
| WorkerResponse | artifacts | 必填字串陣列，可空；每項代表 worker 聲明的產物路徑。不得據此自動開檔、解析連結或宣稱檔案存在。 |

首輪及續接均以同樣的物件派工，例如：

```json
{"task":"比較兩種部署方案","context":"新舊服務會共存一週","requirements":["列出兩個相容性風險"]}
```

內建 Response Schema 的有效約束為：

```json
{
  "type": "object",
  "properties": {
    "answer": {"type": "string"},
    "artifacts": {"type": "array", "items": {"type": "string"}}
  },
  "required": ["answer", "artifacts"],
  "additionalProperties": false
}
```

Core 將本輪 WorkerRequest 編碼為一個 JSON 物件作為訊息內容，省略未給的選填資訊。agy 再以原生 user event 承載該文字。backend、model、effort、web、timeout、session_id 和 workspace 屬於執行選項，不塞入模型 prompt。resume 只序列化當輪任務。

## 2. 入口與相容性

- CLI 的 start/resume 預設仍接收 UTF-8 stdin 至 EOF，整段作為 task；新增明確的 `--input-format json` 以接收完整 WorkerRequest。不能猜測以大括號開頭的純文字為 JSON。`--json` 繼續控制輸出，兩個選項可並用。保留開著 stdin 時對不可用 backend 提早拒絕的行為。
- MCP 保留既有工具名稱、必填的 task、backend 與既有 resume binding，新加選填 context、requirements。工具輸入 schema 來自 Core。兩端使用同一驗證函式與欄位診斷，未知欄位報出欄位且不回顯值，非法輸入不得啟動 worker。MCP 依原有 required Tasks 受理流程交付結果。未宣告 Tasks 能力時先拒絕該請求，維持取消、EOF 與結果未知的契約。
- 成功時 TaskResult 新增 `structured_response` 物件，既有 `response` 字串映射到其 answer，CLI 文字模式繼續顯示全文。CLI JSON 與 MCP 終態結果都輸出同一物件及 artifacts。失敗時 structured_response 為 null；原有 response 可保存能取回的原始最終答覆或部分文字。勿從解析失敗的原文拼造缺失欄位。

## 3. Adapter 與程序邊界

| Backend | 預計傳入 | 原生結果提取及待證事項 |
| --- | --- | --- |
| Claude | 保留 print 與 output-format json，加 `--json-schema <JSON>`，start/resume 一致 | 優先讀原生結構化答案欄位（驗收時確認 structured_output），不可誤取 result 中的說明文字。確認現行 safe mode、工具清單、既有授權能完成兩輪。 |
| Codex | exec 與 exec resume 均有 `--output-schema <FILE>`；沿用 JSONL 與 stdin | 每輪將 Core schema 寫到程序可讀的暫存檔，終態、啟動失敗、取消、逾時均清理。依原生實測識別最終 agent message；不可串接中途 commentary 或從任意一行 JSON 擷取答案。 |
| agy | 保留 stream-json，加 `--json-schema <JSON>` | 1.5.20 將 schema 放入原生 finish 工具；取終態 `result.structured_output`，只有缺少該欄才使用 `result.response` 作候選，交 Core 嚴格驗證。step_update 只供警告與部分文字。resume 核對原 session ID 才送 prompt。[原生實測](ACCEPTANCE.md#agy-原生跨入口驗收) |

旗標來源為本機 Claude 2.1.333、Codex 0.172.0、agy 1.5.20 的 help；上述表格是接線設計，並非六種呼叫都已驗收。實作先記錄各版本實際成功和失敗輸出，核對最終欄位及 CLI 參數位置；可沿用 core/execution.py 的暫存檔生命週期。維持原生 sandbox、policy、權限 hooks 與 profile，不為通過測試開放普遍工具權限。

## 4. 共用結果判定

Adapter 回傳原生終態、候選答案（物件或 JSON 文字）、部分文字、可信 ID、原生診斷與 warnings。Core 依序：

1. 保留程序退出碼或訊號及 timeout/cancel 事實。若觀察中斷且無終態，保留 outcome unknown；MCP 斷線或程序結束後不承諾仍可取回 handle。
2. 核對原生 terminal event。Start 與 resume 回報的 session ID 要通過與 `ResumeRequest` 相同的完整 UUID 驗證，續接時還要與原 ID 一致。無法使用的 ID 回傳為 null。若同時有明確 API 錯誤與非零退出，保留該主因與退出事實。已成功重連的中途事件仍是 warning。
3. 僅在可正常交付的回合驗證候選答案。JSON 文字只解析一次；直接物件驗證一次。不剝 Markdown 圍欄、不從一般文字猜 JSON、不以預設空陣列修補遺漏欄位。非 JSON、缺欄位、型別錯誤或額外欄位回 `status=failed`、`code=response_schema_invalid`，附欄位路徑（例如 `artifacts[0]` 或根節點）、預期格式與原始答覆。保留有效的 session 供 main agent 決定是否補答。
4. 通過後映射 TaskResult 並交付。Core 不檢查回答是否符合自然語言要求，不另外呼叫模型評分，也不自行 resume。

### 診斷契約

沿用 Diagnostic 的 code、message、detail、field、layer、remedy 與 TaskResult 的既有執行欄位；為已執行回合的錯誤增設 `error.category`，取 `incomplete` 或 `execution_failed`。分類為對 main agent 的處置提示，保留既有細分 code 與 status。格式不符、逾時、明確中斷屬 incomplete；harness/API 明確失敗共用 execution_failed。派工前錯誤照舊。Host 失聯時未必有 TaskResult，host 自行報告未知。

先取可信的結構化 code、HTTP 狀態或原生事件，再考慮經驗證的特定文字格式。無可靠細分證據時回 worker_failed。detail 保存相關原生錯誤訊息（遮蔽憑證）；不能用 remedy 取代原文，也不要回傳整個環境或任務 log。Runner 將認證錯誤改為 profile 指引時仍須保留原始 detail。沒有原生訊息時明說只有退出事實。例：401 回傳狀態與原生訊息，建議檢查專用 profile；只有「authentication service connection lost」時不推論使用者登入失效。CLI 文字模式亦須讓人看得到原因及下一步。

原生錯誤文字同時出現在 `response` 時也要遮蔽憑證，包含緊接診斷、符合憑證格式的續行。失敗結果中任何明確 `Authorization` 標頭的值都由 Runner 交付前遮蔽。成功答案及失敗結果中的其他可辨認部分答覆保留原文。

## 5. 驗收矩陣

| 案例 | 預期證據 |
| --- | --- |
| 純文字與結構化 Request | 單行、UTF-8 多行、程式碼、類 JSON 文字、缺 task、型別錯誤；CLI/MCP 對等資料送出相同 worker 訊息。非法輸入零次啟動。 |
| 三家 × start/resume | 以同一 schema 驗證真實原生欄位、有效 session、完整 answer、空與非空 artifacts；分開列出 fixture、原生版本、呼叫、觀察與未驗項。 |
| 不合格式與語意錯誤 | 兩入口對同一缺漏得到相同 code、欄位；額外欄位、錯型別、破損 JSON、純文字不得成功。格式正確但答非所問仍交付，不檢查虛構路徑。 |
| 原生失敗與中斷 | API 401、一般 stderr、啟動失敗、部分回答後中斷、重連成功、binding 矛盾；核對診斷原文、退出資訊、可信 binding、沒有自動重試。 |
| 相容性 | 文字 stdin 至 EOF、文字輸出及 response 字串、required Tasks、取消清理、既有 profile 預設與逐輪選項。用計數器證明只有明確 resume 才啟動下一輪。 |
