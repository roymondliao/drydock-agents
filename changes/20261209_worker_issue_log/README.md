# Feature request：供 main agent 通報 Drydock 使用問題的 bug report

狀態：建立與追加的填報流程已確認；目錄分層與保存期限仍待討論。

[系統設計](SYSTEM_DESIGN.md) · [低階設計（LLD）](LLD.md)

## 目的

main agent 是通報者，Drydock 維護者是讀者。main agent 在各專案使用 Drydock 時，可以針對一個具體問題建立一份 bug report，集中存放在 `~/.drydock-agents/` 下。日後回到 Drydock repo，維護者可以找到原始證據、嘗試重現問題、比較不同專案是否遇到相同行為，並在修正後追蹤是否重現。這些紀錄用於支援 RSI（recursive self-improvement）。

通報時可以先寫下可觀察的症狀，根因由後續查證。即使輪次成功退出，main agent 仍可能在驗收時發現 Drydock 的問題。例如 worker 回報已完成測試，main agent 驗收時卻找不到執行證據。此時能確認的是「缺少證據」，是否真的執行過測試仍待查證。

## 每份 bug report 需要回答的四個問題

| 問題 | 應留下的資訊 |
| --- | --- |
| 發生了什麼？ | 這一題就是問題描述。寫下當時的操作、預期與實際行為。記下已知的觸發條件或操作步驟，例如哪個版本或哪一步操作出現差異。 |
| 造成什麼影響？ | 描述哪項工作受到影響，例如無法驗收、需要人工核對，或多派了一輪。 |
| main agent 如何處理？ | 記錄實際採取的動作、觀察到的結果，以及仍待釐清之處。後續若確認是派工說明有誤，也應能補上這個發現。 |
| 這個問題的原始紀錄在哪？ | 記錄該輪使用的 worker（結果的 `backend`）與原生 `session_id`。若同一 session 有多次續派，可補出問題的輪次、時間或搜尋關鍵字。已知的 log 路徑、行號或 artifact 可作為額外線索。 |

## 已確認的寫入方式

main agent 透過 MCP 工具或 CLI 主動填寫上述四題。兩個入口共用 Drydock 的 logs 模組，由模組驗證內容並產生 Markdown。每份 bug report 各自存為一個 `.md` 檔，集中在使用者的 `~/.drydock-agents/bug-reports/`。四個問題依上表順序作為固定章節，內容可保留換行、命令與證據位置。

## 建立與追加

首版支援建立一份報告，以及用 `add` 把後續查證結果追加到同一份報告。兩個入口使用同一份輸入契約，以下為建議名稱：

| 操作 | MCP 工具 | CLI 指令（JSON 由 stdin 傳入） |
| --- | --- | --- |
| 建立 | `report_issue` | `dry-worker report-issue` |
| 追加 | `add_issue_update` | `dry-worker report-issue add` |

### 填報流程

```mermaid
flowchart TD
    issue{"Main agent 發現的是新問題，還是既有問題的進展？"}
    issue -->|新問題| create["建立報告：填寫四題"]
    issue -->|既有問題| add["追加紀錄 add：帶原 report_id，至少補充一題"]
    create --> submit["透過 MCP 工具參數或 CLI stdin JSON 送出"]
    add --> submit
    submit --> validate{"logs 模組驗證輸入；追加時一併確認原報告存在"}
    validate -->|驗證失敗| correct["回報欄位與原因，main agent 修正後重送"]
    correct --> submit
    validate -->|建立驗證通過| newfile["產生 report_id，將四題依序寫為 Markdown 章節"]
    validate -->|追加驗證通過| append["在原檔末尾加上 UTC 時間與本次補充的題目"]
    newfile --> store["寫入 ~/.drydock-agents/bug-reports/"]
    append --> store
    store -->|寫入成功| result["回傳 report_id 與 path"]
    result --> review["維護者閱讀報告，依第四題的線索回查原始證據"]
```

`report_id` 由 logs 模組在建立報告時產生。建議採用檔名去掉 `.md` 的部分，例如 `20261210T081530Z-4bc9a27e12af`。MCP 與 CLI 都能用這個識別碼追加到同一份報告；CLI 將寫入結果以 JSON 輸出到 stdout。

`session_id` 來自 worker 的原生 harness，與第四題的 `backend` 一起指向執行紀錄。若派工在取得 session 前失敗，main agent 仍可建立報告，並在第四題說明可用的查證線索。

### 必填與錯誤回饋

| 輸入 | 建立 | add |
| --- | --- | --- |
| `what_happened`、`impact`、`action_taken` | 三項各需非空白字串。尚未處理時可在第三題如實寫明。 | 只填有新資訊的題目；有傳入的文字必須非空白。 |
| `evidence_location` | 必填物件。照錄 `backend` 和原生 `session_id`，可加 `reference` 指出輪次或證據位置。若尚未取得 session，明確傳 `session_id: null`，並在 `reference` 說明原因。 | 提供新證據時才傳入；傳入時適用相同規則，讓維護者能辨識這筆證據來自哪個 session。 |
| `report_id` | 由 logs 模組產生。 | 必填。只接受符合檔名規則的識別碼，在報告根目錄內定位既有報告。另須至少補充四題中的一題。 |

例如建立請求缺少 `impact`，而第四題也漏了 `session_id`，驗證結果應一次列出 `impact` 與 `evidence_location.session_id`。這與「已明確說明派工失敗，因此沒有 session」是兩種情況。兩個入口都應回報失敗；CLI 的結束碼為非零。若 add 的識別碼找不到，回報原報告不存在。這些情況都不產生新檔，也不修改既有報告。

### 跨入口驗收案例

先以 MCP 建立一份四題齊全的報告，核對回傳路徑的 Markdown。接著以 CLI 送出以下追加資料，應取得相同的識別碼與路徑，原檔多一筆補充：

```json
{
  "report_id": "20261210T081530Z-4bc9a27e12af",
  "action_taken": "重新執行同一個測試後通過，已將失敗範圍縮小到 worker 的執行環境。"
}
```

反向以 CLI 建立、MCP 追加也應成立。以同一份不完整輸入測兩個入口，應指出相同的缺漏欄位；兩個程序同時追加時，兩筆成功回傳的補充都應留在原報告。

## 儲存規格

### 目錄與檔名

已確認的檔名是 `YYYYMMDDTHHMMSSZ-<id>.md`，由共用 logs 模組產生。建議依 UTC 建檔月份分目錄，形成相對路徑 `YYYY-MM/YYYYMMDDTHHMMSSZ-<id>.md`。根目錄沿用 Drydock 依本機帳號決定的 `~/.drydock-agents/`，在其下建立 `bug-reports/`。例如：

```text
~/.drydock-agents/bug-reports/
└── 2026-12/
    ├── 20261210T081530Z-4bc9a27e12af.md
    └── 20261210T081530Z-d67e9053b8cd.md
```

月份和檔名使用同一個 UTC 建檔時間；補報較早的問題時，事件發生時間可寫在第一題。相同秒數可有多份報告。`id` 取隨機 UUID 的前 12 個小寫十六進位字元，若目標檔名已存在，另產生識別碼重試，既有內容保留。回傳的完整路徑可直接定位報告。

各專案、backend 和入口共用月份目錄，維護者能一次檢視同一期間的跨專案問題。檔名只含模組產生的時間與識別碼。查找問題描述時搜尋第一題即可，填報時無須另擬標題。

### 保存與證據

建議首版採使用者管理的保存期限：報告持續保留至使用者明確刪除。維護者可能隔幾個版本才回頭比對問題，建立新報告、更新 Drydock 或標記問題已修正都不觸發清理。按月分目錄，方便使用者按期檢閱、備份或刪除。這項預設也意味著內容會持續占用磁碟並留在本機，適合只保存必要的通報文字。

第四題的 backend 對應本機帳號的專用 profile `~/.drydock-agents/<backend>/`，維護者可依原生 session ID 回查該 harness 的紀錄。實際檔案布局由各 harness 管理。[Worker profiles](../../docs/Worker-Profiles.md)

原始 session、暫存 log、artifact 各有自己的生命週期；若已知證據會隨 job 清除，應在第四題註明。寫入報告不延長證據保存期限，也不自動複製證據。刪除報告僅影響該 Markdown 檔。

### 寫入與權限

CLI 與 MCP 共用同一個根目錄與命名邏輯。按需建立使用者專用的月份目錄，沿用本專案的本機權限慣例（目錄 `0700`、報告 `0600`）。在完整內容準備好後才發布最終路徑；同秒並行寫入、撞名與寫入中斷都應納入驗收。

## 實作任務

每項任務連同其測試獨立驗收及提交。

| 任務 | 交付內容 | 相依任務 |
| --- | --- | --- |
| [TASK-001](TASK-001-report-contract.md) | 通報資料契約與 Markdown | 無 |
| [TASK-002](TASK-002-report-storage.md) | 本機報告建立與原子追加 | TASK-001 |
| [TASK-003](TASK-003-report-cli.md) | CLI 建立與追加入口 | TASK-002 |
| [TASK-004](TASK-004-report-mcp.md) | MCP 工具與跨入口整合 | TASK-003 |
| [TASK-005](TASK-005-skill-and-acceptance.md) | 填報指引與整體驗收 | TASK-004 |

## 待討論

- 是否按 UTC 建檔月份分目錄，並保留至使用者明確刪除。
- 在 dry-worker skill 中如何說明 main agent 主動填報的時機。介面與欄位名稱見上方提案。
