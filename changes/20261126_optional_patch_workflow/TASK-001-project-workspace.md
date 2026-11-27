---
id: TASK-001
title: "準備隔離專案副本"
status: planned
phase: optional-patch-workflow
depends_on: []
blocks: [TASK-002]
scope: project-workspace
---

# TASK 001 準備隔離專案副本

## Goal

準備隔離專案副本。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 以 repo 副本派工並取得完整回答。

## Files

- 範圍：工程呼叫端的 Git workspace 與派工入口

## Validation

在原 checkout 留下未提交修改，查詢 worker 回覆並比對工作目錄。

## Acceptance criteria

- [ ] 原 checkout 的未提交工作保持完整，`git diff <base_commit> <review_commit>` 可見實作與測試修改。提供 repo 或產生差異時，只有顯式驗證才會建立候選快照並啟動測試。

## Out of scope

通用 runner 的首輪回覆與續接契約見核心 phases。

## Implementation record

待實作。
