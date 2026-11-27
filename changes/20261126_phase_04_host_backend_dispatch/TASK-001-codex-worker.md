---
id: TASK-001
title: "接入 Codex worker"
status: planned
phase: phase-04-host-backend-dispatch
depends_on: []
blocks: []
scope: codex-worker
---

# TASK 001 接入 Codex worker

## Goal

接入 Codex worker。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 以 Codex adapter 處理模型、權限、原生回覆與續接，沿用共用 runner。

## Files

- `src/drydock_agents/adapters/codex/`
- `src/drydock_agents/adapters/__init__.py`

## Validation

對 Claude Code 與 Codex 使用相同任務與隔離素材。

## Acceptance criteria

- [ ] 兩個 worker backend 各能完成首次派工、同 session 追問、查詢與結束。至少示範一次 host 與 worker 使用不同 harness。
- [ ] 對每個 backend 核對實際工具、檔案與網路邊界、有效模型與 effort，以及設定錯誤、session 失效與程序中斷。記錄 host、CLI 版本、安裝方式與各路徑結果。

## Out of scope

agy worker adapter 排在 v1.1。

## Implementation record

待實作。
