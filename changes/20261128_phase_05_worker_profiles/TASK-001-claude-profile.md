---
id: TASK-001
title: "CLI 與 MCP 共用 Claude worker profile"
status: implemented
phase: phase-05-worker-profiles
depends_on: []
blocks: [TASK-002, TASK-003, TASK-004]
scope: claude-profile
---

# TASK 001 CLI 與 MCP 共用 Claude worker profile

## Goal

CLI 與 MCP 共用 Claude worker profile。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 共用 runner 依作業系統使用者解析固定的 profile 路徑，將 Claude 的專用環境傳給每次派工及續接。
2. 為首次設定編寫原生登入與預設設定指引，整合未初始化、認證失效和目錄存取失敗的診斷。

## Files

`src/drydock_agents/core/`、`src/drydock_agents/adapters/claude/`、操作說明與整合測試

## Validation

以日常 Claude 指令檔或 hook 做可觀察的對照，確認專用環境仍可進行檔案操作與對話續接。 [驗收矩陣](./LLD.md#validation-matrix)

## Acceptance criteria

- [x] 兩個入口在不同 cwd 解析到同一個專用目錄，原生 loopback 續接成功。
- [x] 原有 safe mode 與工作目錄權限生效，worker 忽略日常個人標記。未初始化時回傳首次設定指引。
- [ ] 使用已登入專用 profile 驗證兩個入口的實際原生認證。

## Out of scope

原生 host plugin 的安裝與 MCP Tasks 能力由 [Phase 4](../20261126_phase_04_host_backend_dispatch/README.md) 追蹤。

## Implementation record

已完成實作，真實登入與觀察限制見 [ACCEPTANCE](./ACCEPTANCE.md)。[使用者設定](../../docs/Worker-Profiles.md)
