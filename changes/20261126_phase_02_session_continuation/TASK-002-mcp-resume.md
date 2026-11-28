---
id: TASK-002
title: "MCP 背景續接與跨入口驗收"
status: completed
phase: phase-02-session-continuation
depends_on: [TASK-001]
blocks: []
scope: mcp-resume
---

# TASK 002 MCP 背景續接與跨入口驗收

## Goal

MCP 背景續接與跨入口驗收。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. MCP 將 `resume` 註冊為 required Task，使用 TASK-001 的續接請求與 Runner。由 FastMCP 交付本次 handle、狀態與終態結果。
2. 將既有缺少 Tasks 能力的診斷擴及 resume，保留協定 code、data 與針對該操作的下一步。
3. 延伸 Phase 1 的 STDIO 驗收，從首輪結果取回續接資訊，經 CLI 和 MCP 各實際送出一次追問。

## Files

- `src/drydock_agents/interfaces/mcp_server.py`
- `src/drydock_agents/core/errors.py`
- `tests/integration/test_resume.py`、`tests/integration/session_acceptance.py` 及相關 fixtures

## Validation

支援 Tasks 的 client 走 MCP start → CLI resume → MCP resume，記錄協定 handle、原生 ID、workspace 與各輪回答。缺少能力的 client 另驗證拒絕及允許背景 CLI 替代的情境。[驗收矩陣](./LLD.md#validation-matrix)

## Acceptance criteria

- [x] MCP resume 回傳新 handle，host 可繼續工作並以 `tasks/get` 取得追問全文。兩筆 MCP handle 不同，三輪的原生 ID 與 workspace 相同。
- [x] CLI 與 MCP 對等交付本輪的回覆、警告與錯誤。透過另一入口追問時保有前文，並可使用原檔案。
- [x] 缺少 Tasks 能力時原生 worker 啟動次數為零，`-32021` 保留所缺能力。允許替代入口時，背景 CLI 使用原 ID 及 workspace 完成本次追問。

## Out of scope

並行對話與交接由 Phase 3 驗收。

## Implementation record

完整的原生與 fixture 證據、重現指令及尚未驗證項目見[驗收紀錄](./ACCEPTANCE.md)。
