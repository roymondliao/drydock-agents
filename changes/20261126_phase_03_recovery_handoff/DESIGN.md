---
id: DESIGN-20261126-PHASE-03-RECOVERY-HANDOFF
title: "Phase 3｜並行任務、中斷與交接 System Design"
status: draft
---

# Phase 3｜並行任務、中斷與交接 System Design

## Purpose and scope

沿用 [Phase 2](../20261126_phase_02_session_continuation/README.md)。同一 backend 同時處理活動規劃與邀請文字兩個 task。Main agent 取得各自的回覆及原生 session 資訊，再決定要續接哪一個對話，或將哪個問題交給新 worker。

## Component responsibilities

Main agent 持有每個對話的 backend、原生 session ID 與 workspace。Runner 分別監督當下執行的子程序，將各輪結果交還發起該輪的呼叫端。MCP host 追蹤各次呼叫的協定 handle，CLI host 收取各背景程序的 stdout 與退出狀態。

## Design decisions

### D001 派工與交接

MCP task handle 由受理該次工作的記憶體 Tasks 後端提供。原生 session 資訊由 main agent 隨下次追問傳入。

兩個對話可以同時執行；各自完成前一輪後才對該對話追問。交接時，main agent 從已知的回覆或工作檔案選取脈絡，以一般 start 派給接手者。接手者有自己的 session 與 workspace。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
