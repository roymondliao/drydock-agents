---
id: FEATURE-20261126-PHASE-02-SESSION-CONTINUATION
title: "Phase 2｜在原生 session 追問"
status: completed
created: 2026-11-26
depends_on: [FEATURE-20261126-PHASE-01-ISOLATED-RESPONSE]
related_features: []
scope:
  - resume-session
  - mcp-resume
---

# Phase 2｜在原生 session 追問

## 需求目標

Main agent 首輪交代「活動預算只有三千元」，讀到幾個迎新提案後，只問「第二個做法遇到下雨，可以怎麼調整？」。Claude 在原生對話裡取得預算限制，回答追問。兩輪可以從不同入口送出。[Phase 1 派工與交付](../20261126_phase_01_isolated_response/README.md)

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | completed |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | completed |

## 功能需求

CLI 和 MCP 提供 `resume`。Main agent 帶回上輪結果的 `backend`、`session_id`、`workspace` 與新的任務文字。Runner 從原目錄啟動 Claude，重用 Phase 1 的執行、診斷與回收流程。網路授權及執行選項按本輪請求決定。每輪結束即回收 worker，檔案留在原處。取得所需回答後，main agent 直接繼續自己的工作。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-resume-session.md) | 從 CLI 續接原生 session | Phase 1 | completed |
| [TASK-002](./TASK-002-mcp-resume.md) | MCP 背景續接與跨入口驗收 | TASK-001 | completed |

## 驗收條件

- [x] CLI 在原 session 與原 workspace 追問，完整回答使用只在首輪提供的限制。連續追問後，原先建立的檔案仍可讀。
- [x] 首輪要求 web，次輪省略時回到基本工具清單。兩輪均使用相同的 dry-mode 設定，各輪獨立套用 model、effort 與 timeout。
- [x] 從 MCP `start` 的終態結果帶入 CLI `resume`，再以 MCP `resume` 追問。兩次 MCP 呼叫各取得自己的 handle 和全文，三筆結果的原生 session ID 與 workspace 相同。
- [x] 缺少 Tasks 能力的 MCP host 收到派工前的 `-32021`。錯誤說明如何透過背景 CLI 續接原對話。
- [x] session 失效、workspace 不可用或登入失敗時，main agent 取得對應診斷與下一步。現有工作檔案保留，每次實際啟動的子程序均完成回收。

## Delivery evidence

原生 Claude 的 CLI 與 MCP → CLI → MCP 續接均已通過。派工前的能力拒絕及回收以 STDIO fixture 驗證。[實測與未驗證項目](./ACCEPTANCE.md)
