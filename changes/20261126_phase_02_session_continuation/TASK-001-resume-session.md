---
id: TASK-001
title: "以原 session 續接與查詢"
status: planned
phase: phase-02-session-continuation
depends_on: []
blocks: []
scope: resume-session
---

# TASK 001 以原 session 續接與查詢

## Goal

以原 session 續接與查詢。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 依 main agent 傳入的 session 資訊續接原生對話，交回完整回覆。

## Files

- `src/drydock_agents/core/runner.py`
- `src/drydock_agents/adapters/claude/`
- `src/drydock_agents/interfaces/`

## Validation

讀取首輪的原生 session 資訊，明確傳入 CLI 或 MCP 續接；比對 main agent 收到的兩輪回答，另測原生 session 失效。

## Acceptance criteria

- [ ] 只在首輪對話提供一項限制，第二輪追問時確認回覆使用了該限制，兩輪綁定同一原生 session 與 workspace。至少一次從 MCP 取得首輪回覆後，由 CLI 帶入原生 session 資訊與 workspace 追問並直接取得第二輪全文。
- [ ] Main agent 在每一輪都收到全文。可再追問、轉換工作內容或要求在授權目錄寫下活動計畫；worker 回覆後由 main agent 決定下一步。
- [ ] 無法取得原生 session 時回報 session_unavailable 並保留已有成果。

## Out of scope

並行對話與交接由 Phase 3 驗收。

## Implementation record

待實作。
