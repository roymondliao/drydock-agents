# Phase 2｜把下一句送回原對話，並結束任務

沿用 [Phase 1](../20261126_phase_01_isolated_response/request.md) 的真實入口。Main agent 讀到迎新活動的幾個提案後，用同一個 task ID 問「如果第二個做法遇上下雨，可以怎麼調整？」

## 實作範圍

實作 resume(task_id, message)、按輪次查詢及 close(task_id)。依 task ID 找回原生 session、workspace、模型及權限，透過相同 adapter 送入下一句。每輪回覆分別保存。同一 task 的寫入依序進行。

## 驗收條件

- [ ] 只在首輪對話提供一項限制，第二輪追問時確認回覆使用了該限制，兩輪綁定同一原生 session 與 workspace。至少一次從 MCP 取得首輪回覆後，改由 CLI 用同一 task ID 續接，核對兩個入口讀到相同的第二輪全文。
- [ ] get 可分別讀取兩輪全文。可再追問、轉換工作內容或要求在授權目錄寫下活動計畫；worker 回覆後由 main agent 決定下一步。
- [ ] close 結束已停止執行的任務，回報保留的工作檔案位置，既有回覆仍可查詢。已關閉的 session 拒絕新的續接。
- [ ] 無法取得原生 session 時回報 session_unavailable 並保留已有成果。
