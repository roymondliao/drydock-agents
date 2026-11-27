---
id: TASK-002
title: "顯式驗證候選版本"
status: planned
phase: optional-patch-workflow
depends_on: [TASK-001]
blocks: [TASK-003]
scope: verify-candidate
---

# TASK 002 顯式驗證候選版本

## Goal

顯式驗證候選版本。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 由工程呼叫端發起快照與驗證，保存獨立驗證紀錄。

## Files

- 範圍：工程呼叫端的快照
- 範圍：驗證與查詢

## Validation

在候選 checkout 分別檢查需求案例、完整回歸、未完成項目與權限。

## Acceptance criteria

- [ ] 需求案例通過而既有案例失敗時回報 `checks_failed`；無測試入口、缺少必要案例或套件未跑完時列出未完成原因。驗證子行程對 workspace 外的直接路徑、父目錄、symlink 及網路均受任務政策限制。

## Out of scope

通用 runner 的首輪回覆與續接契約見核心 phases。

## Implementation record

待實作。
