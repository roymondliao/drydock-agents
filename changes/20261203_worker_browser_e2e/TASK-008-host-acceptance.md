---
id: TASK-008
title: 驗收 CLI、stdio MCP 與三家 worker
status: completed
---

## 驗收 CLI、stdio MCP 與三家 worker

前置任務為 TASK-007。使用已安裝的 wheel、配置好測試依賴的 fixture repo 與本機頁面。依 [系統設計](SYSTEM_DESIGN.md) 派工，將版本、命令、通過階段、結果及跳過原因寫入 [驗收紀錄](ACCEPTANCE.md)。

- [x] 從 host CLI 與由 Claude Code 啟動的真實 dry-worker stdio MCP 各走 start 及 resume。核對 worker 收到測試輸出與退出碼，CLI JSON／MCP 終態含相同意義的 browser_test。
- [x] Codex、Claude Code、Agy 各至少完成一次同輪失敗、改檔與重跑通過；標明各入口覆蓋的 backend 與 stub 使用範圍。使用兩個專案測試入口，含 host loopback。記錄兩次 attempts 與最後的頁面斷言。
- [x] 驗證省略 browser、換輪、普通派工及執行環境缺少必要權限時的診斷。入口註冊成功或 harness 退出 0 均不足以通過瀏覽器驗收。
- [x] 更新根 README、dry-worker skill、CLI／MCP 參考與發佈套件說明。以實際 worktree 和專案 argv 示範，移除舊的 Docker 設定步驟。

[驗收矩陣、重跑命令及限制](ACCEPTANCE.md#task-008)
