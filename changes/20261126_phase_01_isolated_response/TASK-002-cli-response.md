---
id: TASK-002
title: "從 CLI 直接取得一份完整回覆"
status: completed
phase: phase-01-isolated-response
depends_on: [TASK-001]
blocks: [TASK-003, TASK-006]
scope: cli-response
---

# TASK 002 從 CLI 直接取得一份完整回覆

## Goal

從 CLI 派出一則訊息，取回並重讀完整回覆

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

把 stdin 與設定解析串進 CLI start；以測試 adapter 產生可逐字比對的回答。

## Files

- `src/drydock_agents/interfaces/cli.py`
- `src/drydock_agents/core/runner.py`
- `src/drydock_agents/core/settings.py`
- `src/drydock_agents/core/workspace.py`

## Validation

用測試 adapter 回傳已知 Unicode 全文。

## Acceptance criteria

- [x] Host 背景執行 CLI start，監看 stdout 與退出碼。CLI 共用設定驗證，接受原文、模型與 effort 覆寫，直接回完整 Unicode 回覆、session ID、退出事實及 workspace。
- [x] 確認 CLI 沒有獨立 get、沒有落盤任務結果，既有工作與快取保持原狀。

## Out of scope

原生 session 的追問與結束屬於 Phase 2。

## Implementation record

[CLI 整合測試](../../tests/integration/test_cli.py)
