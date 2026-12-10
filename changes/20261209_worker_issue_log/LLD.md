# LLD：Worker 問題通報

[需求與 workflow](README.md) · [系統設計](SYSTEM_DESIGN.md)

本設計指定建立與追加兩條可實作的路徑。檔案定位以下採系統設計提出的 UTC 月份目錄；分層與保存期限仍待確認。兩者集中在儲存層，呼叫端只保存建立時取得的 `report_id`。本版沒有週期性清理工作。

## 模組與操作

| 位置 | 介面與責任 |
| --- | --- |
| 新增 `src/drydock_agents/core/issue_logs.py` | 提供 `create_report(payload)`、`add_report_update(payload)` 兩個同步操作。輸入為解碼後的物件，成功回傳 `ReportReceipt(report_id, path)`，失敗拋出帶錯誤代碼和欄位明細的 `ReportError`。請求型別、Markdown 格式化與檔案操作可先放在同一模組。 |
| `interfaces/cli.py` | 註冊 Typer 群組 `report-issue`，無子命令時由 callback 執行建立，`add` 子命令執行追加。設 `invoke_without_command=True`、`no_args_is_help=False`；有子命令時 callback 不讀 stdin。 |
| `interfaces/mcp_server.py` | 在 `make_server` 註冊兩個前景工具 `report_issue`、`add_issue_update`。分別呼叫上述 core 操作，阻塞的鎖與檔案 I/O 交給同步工具執行緒或 `asyncio.to_thread`。 |
| dry-worker 的 `SKILL.md`、`reference/cli.md`、`reference/mcp.md` | 說明四題、回傳值、補正方式及追加時如何使用識別碼。以一次建立後跨入口追加為例。主動提示填報的時機仍是需求待定事項。 |

兩個操作只依賴帳號所在的儲存目錄，不建立 Runner、派工、載入 backend 偏好或驗證原生 CLI 是否存在。MCP 可沿用現有 server 的啟動流程，但工具呼叫本身不向 runner 查詢。即使原生 session 建立失敗，main agent 也能通報。

## 資料契約

建立使用 `CreateReport`，追加使用 `AddReportUpdate`，兩者共用 `EvidenceLocation`。頂層及 evidence 都接受 JSON object，採嚴格型別並拒絕未知鍵。文字欄位可沿用 `core/schemas.py` 的 `WorkerText`：以去空白後的值判斷非空，保存原始 UTF-8 內容。JSON 的 `null`、空字串與省略欄位是三種不同輸入。

| 欄位 | 建立 | 追加 |
| --- | --- | --- |
| `report_id` | 由儲存層產生，輸入此鍵視為未知欄位 | 必填，須符合下節的完整識別碼格式 |
| `what_happened`、`impact`、`action_taken` | 各為必填文字；第三題可填「尚未處理」 | 可省略；有提供即須通過相同驗證。顯式 null 無效 |
| `evidence_location` | 必填 `EvidenceLocation` | 可省略；提供時須是完整物件，不接受 null 或只更新一個內部鍵 |

`EvidenceLocation.backend` 是該次呼叫或嘗試使用的 backend 名稱（非空文字）；允許通報已停用或無法使用的 worker。`session_id` 是必須出現的鍵，有值時照錄 Drydock 的原生 session ID（沿用 `native_session_id` 的 UUID 格式檢查）。沒有取得時明確填 null，並在非空文字 `reference` 說明原因或已有線索。已有 session 時 `reference` 可省略。此欄只作證據引用，不檢查本機是否仍有該 session 或檔案。

追加至少須提供四題中的一題。驗證器以輸入的鍵集合判斷是否提供，避免把 null 當作省略。若一題的物件本身缺失，回報該題；若存在且是物件，才列出其內部錯誤。對照原始輸入檢查「session_id 為 null 時須有 reference」與「至少一題」，合併所有相互獨立的可辨識錯誤。即使其他欄位型別錯誤，也應保留這些檢查結果。整批通過驗證後才解析目的目錄或取得鎖。

### 回傳與錯誤

成功回傳兩個字串鍵 `report_id`、`path`，後者為該帳號下實際檔案的絕對路徑。建立與追加的成功物件完全相同。以下是缺少第二題、第四題有 backend 卻漏填 session_id 的回覆範例：

```json
{
  "error": {
    "code": "invalid_report",
    "message": "Check the report fields and submit again.",
    "fields": [
      {"path": "impact", "reason": "required"},
      {"path": "evidence_location.session_id", "reason": "required"}
    ]
  }
}
```

| 代碼 | 使用時機 | CLI 結束碼 |
| --- | --- | --- |
| `invalid_report_input` | stdin 無法解為 UTF-8 或無法解析一個完整 JSON 值 | 2 |
| `invalid_report` | JSON 已解碼但不是物件、缺欄位、型別／格式錯誤、空白文字、未知鍵或空的追加 | 2 |
| `report_not_found` | 識別碼合法，但對應報告或其目錄不存在 | 1 |
| `report_storage_failed` | 權限、非法檔案類型、鎖或 I/O 失敗 | 1 |

錯誤一律包含 `code`、可讀的 `message` 與 `fields`；非欄位錯誤的 fields 為空陣列。欄位路徑採點號分隔，整份輸入用 `$`。各錯誤使用穩定原因（如 `required`、`wrong_type`、`blank`、`invalid_format`、`unknown_field`、`at_least_one_question`）。只呈現原因與位置，避免在錯誤中複製整份通報；不可直接輸出含原始 input 的 Pydantic 錯誤。多欄位案例依欄位集合驗收。

CLI 成功用既有 `_json` 輸出收據並以 0 結束；上述錯誤以 JSON 輸出至 stdout，stderr 可附簡短訊息。報告的驗證保留完整錯誤清單，避免經目前 worker 驗證的單筆診斷轉換遺失欄位。MCP 以 `structuredContent` 交付相同物件，操作失敗設定工具結果 `isError=true`。JSON-RPC 或 CLI 選項等傳輸層錯誤沿用各自入口的既有處理。

MCP 的 `tools/list` 公開頂層具名欄位，不多包一層 `payload`。建議以 FastMCP 的 `Tool.run(arguments)` 接原始參數物件，並以共用請求模型提供工具的 parameters schema；如此能保留「未提供」資訊並自行彙整欄位錯誤。工具設定為前景寫入，沿用 `ToolResult(structured_content=..., is_error=...)`。驗收須經真實 `tools/call`，確認即使缺少多個欄位，也能得到逐欄原因。維持現有 start／resume 的 Tasks 協商及工具清單中其他項目的行為。

## 檔名與 Markdown

每次建立取一次 UTC 時間，精度到秒；短碼取 `uuid4().hex[:12]`。例如 `20261210T081530Z-4bc9a27e12af` 是 report_id，月份由其中的建檔時間決定。追加用 ASCII 全字串匹配 `[0-9]{8}T[0-9]{6}Z-[0-9a-f]{12}`，並驗證日期與時間存在，再由日期推導目錄；不接受斜線、絕對路徑、檔案副檔名。報告建立於十二月，一月追加仍使用十二月路徑。

以下為呈現範例；日期、ID、證據說明均為示意。

```markdown
# Bug report 20261210T081530Z-4bc9a27e12af

## 1. 發生了什麼？
> 呼叫 start 時原生程序無法啟動。

## 2. 造成什麼影響？
> 原定的測試未執行。

## 3. main agent 如何處理？
> 已保留 CLI 回覆，等待查證。

## 4. 這個問題的原始紀錄在哪？
- backend: codex
- session_id: null
- reference:
  > 尚未取得 session；可回查本次呼叫的 stderr。

## 補充 2026-12-10T08:42:00Z

### 3. main agent 如何處理？
> 已確認該帳號的專用 profile 尚未初始化。
```

render 時固定使用需求的四題順序與編號，追加僅排出收到的題目。自由文字逐行置於 Markdown 引用區塊，空行也加引用符號，以保留多行命令、段落及使用者輸入的標題層次；backend 與 ID 以單行識別值輸出（backend 禁止換行）。結構性換行使用 LF，檔尾保留換行。追加只在既有位元組後接上分隔空行、補充時間與新區塊，不重排、不解析先前 Markdown。時間取於取得寫入鎖後，同秒的兩筆補充按檔案內順序閱讀。

## 儲存與並行

建議以 `profiles.profile_root() / "bug-reports"` 為根。下列目錄操作採本專案現有的本機 POSIX 模式。測試替換帳號根目錄，避免觸及開發者的真實報告。

1. **開啟目錄。** 建立時按需產生專用根及月份目錄（0700）；追加遇到不存在的根、月份或報告直接回報找不到。依 `profiles.private_directory` 的擁有者與權限規則檢查，實際存取使用已驗證的目錄描述符及相對檔名，拒絕跟隨符號連結。報告與暫存檔均為此帳號擁有的私有一般檔案（0600）。
2. **取得互斥。** 對穩定的 `bug-reports/` 目錄描述符取得排他 `flock`，涵蓋選擇檔名、讀取舊版、產生／寫入新版與發布。所有 CLI/MCP 寫入均取得同一把跨程序鎖。報告建立頻率低，採一把鎖可避免管理 per-report 鎖檔。鎖失敗回報儲存錯誤。
3. **建立。** 在鎖內選 ID，對應檔名已存在就換短碼；在同一月份目錄以 exclusive create 建立私有隨機暫存檔。寫入完整 UTF-8、flush 並 fsync 後，以不覆寫的原子操作發布（例如將暫存檔 hard link 至最終檔名）。若發布時遇到撞名，保留已有檔案並換 ID，同步重新渲染內文的報告標題。
4. **追加。** 在鎖內重新定位並開啟既有檔案，檢查一般檔案、擁有者與私有權限；遇到連結或不安全目標回報儲存錯誤。將已開啟報告的內容複製至同目錄私有暫存檔，接上新區塊，flush、fsync 後以原子 replace 發布。鎖定目錄而非被替換的檔案，第二個寫入者取得鎖後會讀到第一筆補充。
5. **結束。** 關閉描述符，在 finally 清除本次未使用的暫存名稱並釋放鎖，成功後才回傳收據。發布前程序被終止，讀者只能開到先前的完整報告或找不到該報告；硬中斷留下的隱藏暫存檔不構成報告。發布後若傳輸中斷或呼叫端取消，寫入可能已完成；重試前核對本機檔案，首版沒有跨請求去重承諾。

鎖協調由本模組執行的寫入；外部編輯器或使用者同時手動移動／刪除檔案不受此鎖協調。證據 reference 僅作文字，不開啟其中的路徑。首版不複製原生 transcript、上傳報告或背景刪檔。Markdown 來自自由填報，維護者應將內文視為待查證資料。

## 驗收矩陣

| 測試位置（建議） | 案例 | 必須觀察的結果 |
| --- | --- | --- |
| `tests/unit/test_issue_logs.py` | 完整建立、各題單獨追加、多行與 Unicode | ID／絕對路徑符合格式，四題順序和原文可讀；比對追加前的完整位元組仍是新版前綴。 |
| 同上 | 漏填多欄、未知鍵、空白、null 與省略、錯誤巢狀型別、空追加 | 同一輸入取得所有適用的路徑與原因；驗證失敗時尚未建立根目錄或更動舊檔。 |
| 同上 | session 建立失敗、reference 指向已消失的暫存檔 | 明確 null 且有說明可成功；正常 UUID 可在沒有 backend 執行檔時通報。 |
| 同上 | 固定時鐘、強制首個短碼撞名、跨月追加 | 原檔保留，新收據的 ID 與內文一致；追加只更新原月份的報告。 |
| 同上 | 符號連結、不安全權限、無效 ID、合法 ID 未建檔、發布前注入 I/O 錯誤 | 回報對應錯誤；不讀寫根外檔案，無半份報告，先前內容完整。 |
| `tests/integration/test_issue_logs.py` | MCP 建立 → CLI add，以及 CLI 建立 → MCP add，兩程序共用 fixture 帳號 | 兩個入口取得同一收據；只新增一份報告。MCP 可直接 tools/call，不需 task handle。 |
| 同上 | 兩入口送出相同無效輸入；CLI 額外測無效 UTF-8 與 JSON | 比對 errors 的欄位集合、CLI 結束碼及 MCP 工具失敗旗標；驗證錯誤後更正重送成功。 |
| 同上 | 以屏障同步啟動兩個獨立程序追加不同內容；發布前中斷寫入者 | 兩個成功補充各出現一次；中斷後下一個程序可取得鎖，原報告完整。 |
| 現有 `tests/integration/test_mcp.py` 與 skill 參考文件 | 核對新工具清單、schema、文件命令，再跑既有派工案例 | 新工具可發現；start／resume 仍按原協定執行。 |

以現有 `fixture_env`、CLI subprocess 與 stdio MCP fixture 驗證對外契約。整合完成後執行全庫 pytest 與 pre-commit。若目錄提案更動，須同步調整儲存定位與路徑測試；欄位驗證、Markdown 與跨入口契約仍可獨立驗收。
