---
id: TASK-003
title: 實作 Core 測試執行與檔案 channel
status: pending
---

## 實作 Core 測試執行與檔案 channel

前置任務：001、002。[設計細節](LLD.md)

## 工作內容

採用 TASK-001 已驗證的隔離方案及 TASK-002 的結果型別。實作 BrowserRound、提供路徑的 BrowserBinding、隨 wheel 安裝的 request.sh，以及收取 inbox 請求、啟動容器和交付 replies 的程式。

[System Design](SYSTEM_DESIGN.md#責任與隔離) · [LLD](LLD.md#固定入口與權限) · [既有程式入口](../../src/drydock_agents/core/execution.py)

## 驗收條件

- [ ] 用相同指令測兩次登入按鈕，中間修改 HTML。保存兩筆 attempt、退出碼 1 和 0、各自的日誌與可用 trace。
- [ ] 重送同一 request ID 只啟動一次；執行中收到不同 ID 回 busy。向 launcher 加參數、在請求中換 argv、用符號連結替換請求檔或產物時，驗證沒有執行額外指令或讀取越界檔案。
- [ ] 在容器建立途中取消，再檢查本輪識別所對應的容器、子程序及可用入口均已回收；核對已完成的日誌仍可讀。
