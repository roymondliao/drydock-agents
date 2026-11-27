---
id: TASK-006
title: "啟動已安裝的 Claude 並交付原生結果"
status: completed
phase: phase-01-isolated-response
depends_on: [TASK-002, TASK-004]
blocks: [TASK-007]
scope: claude-dispatch
---

# TASK 006 啟動已安裝的 Claude 並交付原生結果

## Goal

以私有 cwd 直接啟動已安裝的 Claude，傳送原文並交付首輪結果

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

Preparing 建立工作目錄及原生 dry 命令，隨後以 stdin 傳送任務。解析 Claude 的 JSON 結果、原生 session ID 及錯誤。

## Files

- `src/drydock_agents/adapters/claude/`
- `src/drydock_agents/core/runner.py`
- `src/drydock_agents/core/execution.py`

## Validation

用 fixture 與原生格式樣本驗證派工及解析，並用已安裝的 Claude 驗證原生錯誤能抵達呼叫端。

## Acceptance criteria

- [x] 正常派工以一次原生工作行程傳送原文。沿用原生登入、sandbox 和權限，並交付原生失敗原因。
- [x] 在新的私有空目錄以 stdin 送入原文。透過 fixture 驗證非互動 JSON 的完整回覆、原生 session ID、用量及錯誤。無效輸出及缺少綁定各有對應錯誤。
- [x] 把未收錄的模型及 effort 原樣交給 Claude，由 harness 決定是否接受。真實 Claude 寫檔並回覆的整體驗收見 TASK-007。

## Out of scope

原生 session 的追問與結束屬於 Phase 2。

## Implementation record

已用 fixture 驗證原文、私有 cwd、完整回覆、原生 session ID 與錯誤處理。受限環境回傳原生未登入錯誤。本機獨立複驗的 CLI／MCP 四筆均取得完整回覆與原生 session ID。[受限環境](./ACCEPTANCE.md#本次真實-claude-派工) · [本機獨立複驗](./ACCEPTANCE.md#本機原生登入環境的獨立複驗)
