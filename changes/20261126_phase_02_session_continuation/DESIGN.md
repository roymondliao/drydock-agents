---
id: DESIGN-20261126-PHASE-02-SESSION-CONTINUATION
title: "Phase 2｜在原生 session 追問 System Design"
status: draft
---

# Phase 2｜在原生 session 追問 System Design

## Purpose and scope

Claude Code 在每輪執行後保存原生對話。此階段讓 main agent 從 CLI 或 MCP 將下一則訊息送入該對話，並取回該輪的完整回覆。[Phase 1 執行基準](../20261126_phase_01_isolated_response/LLD.md)

## Component responsibilities

| 元件 | 責任 |
| --- | --- |
| Main agent | 從上輪結果帶回 backend、原生 session ID 與 workspace，提供新訊息與本輪授權。取得所需回覆後繼續自己的工作。 |
| CLI 與 MCP | 解析同一份續接請求。CLI 以 stdout 與退出碼交付，MCP 由標準 Tasks 管理本次執行的 handle 與終態結果。 |
| Runner | 驗證並重用原有私有 workspace，沿用派工、執行時限、錯誤處理及子程序回收流程。 |
| Claude adapter 與 harness | Adapter 以本輪 dry 設定啟動原生續接命令。Claude 管理對話內容與 session 儲存。 |

## Design decisions

### D001 原生對話跨程序續接

首輪和追問可以由不同的 Runner 程序執行。兩個入口須能存取同一個 workspace root 與同一份 Claude 原生 session。每次呼叫完成即釋放該輪資源，工作檔案保留。續接所需資訊由 main agent 傳遞，Runner 無須保存任務紀錄。

### D002 每次 MCP 派工各自交付

`session_id` 識別可多次續接的 Claude 對話。`taskId` 識別單次 MCP 呼叫，供 host 取得該次執行結果。即使先前 MCP handle 已過期，main agent 只要已取得續接資訊，仍可在原生 session 與 workspace 可用時追問。

## Compatibility and delivery

[需求與驗收條件](./README.md#驗收條件) · [LLD](./LLD.md) · [專案系統設計](../../docs/System-Design.md)
