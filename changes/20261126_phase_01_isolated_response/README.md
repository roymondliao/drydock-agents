---
id: FEATURE-20261126-PHASE-01-ISOLATED-RESPONSE
title: "Phase 1｜派出一句話，取回第一份完整回覆"
status: completed
created: 2026-11-26
depends_on: []
related_features: []
scope:
  - backend-discovery
  - cli-response
  - mcp-dispatch
  - wait-and-timeout
  - native-policy-observation
  - claude-dispatch
  - host-acceptance
---

# Phase 1｜派出一句話，取回第一份完整回覆

## 需求目標

從 Codex host 分別經 shell → CLI 與 MCP 派工給 Claude Code。用同一個需發想的問題，在私有空工作目錄內取回 worker 的完整回答。比較兩條入口的完整回覆與原生環境限制。[介面與驗收細節](./LLD.md) · [實作任務](./README.md#設計決策與實作任務)

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | completed |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | 7 completed |

## 功能需求

安裝後，main agent 可從 `dry-worker` CLI 或 MCP 查詢 backend、派工與取得回覆。兩個入口共用內部 runner。從 runner 的 PATH 查找 codex、claude、agy，分別回報安裝、已知版本與派工可用性。Phase 1 使用 Claude adapter，把原文送入私有 cwd 裡的原生 harness，直接交付完整回覆與 session ID。Claude 沿用原生登入、權限和 sandbox。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-backend-discovery.md) | 安裝後從兩個入口發現 backend | 無 | completed |
| [TASK-002](./TASK-002-cli-response.md) | 從 CLI 直接取得一份完整回覆 | TASK-001 | completed |
| [TASK-003](./TASK-003-mcp-dispatch.md) | 從標準 MCP Tasks 派工與交付 | TASK-002 | completed |
| [TASK-004](./TASK-004-wait-and-timeout.md) | 分別驗收查詢等待、執行時限與 STDIO 關閉 | TASK-003 | completed |
| [TASK-005](./TASK-005-isolation-probes.md) | 驗證原生政策委派與 dry 工具請求 | TASK-001 | completed |
| [TASK-006](./TASK-006-claude-dispatch.md) | 啟動已安裝的 Claude 並交付原生結果 | TASK-002、TASK-004 | completed |
| [TASK-007](./TASK-007-host-acceptance.md) | 在真實 Codex host 對照兩條入口 | TASK-005、TASK-006 | completed |

```mermaid
flowchart LR
    T1["TASK 001 安裝後從兩個入口發現 backend"]
    T2["TASK 002 從 CLI 直接取得一份完整回覆"]
    T3["TASK 003 從標準 MCP Tasks 派工與交付"]
    T4["TASK 004 分別驗收查詢等待、執行時限與 STDIO 關閉"]
    T5["TASK 005 驗證原生政策委派與 dry 工具請求"]
    T6["TASK 006 啟動已安裝的 Claude 並交付原生結果"]
    T7["TASK 007 在真實 Codex host 對照兩條入口"]
    T1 --> T2
    T2 --> T3
    T3 --> T4
    T1 --> T5
    T2 --> T6
    T4 --> T6
    T5 --> T7
    T6 --> T7
```

TASK-005 在測試中驗證 dry 工具請求和原生政策委派。TASK-006 實作原生 Claude 派工。TASK-007 記錄兩條真實入口的結果。

| Request 驗收條件 | 對應任務 |
| --- | --- |
| 安裝、資源與 discovery | TASK-001 |
| 同一問題經兩條真實入口取得回答或具體限制 | TASK-002、TASK-003、TASK-006、TASK-007 |
| 私有 cwd 與原生權限觀察，寫檔後仍可回答 | TASK-005、TASK-006、TASK-007 |
| 兩種 web 設定的工具請求及可觀察行為 | TASK-005、TASK-007 |
| 標準背景 Tasks、CLI 背景交付、逾時與取消回收 | TASK-003、TASK-004、TASK-007 |

## 驗收條件

- [x] 從安裝環境執行 `dry-worker --help`，啟動 MCP server 並呼叫 `list_backends`，確認可讀取內附的 `adapters/models.toml`。安裝、版本與派工可用性分別回報。
- [x] 前版真實本機 CLI／Codex app-server MCP 在兩種 web 設定取得全文與原生 session ID。舊跨入口量測已歸入歷史。[本機獨立複驗](./ACCEPTANCE.md#本機原生登入環境的獨立複驗)
- [x] 在真實可用入口確認 Claude 於私有 cwd 寫檔後能回傳全文，並記錄實際觀察到的原生權限。
- [x] 用 fixture 核對兩種 web 設定的內建工具請求，並確認命令沿用原生登入與權限。
- [x] 實測 Claude WebFetch 取得指定網址的內容。[CLI backend 與 WebFetch 手動回歸](./ACCEPTANCE.md#cli-backend-與-webfetch-手動回歸)
- [x] 以 MCP 實測 Bash curl 下載原始 Markdown，並與獨立下載逐位元組比對。[驗收紀錄](./ACCEPTANCE.md#cli-backend-與-webfetch-手動回歸)
- [x] 實測 WebSearch。
- [x] 用 Claude 原生的非秘密 fixture 核對啟動時的本機指令檔與規則排除，以及使用者及專案啟動 hooks 停用、測試 plugin 提供的 agent 未載入。
- [x] 讓一般與 dry 兩組 worker 讀同一份符合路徑條件的檔案，核對模型請求中按需規則的排除。[驗收紀錄](./ACCEPTANCE.md#讀檔時的路徑規則)
- [x] Modern client 實測標準 Task handle 與 `tasks/get` 全文。真實舊版 Codex app-server 未宣告 Tasks，拒絕 start，fixture CLI 在背景程序正常交付 stdout 與退出碼。
- [x] 使用原生 Claude 登入驗證標準 MCP Tasks 及背景 CLI，兩種 web 設定均收到完整回答與 session ID。[現版驗收](./ACCEPTANCE.md#現版驗收與重現)

## Delivery evidence

實機已確認 CLI 寫檔後仍可回傳全文，以及 WebSearch 可取得搜尋結果。已核對本機 plugin 的 agent、一般啟動 hooks 與讀檔時的路徑規則。管理政策依 Claude 原生規格執行。[Worktree 驗收](./ACCEPTANCE.md#worktree-內的原生工具驗收) · [先前自建 sandbox 的歷史紀錄](./ACCEPTANCE.md#歷史紀錄) · [受限 runner 的原生登入失敗](./ACCEPTANCE.md#本次真實-claude-派工) · [本機獨立複驗](./ACCEPTANCE.md#本機原生登入環境的獨立複驗)

[安裝、實機結果與等待紀錄](./ACCEPTANCE.md)。
