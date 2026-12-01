---
id: TASK-004
title: "用 CLI init 或 MCP env 選擇 worker"
status: implemented
phase: phase-05-worker-profiles
depends_on: [TASK-001, TASK-002, TASK-003]
blocks: []
scope: init-and-enabled-backends
---

# TASK 004 用 CLI init 或 MCP env 選擇 worker

## Goal

使用者執行一次 `dry-worker init`，就能從 CLI 和 MCP 使用選定的 worker。只使用 MCP 的使用者也能直接在 host 的 server 設定選擇 backend。兩個入口重用既有專用 profile 與原生登入。

## Design references

- [System Design](./DESIGN.md#d004-共用啟用清單)
- [LLD](./LLD.md#task-004-啟用清單與初始化)

## Implementation

1. `dry-worker init` 以方向鍵和空白鍵多選，Enter 確認、Ctrl+C 取消。已有磁碟清單時顯示已啟用者與有設定的 env，預設 Done。Set up workers 的勾選只指定本次設定目標，全數成功後才加入最新清單。Disable workers 可多選並從最新清單移除，含已啟用但缺 PATH 的項目。取消、空選或失敗保留原檔，已存在的 profile、登入及 session 也會保留。可選 `skip` 略過原生授權，例如 Codex 離線 provider。並行保存會鎖定目錄、重讀並原子更新 `~/.drydock-agents/config.toml`。
2. 共用設定載入器解析 `DRY_WORKER_BACKENDS`（逗號分隔）與 TOML 的 `enabled_backends`（字串陣列）。程序環境只在派工時優先。MCP 的 `env` 覆寫只作用於該 server，不回寫共用檔案。設定檔只保存選擇，認證由原生 harness 管理。檔案來源的長駐 MCP 在下次查詢或派工時使用更新後的清單。
3. 兩個入口共用同一份有效清單。Discovery 區分「已安裝」和「本程序已啟用」，登入狀態依原生結果判斷。即使直接指定 backend 或持有舊 session，停用後的 `start` 與 `resume` 都應在啟動 worker 前拒絕，並提供調整設定的指引。
4. MCP 可依明確設定的清單建立缺少的私有目錄並重用既有登入。需要互動授權時，回傳引導使用者執行 CLI 設定程序的診斷。啟動 MCP、查詢清單與背景派工都不開啟登入頁。

## Files

- `src/drydock_agents/interfaces/cli.py`、`src/drydock_agents/interfaces/init_ui.py`、`src/drydock_agents/interfaces/mcp_server.py`
- `src/drydock_agents/core/` 的設定載入、profile、discovery、派工與診斷
- [使用者設定指引](../../docs/Worker-Profiles.md)、[repo MCP 設定](../../README.md#手動設定-mcp) 的使用範例、`tests/unit/`、`tests/integration/`

## Validation

使用暫存 OS 帳號目錄與免登入 harness 替身。先透過 CLI 初始化，再從兩個獨立的 STDIO MCP server 派工：一個繼承共用檔案，另一個用 env 縮小清單。另從沒有設定檔的環境測 MCP-only 路徑。核對可選 backend、實際啟動次數、profile 路徑與設定檔內容。讓兩個 PTY 的選單重疊後分別新增與停用，核對兩項變更都寫入。

## Acceptance criteria

- [x] `init` 勾選 Claude 和 Codex 後，TOML 可讀回兩項。未設 env 的 CLI／MCP 都能使用這兩家；其中一個入口取得的對話可由另一個入口續接。
- [x] MCP 設 `DRY_WORKER_BACKENDS=codex` 後只提供 Codex 派工；直接送 Claude 的 `start` 或 `resume` 均被拒絕，worker 啟動數為零。其他 server、CLI 和共用檔案仍保有原清單。
- [x] 沒有共用檔案時，MCP 可僅靠 env 選擇 backend 並準備其目錄。已有授權即可使用；缺少授權時提供下一步，未發起互動登入。
- [x] 再次 `init` 能增減 backend。既有對話與有效登入保留，重新啟用後可續接仍有效的原生 session。取消設定流程時，先前儲存的清單仍可使用。
- [x] 無效 backend 名稱會收到具體設定診斷，不會意外啟用全部。既有手動建立 profile 的使用者在尚未設定清單時仍可依原方式派工。

## Out of scope

MCP host 的服務註冊、harness 安裝，以及原生憑證的儲存與更新沿用既有機制。

## Implementation record

CLI 互動與兩組原生授權選項以 PTY 和 harness stub 驗證。STDIO MCP 測試涵蓋共用檔案更新、env 隔離、非互動派工與跨入口原生 binding。可重跑命令及獨立 review 證據見 [ACCEPTANCE](./ACCEPTANCE.md#task-004-啟用清單與-init)。
