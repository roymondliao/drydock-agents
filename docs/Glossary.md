# Dry-Mode Worker 術語表

本文件定義設計討論中使用的名稱。提到 CLI 時，寫出 `dry-worker` CLI 或具體的 harness CLI，例如 `codex exec`。任務欄位與操作名稱沿用[設計文件](./Dry-Mode-Worker.md)。

## 角色與執行環境

| 術語 | 在本專案中的意思 |
| --- | --- |
| Main agent（派工方） | 撰寫任務書、審查 patch，並決定要求修改、合併或丟棄的 agent。 |
| Worker（實作方） | 接受一個 task、在專屬 worktree 實作並回覆 review 的 agent。「同一個 worker」指續接該 task 綁定的原生 session。 |
| Agent harness | 驅動模型、提供原生工具並管理對話的軟體，例如 Claude Code、Codex、Antigravity CLI。Pi、OpenCode 是未來可接入的 harness。 |
| Main-agent host（簡稱 host） | 承載 main agent 的應用程式或執行環境，也是派工 plugin 的安裝位置。例如在 Claude Code 裡派工給 Codex，host 是 Claude Code。 |
| Orchestrator | 以程式安排任務並呼叫 runner 的一方。例如自建的 Python 服務可直接匯入 runner。 |
| Dry mode | Worker 的工具與上下文配置。保留讀寫檔案、搜尋、sandbox shell 等原生能力，依任務開啟 web，停用額外的 plugins、skills、MCP 工具與 memory。Worker 在此模式會實際修改 worktree。 |
| Sandbox（沙箱） | 限制行程可存取的檔案、網路等資源的執行邊界。討論權限時須指明是 host sandbox 或 worker sandbox。 |

## 派工入口與執行元件

| 術語 | 在本專案中的意思 |
| --- | --- |
| 對外介面層（Interface layer） | 呼叫端操作 runner 的入口總稱。MCP server 對 agent host 提供工具，`dry-worker` CLI 對 shell 提供命令，Python API 對匯入套件的程式提供函式。三者共用 runner 的任務操作與狀態。 |
| `dry-worker` CLI | 本專案規劃給終端機、腳本與 CI 使用的命令列入口。它將任務操作交給 runner，再輸出結果與退出碼。 |
| MCP server | 透過 Model Context Protocol 將 runner 的任務操作提供給 host 的入口。Host 可以送出任務，再用 `get` 取得結果。 |
| Python API | 套件公開的 Python 函式。呼叫端透過 `import` 匯入後，可在自己的行程中直接呼叫任務操作。 |
| Runner（runner core） | 三種入口共用的任務管理程式。管理 worktree、worker 行程、session 綁定與驗證結果，依 main agent 的決定收尾。 |
| Backend（`backend`） | 任務用來選擇 worker harness 的識別值，例如 `backend=codex`。Runner 用這個值查找對應的 adapter。 |
| Backend discovery（本機 backend 偵測） | Runner 在派工前檢查本機的 harness CLI 執行檔、版本與對應 adapter，以便呼叫端選擇 backend。「可選」表示 CLI 與 adapter 相容，模型授權與任務設定另在啟動 worker 時驗證。 |
| Worker adapter（簡稱 adapter） | 對接一種 harness 的程式碼。它驗證該 harness 的設定、組出首次啟動或續接的參數，並解析原生輸出與錯誤。 |
| Harness CLI | 各家 harness 自己提供的命令列介面，例如 `codex exec` 或 `claude -p`。Runner 依 adapter 給的參數呼叫它來執行 worker。 |
| Subprocess（子行程） | Runner 啟動 harness CLI 時建立的作業系統行程，以 PID 識別。每次續接可以建立新的子行程。 |

例如，main agent 透過 MCP 指派 Codex worker 時，host 呼叫 MCP server，server 將任務交給 runner。Runner 選用 Codex adapter 組出參數，再啟動執行 `codex exec` 的子行程。這條路徑直接共用 runner，過程中只呼叫了 Codex 的 CLI。

## 任務、對話與審查

| 術語 | 在本專案中的意思 |
| --- | --- |
| Task／任務書 | Task 是從 `start` 到 `close` 的派工單位。任務書是其中的 `task` 欄位，描述工程目標、工作範圍與完成標準。 |
| Task ID（`task_id`） | Runner 提供給呼叫端的任務識別碼。Main agent 用它送出 review，runner 用它查回 backend、worktree 和原生 session ID。 |
| Worker session／session ID | Session 是 harness 保存的 worker 對話，session ID 是 harness 用來續接該對話的識別碼。PID 可隨輪次改變，該 task 仍綁定同一個 session。 |
| Worktree／branch／patch | Worktree 是 worker 編輯檔案的獨立 Git 工作目錄，branch 是該任務使用的分支，patch 是交給 main agent 審查的變更內容。 |
| Workspace | Runner 指定給 worker 的任務 worktree。Worker 在首次實作與後續修訂時，均可讀寫其中整個 codebase。 |
| 受審版本（`review_commit`） | Runner 在執行驗證前提交該輪候選內容所取得的本機 Git commit SHA。Main agent 以它和 `base_commit` 的差異審查 patch，runner 以它關聯驗證與核准紀錄。 |
| Review／reply／round | Review 是 main agent 的審查決定與 comments。Reply 是 worker 依 comment ID 給的回覆。Round 表示目前的迭代輪次。 |
| `verify`／checks | `verify` 是 runner 對候選 SHA 執行的必要測試階段，涵蓋任務需求與 repo 既有回歸測試。Checks 是 runner 記錄的測試結果。 |

## Skill 與設定

| 術語 | 在本專案中的意思 |
| --- | --- |
| Skill／plugin | 派工 skill 是寫在 `SKILL.md` 的工作方法，說明如何拆任務與做 review。Plugin 是依 host 原生機制安裝、更新、移除該 skill 的發行套件。 |
| Dry config | 各 adapter 將 dry mode 的工具政策套用到所屬 harness 時使用的設定，例如停用 worker 自動載入的 plugin。 |
| Model（`model`） | Worker 使用的模型，以所選 backend 可辨識的 model ID 指定。 |
| Reasoning level（`effort`） | 對選定模型要求的推理投入等級。討論設定欄位時使用 `effort`，可用值依 harness 與模型而異。 |
| 模型清單（`models.toml`） | 各 adapter 規劃隨附的能力快照，記錄已知的 model ID 和 reasoning levels。帳號當下的可用選項優先採用即時查詢結果，使用者要選哪一組則由任務或 runner 預設值指定。 |
