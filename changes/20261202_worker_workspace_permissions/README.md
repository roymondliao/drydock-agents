# Feature request：逐次派工設定 worker 工作目錄權限

狀態：已實作，原生驗收及待驗組合見 [ACCEPTANCE](ACCEPTANCE.md)

## 需求目的

Main agent 可以在一次派工中指定已授權的專案 worktree，讓 worker 使用原生工具修改檔案，並在取得所需權限時執行專案測試。Drydock 將本輪的目錄與權限轉成各 backend 的原生 CLI 參數。呼叫端可以在不同 repo 之間切換，各專案的絕對路徑隨派工傳入。

## 問題與實測

目前 Drydock 以新建的私有目錄啟動 worker。任務文字可以提供 worktree 路徑，原生 harness 仍依啟動時的有效權限決定哪些路徑可寫、哪些指令可執行。[Runner 工作目錄邏輯](../../src/drydock_agents/core/runner.py#L159)

| Backend | 實測結果 |
| --- | --- |
| Codex | `read-only` 使私有 workspace 和外部 worktree 都無法寫入。pytest 在 fixture setup 找不到可寫的暫存目錄。 |
| Claude Code | 原生 `Write` 可寫私有 workspace。外部 worktree 的寫入與 Bash 執行分別要求核准。 |
| agy | 原生寫檔與 shell 建立暫存目錄皆成功。`kelly-simulation` 的 `.venv/bin/python` 指向 worktree 外的 uv Python 安裝。只加入 worktree 時，看得到符號連結但無法執行。額外加入該安裝目錄後，`python --version` 成功。 |

## 功能需求

1. **逐次派工指定目錄。** CLI 與 MCP 使用一致的請求語意。呼叫端可指定本輪授權的 worktree。需要執行測試時，也可提供獨立的可寫暫存目錄與必要的外部 runtime 路徑。符號連結指向的外部位置由呼叫端另行授權。
2. **透過原生 CLI 傳入授權。** Adapter 在啟動 harness 時傳入本輪參數。專案路徑與本輪權限只用於該次執行。既有 profile 繼續管理原生登入與偏好。未指定 worktree 的任務使用現有私有 workspace 流程。
3. **續接使用當輪授權。** `resume` 維持既有原生 session 與私有 workspace 的綁定。外部目錄的存取依當輪請求和生效的原生及 host 政策決定。
4. **分別驗證寫檔與測試能力。** worker 能寫檔時，呼叫端仍需確認 shell 可以啟動測試執行檔、使用指定的暫存目錄，並在指定的 worktree 執行測試。回報應指出被拒的路徑或操作，並區分 worker 回覆完成與測試完成。

## 原生 CLI 對應

| Backend | 本輪參數與驗證重點 |
| --- | --- |
| Codex | 0.172.0 使用逐輪具名 permissions profile 傳入目前的 worktree 及暫存目錄，省略授權時依原生基準續接。 [Codex permissions profiles](https://learn.chatgpt.com/docs/permissions) |
| Claude Code | 使用 `--add-dir <worktree>` 和限定該目錄的 `--allowedTools` Edit 規則。需要 Bash 時，另提供範圍明確的測試指令權限。 [Claude Code 權限規則](https://code.claude.com/docs/en/permissions) |
| agy | 使用一次性 settings 的精確目錄規則，worktree 與暫存可寫，外部 runtime 唯讀。測試確認執行的直譯器與實際 cwd。 [Antigravity CLI terminal sandbox](https://antigravity.google/docs/sandbox?tab=cli) |

## 設計與實作任務

[LLD](LLD.md) 定義共用欄位、各 adapter 的原生參數、續接與驗收矩陣。

| 任務 | 交付範圍 | 前置任務 |
| --- | --- | --- |
| [TASK-001](TASK-001-core-workspace-access.md) | 共用 request、路徑驗證與 Runner 接線 | — |
| [TASK-002](TASK-002-codex-workspace-access.md) | Codex 寫入範圍及續接替換 | TASK-001 |
| [TASK-003](TASK-003-claude-workspace-access.md) | Claude Code 目錄、Edit 與測試指令 | TASK-001 |
| [TASK-004](TASK-004-agy-workspace-access.md) | agy 目錄、暫存與外部 runtime | TASK-001 |
| [TASK-005](TASK-005-cli-mcp-acceptance.md) | CLI、MCP 與原生驗收 | TASK-001 至 TASK-004 |

## 驗收條件

- [ ] 以 CLI 與 MCP 分別對兩個不同 repo 派工。檢查 native argv、實際寫入位置及生效的路徑範圍。通用 profile 的內容前後一致。
- [ ] 三個 backend 各自在授權 worktree 建立探針檔案，並在指定暫存目錄跑完最小測試。記錄測試工作目錄、指令與退出碼。
- [ ] agy 使用指向 worktree 外的 uv Python。分別驗證只提供 worktree 時的執行拒絕，以及提供已授權 runtime 路徑後從該 worktree 跑完最小測試。
- [ ] 原生或 host 政策拒絕寫檔、暫存或指令執行時，CLI 與 MCP 都有具體診斷。只收到 worker 回覆時，測試仍標示為未完成。
- [ ] 驗證未指定 worktree 的首輪與續接，以及帶外部目錄授權的續接。續接沿用原生 binding 並依當輪授權執行。
