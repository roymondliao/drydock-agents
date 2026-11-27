---
id: TASK-003
title: "依派工方決定交接"
status: planned
phase: phase-03-recovery-handoff
depends_on: []
blocks: []
scope: worker-handoff
---

# TASK 003 依派工方決定交接

## Goal

依派工方決定交接。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 用一般派工入口將 main agent 選定的脈絡交給新 worker。

## Files

- `src/drydock_agents/core/runner.py`

## Validation

保留一個對話並為另一個建立接手 task，比對新舊 session 與回覆。

## Acceptance criteria

- [ ] 由 main agent 選擇一個 task 繼續追問，另一個提供已知脈絡交給新 worker；確認接手者能回答下一個問題，另一個對話仍可獨立續接。

## Out of scope

跨 host 與 backend 的整合由 Phase 4 驗收。

## Implementation record

待實作。
