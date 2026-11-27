---
id: TASK-005
title: "驗證原生政策委派與 dry 工具請求"
status: blocked
phase: phase-01-isolated-response
depends_on: [TASK-001]
blocks: [TASK-007]
scope: native-policy-observation
---

# TASK 005 驗證原生政策委派與 dry 工具請求

## Goal

驗證 runner 的工具請求與原生政策委派

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

以測試檢查啟動參數、環境及 dry 設定，並核對原生錯誤經 task ID 回傳。需要觀察真實工具行為時使用驗收工作。

## Files

- `src/drydock_agents/adapters/claude/`
- `tests/unit/test_claude.py`
- `tests/integration/test_cli.py`

## Validation

用 fixture 核對 dry 工具請求、原生設定環境繼承與權限錯誤。實機觀察見 TASK-007。

## Acceptance criteria

- [x] Claude 從私有 cwd 啟動，繼承原生設定環境。核對命令保留設定來源、hooks、sandbox 與權限，附加的環境變數只有遞迴防護。
- [x] 原生 harness 回報權限或 sandbox 失敗時保留具體原因，CLI／MCP 可依原 task ID 查詢。
- [x] 核對 `web` 切換 WebFetch／WebSearch，並於開啟時加入 curl／wget 的 Bash 單次原生允許規則。Bash egress、檔案權限與模型連線依原生政策與外層執行環境。
- [x] 在 Claude 原生啟動的非秘密 fixture，比對一般 `CLAUDE.md`、`CLAUDE.local.md` 及啟動規則的載入事件，並核對使用者及專案 hooks。
- [ ] 在沿用原生登入、sandbox 與權限 hooks 的前提下，核對本機 plugins、指令檔及其他會注入上下文的自訂來源已停用。

## Out of scope

原生 session 的追問與結束屬於 Phase 2。

## Implementation record

非秘密的原生 fixture 驗證了啟動指令檔與規則的排除，使用者及專案啟動 hooks 留存。結果標示 `permissions.context_filter=partial`。本機 plugins、hooks 及其他自訂內容的完整 dry 仍未通過，按需規則和管理員情境未實測。本機獨立複驗確認模型連線，寫檔仍需授權。[Claude 原生 fixture](../../tests/integration/test_claude_native_dry.py) · [Dry 與原生權限觀察](./ACCEPTANCE.md#本輪-crash等待與-dry-回歸)
