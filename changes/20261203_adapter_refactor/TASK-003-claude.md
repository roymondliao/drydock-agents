---
id: TASK-003
title: 拆分 Claude Code adapter
status: pending
---

## 拆分 Claude Code adapter

前置任務：TASK-001。實作細節見 [LLD](LLD.md)。

## 工作內容

搬移類別並抽出 workspace_access.py、plugins/web.py。由 adapter 一次組裝工具與規則，讀取原 package 路徑的 dry-settings.json。

## 驗收條件

- [ ] test_claude.py 通過。核對含空白的 worktree、被拒字元的診斷、精確 test_argv 規則及 web 開／關的工具集合。以 test_claude_scoped_rule.py 驗證原生權限。
