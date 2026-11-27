---
id: TASK-003
title: "從標準 MCP Tasks 派工與交付"
status: completed
phase: phase-01-isolated-response
depends_on: [TASK-002]
blocks: [TASK-004]
scope: mcp-dispatch
---

# TASK 003 從標準 MCP Tasks 派工與交付

## Goal

由 MCP 受理同一種任務，從 MCP 與 CLI 查到同一結果

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

共用 CLI 的 runner 與紀錄，讓 MCP server 持有背景工作並先回傳可查 ID。

## Files

- `src/drydock_agents/interfaces/mcp_server.py`
- `src/drydock_agents/core/runner.py`
- `src/drydock_agents/core/runner.py`

## Validation

比較同一 task 的 MCP 與 CLI 終態。

## Acceptance criteria

- [x] STDIO MCP start 採標準 Tasks required 模式。Modern client 取得唯一 task handle，透過 `tasks/get` 取得全文。
- [x] Legacy 或未宣告能力時拒絕派工。服務重啟後，舊 handle 無法取回。

## Out of scope

原生 session 的追問與結束屬於 Phase 2。

## Implementation record

[MCP 整合測試](../../tests/integration/test_mcp.py) · [Runner 測試](../../tests/unit/test_runner.py)
