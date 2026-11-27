---
id: FEATURE-20261126-PHASE-02-SESSION-CONTINUATION
title: "Phase 2｜把下一句送回原對話，並結束任務"
status: planned
created: 2026-11-26
depends_on: [FEATURE-20261126-PHASE-01-ISOLATED-RESPONSE]
related_features: []
scope:
  - resume-session
  - close-task
---

# Phase 2｜把下一句送回原對話，並結束任務

## 需求目標

沿用 [Phase 1](../20261126_phase_01_isolated_response/README.md) 的真實入口。Main agent 讀到迎新活動的幾個提案後，用上一輪回傳的 session 資訊接著問「如果第二個做法遇上下雨，可以怎麼調整？」

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | planned |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | planned |

## 功能需求

Main agent 從上輪回覆取得 backend、原生 session ID 與 workspace，續接時連同問題及執行選項交回 Runner。Adapter 在原 workspace 呼叫原生續接命令，每輪完整回答直接交給呼叫端。結束對話時釋放仍由 Runner 持有的資源。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-resume-session.md) | 以原 session 續接與查詢 | 無 | planned |
| [TASK-002](./TASK-002-close-task.md) | 結束對話並保留成果 | 無 | planned |

## 驗收條件

- [ ] 只在首輪對話提供一項限制，第二輪追問時確認回覆使用了該限制，兩輪綁定同一原生 session 與 workspace。至少一次從 MCP 取得首輪回覆後，由 CLI 帶入原生 session 資訊與 workspace 追問並直接取得第二輪全文。
- [ ] Main agent 在每一輪都收到全文。可再追問、轉換工作內容或要求在授權目錄寫下活動計畫；worker 回覆後由 main agent 決定下一步。
- [ ] 結束派工時回收仍在使用的 Runner 資源，原先的工作檔案在原位置可讀。
- [ ] 無法取得原生 session 時回報 session_unavailable 並保留已有成果。

## Delivery evidence

待驗收。
