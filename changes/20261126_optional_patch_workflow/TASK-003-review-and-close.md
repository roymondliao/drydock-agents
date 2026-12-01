---
id: TASK-003
title: "審查版本與明確收尾"
status: planned
phase: optional-patch-workflow
depends_on: [TASK-002]
blocks: []
scope: review-and-close
---

# TASK 003 審查版本與明確收尾

## Goal

審查版本與明確收尾。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 將 review 送回原 session，依派工方的決定核准、交接、merge 或 discard。

## Files

- 範圍：工程呼叫端的 review
- 範圍：reply 與 Git 收尾

## Validation

比對 round 與 SHA，測試過期 review、版本變動與合併衝突。

## Acceptance criteria

- [ ] 依 comment ID 取回修訂回覆。只有再驗證過且經 main agent 核准的指定版本可合併。核對過期 review、未提交修改、核准後候選變動、目標分支前進及合併衝突，保留可恢復的工作。discard 只清理該 task 的 Git 資源。

## Out of scope

通用 runner 的首輪回覆與續接契約見核心 phases。

## Implementation record

待實作。
