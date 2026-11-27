---
id: TASK-001
title: "並行任務各自續接"
status: planned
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

1. 從原生回覆取出對應的 session ID，將各自的回覆交還等待中的呼叫。

## Files

- `src/drydock_agents/core/runner.py`
- `src/drydock_agents/core/workspace.py`

## Validation

以相反順序取得兩個任務的回覆，再按各自的原生 session 追問。另使其中一個 session 失效。

## Acceptance criteria

- [ ] 同時送出兩個問題，以相反順序取回結果並續接，核對兩份全文、原生 session 與工作目錄。
- [ ] 令其中一個 session 失效，該 task 回報 session_unavailable，另一個仍可使用。

## Out of scope

跨 host 與 backend 的整合由 Phase 4 驗收。

## Implementation record

待實作。
