---
id: DESIGN-20261126-PHASE-03-RECOVERY-HANDOFF
title: "Phase 3｜並行任務、中斷與交接 System Design"
status: draft
---

# Phase 3｜並行任務、中斷與交接 System Design

## Purpose and scope

沿用 [Phase 2](../20261126_phase_02_session_continuation/README.md)。同一 backend 同時處理活動規劃與邀請文字兩個 task。Main agent 取得各自的回覆及原生 session 資訊，再決定要續接哪一個對話，或將哪個問題交給新 worker。

## Component responsibilities

每次執行用自己的 workspace、原生 session 與等待中的呼叫。Runner 將回覆交還各自的 main agent。Worker 退出時傳回可確認的錯誤；Runner 中斷時由 host 回報失去連線。Main agent 檢視已有成果，決定是否重新派工或交接。

## Design decisions

### D001 派工與交接

MCP task handle 由受理該次工作的記憶體 Tasks 後端提供。原生 session 資訊由 main agent 隨下次追問傳入。

由 main agent 選擇交接脈絡，接手者取得新 task 與新 session。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md) · [Dry-Mode Worker](../../docs/Dry-Mode-Worker.md)
