---
id: TASK-004
title: "分別驗收查詢等待、執行時限與 STDIO 關閉"
status: completed
phase: phase-01-isolated-response
depends_on: [TASK-003]
blocks: [TASK-006]
scope: wait-and-timeout
---

# TASK 004 分別驗收查詢等待、執行時限與 STDIO 關閉

## Goal

查詢到期後工作繼續，執行逾時或 host 關閉時子行程被回收

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

分開計算查詢等待與執行 deadline，將逾時及 STDIO EOF 接到子行程回收。

## Files

- `src/drydock_agents/core/execution.py`
- `src/drydock_agents/core/runner.py`
- `src/drydock_agents/interfaces/mcp_server.py`

## Validation

以可控時鐘與會產生子行程的 fixture 分開驗收。

## Acceptance criteria

- [x] MCP 由 host 按標準 `tasks/get` 取結果，CLI 由 host 監看背景命令。共用執行期限預設 900 秒。
- [x] 驗證執行逾時涵蓋 workspace 準備與結果解析，標準 `tasks/cancel`、正常 STDIO EOF 及執行逾時均回收子行程。
- [x] 真實子行程驗證正常退出及 SIGKILL。空 stdout、截斷 JSON 與可解析的部分回答均回傳適用的錯誤與退出事實，無 stdout／stderr 檔。

## Out of scope

原生 session 的追問與結束屬於 Phase 2。

## Implementation record

[Runner 測試](../../tests/unit/test_runner.py) · [MCP 整合測試](../../tests/integration/test_mcp.py)
