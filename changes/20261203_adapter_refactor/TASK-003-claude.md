---
id: TASK-003
title: 拆分 Claude Code adapter
status: completed
---

## 拆分 Claude Code adapter

前置任務：TASK-001。實作細節見 [LLD](LLD.md)。

## 工作內容

搬移類別並抽出 workspace_access.py、plugins/web.py。由 adapter 一次組裝工具與規則，讀取原 package 路徑的 dry-settings.json。

## 驗收條件

- [x] test_claude.py 通過。核對含空白的 worktree、被拒字元的診斷、精確 test_argv 規則及 web 開／關的工具集合。以 test_claude_scoped_rule.py 驗證原生權限。

## 驗證證據

- 套件入口的 `ClaudeAdapter` 匯出與註冊表相容。Adapter 一次組裝 `--tools` 和 `--allowedTools`，維持原有規則順序與 `dry-settings.json` 資源路徑。
- 單元與 CLI／MCP fixture 組合 **57 passed**。涵蓋 web 開／關、拒絕字元與欄位診斷、dry 設定資源、續接綁定及跨入口的 scoped argv。
- Claude Code **2.1.335** 原生組合 **3 passed**。涵蓋原生 scoped Read、Edit／Write、含空白路徑的精確 Bash 測試、相鄰目錄與變動命令遭拒、同一 session 的 A → B → 省略授權，以及 dry startup 設定。
- Claude 套件的 Ruff 格式、lint、ty 與 `git diff --check` 均通過。

```sh
.venv/bin/python -m pytest -q tests/unit/test_{codex,claude,agy,discovery}.py \
  'tests/integration/test_worker_profiles.py::test_profiles_cross_entry_from_different_host_cwds[claude]' \
  tests/integration/test_mcp.py::test_scoped_cli_and_mcp_use_same_argv_and_preserve_binding

DRY_WORKER_TEST_NATIVE_CLAUDE=1 .venv/bin/python -m pytest -q --tb=short \
  tests/integration/test_claude_{scoped_rule,native_dry}.py
```
