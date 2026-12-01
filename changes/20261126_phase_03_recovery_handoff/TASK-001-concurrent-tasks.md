---
id: TASK-001
title: "並行任務各自續接"
status: completed
phase: phase-03-recovery-handoff
depends_on: []
blocks: []
scope: concurrent-tasks
---

# TASK 001 並行任務各自續接

## Goal

並行任務各自續接。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 沿用 Phase 2 的 start／resume，對兩個不同對話交錯派工。以各次 CLI 背景程序或 MCP handle 配對結果，核對原生 ID、cwd、全文及其中一個 session 失效後的另一個對話。

## Files

- `tests/integration/`、`tests/fixtures/`

## Validation

以相反順序取得兩個任務的回覆，再按各自的原生 session 追問。另使其中一個 session 失效。

## Acceptance criteria

- [x] 兩個 start 使用不同的原生 ID 與 workspace，以相反順序收取全文。各自 resume 後仍能引用只在各自首輪提供的限制，各輪 MCP 呼叫可由各自的 taskId 收取結果。
- [x] 令其中一個 session 失效，該 task 回報 session_unavailable，另一個仍可使用。

## Out of scope

跨 host 與 backend 的整合由 Phase 4 驗收。

## Implementation record

由現有 CLI、MCP Tasks 與 Runner 通過原生及 fixture 驗收。[實測與重現步驟](./ACCEPTANCE.md)
