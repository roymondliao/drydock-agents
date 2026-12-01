---
id: DESIGN-20261126-PHASE-04-HOST-BACKEND-DISPATCH
title: "Phase 4｜在不同 host 派工給可用的 backend System Design"
status: draft
---

# Phase 4｜在不同 host 派工給可用的 backend System Design

## Purpose and scope

讓 Claude Code、Codex 與 agy host 安裝共用派工 skill。加入 Codex 與 agy worker adapters，讓 main agent 可以選擇 Claude Code、Codex 或 agy worker，透過同一組操作取得回覆與續接。[Plugin 發行方式](../../docs/Dry-Mode-Worker.md#在-main-agent-安裝派工-skill)

## Component responsibilities

Codex 與 agy adapters 在既有 backend registry 註冊，Runner 共用選擇、執行、回收與診斷流程。各 adapter 分別將 Codex thread ID 與 agy conversation ID 映射為 `session_id`。Host plugin 負責向 main agent 提供派工 skill、註冊本機服務並說明 CLI 入口。

## Design decisions

### D001 host 與 backend 選擇

各 host 的 plugin 使用共用派工 skill，Claude Code、Codex 與 agy adapters 對接相同 runner。

是否支援 MCP Tasks 由呼叫端 host 協商，與所選 worker 無關。Host plugin 驗收與 adapter 驗收各自記錄。同樣的 worker 可由有權存取其原生 profile 的本機 runner 啟動，而各 host 額外套用的沙箱與 permissions 可能阻擋啟動。[Phase 2 介面契約](../20261126_phase_02_session_continuation/LLD.md)

Skills over MCP 保持為選用實驗。能讀到指引與能派出背景 Task 分別記錄。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
