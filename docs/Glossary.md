# Dry-Mode Worker 術語表

本文件定義設計討論中使用的名稱。提到 CLI 時，寫出 `dry-worker` CLI 或具體的 harness CLI，例如 `codex exec`。任務欄位與操作名稱沿用[設計文件](./Dry-Mode-Worker.md)。

## 角色與執行環境

| 術語 | 在本專案中的意思 |
| --- | --- |
| Main agent（派工方） | 提出問題或交代工作、判斷成果，並決定續接、結束或交接的 agent。 |
| Worker（受派方） | 接受一個 task、在授權範圍內執行任務並回覆 main agent 的 agent。「同一個 worker」指續接該 task 綁定的原生 session。 |
| Agent harness | 驅動模型、提供原生工具並管理對話的軟體，例如 Claude Code、Codex、Antigravity CLI。Pi、OpenCode 是未來可接入的 harness。 |
| Main-agent host（簡稱 host） | 承載 main agent 的應用程式或執行環境，也是派工 plugin 的安裝位置。例如在 Claude Code 裡派工給 Codex，host 是 Claude Code。 |
| Dry mode | Worker 的工具與上下文配置。請求讀寫檔案、搜尋、shell 等基本工具及選用的內建 web 工具，精簡附加功能。實際工具與權限依 harness 和 host。 |
| Sandbox（沙箱） | 限制行程可存取的檔案、網路等資源的執行邊界。討論權限時須指明是 host sandbox 或 worker sandbox。 |

## 派工入口與執行元件

| 術語 | 在本專案中的意思 |
| --- | --- |
| 對外介面層（Interface layer） | Main agent 可用的兩個入口。MCP server 提供 host 可呼叫的工具，`dry-worker` CLI 提供 shell 命令。兩者共用 Runner 執行邏輯。 |
| `dry-worker` CLI | Main agent 透過 host 的 shell 呼叫的命令列入口，也可用於本機測試。它將任務操作交給 runner，再輸出結果與退出碼。 |
| MCP server | 透過 Model Context Protocol 將 runner 的任務操作提供給 host 的入口。支援 Tasks 的 host 可在背景跟進任務，將完成結果交給 main agent。 |
| Runner（runner core） | CLI 與 MCP 共用的任務管理程式。管理 workspace 與 worker 行程，交付回覆及原生 session 資訊，依 main agent 的決定收尾。 |
| Backend（`backend`） | 任務用來選擇 worker harness 的識別值，例如 `backend=codex`。Runner 用這個值查找對應的 adapter。 |
| Backend discovery（本機 backend 偵測） | Runner 在派工前檢查本機的 harness CLI 執行檔、版本與對應 adapter，以便呼叫端選擇 backend。安裝、已知版本及派工可用性分開回報。原生 harness 決定登入、模型與權限。 |
| Worker adapter（簡稱 adapter） | 對接一種 harness 的程式碼。它組合該 harness 首次啟動或續接的參數，並解析原生輸出與錯誤。 |
| Harness CLI | 各家 harness 自己提供的命令列介面，例如 `codex exec` 或 `claude -p`。Runner 依 adapter 給的參數呼叫它來執行 worker。 |
| Subprocess（子行程） | Runner 啟動 harness CLI 時建立的作業系統行程，以 PID 識別。每次續接可以建立新的子行程。 |

例如，main agent 透過 MCP 指派 Codex worker 時，host 呼叫 MCP server，server 將任務交給 runner。Runner 選用 Codex adapter 組出參數，再啟動執行 `codex exec` 的子行程。這條路徑直接共用 runner，過程中只呼叫了 Codex 的 CLI。

## 任務、對話與審查

| 術語 | 在本專案中的意思 |
| --- | --- |
| Task／任務書 | Task 是一次由 main agent 發起的委派。「任務書」指 `task` 欄位中的自然語言內容。一句問題或工作描述就可以派工。 |
| Task ID／task handle | MCP Tasks 層提供給 client 的執行識別，用於取得該次背景呼叫的狀態與結果。原生 harness 的 session ID 用於續接對話。 |
| Worker session／session ID | Session 是 harness 保存的 worker 對話，session ID 是 harness 用來續接該對話的識別碼。PID 可隨輪次改變，該 task 仍綁定同一個 session。 |
| Worktree／branch／patch | Worktree 是 worker 編輯檔案的獨立 Git 工作目錄，branch 是該任務使用的分支，patch 是交給 main agent 審查的變更內容。 |
| Workspace | Runner 指定給 worker 的工作目錄。工程流程使用任務專屬的 Git worktree。Worker 在首次實作與後續修訂時，均可讀寫其中獲授權的專案檔案。 |
| 受審版本（`review_commit`） | 工程流程在明確受理驗證後提交候選內容所取得的本機 Git commit SHA。Main agent 以它和 `base_commit` 的差異審查 patch，工程流程以它關聯驗證與核准紀錄。 |
| Review／reply／round | Review 是 main agent 的審查決定與 comments。Reply 是 worker 依 comment ID 給的回覆。Round 表示目前的迭代輪次。 |
| `verify`／checks | `verify` 是工程呼叫端明確發起的候選 SHA 驗證操作，涵蓋任務需求與 repo 既有回歸測試。Checks 是工程驗證的測試結果。 |

## Skill 與設定

| 術語 | 在本專案中的意思 |
| --- | --- |
| Skill／plugin | 派工 skill 是寫在 `SKILL.md` 的工作方法，說明如何派工、取得回覆與追問。Plugin 是依 host 原生機制安裝、更新、移除該 skill 的發行套件。 |
| Dry config | 各 adapter 將 dry mode 的工具政策套用到所屬 harness 時使用的設定，例如停用 worker 自動載入的 plugin。 |
| Model（`model`） | Worker 使用的模型，以所選 backend 可辨識的 model ID 指定。 |
| Reasoning level（`effort`） | 對選定模型要求的推理投入等級。討論設定欄位時使用 `effort`，可用值依 harness 與模型而異。 |
| 模型清單（`models.toml`） | 套件的 `adapters/models.toml` 按 provider 集中記錄 model ID 和 effort 陣列。缺少 model ID 表示能力未知，空陣列表示沒有可調 effort。派工的可用能力由原生 harness 判定。 |
