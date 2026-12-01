---
id: TASK-003
title: "agy 從專用 HOME 派工與續接"
status: implemented
phase: phase-05-worker-profiles
depends_on: [TASK-001]
blocks: [TASK-004]
scope: agy-profile
---

# TASK 003 agy 從專用 HOME 派工與續接

## Goal

agy 從專用 HOME 派工與續接。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 將 agy 的權限查詢、stream-json 執行及原生 conversation 續接指向同一絕對 HOME。
2. 提供使用者在專用環境內主動登入的方式。保留原生 deny、錯誤 ID 零輸入與現有搜尋限制提示。

## Files

`src/drydock_agents/adapters/agy/`、操作說明、權限與跨入口測試

## Validation

用 fixture 核對未初始化、過期、host 存取失敗都能在非互動路徑結束。用已初始化的專用 profile 驗證 CLI 與 MCP 的實際兩輪。 [驗收矩陣](./LLD.md#validation-matrix)

## Acceptance criteria

- [ ] `~/.drydock-agents/agy/` 初始化一次後可從兩個入口續接原 conversation；每個新任務仍有私有 workspace。
- [x] 原生 plugin 對照確認日常 `.gemini/` 的客製標記未載入。Fixture 證明保留專用 profile 的 deny，內建 `search_web` 仍依既有 Phase 4 邊界。
- [x] 1.5.19 背景設定查詢與派工在缺少登入時都由原生拒絕，無瀏覽器流程。

## Out of scope

原生 host plugin 的安裝與 MCP Tasks 能力由 [Phase 4](../20261126_phase_04_host_backend_dispatch/README.md) 追蹤。

## Implementation record

已完成實作，真實登入與觀察限制見 [ACCEPTANCE](./ACCEPTANCE.md)。[使用者設定](../../docs/Worker-Profiles.md)
