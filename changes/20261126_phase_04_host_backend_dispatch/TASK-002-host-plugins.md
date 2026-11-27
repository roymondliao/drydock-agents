---
id: TASK-002
title: "從各 host 安裝及派工"
status: planned
phase: phase-04-host-backend-dispatch
depends_on: []
blocks: []
scope: host-plugins
---

# TASK 002 從各 host 安裝及派工

## Goal

從各 host 安裝及派工。

## Design references

- [System Design](./DESIGN.md#design-decisions)
- [LLD](./LLD.md)

## Implementation

1. 從三個 host 的原生 plugin 安裝派工指引，驗證 CLI 與 MCP 的派工入口。

## Files

- `plugins/{claude,codex,agy}/`
- `skills/dry-worker/SKILL.md`

## Validation

比較純 CLI、原生 plugin 與跨 harness 的實際派工紀錄。

## Acceptance criteria

- [ ] 在有 shell 權限的 host 驗證純 CLI 路徑：安裝本機 plugin 指引，停用 dry-worker 的 MCP 連線，從新 session 透過 CLI 查詢 backend、派工並取回全文。另以未安裝 plugin 的環境直接執行已安裝的 CLI，確認命令可獨立使用。派工 skill 只載入 main-agent host。
- [ ] 各 host 驗證其原生 plugin 安裝與派工路徑，記錄使用 CLI 或 MCP。

## Out of scope

agy worker adapter 排在 v1.1。

## Implementation record

待實作。
