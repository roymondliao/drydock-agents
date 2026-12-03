---
id: TASK-005
title: 驗收跨入口行為與套件資源
status: pending
---

## 驗收跨入口行為與套件資源

前置任務：TASK-002、TASK-003、TASK-004。實作細節見 [LLD](LLD.md)。

## 工作內容

重跑 Runner、CLI、MCP、resume、discovery 測試；建 wheel 並在乾淨環境匯入三家 adapter、讀取 models.toml 與 dry-settings.json。依完成的目錄更新 docs/System-Design.md。

## 驗收條件

- [ ] 記錄執行指令、結果與原生測試的版本或跳過原因；對照基準確認三家基本派工及 web 的行為，含並行回合。套件安裝後可從 BACKENDS 取得每家 adapter。
