---
id: FEATURE-20261126-PHASE-03-RECOVERY-HANDOFF
title: "Phase 3｜並行任務、中斷與交接"
status: completed
created: 2026-11-26
depends_on: [FEATURE-20261126-PHASE-02-SESSION-CONTINUATION]
related_features: []
scope:
  - concurrent-tasks
  - interruption
  - worker-handoff
---

# Phase 3｜並行任務、中斷與交接

## 需求目標

沿用 [Phase 2](../20261126_phase_02_session_continuation/README.md)。同一 backend 同時處理活動規劃與邀請文字兩個 task。Main agent 取得各自的回覆及原生 session 資訊，再決定要續接哪一個對話，或將哪個問題交給新 worker。

## 文件與閱讀順序

| 文件 | 責任 | 狀態 |
| --- | --- | --- |
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | completed |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | completed |

## 功能需求

兩個並行的 start 各建立一份 workspace 與原生 session。追問時，main agent 把該份結果的 backend、session_id、workspace 交給 resume，只附上本輪訊息與選項。每輪結束即回收程序，工作檔案留在原處。發生中斷時，由 main agent 根據收到的結果與已知成果決定是否再派工。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-concurrent-tasks.md) | 並行任務各自續接 | 無 | completed |
| [TASK-002](./TASK-002-interruption.md) | 向呼叫端回報中斷 | 無 | completed |
| [TASK-003](./TASK-003-worker-handoff.md) | 依派工方決定交接 | 無 | completed |

## 驗收條件

- [x] 兩個 start 使用不同的原生 ID 與 workspace，以相反順序收取全文。各自 resume 後仍能引用只在各自首輪提供的限制，各輪 MCP 呼叫可由各自的 taskId 收取結果。
- [x] Worker 異常退出時交付可觀察的退出碼或訊號與診斷。Runner 突然退出時，CLI host 記錄程序結果，MCP host 記錄連線中斷。重啟 MCP 服務後舊 handle 失效。核對 worker 啟動次數，確認中斷後沒有自動重送。
- [x] 令其中一個 session 失效，該 task 回報 session_unavailable，另一個仍可使用。
- [x] Main agent 對 A 續接，把從 B 選取的文字交給新的 start。接手者能根據該文字回答，取得新的原生 ID 與 workspace；A 仍可在原目錄獨立追問，B 的檔案可讀。

## Delivery evidence

原生 Claude 與 fixture 驗收均已完成。[現版實測、重現指令與未驗證項目](./ACCEPTANCE.md)
