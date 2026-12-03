---
id: TASK-001
title: 在 Runner 通知當輪選定的 backend
status: completed
---

## 目標

CLI 與 MCP 從同一輪 Runner 取得已選定的 backend。[LLD](LLD.md#2-共用逐輪進度)

## 實作

- 在 `Runner.run` 加入選填的非同步 `on_backend_selected`，傳給該輪的 `_perform`。開始準備時用 `TaskResult.backend` 通知一次。
- 在介面層共用 worker 顯示名稱與 `Backend: <名稱>` 格式。MCP 的 worker 選擇表單沿用同一份名稱。
- 隔離回報例外，保留既有派工、逾時與取消語意。

## 驗收條件

- [x] `start` 和 `resume` 都在準備 worker 時通知一次。通知的 backend 與該輪結果相符。
- [x] 無效或不可用的 backend 使用原診斷。兩個並行 round 的進度分別送到各自 callback。
- [x] 選填 callback 省略或拋出一般例外時，Runner 仍走既有執行及終態流程。既有逾時與取消測試通過。
