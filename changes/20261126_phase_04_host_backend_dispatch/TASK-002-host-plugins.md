---
id: TASK-002
title: "從各 host 安裝及派工"
status: blocked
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

1. 封裝共用派工 skill，指引 main agent 從結構化結果保留續接資訊，按 host 能力選擇入口。
2. 在三個 host 的新 session 用可用 backend 執行 start 與 resume，逐一記錄 plugin 來源、實際入口與交付結果。

## Files

- `plugins/{claude,codex,agy}/`
- `skills/dry-worker/SKILL.md`

## Validation

比較純 CLI、原生 plugin 與跨 harness 的實際派工紀錄。

## Acceptance criteria

- [ ] 在有 shell 權限的 host 驗證純 CLI 路徑：安裝本機 plugin 指引，停用 dry-worker 的 MCP 連線，從新 session 透過 CLI 查詢 backend、派工並取回全文。另以未安裝 plugin 的環境直接執行已安裝的 CLI，確認命令可獨立使用。派工 skill 只載入 main-agent host。
- [ ] 逐 host 記錄安裝來源、host 版本、所選 backend、Tasks 能力，以及 start／resume 的實際入口和結果。遇到 `-32021` 時確認本輪尚未啟動；允許改走背景 CLI 時，保留原操作與續接資訊。

## Out of scope

agy worker adapter 見 [TASK-003](./TASK-003-agy-worker.md)。

## Implementation record

共用 skill、三種原生 plugin 與 trace 驗證已實作。Claude 與 Codex host 兩輪通過。agy 已驗證原生安裝、讀 skill 與 discovery，巢狀 agy 已進入原生啟動，但沙箱禁止讀取 `installation_id`。既有 MCP deny 另阻擋 MCP 路徑。詳見 [驗收紀錄](./ACCEPTANCE.md)。
