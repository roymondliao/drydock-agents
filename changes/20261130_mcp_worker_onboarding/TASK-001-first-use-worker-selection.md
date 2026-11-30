---
id: TASK-001
title: "首次透過 MCP 派工時選擇 worker"
status: implemented
scope: mcp-worker-onboarding
---

# TASK 001 首次透過 MCP 派工時選擇 worker

## Goal

使用者已將 Drydock MCP 註冊到 main-agent host。第一次要求派工且尚未設定 worker 時，可在支援的 host 中選擇要啟用的 backend。只要確認一次，同一 OS 帳號的 CLI、其他 MCP host、新 session 與重啟後的服務都可沿用。選擇清單與每次派工指定的單一 backend 各有自己的生命週期。

## Design references

- [MCP 2026-07-28 Elicitation](https://modelcontextprotocol.io/specification/2026-07-28/client/elicitation)
- [現有啟用清單與 CLI init 契約](../20261128_phase_05_worker_profiles/TASK-004-init-and-enabled-backends.md) · [共用設定讀寫](../../src/drydock_agents/core/settings.py)
- [MCP 工具與 required Tasks](../../src/drydock_agents/interfaces/mcp_server.py) · [派工 skill](../../plugins/drydock-agents/skills/dry-worker/SKILL.md)

## Proposed workflow

1. **辨識首次使用。** 建議在使用者要求派工時，由 skill 先透過唯讀 discovery 判斷是否需要引導，僅在需要時呼叫一個獨立、非背景的設定工具。設計時定義可機讀的清單來源與設定工具結果，維持既有 `list_backends` 回傳格式相容。server 啟動、host 自動列舉工具與單純查詢皆不開表單。
2. **沿用現有選擇。** 有程序 `DRY_WORKER_BACKENDS` 時直接採用，包括空字串。有磁碟 `enabled_backends` 時直接使用，包括代表全部停用的空陣列。無效設定沿用既有診斷。兩種來源皆未指定時才有首次引導資格。保留舊版直接呼叫 `start`／`resume` 使用手動 profile 的契約；不得僅因缺清單便阻擋既有呼叫者或強制重新設定。
3. **詢問使用者。** 用共用 discovery 列出 PATH 上已安裝且有 adapter 的 backend。依本次請求的 `_meta["io.modelcontextprotocol/clientCapabilities"]` 判斷是否支援 form，包括相容的 `elicitation: {}`。透過 `InputRequiredResult.inputRequests` 送出 `elicitation/create`，以多選 enum 顯示名稱、傳回原生 backend ID。表單明示會修改該 OS 帳號共用的啟用清單。沒有候選項目時提供安裝指引；host 缺少 form 能力時提供 `dry-worker init` 指引。
4. **確認與保存。** 接收 host 在原設定請求帶回的 `inputResponses`，依協定處理續傳狀態。只有有效的 `accept` 且選擇非空時才保存。重新驗證 ID 與可用性；拒絕、取消、無效回答或中斷都不寫檔、不啟動 worker。沿用 CLI 的空選語意，不將略過解讀為永久停用全部。重用共用設定層的目錄鎖與原子寫入；等待回答期間不持鎖。如果另一程序已完成首次設定，保留最新選擇並回報生效清單。重送設定請求應可安全重複處理。
5. **接續原任務。** 設定成功後，main agent 以生效清單選擇符合使用者要求的 backend，再送一次標準 `start`。若指定 backend 未獲啟用，回報使用者。等待選擇期間沒有派工 handle；拿到派工 handle 後只跟進該 handle。保留 `-32021`、取消、結果未知及既有 `resume` binding 的契約。Worker 授權仍由原生 harness 處理，需要登入時交付該 backend 的 CLI 指引。

## Validation and acceptance criteria

- [x] 以實際鎖定的 FastMCP／MCP 套件跑 STDIO 往返，核對 capability、表單、多選 ID、接續回答及取消。分別測「有 form／無 Tasks」和「有 Tasks／無 form」，兩種能力各自判斷。
- [x] 在暫存 OS 帳號第一次接受選擇後，CLI、第二個 MCP server 與重啟後的 server 讀到相同清單。換 cwd、session 或再次派工時不重問。env override、明確停用全部、舊手動 profile 各有回歸案例。
- [x] 計數驗證表單等待、取消、錯誤回答及設定重送時 worker 啟動數為零；成功接續原任務後只啟動一次。覆蓋另一個 CLI／host 在表單等待期間更新磁碟清單的競態。
- [x] 分別記錄 Claude Code、Codex、agy 的版本、呼叫入口、實際宣告能力、使用者看到的介面，以及能否帶回答接續。將 fixture 證據、原生實測及尚未驗收項目分開記錄。
- [x] 更新派工 skill 與操作指南。自動化只使用隔離帳號與替身；不觸發真實登入、不蒐集憑證。

## Out of scope

安裝 runner 或 harness、替 host 註冊 MCP server、日常編輯或停用既有清單、建立新的登入流程。持久化沿用 `~/.drydock-agents/config.toml`，不另建 onboarding 資料庫或 runner 任務紀錄。

## Review record

Development 完成實作與隔離全套測試。Reviewer 獨立核對 STDIO 接續、取消與持久化、並行首次保存，以及三家 host 的 wire 紀錄。已修正新版 skill 搭配舊 runner 時的工具選擇。開發期間的一次回歸使用修改中的測試檔，首輪派工案例曾失敗；最終 onboarding 組獨立重跑 12 項通過。原生互動表單的接受與後續派工仍待實際 UI 驗收。[完整證據](./ACCEPTANCE.md)
