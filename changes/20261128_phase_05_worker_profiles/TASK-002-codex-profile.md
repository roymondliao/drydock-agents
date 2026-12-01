---
id: TASK-002
title: "Codex 查詢與派工使用同一個專用 profile"
status: implemented
phase: phase-05-worker-profiles
depends_on: [TASK-001]
blocks: [TASK-004]
scope: codex-profile
---

# TASK 002 Codex 查詢與派工使用同一個專用 profile

## Goal

Codex 查詢與派工使用同一個專用 profile。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 將解析出的 `CODEX_HOME` 同時用於原生 MCP 設定列舉、`exec` 與 `exec resume`。
2. 記錄 Codex 專用環境的一次登入方式，保留既有 dry 參數與原生 thread 失效診斷。

## Files

`src/drydock_agents/adapters/codex/`、操作說明與原生設定測試

## Validation

在日常 Codex profile 加入全域 `AGENTS.md` 標記，在測試用 worker profile 配置可辨識的預設。對照原生 prompt 與設定列舉的來源。 [驗收矩陣](./LLD.md#validation-matrix)

## Acceptance criteria

- [x] CLI 與 MCP 在隔離 OS 帳號下的專用目錄續接同一個原生 thread，loopback 模型請求保留首輪代號。
- [x] 日常全域指令不進入 worker prompt。設定列舉和模型執行均使用 worker profile；省略本輪選項時回到該 profile 的原生預設。

## Out of scope

原生 host plugin 的安裝與 MCP Tasks 能力由 [Phase 4](../20261126_phase_04_host_backend_dispatch/README.md) 追蹤。

## Implementation record

已完成實作，真實登入與觀察限制見 [ACCEPTANCE](./ACCEPTANCE.md)。[使用者設定](../../docs/Worker-Profiles.md)
