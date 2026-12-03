---
id: TASK-006
title: 驗收原生 harness、CLI／MCP 與安裝套件
status: completed
---

## 驗收原生 harness、CLI／MCP 與安裝套件

前置任務：005。[設計細節](LLD.md)

> 本頁保留原版本的交付與驗收紀錄。Host runner 遷移依 [TASK-007](TASK-007-host-runtime.md) 與 [TASK-008](TASK-008-host-acceptance.md) 執行。

## 工作內容

在乾淨環境安裝 wheel，使用安裝後的 CLI 和 MCP server。準備兩個使用不同測試 argv 的 repo；依 README 的方式派工，從工具結果及 Core 紀錄核對哪個 worktree 和命令真正執行。

[System Design](SYSTEM_DESIGN.md#可行性與部署決策) · [LLD](LLD.md#輸入與輸出) · [既有程式入口](../../src/drydock_agents/interfaces/mcp_server.py)

## 驗收條件

- [x] Codex、Claude Code、Agy 各至少實測一次同輪失敗、修改、重跑通過。CLI 和 MCP 各自覆蓋 start 與 resume；在驗收表逐列標明哪些 backend／入口組合為原生、fixture 或跳過。
- [x] 驗證政策不可用、映像缺少 Chromium、跨輪呼叫舊入口、取消、web 與 browser 同時啟用；回歸普通派工及 wheel 裡的 launcher。
- [x] 更新使用指引和 TASK-001 建立的 ACCEPTANCE.md。每列附版本、派工方式、命令、預期／實際退出碼、日誌與可用 trace，依證據勾選 README 驗收條件。

[重跑命令、版本與待驗範圍](ACCEPTANCE.md#task-006)
