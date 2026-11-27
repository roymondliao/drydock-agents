---
id: TASK-007
title: "在真實 Codex host 對照兩條入口"
status: completed
phase: phase-01-isolated-response
depends_on: [TASK-005, TASK-006]
blocks: []
scope: host-acceptance
---

# TASK 007 在真實 Codex host 對照兩條入口

## Goal

以真實 Codex host 完成兩條路徑及 300 秒等待驗收

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

對照兩個真實 host 入口的首輪結果，再記錄長任務的受理、等待及標準 Task 結果交付。

## Files

- `tests/integration/`
- `tests/fixtures/`

## Validation

依兩條 host 路徑觀察結果及等待時間。

## Acceptance criteria

- [x] 前版真實本機 CLI／Codex app-server MCP 的兩種 web 設定取得全文及 session ID。舊版 305 秒 fixture 與跨入口量測已歸入歷史。
- [x] 新版 driver 實測 modern STDIO 的 Tasks handle／終態，及真實 Codex legacy 拒絕與背景 CLI fixture。
- [x] 使用原生 Claude 登入驗證標準 MCP Tasks 及背景 CLI，兩種 web 設定均收到完整回答與 session ID。[現版驗收](./ACCEPTANCE.md#現版驗收與重現)
- [x] 從 CLI 在私有 cwd 建立、讀回草稿，與完整回答比對相符。[Worktree 驗收](./ACCEPTANCE.md#worktree-內的原生工具驗收)
- [x] 實測 Claude WebFetch 取得指定網址的內容。[CLI backend 與 WebFetch 手動回歸](./ACCEPTANCE.md#cli-backend-與-webfetch-手動回歸)
- [x] 以 MCP 實測 Bash curl 下載原始 Markdown，並與獨立下載逐位元組比對。[驗收紀錄](./ACCEPTANCE.md#cli-backend-與-webfetch-手動回歸)
- [x] 實測 WebSearch 並核對原生工具結果。[Worktree 驗收](./ACCEPTANCE.md#worktree-內的原生工具驗收)

## Out of scope

原生 session 的追問與結束屬於 Phase 2。

## Implementation record

[現版與歷史驗收](./ACCEPTANCE.md)
