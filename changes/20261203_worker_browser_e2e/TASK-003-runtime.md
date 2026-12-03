---
id: TASK-003
title: 實作 Core 測試執行與檔案 channel
status: completed
---

## 實作 Core 測試執行與檔案 channel

前置任務：001、002。[設計細節](LLD.md)

> 本頁保留原版本的交付與驗收紀錄。Host runner 遷移依 [TASK-007](TASK-007-host-runtime.md) 與 [TASK-008](TASK-008-host-acceptance.md) 執行。

## 工作內容

採用 TASK-001 已驗證的隔離方案及 TASK-002 的結果型別。實作 BrowserRound、提供路徑的 BrowserBinding、隨 wheel 安裝的 request.sh，以及收取 inbox 請求、啟動容器和交付 replies 的程式。

[System Design](SYSTEM_DESIGN.md#責任與隔離) · [LLD](LLD.md#固定入口與權限) · [既有程式入口](../../src/drydock_agents/core/execution.py)

## 驗收條件

- [x] 真實 Docker BrowserRound 以同一支 launcher 跑兩次 Chromium 登入測試。收到 1 後修改 HTML，重跑收到 0。兩筆 attempt 各保留日誌與有效 trace。
- [x] 同一 ID 重送只啟動一次，另一 ID 在忙碌時回 75。launcher 額外參數、夾帶 argv、連結與不合法請求均拒絕；產物符號連結不會被收集。
- [x] Docker 已建立但尚未回覆，以及容器正在執行時，分別驗證取消。容器、attach 子程序及入口都回收，已完成的日誌仍可讀。[驗收紀錄](ACCEPTANCE.md#task-003) · [Runtime fixture](../../tests/integration/test_browser_runtime.py)
