---
id: TASK-003
title: "依派工方決定交接"
status: completed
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

1. 用一般 start 傳入 main agent 選定的文字與下一句問題。測試以原生 ID、workspace、接手者引用的已知事實及原對話的續接結果辨識各次派工。

## Files

- `tests/integration/`、`tests/fixtures/`

## Validation

保留一個對話並為另一個建立接手 task，比對新舊 session 與回覆。

## Acceptance criteria

- [x] Main agent 對 A 續接，把從 B 選取的文字交給新的 start。接手者能根據該文字回答，取得新的原生 ID 與 workspace；A 仍可在原目錄獨立追問，B 的檔案可讀。

## Out of scope

跨 host 與 backend 的整合由 Phase 4 驗收。

## Implementation record

由現有 CLI、MCP Tasks 與 Runner 通過原生及 fixture 驗收。[實測與重現步驟](./ACCEPTANCE.md)
