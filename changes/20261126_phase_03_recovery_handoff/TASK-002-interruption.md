---
id: TASK-002
title: "向呼叫端回報中斷"
status: completed
phase: phase-03-recovery-handoff
depends_on: []
blocks: []
scope: interruption
---

# TASK 002 向呼叫端回報中斷

## Goal

向呼叫端回報中斷。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 驗證 worker 退出與 Runner 斷線的對外行為，由 main agent 決定後續派工。

## Files

- `tests/integration/`、`tests/fixtures/`

## Validation

用 fixture 分別終止 worker 與 Runner，觀察 CLI 及 MCP 所見結果，核對已知 workspace 的檔案與啟動次數。另以事前已成功取得的續接資訊測試原對話仍可用的情境。[中斷案例](./LLD.md#validation-matrix)

## Acceptance criteria

- [x] Worker 異常退出時交付可觀察的退出碼或訊號與診斷。Runner 突然退出時，CLI host 記錄程序結果，MCP host 記錄連線中斷。重啟 MCP 服務後舊 handle 失效。核對 worker 啟動次數，確認中斷後沒有自動重送。

## Out of scope

跨 host 與 backend 的整合由 Phase 4 驗收。

## Implementation record

由現有 CLI、MCP Tasks 與 Runner 通過原生及 fixture 驗收。[實測與重現步驟](./ACCEPTANCE.md)
