# dry-worker 問題紀錄

在 trading repo 以 dry-worker 執行 `changes/20261204_simulation_report_payload/` 的 TASK 時發現的問題。每個問題一個檔案，記錄發生條件、過程與證據，供在 drydock-agents repo 修正時重現。

## 環境

| 項目 | 值 |
| --- | --- |
| 日期 | 2026-12-04 |
| Host | Claude Code（MCP 呼叫 `dry-worker` 的 `start`／`resume`） |
| dry-worker skill | `roymondliao/drydock-agents` commit `229b8e7`（見 trading repo `skills-lock.json`） |
| Backend | agy 1.5.24，model `gemini-4-neon-medium`，effort `medium` |
| 其他 backend | codex 0.174.0（enabled）、claude 2.1.336（disabled） |
| OS | macOS（Darwin 25.6.0），git 為 `/usr/bin/git`（Command Line Tools shim） |

## 問題列表

| 編號 | 標題 | 嚴重度 |
| --- | --- | --- |
| [BUG-001](BUG-001-agy-ends-without-answer-after-permission-denial.md) | agy 的工具權限被拒後，session 直接結束、沒有最終答覆；Drydock 只回報 JSON 解析錯誤 | 高：整個 round 的結果遺失 |
| [BUG-002](BUG-002-permission-warning-points-to-wrong-step.md) | `tool_permission_denied` 警告指向錯誤的步驟與工具 | 中：誤導診斷 |
| [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md) | agy sandbox 內不能執行 git，pre-commit 與依賴 git 的測試失敗；pre-commit log 寫到 worker 不能讀的目錄 | 中：worker 無法完成 repo 要求的檢查 |
| [BUG-004](BUG-004-answer-html-escaped.md) | worker 答覆中的 `&` 被轉成 `&amp;` | 中：答覆中的指令被改寫 |
| [BUG-005](BUG-005-resume-result-round-null.md) | `resume` 的結果 `round` 為 `null` | 低：影響追蹤 |
| [BUG-006](BUG-006-agy-worker-can-write-git.md) | agy worker 可以寫入 worktree 的 `.git`（調查時發現，不在原報告內） | 中：`.git` 的改動無法 review |

## 定案（2026-12-05）

原則：worker 只負責處理 task，它做的一切都由 main agent review；worker 只能做授權範圍內的事（讀寫授權的目錄、執行 host 宣告的指令）。Drydock 只在流程與 native harness 提供的設定上做接近 dry mode 的處理，native harness 本身的行為不在範圍內。

| 編號 | 結論 | 處理 |
| --- | --- | --- |
| [BUG-001](BUG-001-agy-ends-without-answer-after-permission-denial.md) | 根源是 agy 的設計（headless 下 ask 自動拒絕並結束這一輪），由 browser 模式的 `--mode=accept-edits` 觸發；Drydock 沒有讀出 `denied_actions`、stderr 與 ERROR step | 修 Drydock：回報被拒的工具、路徑與原因；browser 模式不完全開放讀取，範圍外的讀取盡量成為「拒絕並繼續」；不自動 resume |
| [BUG-002](BUG-002-permission-warning-points-to-wrong-step.md) | Drydock 以關鍵字比對工具輸出；測試用的是假的錯誤格式 | 修 Drydock：依 `state: ERROR` 與 `permission check failed for <tool>` 判斷，sandbox 失敗另用錯誤碼；與 BUG-001 一起修 |
| [BUG-003](BUG-003-git-unusable-in-agy-sandbox.md) | git、pre-commit 不在 worker 的授權範圍內；sandbox 拒絕讀取是 native 行為 | 不修；pre-commit 這類檢查由 main agent 執行 |
| [BUG-004](BUG-004-answer-html-escaped.md) | `&amp;` 是 Claude Code 把 MCP Task 結果放進通知時加上的；Drydock 的輸出正確 | 不修（不在 Drydock 範圍） |
| [BUG-005](BUG-005-resume-result-round-null.md) | `round` 是刻意設計，但沒有提供任何資訊 | 移除 `round` 欄位 |
| [BUG-006](BUG-006-agy-worker-can-write-git.md) | Drydock 給的 `write_file(<worktree>)` 涵蓋 `.git`；Claude、Codex 有 native 保護，agy 沒有 | 修 Drydock：加上 `deny write_file(<worktree>/.git)` |

修正順序：BUG-001 與 BUG-002（同一段解析程式）→ BUG-006 → BUG-005。

以下〈分析〉是原報告的內容，保留作為紀錄；結論以上表與各 BUG 文件的〈調查結果〉為準。

## 分析

建議的修正順序：BUG-001 → BUG-004 → BUG-003 → BUG-002 → BUG-005。

### BUG-001、BUG-002、BUG-003 是同一串事件

TASK-001 第 1 輪（session `2aa9f9ff-663d-47f1-9f44-01d6f18eb645`）中，這三個問題接連發生：

```text
worker 執行 pre-commit
  → sandbox 擋住 git（BUG-003）
  → pre-commit 失敗，log 寫在 ~/.drydock-agents/agy/.cache/
  → worker 去讀這個 log，路徑在授權範圍外，被拒絕
  → session 直接結束，沒有最終答覆（BUG-001）
  → Drydock 只回報 JSON 解析錯誤；權限警告指向錯誤的步驟與工具（BUG-002）
```

修好 BUG-003 可以避開這次的觸發點，但根本問題在 BUG-001：只要任何一次工具權限被拒絕，整輪的結果就會遺失。這次 worker 做了大約 280 秒的實作，host 卻拿不到任何答覆。

### 各問題的歸屬與確定程度

| 問題 | 可能出在哪裡 | 已確認的事實 | 尚未確認 |
| --- | --- | --- | --- |
| BUG-001 沒有最終答覆 | agy 的 planner loop，或 Drydock 處理 agy 輸出的方式 | transcript 在權限拒絕那一步之後就結束，沒有任何模型回應；agy exit code 0、輸出為空 | agy 是否在非互動模式下遇到拒絕就停止；同一時間有一則背景通知沒送達，兩者是否有關 |
| BUG-004 `&` 變成 `&amp;` | agy 輸出最終答覆的過程，或 Drydock 解析輸出的過程 | transcript 中 `finish` 的參數是原始的 `&&`；兩個 session、`start` 與 `resume` 都重現 | 要看 agy 的原始 stdout 才能判斷是哪一邊；`<`、`>` 是否也會被轉換 |
| BUG-003 git 不能用 | sandbox profile | worker 讀 `/var/db/xcode_select_link` 被拒；host 上 git 正常 | sandbox profile 是 Drydock 產生還是 agy 內建 |
| BUG-002 警告指向錯誤步驟 | Drydock 產生警告的邏輯 | 回報的工具與步驟都錯；真正被拒的 `read_file` 沒有出現在任何警告 | 推測是用字串比對工具輸出，尚未讀原始碼確認 |
| BUG-005 `round: null` | Drydock 的 resume 結果 | `start` 回 1，兩次 `resume` 都是 `null` | codex backend 是否也一樣 |

### 修正方向

- **BUG-001**：Drydock 無法改 agy 的行為，但可以分三層處理：
  1. 偵測「最後一步是權限錯誤、之後沒有模型回應」，回報專屬錯誤碼，`detail` 附上被拒的工具與路徑。
  2. 輸出為空時，從 transcript 找出最後的模型回應或 `finish`，當作部分結果回傳。
  3. 自動 resume 一次，只要求 worker 產生最終答覆。這會讓 Drydock 自行多送一輪，要不要做是設計決定。
- **BUG-004**：最容易修，影響卻不小。答覆中的指令被改寫後，host 如果照抄就會執行錯的指令。比對 agy 的原始 stdout，就能確定轉換發生在哪一邊。
- **BUG-003**：讀取 `/var/db/xcode_select_link` 與 `/Library/Developer/CommandLineTools` 都是唯讀，風險不高。需要決定的是 worker 能不能寫 worktree 中的 `.git`：
  - pre-commit 只需要 `git rev-parse` 這類讀取。
  - git 一旦能執行，worker 也能 commit。目前只靠 task 文字禁止 worker 執行 `git commit`，沒有機制擋住。
  - Unix socket 被擋可能是刻意的限制；若是，文件應說明 worker 不能跑需要 socket 的測試。
- **BUG-002**：改成比對 agy 的權限拒絕事件（step 狀態為 `ERROR`，錯誤以 `permission check failed for <tool>` 開頭）。sandbox 造成的指令失敗另用一個錯誤碼。
- **BUG-005**：讓 resume 結果的輪次遞增；若是刻意設計，在文件說明原因。

### Host 端的暫時做法

這次在 trading repo 的處理方式是要求 worker 不跑 pre-commit、每輪都要給最終答覆，並由 host 執行 pre-commit、git 與全量測試。這只是繞過問題，沒有修正。

成本計價修正的 TASK-005 也曾在跑了約 42 分鐘後回傳空回應，但當時沒有保存 transcript，無法確認和 BUG-001 是同一原因。

### 下一步

在 drydock-agents repo 讀原始碼，確認 BUG-002、BUG-004、BUG-005 實際出在哪一層，並把上表「尚未確認」的項目改成確認的結果。
