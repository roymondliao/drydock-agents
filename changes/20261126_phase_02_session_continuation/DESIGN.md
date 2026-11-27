---
id: DESIGN-20261126-PHASE-02-SESSION-CONTINUATION
title: "Phase 2｜把下一句送回原對話，並結束任務 System Design"
status: draft
---

# Phase 2｜把下一句送回原對話，並結束任務 System Design

## Purpose and scope

沿用 [Phase 1](../20261126_phase_01_isolated_response/README.md) 的真實入口。Main agent 讀到迎新活動的幾個提案後，用上一輪回傳的 session 資訊接著問「如果第二個做法遇上下雨，可以怎麼調整？」

## Component responsibilities

Main agent 從上輪回覆取得 backend、原生 session ID 與 workspace，續接時連同問題及執行選項交回 Runner。Adapter 在原 workspace 呼叫原生續接命令，每輪完整回答直接交給呼叫端。結束對話時釋放仍由 Runner 持有的資源。

## Design decisions

### D001 續接原生對話

CLI 與 MCP 使用同一個 adapter 續接指定的原生對話。Main agent 持有續接資訊，harness 管理實際對話。

每輪沿用同一 workspace 與 dry 工具請求。原生 harness 及外層 host 繼續執行有效權限。Close 釋放對話的執行資源，worker 所寫的檔案留在原處。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
