---
id: LLD-20261126-PHASE-04-HOST-BACKEND-DISPATCH
title: "Phase 4｜在不同 host 派工給可用的 backend Low Level Design"
status: draft
---

# Phase 4｜在不同 host 派工給可用的 backend Low Level Design

## Contract status

本文件整理本階段的執行契約。[System Design](./DESIGN.md) · [需求與驗收](./README.md#驗收條件)

## Codex worker

共用 discovery 根據 runner 的 PATH 回報安裝與版本。Claude、Codex 與 agy 都由同一 registry 選擇 adapter 派工。沿用本機 harness 的登入、sandbox 和設定，模型快照供參考。[Phase 1 discovery](../20261126_phase_01_isolated_response/TASK-001-backend-discovery.md)

| 操作 | Adapter 契約 |
| --- | --- |
| Start | 在 runner 建立的私有 cwd 執行 `codex exec --skip-git-repo-check --json -`，以 stdin 傳入原文。保留 Codex 原生 session，使下一次呼叫可續接。 |
| Resume | 接收上輪結果的 `backend`、`session_id`、`workspace`，由共用 Runner 驗證原目錄。在該 cwd 執行 `codex exec resume --skip-git-repo-check --json <session_id> -`，明確選定原對話。成功時核對回傳的 ID。 |
| 每輪設定 | Start 和 resume 共用 dry 設定，只傳本輪明確要求的 model／effort。依 Codex 原生設定以 `web_search=disabled` 為預設，明確要求 web 時使用 `live`，並保留基本 workspace 工具。以實際工具清單、原生權限及操作結果驗證 plugins、skills、MCP 及其他附加工具的停用範圍。 |
| 結果與診斷 | 從原生 JSONL 事件取得 thread ID、最終回答及可辨識的用量，映射為共用 TaskResult。保留多段文字、警告與退出事實，沿用 start 的 `round: 1` 與 resume 的 `round: null`。缺失或不符的原生 ID、不可用的 workspace、登入失敗各自回報可採取行動的診斷。正常退出且原生 turn 完成時，先前的重連事件作為 warning。最終 turn 失敗或非零退出回傳失敗，保留可解析的部分回答。 |

上表命令列出核心參數，dry 與本輪參數由 adapter 組合。命令形式已對照本機 Codex CLI 0.172.0 的 help。實作時以原生 JSONL fixture 與實際派工驗證輸出及權限。[各家 adapter 的 dry 設定](../../docs/Dry-Mode-Worker.md#各家-adapter-要點與已知陷阱) · [續接與錯誤契約](../20261126_phase_02_session_continuation/LLD.md)

Codex adapter 在同 cwd 以原生 `codex mcp list --json` 查詢有效設定，只取已啟用的 endpoint 名稱。以合併的原生 `mcp_servers` CLI 覆寫逐一設 `enabled=false`，包括名稱含句點的 endpoint。查詢資料只用於當輪組裝參數，原始資料與錯誤輸出均不回報或落盤。列舉失敗會在派工前回報設定錯誤。Runner 不讀取、合併或改寫 Codex 設定，自身不另存原生 session。

Codex dry 關閉插件、apps、hooks 與 skill 指令，設定 `project_doc_max_bytes=0`。原生 0.172.0 的 `prompt-input` 證實專案 `AGENTS.md` 與派工 skill sentinel 消失，全域 `AGENTS.md` 仍可進上下文，因此使用 `permissions.context_filter=partial` 及 `context_limitations`。模型、effort、sandbox、審批和 exec policy 沿用原生設定。輸出未提供可辨識模型 ID 時，Runner 只能回傳呼叫端明確指定的模型，或以 null 表示未知。[Codex 設定參考](https://developers.openai.com/codex/config-reference)

## agy worker

| 操作 | Adapter 契約 |
| --- | --- |
| Start 與 resume | 每輪以 `agy --input-format stream-json --output-format stream-json` 啟動，向 stdin 傳一個 `user` message 後關閉管線。Resume 加 `--conversation <id>`，沿用同一私有 cwd。agy 1.5.18 遇到未知 ID 會建立新對話，因此共用程序管理先讀完整原生 `init`，確認 ID 後才送追問。分塊處理可接收超過 64 KiB 的 init。 |
| 結果 | 使用終態 `result.response` 的完整 UTF-8 文字與原生 `conversation_id`。用量依原生回報，可能是對話累計。程序在終態前失敗時，保留已知 init ID、部分回答與退出事實。ID 互相矛盾或 resume 未確認原 ID 時，不交回錯誤的 binding。 |
| 模型與 effort | 本輪有指定才傳 `--model`／`--effort`。有等級後綴的 ID 與不一致的 effort 由原生 CLI 拒絕，映射為 `unsupported_effort`。模型資料為參考快照。 |
| Dry 與 web | `--disable-slash-commands` 防止擴展任務文字。先從原生唯讀 `/permissions` 取得 CLI 全域 deny，再用單輪 `--settings` 加上 `mcp(*)` deny。Native 同名陣列會取代清單，故合併 CLI 全域 deny，其餘欄位與 scope 交還原生處理。web=false 另加 `read_url(*)` 及 `execute_url(*)` deny。web=true 依原生有效權限，無追加 URL grant。每輪重建覆寫，查不到原生 deny 時拒絕派工。 |
| 原生邊界 | 保留原生登入、執行模式、sandbox、profile 和使用者規則。單輪設定僅存在私有暫存檔，worker 回收後刪除。agy 1.5.x 的 `search_web` 不受 `read_url` deny 影響。額外工具、rules、hooks、skill catalog、plugins 與 MCP discovery／注入沒有可靠的 session 級排除選項，回報 `context_filter=partial`。 |
| 診斷 | 原生 profile 權限拒絕回 `worker_start_failed`，保留最後可採取行動的 `Failed to start:`，提示使用可存取 native agy profile 的 runner。工具的文字與結構化權限錯誤均回警告。 |

[原生 headless 介面](https://antigravity.google/docs/cli/headless/) · [原生設定結構](https://antigravity.google/schemas/v1/settings.json) · [原生權限](https://antigravity.google/docs/permissions?tab=cli)

## Host 入口與派工 skill

在 Claude Code、Codex、agy 各開一個新 host session，記錄 skill 來源與實際呼叫。透過 CLI，host 可將 start 或 resume 丟到背景，從 stdout、退出碼收取該輪結果。需要再追問時使用 CLI 的 `--json` 或 MCP 終態結果取得續接資訊。

透過 MCP，`list_backends` 同步回覆，start、resume 要求 Tasks。每次受理得到獨立的 `taskId`，host 以 `tasks/get` 取得該次完整結果。MCP 已設定但 Tasks 未知時，先送原操作一次。收到 handle 就繼續跟進該次工作。缺能力時的 `-32021` 表示啟動前拒絕；只有允許替代入口時才將同一操作送到背景 CLI。MCP 專項測試記錄實際拒絕。逐 host 記錄當次協商與結果。[Phase 1 的實機觀察](../20261126_phase_01_isolated_response/ACCEPTANCE.md#現版驗收與重現)

## 選用實驗：Skills over MCP

沿用同一份派工 SKILL.md。在測試 host 註冊本機 MCP server（既有 host 設定或 plugin 皆可），停用本機派工 skill 副本。以 FastMCP 4.2 的 skill provider 發布資源，在 Claude Code、Codex、agy 各開一個新 host session，逐項記錄下列結果。

| 觀察項目 | 證據 |
| --- | --- |
| 發現與讀取 | 記錄 host 版本、實際協定、是否協商 Skills extension、能否透過 skills/list 或一般 MCP resource 找到並讀取 skill。未揭露的能力標成未知。 |
| 實際使用 | 在測試 session 僅提供 MCP 來源的派工指引。提出一則自然語言任務，觀察 host 是否讀取指引、呼叫 dry-worker 工具並拿到全文，再核對 worker 有效工具與上下文。 |
| 發行決定 | 逐 host 記錄結果。能可靠使用 MCP 來源的 host 才考慮採用；其餘沿用原生 plugin 隨附的 skill。以專案已鎖定的 FastMCP 版本執行實驗，記錄實際可用的 skill 取得方式。 |

本實驗獨立於三個 host 的原生 plugin 派工驗收。[官方 Skills over MCP](https://gofastmcp.com/docs/servers/skills)

## Validation matrix

| 驗證情境 | 檢查內容 |
| --- | --- |
| 接入 Codex worker | 對 Claude 與 Codex 測首輪提供限制、次輪引用前文，核對全文、原生 ID、cwd、每輪 web 切換與省略模型時的行為。失效 ID 與不完整原生輸出各有診斷。 |
| 接入 agy worker | 已登入的 native CLI 首輪與指定 ID 續接、完整 JSON 回覆、每輪 URL 權限、未知對話拒絕與 dry 限制。Fixture 覆蓋大 init、約束後的 stdin、取消與 CLI／MCP 共用。 |
| 從各 host 安裝及派工 | 分別驗證單獨使用 CLI、原生 plugin 指引與支援 Tasks 的 MCP 路徑；記錄不支援 Tasks 時的拒絕與實際採用的替代路徑。核對 main agent 已讀 skill，worker 的有效工具與上下文仍採 dry 設定。 |
