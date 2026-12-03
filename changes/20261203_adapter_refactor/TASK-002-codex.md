---
id: TASK-002
title: 拆分 Codex adapter
status: pending
---

## 拆分 Codex adapter

前置任務：TASK-001。實作細節見 [LLD](LLD.md)。

## 工作內容

搬移類別與基本命令建構至 adapter.py，抽出 plugins/web.py。沿用既有 workspace_access 與 output；核對套件匯出與原生查詢使用的 profile。

## 驗收條件

- [ ] test_codex.py 通過。驗證 web_search 兩種值、resume schema 插入位置，以及 scoped round 後省略授權的還原行為。
