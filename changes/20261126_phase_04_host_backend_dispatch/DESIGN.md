---
id: DESIGN-20261126-PHASE-04-HOST-BACKEND-DISPATCH
title: "Phase 4｜在不同 host 派工給可用的 backend System Design"
status: draft
---

# Phase 4｜在不同 host 派工給可用的 backend System Design

## Purpose and scope

讓 Claude Code、Codex 與 agy host 安裝共用派工 skill。加入 Codex worker adapter，讓 main agent 可以選擇 Claude Code 或 Codex worker，透過同一組操作取得回覆與續接。[Plugin 發行方式](../../docs/Dry-Mode-Worker.md#在-main-agent-安裝派工-skill)

## Component responsibilities

Codex adapter 在既有 backend registry 註冊，Runner 共用選擇、執行、回收與診斷流程。Adapter 將 Codex 原生 thread ID 映射為 `session_id`。Host plugin 負責向 main agent 提供派工 skill、註冊本機服務並說明 CLI 入口。agy worker 留待 v1.1。

## Design decisions

### D001 host 與 backend 選擇

各 host 的 plugin 使用共用派工 skill，Claude Code 與 Codex adapter 對接相同 runner。

是否支援 MCP Tasks 由呼叫端 host 協商，同一個 host 選擇 Claude 或 Codex worker 都適用。兩個實作任務可分開進行：先用已可派工的 Claude 驗收 plugin，待 Codex adapter 就緒後完成跨 harness 驗收。[Phase 2 介面契約](../20261126_phase_02_session_continuation/LLD.md)

Skills over MCP 保持為選用實驗。能讀到指引與能派出背景 Task 分別記錄。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
