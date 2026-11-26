# Phase 3｜中斷後找回對話，並行工作各自續接

沿用 [Phase 2](../20261126_phase_02_session_continuation/request.md)。同一 backend 同時處理活動規劃與邀請文字兩個 task。重啟後，main agent 能依原 task ID 找回各自的回覆、檔案及正確對話，並自行決定交接時機。

## 實作範圍

原子保存各輪輸入與回覆、原生 session 綁定、CLI 設定目錄、workspace、權限及操作識別。重啟時核對行程與紀錄，區分已完成與結果未明。以請求識別碼辨認重送。同一個 task 只允許一輪寫入。交接由 main agent 提供必要脈絡，接手者使用新 task、新原生 session 並記錄來源。

## 驗收條件

- [ ] 首輪完成後關閉 STDIO server 並重啟 runner，經新 MCP 連線與 CLI 查回原 task ID，再以相反順序續接兩個 task，核對各自的全文、對話細節與工作目錄。
- [ ] 執行期間中斷時保留已有資料與可辨識的狀態。重送同一請求只執行一次，以新請求送出相同文字則能開始新一輪。
- [ ] 令其中一個 session 失效，該 task 回報 session_unavailable，另一個仍可使用。
- [ ] 由 main agent 選擇一個 task 繼續追問，另一個提供已知脈絡交給新 worker；確認接手者能回答下一個問題，原對話仍可查詢。
