---
id: TASK-002
title: "向呼叫端回報中斷"
status: planned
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

- `src/drydock_agents/core/runner.py`

## Validation

分別終止 worker 與 Runner，核對 main agent 可取得的訊息及已產生的工作檔案。

## Acceptance criteria

- [ ] Worker 異常退出時回報可確認的錯誤；Runner 突然退出時 host 觀察到斷線。新 Runner 查不到舊 task ID，也不自動重跑可能已產生副作用的任務。

## Out of scope

跨 host 與 backend 的整合由 Phase 4 驗收。

## Implementation record

待實作。
