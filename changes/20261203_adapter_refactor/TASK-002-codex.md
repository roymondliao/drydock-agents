---
id: TASK-002
title: 拆分 Codex adapter
status: completed
---

## 拆分 Codex adapter

前置任務：TASK-001。實作細節見 [LLD](LLD.md)。

## 工作內容

搬移類別與基本命令建構至 adapter.py，抽出 plugins/web.py。沿用既有 workspace_access 與 output；核對套件匯出與原生查詢使用的 profile。

## 驗收條件

- [x] test_codex.py 通過。驗證 web_search 兩種值、resume schema 插入位置，以及 scoped round 後省略授權的還原行為。

## 驗證證據

- 套件入口匯出的 `CodexAdapter` 與 `adapter.py` 的類別及註冊表實例一致。Web plugin 供命令設定及權限摘要使用同一個 `live`／`disabled` 值。Workspace access 與輸出解析仍由原有模組處理。
- 單元與 fixture 組合 **58 passed**。涵蓋 web 開／關、start／resume 的 schema 旗標與暫存檔生命週期，以及 CLI 與 MCP 續接使用相同 profile。
- Codex CLI **0.172.0** 原生組合 **8 passed**。使用隔離 profile 與本機模型 stub，驗證有效 MCP 設定、串流終態與取消，以及四種原生基準下同一 session 的 A → B → 省略授權。省略授權後的寫入範圍與全新普通派工一致。
- Codex 套件的 Ruff 格式、lint、ty 與 `git diff --check` 均通過。

```sh
.venv/bin/python -m pytest -q tests/unit/test_{codex,claude,agy}.py \
  tests/unit/test_runner.py::test_codex_schema_file_lifetime \
  'tests/integration/test_worker_profiles.py::test_profiles_cross_entry_from_different_host_cwds[codex]'

# PATH 中的 codex 使用 0.172.0。原生測試需要 loopback 與終端 sandbox。
DRY_WORKER_TEST_NATIVE_CODEX=1 .venv/bin/python -m pytest -q --tb=short \
  tests/integration/test_codex_{native_dry,native_stream,workspace_access_native}.py
```
