---
id: TASK-004
title: 驗收 CLI 與 Claude Code 背景任務的 backend 顯示
status: completed
depends_on: [TASK-002, TASK-003]
---

## 目標

從公開入口確認使用者在 worker 執行期間能辨識 backend，並記錄 Claude Code 的實際顯示。[LLD](LLD.md#5-驗收矩陣)

## 實作與驗收

- 更新 dispatch skill 的 CLI 與 MCP 參考，說明 CLI 何時透過 `stderr` 顯示一次 backend，以及 Claude Code `/tasks` 如何呈現 MCP 的訊息。
- 分別從 CLI 和 MCP 派工與續接，核對進度中的名稱、最終 backend，以及原生 session／workspace。以不同 backend 驗證並行任務。
- 在支援 MCP Tasks 的 Claude Code 互動 session 開啟仍在執行的任務詳情，查看實際的 backend 訊息。在此 change 的 `ACCEPTANCE.md` 記錄 host 版本、重跑步驟與畫面證據。

## 驗收條件

- [x] CLI 與 MCP 的進度、最終結果與診斷相容性測試通過，使用文件與實測行為一致。
- [x] Claude Code `/tasks` 顯示 `Backend: <名稱>`，並記錄 host 實際放置訊息的位置。若 host 或環境阻礙觀察，驗收紀錄寫明具體限制與已取得的協定證據，畫面驗收保留待驗。
