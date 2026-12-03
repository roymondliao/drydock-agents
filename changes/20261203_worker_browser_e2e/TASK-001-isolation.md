---
id: TASK-001
title: 驗證正式隔離環境與逐輪入口
status: completed
---

## 驗證正式隔離環境與逐輪入口

前置任務：—。[設計細節](LLD.md)

> 本頁保留原版本的交付與驗收紀錄。Host runner 遷移依 [TASK-007](TASK-007-host-runtime.md) 與 [TASK-008](TASK-008-host-acceptance.md) 執行。

## 工作內容

準備一個頁面，讓登入按鈕第一次顯示錯誤文字。用已載入的 Docker 映像執行專案測試，再修正頁面並重跑。記錄 worktree 是如何掛載或複製、容器內的工作目錄，以及 Chromium 能否完成點擊。

[System Design](SYSTEM_DESIGN.md#可行性與部署決策) · [LLD](ACCEPTANCE.md#docker-與-chromium) · [既有程式入口](../../src/drydock_agents/core/workspace.py)

## 驗收條件

- [x] 以 host HTTP 服務及 bridge 容器做可達對照。隔離容器只連到自己的 app，Chromium 點擊結果為失敗 1、修正後通過 0。快照拒絕 socket、敏感目錄與連結，容器拒絕越界寫入，且沒有 worktree 子掛載。實際 kernel 子掛載來源仍待驗。
- [x] 三家原生 CLI 用相同 worktree 與 temp_dir 同時啟動 A／B。兩輪收到對方的 inbox 路徑後都被原生 shell sandbox 拒絕寫入，兩側各保留一筆已接受的請求。
- [x] 交付 fixture、重跑指令、退出碼、trace 摘要與待驗組合。LLD 記錄已驗證的掛載策略及派工前拒絕條件。[驗收紀錄](ACCEPTANCE.md) · 隔離 fixture見 `git show d79b673:tests/integration/test_browser_isolation.py` · [原生 fixture](../../tests/integration/test_browser_native_channels.py)
