---
id: TASK-002
title: "結束對話並保留成果"
status: planned
phase: phase-02-session-continuation
depends_on: []
blocks: []
scope: close-task
---

# TASK 002 結束對話並保留成果

## Goal

結束對話並保留成果。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 釋放已完成對話的執行資源，將工作檔案位置交回 main agent。

## Files

- `src/drydock_agents/core/runner.py`
- `src/drydock_agents/core/workspace.py`
- `src/drydock_agents/interfaces/`

## Validation

關閉後從原 workspace 開啟 worker 寫好的檔案。

## Acceptance criteria

- [ ] 結束派工時回收仍在使用的 Runner 資源，原先的工作檔案在原位置可讀。

## Out of scope

並行對話與交接由 Phase 3 驗收。

## Implementation record

待實作。
