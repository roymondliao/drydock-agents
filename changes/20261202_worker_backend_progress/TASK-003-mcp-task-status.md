---
id: TASK-003
title: 在 MCP tasks/get 回報 backend 進度
status: completed
depends_on: [TASK-001]
---

## 目標

已在準備或執行的 MCP task 能透過 `statusMessage` 提供 backend，讓 Claude Code 在 `/tasks` 顯示。[LLD](LLD.md#4-mcp-接線)

## 實作

- 在 `start`、`resume` 注入 FastMCP `Context`。選定 backend 時，由 `run_round` 呼叫一次 `ctx.report_progress(0, message=...)`，使用現有 Tasks extension 保存 `Backend: <名稱>`。
- 保留現有 `TaskConfig`、工具名稱、請求 schema、偏好快照和最終工具結果。
- 使用現有 STDIO client 與可控制的 worker 執行時間驗證工作狀態。以帶 `progressToken` 的請求核對背景進度仍會進入 `tasks/get`。

## 驗收條件

- [x] `start` 與 `resume` 各自回傳有效 task handle。選定 backend 後，連續兩次 `tasks/get` 在 `working` 都提供同一句 `Backend: <名稱>`。
- [x] 兩個並行的 task 顯示各自的 backend。最終 `structuredContent.backend` 正確，續接仍使用原有 session 和 workspace binding。
- [x] 無效或不可用的 backend、缺少 Tasks capability、取消及最終結果沿用既有契約。
