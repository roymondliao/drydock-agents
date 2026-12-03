---
id: TASK-001
title: 建立行為基準
status: completed
---

## 建立行為基準

前置任務：無。實作細節見 [LLD](LLD.md)。

## 工作內容

盤點三個 adapter 的直接呼叫端、私有 helper 與 monkeypatch 位置。以現有單元測試記錄 web 開／關、start／resume 的 argv、權限及結果；為缺少的回歸案例補最小測試。

## 驗收條件

- [x] 三家的原始行為都有可重跑的案例；以 pytest 執行 tests/unit/test_{codex,claude,agy}.py 並記錄結果。

## 呼叫端與測試替身盤點

- 套件註冊表建立三個 adapter 實例。Runner 經 `prepare_command()` 與 `parse()` 派工，既有單元測試直接呼叫 `command()`。Claude 原生測試也直接呼叫 `command()`，Codex 原生 dry 測試直接呼叫 `prepare_command()`。STDIO fixture 繼承 ClaudeAdapter，替換 `prepare_command()` 與 `command()`。[註冊表](../../src/drydock_agents/adapters/__init__.py) · [Runner](../../src/drydock_agents/core/runner.py) · [STDIO fixture](../../tests/fixtures/entry.py) · [Claude 原生測試](../../tests/integration/test_claude_scoped_rule.py) · [Codex 原生測試](../../tests/integration/test_codex_native_dry.py)
- Agy 單元測試直接匯入 `_global_rules`，並替換套件入口的 `run_process` 驗證 `/permissions` 診斷。原生 loopback 替換同一套件的 `profile_command`，涵蓋權限查詢與執行命令。Runner 單元測試則替換註冊實例的 `prepare_command` 或 `parse`，以及 Runner 自己匯入的 `run_process`。遷移測試替身時要依執行時查找的位置調整。[Agy 單元測試](../../tests/unit/test_agy.py) · [Agy loopback](../../tests/integration/test_agy_workspace_access_native.py) · [Runner 單元測試](../../tests/unit/test_runner.py)

## 驗證證據

- Codex 對 web 開／關都檢查 start 與 resume 的搜尋設定和權限摘要，保留 session 參數及 output-schema 檔插入位置的檢查。[Codex 測試](../../tests/unit/test_codex.py)
- Claude Code 對 web 開／關都檢查 start 與 resume 的工具及核准規則順序、dry settings 和權限摘要。[Claude Code 測試](../../tests/unit/test_claude.py)
- Agy 對 web 開／關都檢查 start 與 resume 的 settings 內容和權限摘要，並驗證續接的 conversation ID 交握及停用 web 時的搜尋警告。[Agy 測試](../../tests/unit/test_agy.py)

```sh
.venv/bin/python -m pytest -q tests/unit/test_{codex,claude,agy}.py
```

Python 3.14.8 下為 **52 passed**。三個測試檔的 Ruff 格式與 lint、ty 和 `git diff --check` 通過。本輪以模擬原生輸出建立單元基準，原生 harness、跨入口及 wheel 安裝驗收留待對應遷移任務。
