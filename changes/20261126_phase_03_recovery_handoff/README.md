---
id: FEATURE-20261126-PHASE-03-RECOVERY-HANDOFF
title: "Phase 3｜並行任務、中斷與交接"
status: planned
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
| [README](./README.md) | 需求、範圍、整體驗收與 task 相依關係 | planned |
| [System Design](./DESIGN.md) | 系統邊界與元件責任 | draft |
| [LLD](./LLD.md) | 介面、執行流程與驗證契約 | draft |
| `TASK-*.md` | 各項實作、檔案範圍與驗收 | planned |

## 功能需求

每次執行用自己的 workspace、原生 session 與等待中的呼叫。Runner 將回覆交還各自的 main agent。Worker 退出時傳回可確認的錯誤；Runner 中斷時由 host 回報失去連線。Main agent 檢視已有成果，決定是否重新派工或交接。

## 設計決策與實作任務

| Task | 交付範圍 | 前置依賴 | 狀態 |
| --- | --- | --- | --- |
| [TASK-001](./TASK-001-concurrent-tasks.md) | 並行任務各自續接 | 無 | planned |
| [TASK-002](./TASK-002-interruption.md) | 向呼叫端回報中斷 | 無 | planned |
| [TASK-003](./TASK-003-worker-handoff.md) | 依派工方決定交接 | 無 | planned |

## 驗收條件

- [ ] 同時送出兩個問題，以相反順序取回結果並續接，核對兩份全文、原生 session 與工作目錄。
- [ ] Worker 異常退出時回報可確認的錯誤；Runner 突然退出時 host 觀察到斷線。新 Runner 查不到舊 task ID，也不自動重跑可能已產生副作用的任務。
- [ ] 令其中一個 session 失效，該 task 回報 session_unavailable，另一個仍可使用。
- [ ] 由 main agent 選擇一個 task 繼續追問，另一個提供已知脈絡交給新 worker；確認接手者能回答下一個問題，另一個對話仍可獨立續接。

## Delivery evidence

待驗收。
