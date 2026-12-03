---
id: TASK-001
title: 驗證正式隔離環境與逐輪入口
status: pending
---

## 驗證正式隔離環境與逐輪入口

前置任務：—。[設計細節](LLD.md)

## 工作內容

準備一個頁面，讓登入按鈕第一次顯示錯誤文字。用已載入的 Docker 映像執行專案測試，再修正頁面並重跑。記錄 worktree 是如何掛載或複製、容器內的工作目錄，以及 Chromium 能否完成點擊。

[System Design](SYSTEM_DESIGN.md#可行性與部署決策) · [LLD](LLD.md#隔離執行與產物) · [既有程式入口](../../src/drydock_agents/core/workspace.py)

## 驗收條件

- [ ] 在 host 啟動可達的對照服務。確認容器能連到自己的 app，但連不到該 host 服務；再驗證 worktree 內的 socket、敏感掛載與越界寫入。
- [ ] 同時啟動輪次 A、B，共用 worktree 和 temp_dir，將 B 的 inbox 路徑直接交給 A。A 寫入應被拒，B 的執行次數應維持原值。
- [ ] 交付可重跑的 fixture 和 ACCEPTANCE.md，逐組記錄 OS、harness 版本、image ID、原生政策、預期／實際結果、退出碼與 trace。將通過的掛載策略與可在派工前判斷的拒絕條件寫回 LLD；缺引擎、映像或 harness 的組合標記為待驗。
